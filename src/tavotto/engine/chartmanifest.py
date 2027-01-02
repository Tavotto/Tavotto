"""计算图表的 worker 适配器：同一次 SVG draw 配对原生 manifest。

调用方提供全新 Figure、语义角色到实际 artist/container 的所有权映射，以及
完整 overrides（不是增量）。原生 instrument/overrides/manifest 仍是编辑能力与
几何的唯一权威；这里仅连接它们，不解析 SVG 来反推命中几何。

返回的 manifest 只覆盖明确拥有的 scaffold 元素，坐标仍是 Figure 分数。
``coordinates.composed`` 始终为 False：原场景的祖先变换、clip、opacity 与
未拥有元素没有在此合成，不能把这个结果当最终场景的编辑资格。

本模块可由父进程安全 import；科学栈仅在 worker 调用函数时加载。
"""

from __future__ import annotations

import copy
import io
import math
import struct
from contextlib import contextmanager, nullcontext
from functools import lru_cache, wraps

from . import chartlooks
from .manifest_fields import bar_paint_fields, bar_width_field, layer_order_field, visibility_field
from .patchspec import make_patch, with_patch_value


class ChartManifestError(ValueError):
    """稳定错误码供 worker/API 边界转换，details 不含用户图内文字。"""

    def __init__(self, code: str, details: str = ""):
        self.code = code
        self.details = details
        super().__init__(f"{code}: {details}" if details else code)


def _frame(frame: dict) -> tuple[list[float], list[float], list[float]]:
    from tavotto.svgcoord import viewbox_to_pt

    try:
        vb = list(frame["view_box"])
        size = [frame["w_pt"], frame["h_pt"]]
        if len(vb) != 4 or any(
            isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x)
            for x in vb + size
        ):
            raise ValueError
        if min(vb[2], vb[3], *size) <= 0:
            raise ValueError
        preserve = frame.get("preserve")
        if preserve is not None and not isinstance(preserve, str):
            raise ValueError
        matrix = viewbox_to_pt(vb, *size, preserve)
    except (KeyError, TypeError, ValueError) as exc:
        raise ChartManifestError("chart_manifest_frame_invalid") from exc
    return vb, size, list(matrix)


def _claims(fig, ownership, container_type, artist_type):
    """只展开容器/显式成员，绝不通过 Axes.get_children 接管邻居。"""
    if not isinstance(ownership, dict) or not ownership:
        raise ChartManifestError("chart_manifest_ownership_invalid")
    claims: dict[int, str] = {}
    inputs: dict[str, list[str]] = {}
    kinds = {"figure", "axes", "series", "colorbar", "legend", "text", "table"}

    def add(obj, role):
        if obj is None:
            return
        if isinstance(obj, (list, tuple)) and not isinstance(obj, container_type):
            for member in obj:
                add(member, role)
            return
        if not isinstance(obj, (container_type, artist_type)):
            # Colorbar 本身不是 Artist；它的代理由原生 instrument 登记。
            if type(obj).__module__ != "matplotlib.colorbar" or not hasattr(obj, "ax"):
                raise ChartManifestError("chart_manifest_ownership_invalid", "not_an_artist")
            owner_fig = obj.ax.figure
        elif isinstance(obj, container_type):
            owner_fig = None
        else:
            owner_fig = obj if obj is fig else obj.figure
        if owner_fig is not None and owner_fig is not fig:
            raise ChartManifestError("chart_manifest_ownership_invalid", "different_figure")
        previous = claims.get(id(obj))
        if previous is not None:
            if previous != role:
                raise ChartManifestError("chart_manifest_ownership_invalid", "overlapping_roles")
            return
        claims[id(obj)] = role
        getter = getattr(obj, "get_gid", None)
        old = getter() if getter is not None else None
        if isinstance(old, str) and old and old not in inputs[role]:
            inputs[role].append(old)
        if isinstance(obj, container_type):
            for member in obj:
                add(member, role)
            # BarContainer 的误差棒不在 tuple 成员里，但属于同一绘图调用。
            add(getattr(obj, "errorbar", None), role)

    for role, obj in ownership.items():
        if not isinstance(role, str) or ":" not in role:
            raise ChartManifestError("chart_manifest_ownership_invalid", "invalid_role")
        kind, name = role.split(":", 1)
        if kind not in kinds or not name or ":" in name:
            raise ChartManifestError("chart_manifest_ownership_invalid", "invalid_role")
        inputs[role] = []
        add(obj, role)
    return claims, inputs


def _owners(state, claims, runtime):
    """原生 gid → 语义角色；轴只隐式拥有刻度与轴标签，不拥有图例/数据。"""
    axes = {
        id(el["artist"]): claims[id(el["artist"])]
        for el in state.elements
        if el["role"] in ("axes", "axes3d") and id(el["artist"]) in claims
    }
    furniture = {
        id(axis.label): axes[id(el["artist"])]
        for el in state.elements
        if id(el["artist"]) in axes
        for name in ("x", "y", "z")
        if (axis := getattr(el["artist"], f"{name}axis", None)) is not None
    }
    legends = {
        el["gid"]: claims[id(el["artist"])]
        for el in state.elements
        if el["role"] == "legend" and id(el["artist"]) in claims
    }
    out = {}
    for el in state.elements:
        artist, gid = el["artist"], el["gid"]
        role = claims.get(id(artist))
        if role is None:
            role = furniture.get(id(artist))
        if role is None and isinstance(artist, runtime.overrides.SeriesGroup):
            role = claims.get(id(artist.container))
            if role is None:
                members = artist.members()
                owners = {claims.get(id(a)) for a in members}
                if members and len(owners) == 1 and None not in owners:
                    role = owners.pop()
        if role is None and isinstance(artist, runtime.overrides.ColorbarProxy):
            role = claims.get(id(artist.cb))
        if role is None and el["role"] in ("ticks", "ticklabel", "axis_label"):
            role = axes.get(id(getattr(artist, "ax", getattr(artist, "axes", None))))
        if role is None:
            role = next((r for prefix, r in legends.items() if gid.startswith(prefix + ".")), None)
        if role is not None:
            out[gid] = role
    return out


def _svg_members(state, gid_roles, runtime):
    """为原生伪元素给出真实 SVG 成员 id，不伪造可编辑 gid 的 DOM 组。"""
    registered = {id(el["artist"]): el["gid"] for el in state.elements}
    members = {role: [] for role in gid_roles.values()}

    def assign(artist, gid, role):
        artist.set_gid(gid)
        if gid not in members[role]:
            members[role].append(gid)

    for el in state.elements:
        gid, artist = el["gid"], el["artist"]
        role = gid_roles.get(gid)
        if role is None:
            continue
        if isinstance(artist, runtime.overrides.SeriesGroup):
            for index, member in enumerate(artist.members()):
                assign(member, registered.get(id(member), f"{gid}.members_{index}"), role)
        elif isinstance(artist, runtime.overrides.ColorbarProxy):
            for name in ("solids", "outline", "dividers"):
                member = getattr(artist.cb, name, None)
                if member is not None:
                    assign(member, f"{gid}.{name}", role)
            for index, member in enumerate(artist.cb.lines):
                assign(member, f"{gid}.lines_{index}", role)
        elif isinstance(artist, runtime.tickmodel.TickLabel):
            live = artist.live()
            if live is not None:
                assign(live, gid, role)
        elif el["role"] in ("axes", "axes3d"):
            # Axes 的 DOM 组仍包含别的数据。分件 id 让组合方可选择轴家具，
            # roles.svg_ids 不表示某节点的所有后代也归该角色所有。
            assign(artist, gid, role)
            assign(artist.patch, f"{gid}.background", role)
            for name in ("x", "y", "z"):
                axis = getattr(artist, f"{name}axis", None)
                if axis is not None:
                    assign(axis, f"{gid}.{name}axis", role)
            for name, spine in artist.spines.items():
                assign(spine, f"{gid}.spine_{name}", role)
        elif hasattr(artist, "get_gid"):
            actual = artist.get_gid()
            if actual and actual not in members[role]:
                members[role].append(actual)
    return members


def _retain_owned_elements(out, gid_roles, state):
    """在本次 draw 新建的 manifest 上移除未拥有条目及指向它们的关系。"""
    out["elements"] = [el for el in out["elements"] if el["gid"] in gid_roles]
    live = {el["gid"] for el in out["elements"]}
    # 隐藏刻度组等修改仍在生效，但没有命中框。重建刻度时消失的单个标签已从 index 摘掉。
    unlisted = {gid for gid, _ in state.applied if gid in state.index and gid not in live}
    if unlisted:
        out["unlisted_override_gids"] = sorted(unlisted)
    groups = [
        group
        for group in out.get("groups", [])
        if set(group["members"]) <= live
        and group["colorbar_gid"] in live
        and (not group.get("mappable_gid") or group["mappable_gid"] in live)
    ]
    live.update(group["gid"] for group in groups)
    singular = (
        "geom_gid",
        "host_gid",
        "parent_gid",
        "mappable_gid",
        "colorbar_gid",
        "inset_of",
        "arrow_of",
        "drag_host",
    )
    plural = (
        "follow_gids",
        "scale_gids",
        "cmap_group_gids",
        "alias_covers",
        "owner_gids",
        "same_label_gids",
    )
    for el in out["elements"]:
        for key in singular:
            if el.get(key) and el[key] not in live:
                el.pop(key)
                if key == "geom_gid":
                    el["resizable"] = False
                elif key == "drag_host":
                    el["draggable"] = False
        for key in plural:
            if key in el:
                el[key] = [gid for gid in el[key] if gid in live]
        info = el.get("legend_entry")
        if info and info.get("source_gid") not in live:
            info.pop("source_gid", None)
            info.pop("binding_default", None)
        if el.get("legend_style_source") not in live:
            # 确证的那条系列不在这份清单里，就没有「与谁不一致」
            el.pop("legend_style_mismatch", None)
            el.pop("legend_style_source", None)
        if el.get("legend_proxy_source") not in live:
            el.pop("legend_proxy_source", None)
            el.pop("legend_proxy_mismatch", None)
        if not el.get("same_label_gids"):
            el.pop("same_label_gids", None)
        if not el.get("alias_covers"):
            el.pop("alias_pure", None)
    # 组节点的成立条件涉及所有宿主；只保留完整拥有的原生组，不重建部分组。
    if groups:
        out["groups"] = groups
    else:
        out.pop("groups", None)


def _gid_svg_members(state, gid_roles, svg_ids, runtime):
    """按真实 artist 身份列 DOM 成员，供组合后的预览/绘制事实消费。"""
    result = {}
    for el in state.elements:
        artist, gid = el["artist"], el["gid"]
        if gid not in gid_roles:
            continue
        if isinstance(artist, runtime.overrides.SeriesGroup):
            artists = artist.members()
        elif isinstance(artist, runtime.tickmodel.TickSet):
            artists = artist.labels
        elif isinstance(artist, runtime.tickmodel.TickLabel):
            artists = [artist.live()]
        elif isinstance(artist, runtime.overrides.ColorbarProxy):
            # The proxy's visible/placement setters own the complete colorbar
            # axes, including labels and an optionally rasterized solids image.
            # Its individual solids need not have an SVG gid after rasterizing.
            artists = [artist.cb.ax]
        else:
            artists = [artist]
        members = []
        for member in artists:
            getter = getattr(member, "get_gid", None)
            value = getter() if getter is not None else None
            if value in svg_ids and value not in members:
                members.append(value)
        result[gid] = members
    return result


def _primary_gid(elements, root, container_type):
    """以显式所有者为主对象，不能把 BarContainer 附带误差棒当成柱系列。"""
    if isinstance(root, (list, tuple)) and not isinstance(root, container_type):
        for member in root:
            primary = _primary_gid(elements, member, container_type)
            if primary is not None:
                return primary
        return None
    for el in elements:
        artist = el["artist"]
        if (
            root is artist
            or root is getattr(artist, "container", None)
            or root is getattr(artist, "cb", None)
        ):
            return el["gid"]
    return None


def _legend_source_gid(state, source) -> str | None:
    """源对象在原生登记表里的元素 gid（legend_entry.source_gid 的取值）。"""
    for el in state.elements:
        art = el["artist"]
        if art is source or getattr(art, "container", None) is source:
            return el["gid"]
    return None


def column_legend_source(entry, ownership):
    """Select the live key of a compound plot from its declared chart sources."""
    column = "series:" + entry["series"]
    return (
        column
        if any(p.get_visible() for p in ownership[column].patches)
        else "series:" + entry["when_hidden"]
    )


def _apply_legend_follow_contract(
    ownership: dict, state, legend_follow: dict, *, conditional_only=False
):
    """声明式 legend 合同的显式指认（N4）：条目 → 源对象按合同落进条目模型。

    instrument 的 ``bind_legend_entries`` 靠示意线指纹**猜**源（自建 Legend 的
    既有判据）；同名同色的两个系列并列时它会弃权，而声明式合同这里是**用户
    逐条指认**——判据主语从「指纹匹配」变成「用户指认」，不存在并列弃权。
    在 manifest/patch 之前把合同映射写进条目模型，后续 ``sync_legends``、重建
    与 manifest 的 ``legend_entry`` 字段都以它为准；custom 条目显式无源
    （指纹猜测的并列命中也一并撤销——跟随会把代理示意线换成源派生，违背
    「保持脚本原样」）。
    """
    for legend_role, series_roles in legend_follow.items():
        leg = ownership.get(legend_role)
        model = getattr(leg, "_mm_entries", None)
        if model is None or not isinstance(series_roles, list) or len(series_roles) != model.n:
            raise ChartManifestError("chart_manifest_ownership_invalid", "legend_follow_contract")
        for j, series_role in enumerate(series_roles):
            if isinstance(series_role, dict) and "when_hidden" in series_role:
                series_role = column_legend_source(series_role, ownership)
            elif conditional_only:
                continue
            elif isinstance(series_role, dict) and "series_style" in series_role:
                series_role = series_role["series_style"]
                model.styled_by_series.add(j)
            elif isinstance(series_role, dict) and "overlay" in series_role:
                if series_role.get("sample") == "series_style":
                    model.styled_by_series.add(j)
                model.overlays[j] = [ownership["series:" + sid] for sid in series_role["overlay"]]
                series_role = "series:" + series_role["series"]
            elif isinstance(series_role, dict):
                # One mapped collection owns the data marks; each legend entry
                # uses one of its categorical values rather than the whole cloud.
                role = "series:" + series_role["series"]
                points = ownership[role][0]
                model.category_values[j] = points._tavotto_category_labels[series_role["member"]][1]
                series_role = role
            if series_role is None:
                model.sources[j] = None
                model.source_gids[j] = None
                model.default_binding[j] = "custom"
                model.binding_override.pop(j, None)
                continue
            if isinstance(series_role, tuple):
                role, member = series_role
                source = ownership[role][member]
            else:
                source = ownership.get(series_role)
            if source is None:
                raise ChartManifestError(
                    "chart_manifest_ownership_invalid", f"legend_follow_source {series_role!r}"
                )
            if isinstance(source, list) and len(source) == 1:
                # plot 系列的 ownership 值是单元素列表；容器（bar/errorbar）保持原样
                source = source[0]
            model.sources[j] = source
            model.source_gids[j] = _legend_source_gid(state, source)
            model.default_binding[j] = "follow_source"


def _restore_bar_key_opacity(ownership, legend_follow, bar_fills, explicit_faces):
    """A series colour edit replaces the swatch's RGB but retains its fill opacity."""
    from . import chartbars

    styles = {
        id(series): style
        for series, style in bar_fills
        if id(series) in explicit_faces and style.get("fill_opacity", 1) < 1
    }
    for role in legend_follow:
        entries = ownership[role]._mm_entries
        for j in entries.styled_by_series:
            style = styles.get(id(entries.sources[j]))
            if style and entries.effective_binding(j) == "follow_source":
                sample = entries.handle_of(j)
                if sample.get_facecolor()[3] == 1 and chartlooks.applies("bar_key_opacity"):
                    chartbars.apply_fill(sample, style, explicit=True)


def _extend_unlabelled_ticks(axis, positions, step):
    """Keep category label IDs stable; draw empty major marks beyond either end."""
    from matplotlib.ticker import FixedFormatter, FixedLocator

    locator = axis.get_major_locator()
    if not isinstance(locator, FixedLocator) or list(locator.locs) != list(positions):
        return  # A user-defined locator owns its own positions and labels.
    low, high = sorted(axis.get_view_interval())
    extras = []
    for edge, direction in ((min(positions), -1), (max(positions), 1)):
        a, b = sorted(((low - edge) * direction / step, (high - edge) * direction / step))
        if not math.isfinite(a) or not math.isfinite(b):
            raise ChartManifestError("chart_model_invalid", "unrepresentable tick interval")
        first, last = max(1, math.ceil(a)), math.floor(b)
        if last - first + 1 > locator.MAXTICKS:
            raise ChartManifestError("chart_model_invalid", "too many unlabelled major ticks")
        extras.extend(edge + direction * i * step for i in range(first, last + 1))
    if extras:
        labels = axis.get_major_formatter().format_ticks(positions)
        axis.set_major_locator(FixedLocator([*positions, *extras]))
        axis.set_major_formatter(FixedFormatter(labels + [""] * len(extras)))


def apply_colorbar_edge_marks(ax, edges, changed=(), applied=()):
    """Retain each edge's pen when a shared tick edit changes a different property."""
    from matplotlib.lines import TICKDOWN, TICKLEFT, TICKRIGHT, TICKUP

    horizontal = "top" in edges
    axis = ax.xaxis if horizontal else ax.yaxis
    neg, pos, both = (TICKDOWN, TICKUP, "|") if horizontal else (TICKLEFT, TICKRIGHT, "_")
    for side, edge in edges.items():
        if not edge["visible"] or edge["direction"] == "none":
            continue
        near = side in ("left", "bottom")
        ticks = axis.get_major_ticks()
        if not ticks:
            continue
        for tick in ticks:
            mark = tick.tick1line if near else tick.tick2line
            if "direction" not in changed:
                marker = {
                    "inout": both,
                    "in": pos if near else neg,
                    "out": neg if near else pos,
                }[edge["direction"]]
                mark.set_marker(marker)
            if "length" not in changed:
                mark.set_markersize(edge["length"])
            if "width" not in changed:
                mark.set_markeredgewidth(edge["width"])
            if "mark_color" not in changed:
                mark.set_markeredgecolor(edge["color"])
        # These scale marks and their ruling share a pen. The independent
        # swatch outline remains under the colourbar's outline controls.
        mark = ticks[0].tick1line if near else ticks[0].tick2line
        if "mark_color" in changed and (ax.get_gid(), f"spine_{side}_color") not in applied:
            ax.spines[side].set_edgecolor(mark.get_markeredgecolor())
        if "width" in changed and (ax.get_gid(), f"spine_{side}_linewidth") not in applied:
            ax.spines[side].set_linewidth(mark.get_markeredgewidth())


def apply_minor_tick_ratio(axis, ratio, geometry):
    from tavotto.engine.chartmodel import minor_tick_arm, tick_mark_arms

    major = axis.get_major_ticks(1)[0]
    minor = axis.get_minor_ticks(1)[0]
    per_arm = major.tick1line.get_markersize() / tick_mark_arms(major.get_tickdir())
    arm = minor_tick_arm(per_arm, ratio, geometry.get("minor_arm_step"))
    axis.set_tick_params(which="minor", length=arm * tick_mark_arms(minor.get_tickdir()))


def scale_tick_marks(geometries):
    """Calibrate mark paths after replay, keeping the editable sizes and pens intact."""
    from matplotlib.markers import MarkerStyle

    for axis, geometry in geometries.items():
        scale = geometry["length_scale"]
        if scale == 1:
            continue
        # Tick parameters reset both markers. Use the final direction on
        # each side, including the templates copied when a locator grows.
        for ticks in (axis.majorTicks, axis.minorTicks):
            for tick in ticks:
                for line in (tick.tick1line, tick.tick2line):
                    marker = MarkerStyle(line.get_marker()).scaled(scale)
                    # get_marker 只给回符号名，旋转坐标轴的刻度线要重新转到边的法线上。
                    turn = getattr(axis.axes, "frame_rotation", 0)
                    if turn and chartlooks.applies("rotated_layers"):
                        marker = marker.rotated(rad=turn)
                    line.set_marker(marker)


def font_box(text):
    from matplotlib import font_manager

    prop = text.get_fontproperties()
    face = font_manager.get_font(font_manager.findfont(prop))
    scale = prop.get_size_in_points() / face.units_per_EM
    return face.ascender * scale, -face.descender * scale


@lru_cache(maxsize=128)
def line_metrics(face_key):
    """The face's Windows text line in em: ascent, descent and line gap."""
    from fontTools.ttLib import TTFont, TTLibError

    try:
        with TTFont(face_key[0], fontNumber=face_key[-1], lazy=True) as font:
            em = font["head"].unitsPerEm
            line = font["hhea"]
            if em > 0 and line.ascent > 0 >= line.descent:
                return line.ascent / em, -line.descent / em, max(line.lineGap, 0) / em
    except (OSError, TTLibError, KeyError, IndexError, struct.error):
        pass
    return None


def typographic_extents(face_key):
    """The legend's exact OS/2 line box, including on FreeType bindings that omit it."""
    from fontTools.ttLib import TTFont, TTLibError

    try:
        with TTFont(face_key[0], fontNumber=face_key[-1], lazy=True) as font:
            em = font["head"].unitsPerEm
            metrics = font["OS/2"]
            ascent, descent = metrics.sTypoAscender, metrics.sTypoDescender
            if em > 0 and ascent > 0 >= descent:
                return ascent / em, -descent / em
    except (OSError, TTLibError, KeyError, IndexError, struct.error):
        pass
    return 0, 0


@lru_cache(maxsize=128)
def _device_extents(path, face_index, em):
    """Square-pixel ascent and descent from the regular face."""
    from fontTools.ttLib import TTFont, TTLibError

    try:
        with TTFont(path, fontNumber=face_index, lazy=True) as font:
            if "VDMX" not in font:
                return None
            table = font["VDMX"]
            for ratio in table.ratRanges:
                if ratio["yStartRatio"] <= ratio["xRatio"] <= ratio["yEndRatio"]:
                    group = table.groups[ratio["groupIndex"]]
                    if em in group:
                        top, bottom = group[em]
                        height = top - bottom
                        if 0 < em <= height <= 3 * em:
                            return top, -bottom
    except (OSError, TTLibError, KeyError, IndexError, struct.error):
        pass
    return None


def _device_cell(path, face_index, em, *, include_leading=True):
    extents = _device_extents(path, face_index, em)
    if extents:
        height = sum(extents)
        return height + (height - em) if include_leading else height
    return None


def _scale_face(label):
    """The regular family sets the strip geometry even for bold or italic labels."""
    from matplotlib import font_manager

    prop = font_manager.FontProperties(family=label.get_fontfamily())
    try:
        path = font_manager.findfont(prop, fallback_to_default=False)
    except ValueError:
        return None
    return str(path), getattr(path, "face_index", 0)


def scale_label_cell(label, em, *, include_leading=True):
    if face := _scale_face(label):
        return _device_cell(*face, em, include_leading=include_leading)
    return None


def place_scale_title(ax, gap, *, pinned=False):
    # A single end swatch shifts the centre of the numbered mesh. The title
    # belongs to the whole strip, including both extensions outside the axes.
    bounds = ax.spines["outline"].get_path().get_extents()
    center = (bounds.xmin + bounds.xmax) / 2
    if not pinned:
        ax.title.set_x(center)
    if gap is None:
        return
    # Matplotlib anchors a title on its baseline. The shared style measures
    # the clearance to the bottom of the font cell, including its descent.
    if cell := getattr(ax.title, "_tavotto_scale_cell", None):
        from matplotlib.transforms import ScaledTranslation

        from .chartmodel import colorbar_font_metrics, device_font_em

        unit = cell["unit_pt"]
        metrics = colorbar_font_metrics(cell, ax.title.get_fontsize())
        ascent, descent = (unit * n for n in metrics[:2])
        # Displacements use the reference grid even when the title's own
        # face has a different ascent (e.g. a serif title beneath a strip).
        if getattr(ax.title, "_tavotto_below_scale", False) and (face := _scale_face(ax.title)):
            em = device_font_em(ax.title.get_fontsize(), unit, cell.get("em_scale"))
            extents = _device_extents(*face, em)
            ascent = unit * (extents[0] if extents else round(font_box(ax.title)[0] / unit))
        dx, dy = (unit * round(value * sum(metrics)) for value in cell["offset"])
    elif pinned:
        return
    else:
        ascent, descent = font_box(ax.title)
    below = getattr(ax.title, "_tavotto_below_scale", False)
    edge = bounds.ymin if below else bounds.ymax
    clearance = -gap - ascent if below else gap + descent
    if pinned:
        # Save the undisplaced anchor after the final strip geometry and
        # font edits. A drag pins the text but must not erase that reference.
        # Resolve the same attachment and endcap shrink as the next draw.
        locator = ax.get_axes_locator()
        frame = locator(ax, None) if locator else ax.get_position()
        x = frame.x0 + center * frame.width
        y = frame.y0 + edge * frame.height + clearance / (72 * ax.figure.get_figheight())
        return [x, 1 - y]
    ax.title.set_y(edge)
    ax._set_title_offset_trans(clearance)
    if cell:
        # The clearance belongs to the strip, while the signed displacement
        # follows the live title size. Rebuild from the baseline on every replay.
        shift = ScaledTranslation(dx / 72, -dy / 72, ax.figure.dpi_scale_trans)
        ax.title.set_transform(ax.title.get_transform() + shift)


def _tick_label_span(label, renderer):
    ascent, descent = font_box(label)
    height = ascent + 2 * descent
    angle = math.radians(label.get_rotation())
    if angle % math.pi == 0:
        return height
    text, ismath = label._preprocess_math(label.get_text())
    width, _, _ = renderer.get_text_width_height_descent(
        text, label.get_fontproperties(), ismath=ismath
    )
    return abs(math.cos(angle)) * height + abs(math.sin(angle)) * width


def _arm_clearance(tick, line, clearance):
    from tavotto.engine.chartmodel import tick_mark_arms

    outward = line.get_visible() and tick.get_tickdir() != "in"
    arm = line.get_markersize() / tick_mark_arms(tick.get_tickdir())
    return arm * clearance["outward" if outward else "inward"]


def _title_arm_clearance(tick, line, policy):
    # A hidden edge can retain a different arm from its opposite. Once
    # visible, measure its current tick just as a fresh import will.
    if not line.get_visible() and "arm_gap_pt" in policy:
        return policy["arm_gap_pt"]
    return _arm_clearance(tick, line, policy)


def _source_clearance(tick, clearance, spine):
    # 轴线在而没画刻度，按朝内留位；整条轴隐藏时仍按存着的朝向。
    from tavotto.engine.chartmodel import tick_mark_arms

    direction = tick.get_tickdir()
    arm = tick.tick1line.get_markersize() / tick_mark_arms(direction)
    drawn = tick.tick1line.get_visible() or tick.tick2line.get_visible()
    inward = direction == "in" or (not drawn and spine is not None and spine.get_visible())
    return arm * clearance["inward" if inward else "outward"]


def _anchor_source_ticks(axis, clearance):
    """按来源程序的规则摆刻度文字：离轴线的距离随主刻度臂长，纵轴数字的基线在刻度下 0.30 字高。"""
    from matplotlib.transforms import ScaledTranslation

    axis.get_majorticklabels()
    axis.get_minorticklabels()
    ax = axis.axes
    major = axis.get_major_ticks(1)[0]
    near = "bottom" if axis.axis_name == "x" else "left"
    gap = _source_clearance(major, clearance, ax.spines.get(near))  # 子轴没有这条边
    # 对数轴的次刻度也会标数字，按主刻度留同样的距离。
    ticks = [*axis.get_major_ticks(), *axis.get_minor_ticks()]
    if axis.axis_name == "x":
        _anchor_bottom_ticks(axis, clearance, ticks=ticks, gap=gap)
    for tick in ticks:
        for label, which, sign, align in (
            (tick.label1, "tick1", -1, "right"),
            (tick.label2, "tick2", 1, "left"),
        ):
            text = label.get_text()
            if not label.get_visible() or not text or "\n" in text or label.get_rotation():
                continue
            if axis.axis_name == "y":
                x, y = sign * gap, -0.30 * label.get_fontsize()
                spine = ax.get_yaxis_transform(which=which)
            elif which == "tick2":
                x, y, align = 0, gap + font_box(label)[1], "center"
                spine = ax.get_xaxis_transform(which=which)
            else:
                continue
            label.set(ha=align, va="baseline")
            shift = ScaledTranslation(x / 72, y / 72, ax.figure.dpi_scale_trans)
            label.set_transform(spine + shift)
    if shift := clearance.get("shift_em"):
        _shift_tick_labels(axis, shift)


def _anchor_labels(axis, anchor):
    """每条文字绕自己的刻度对齐点转。外臂和字号在应用用户编辑后再量。"""
    from matplotlib.backends.backend_svg import RendererSVG
    from matplotlib.transforms import ScaledTranslation

    from .mixedtext import set_runs

    axis.get_majorticklabels()
    ax, far = axis.axes, anchor["far"]
    horizontal = axis.axis_name == "x"
    transform = ax.get_xaxis_transform if horizontal else ax.get_yaxis_transform
    spine = transform(which="tick2" if far else "tick1")
    h, v = anchor["align"]
    align = {0: "left", 0.5: "center", 1: "right"}.get(h)
    step = anchor["line_step"]
    renderer = None
    if "title_gap_pt" in anchor:
        # Native label placement measures the outermost visible tick caption,
        # falling back to the spine including its external arm.
        axis.labelpad = anchor["title_gap_pt"]
    for tick in axis.get_major_ticks():
        line = tick.tick2line if far else tick.tick1line
        label = tick.label2 if far else tick.label1
        text = label.get_text()
        if not label.get_visible() or not text:
            continue
        arm = _arm_clearance(tick, line, dict(outward=1, inward=0)) * anchor["scale"]
        dx, dy = anchor["offset_pt"]
        if horizontal:
            dy += -arm if far else arm
        else:
            dx += arm if far else -arm
        # Alignment is relative to the last baseline and the cap of the first
        # line. Fractional horizontal alignment needs the current text width.
        down = v * (anchor["cap_em"] + step * text.count("\n")) * label.get_fontsize()
        right = 0
        if align is None:
            if renderer is None:
                renderer = RendererSVG(*(ax.figure.get_size_inches() * 72), io.StringIO())
            prop = label.get_fontproperties()
            for row in text.split("\n"):
                clean, ismath = label._preprocess_math(row)
                right = max(right, renderer.get_text_width_height_descent(clean, prop, ismath)[0])
            right *= -h
        angle = math.radians(label.get_rotation())
        dx += right * math.cos(angle) + down * math.sin(angle)
        dy += down * math.cos(angle) - right * math.sin(angle)
        label.set(ha=align or "left", va="baseline", rotation_mode="anchor")
        if "\n" in text:
            set_runs(
                label,
                [],
                plain=text,
                color=label.get_color(),
                follow=False,
                step=step,
                line_align=h if align is None else None,
            )
        label.set_transform(spine + ScaledTranslation(dx / 72, -dy / 72, ax.figure.dpi_scale_trans))


def _anchor_baselines(axis, below_pt, right_pt=0, align=None):
    """横轴刻度文字的基线统一放在坐标框下缘之下固定距离处，不随各自的字形高低。

    斜排的文字再给横向偏移与对齐端：文字绕这个锚点转。
    """
    from matplotlib.transforms import ScaledTranslation

    axis.get_majorticklabels()
    spine = axis.axes.get_xaxis_transform(which="tick1")
    dpi = axis.axes.figure.dpi_scale_trans
    for tick in axis.get_major_ticks():
        tick.label1.set(va="baseline")
        if align:
            tick.label1.set(ha=align, rotation_mode="anchor")
        below = _anchor_lines(tick.label1, below_pt)
        tick.label1.set_transform(spine + ScaledTranslation(right_pt / 72, -below / 72, dpi))


def _space_lines(fig):
    """模型给了行距（相邻两行基线距，按字号的倍数）：多行文字逐行按它排。

    每个文字对象同一套：轴标题、图例标题与条目、刻度字。用户自己调过行距的按比例放缩；
    单行文字不受影响。
    """
    if not (step := getattr(fig, "_tavotto_line_step", None)):
        return
    from matplotlib.text import Text

    from .mixedtext import set_runs

    ticks = [
        label
        for ax in fig.axes
        for axis in (ax.xaxis, ax.yaxis)
        for tick in axis.get_major_ticks()
        for label in (tick.label1, tick.label2)
    ]
    for text in {*fig.findobj(Text), *ticks}:
        chosen = text._linespacing  # noqa: SLF001
        scale = chosen / 1.2 if isinstance(chosen, (int, float)) else 1.0
        set_runs(
            text, [], plain=text.get_text(), color=text.get_color(), follow=False, step=step * scale
        )


def _anchor_lines(label, below_pt):
    """``baseline`` 按末行算；行距由模型给定时，往下多挪出前面几行，首行仍落在原处。"""
    if not (step := getattr(label.figure, "_tavotto_line_step", None)):
        return below_pt
    return below_pt + label.get_text().count("\n") * step * label.get_fontsize()


def _shift_tick_labels(axis, shift):
    """来源页面单独挪过刻度文字；量按字号走，斜排的文字一样挪。

    重复执行结果不变：记下挪之前的变换，别处没有重设过就仍从它算起。
    """
    from matplotlib.transforms import ScaledTranslation

    axis.get_majorticklabels()
    axis.get_minorticklabels()
    ticks = [*axis.get_major_ticks(), *axis.get_minor_ticks()]
    for tick in ticks:
        for label in (tick.label1, tick.label2):
            current = label.get_transform()
            base, shifted = getattr(label, "_tavotto_unshifted", (None, None))
            if current is not shifted:
                base = current
            right, up = (step * label.get_fontsize() / 72 for step in shift)
            moved = base + ScaledTranslation(right, up, axis.axes.figure.dpi_scale_trans)
            label.set_transform(moved)
            label._tavotto_unshifted = (base, moved)
    # 自动摆放的轴标题会跟着刻度文字走；来源页面的标题位置是另存的，抵掉这一段。
    if ticks:
        far = axis.get_label_position() in ("right", "top")
        step = shift[0 if axis.axis_name == "y" else 1] * ticks[0].label1.get_fontsize()
        padding = -step if far else step
        total, added = getattr(axis, "_tavotto_shift_pad", (None, 0))
        if axis.labelpad != total:
            added = 0  # 标题间距被重设过，从新值算起。
        axis.labelpad += padding - added
        axis._tavotto_shift_pad = (axis.labelpad, padding)


def _anchor_bottom_ticks(axis, clearance, *, ticks=None, gap=None):
    """Rotate about a point on the font cell at the end of the tick arm."""
    from matplotlib.transforms import ScaledTranslation

    # The locator and formatter already own the current rows. Keep their live
    # text objects so hit testing, outlines and SVG use the same anchor.
    axis.get_majorticklabels()
    spine = axis.axes.get_xaxis_transform(which="tick1")
    for tick in axis.get_major_ticks() if ticks is None else ticks:
        label = tick.label1
        if not label.get_visible() or not label.get_text() or "\n" in label.get_text():
            continue
        angle = label.get_rotation()
        radians = math.radians(angle)
        sine, cosine = math.sin(radians), math.cos(radians)
        ascent, descent = font_box(label)
        # The nearest horizontal, diagonal or vertical direction selects
        # the centre of the row, the near corner or the end of its midline.
        # At a tie use the clockwise sector (+22.5 centres, -22.5 starts).
        sector = math.ceil((angle - 22.5) / 45) % 8
        em_remainder = label.get_fontsize() - ascent
        align = "right" if sine > 0 else "left"
        if sector in (0, 4):
            align = "center"
            rise = ascent if sector == 0 else -descent
            inset = descent - (em_remainder if sector == 0 else 2 * em_remainder)
        elif sector in (2, 6):
            rise = (ascent - descent) / 2
            inset = em_remainder / 2
        else:
            rise = ascent if cosine >= 0 else -descent
            inset = 0
            # 斜向（±22.5°~±67.5°）的锚点离基线 1.055 字高，不随字体上伸部变：真 Origin 2027
            # 在 ±30/45/60°、18~36 pt、Arial / Times New Roman / Courier New 上量得。
            if cosine >= 0 and chartlooks.applies("diagonal_ticks"):
                rise = 1.055 * label.get_fontsize()
        reach = _arm_clearance(tick, tick.tick1line, clearance) if gap is None else gap
        shift = ScaledTranslation(
            rise * sine / 72,
            -(reach - inset + rise * cosine) / 72,
            axis.axes.figure.dpi_scale_trans,
        )
        label.set(ha=align, va="baseline", rotation_mode="anchor")
        label.set_transform(spine + shift)


def _anchor_date_ticks(axis, unit, scale):
    """Place dates on the current lower bound, including after a Y reversal."""
    from matplotlib.transforms import ScaledTranslation

    from .chartmodel import device_font_em, tick_mark_arms

    axis.get_majorticklabels()
    ax = axis.axes
    top = ax.yaxis.get_inverted()
    spine = ax.get_xaxis_transform(which="tick2" if top else "tick1")
    for tick in axis.get_major_ticks():
        label = tick.label2 if top else tick.label1
        if not label.get_visible() or not label.get_text() or label.get_rotation():
            continue
        # Viewer reserves 110% of one nominal arm even when the marks are
        # hidden. Its device grid rounds the arm and the font cell separately.
        length = tick.tick1line.get_markersize() / tick_mark_arms(tick.get_tickdir())
        arm = round(1.1 * length * scale / unit)
        size = label.get_fontsize()
        ascent, descent = font_box(label)
        if top:
            # In Viewer 10.4 the top baseline also clears the internal
            # leading and a measured 7.5% of the em beyond the fixed pad.
            em = device_font_em(size, unit, scale)
            leading = round(em * (ascent + descent - size) / size)
            gap = round(tick.get_pad() / unit + 0.075 * em)
            offset = arm + leading + gap
        else:
            offset = -(arm + math.floor((size - descent) / unit))
        label.set_verticalalignment("baseline")
        label.set_transform(
            spine + ScaledTranslation(0, offset * unit / 72, ax.figure.dpi_scale_trans)
        )


def _on_axis(axis, loc):
    """Whether a tick at `loc` is drawn, with matplotlib's own tolerance at the ends.

    A stored log limit of 0.001000000000000001 still shows the 0.001 label. Titles
    have to make room for it as well.
    """
    from matplotlib.transforms import _interval_contains_close

    low, high = sorted(axis.get_view_interval())
    if low <= loc <= high:
        return True
    scale = axis.get_transform()
    close = _interval_contains_close(scale.transform((low, high)), scale.transform(loc))
    return close and chartlooks.applies("edge_tick_room")


def _place_top_xlabel(ax, axis, title, clearance, renderer):
    # The far-side labels have their own formatter but share the host locator.
    labels = axis.get_majorticklabels()
    span = max(
        (
            _tick_label_span(label, renderer)
            for label in labels
            if _on_axis(ax.xaxis, label.get_position()[0]) and label.get_text()
        ),
        default=0,
    )
    major = axis.get_major_ticks(1)[0]
    gap = font_box(title)[1] + span + _arm_clearance(major, major.tick2line, clearance)
    frame = ax.get_position()
    title.set_position(
        (frame.x0 + frame.width / 2, frame.y1 + gap / (72 * ax.figure.get_figheight()))
    )


def _title_cell_shift(title, policy):
    if "alignment" not in policy:
        return 0
    ascent, descent = font_box(title)
    return {"top": 0.5, "center": 0, "bottom": -0.5}.get(title.get_va(), 0) * (ascent + descent)


def _ylabel_anchor(ax, policy, renderer):
    """Return the live ordinate title anchor in figure fractions (top origin)."""
    from matplotlib.transforms import IdentityTransform

    axis = ax.yaxis
    title = axis.label
    right = axis.get_label_position() == "right"
    # 右边标题多是顶朝外（270°），个别页面与左边同向（90°），那时靠轴的是字顶。
    upright = right and title.get_rotation() == 90 and chartlooks.applies("upright_right_title")
    if not (upright or title.get_rotation() == (270 if right else 90)) or not title.get_text():
        return None
    major = axis.get_major_ticks(1)[0]
    labels = [
        label
        for t in axis._update_ticks()
        for label in [t.label2 if right else t.label1]
        if _on_axis(axis, t.get_loc()) and label.get_visible() and label.get_text()
    ]
    # SVG coordinates are in points. Measure with an identity transform so
    # the figure's preview DPI does not change the font box.
    width = max((label.get_window_extent(renderer).width for label in labels), default=0)
    gap = (
        font_box(title)[0 if upright else 1]
        + width
        + _title_arm_clearance(major, major.tick2line if right else major.tick1line, policy)
    )
    probe = copy.copy(title)
    probe.set_visible(True)
    probe.set_transform(IdentityTransform())
    probe.set_position((0, 0))
    # Measure the difference between the normal inspector anchor and a
    # baseline anchor for the same rotated text.
    inspector = probe.get_window_extent(renderer)
    probe.set_verticalalignment("baseline")
    baseline = probe.get_window_extent(renderer)
    gap -= _title_cell_shift(title, policy)
    dx, dy = policy["offset_pt"]
    frame = ax.get_position()
    return (
        (frame.x1 if right else frame.x0)
        + (dx + (gap if right else -gap) + baseline.x0 - inspector.x0)
        / (72 * ax.figure.get_figwidth()),
        1
        - (frame.y0 + frame.height / 2)
        + (dy - baseline.y0 + inspector.y0) / (72 * ax.figure.get_figheight()),
    )


def _install_bottom_titles(clearances):
    """Keep Text shaping and editing while attaching its line box to the axis."""
    from matplotlib.text import Text
    from matplotlib.transforms import Affine2D, Bbox

    class BottomTitle(Text):
        use_font_cell = False

        def _get_layout(self, renderer):
            layout = super()._get_layout(renderer)
            if not self.use_font_cell or self.get_va() != "top":
                return layout
            _, rows, _ = layout
            # Use the live font cell and keep Matplotlib's measured advances.
            # Each line has the same pitch regardless of the glyphs in it.
            unit = renderer.points_to_pixels(1)
            ascent, descent = (unit * value for value in font_box(self))
            pitch = 1.1 * (ascent + descent)
            width = max(metrics[0] for _, metrics, *_ in rows)
            height = ascent + descent + (len(rows) - 1) * pitch
            angle = math.radians(self.get_rotation())
            rotation = Affine2D().rotate(angle)
            box = Bbox.from_extents(0, -height, width, 0).rotated(angle)
            factors = {"left": 0, "center": 0.5, "right": 1}
            left = box.x0 + box.width * factors[self.get_ha()]
            top = box.y1
            box = box.translated(-left, -top)
            transform = rotation.translate(-left, -top)
            align = factors[self._get_multialignment()]
            baselines = transform.transform(
                [((width - row[1][0]) * align, -ascent - n * pitch) for n, row in enumerate(rows)]
            )
            # Matplotlib 3.11 groups each baseline pair into a single field.
            if len(rows[0]) == 3:
                lines = [(*row[:2], tuple(xy)) for row, xy in zip(rows, baselines, strict=True)]
                return box, lines, (tuple(transform.transform((0, -height))), (width, height))
            lines = [(*row[:2], *xy) for row, xy in zip(rows, baselines, strict=True)]
            return box, lines, descent

    for ax, policy in clearances.items():
        if "alignment" in policy:
            continue
        original = ax.xaxis.label
        title = BottomTitle(*original.get_position(), text=original.get_text())
        title.update_from(original)
        title.set_rotation_mode(original.get_rotation_mode())
        title.set_figure(original.get_figure())
        ax.xaxis.label = title


def _place_bottom_xlabel(ax, clearance, renderer, extra_row=0, *, automatic_spacing=True):
    """Position the baseline using the live fonts and the near major tick's arm length."""
    from matplotlib.transforms import IdentityTransform, ScaledTranslation

    axis = ax.xaxis
    title = axis.label
    if "\r\n" in title.get_text():
        title.set_text(title.get_text().replace("\r\n", "\n"))
    top_side = axis.get_label_position() == "top"
    explicit_alignment = "alignment" in clearance
    complex_title = title.get_rotation() or "\n" in title.get_text()
    if not title.get_text() or (complex_title if explicit_alignment else top_side):
        return
    major = axis.get_major_ticks(1)[0]
    # Query the formatter through the axis so the labels have their current
    # text. Visible tick marks with empty labels reserve no text height.
    axis.get_majorticklabels()
    labels = [
        label
        for tick in axis.get_major_ticks()
        for label in (tick.label2 if top_side else tick.label1,)
        if _on_axis(axis, tick.get_loc()) and label.get_visible() and label.get_text()
    ]
    rotated_ticks = [label for label in labels if label.get_rotation()]
    # An unresolved inherited face can measure wider than the native text.
    # Keep the normal Matplotlib layout until we resolve the font from Origin.
    # A model that gives the line spacing lays several-line labels out to measure.
    tall = any("\n" in label.get_text() for label in labels)
    if (tall and not getattr(ax.figure, "_tavotto_line_step", None)) or any(
        label.get_fontfamily() == ["sans-serif"] for label in rotated_ticks
    ):
        return

    gap = max((_tick_label_span(label, renderer) for label in labels), default=0)
    gap += extra_row + _title_arm_clearance(
        major, major.tick2line if top_side else major.tick1line, clearance
    )
    # The shared inspector edits a top-aligned Text. Translate its native
    # baseline to that anchor using the same vector font metrics as the SVG.
    probe = copy.copy(title)
    probe.set_visible(True)
    probe.set_verticalalignment("baseline")
    probe.set_transform(IdentityTransform())
    probe.set_position((0, 0))
    if explicit_alignment:
        gap += font_box(title)[1 if top_side else 0]
        gap -= clearance.get("lift_em", 0) * title.get_fontsize()
        bounds = probe.get_window_extent(renderer)
        # Map the native line cell to the live Text anchor. Keep measuring the
        # automatic position while it is dragged so native offset steps round-trip.
        probe.set_verticalalignment(title.get_va())
        shift = bounds.ymin - probe.get_window_extent(renderer).ymin
        dx, dy = clearance["offset_pt"]
        frame = ax.get_position()
        point = (
            frame.x0
            + frame.width * (0.5 + clearance.get("offset_share", 0))
            + dx / (72 * ax.figure.get_figwidth()),
            1
            - (frame.y1 if top_side else frame.y0)
            + ((-gap if top_side else gap) + _title_cell_shift(title, clearance) + dy - shift)
            / (72 * ax.figure.get_figheight()),
        )
        if axis._autolabelpos:
            axis.set_label_coords(point[0], 1 - point[1], transform=ax.figure.transFigure)
        return point, False
    dx, dy = clearance.get("offset_pt", (0, 0))
    # Rotating the native bottom tick labels switches the title's vertical
    # position to automatic layout. Its stored offset is still used at zero rotation.
    fixed_y = "offset_pt" in clearance and bool(rotated_ticks)
    if fixed_y:
        dy = 0
    if complex_title:
        title.use_font_cell = automatic_spacing
    else:
        gap += font_box(title)[0] - probe.get_window_extent(renderer).ymax
    transform = ax.transAxes + ScaledTranslation(
        dx / 72, (-gap - dy) / 72, ax.figure.dpi_scale_trans
    )
    centre = title.get_position()[0] if axis._autolabelpos else 0.5
    if axis._autolabelpos:
        axis.set_label_coords(centre, 0, transform=transform)
    x, y = ax.figure.transFigure.inverted().transform(transform.transform((centre, 0)))
    return (float(x), float(1 - y)), fixed_y


def _shared_control(by_gid, owner, peer, prop):
    for gid, other in ((owner, peer), (peer, owner)):
        element = by_gid[gid]
        covers = element.get("alias_covers") or {}
        covers.setdefault(prop, {}).setdefault(prop, []).append(other)
        element["alias_covers"] = covers
        element["alias_pure"] = sorted(set(element.get("alias_pure", ())) | {prop})


def _shared_pen_aliases(manifest, roles, groups, ownership):
    """Expose visibility and shared column controls through the editor's aliases."""
    from matplotlib.container import BarContainer

    by_gid = {e["gid"]: e for e in manifest["elements"]}
    for (source, prop), members in groups.items():
        if prop != "visible" and not (
            prop in ("alpha", "linewidth")
            and isinstance(ownership["series:" + source], BarContainer)
        ):
            continue
        owner = roles["series:" + source]["primary_gid"]
        if owner not in by_gid:
            continue
        for member, key in members:
            peer = roles["series:" + member]["primary_gid"]
            if key != prop or peer not in by_gid or owner == peer:
                continue
            _shared_control(by_gid, owner, peer, prop)


def _apply_linked_pens(
    groups, intervals, ownership, state, owners, edits, grouped_lines, set_bar_width
):
    """A shared source pen takes the last accepted edit to any of its members."""
    from matplotlib.container import BarContainer, ErrorbarContainer

    by_member = {
        ("series:" + member, prop): source
        for source, members in groups.items()
        for member, prop in members
    }
    line_values, widths = {}, {}
    for edit in edits:
        gid, prop = edit["gid"], edit["prop"]
        role = owners.get(gid)
        if (gid, prop) not in state.applied:
            continue
        if key := by_member.get((role, prop)):
            series = ownership[role]
            if (
                isinstance(series, BarContainer)
                and getattr(state.resolve(gid), "container", None) is not series
            ):
                continue
            source_artist = state.resolve(gid) if role in grouped_lines else series[0]
            value = (
                edit["value"]
                if isinstance(series, ErrorbarContainer)
                # Collection getters return dashes already multiplied by the pen width.
                or prop in ("bar_width", "linestyle")
                or prop == "marker"
                and role in grouped_lines
                else getattr(source_artist, "get_" + prop)()
            )
            # Collection strokes store a single shared width in an array.
            if prop == "linewidth" and not isinstance(value, (int, float)):
                value = float(value[0])
            if prop == "hatchcolor" and edit["value"] == "edge":
                value = "edge"
            if prop == "facecolor":
                if edit["value"] == "none":
                    value = "none"
                elif not isinstance(series, BarContainer):
                    # Collections return RGBA rows. A rectangle takes one brush.
                    value = value[0]
            if prop == "edgecolor" and not isinstance(series, BarContainer):
                from matplotlib.colors import to_hex

                value = to_hex(value[0])
            line_values[key] = value
        elif role in intervals:
            _, caps, bars = ownership[role].lines
            if prop == "linewidth" and bars:
                widths[role] = float(bars[0].get_linewidth()[0])
            elif prop == "cap_thickness" and caps:
                widths[role] = caps[0].get_markeredgewidth()
    for key, value in line_values.items():
        for member, prop in groups[key]:
            series = ownership["series:" + member]
            if isinstance(series, ErrorbarContainer):
                targets = series.get_children()
            elif isinstance(series, BarContainer):
                targets = series.patches
            else:
                targets = series if "series:" + member in grouped_lines else series[:1]
            group = grouped_lines.get("series:" + member, {})
            marker = (
                next(
                    (m for m in group.get("symbols", {}).get("markers", ()) if m["shape"] == value),
                    None,
                )
                if prop == "marker"
                else None
            )
            for artist in targets:
                if marker is not None:
                    from . import chartconnections

                    chartconnections.set_group_shape(artist, marker)
                elif prop == "bar_width":
                    set_bar_width(artist, value)
                else:
                    getattr(artist, "set_" + prop)(value)
                if prop == "markersize":
                    artist.get_transform().invalidate()
    for role, width in widths.items():
        line, caps, bars = ownership[role].lines
        if line is not None:
            line.set_linewidth(width)
        for bar in bars:
            bar.set_linewidth(width)
        for cap in caps:
            cap.set_markeredgewidth(width)


def hide_scale_marks(hidden_scales):
    """Suppress the axis pens, ticks and grids while keeping each title's live layout."""
    from matplotlib.backends.backend_svg import RendererSVG

    for ax, dimensions in hidden_scales.items():
        renderer = RendererSVG(*(ax.figure.get_size_inches() * 72), io.StringIO())
        for dim in dimensions:
            axis = getattr(ax, dim + "axis")
            title = axis.label
            if axis._autolabelpos and title.get_visible() and title.get_text():
                axis._update_label_position(renderer)
                axis.set_label_coords(*title.get_position(), transform=title.get_transform())
            near, far = ("bottom", "top") if dim == "x" else ("left", "right")
            for side in (near, far):
                ax.spines[side].set_visible(False)
            ax.tick_params(
                axis=dim,
                which="both",
                **{
                    near: False,
                    far: False,
                    "label" + near: False,
                    "label" + far: False,
                },
            )
            ax.grid(False, axis=dim, which="both")
            axis.get_offset_text().set_visible(False)


def _apply_binned_ranges(runtime, state, edits, scales):
    """Let the shared handlers resolve both bounds before redrawing a discrete scale."""
    from contextlib import ExitStack

    import numpy as np
    from matplotlib.ticker import FixedLocator

    from .chartmodel import scaled_boundaries

    # A single edit can move the whole range beyond the former maximum.
    # A redraw between setters would make Matplotlib autoscale that temporary
    # inverted pair, overwriting one of the two requested values.
    affected = set()
    for edit in edits:
        if edit["prop"] in ("vmin", "vmax"):
            artist = state.resolve(edit["gid"])
            target = getattr(getattr(artist, "cb", None), "mappable", artist)
            affected.add(getattr(target, "norm", None))
    groups = {}
    for image, bar, spec in scales:
        if image.norm in affected:
            groups.setdefault(image.norm, []).append((image, bar, spec))
    with ExitStack() as stack:
        for norm, members in groups.items():
            stack.enter_context(norm.callbacks.blocked(signal="changed"))
            for image, _, _ in members:
                stack.enter_context(image.callbacks.blocked(signal="changed"))
        warnings = runtime.overrides.apply(state, edits)

    for norm, members in groups.items():
        original = members[0][2]["levels"]
        if (norm.vmin, norm.vmax) != (original[0], original[-1]):
            try:
                levels = scaled_boundaries(original, norm.vmin, norm.vmax)
            except ValueError as exc:
                raise ChartManifestError("chart_manifest_patches_invalid", str(exc)) from exc
            norm.boundaries = np.asarray(levels)
            for image, bar, spec in members:
                if update := getattr(image, "_tavotto_set_levels", None):
                    update(levels)
                if bar is not None:
                    ticks = scale_ticks(spec, levels)
                    bar.locator = FixedLocator(ticks)
        # All artists sharing this norm, including a colourbar and every
        # linked series, now see the same complete limits and colour map.
        norm.callbacks.process("changed")
    return warnings


def scale_ticks(spec, levels):
    """Follow the selected boundary indices or a fixed number of divisions."""
    if count := spec.get("colorbar_tick_count"):
        from .chartmodel import evenly_spaced_ticks

        return evenly_spaced_ticks(levels, count)
    if "colorbar_ticks" in spec:
        slots = dict(zip(spec["levels"], levels, strict=True))
        return [slots[t] for t in spec["colorbar_ticks"]]
    stride = max(1, (len(levels) - 1 + 5) // 6)
    return [*levels[:-1:stride], levels[-1]]


def _sync_tick_pens(ax, pens, applied):
    """Apply the current axis pen to linked marks and labels after all edits."""
    ax.grid_color_edited = (ax.get_gid(), "grid_color") in applied
    for dim, line in pens.items():
        axis = getattr(ax, dim + "axis")
        gid = f"{ax.get_gid()}.{dim}ticks"
        if (gid, "color") not in applied:
            axis.set_tick_params(which="both", labelcolor=line.get_color())
        for level, prefix in (("major", ""), ("minor", "minor_")):
            if (gid, prefix + "mark_color") not in applied:
                axis.set_tick_params(which=level, color=line.get_color())
            if (gid, prefix + "width") not in applied:
                axis.set_tick_params(which=level, width=line.get_linewidth())


def _series_order_edits(edits, gid_roles, orders):
    """Place linked series together using the ordinary artist zorder controls.

    A list records ranks, not absolute zorders relative to spines or legends.
    Keep each group in the data plane between lines (2) and spines (2.5).
    """
    by_role = {}
    for gid, role in gid_roles.items():
        by_role.setdefault(role, []).append(gid)
    ranks = {}
    stacks = []
    for order in orders:
        stack = [[] for _ in order]
        stacks.append(stack)
        owner = {}
        for index, group in enumerate(order):
            for sid in group:
                ids = by_role.get("series:" + sid, [])
                if len(ids) != 1:
                    raise ChartManifestError("chart_manifest_ownership_invalid", "series_order")
                owner[ids[0]] = index
                stack[index].append(ids[0])
        moves = {}
        for patch in edits:
            if patch["prop"] != "zorder" or patch["gid"] not in owner:
                continue
            group = owner[patch["gid"]]
            value = patch["value"]
            if type(value) not in (int, float) or not math.isfinite(value):
                raise ChartManifestError("chart_manifest_patches_invalid", "invalid layer position")
            # Repeated edits to the same band, either edge or its fill are one move.
            moves.pop(group, None)
            moves[group] = min(len(order), max(1, math.floor(value + 0.5)))
        # The document stores the final positions of the explicitly moved
        # groups. Give the other groups the free slots in source order.
        slots = {rank: group for group, rank in moves.items()}
        if len(slots) == len(moves):
            free = iter(i for i in range(len(order)) if i not in moves)
            sequence = [slots[i] if i in slots else next(free) for i in range(1, len(order) + 1)]
        else:
            # Raw batches may request the same position more than once.
            sequence = list(range(len(order)))
            for group, rank in moves.items():
                sequence.remove(group)
                sequence.insert(rank - 1, group)
        positions = {group: rank for rank, group in enumerate(sequence, 1)}
        for gid, index in owner.items():
            rank = positions[index]
            ranks[gid] = (index + 1, rank, len(order), 2 + (rank - 1) / (2 * len(order)))
    present = set()
    for i, edit in enumerate(edits):
        if edit["prop"] == "zorder" and edit["gid"] in ranks:
            present.add(edit["gid"])
            edits[i] = with_patch_value(edit, ranks[edit["gid"]][3])
    for gid, (_, _, _, value) in ranks.items():
        if gid not in present:
            edits.append(make_patch(gid, "zorder", value))
    return ranks, stacks


def _show_series_ranks(manifest, ranks, stacks, state):
    """Display the one-based list positions only after checking the measured artists."""
    seen = set()
    for el in manifest["elements"]:
        gid = el["gid"]
        if gid not in ranks:
            continue
        initial, rank, count, physical = ranks[gid]
        for field in el["editable"]:
            if field["prop"] != "zorder":
                continue
            # The generic numeric field is rounded to one decimal place.
            # Compare the actual artist before exposing a discrete position.
            if state.resolve(gid).get_zorder() != physical:
                raise ChartManifestError("chart_manifest_ownership_invalid", "series_order")
            field.update(layer_order_field(rank, group=field["group"]), min=1, max=count)
            if "value_original" in field:
                field["value_original"] = initial
            seen.add(gid)
    if seen != ranks.keys():
        raise ChartManifestError("chart_manifest_ownership_invalid", "missing ordered series")
    manifest["series_orders"] = stacks
    by_gid = {e["gid"]: e for e in manifest["elements"]}
    for stack in stacks:
        for head, *peers in stack:
            for peer in peers:
                _shared_control(by_gid, head, peer, "zorder")


def _script_spans(text):
    """Older SVG backends packed multiple math glyphs into one positioned tspan."""
    for span in text:
        xs = span.get("x", "").split()
        if len(xs) < 2:
            yield span
            continue
        ys = span.get("y", "").split()
        if len(ys) == 1:
            ys *= len(xs)
        for char, x, y in zip(span.text, xs, ys, strict=True):
            glyph = span.makeelement(span.tag, {**span.attrib, "x": x, "y": y})
            glyph.text = char
            yield glyph


def _font_attributes(path, index, font):
    """The style of this actual face, including a variable font's selected instance."""
    flags = getattr(font.style_flags, "value", font.style_flags)
    # A semibold face can have an OS/2 weight of 600 without FT_STYLE_FLAG_BOLD.
    # Follow the same 600 boundary as the font picker in overrides.
    os2 = font.get_sfnt_table("OS/2") or {}
    weight = os2.get("usWeightClass") or 400
    if flags & 2 and weight < 600:
        weight = 700
    italic = bool(flags & 1)
    if getattr(font.face_flags, "value", font.face_flags) & (1 << 8):  # MULTIPLE_MASTERS
        from fontTools.ttLib import TTFont

        # FreeType encodes a one-based named instance above the collection
        # index. With no instance selected only the default axes are active.
        with TTFont(path, fontNumber=index & 0xFFFF, lazy=True) as table:
            if "fvar" in table:
                axes = table["fvar"]
                instance = index >> 16
                coords = (
                    axes.instances[instance - 1].coordinates
                    if instance
                    else {axis.axisTag: axis.defaultValue for axis in axes.axes}
                )
                if "wght" in coords:
                    weight = coords["wght"]
                if "ital" in coords or "slnt" in coords:
                    italic = bool(coords.get("ital") or coords.get("slnt"))
    return weight, italic


def font_styles(path, index, font):
    weight, italic = _font_attributes(path, index, font)
    return weight >= 600, italic


def supports_font_style(path, index, font, prop, bold, italic):
    """Require the requested styles on the face that actually paints the glyph."""
    from matplotlib import font_manager

    from .facemetadata import font_face_index

    weight, slanted = _font_attributes(path, index, font)
    if (bold and weight < 600) or (italic and not slanted):
        return False
    extra_weight, extra_slant = not bold and weight >= 600, not italic and slanted
    if not (extra_weight or extra_slant):
        return True
    # An unrequested style must be inherent in this family's normal face.
    # Resolve the family even when the drawing pinned the selected file.
    regular = prop.copy()
    regular.set_file(None)
    regular.set_family([font.family_name])
    regular.set_weight("normal")
    regular.set_style("normal")
    try:
        default = font_manager.findfont(regular, fallback_to_default=False)
        ordinary, oblique = _font_attributes(
            default, font_face_index(default), font_manager.get_font(default)
        )
    except (OSError, RuntimeError, ValueError):
        return False
    return (not extra_weight or weight == ordinary) and (not extra_slant or oblique)


def _missing_font_face(text, prop, manifest):
    """Check the file that supplies each glyph, including faces inside a TTC."""
    from matplotlib import font_manager

    weight = prop.get_weight()
    if isinstance(weight, str):
        weight = font_manager.weight_dict.get(weight, 400)
    bold, italic = weight >= 600, prop.get_style() in ("italic", "oblique")
    if not (bold or italic):
        return None
    face = ("bold" if bold else "") + ("italic" if italic else "")
    remaining = {ord(char) for char in text if not char.isspace()}
    for path, index, font in manifest._readable_faces(prop.get_family(), prop.get_file(), prop):
        drawn = {c for c in remaining if font.get_char_index(c)}
        if not drawn:
            continue
        if not supports_font_style(path, index, font, prop, bold, italic):
            return dict(family=font.family_name, face=face)
        remaining -= drawn
        if not remaining:
            return None
    if remaining:
        return dict(family=prop.get_family()[0], face=face)
    return None


@contextmanager
def _check_drawn_faces(manifest):
    """Observe only painted runs, not hidden text or a preliminary measurement."""
    from matplotlib import cbook
    from matplotlib.backends.backend_svg import RendererSVG

    missing = {}
    draw = RendererSVG.draw_text

    @wraps(draw)
    def draw_text(self, gc, x, y, s, prop, angle, ismath=False, mtext=None):
        if not missing and not ismath and s:
            if error := _missing_font_face(s, prop, manifest):
                missing.update(error)
        return draw(self, gc, x, y, s, prop, angle, ismath, mtext)

    with cbook._setattr_cm(RendererSVG, draw_text=draw_text):
        yield missing


def render_scaffold(
    fig,
    ownership: dict,
    frame: dict,
    patches: list[dict],
    *,
    stem: str = "chart",
    salt: str = "tavotto",
    coordinate_space: str = "viewbox-user",
    complete_frame: bool = False,
    check_font_faces: bool = False,
    legend_follow: dict | None = None,
    visibility_titles=(),
    visibility_legends=(),
    frames_over_keys=(),
    gradient_bars=(),
    stroke_sources: dict | None = None,
    mirrored_axis_pens: dict | None = None,
    inherited_tick_inks=(),
    axis_inks=(),
    tick_length_ratios: dict | None = None,
    tick_geometries: dict | None = None,
    binned_scales=(),
    independent_scale_edges: dict | None = None,
    scale_title_gaps: dict | None = None,
    xlabel_clearances: dict | None = None,
    tick_clearances=(),
    date_tick_units=(),
    ylabels: dict | None = None,
    top_xlabels=(),
    font_cells=None,
    guide_labels=(),
    label_tables=None,
    unlabelled_ticks=(),
    row_tables=None,
    open_edges=(),
    panel_ticks=None,
    anchored_edges=None,
    signed_fills=None,
    category_fills=None,
    label_visibility_groups=(),
    alpha_steps: dict | None = None,
    series_orders=(),
    indexed_bars: dict | None = None,
    collapse_hidden_columns=(),
    bar_positions: dict | None = None,
    series_anchors: dict | None = None,
    grouped_lines: dict | None = None,
    linked_line_styles: dict | None = None,
    band_label_groups=(),
    bar_value_labels=(),
    sector_label_inks=(),
    line_label_colors: dict | None = None,
    linked_error_pens: set | None = None,
    grid_strokes=(),
    marker_geometry=(),
    scatter_orders=(),
    bar_orders=(),
    column_symbols=(),
    relative_marker_edges=(),
    mean_marker_groups=(),
    range_views=(),
    shared_x_ranges=(),
    translated_range=None,
    hidden_data_artists=(),
    empty_bars=(),
    hidden_scales=None,
    face_edges: list | None = None,
    bar_fills: list | None = None,
    outline_text: bool = False,
) -> dict:
    """全新 scaffold Figure + 完整 patch 列表 → 配对 SVG/native manifest。

    ownership 的值为实际 Artist、Container 或显式成员列表；每个对象只归一个
    ``axes:id`` / ``series:id`` / ``colorbar:id`` / ``legend:id`` / ``text:id`` /
    ``figure:id``。轴家具隐式跟轴，其他对象必须明确声明。角色、原始输入 gid、
    原生 editable gid、实际 SVG id 分开返回；SVG id 不授予后代所有权。

    ``legend_follow``（N4，可选）：声明式 legend 合同的显式指认——
    ``{"legend:<id>": ["series:<id>" | None, …]}``，列表按新图例的条目位置给出
    每项跟随的系列（None = custom）。instrument 之后、manifest/patch 之前落进
    条目模型，判据主语是**用户指认**而不是指纹猜测。

    无法在当前 scaffold 找到的完整 patch（包括原场景未拥有对象）稳定拒绝，
    不能为了预览静默丢弃。setter/identity 失败由 warnings 与 unrestored 显式
    返回，调用方须在接受编辑前处理。函数会修改传入 Figure，只用于新建图。
    """
    from matplotlib import rc_context
    from matplotlib.artist import Artist
    from matplotlib.container import Container

    from tavotto.engine.bridgeboot import load_render_modules
    from tavotto.rendercore.svgcheck import parse_svg, strip_matplotlib_doctype

    vb, scene_size, scene_map = _frame(frame)
    if coordinate_space not in ("viewbox-user", "scene-viewport-pt"):
        raise ChartManifestError("chart_manifest_frame_invalid", "coordinate_space")
    runtime = load_render_modules()
    # 早先的存档里，只藏 / 只改第一根柱时图例跟着它（chartlooks）
    runtime.overrides.legendmodel.LegendEntries.follow_bar_group = staticmethod(
        lambda: chartlooks.applies("bar_legend_group")
    )
    canonical, dropped = runtime.patchspec.canonicalize_with_diagnostics(patches)
    if dropped:
        raise ChartManifestError("chart_manifest_patches_invalid", dropped[0]["reason"])
    from .axestraversal import ordered_axes

    opposite_spines = {}
    if anchored_edges:
        directions = {(p["gid"], p["prop"]): p["value"] for p in canonical}
        for index, ax in enumerate(ordered_axes(fig)[0]):
            for dim, pens in anchored_edges.get(ax, {}).items():
                near, far, other = ("bottom", "top", "y") if dim == "x" else ("left", "right", "x")
                reversed_axis = directions.get(
                    (f"axes_{index}", "invert_" + other), getattr(ax, other + "axis").get_inverted()
                )
                sides = (far, near) if reversed_axis else (near, far)
                for bound, side in zip(("lower", "upper"), sides, strict=True):
                    pen = pens[bound]
                    spine = ax.spines[side]
                    spine.set_visible(pen["visible"])
                    spine.set_edgecolor(pen["color"])
                    spine.set_linewidth(pen["linewidth"])
                    if "labels" in pen:
                        source_side = near if bound == "lower" else far
                        ax.tick_params(
                            axis=dim, which="major", **{"label" + source_side: pen["labels"]}
                        )
                if reversed_axis:
                    # Marks inherit the bound's pen even after the bound
                    # moves to the opposite edge of the displayed frame.
                    opposite_spines[ax.spines[near]] = ax.spines[far]
                    opposite_spines[ax.spines[far]] = ax.spines[near]
                    axis = getattr(ax, dim + "axis")
                    for level in ("major", "minor"):
                        tick = getattr(axis, "get_" + level + "_ticks")(1)[0]
                        ax.tick_params(
                            axis=dim,
                            which=level,
                            **{
                                near: tick.tick2line.get_visible(),
                                far: tick.tick1line.get_visible(),
                                "label" + near: tick.label2.get_visible(),
                                "label" + far: tick.label1.get_visible(),
                            },
                        )
                    axis.set_label_position(far)
    if xlabel_clearances:
        _install_bottom_titles(xlabel_clearances)
    claims, inputs = _claims(fig, ownership, Container, Artist)
    state = runtime.overrides.FigState(fig)
    if stroke_sources:
        state.stroke_sources.update(stroke_sources)
    runtime.manifest.instrument(state)
    if legend_follow:
        _apply_legend_follow_contract(ownership, state, legend_follow)
    gid_roles = _owners(state, claims, runtime)
    pending_tick_labels = set()
    inactive = {
        "series:" + sid: {"capsize", "cap_thickness"}
        | ({"alpha"} if anchor["band_fill"] == "none" else set())
        for sid, anchor in (series_anchors or {}).items()
        if "band_fill" in anchor
    }
    for patch in canonical:
        gid = patch["gid"]
        if patch["prop"] in inactive.get(gid_roles.get(gid), ()):
            raise ChartManifestError("chart_manifest_target_unowned", gid)
        if gid not in gid_roles:
            # 原生 index 也有容器已消费成员、色条语义身份等别名；按实际对象
            # 资格核对，不能把合法全量 patch 当作缺失目标丢掉。
            artist = state.resolve(gid)
            if artist is not None and (
                id(artist) in claims
                or any(el["artist"] is artist and el["gid"] in gid_roles for el in state.elements)
            ):
                continue
            # 原生动态刻度标签：范围/定位器 patch 后才出现，沿用其唯一 gid 语法。
            match = runtime.tickmodel.TICKLABEL_GID.match(gid)
            axis_gid = f"axes_{match[1]}" if match else None
            if axis_gid not in gid_roles:
                raise ChartManifestError("chart_manifest_target_unowned", gid)
            pending_tick_labels.add(gid)
    # canonical 只用于输入校验/资格核对。应用顺序仍是原请求完整列表。
    # Derived values replace entries in this local list. Large arrays inside
    # unaffected overrides remain read-only and need no recursive copy.
    edits = list(patches)
    scale_defaults = {}
    for index, ax in enumerate(fig.axes):
        for dim in ("x", "y"):
            axis = getattr(ax, dim + "axis")
            if defaults := getattr(axis, "_tavotto_scale_defaults", None):
                scale_defaults[axis] = defaults
                edits = defaults.scale_edits(edits, f"axes_{index}", dim, axis)
        if getattr(ax, "_rulers", None):
            from .chartmodel import linked_ruler_edits

            edits = list(linked_ruler_edits(edits, f"axes_{index}", expand=True))
        if rim := (getattr(ax, "_angular_ticks", None) or {}).get("rim"):
            from .chartmodel import linked_arc_edits

            edits = list(linked_arc_edits(edits, f"axes_{index}", rim["minor_ratio"], expand=True))
    if mirrored_axis_pens:
        # Apply shared properties through the ordinary override path, so the
        # inspector and the rendered stroke report the same accepted value.
        partners = {}
        for ax, pens in mirrored_axis_pens.items():
            gid = f"axes_{fig.axes.index(ax)}"
            for dim in pens:
                near, far = ("bottom", "top") if dim == "x" else ("left", "right")
                for prop in ("color", "linewidth"):
                    left, right = f"spine_{near}_{prop}", f"spine_{far}_{prop}"
                    partners[gid, left], partners[gid, right] = right, left
        linked = []
        for edit in edits:
            linked.append(edit)
            if partner := partners.get((edit["gid"], edit["prop"])):
                linked.append({**edit, "prop": partner})
        edits = linked
    if series_orders:
        ranks, stacks = _series_order_edits(edits, gid_roles, series_orders)
    if alpha_steps:
        from tavotto.engine.chartmodel import opacity_level

        for i, edit in enumerate(edits):
            steps = alpha_steps.get(gid_roles.get(edit["gid"]))
            value = edit["value"]
            if (
                edit["prop"] == "alpha"
                and steps
                and type(value) in (int, float)
                and 0 <= value <= 1
            ):
                edits[i] = with_patch_value(edit, opacity_level(value, steps) / steps)
    range_edits = []
    if translated_range:
        from .chartregions import translated_range_edits

        range_edits = translated_range_edits(*translated_range, edits)
        edits.extend(range_edits)
    if shared_x_ranges:
        from .chartregions import shared_x_edits

        range_edits = shared_x_edits(shared_x_ranges, edits)
        edits.extend(range_edits)
    for _, bar, _ in binned_scales:
        if bar is not None and bar.ax in (independent_scale_edges or {}):
            runtime.overrides.colorbarmodel.keep_tick_sides_on_update(bar)
    if binned_scales and any(e["prop"] in ("vmin", "vmax") for e in edits):
        warnings = _apply_binned_ranges(runtime, state, edits, binned_scales)
    else:
        warnings = runtime.overrides.apply(state, edits)
    if range_views:
        from .chartregions import constrain_range_heights, follow_range_views

        # Axis layout can change in this same transaction. Use its settled frame.
        if fixed := constrain_range_heights(range_views, edits, state):
            warnings = runtime.overrides.apply(state, [*edits, *fixed])
        range_edits = follow_range_views(range_views, state)
    for axis, defaults in scale_defaults.items():
        defaults.apply_break(axis, (tick_geometries or {}).get(axis, {}))
    # Updating a mappable or the ends of its colour bar can reset the
    # locator after the tick editor ran. Apply the shared tick model to the
    # final boundaries, regardless of the order of the overrides.
    for image, bar, spec in binned_scales:
        if bar is not None and state.applied:
            from matplotlib.ticker import FixedLocator

            dim = "x" if bar.orientation == "horizontal" else "y"
            original = scale_ticks(spec, image.norm.boundaries.tolist())
            runtime.tickmodel.replay_tick_model(bar.ax, dim, state, FixedLocator(original))
    scale_font_sizes = {}
    for ax in ordered_axes(fig)[0]:
        # A native scale can supply a family directly, bypassing font overrides.
        # Apply the shared fallback to the final text before measuring it.
        if runtime.manifest._CJK_CHAR.search(ax.title.get_text()):
            runtime.overrides.ensure_text_fallback(ax.title)
        if layout_scale := getattr(ax, "_tavotto_scale_layout", None):
            if (size := layout_scale(state.applied)) is not None:
                scale_font_sizes[ax.get_gid()] = size
        if pens := getattr(ax, "_tavotto_tick_pens", None):
            _sync_tick_pens(ax, pens, state.applied)
        # Earlier projected charts stored the depth font on the ordinate. Inherit
        # only the attributes absent from this replay, independent of patch order.
        if source := getattr(getattr(ax, "zaxis", None), "_tavotto_font_source", None):
            template = source.get_major_ticks(1)[0].label1
            gid = f"{ax.get_gid()}.zticks"
            if (gid, "fontsize") not in state.applied:
                ax.zaxis.set_tick_params(labelsize=template.get_fontsize())
            if (gid, "fontfamily") not in state.applied:
                ax.zaxis.set_tick_params(labelfontfamily=template.get_fontfamily())
    if label_visibility_groups:
        membership = {
            label: index for index, group in enumerate(label_visibility_groups) for label in group
        }
        visibility = {}
        for patch in edits:
            gid = patch["gid"]
            if patch["prop"] == "visible" and (gid, "visible") in state.applied:
                group_index = membership.get(state.resolve(gid))
                if group_index is not None:
                    visibility[group_index] = patch["value"]
        for index, group in enumerate(label_visibility_groups):
            if index in visibility:
                for label in group:
                    label.set_visible(visibility[index])
    if category_fills:
        from . import chartbars

        changed_roles = set()
        for edit in edits:
            gid, prop = edit["gid"], edit["prop"]
            role = gid_roles.get(gid)
            if role in category_fills and prop == "facecolor" and (gid, prop) in state.applied:
                changed_roles.add(role)
                slots, colors = category_fills[role]
                # Work on the renderer's palette copy, preserving the bound model.
                for index in chartbars.palette_targets(
                    gid, gid.partition(".bar_")[0], slots, len(colors)
                ):
                    colors[index] = edit["value"]
        for role in changed_roles:
            slots, colors = category_fills[role]
            for slot, bar in zip(slots, ownership[role].patches, strict=True):
                bar.set_facecolor(colors[slot])
    if signed_fills:
        from . import chartbars

        paints = {}
        for edit in edits:
            gid, prop = edit["gid"], edit["prop"]
            role = gid_roles.get(gid)
            if role not in signed_fills or prop != "facecolor" or (gid, prop) not in state.applied:
                continue
            original, values = signed_fills[role]
            ink = paints.setdefault(role, dict(original))
            for sign in chartbars.sign_targets(gid, gid.partition(".bar_")[0], values):
                ink[sign] = edit["value"]
        for role, ink in paints.items():
            for bar in ownership[role].patches:
                bar.set_facecolor(ink["positive" if bar.get_height() >= 0 else "negative"])
    if bar_fills:
        from tavotto.engine import chartbars

        explicit_faces = set()
        for gid, prop in state.applied:
            if prop in ("facecolor", "color"):
                target = state.resolve(gid)
                explicit_faces.add(id(getattr(target, "container", target)))
        for container, style in bar_fills:
            for bar in container.patches:
                chartbars.apply_fill(
                    bar, style, id(container) in explicit_faces or id(bar) in explicit_faces
                )
    if face_edges:
        explicit = set()
        for gid, prop in state.applied:
            if prop == "edgecolor":
                target = state.resolve(gid)
                explicit.add(id(getattr(target, "container", target)))
        for container in face_edges:
            if id(container) not in explicit:
                for bar in container.patches:
                    if id(bar) not in explicit:
                        bar.set_edgecolor(bar.get_facecolor())
    if grouped_lines:
        # Capture accepted values before updating any sibling. Two independent
        # inspector rows may have edited the same native slot in one replay.
        slot_edits = {}
        for edit in edits:
            gid, prop = edit["gid"], edit["prop"]
            role = gid_roles.get(gid)
            if (
                role not in grouped_lines
                or prop not in ("linewidth", "color", "markersize", "marker")
                or (
                    prop == "marker" and "fixed_shape" not in grouped_lines[role].get("symbols", {})
                )
                or (prop == "markersize" and "symbols" not in grouped_lines[role])
                or (gid, prop) not in state.applied
            ):
                continue
            line = state.resolve(gid)
            members = ownership[role]
            if line in members:
                slot = (
                    members.index(line) % len(grouped_lines[role]["colors"])
                    if prop == "color"
                    else None
                )
                slot_edits[role, prop, slot] = getattr(line, "get_" + prop)()
        for (role, prop, slot), value in slot_edits.items():
            members = ownership[role]
            targets = (
                members if slot is None else members[slot :: len(grouped_lines[role]["colors"])]
            )
            marker = None
            if prop == "marker":
                options = grouped_lines[role]["symbols"]["markers"]
                marker = next((m for m in options if m["shape"] == value), None)
            for line in targets:
                if marker is not None:
                    from . import chartconnections

                    chartconnections.set_group_shape(line, marker)
                else:
                    getattr(line, "set_" + prop)(value)
                if prop == "markersize":
                    line.get_transform().invalidate()
    for ax, pens in (mirrored_axis_pens or {}).items():
        gid = f"axes_{fig.axes.index(ax)}"
        for dim, pen in pens.items():
            sides = ("bottom", "top") if dim == "x" else ("left", "right")
            source = sides[0] if pen["source"] == "near" else sides[1]
            axis = getattr(ax, dim + "axis")
            for level in pen["tick_widths"]:
                width = "width" if level == "major" else "minor_width"
                if (gid + "." + dim + "ticks", width) not in state.applied:
                    axis.set_tick_params(which=level, width=ax.spines[source].get_linewidth())
    if axis_inks:
        from . import chartbars

        chartbars.apply_axis_inks(axis_inks, state.applied)
    for ax, dim, level, spine, attr in inherited_tick_inks:
        gid = f"axes_{fig.axes.index(ax)}.{dim}ticks"
        if attr == "labelcolor":
            prop = "color"
        else:
            prop = "mark_color" if level == "major" else "minor_mark_color"
        if (gid, prop) not in state.applied:
            source = opposite_spines.get(spine, spine)
            ax.tick_params(axis=dim, which=level, **{attr: source.get_edgecolor()})
    if mean_marker_groups:
        from . import chartmeanmarkers

        chartmeanmarkers.sync(mean_marker_groups, state, edits)
    if linked_line_styles or linked_error_pens:
        _apply_linked_pens(
            linked_line_styles or {},
            linked_error_pens or set(),
            ownership,
            state,
            gid_roles,
            edits,
            grouped_lines or {},
            runtime.overrides._bar_width_set,
        )
    if column_symbols or marker_geometry:
        from . import chartconnections

        for line, profiles in column_symbols:
            chartconnections.apply_marker_geometry(
                line,
                profiles,
                column_top=True,
                keep_pen=(line.get_gid(), "markeredgewidth") in state.applied,
            )
        for line, markers in marker_geometry:
            chartconnections.apply_marker_geometry(line, markers)
    for line, ratio in relative_marker_edges:
        line.set_markeredgewidth(line.get_markersize() * ratio)

    if panel_ticks:
        from . import chartbars

        for ax, (ticks, levels, strip) in panel_ticks.items():
            chartbars.panel_ticks(ax, ticks, levels)
            if strip:
                chartbars.sync_panel_strip(ax, strip, state.applied, edits)
    if row_tables:
        from . import chartbars

        for ax, table in row_tables.items():
            chartbars.place_row_headers(ax, table)
            if chartlooks.applies("interval_rows"):
                chartbars.blank_row_tick_ink(ax)
    for ax in open_edges:
        # Grouped rows leave the edge where the axis starts unruled.
        start = min(ax.get_ylim())
        for tick, at in zip(ax.yaxis.get_minor_ticks(), ax.yaxis.get_minorticklocs(), strict=False):
            if abs(at - start) < 1e-9:
                tick.gridline.set_visible(False)
    if bar_value_labels:
        from . import chartbars

        for note, bar in bar_value_labels:
            label = ownership["text:" + note["id"]]
            chartbars.position_value_label(label, note, bar, state.applied)
    for label, wedge, ink_for in sector_label_inks:
        if (label.get_gid(), "color") not in state.applied:
            label.set_color(ink_for(wedge.get_facecolor()))
    for labels in band_label_groups:
        # Text and visibility are per member. A group pen has one effective
        # value per property, following the last applied edit to any member.
        by_gid = {label.get_gid(): label for label in labels}
        latest = {}
        for edit in edits:
            gid, prop = edit["gid"], edit["prop"]
            if (
                gid in by_gid
                and (gid, prop) in state.applied
                and prop in ("fontsize", "weight", "color", "bbox_visible")
            ):
                latest[prop] = by_gid[gid]
        for prop, source in latest.items():
            read, apply = runtime.overrides.HANDLERS["text", prop]
            value = read(source)
            for label in labels:
                apply(label, value)
        if "color" not in latest:  # automatic ink keeps following its curve's colour edits
            for label in labels:
                if label.ink_line is not None:
                    label.set_color(label.ink_line.get_color())
    if line_label_colors:
        explicit = {gid_roles.get(gid) for gid, prop in state.applied if prop == "color"}
        for role, line in line_label_colors.items():
            if role not in explicit:
                ownership[role].set_color(line.get_color())
    conditional_keys = legend_follow and any(
        isinstance(source, dict) and "when_hidden" in source
        for sources in legend_follow.values()
        for source in sources
    )
    if conditional_keys:
        # Linked appearance controls have now reached every member of the group.
        _apply_legend_follow_contract(ownership, state, legend_follow, conditional_only=True)
    if (
        signed_fills
        or category_fills
        or bar_fills
        or face_edges
        or linked_line_styles
        or grouped_lines
        or marker_geometry
        or conditional_keys
    ) and legend_follow:
        runtime.overrides.legendmodel.sync_legends(state)
        if bar_fills:
            _restore_bar_key_opacity(ownership, legend_follow, bar_fills, explicit_faces)
    for axis, candidates in visibility_titles:
        # Title layout can replace the Text artist before instrumentation.
        label = axis.label
        if (label.get_gid(), "text") not in state.applied:
            for plot, caption in candidates:
                if runtime.overrides.legendmodel.source_visible(plot):
                    label.set_text(caption)
                    break
    # Figure notes are literal by default. Parse only the bounded script
    # runs of a native caption or an edit that round-trips through its reader.
    from .chartmodel import literal_dollars

    # An editor writes a typed dollar sign as ``\$``; such a note shows the sign alone.
    for (gid, prop), value in state.applied.items():
        if prop == "text" and gid.startswith("fig.texts_") and isinstance(value, str):
            if literal_dollars(value) and chartlooks.applies("literal_dollars"):
                state.resolve(gid).set_parse_math(True)
    scripted_notes = set()
    for (gid, prop), value in state.applied.items():
        if (
            prop == "text"
            and gid.startswith("fig.texts_")
            and isinstance(value, str)
            and "$" in value
        ):
            from . import origintext

            original = state.originals.get((gid, prop))
            if isinstance(original, str) and (label := origintext.scripted_caption(original)):
                if value == label.text or origintext.native_script_edit(value):
                    state.resolve(gid).set_parse_math(True)
                    scripted_notes.add(gid)
    _space_lines(fig)
    complete_legends = {}
    for key in visibility_legends:
        # Use the declared source identities, not the labels or display order.
        # Do this after shared pens, before any layer-level masking.
        leg = ownership["legend:" + key]
        if size := runtime.overrides.legendmodel.follow_visibility(leg, state):
            complete_legends[leg.get_gid()] = list(size)
    effective_widths, width_fields = [], {}
    if indexed_bars and (collapse_hidden_columns or any(e["prop"] == "bar_width" for e in edits)):
        from tavotto.engine import chartbars

        effective_widths, width_fields = chartbars.apply_cluster_widths(
            indexed_bars,
            ownership,
            state,
            gid_roles,
            edits,
            bar_positions,
            collapse_hidden_columns=collapse_hidden_columns,
            source_visible=runtime.overrides.legendmodel.source_visible,
        )
    # Missing bars and layers with data display off retain their slots and keys.
    # Apply these masks only after resolving the series layout and legend.
    for artist in hidden_data_artists:
        artist.set_visible(False)
    # The series inspector normally samples its first rectangle. Keep the
    # display switch independent of a zero/missing first cell, even when
    # every cell is empty. A "show series" edit must never draw those edges.
    series_fields = {}
    if empty_bars:
        for el in state.elements:
            if (
                el["role"] == "bar_series"
                and (bars := el["artist"].artists)
                and bars[0] in empty_bars
            ):
                series_fields[el["gid"], "visible"] = visibility_field(bars[0].get_visible())
        for bar in empty_bars:
            bar.set_visible(False)
    if series_anchors:
        from tavotto.engine import chartbars

        chartbars.follow_series_anchors(
            series_anchors,
            ownership,
            {gid_roles.get(gid) for gid, prop in state.applied if prop == "color"},
            {gid_roles.get(gid) for gid, prop in state.applied if prop == "points_frac"},
        )
    for axis, positions, step in unlabelled_ticks:
        _extend_unlabelled_ticks(axis, positions, step)
    for axis, unit in date_tick_units:
        _anchor_date_ticks(axis, unit, tick_geometries[axis]["length_scale"])
    for axis, clearance in tick_clearances:
        if clearance.get("anchor") in ("source", "shift", "baseline", "label"):
            continue  # 次刻度臂长定下来之后再摆。
        if clearance.get("anchor") == "auto":
            _anchor_bottom_ticks(axis, clearance)
            continue
        tick = axis.get_major_ticks(1)[0]
        line = tick.tick2line if tick.label2.get_visible() else tick.tick1line
        distance = _arm_clearance(tick, line, clearance)
        axis.set_tick_params(which="major", pad=distance - tick.get_tick_padding())
    title_anchors = {}
    for ax, (gap, pen) in (scale_title_gaps or {}).items():
        gid = ax.title.get_gid()
        if pen is not None:
            gap += (ax.spines["outline"].get_linewidth() - pen) / 2
        anchor = place_scale_title(ax, gap, pinned=(gid, "pos_frac") in state.applied)
        if anchor is not None:
            # The colourbar locator can still shrink the mesh for the
            # endcaps at draw time. Keep a dragged title in page coordinates.
            ax.title.set_transform(fig.transFigure)
            runtime.overrides._place_text(ax.title, state.applied[gid, "pos_frac"])
            title_anchors[gid] = anchor
    # Matplotlib resets both markers to the common pen when tick_params changes
    # just length, width or padding. Keep the independent properties after replay.
    for ax, edges in (independent_scale_edges or {}).items():
        dim = "x" if "top" in edges else "y"
        tick_gid = f"{ax.get_gid()}.{dim}ticks"
        changed = {prop for gid, prop in state.applied if gid == tick_gid}
        apply_colorbar_edge_marks(ax, edges, changed, state.applied)
        if state.applied.get((tick_gid, "visible")) is False and any(
            edge["labels"] for edge in edges.values()
        ):
            # A bound scale keeps its labelled side even when all its
            # numbers are switched off. Its grid can offer Show in the tree.
            getattr(ax, dim + "axis")._tavotto_grid_locator_fields = {"visible"}
    if tick_length_ratios:
        # Read the actual major marker after replay. A direct minor-length edit
        # takes precedence over a source's automatic per-arm size relationship.
        for ax, ratios in tick_length_ratios.items():
            for dim, ratio in ratios.items():
                gid = f"{ax.get_gid()}.{dim}ticks"
                if (gid, "minor_length") not in state.applied:
                    axis = getattr(ax, dim + "axis")
                    apply_minor_tick_ratio(axis, ratio, (tick_geometries or {}).get(axis, {}))
    # 改刻度参数会把文字的位置复位，所以排在最后。
    for axis, clearance in tick_clearances:
        if clearance.get("anchor") == "source":
            _anchor_source_ticks(axis, clearance)
        elif clearance.get("anchor") == "label":
            _anchor_labels(axis, clearance)
        elif clearance.get("anchor") == "baseline":
            _anchor_baselines(
                axis, clearance["below_pt"], clearance["right_pt"], clearance["align"]
            )
        elif clearance.get("anchor") == "shift":
            _shift_tick_labels(axis, clearance["shift_em"])
    for line, label in guide_labels:
        line.place_caption(label, state.applied)
    fixed_title_y = []
    for label, (x, y, edge, base, attachment) in (font_cells or {}).items():
        if attachment:
            # Only the anchor follows the axes. Label offsets and the distance
            # to the baseline remain physical lengths when the axes resize.
            host, before, anchor = attachment
            after = host.get_position()
            x += after.x0 - before.x0 + anchor["x"] * (after.width - before.width)
            y -= after.y0 - before.y0 + anchor["y"] * (after.height - before.height)
        if base:
            from .chartmodel import ternary_base_clearance, tick_mark_arms

            axis, unit = base
            tick = axis.get_major_ticks(1)[0]
            direction = tick.get_tickdir()
            arm = tick.tick1line.get_markersize() / tick_mark_arms(direction)
            outside = tick.tick1line.get_visible() and direction in ("out", "inout")
            y += ternary_base_clearance(tick.label1.get_size(), arm, outside, unit) / (
                72 * fig.get_figheight()
            )
        ascent, descent = font_box(label)
        baseline = y + (ascent if edge == "top" else -descent) / (72 * fig.get_figheight())
        gid = label.get_gid()
        title_anchors[gid] = [x, baseline]
        if (gid, "pos_frac") not in state.applied:
            label.set_position((x, 1 - baseline))
    if xlabel_clearances or top_xlabels or ylabels or label_tables:
        from matplotlib.backends.backend_svg import RendererSVG

        renderer = RendererSVG(*scene_size, io.StringIO())
        for ax, policy in (ylabels or {}).items():
            point = _ylabel_anchor(ax, policy, renderer)
            if point is not None:
                title_anchors[ax.yaxis.label.get_gid()] = point
                if ax.yaxis._autolabelpos:
                    ax.yaxis.set_label_coords(
                        point[0], 1 - point[1], transform=ax.figure.transFigure
                    )
        table_heights = {}
        for ax, (inner, padding_em) in (label_tables or {}).items():
            major = ax.xaxis.get_major_ticks(1)[0]
            labels = inner.xaxis.get_ticklabels()
            arm = major.get_tick_padding() if major.tick1line.get_visible() else 0
            pad = major.get_pad()
            inset = padding_em * max((label.get_fontsize() for label in labels), default=0)
            inner.tick_params(axis="x", which="major", pad=pad + arm + inset)
            height = inset + max((_tick_label_span(label, renderer) for label in labels), default=0)
            table_heights[ax] = height
            ax.tick_params(axis="x", which="major", pad=pad + height)
        for ax, clearance in (xlabel_clearances or {}).items():
            gid = ax.xaxis.label.get_gid()
            if placement := _place_bottom_xlabel(
                ax,
                clearance,
                renderer,
                table_heights.get(ax, 0),
                automatic_spacing=(gid, "linespacing") not in state.applied,
            ):
                point, fixed_y = placement
                title_anchors[gid] = point
                if fixed_y:
                    fixed_title_y.append(gid)
        dragged_titles = {state.index.get(gid) for gid, prop in state.applied if prop == "pos_frac"}
        for ax, axis, title, clearance in top_xlabels:
            if title not in dragged_titles:
                _place_top_xlabel(ax, axis, title, clearance, renderer)
    # Tick labels are indexed on the edited locator. Resolve them after its
    # replay, still requiring ownership of their parent before any patch runs.
    for gid in pending_tick_labels:
        if state.resolve(gid) is None:
            raise ChartManifestError("chart_manifest_target_unowned", gid)
    if grid_strokes:
        from . import chartconnections

        chartconnections.apply_grid_strokes(grid_strokes)
    if hidden_scales:
        hide_scale_marks(hidden_scales)
    runtime.manifest.prepare_preview(state)
    if tick_geometries:
        scale_tick_marks(tick_geometries)
    gid_roles = _owners(state, claims, runtime)
    if gradient_bars:
        from . import chartgradient

        for _, handle, gid in chartgradient.bar_swatches(ownership, gradient_bars):
            handle.set_gid(gid)
    key_layers = {}
    for key in frames_over_keys:
        legend = ownership["legend:" + key]
        if layers := runtime.overrides.legendmodel.frame_key_ids(
            legend, lambda: chartlooks.applies("legend_fill")
        ):
            key_layers[legend.get_gid()] = layers
    members = _svg_members(state, gid_roles, runtime)
    stream = io.BytesIO()
    fonttype = "path" if outline_text else "none"
    with rc_context({"svg.fonttype": fonttype, "svg.hashsalt": salt, "savefig.bbox": None}):
        with runtime.manifest.capture_preview_manifest(state, stem) as measured:
            check = _check_drawn_faces(runtime.manifest) if check_font_faces else nullcontext()
            with check as missing:
                fig.savefig(stream, format="svg", metadata={"Date": None, "Creator": None})
            manifest = measured()
            render_frame = None
            if complete_frame:
                from matplotlib.transforms import Bbox

                from tavotto.engine import chartframe

                if coordinate_space != "scene-viewport-pt":
                    raise ChartManifestError("chart_manifest_frame_invalid", "complete_frame_space")
                ink = next(
                    (e.get("ink_bbox") for e in manifest["elements"] if e["gid"] == "figure"), None
                )
                render_frame = chartframe.from_ink(scene_size, ink)
                left, top, width, height = render_frame["rect_pt"]
                box = Bbox.from_bounds(
                    left / 72, (scene_size[1] - top - height) / 72, width / 72, height / 72
                )
                with runtime.manifest.pathgeom.measured_output_frame(fig, box):
                    manifest = measured()
    # When the first bar has its own brush, sampling it no longer tells us
    # what the series controls. Keep the applied series pen or its original.
    for gid, prop in state.applied:
        if not gid.endswith(".bar_0") or prop not in ("facecolor", "edgecolor", "visible"):
            continue
        role = gid_roles.get(gid)
        if prop == "facecolor" and (role in (category_fills or ()) or role in (signed_fills or ())):
            continue
        if (gid, prop) in state.original_values:
            key = gid.removesuffix(".bar_0"), prop
            value = state.applied.get(key, state.original_values[gid, prop])
            if prop == "visible":
                series_fields[key] = visibility_field(value)
            else:
                (series_fields[key],) = bar_paint_fields({prop: runtime.overrides.to_hex(value)})
    if series_fields or width_fields or inactive:
        for el in manifest["elements"]:
            if blocked := inactive.get(gid_roles.get(el["gid"])):
                el["editable"] = [field for field in el["editable"] if field["prop"] not in blocked]
            if el["role"] != "bar_series":
                continue
            gid = el["gid"]
            width = width_fields.get(gid_roles.get(gid))
            for field in el["editable"]:
                if replacement := series_fields.get((gid, field["prop"])):
                    field.update(replacement)
                elif field["prop"] == "bar_width" and width:
                    scale, maximum = width
                    if scale != 1:
                        measured_width = state.resolve(gid).artists[0].get_width()
                        field.update(bar_width_field(measured_width, display_scale=scale))
                    if maximum > 0:
                        field["max"] = maximum
                        field["min"] = min(field["min"], maximum)
    # SVG 的最终 draw 可以增加刻度；原生 measured 同步的是最终登记表。
    gid_roles = _owners(state, claims, runtime)
    fragment = strip_matplotlib_doctype(stream.getvalue())
    svg = parse_svg(fragment)
    marker_runs, moved_bars = {}, set()
    if scatter_orders or bar_orders:
        from . import chartmarkerorder

        marker_runs = chartmarkerorder.paint(svg, scatter_orders)
        moved_bars = chartmarkerorder.paint_bars(svg, bar_orders)
        for gid, runs in marker_runs.items():
            members[gid_roles[gid]].extend(runs[1:])
    # Cells that meet (chartcells) must not be antialiased apart by SVG viewers.
    hard = {
        artist.get_gid()
        for ax in fig.axes
        for artist in ax.collections
        if getattr(artist, "touching", False) and artist.get_gid()
    }
    if key_layers or scripted_notes or hard or marker_runs or moved_bars:
        from xml.etree import ElementTree as ET

        # Keep matplotlib's measured boxes and the live series bindings. Only
        # the vector paint order differs: keys, then frame, then captions.
        for group in svg.iter():
            if group.get("id") in hard:
                group.set("shape-rendering", "crispEdges")
            if group.get("id") in scripted_notes:
                for text in group.findall(".//{*}text"):
                    text[:] = list(_script_spans(text))
            if layers := key_layers.get(group.get("id")):
                frame_id, keys = layers
                children = list(group)
                frame = next((el for el in children if el.get("id") == frame_id), None)
                if frame is None:
                    raise ChartManifestError("chart_manifest_ownership_invalid", "legend_frame")
                handles = [el for el in children if el.get("id") in keys]
                others = [el for el in children if el.get("id") not in keys]
                index = others.index(frame)
                group[:] = [*others[:index], *handles, *others[index:]]
        fragment = ET.tostring(svg, encoding="utf-8")
    svg_ids = {el.attrib["id"] for el in svg.iter() if "id" in el.attrib}
    fragment_vb = [float(v) for v in svg.attrib["viewBox"].split()]
    fx, fy, fw, fh = fragment_vb
    sx, sy = vb[2] / fw, vb[3] / fh
    fragment_map = [sx, 0.0, 0.0, sy, vb[0] - fx * sx, vb[1] - fy * sy]
    if coordinate_space == "scene-viewport-pt":
        from tavotto.svgcoord import invert

        if any(
            not math.isclose(a, b, abs_tol=1e-7)
            for a, b in zip(fragment_vb, [0.0, 0.0, *scene_size])
        ):
            raise ChartManifestError("chart_manifest_frame_invalid", "physical_figure_size")
        fragment_map = list(invert(scene_map))
    by_role = {role: [] for role in ownership}
    unowned = []
    for el in state.elements:
        role = gid_roles.get(el["gid"])
        if role is None:
            unowned.append(el["gid"])
        else:
            by_role[role].append(el)
    roles = {}
    for role, elements in by_role.items():
        if not elements:
            raise ChartManifestError("chart_manifest_ownership_invalid", "unregistered_owner")
        roles[role] = {
            "primary_gid": _primary_gid(elements, ownership[role], Container) or elements[0]["gid"],
            "gids": [el["gid"] for el in elements],
            "svg_ids": [gid for gid in members.get(role, []) if gid in svg_ids],
            "input_gids": inputs[role],
        }
    failed = {(p["gid"], p["prop"]) for p in canonical} - state.applied.keys()
    _retain_owned_elements(manifest, gid_roles, state)
    result = {
        "fragment": fragment,
        **({"missing_font_face": missing} if missing else {}),
        **({"scale_font_sizes": scale_font_sizes} if scale_font_sizes else {}),
        **({"title_anchors": title_anchors} if title_anchors else {}),
        **({"fixed_title_y": fixed_title_y} if fixed_title_y else {}),
        **({"range_view_edits": range_edits} if range_edits else {}),
        **({"cluster_width_edits": effective_widths} if effective_widths else {}),
        "manifest": manifest,
        "roles": roles,
        "gid_roles": gid_roles,
        "unowned_gids": unowned,
        "coordinates": {
            "kind": (
                "scene-viewport-figure-fraction"
                if coordinate_space == "scene-viewport-pt"
                else "scaffold-figure-fraction"
            ),
            "composed": False,
            "view_box": vb,
            "fragment_view_box": fragment_vb,
            "scaffold_size_pt": [fw, fh],
            "scene_size_pt": scene_size,
            "scene_user_to_pt": scene_map,
            "fragment_to_scene_user": fragment_map,
        },
        "warnings": warnings,
        "unrestored": len(failed | state.unrestored),
    }
    if series_orders:
        _show_series_ranks(result["manifest"], ranks, stacks, state)
    if complete_legends:
        for element in result["manifest"]["elements"]:
            if element["gid"] in complete_legends:
                element["legend_full_size"] = complete_legends[element["gid"]]
    if linked_line_styles:
        _shared_pen_aliases(result["manifest"], roles, linked_line_styles, ownership)
    if render_frame is not None:
        # 只保留 manifest 内一份（#1919）；产物顶层不再复制，避免两个身份。
        result["manifest"]["render_frame"] = copy.deepcopy(render_frame)
    if coordinate_space == "scene-viewport-pt":
        result["svg_members"] = _gid_svg_members(state, gid_roles, svg_ids, runtime)
        result["svg_members"].update(marker_runs)
        for gid in marker_runs.keys() | moved_bars:
            roles[gid_roles[gid]]["rows_reordered"] = True
        result["paint_order_overrides"] = [
            gid for gid, prop in state.applied if prop == "zorder" and gid in gid_roles
        ]
    return result
