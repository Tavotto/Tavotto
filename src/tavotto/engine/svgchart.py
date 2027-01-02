"""SVG 计算图表的 worker 侧脚手架（ADR 0182，SG07）。

**只在 worker 进程跑**（import matplotlib——父进程闭包里没有它）。输入是
经 `chartmodel.validate_model` 的模型 + 场景框事实（viewBox/物理 pt/
preserveAspectRatio），输出是**与场景用户坐标 1:1 对齐的 SVG 片段**和
刻度/数据点事实。纪律：

- 纯函数：不读写文件、不碰会话、不执行用户代码；matplotlib 只在
  `rc_context` 的固定 salt 下渲染（同输入 → 同字节）。
- 刻度/定位/格式全部来自 matplotlib 的 locator/formatter——绝不自写刻度规则
  （计划 SG07 禁令；SG01 实验二证明分数与独立公式一致到 1e-9）。
"""

from __future__ import annotations

import io
import math
import re
from contextlib import ExitStack, contextmanager
from decimal import Decimal
from functools import partial

from tavotto.engine import (
    chartbars,
    chartlooks,
    chartmodel,
    chartprofile,
    chartstacks,
    mixedtext,
)
from tavotto.engine.chartprofile import LEGACY_PROFILE
from tavotto.svgcoord import apply, viewbox_to_pt

#: 片段里允许出现的刻度标签字体大小上界（防御性；matplotlib 默认 10pt）。
_MAX_LABEL_PT = 72.0


@contextmanager
def _measured_xheight(model):
    """画 Origin 图时，上下标按字形实测的 x 高摆放，与 matplotlib 3.11 一致。

    3.11 之前的 ``TruetypeFonts.get_xheight`` 把 PCLT 表里的 xHeight 换算错（Arial 带这张表）：
    上标抬得过高、下标压得过低。上游在 matplotlib 3.11.0 改好；最低版本升到 3.11 后整段可删。
    只在画这一张图期间替换，公式与文字量度的缓存前后都清掉，两种结果不串用。``default_fontfamily``
    只有来源工程的图带；版本、内部方法或签名对不上时保持原样。
    """
    import inspect

    import matplotlib

    original = None
    if model.get("default_fontfamily") and matplotlib.__version_info__[:2] < (3, 11):
        from matplotlib import _mathtext, mathtext, text as mtext

        owner = getattr(_mathtext, "TruetypeFonts", None)
        original = getattr(owner, "get_xheight", None)
        if original and list(inspect.signature(original).parameters) != [
            "self",
            "fontname",
            "fontsize",
            "dpi",
        ]:
            original = None
    if original is None:
        yield
        return

    def measured(self, fontname, fontsize, dpi):
        try:
            if self._get_font(fontname).get_sfnt_table("pclt") is not None:
                em = matplotlib.rcParams["mathtext.default"]
                height = self.get_metrics(fontname, em, "x", fontsize, dpi).iceberg
                if chartlooks.applies("script_xheight"):
                    return height
        except (AttributeError, KeyError, TypeError, ValueError):
            pass
        return original(self, fontname, fontsize, dpi)

    def forget():
        for cached in (
            getattr(getattr(mathtext, "MathTextParser", None), "_parse_cached", None),
            getattr(mtext, "_get_text_metrics_with_cache_impl", None),
        ):
            if clear := getattr(cached, "cache_clear", None):
                clear()

    forget()
    owner.get_xheight = measured
    try:
        yield
    finally:
        owner.get_xheight = original
        forget()


def _apply_source_text_defaults(model):
    """来源工程没写字体的文字按它自己的程序默认排版，否则落到绘图库的字体，字宽和位置都跟着偏。

    只能在 ``rc_context`` 里调。旧归档的模型没有这两项：它们的 SVG 要逐字节复核，照旧画。
    """
    import matplotlib

    if family := model.get("default_fontfamily"):
        from .bridgeboot import load_render_modules

        matplotlib.rcParams["font.family"] = load_render_modules().overrides._family_chain(family)
        # 指数刻度等公式里的正文跟随同一张字体。
        matplotlib.rcParams["mathtext.default"] = "regular"
    if model.get("long_minus") is False:
        matplotlib.rcParams["axes.unicode_minus"] = False


def _tick_clearances(model, configs, axes, label_tables, row_tables):
    """按刻度臂长摆文字的坐标轴；模型带 ``tick_label_arms`` 时覆盖所有直角坐标轴。"""
    from matplotlib.axes import Axes

    arms = model.get("tick_label_arms")
    result = []
    for key, cfg in configs.items():
        pads = cfg.get("tick_label_pad", {})
        # 来源摆法按屏幕横竖平移文字，只适用于普通直角坐标轴；旋转、极坐标、三元、
        # 空间等子类沿各自的边摆字，覆盖后文字会离开轴线。
        plain = type(axes[key]) is Axes and cfg.get("kind", "numeric") in ("numeric", "categorical")
        for dim in ("x", "y"):
            pad = pads.get(dim)
            axis = getattr(axes[key], dim + "axis")
            anchors = cfg.get("tick_anchors", {})
            near, far = ("bottom", "top") if dim == "x" else ("left", "right")
            moved = cfg.get(dim + "_axis_side") == far
            primary, opposite = (far, near) if moved else (near, far)
            scale = cfg.get("tick_geometry", {}).get("length_scale", 1)
            if opposite in anchors:
                for child in axes[key].child_axes:
                    if getattr(child, "_tavotto_tick_edge", None) == dim:
                        edge = getattr(child, dim + "axis")
                        result.append(
                            (
                                edge,
                                dict(anchors[opposite], anchor="label", far=not moved, scale=scale),
                            )
                        )
            if primary in anchors:
                result.append(
                    (axis, dict(anchors[primary], anchor="label", far=moved, scale=scale))
                )
                continue
            if (
                arms
                and plain
                # 不画刻度线的轴（分组热图）在 Origin 里照样留出刻度臂的位置。
                and (cfg.get("tick_marks") or chartlooks.applies("unmarked_arms"))
                # 表格标签和日期行有自己的排法；写死的间距照旧。
                and not (dim == "x" and ("date_tick_unit_pt" in cfg or axes[key] in label_tables))
                and (pad is None or isinstance(pad, dict))
                # 按行排的类目标签有自己的位置。
                and not (dim == "y" and axes[key] in row_tables)
            ):
                source = dict(arms, anchor="source")
                if shift := cfg.get("tick_label_shift", {}).get(dim):
                    source["shift_em"] = shift
                result.append((axis, source))
                # 对边单独设样式的刻度画在子坐标轴上。
                result += [(getattr(c, dim + "axis"), source) for c in axes[key].child_axes]
                continue
            if dim == "x" and "tick_label_baseline" in cfg:
                at = cfg["tick_label_baseline"]
                beside = {"right_pt": at.get("dx", 0), "align": at.get("align")}
                result.append((axis, {"anchor": "baseline", "below_pt": at["x"], **beside}))
                continue
            if isinstance(pad, dict):
                # 旋转坐标轴的间距只沿边的法线走，不能换成屏幕竖直方向的摆法。
                if "rotation" in cfg and "anchor" in pad and chartlooks.applies("rotated_layers"):
                    pad = {k: v for k, v in pad.items() if k != "anchor"}
                result.append((axis, pad))
            # 不按刻度臂长摆的轴（无刻度线的热图、类目行）偏移照样生效。
            if shift := cfg.get("tick_label_shift", {}).get(dim):
                result.append((axis, {"anchor": "shift", "shift_em": shift}))
    return result


def _draw_above(ax, line):
    """把另一层的线挪到 ``ax`` 的数据上方画，只画这一次；线本身的归属和编辑都不变。

    画两遍会让半透明的线叠深。``ax`` 或承接它的图元被隐藏、或用户把线的层次调低时，
    仍由线原来的位置画。要在应用编辑之前调用。
    """
    from matplotlib.artist import Artist

    draw, order = line.draw, line.get_zorder()

    def lifted():
        return ax.get_visible() and above.get_visible() and line.get_zorder() >= order

    class Above(Artist):
        def draw(self, renderer):
            if lifted():
                draw(renderer)

    above = Above()
    above.set_zorder(2.4)  # 压住柱子，仍在坐标轴线（2.5）之下。
    ax.add_artist(above)

    def at_home(renderer):
        if not lifted():
            draw(renderer)

    line.draw = at_home


@contextmanager
def _svg_renderer(archive_order, *, metric_compatible_fonts=False, grid_legends=False):
    """Keep groups and clip IDs stable across SVG draws on older workers."""
    from matplotlib import cbook, patheffects
    from matplotlib.axes import Axes
    from matplotlib.backend_bases import RendererBase
    from matplotlib.backends import backend_svg

    orders = set()
    with ExitStack() as stack:
        if metric_compatible_fonts:
            from tavotto.engine.bridgeboot import load_render_modules
            from tavotto.rendercore.svgfonts import APPROVED_FAMILIES, REAL_FIRST_FAMILY

            # Resolve before layout so the first draw and edits use the same metrics.
            equivalents = {
                primary: (APPROVED_FAMILIES[name], name)
                for name, primary in REAL_FIRST_FAMILY.items()
            }
            if grid_legends:
                # Grid legends reflow about the measured text width. Match
                # the same named substitutes used by exported SVG, e.g.
                # Courier must keep fixed pitch when Courier is unavailable.
                from tavotto.rendercore.svgfonts import FALLBACK_CHAINS

                for name in REAL_FIRST_FAMILY:
                    family = APPROVED_FAMILIES[name]
                    for alias in FALLBACK_CHAINS[family]:
                        if alias != family:
                            equivalents[alias.strip("'")] = (family, name)
            stack.enter_context(load_render_modules().overrides.chart_font_substitutes(equivalents))
        twins = Axes._twinned_axes
        if not hasattr(twins, "_ordering"):
            # 3.8 updates a live shared position through an unordered WeakSet.
            # As of 3.9 the host goes first. Old archives can have either order.
            siblings = twins.get_siblings

            def ordered(ax):
                axes = siblings(ax)
                if len(axes) > 1:
                    orders.add("twin")
                    axes.sort(key=ax.figure.axes.index, reverse=archive_order == "twin")
                return axes

            stack.enter_context(cbook._setattr_cm(twins, get_siblings=ordered))

        effects = patheffects.PathEffectRenderer
        if archive_order is None and effects.close_group is RendererBase.close_group:
            # 3.8 opens spine groups on the SVG renderer and closes them
            # through the effect. Lines send both calls through the effect.
            class GroupedEffects(effects):
                def open_group(self, s, gid=None):
                    orders.add("host")
                    self._renderer.open_group(s, gid)

                def close_group(self, s):
                    self._renderer.close_group(s)

            stack.enter_context(cbook._setattr_cm(patheffects, PathEffectRenderer=GroupedEffects))

        if not hasattr(backend_svg.RendererSVG, "_get_clippath_id"):
            # Pre-3.10 hashes (id(path), transform). Keep the renderer's
            # identity cache and number only new path definitions by draw order.
            class StableClips(backend_svg.RendererSVG):
                def _make_id(self, type, content):
                    if type == "p" and len(content) == 2:
                        content = (len(self._clipd), content[1])
                    return super()._make_id(type, content)

            stack.enter_context(cbook._setattr_cm(backend_svg, RendererSVG=StableClips))
        yield orders


def _cap_ticks(axis, level, cap, *, scale=1):
    """刻度线的线端形状。改长度、粗细或朝向会换掉记号对象，所以每次画的时候再设。"""
    from matplotlib.markers import MarkerStyle

    def draw(renderer, draw=axis.draw):
        ticks = axis.get_major_ticks() if level == "major" else axis.get_minor_ticks()
        for tick in ticks:
            for line in (tick.tick1line, tick.tick2line):
                marker = MarkerStyle(line.get_marker(), capstyle=cap)
                line.set_marker(marker if scale == 1 else marker.scaled(scale))
        draw(renderer)

    axis.draw = draw


def _paired_edges(ax, cfg):
    """各条轴实际所在的边。跟随主轴定位的对侧刻度沿用原画序。"""
    if not (cfg.get("labels_over_data") and cfg.get("opposite_ticks")):
        return {}
    edges = {}
    for dim, near, far in (("x", "bottom", "top"), ("y", "left", "right")):
        primary = cfg.get(dim + "_axis_side", near)
        edges[getattr(ax, dim + "axis")] = primary
        if dim in cfg["opposite_ticks"]:
            for child in ax.child_axes:
                if getattr(child, "_tavotto_tick_edge", None) == dim:
                    edges[getattr(child, dim + "axis")] = far if primary == near else near
    return edges


def _edge_zorder(side):
    # 边框画完再依次画四条轴。每条轴的刻度和字在自己的轴线上、下一条轴线下。
    return 2.52 + ("top", "left", "right", "bottom").index(side) / 50


def _paint_axes(ax, painted, *, paired=False, clipped=()):
    """在数据上画边框和轴线。

    有独立对侧刻度时，刻度线和文字由同一层画。其余沿用轴线清单的次序，
    每画完一条轴线就补画它的刻度线。
    """
    from matplotlib.artist import Artist

    def ticks(axis, line):
        return [getattr(tick, line) for tick in axis._update_ticks()]

    for order, entry in enumerate(painted):
        side = entry["side"]
        spine = ax.spines[side]
        spine.set_capstyle(entry["cap"])
        if paired:
            spine.set_zorder(2.5 if side in clipped else _edge_zorder(side))
            continue
        axis = ax.yaxis if side in ("left", "right") else ax.xaxis
        line = "tick1line" if side in ("left", "bottom") else "tick2line"
        spine.set_zorder(2.5 + order / 50)

        def at_home(renderer, axis=axis, line=line, draw=axis.draw):
            shown = [mark for mark in ticks(axis, line) if mark.get_visible()]
            for mark in shown:
                mark.set_visible(False)
            draw(renderer)
            for mark in shown:
                mark.set_visible(True)

        axis.draw = at_home

        class Ticks(Artist):
            def draw(self, renderer, axis=axis, line=line):
                if ax.axison and axis.get_visible():
                    for mark in ticks(axis, line):
                        mark.draw(renderer)

        above = Ticks()
        above.set_zorder(2.51 + order / 50)
        ax.add_artist(above)


def _draw_labels_over_data(ax, ticks_lifted, *, anchored=False, edges=None):
    """伸进绘图区的刻度文字与朝内的刻度线都要盖住网格和数据。

    逐边画时，左边先字后线，其余先线后字。原层临时隐去同一批对象，避免重复
    落笔。位置、归属和可见性仍由坐标轴决定。
    """
    from matplotlib.artist import Artist

    for axis, side in (edges or {ax.xaxis: None, ax.yaxis: None}).items():
        lines = side is not None or (axis is ax.yaxis and not ticks_lifted)

        def held(axis=axis, lines=lines, side=side):
            ticks = axis._update_ticks()
            texts = [t for tick in ticks for t in (tick.label1, tick.label2)]
            marks = [m for t in ticks for m in (t.tick1line, t.tick2line) if lines]
            return texts + marks if side in (None, "left") else marks + texts

        def at_home(renderer, held=held, draw=axis.draw):
            marks = held()
            previous = {m: vars(m)["draw"] for m in marks if anchored and "draw" in vars(m)}
            for mark in marks:
                mark.draw = lambda renderer: None
            try:
                draw(renderer)
            finally:
                for mark in marks:
                    del mark.draw
                # Multiline captions need their draw routines again when
                # the raised artist paints them after this pass.
                for mark, paint in previous.items():
                    mark.draw = paint

        axis.draw = at_home

        class Labels(Artist):
            def draw(self, renderer, axis=axis, held=held):
                if edges and not (axis.axes.axison and axis.axes.get_visible()):
                    return
                if ax.axison and axis.get_visible():
                    for mark in held():
                        mark.draw(renderer)

        above = Labels()
        if side is None:
            above.set_zorder(2.7 if axis is ax.xaxis else 2.45)
        else:
            above.set_zorder(_edge_zorder(side) + 0.01)
        ax.add_artist(above)


def _draw_data_on_top(ax, *, clip=False):
    """坐标轴垫到数据下面（Origin 的“数据画在坐标轴之上”）。

    图层同时开着“数据裁剪到图框”时符号仍在框线处裁掉；没开时中心在框内的整枚画出。
    """
    import numpy as np
    from matplotlib.collections import PathCollection

    ax.set_axisbelow(True)
    for spine in ax.spines.values():
        spine.set_zorder(0.6)

    if clip:
        return

    def unclip(artist, points):
        paint = artist.draw
        # 本来就不裁剪的（画在框外的气泡大小图例）保持原样
        clipped = artist.get_clip_on()

        def draw(renderer):
            # 画的时候才看范围：改过坐标范围后，框外的点仍要裁掉
            xy = np.asarray(points(), float)
            xy = xy[np.isfinite(xy).all(axis=1)]
            (left, right), (bottom, top) = sorted(ax.get_xlim()), sorted(ax.get_ylim())
            inside = ((xy >= (left, bottom)) & (xy <= (right, top))).all()
            artist.set_clip_on(clipped and not inside)
            paint(renderer)

        artist.draw = draw

    for line in ax.lines:
        # 带符号的线：点全在框内时线段也在框内，放开裁剪只影响贴边的符号
        if line.get_marker() not in ("None", "", None):
            unclip(line, line.get_xydata)
    for collection in ax.collections:
        if isinstance(collection, PathCollection):
            unclip(collection, collection.get_offsets)


def _outer_angle_ticks(ax, rim, step, render_scale) -> None:
    """圆周上的角度刻度：主刻度在每条辐线处，次刻度均分相邻两条。"""
    import math

    from matplotlib.ticker import FixedLocator

    parts = rim["minor_count"] + 1
    box = ax.get_position()
    width, height = ax.figure.get_size_inches()
    # 次刻度挤得比线宽（至少 1 磅）还密就连成一圈黑边，数量又能上万拖死绘制
    spacing = math.pi * min(box.width * width, box.height * height) * 72 * step / 360 / parts
    visible = spacing * render_scale >= max(rim["linewidth"], 1)
    ax.xaxis.set_minor_locator(
        FixedLocator(
            [
                math.radians(i * step / parts)
                for i in range(math.ceil(360 * parts / step) if visible else 0)
                if i % parts
            ]
        )
    )
    for level, factor in (("major", 1), ("minor", 0.5)):
        direction = rim[level]
        # 满圆的圆周是 theta 轴的 "top" 一侧
        ax.tick_params(
            axis="x",
            which=level,
            bottom=False,
            top=direction is not None,
            direction=direction or "in",
            length=rim["length"] * factor * (2 if direction == "inout" else 1) / render_scale,
            width=rim["linewidth"] / render_scale,
            color=rim["color"],
        )


def scaffold_fragment(
    model: dict,
    frame: dict,
    *,
    salt: str = "tavotto",
    render_profile: str = LEGACY_PROFILE,
    patches=(),
    legend=(),
    outline_text: bool = False,
    include_series_points: bool = True,
    check_font_faces: bool = False,
    archive_order=None,
    simplify_paths: bool = False,
    former_looks=(),
) -> dict:
    """保持旧渲染协议；native 的 Figure、属性与 manifest 都在场景物理 pt 中。

    ``legend``（N4）：绑定合同的 legend 块（非空列表）。legacy 组合器没有
    真图例能力，非空 legend 在这里直接拒绝（防御层；app 层主闸报
    ``chart_render_unsupported``）。
    """
    if not isinstance(include_series_points, bool):
        raise ValueError("include_series_points must be a boolean")
    if not isinstance(check_font_faces, bool):
        raise ValueError("check_font_faces must be a boolean")
    if archive_order not in (None, "host", "twin"):
        raise ValueError("unknown archive draw order")
    if not isinstance(simplify_paths, bool):
        raise ValueError("simplify_paths must be a boolean")
    profile = chartprofile.validate_profile(render_profile)
    edits = chartprofile.validate_overrides(patches, render_profile=profile)
    if profile == LEGACY_PROFILE:
        if legend:
            raise ValueError("legend contract requires a native render profile")
        return _scaffold_fragment(
            model, frame, salt=salt, include_series_points=include_series_points
        )
    import matplotlib

    # Text 在构造时采 rcParams；不能等 savefig 时才关闭 TeX。
    # Native editable lines and their filled boundaries can share a worksheet.
    # SVG path simplification shortcuts only the stroke, separating the two.
    # ``simplify_paths`` keeps the worker default that older archives were drawn
    # with; only archive verification asks for it.
    drawing = {"text.usetex": False, "savefig.bbox": None}
    if not simplify_paths:
        drawing["path.simplify"] = False
    with (
        _svg_renderer(
            archive_order,
            metric_compatible_fonts=model.get("metric_compatible_fonts") is True,
            grid_legends=any("grid_layout" in item for item in legend or ()),
        ) as orders,
        matplotlib.rc_context(drawing),
        chartlooks.without(former_looks) as looks,
        _measured_xheight(model),
    ):
        _apply_source_text_defaults(model)
        result = _scaffold_fragment(
            model,
            frame,
            salt=salt,
            native=True,
            patches=edits,
            check_font_faces=check_font_faces,
            outline_text=outline_text,
            include_series_points=include_series_points,
            **({"complete_frame": True} if profile == chartprofile.COMPLETE_PROFILE else {}),
            **({"legend": list(legend)} if legend else {}),
        )
    if orders and archive_order is None:
        result["archive_orders"] = sorted(orders)
    if looks:
        result["archive_looks"] = chartlooks.former(looks)
    return result


def _page_table(ax, item, data, axes_rect, scale_x, scale_y):
    import textwrap

    from matplotlib.font_manager import FontProperties
    from matplotlib.textpath import TextToPath

    from .chartcells import report_label

    tx, ty, tw, th = item["rect"]
    x, y, w, h = axes_rect
    bounds = [(tx - x) / w, 1 - (ty + th - y) / h, tw / w, th / h]
    total_width = sum(item["widths"])
    widths = [v / total_width for v in item["widths"]]
    merged = set(item.get("merged_rows", ()))
    result_width = sum(widths[1:])
    columns = [data[k] for k in item["columns"]]
    archived = "number_format" not in item
    rows = [
        [v if isinstance(v, str) else report_label(v, archived=archived) for v in row]
        for row in zip(*columns, strict=True)
    ]
    # Measure literal text at a fixed point size. A wrapped equation can then
    # own a taller row without shrinking every label to fit the longest cell.
    size = th * scale_y * 0.6 / len(rows)
    measure = TextToPath().get_text_width_height_descent

    def fit_rows(point_size):
        font = FontProperties(size=point_size)
        wrapped, heights = [], []
        for i, row in enumerate(rows):
            labels = []
            for col, value in enumerate(row):
                width = result_width if i in merged and col == 1 else widths[col]
                available = tw * scale_x * width * 0.95
                lines = []
                for line in value.split("\n"):
                    extent = measure(line, font, False)[0]
                    if extent > available:
                        chars = max(1, int(len(line) * available / extent))
                        lines.extend(
                            textwrap.wrap(line, width=chars, break_on_hyphens=False) or [""]
                        )
                    else:
                        lines.append(line)
                labels.append("\n".join(lines))
            heights.append(max(v.count("\n") + 1 for v in labels))
            wrapped.append(labels)
        return wrapped, heights

    wrapped, heights = fit_rows(size)
    fit_size = th * scale_y * 0.72 / sum(heights)
    if fit_size < size:
        size = fit_size
        wrapped, heights = fit_rows(size)
    table = ax.table(cellText=wrapped, colWidths=widths, bbox=bounds, cellLoc="center", zorder=4)
    if merged:
        from matplotlib.table import Cell
        from matplotlib.transforms import Bbox

        # Table aligns columns by their nominal widths. Expand only the
        # painted rectangle and text centre, also when DPI or placement changes.
        class MergedCell(Cell):
            def get_bbox(self):
                return Bbox.union([super().get_bbox(), self.last_cell.get_bbox()])

        for row in merged:
            cell = table[row, 1]
            joined = MergedCell(
                cell.xy, cell.get_width(), cell.get_height(), text=wrapped[row][1], loc="center"
            )
            joined.last_cell = table[row, len(widths) - 1]
            table[row, 1] = joined
            for col in range(2, len(widths)):
                table[row, col].set_visible(False)
        table.auto_set_font_size(False)
    line_count = sum(heights)
    table.set_fontsize(size)
    for (row, col), cell in table.get_celld().items():
        cell.PAD = 0.025
        cell.set_height(heights[row] / line_count)
        cell.set_facecolor(item["facecolor"])
        cell.set_edgecolor("#A8A8A8")
        cell.set_linewidth(0.6)
        label = cell.get_text()
        label.set_parse_math(False)
        label.set_usetex(False)
        if col == 0:
            label.set_horizontalalignment("left")
    table.set_gid("tv-table-" + item["id"])
    return table


def _power_segment(ax, guide):
    """Clip the positive branch of y = factor * x**exponent in log space."""
    import numpy as np

    x0, x1 = sorted(ax.get_xlim())
    y0, y1 = sorted(ax.get_ylim())
    if x1 <= 0 or y1 <= 0:
        return (), ()
    tiny = math.nextafter(0, 1)
    factor = math.log(guide["factor"])
    exponent = guide["exponent"]
    left, right = sorted((math.log(max(y, tiny)) - factor) * exponent for y in (y0, y1))
    low = max(left, math.log(max(x0, tiny)))
    high = min(right, math.log(x1))
    if low >= high:
        return (), ()
    # Two endpoints are exact for log-log axes. Keep the curve through a
    # scale edit, including when the limits themselves haven't changed.
    both_log = ax.get_xscale() == ax.get_yscale() == "log"
    logs = np.linspace(low, high, 2 if both_log else 257)
    return np.exp(logs), np.exp(factor + exponent * logs)


def _place_guide_caption(line, label, guide, applied):
    """Lay out the label against the clipped line in physical display space."""
    line.refresh()
    points = line.get_xydata()
    gid = label.get_gid()
    if (gid, "pos_frac") in applied:
        return
    if not len(points):
        label.set_visible(False)
        return
    # Follow the authored abscissa when it lies on the visible segment.
    # Otherwise keep the caption centered until its anchor returns to view.
    low, high = points[0, 0], points[-1, 0]
    at = guide.get("caption_x")
    if at is None or not low <= at <= high:
        at = math.exp((math.log(low) + math.log(high)) / 2)
    y_data = guide["factor"] * at if guide["exponent"] == 1 else guide["factor"] / at
    transform = line.get_transform()
    x, y = transform.transform((at, y_data))
    i = max(1, min(len(points) - 1, points[:, 0].searchsorted(at)))
    (x0, y0), (x1, y1) = transform.transform(points[i - 1 : i + 1])
    angle = math.atan2(y1 - y0, x1 - x0)
    if abs(angle) > math.pi / 2:
        angle -= math.copysign(math.pi, angle)
    if (gid, "rotation") not in applied:
        label.set_rotation(math.degrees(angle))
    # Anchor the text above the path rather than its rotated bounding box.
    gap = label.get_figure().dpi / 72
    label.set_position(
        label.get_transform()
        .inverted()
        .transform((x - gap * math.sin(angle), y + gap * math.cos(angle)))
    )


def _reference_dashes(line, ax_cfg, render_scale):
    from .chartconnections import apply_dash_stroke

    if stroke := ax_cfg.get("reference_dash_stroke"):
        apply_dash_stroke(line, stroke, unit=stroke.get("unit_pt", 0) / render_scale)


def _reference_line(ax, style, render_scale, *, power=None, reference=None):
    """Keep a stable editable artist even outside the visible data ranges."""
    import numpy as np
    from matplotlib.lines import Line2D

    from . import chartconnections

    class ReferenceLine(Line2D):
        def refresh(self):
            if reference is not None:
                self.set_data(
                    *chartconnections.reference_segment(reference, ax.get_xlim(), ax.get_ylim())
                )
                return
            if power is not None:
                self.set_data(*_power_segment(ax, power))
                return
            x0, x1 = sorted(ax.get_xlim())
            y0, y1 = sorted(ax.get_ylim())
            low, high = max(x0, y0), min(x1, y1)
            values = ()
            if low < high:
                values = (low, high)
                if ax.get_xscale() != ax.get_yscale() and low > 0:
                    values = np.geomspace(low, high, 257)
            self.set_data(values, values)

        def place_caption(self, label, applied):
            _place_guide_caption(self, label, power, applied)

        def draw(self, renderer):
            # A scale edit can keep both limits and emit no limit-change event.
            self.refresh()
            super().draw(renderer)

    options = (
        style
        if reference is not None
        else dict(
            visible=style.get("visible", True),
            color=style["color"],
            linewidth=style["linewidth"] / render_scale,
            linestyle=style["linestyle"],
            label="_nolegend_",
            zorder=1.9,
        )
    )
    line = ReferenceLine([], [], **options)
    ax.add_line(line)
    line.refresh()
    return line


def _bound_lines(ax, guides, count, render_scale):
    """One editable pen per bound, reused across all live facets."""
    from matplotlib.lines import Line2D

    lines = {}
    # Do not let the input JSON key order decide override identities.
    for name in ("x_start", "x_end", "y_start", "y_end"):
        if name not in guides:
            continue
        style = guides[name]
        end = int(name.endswith("_end"))
        if name.startswith("x"):
            xs, ys = [], []
            for i in range(count):
                if i:
                    xs.append(math.nan)
                    ys.append(math.nan)
                xs.extend([(i + end) / count] * 2)
                ys.extend([0, 1])
        else:
            xs, ys = [0, 1], [end, end]
        line = Line2D(
            xs,
            ys,
            transform=ax.transAxes,
            clip_on=False,
            label="_nolegend_",
            visible=style["visible"],
            color=style["color"],
            linestyle=style["linestyle"],
            linewidth=style["linewidth"] / render_scale,
            solid_capstyle="butt",
            zorder=2.4,
        )
        ax.add_line(line)
        lines[name] = line
    return lines


def _pooled_mean(columns, keys):
    # Weight observations, including repeated bindings to a shared worksheet column.
    from collections import Counter
    from fractions import Fraction

    total, count = Fraction(), 0
    for key, uses in Counter(keys).items():
        values = columns[key]
        total += uses * sum(map(Fraction, values), Fraction())
        count += uses * len(values)
    return float(total / count) if count else math.nan


def _draw_zero_line(ax, dim, levels):
    """Draw each visible spine's pen at zero as well as on the frame."""
    from matplotlib.path import Path
    from matplotlib.patheffects import Normal
    from matplotlib.transforms import IdentityTransform

    horizontal = dim == "x"
    paths = [
        (level, Path([(0, level), (1, level)] if horizontal else [(level, 0), (level, 1)]))
        for level in dict.fromkeys(levels)
    ]
    axis_transform = ax.get_yaxis_transform if horizontal else ax.get_xaxis_transform
    limits = ax.get_ylim if horizontal else ax.get_xlim

    class ZeroLine(Normal):
        def draw_path(self, renderer, gc, tpath, affine, rgbFace=None):
            super().draw_path(renderer, gc, tpath, affine, rgbFace)
            lo, hi = sorted(limits())
            for level, path in paths:
                if lo <= level <= hi:
                    renderer.draw_path(
                        gc, axis_transform().transform_path(path), IdentityTransform()
                    )

    for side in ("bottom", "top") if horizontal else ("left", "right"):
        ax.spines[side].set_path_effects([ZeroLine()])


def _frame_options(ax, frame):
    if not frame:
        return {}
    options = {"clip_on": frame["clip_to_frame"]}
    if frame["above_axes"]:
        options["zorder"] = math.nextafter(
            max(s.get_zorder() for s in ax.spines.values()), math.inf
        )
    return options


def _linked_frame(ax, source, gid):
    """Own missing plot-box edges as axes furniture, without creating data series or patches."""
    from matplotlib.artist import Artist
    from matplotlib.collections import LineCollection
    from matplotlib.transforms import Bbox

    edges = {
        "left": [(0, 0), (0, 1)],
        "top": [(0, 1), (1, 1)],
        "right": [(1, 1), (1, 0)],
        "bottom": [(1, 0), (0, 0)],
    }

    class FrameEdges(Artist):
        def __init__(self):
            super().__init__()
            self.lines = LineCollection([], transform=ax.transAxes, clip_on=False)
            self.lines.set_figure(ax.get_figure())
            self.lines.axes = ax

        def sync(self):
            segments = [
                points for side, points in edges.items() if not ax.spines[side].get_visible()
            ]
            pen = ax.spines[source]
            self.lines.set_segments(segments)
            self.lines.set_color(pen.get_edgecolor())
            self.lines.set_linewidth(pen.get_linewidth())
            return segments

        def draw(self, renderer):
            if self.sync() and self.get_visible():
                self.lines.set_gid(self.get_gid())
                self.lines.draw(renderer)

        def get_window_extent(self, renderer=None):
            segments = self.sync()
            if not segments:
                # Retain the dormant frame in the element tree. Its measured
                # stroke geometry is empty, so it cannot intercept canvas hits.
                return ax.bbox
            points = ax.transAxes.transform([point for segment in segments for point in segment])
            return Bbox.from_extents(*points.min(axis=0), *points.max(axis=0))

    artist = FrameEdges()
    artist.set_gid(gid)
    artist.set_zorder(ax.spines[source].get_zorder())
    artist.set_in_layout(False)
    return ax.add_artist(artist)


def _decimal_tick(value, _, *, limits, digits=15):
    """Label a numeric tick in fixed notation within the inclusive exponent range."""
    if not math.isfinite(value):
        return ""
    if value == 0:
        return "0"
    number = Decimal(format(value, f".{digits}g"))
    exponent = number.adjusted()
    if limits[0] <= exponent <= limits[1]:
        return format(number, "f")
    return f"{number.scaleb(-exponent).normalize():f}E{exponent}"


def _column_ticks(values, include_min):
    from matplotlib.ticker import FixedLocator

    class ColumnTicks(FixedLocator):
        def __call__(self):
            low, high = sorted(self.axis.get_view_interval())
            visible = {v for v in self.locs if low <= v <= high}
            if include_min:
                visible.add(low)
            return sorted(visible)

    return ColumnTicks(values)


def _archived_layout_family(default):
    from matplotlib.font_manager import FontProperties

    from tavotto.rendercore.svgfonts import REAL_FIRST_FAMILY

    equivalents = [name for name, primary in REAL_FIRST_FAMILY.items() if primary == default]
    return FontProperties(family=[default, *equivalents]).get_name()


def _label_units(axis, factor, *, switchable=False):
    if factor:
        from .chartlogticks import DividedLabels

        axis._tavotto_label_units = partial(DividedLabels, factor)
        if not switchable:
            axis.set_major_formatter(axis._tavotto_label_units(axis.get_major_formatter()))


def _secondary_ticks(parent, dim, marks, divisors, fixed=None, *, near=False):
    """A separately styled opposite edge, positioned by the host axis' live locators."""
    from matplotlib.ticker import Locator

    class HostTicks(Locator):
        def __init__(self, locations):
            super().__init__()
            self.locations = locations

        def __call__(self):
            return self.locations()

    side = ("bottom" if near else "top") if dim == "x" else ("left" if near else "right")
    secondary = parent.secondary_xaxis(side) if dim == "x" else parent.secondary_yaxis(side)
    secondary._tavotto_tick_edge = dim
    for spine in secondary.spines.values():
        spine.set_visible(False)  # The host owns the frame and its stroke.
    for level, direction in marks.items():
        secondary.tick_params(
            axis=dim, which=level, direction=direction or "out", **{side: bool(direction)}
        )
    host = getattr(parent, dim + "axis")
    axis = getattr(secondary, dim + "axis")
    if fixed is None:
        axis.set_major_locator(HostTicks(host.get_majorticklocs))
        axis.set_minor_locator(HostTicks(host.get_minorticklocs))
    else:
        from . import chartnamedticks

        # The opposite edge has no panel of its own. Its background would
        # otherwise be a zero-width rectangle in the data marks.
        secondary.patch.set_visible(False)
        chartnamedticks.install_fixed(axis, fixed)
    _label_units(axis, divisors.get("top" if dim == "x" else "right"))
    return secondary


def _add_chart_axes(
    fig,
    ax_cfg,
    ownership,
    origin,
    figure_size,
    u2pt,
    render_scale,
    columns,
    host=None,
    ternary_vertex=None,
):
    vb_x, vb_y = origin
    figure_w, figure_h = figure_size
    ax_x, ax_y, ax_w, ax_h = (float(v) for v in ax_cfg["rect"])
    # figure 空间 = **viewBox 局部**坐标 [0,vb_w]×[0,vb_h]：轴矩形先平移进局部
    # （场景用户坐标 − viewBox 原点）；组合端再以 translate(origin) 映射回场景
    # 用户空间（N1）。绘制尺寸按 vb 尺寸 → 1 单位 = 1 用户单位。
    left = ax_x - vb_x
    bottom = ax_y + ax_h - vb_y
    width, height = ax_w, ax_h
    if u2pt is not None:
        left, top = apply(u2pt, ax_x, ax_y)
        right, bottom = apply(u2pt, ax_x + ax_w, ax_y + ax_h)
        width, height = right - left, bottom - top
    axes_class = None
    axes_options = {}
    if ax_cfg.get("kind") == "ternary" and "linear_ticks" in ax_cfg:
        from .chartternary import TernaryAxes

        axes_class = TernaryAxes
        axes_options["x_vertex"] = ternary_vertex
        axes_options["cyclic"] = ax_cfg.get("component_layout") == "cyclic"
        axes_options["base_ticks"] = "z" in ax_cfg["linear_ticks"]
    elif ax_cfg.get("rotation"):
        from . import chartrotated

        axes_class = chartrotated.RotatedAxes
        axes_options["frame_rotation"] = ax_cfg["rotation"]
    elif ax_cfg.get("kind") == "polar":
        from . import chartpolar

        axes_class = chartpolar.WorksheetPolarAxes
    elif "camera" in ax_cfg.get("depth_projection", {}):
        from . import chartspatial

        axes_class = chartspatial.SpatialAxes
    elif ax_cfg.get("depth_projection") and "camera" not in ax_cfg["depth_projection"]:
        from . import chartdepth

        axes_class = chartdepth.ProjectedAxes
    ax = (
        host.twinx()
        if host is not None
        else fig.add_axes(
            [
                left / figure_w,
                1.0 - bottom / figure_h,  # matplotlib 是 y-up 的图分数
                width / figure_w,
                height / figure_h,
            ],
            axes_class=axes_class,
            **axes_options,
        )
    )
    if ax_cfg.get("x_axis_side") == "top":
        ax.xaxis.tick_top()
        ax.xaxis.set_label_position("top")
    if ax_cfg.get("y_axis_side") == "right":
        ax.yaxis.tick_right()
        ax.yaxis.set_label_position("right")
    if host is not None:
        if hasattr(host, "spatial_basis"):
            host.spatial_ordinate = ax
            ax.set_axis_off()
        for spine in ax.spines.values():
            spine.set_visible(False)  # The host owns the shared frame.
    if ax_cfg.get("kind") == "polar":
        chartpolar.configure(ax, ax_cfg["polar"], columns, ax_cfg.get("inner_angular_axis"))
    if ax_cfg.get("kind") == "ternary" and "linear_ticks" not in ax_cfg:
        # Ternary axes run along the three sides of the triangle. The native
        # scene supplies those guides, while transData positions the scatter.
        ax.set_axis_off()
    ax.set_gid(f"tv-axes-{ax_cfg['id']}")
    # 背景属于保留的原场景，不是刻度/网格等要嫁接的轴家具。
    # 显式角色让组合端无需按 patch 序号或白色填充猜测。
    ax.patch.set_gid(f"tv-axesbg-{ax_cfg['id']}")
    if background := ax_cfg.get("background"):
        ax.set_facecolor(background["color"])
        ax.patch.set_alpha(background["alpha"])
    elif u2pt is not None:
        # Start transparent; an explicit native facecolor edit then paints the
        # same real patch without replacing an unowned source background.
        ax.patch.set_facecolor("none")
    if host is None:
        ax.set_xlim(*ax_cfg["xlim"])
    ax.set_ylim(*ax_cfg["ylim"])
    if host is None and ax_cfg["xscale"] != "linear":
        ax.set_xscale(ax_cfg["xscale"])
    if ax_cfg["yscale"] != "linear":
        ax.set_yscale(ax_cfg["yscale"])
    for dim, limits in ax_cfg.get("decimal_exponents", {}).items():
        if ax_cfg.get("log_ticks", {}).get(dim, {}).get("switchable"):
            continue  # The log formatter belongs only to that scale.
        digits = ax_cfg.get("decimal_digits", {}).get(dim, 15)
        getattr(ax, dim + "axis").set_major_formatter(
            partial(_decimal_tick, limits=limits, digits=digits)
        )
    if divisors := ax_cfg.get("tick_divisors"):
        for dim in ("x", "y"):
            _label_units(
                getattr(ax, dim + "axis"),
                divisors.get(dim),
                switchable=ax_cfg.get("log_ticks", {}).get(dim, {}).get("switchable"),
            )
    for dim, pad in ax_cfg.get("tick_label_pad", {}).items():
        if not isinstance(pad, dict):
            ax.tick_params(axis=dim, which="major", pad=pad)
    if calendars := ax_cfg.get("calendar_ticks"):
        from tavotto.engine import chartcalendar

        for dim, policy in calendars.items():
            chartcalendar.install(getattr(ax, dim + "axis"), policy)
    named = ax_cfg.get("named_ticks", {})
    if fixed := ax_cfg.get("fixed_ticks"):
        from . import chartnamedticks

        for dim, spec in fixed.items():
            chartnamedticks.install_fixed(getattr(ax, dim + "axis"), spec)
    hidden = ax_cfg.get("hidden_bound_labels", {})
    if named or hidden:
        from . import chartnamedticks

        for dim in named.keys() | hidden.keys():
            chartnamedticks.install(
                getattr(ax, dim + "axis"), named.get(dim, []), hidden.get(dim, ())
            )
    if policies := ax_cfg.get("linear_ticks"):
        from .chartlogticks import BoundedLinearIntervals

        for dim, policy in policies.items():
            axis = getattr(ax, dim + "axis")
            if ax_cfg.get("kind") == "ternary":
                from .chartternary import ComponentLocator

                locator_class = ComponentLocator
            else:
                locator_class = BoundedLinearIntervals
            if host is not None and not hasattr(host, "depth_projection"):
                # Keep the source subdivision count as the major interval changes.
                # The inspector exposes the effective gap and can pin it independently.
                axis._tavotto_tick_defaults = {"minor_mode": "step"}
            locator = locator_class(1, policy["max_intervals"], policy["minor_count"])
            axis.set_major_locator(locator)
            axis.set_minor_locator(locator._tavotto_minor_locator(bool(policy["minor_count"])))
    if ax_cfg.get("log_ticks"):
        from tavotto.engine import chartlogticks

        for dim, policy in ax_cfg["log_ticks"].items():
            axis = getattr(ax, dim + "axis")
            if policy.get("switchable"):
                formatter = None
                if limits := ax_cfg.get("decimal_exponents", {}).get(dim):
                    digits = ax_cfg.get("decimal_digits", {}).get(dim, 15)
                    formatter = partial(_decimal_tick, limits=limits, digits=digits)
                defaults = chartlogticks.NumericScaleDefaults(policy, formatter)
                axis._tavotto_scale_defaults = defaults
                defaults(axis)
            else:
                chartlogticks.install(axis, policy)
    if host is None and ax_cfg.get("invert_x"):
        ax.invert_xaxis()
    if ax_cfg.get("invert_y"):
        ax.invert_yaxis()
    if ax_cfg.get("xlabel"):
        ax.set_xlabel(str(ax_cfg["xlabel"]))
    if ax_cfg.get("ylabel"):
        ax.set_ylabel(str(ax_cfg["ylabel"]))
    grids = ax_cfg.get("gridlines", {})
    if "spatial_major_grid" in ax_cfg:
        ax.shared_major_grid = True
        ax.grid_projection = ax_cfg["spatial_major_grid"].get("projection")
        grids = {"both_major": ax_cfg["spatial_major_grid"]}
    depth = ax_cfg.get("depth_projection", {})
    # With one Z axis its grid has one unambiguous editable pen. A paired
    # ordinate keeps its independently bound grid artist.
    if grids.keys() == {"z_major"} and "camera" in depth and "secondary_z" not in depth:
        ax.shared_major_grid = True
        ax.spatial_grid_dimensions = "z"
        grids = {"both_major": grids["z_major"]}
    for group, grid in grids.items():
        dimension, which = group.split("_")
        if dimension == "z" and ax_cfg.get("kind") != "ternary":
            continue
        ax.tick_params(
            axis=dimension,
            which=which,
            grid_color=grid["color"],
            grid_linestyle=grid["linestyle"],
            grid_linewidth=grid["linewidth"] / render_scale,
        )
        if dimension == "z":
            ax.zaxis.grid(visible=grid["visible"], which=which)
        else:
            ax.grid(visible=grid["visible"], axis=dimension, which=which)

    # Some sources draw a frame inside the plot's clip, so only its inner half shows.
    for side in ax_cfg.get("clipped_spines", ()):
        ax.spines[side].set_clip_path(ax.patch)

    ownership[f"axes:{ax_cfg['id']}"] = ax
    stroke = ax_cfg.get("frame_stroke")
    linked_frame = None
    if stroke and "follow_spine" in stroke:
        linked_frame = _linked_frame(ax, stroke["follow_spine"], f"tv-frame-{ax_cfg['id']}")
        linked_frame.set_visible(stroke["visible"])
        ax.tv_layer_frame = linked_frame
        ownership[f"axes:{ax_cfg['id']}"] = [ax, linked_frame]
    elif stroke:
        from matplotlib.patches import Rectangle

        outline = Rectangle(
            (0, 0),
            1,
            1,
            transform=ax.transAxes,
            fill=False,
            clip_on=False,
            zorder=ax.spines["bottom"].get_zorder(),
            edgecolor=stroke["color"],
            linewidth=stroke["linewidth"] / render_scale,
            gid=f"tv-frame-{ax_cfg['id']}",
        )
        ax.add_patch(outline)
        ax.tv_layer_frame = outline
        ownership[f"axes:{ax_cfg['id']}"] = [ax, outline]
    if "camera" in ax_cfg.get("depth_projection", {}):
        from . import chartspatial

        ax.depth_projection = ax_cfg["depth_projection"]
        if not getattr(ax, "shared_major_grid", False) and (
            z_grid := ax_cfg.get("gridlines", {}).get("z_major")
        ):
            from matplotlib.lines import Line2D

            ax.spatial_z_grid = Line2D(
                [],
                [],
                color=z_grid["color"],
                linewidth=z_grid["linewidth"] / render_scale,
                linestyle=z_grid["linestyle"],
                visible=z_grid["visible"],
            )
        ax.set_camera(ax.depth_projection["camera"], render_scale)
        ax.set_axis_off()
        guides = chartspatial.add_guides(
            ax, ax_cfg["depth_projection"], render_scale, "tv-depth-" + ax_cfg["id"]
        )
        ownership["axes:" + ax_cfg["id"]] = [ax, guides]
    elif depth := ax_cfg.get("depth_projection"):
        ax.depth_projection = depth
        ax.position_guides()
        if "floor_fill" in depth:
            floor = chartdepth.DepthFloor(ax, depth)
            floor.set_gid("tv-depth-floor-" + ax_cfg["id"])
            floor.set_zorder(0.6)
            ax.add_artist(floor)
        z_grid = ax_cfg.get("gridlines", {}).get("z_major")
        if z_grid and z_grid["visible"]:
            grid = chartdepth.DepthGrid(ax, depth, z_grid, render_scale)
            grid.set_gid("tv-depth-grid-" + ax_cfg["id"])
            grid.set_zorder(1.4)
            ax.add_artist(grid)
        if "edges" in depth:
            guide = chartdepth.DepthEdges(ax, depth, render_scale)
            guide.set_gid("tv-depth-" + ax_cfg["id"])
            guide.set_zorder(2.5)
            ax.add_artist(guide)
            role = "axes:" + ax_cfg["id"]
            current = ownership[role]
            ownership[role] = [*(current if isinstance(current, list) else [current]), guide]
            if guide.marks_planes:
                walls = chartdepth.DepthWalls(ax, depth, render_scale)
                walls.set_gid("tv-depth-walls-" + ax_cfg["id"])
                walls.set_zorder(1.45)
                ax.add_artist(walls)
                ownership[role].append(walls)
    if "direction_arrows" in ax_cfg:
        _direction_arrows(ax, ax_cfg, ownership, render_scale, overlays=False)
    return ax, linked_frame


def _trim_row_key_frame(leg, margin):
    """纯符号的行分组图例，Origin 的右边和底边距就是图例记录存的那份留白。

    它左边和顶边是内边距那一套，而 matplotlib 的内边距对称，所以只把画出来的框
    右边和底边收回来；文字、符号、图例盒（选中框、拖动、存回读到的位置）都不动。
    """
    frame = leg.get_frame()
    set_bounds = frame.set_bounds

    def trimmed(*bounds):
        x, y, width, height = bounds[0] if len(bounds) == 1 else bounds
        excess = max(leg.borderpad - margin, 0) * leg._fontsize * leg.figure.dpi / 72
        set_bounds(x, y + excess, width - excess, height - excess)

    frame.set_bounds = trimmed


def _layer_grid(ax, *, on_top=False, refinement="grid_below"):
    """Origin 默认把网格线画在数据下面，刻度仍压在数据上；图层开了“网格线画在
    数据之上”（热图的格线）时反过来，压住数据但仍在坐标轴线之下。

    matplotlib 的网格线与刻度同属一个 Axis、只有一个层级，整轴移动会让柱子
    盖住内向刻度，所以只把网格线单独拿出来换层画。
    """
    for axis in (ax.xaxis, ax.yaxis):
        zorder = 2.4 if on_top else 0.5
        ax.add_artist(_grid_layer(axis, zorder, open_ends=not on_top, refinement=refinement))


def _on_open_end(axis, tick):
    """网格线正落在坐标轴尽头、而那一侧没有框线：Origin 不画这一条。"""
    ax, name = axis.axes, axis.axis_name
    # 图层框由单独的对象画出时，两端都有框线
    frame = getattr(ax, "tv_layer_frame", None)
    if frame is not None and frame.get_visible():
        return False
    low, high = getattr(ax, f"get_{name}lim")()
    sides = ("left", "right") if name == "x" else ("bottom", "top")
    return any(
        abs(tick.get_loc() - end) <= 1e-9 * abs(high - low) and not ax.spines[side].get_visible()
        for end, side in zip((low, high), sides, strict=True)
    )


def _grid_layer(axis, zorder, *, open_ends, refinement):
    from matplotlib.artist import Artist

    class _Grid(Artist):
        moved = ()

        def draw(self, renderer):
            ticks = [tick for tick in axis._update_ticks() if tick.gridline.get_visible()]
            lines = [tick.gridline for tick in ticks]
            ended = set()
            if open_ends:
                ended = {t.gridline for t in ticks if _on_open_end(axis, t)}
                if ended and not chartlooks.applies("open_grid_ends"):
                    ended = set()
            self.moved = lines if lines and chartlooks.applies(refinement) else ()
            if not self.moved:
                return
            renderer.open_group(f"tv-grid-{axis.axis_name}")
            for line in self.moved:
                if line not in ended:
                    line.draw(renderer)
            renderer.close_group(f"tv-grid-{axis.axis_name}")

    layer = _Grid()
    layer.set_zorder(zorder)
    draw = axis.draw

    def without_grid(renderer):
        for line in layer.moved:
            line.set_visible(False)
        try:
            draw(renderer)
        finally:
            for line in layer.moved:
                line.set_visible(True)

    axis.draw = without_grid
    return layer


def _symbols_over_lines(lines):
    """同一个数据绘图按分组拆成多条线时，Origin 先画完全部连线，再画全部符号。

    分开绘制的数据绘图（成组与否）仍是一个盖一个。同层最先画到的那条线把这一层
    的连线画进各自的 ``.links`` 组，之后每条线只在自己的组里画符号；层级被改到
    单独一层的那条照旧自己画。
    """
    from matplotlib.lines import Line2D
    from matplotlib.markers import MarkerStyle

    seen, split = set(), {}

    def links(renderer, line):
        marker, gid = line._marker, line.get_gid()
        line._marker, line._gid = MarkerStyle("none"), f"{gid}.links" if gid else None
        try:
            Line2D.draw(line, renderer)
        finally:
            line._marker, line._gid = marker, gid

    for line in lines:

        def draw(renderer, line=line, paint=line.draw):
            # 同一条线再次被画到，说明开始了新的一遍。
            if line in seen:
                seen.clear()
                split.clear()
            seen.add(line)
            order = line.get_zorder()
            if order not in split:
                layer = [other for other in lines if other.get_zorder() == order]
                split[order] = len(layer) > 1 and chartlooks.applies("symbols_over_lines")
                if split[order]:
                    for other in layer:
                        links(renderer, other)
            if not split[order]:
                paint(renderer)
                return
            stroke, line._linestyle = line._linestyle, "None"
            try:
                paint(renderer)
            finally:
                line._linestyle = stroke

        line.draw = draw


def _direction_arrows(ax, ax_cfg, ownership, render_scale, *, overlays):
    arrows = [spec for spec in ax_cfg["direction_arrows"] if ("space" in spec) == overlays]
    if arrows:
        from matplotlib.lines import Line2D

        from .chartconnections import apply_dash_stroke, draw_endpoint_heads

        role = "axes:" + ax_cfg["id"]
        owned = ownership[role]
        ownership[role] = list(owned) if isinstance(owned, list) else [owned]
        for spec in arrows:
            # Keep the saved anchor when the page, the axes rectangle or the
            # limits change. Pen and head sizes always use physical points.
            transform = {"data": ax.transData, "figure": ax.figure.transFigure}.get(
                spec.get("space"), ax.transAxes
            )
            # The native dash phase starts at the first endpoint. Solid
            # arrows place the head on the first point of a reversed stroke.
            stroke = spec.get("dash_stroke")
            ends = (spec["start"], spec["end"])
            xs, ys = zip(*(ends if stroke else reversed(ends)), strict=True)
            pen = dict(spec["pen"])
            pen["linewidth"] /= render_scale
            shaft = Line2D(
                xs,
                ys,
                transform=transform,
                clip_on=False,
                zorder=ax.spines["bottom"].get_zorder(),
                **pen,
            )
            ax.add_line(shaft)
            if dim := spec.get("tick_axis"):
                ax._tavotto_tick_pens[dim] = shaft
            width, length = spec["head_pt"]
            if stroke:
                apply_dash_stroke(
                    shaft, stroke, unit=stroke.get("unit_pt", 0) / render_scale, drawing=True
                )
            if overlays and width == length == 0:
                if not stroke:
                    shaft.set_solid_capstyle("round")
            else:
                draw_endpoint_heads(
                    shaft,
                    None,
                    width / render_scale,
                    length / render_scale,
                    at_start=not stroke,
                    filled_head=True,
                    # Drawing arrows grow with the pen above 2 pt.
                    scale_above=2 / render_scale if overlays else None,
                )
            ownership[role].append(shaft)


def _page_pen_floors(model, render_scale):
    """Express page-point symbol pen floors in the units the artists use."""

    def scaled(markers):
        return [
            {**m, "min_stroke": m["min_stroke"] / render_scale} if "min_stroke" in m else m
            for m in markers
        ]

    if render_scale == 1 or not any("marker_geometry" in sr for sr in model["series"]):
        return model
    series = [
        {**sr, "marker_geometry": scaled(sr["marker_geometry"])} if "marker_geometry" in sr else sr
        for sr in model["series"]
    ]
    return {**model, "series": series}


def _scaffold_fragment(
    model: dict,
    frame: dict,
    *,
    salt: str,
    native: bool = False,
    patches=(),
    complete_frame: bool = False,
    legend=(),
    outline_text: bool = False,
    include_series_points: bool = True,
    check_font_faces: bool = False,
) -> dict:
    """模型 + 场景框 → ``{"fragment": bytes, "facts": {...}}``。

    ``frame``：``{"view_box": [x,y,w,h], "w_pt": float, "h_pt": float,
    "preserve": str|None}``——场景的物理映射。片段在**场景用户坐标系**渲染
    （figure 1 单位 = 1 viewBox 用户单位），组合时与源坐标 1:1 对齐；
    pt 类量（字号/线宽/marker/capsize）按 viewBox→pt 比例**换算成用户单位**，
    使场景映射后视觉尺寸正确。每个语义对象带 ``data-tavotto`` 角色标记
    （matplotlib gid → SVG id），组合按角色取完整产物。

    ``legend``（N4）：非空时按合同创建真 Legend（follow 条目 handle = 系列
    实际 artist、custom 条目 = 代理示意线），位置写进 legendmodel 位置模型。

    非 uniform（preserveAspectRatio="none"）时 pt 换算取两轴比例的几何平均
    并在 facts 里如实声明——位置的映射仍逐轴精确。
    """
    chartmodel.validate_model(model)
    if legend:
        # worker 不信任父进程：合同判据在这里再过一遍（与 validate_binding
        # 消费的是同一个 validate_legend_spec，不存在第二套判据）。
        chartmodel.validate_legend_spec(legend, model)
    view_box = frame.get("view_box")
    if not isinstance(view_box, list) or len(view_box) != 4:
        raise ValueError("frame.view_box must be [x,y,w,h]")
    vb_x, vb_y, vb_w, vb_h = (float(v) for v in view_box)
    w_pt, h_pt = float(frame["w_pt"]), float(frame["h_pt"])
    u2pt = viewbox_to_pt(view_box, w_pt, h_pt, frame.get("preserve"))
    scale_x, scale_y = u2pt[0], u2pt[3]
    render_scale = 1.0 if native else (scale_x * scale_y) ** 0.5
    model = _page_pen_floors(model, render_scale)

    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.figure

    from . import chartconnections, chartspatial

    # A new group or tick starts with the layout defaults, before any edits.
    # Use the edit path's full chain so writeback keeps the requested family
    # and reopening a changed heading preserves glyph fallback as well.
    layout_family = _archived_layout_family
    if native and model.get("metric_compatible_fonts") is True:
        from .bridgeboot import load_render_modules

        layout_family = load_render_modules().overrides._family_chain

    figure_w, figure_h = (w_pt, h_pt) if native else (vb_w, vb_h)
    fig = matplotlib.figure.Figure(figsize=(figure_w / 72.0, figure_h / 72.0), dpi=72)
    model, legend = chartmodel.reflow_page_bands(model, patches, legend)
    configs = {cfg["id"]: cfg for cfg in model["axes"]}
    metadata, effective_patches = chartmodel.resolve_tick_captions(model, patches)
    if effective_patches is not patches:
        model = {**model, "column_metadata": metadata}
        patches = effective_patches
    # Resolve titles before constructing the shared artists. Replay still
    # applies an explicit text override after this worksheet-derived default.
    for axis, cfg in configs.items():
        if links := cfg.get("axis_label_links"):
            configs[axis] = {
                **cfg,
                **{dim + "label": chartmodel.axis_label(cfg, dim, metadata) for dim in links},
            }
    axes, ownership, linked_frames, points = {}, {}, {}, {}
    spatial_titles = []
    sector_centers, sector_labels, sector_mappables = {}, {}, {}
    vertices = {s["axes"]: s["ternary"]["x_vertex"] for s in model["series"] if "ternary" in s}
    for key, cfg in configs.items():
        axes[key], linked = _add_chart_axes(
            fig,
            cfg,
            ownership,
            (vb_x, vb_y),
            (figure_w, figure_h),
            u2pt if native else None,
            render_scale,
            model["dataset"]["columns"],
            host=axes.get(cfg.get("right_y_of")),
            ternary_vertex=vertices.get(key),
        )
        if (
            native
            and (cfg.get("grid_on_top") or "tick_label_arms" in model)
            and cfg.get("kind") not in ("ternary", "polar")
            and "depth_projection" not in cfg
            and "spatial_major_grid" not in cfg
        ):
            _layer_grid(
                axes[key],
                on_top=cfg.get("grid_on_top", False),
                # Earlier versions drew this grid unlayered (chartlooks).
                refinement="grid_below" if "tick_label_arms" in model else "grid_on_top_alone",
            )
        if "floor_axes" in cfg.get("depth_projection", {}).get("camera", {}):
            axes[key].spatial_metadata = model.get("column_metadata", {})
        for dim, binding in cfg.get("tick_columns", {}).items():
            values = chartmodel.tick_positions(binding, model["dataset"]["columns"])
            axis = getattr(axes[key], dim + "axis")
            if "unlabelled_step" in binding:
                from matplotlib.ticker import FixedLocator

                axis.set_major_locator(FixedLocator(values))
            else:
                axis.set_major_locator(_column_ticks(values, binding["include_min"]))
        if titles := cfg.get("spatial_titles"):
            artists = chartspatial.add_titles(
                axes[key],
                cfg["depth_projection"]["camera"],
                titles,
                model.get("column_metadata", {}),
                render_scale,
            )
            ownership["axes:" + key].extend(artists)
            spatial_titles.extend(artists)
        if linked is not None:
            linked_frames[key] = linked
    first = model["axes"][0]
    task_label_groups = {}
    font_cells = {}
    if native:
        bars_by_id = {s["id"]: s for s in model["series"] if s["kind"] == "bar"}
        row_label_inks = {}
        for key, sr in bars_by_id.items():
            rows = sr.get("grouped_intervals", {})
            if colors := rows.get("row_label_colors"):
                groups = model["dataset"]["columns"][rows["group_column"]]
                row_label_inks[key] = [
                    colors[i] for i in chartbars.category_slots(groups, len(colors))
                ]
        for item in model.get("texts", []):
            if "series_end" in item:
                continue
            x, y = apply(u2pt, item["x"], item["y"])
            x, y = x / w_pt, 1 - y / h_pt
            transform = fig.transFigure
            caption = item["text"]
            if parts := item.get("caption_parts"):
                caption = chartmodel.page_caption(parts, model.get("column_metadata", {}))
            if cell := item.get("cell_value"):
                number = model["dataset"]["columns"][cell["column"]][cell["row"]]
                caption = chartbars.format_row_number(number, cell["number_format"])
            if value := item.get("bar_value"):
                sr = bars_by_id[value["series"]]
                cell = model["dataset"]["columns"][sr["y" if "radial_bars" in sr else "x"]][
                    value["row"]
                ]
                if key := value.get("end_label_column"):
                    caption = model["dataset"]["columns"][key][value["row"]]
                elif fmt := value.get("number_format"):
                    caption = chartbars.format_row_number(cell, fmt).replace(
                        "-", fmt.get("minus_sign", "−")
                    )
                else:
                    caption = format(cell, ".15g")
            if anchor := item.get("data_anchor"):
                from matplotlib.transforms import ScaledTranslation

                ax = axes[anchor["axes"]]
                if "sample" in anchor:
                    from . import boxstats

                    x = boxstats.percentile(
                        sorted(model["dataset"]["columns"][anchor["sample"]]), anchor["percentile"]
                    )
                    y = anchor["y"]
                    if not caption:
                        if "decimal_places" in anchor:
                            digits = anchor["decimal_places"]
                            caption = chartbars.format_row_number(
                                x, {"mode": "fixed", "digits": digits}
                            )
                            if digits:
                                caption = caption.rstrip("0").rstrip(".")
                        else:
                            caption = format(x, ".14g")
                elif "row" in anchor:
                    cols = model["dataset"]["columns"]
                    x, y, caption = (
                        cols[anchor[field]][anchor["row"]]
                        for field in ("x_column", "y_column", "text_column")
                    )
                else:
                    x, y = anchor["x"], anchor["y"]
                base = ax.transAxes if anchor.get("space") == "axes" else ax.transData
                if anchor.get("axis_fraction"):
                    base = ax.get_xaxis_transform()
                transform = base + ScaledTranslation(
                    item["x"] / 72, item["y"] / 72, fig.dpi_scale_trans
                )
            row_caption = value and "x_max_factor" in value
            ink = item["color"]
            if row_caption:
                ink = row_label_inks[value["series"]][value["row"]]
            artist = fig.text(
                x,
                y,
                caption,
                transform=transform,
                fontsize=item["fontsize"],
                color="black" if ink == "auto" else ink,
                va="baseline",
                # 早先的存档里，页面文字写 ``\$`` 就原样画出反斜杠（chartlooks）
                parse_math=chartmodel.literal_dollars(caption)
                and chartlooks.applies("literal_dollars"),
            )
            if edge := item.get("font_cell_edge"):
                clearance = item.get("base_tick_clearance")
                base = None
                if clearance:
                    host = axes[clearance["axes"]]
                    base = (host.xaxis if host.cyclic else host.zaxis, clearance["unit_pt"])
                attachment = None
                if cell_anchor := item.get("font_cell_anchor"):
                    host = axes[cell_anchor["axes"]]
                    attachment = host, host.get_position().frozen(), cell_anchor
                font_cells[artist] = (x, 1 - y, edge, base, attachment)
            if value and "labels_visible" in (rows := sr.get("grouped_intervals", {})):
                artist.set_visible(rows["row_labels_visible" if row_caption else "labels_visible"])
                task_label_groups.setdefault((value["series"], bool(row_caption)), []).append(
                    artist
                )
            if anchor and anchor.get("space") != "axes":
                artist._tavotto_data_axes = ax
            if mode := item.get("rotation_mode"):
                artist.set_rotation_mode(mode)
                artist._tavotto_rotation_mode = mode
            if item.get("clip_to_axes"):
                # Use the live patch so moving the axes or the text keeps the same boundary.
                artist.set_clip_path(ax.patch)
                artist.set_clip_on(True)
            runs, step = item.get("runs"), item.get("line_step")
            if runs or step:
                runs = runs or dict(lines=[], color=item["color"], follow=False)
                mixedtext.set_runs(
                    artist,
                    runs["lines"],
                    plain="\n".join("".join(r["text"] for r in line) for line in runs["lines"]),
                    color=runs["color"],
                    follow=runs["follow"],
                    pitch=runs.get("pitch"),
                    step=step,
                )
            # 放在逐段样式之后：投影包住此刻的画法，单行、多行、逐段都经过它。
            for axis_id, ax in axes.items():
                projection = configs[axis_id].get("depth_projection", {})
                if centre := projection.get("plane_titles", {}).get(item["id"]):
                    from . import chartdepth

                    artist.__class__ = chartdepth.FloorText
                    artist.lay_on(ax, projection, centre=centre)
            artist.set_gid("tv-text-" + item["id"])
            ownership["text:" + item["id"]] = artist
        for item in model.get("tables", []):
            owner = item.get("axes", first["id"])
            ownership["table:" + item["id"]] = _page_table(
                axes[owner],
                item,
                model["dataset"]["columns"],
                configs[owner]["rect"],
                scale_x,
                scale_y,
            )
    spatial_colors = chartspatial.series_colors(configs, model)
    series_styles = {}
    # All planes in an interval-coloured group share the same live norm. The
    # ordinary palette inspector already follows that identity across artists.
    binned_scales = []
    interval_scales = {
        sr["id"]: (sr["stroke_scale"], *_binned_palette(sr["stroke_scale"]))
        for sr in model["series"]
        if "stroke_scale" in sr and "depth_projection" in configs[sr["axes"]]
    }
    series_by_id = {sr["id"]: sr for sr in model["series"]}
    region_ids = {s["id"] for s in model["series"] if s["kind"] == "region"}
    shared_ink = {}
    solid_planes = {
        sr["id"]: plane for sr in model["series"] if (plane := chartmodel.solid_bar_plane(sr))
    }
    plane_positions = {}
    for sid, plane in solid_planes.items():
        plane_positions.setdefault(plane.get("width_source", sid), []).append(plane["position"])
    depth_steps = {
        sid: chartbars.minimum_row_step(sorted(levels)) for sid, levels in plane_positions.items()
    }
    plane_widths = {}
    columns = model["dataset"]["columns"]
    volume_groups = {}
    volume_slots = {}
    volume_baselines = {}
    for member in model["series"]:
        if spec := member.get("bar_volume"):
            owner = spec.get("width_source", member["id"])
            mode = spec.get("stack_by")
            group = member["id"]
            if mode == "comment":
                group = model.get("column_metadata", {}).get(member["y"], {}).get("comment", "")
            elif mode == "all":
                group = ""
            volume_groups.setdefault(owner, {}).setdefault(group, []).append(member)
    for groups in volume_groups.values():
        for slot, members in enumerate(groups.values()):
            for member in members:
                volume_slots[member["id"]] = slot
            if "stack_by" in members[0]["bar_volume"]:
                for member, bottoms in chartbars.stack_baselines(
                    members, columns, len(columns[members[0]["y"]])
                ):
                    volume_baselines[member["id"]] = bottoms
    volume_fractions = {}
    volume_shapes = {}
    grouped_lines = {}
    shared_error_pens = set()
    anchors = {
        sr["id"]: anchor
        for sr in model["series"]
        if (anchor := sr.get("bar_anchor") or sr.get("error_anchor"))
    }
    marker_profiles = {
        sr["id"]: sr["marker_geometry"] for sr in model["series"] if "marker_geometry" in sr
    }
    for sid, anchor in anchors.items():
        if anchor.get("symbol") in marker_profiles:
            anchors[sid] = {**anchor, "markers": marker_profiles[anchor["symbol"]]}
    series_x = {}
    category_ticks = {}
    for axis_id, cfg in configs.items():
        if "category_column" in cfg:
            labels = model["dataset"]["columns"][cfg["category_column"]]
            positions = chartmodel.category_positions(labels)
            series_x[axis_id] = [positions[label] for label in labels]
            category_ticks[axis_id] = {i: name for name, i in positions.items()}
    displacements = {sr["id"]: sr.get("y_offset", 0) for sr in model["series"]}
    for index, cfg in enumerate(configs.values()):
        levels = (0,)
        if spec := cfg.get("y_stack"):
            members = [sr for sr in model["series"] if sr["axes"] == cfg["id"]]
            traces = [sr for sr in members if sr["kind"] == "line"]
            gid = f"axes_{index}"
            xlim = next(
                (p["value"] for p in reversed(patches) if p["gid"] == gid and p["prop"] == "xlim"),
                cfg["xlim"],
            )
            levels = chartstacks.worksheet_levels(columns, traces, spec, xlim)
            displacements.update(
                (sr["id"], level) for sr, level in zip(traces, levels, strict=True)
            )
        for dim in cfg.get("zero_lines", ()):
            _draw_zero_line(axes[cfg["id"]], dim, levels if dim == "x" else (0,))
    independent_scale_edges = {}
    scale_title_gaps = {}
    hidden_data_artists = []
    empty_bars = set()
    grouped_row_ticks, category_fills, panel_groups = {}, {}, {}
    clusters = chartbars.indexed_clusters(model["series"], configs)
    anchored_segments = {}
    stacked = chartbars.indexed_positions(clusters, columns, axes, series_x)
    for key, cfg in configs.items():
        for dim, source in cfg.get("row_tick_labels", {}).items():
            column = source["column"] if isinstance(source, dict) else source
            number_format = source if isinstance(source, dict) else None
            chartbars.set_row_tick_labels(
                getattr(axes[key], dim + "axis"),
                [chartmodel.caption_part(item, metadata) for item in source]
                if isinstance(source, list)
                else columns[column]
                if column is not None
                else [],
                number_format,
            )
    for sr in model["series"]:
        ax = axes[sr["axes"]]
        cfg = configs[sr["axes"]]
        projection = chartmodel.series_projection(configs, sr["axes"])
        ordinate = None
        if projection and "right_y_of" in cfg:
            ordinate, ax = ax, axes[cfg["right_y_of"]]
        cats = cfg.get("categories")
        kind = sr["kind"]
        style = dict(sr.get("style") or {})
        if (sr["axes"], sr.get("y")) in spatial_colors:
            style.setdefault("color", spatial_colors[sr["axes"], sr["y"]])
        for prop, source in sr.get("style_sources", {}).items():
            source_prop = chartmodel.linked_style_property(prop, source in region_ids)
            style[prop] = series_styles[source][source_prop]
            owner = (source, source_prop)
            shared_ink.setdefault(owner, [owner]).append((sr["id"], prop))
        series_styles[sr["id"]] = style
        role = f"tv-series-{sr['id']}"
        mapped_plane = interval_scales.get(sr.get("interval_scale_source", sr["id"]))
        if kind == "chord":
            from . import chartchords

            palette, norm = _binned_palette(sr["chord"]["scale"])
            members = chartchords.add(
                ax, sr, model["dataset"]["columns"], render_scale, palette, norm
            )
            ownership["series:" + sr["id"]] = members
            for i, artist in enumerate(members):
                artist.set_gid(f"{role}-{i + 1}" if i else role)
            continue
        if (
            kind in ("image", "contour")
            or "stroke_scale" in sr
            or "point_scale" in sr
            or "square_cells" in sr
            or mapped_plane
            or "scale" in sr.get("pie", {})
        ):
            # Projected intervals borrow a palette and its live norm. Only the
            # series that declares the scale creates a colour bar.
            spec = chartmodel.series_color_scale(sr)
            if mapped_plane:
                scale, palette, norm = mapped_plane
            else:
                scale = spec
                palette, norm = _binned_palette(spec) if spec else (None, None)
            if kind == "pie":
                from matplotlib.cm import ScalarMappable

                from . import chartsectors

                mappable = ScalarMappable(norm=norm, cmap=palette)
                sector_mappables[sr["id"]] = mappable
                wedges, labels, sector_centers[sr["id"]] = chartsectors.add(
                    ax, sr, columns, render_scale, mappable
                )
                sector_labels[sr["id"]] = labels
                members = [*wedges, *(label for label, _, _ in labels)]
                ownership["series:" + sr["id"]] = members
                for j, artist in enumerate(members):
                    artist.set_gid(f"{role}-{j + 1}" if j else role)
            elif mapped_plane:
                from . import chartcells, chartdepth

                mappable = chartdepth.mapped_intervals(
                    ax,
                    columns[sr["x"]],
                    columns[sr["y"]],
                    fill=kind == "band",
                    palette=palette,
                    norm=norm,
                    linewidth=style.get("linewidth", 0) / render_scale,
                    alpha=style.get("alpha", 1),
                    seal=chartcells.SEAL_PT / render_scale,
                )
                projection = cfg["depth_projection"]
                level = chartmodel.series_depth(projection, model["column_metadata"], sr["y"])
                chartdepth.place(mappable, ax, projection, level)
            elif kind == "contour":
                from .chartcontours import FilledContours

                mappable = FilledContours(
                    columns[sr["x"]],
                    columns[sr["y"]],
                    columns[spec["column"]],
                    spec["levels"],
                    palette,
                    norm,
                    style.get("alpha", 1),
                )
                ax.add_collection(mappable)
            elif "stroke_scale" in sr:
                import numpy as np
                from matplotlib.collections import LineCollection

                xy = np.column_stack(chartmodel.series_coordinates(sr, columns, cfg))
                if "links" in spec:
                    from .chartlinks import LinkedStrokes

                    mappable = LinkedStrokes(
                        xy, columns, spec, style, palette, norm, render_scale, ownership
                    )
                elif "vectors" in spec:
                    from .chartvectors import VectorCollection

                    mappable = VectorCollection(
                        ax, xy, columns, spec, style, palette, norm, render_scale
                    )
                else:
                    # Each observation owns the stroke from itself to the next point.
                    mappable = LineCollection(
                        np.stack((xy[:-1], xy[1:]), axis=1),
                        cmap=palette,
                        norm=norm,
                        linewidths=style.get("linewidth", 1.5) / render_scale,
                        alpha=style.get("alpha", 1.0),
                        capstyle="round",
                    )
                    mappable.set_array(np.asarray(columns[spec["column"]][:-1], dtype=float))
                ax.add_collection(mappable)
            elif "square_cells" in sr:
                from . import chartcells

                mappable, captions = chartcells.draw_squares(
                    ax, sr, columns, (palette, norm), render_scale
                )
            elif "point_scale" in sr:
                from . import chartbubbles

                coordinates = chartmodel.series_coordinates(sr, columns, cfg)
                mappable = chartbubbles.draw(
                    ax,
                    coordinates,
                    columns,
                    spec,
                    style,
                    palette,
                    norm,
                    render_scale,
                    u2pt if native else (1, 0, 0, 1, -vb_x, -vb_y),
                )
                if "ternary" in sr:
                    mappable.set_clip_on(False)
            else:
                grid = model["dataset"].get("grids", {}).get(sr.get("grid", ""))
                if grid is None:
                    raise ValueError(f"series {sr['id']} references unknown grid")
                rows = chartmodel.grid_values(grid)
                mappable = _grid_image(
                    ax,
                    sr,
                    rows,
                    columns,
                    style,
                    render_scale,
                    (palette, norm),
                    (figure_w, figure_h),
                )
            if spec:
                cbar = _binned_colorbar(
                    ax, mappable, spec, u2pt if native else None, view_box, figure_w, figure_h
                )
            elif kind == "image" and "raster_extent" not in sr:
                cbar = fig.colorbar(mappable, ax=ax)
            else:
                cbar = None
            if kind == "image":
                decimals = spec.get("cell_groups", {}).get("value_label_decimals")
                if "labels" in grid or decimals is not None:
                    from . import chartcells

                    size = spec.get("cell_groups", {}).get("value_label_size")
                    chartcells.label_grid(
                        ax,
                        mappable,
                        {**grid, "values": rows},
                        decimals,
                        None if size is None else size / render_scale,
                    )
            if scale and not scale.get("category_color"):
                binned_scales.append((mappable, cbar, scale))
            if kind != "pie":
                mappable.set_gid(role)
                if "square_cells" in sr:
                    ownership[f"series:{sr['id']}"] = [mappable, *captions]
                else:
                    ownership[f"series:{sr['id']}"] = mappable if kind == "image" else [mappable]
            if cbar is None:
                continue
            if title := scale.get("colorbar_style", {}).get("title"):
                # A lower title measures its clearance from the outside of
                # the border. Retain the initial pen for subsequent edits.
                pen = (
                    cbar.outline.get_linewidth()
                    if title.get("side") == "bottom" and "cell" not in title
                    else None
                )
                scale_title_gaps[cbar.ax] = title["gap"], pen
            elif scale.get("colorbar_title") and cbar.orientation == "horizontal":
                scale_title_gaps[cbar.ax] = None, None
            # 只补 Origin 导入的色条；脚本图的色条存过排版的要照旧画。
            if "colorbar_rect" in (spec or {}):
                from . import chartcells

                chartcells.seal_scale(cbar, render_scale)
            edges = scale.get("colorbar_style", {}).get("edges")
            if edges:
                independent_scale_edges[cbar.ax] = edges
            cbar.ax.set_gid(f"tv-colorbar-{sr['id']}")
            ownership[f"axes:colorbar_{sr['id']}"] = [cbar.ax, cbar.ax.title] if spec else cbar.ax
            ownership[f"colorbar:{sr['id']}"] = cbar
            # 色条刻度字号同样按用户单位换算
            cbar.ax.tick_params(labelsize=10.0 / render_scale)
            continue
        xs, ys = chartmodel.series_coordinates(sr, model["dataset"]["columns"], configs[sr["axes"]])
        yerr_col = sr.get("yerr")
        yerr = model["dataset"]["columns"].get(yerr_col) if yerr_col else None
        if yerr is not None and style.get("error_direction") in ("plus", "minus"):
            zero = [0.0] * len(yerr)
            yerr = [zero, yerr] if style["error_direction"] == "plus" else [yerr, zero]
        if cats:
            # 类别位置 = 序号；x 列的文本值必须与轴类目逐位一致（不猜顺序）
            if xs != cats:
                raise ValueError("series categories do not match the axis categories")
            xs = list(range(len(cats)))
        elif sr["axes"] in series_x:
            xs = series_x[sr["axes"]]
        anchor = sr.get("bar_anchor")
        if anchor:
            xs, ys = chartbars.bar_tops(ownership["series:" + anchor["series"]].patches, anchor)
            if anchor.get("color") == "edge":
                from matplotlib.colors import to_hex

                style["color"] = to_hex(
                    ownership["series:" + anchor["series"]].patches[0].get_edgecolor()
                )
            elif anchor.get("color") == "face":
                from matplotlib.colors import to_hex

                key = (anchor["series"], "facecolor")
                shared_ink.setdefault(key, [key]).append((sr["id"], "color"))
                style["color"] = to_hex(
                    ownership["series:" + anchor["series"]].patches[0].get_facecolor()
                )
        if (error := sr.get("error_anchor")) and error.get("color") == "edge":
            style["color"] = ownership["series:" + error["symbol"]][0].get_markeredgecolor()
        label = str(style.pop("label", "") or "")
        artists = []
        if group := sr.get("row_groups"):
            symbols = group.get("symbols", {})
            if "marker" in sr.get("style_sources", {}):
                group = {**group, "symbols": {**symbols, "fixed_shape": style["marker"]}}
            elif "fixed_shape" in symbols:
                style["marker"] = symbols["fixed_shape"]
            grouped_lines["series:" + sr["id"]] = group
            columns = model["dataset"]["columns"]
            levels = chartmodel.row_group_levels(sr, columns)
            members = {}
            names = group.get("profile_columns")
            if names:
                positions = columns[sr["x"]]
                rows = zip(*(columns[k] for k in names), strict=True)
                for level, row in zip(levels, rows, strict=True):
                    px, py = members.setdefault(level, ([], []))
                    if px:
                        # Two worksheet rows of the same category share ink but are separate paths.
                        px.append(math.nan)
                        py.append(math.nan)
                    px.extend(positions)
                    py.extend(row)
            else:
                for x, y, level in zip(xs, ys, levels, strict=True):
                    px, py = members.setdefault(level, ([], []))
                    px.append(x)
                    py.append(y)
            ordinate_transform = None
            if "profile_axes" in group:
                owners = [axes[k] for k in group["profile_axes"]]
                ordinate_transform = (
                    chartconnections.profile_coordinates(ax, positions, owners) + ax.transData
                )
            for j, (level, (px, py)) in enumerate(members.items()):
                linestyle = "none"
                if kind == "line":
                    pattern = group["dashes"][j % len(group["dashes"])]
                    linestyle = (0, pattern) if pattern else "-"
                width = style.get("linewidth", 2.0)
                marked = None
                if spokes := group.get("spokes"):
                    # A missing vertex lifts the pen between observations. Only
                    # the measured ends carry markers, including duplicate rows.
                    cx = _pooled_mean({"x": px}, ["x"])
                    cy = _pooled_mean({"y": py}, ["y"])
                    marked = slice(1, None, 3)
                    px = [v for x in px for v in (cx, x, math.nan)]
                    py = [v for y in py for v in (cy, y, math.nan)]
                    width, linestyle = spokes["linewidth"], "-"
                # JSON integer group labels may return from a native worksheet
                # as doubles. Both representations identify the same group.
                label = (
                    str(int(level))
                    if isinstance(level, float) and level.is_integer()
                    else str(level)
                )
                (line,) = ax.plot(
                    px,
                    py,
                    markevery=marked,
                    label=label,
                    color=group["colors"][j % len(group["colors"])],
                    linewidth=width / render_scale,
                    linestyle=linestyle,
                    dash_capstyle="round",
                    alpha=style.get("alpha", 1),
                )
                if "zorder" in group:
                    line.set_zorder(group["zorder"])
                if ordinate_transform is not None:
                    line.set_transform(ordinate_transform)
                if "marker_gap" in group:
                    line.set_markersize(style["markersize"] / render_scale)
                    chartconnections.trim_marker_gaps(line, group["marker_gap"])
                if symbols := group.get("symbols"):
                    size = style["markersize"] / render_scale
                    markers = symbols["markers"]
                    if kind == "scatter" or names:
                        marker = (
                            next(m for m in markers if m["shape"] == symbols["fixed_shape"])
                            if "fixed_shape" in symbols
                            else markers[j % len(markers)]
                        )
                        chartconnections.set_group_marker(line, marker, size)
                    else:
                        chartconnections.group_symbol(line, markers[j], size, symbols["gap"])
                artists.append(line)
            if kind == "line" and group.get("symbols") and len(artists) > 1:
                _symbols_over_lines(artists)
        elif kind == "bar":
            kwargs = _safe_style(
                {
                    k: v
                    for k, v in style.items()
                    if k
                    in (
                        "color",
                        "facecolor",
                        "edgecolor",
                        "alpha",
                        "bar_width",
                        "visible",
                        "hatch",
                        "linewidth",
                        "capsize",
                    )
                }
            )
            if plane := sr.get("bar_plane"):
                if "width_fraction" in plane:
                    plane_widths[sr["id"]] = plane["width_fraction"] * chartbars.minimum_row_step(
                        xs
                    )
                    kwargs["width"] = plane_widths[sr["id"]]
                else:
                    owner = (plane["width_source"], "bar_width")
                    kwargs["width"] = plane_widths[plane["width_source"]]
                    shared_ink.setdefault(owner, [owner]).append((sr["id"], "bar_width"))
            if "bar_width_fraction" in style:
                positions = ys if sr.get("orientation") == "horizontal" else xs
                kwargs["width"] = style["bar_width_fraction"] * chartbars.mean_x_interval(positions)
                if not math.isfinite(kwargs["width"]):
                    raise ValueError("Column width exceeds the coordinate range")
            if "bar_width" in kwargs:
                kwargs["width"] = kwargs.pop("bar_width")
            if "color" in kwargs and "facecolor" not in kwargs:
                kwargs["facecolor"] = kwargs.pop("color")
            if "linewidth" in kwargs:
                kwargs["linewidth"] /= render_scale
            kwargs.update(_frame_options(ax, cfg.get("bar_frame")))
            kwargs["capsize"] = kwargs.get("capsize", 4.0) / render_scale
            missing_rows = []
            if sr["id"] in stacked:
                missing_rows = [i for i, value in enumerate(ys) if value == ""]
                if missing_rows:
                    ys = [0.0 if value == "" else value for value in ys]
                xs, kwargs["bottom"], kwargs["width"] = stacked[sr["id"]]
            if anchor_stack := sr.get("anchored_stack"):
                members = tuple(anchor_stack["members"])
                key = (members, anchor_stack["height_fraction"], anchor_stack["normalize"])
                if key not in anchored_segments:
                    anchored_segments[key] = chartbars.anchored_segments(columns, *key)
                kwargs["bottom"], ys = anchored_segments[key][sr["y"]]
                kwargs["width"] = anchor_stack["width_fraction"]
                xs = [0] * len(ys)
            if "width_column" in sr:
                kwargs["width"] = model["dataset"]["columns"][sr["width_column"]]
            if "fill_scale" in sr:
                spec = sr["fill_scale"]
                palette, norm = _binned_palette(spec)
                kwargs["facecolor"] = palette(norm(model["dataset"]["columns"][spec["column"]]))
            if spec := sr.get("radial_bars"):
                palette = spec["colors"]
                slots = chartbars.category_slots(columns[spec["group_column"]], len(palette))
                kwargs["facecolor"] = [palette[slot] for slot in slots]
                category_fills["series:" + sr["id"]] = (slots, list(palette))
            if spec := sr.get("grouped_intervals"):
                groups = columns[spec.get("group_column", sr["y"])]
                palette = spec["colors"]
                slots = chartbars.category_slots(groups, len(palette))
                kwargs["facecolor"] = [palette[slot] for slot in slots]
                category_fills["series:" + sr["id"]] = (slots, list(palette))
                if "group_column" not in spec:
                    _, headers, between = chartbars.grouped_rows(groups, spec["gap_fraction"])
                    grouped_row_ticks[sr["axes"]] = headers
                    ax.yaxis.set_minor_locator(matplotlib.ticker.FixedLocator(between))
            if bridge := sr.get("bridge"):
                groups = (
                    columns[bridge["group_column"]]
                    if "group_column" in bridge
                    else [None] * len(ys)
                )
                kwargs["bottom"], slots = chartbars.bridge_rows(ys, groups, bridge["subtotal_rows"])
                palette = bridge["colors"]
                kwargs["facecolor"] = [palette[slot] for slot in slots]
                category_fills["series:" + sr["id"]] = (slots, list(palette))
            if inks := sr.get("signed_fill"):
                kwargs["facecolor"] = [inks["positive" if y >= 0 else "negative"] for y in ys]
            if "bar_gradient" in sr:
                kwargs.setdefault("facecolor", sr["bar_gradient"][0])
            # Before 3.10 bar/barh accept sequences via color only.
            if "facecolor" in kwargs and not isinstance(kwargs["facecolor"], str):
                kwargs["color"] = kwargs.pop("facecolor")
            follows_fill = kwargs.get("edgecolor") == "face"
            if follows_fill:
                del kwargs["edgecolor"]
            if spec := sr.get("sample_histogram"):
                kwargs.update(bottom=spec["baseline"], width=spec["step"])
            if key := sr.get("baseline_column"):
                starts = model["dataset"]["columns"][key]
                if sr.get("orientation") == "horizontal":
                    kwargs["left"] = starts
                    xs = [end - start for start, end in zip(starts, xs, strict=True)]
                else:
                    kwargs["bottom"] = starts
                    ys = [end - start for start, end in zip(starts, ys, strict=True)]
            if sr.get("orientation") == "horizontal":
                if "width" in kwargs:
                    kwargs["height"] = kwargs.pop("width")
                artists = ax.barh(ys, xs, label=label or None, **kwargs)
            elif volume := sr.get("bar_volume") or solid_planes.get(sr["id"]):
                from . import chartvolumes

                owner = volume.get("width_source", sr["id"])
                if source := volume.get("shape_source"):
                    key = (source, "bar_shape")
                    shared_ink.setdefault(key, [key]).append((sr["id"], "bar_shape"))
                    volume = dict(volume, shape=volume_shapes[source])
                volume_shapes[sr["id"]] = volume.get("shape", "box")
                row_plane = sr["id"] in solid_planes
                if row_plane:
                    low, high = sorted(ax.get_ylim())
                    bottom = min(max(0, low), high)
                    starts = [bottom] * len(ys)
                    ys = [y - bottom for y in ys]
                    depths = [volume["position"]] * len(ys)
                    kwargs.pop("width")
                    fraction = solid_planes[owner]["width_fraction"]
                    offset = 0
                else:
                    group_size = len(volume_groups[owner])
                    if "width_fraction" in volume:
                        volume_fractions[owner] = volume["width_fraction"] / group_size
                    else:
                        key = (owner, "bar_width")
                        shared_ink.setdefault(key, [key]).append((sr["id"], "bar_width"))
                    if sr["id"] in volume_baselines:
                        starts = volume_baselines[sr["id"]]
                    elif "bottom" in kwargs:
                        starts = kwargs.pop("bottom")
                    else:
                        scale = (
                            ax.depth_projection["secondary_z"]
                            if "depth_axis" in volume
                            else ax.depth_projection
                        )
                        bottom = scale["limits"][0]
                        starts = [bottom] * len(ys)
                        ys = [end - bottom for end in ys]
                    if grid := volume.get("cell_grid"):
                        depths = chartmodel.matrix_positions(grid, "y")
                    else:
                        depths = chartmodel.point_positions(columns[volume["y_column"]])
                    fraction = volume_fractions[owner]
                    offset = volume_slots[sr["id"]] - (group_size - 1) / 2
                kwargs.pop("capsize", None)
                artists = chartvolumes.add(
                    ax,
                    xs,
                    depths,
                    starts,
                    ys,
                    volume,
                    label or None,
                    kwargs,
                    fraction,
                    offset,
                    from_floor=not row_plane and "baseline_column" not in sr,
                    plane_step=depth_steps[owner] if row_plane else None,
                )
                ax.volume_bars.extend(artists.patches)
            elif bridge and "group_column" in bridge:
                levels = list(dict.fromkeys(groups))
                artists = chartbars.panel_bars(ax, xs, ys, groups, levels, label or None, kwargs)
                header = bridge.get("panel_header")
                if header:
                    header = {
                        **header,
                        "fontfamily": layout_family(header["fontfamily"]),
                        "fontsize": header["fontsize"] / render_scale,
                    }
                panel_groups[sr["axes"]] = (levels, header)
            else:
                artists = ax.bar(xs, ys, yerr=yerr, label=label or None, **kwargs)
            if spec := sr.get("radial_bars"):
                first_rows = {}
                for row, group in enumerate(columns[spec["group_column"]]):
                    first_rows.setdefault(group, row)
                artists._tavotto_group_rows = list(first_rows.items())
            if anchor_stack:
                chartbars.position_anchored_bars(
                    ax, artists.patches, columns[sr["x"]], columns[anchor_stack["anchor_y"]]
                )
            if "hatchcolor" in style:
                for patch in artists.patches:
                    if hasattr(patch, "set_hatchcolor"):
                        patch.set_hatchcolor(style["hatchcolor"])
                    else:
                        patch._tavotto_hatchcolor = style["hatchcolor"]
            if "hatch_linewidth" in style:
                for patch in artists.patches:
                    width = style["hatch_linewidth"] / render_scale
                    if hasattr(patch, "set_hatch_linewidth"):
                        patch.set_hatch_linewidth(width)
                    else:
                        # Pre-3.10 exposes only global hatch ink width. The vector
                        # brush retains the per-rectangle width for the shared export.
                        patch._tavotto_hatch_linewidth = width

            if sr["id"] in stacked:
                # Numeric worksheet heights already use axis units. Matplotlib's
                # unit conversion may round (bottom + height) - bottom.
                for row, (rect, height) in enumerate(zip(artists.patches, ys, strict=True)):
                    rect.set_height(height)
                    if sr["indexed_stack"].get("paint_order") == "row":
                        # Later worksheet rows overpaint earlier ones at coincident X.
                        order = rect.get_zorder()
                        rect.set_zorder(order + row * math.ulp(order))
            for row in missing_rows:
                artists.patches[row]._tavotto_missing_height = True
            if "fill_opacity" in style or "face_tint" in style:
                for bar in artists.patches:
                    chartbars.apply_fill(bar, style)
            if follows_fill:
                for bar in artists.patches:
                    bar.set_edgecolor(bar.get_facecolor())
            # A spatial brush still paints its physical cap at zero pitch, and
            # its legend key keeps the series ink when category positions coincide.
            variable_pitch = sr["axes"] in series_x and (
                sr["id"] not in volume_shapes or "width_column" in sr
            )
            skip_zero = sr["id"] in stacked or "signed_fill" in sr or variable_pitch
            skip_narrow = sr["id"] in stacked or "width_column" in sr or variable_pitch
            if skip_zero or skip_narrow:
                # In barh the signed endpoint difference is the rectangle's width.
                # Its height is the thickness supplied by the worksheet.
                horizontal_widths = "width_column" in sr and sr.get("orientation") == "horizontal"
                for bar in artists.patches:
                    if (skip_zero and bar.get_height() == 0) or (
                        skip_narrow
                        and (bar.get_height() if horizontal_widths else bar.get_width()) <= 0
                    ):
                        if native:
                            empty_bars.add(bar)
                        else:
                            bar.set_visible(False)
        elif kind == "pie":
            from . import chartsectors

            wedges, labels, sector_centers[sr["id"]] = chartsectors.add(
                ax, sr, model["dataset"]["columns"], render_scale
            )
            sector_labels[sr["id"]] = labels
            artists = [*wedges, *(label for label, _, _ in labels)]
        elif kind == "region":
            from . import chartregions

            if sr.get("region", {}).get("shape") == "prediction_ellipses":
                source_id = sr["region"]["source"]
                source = series_by_id[source_id]
                artists = [
                    chartregions.add_predictions(
                        ax,
                        sr,
                        model["dataset"]["columns"],
                        source,
                        ownership["series:" + source_id],
                        render_scale,
                    )
                ]
            else:
                artists = [
                    chartregions.add(
                        ax, {**sr, "style": style}, model["dataset"]["columns"], render_scale
                    )
                ]
        elif kind == "band":
            kwargs = _safe_style(
                {
                    k: v
                    for k, v in style.items()
                    if k
                    in (
                        "facecolor",
                        "edgecolor",
                        "color",
                        "alpha",
                        "linewidth",
                        "linestyle",
                        "visible",
                    )
                }
            )
            if "linewidth" in kwargs:
                kwargs["linewidth"] /= render_scale
            if sr.get("to_axis_floor"):
                from . import chartdepth

                artists = [
                    chartdepth.fill_to_floor(
                        ax, xs, ys, ordinate=ordinate, label=label or None, **kwargs
                    )
                ]
            elif "histogram_normal" in sr:
                # Equal zorder preserves native group order: fill, outline, next fill.
                artists = [ax.fill_between(xs, ys, 0, zorder=2, label=label or None, **kwargs)]
            else:
                other = model["dataset"]["columns"][sr["y2"]]
                if "missing_rows" in sr:
                    xs, ys, other = chartmodel.interval_coordinates(
                        sr, model["dataset"]["columns"], configs[sr["axes"]]
                    )
                if edges := sr.get("boundary_series"):
                    ys = [v + displacements[edges[0]] for v in ys]
                    other = [v + displacements[edges[1]] for v in other]
                artists = [ax.fill_between(xs, ys, other, label=label or None, **kwargs)]
        elif kind == "errorbar":
            kwargs = _safe_style(
                {
                    k: v
                    for k, v in style.items()
                    if k in ("color", "linewidth", "linestyle", "alpha", "capsize", "visible")
                }
            )
            if "linewidth" in kwargs:
                kwargs["linewidth"] = kwargs["linewidth"] / render_scale
            band = "band_fill" in sr.get("error_anchor", {})
            if band:
                kwargs.update(capsize=0, zorder=1.9)
                anchors[sr["id"]] = {
                    **sr["error_anchor"],
                    "direction": style.get("error_direction"),
                }
            else:
                kwargs["capsize"] = kwargs.get("capsize", 4.0) / render_scale
            if style.get("cap_thickness") == "linewidth":
                kwargs["capthick"] = kwargs["linewidth"]
                shared_error_pens.add("series:" + sr["id"])
            artists = ax.errorbar(xs, ys, yerr=yerr, label=label or None, **kwargs)
            if band:
                artists._tavotto_error_band = True  # noqa: SLF001 — manifest names the attached band
        else:
            plot_style = _safe_style(style)
            if "marker_stride" in style and len(xs):
                # The stride selects symbols and always retains the last sample.
                # All rows remain on the line and in its editable worksheet.
                marks = list(range(0, len(xs), int(style["marker_stride"])))
                if marks[-1] != len(xs) - 1:
                    marks.append(len(xs) - 1)
                plot_style["markevery"] = marks
            if native and "linewidth" in style:
                plot_style["linewidth"] = float(style["linewidth"])
            if kind == "scatter":
                plot_style.setdefault("marker", "o")
                plot_style["linestyle"] = "none"
            for prop in ("markersize", "markeredgewidth"):
                if prop in plot_style:
                    plot_style[prop] /= render_scale
            if "percentile_guide" in sr:
                plot_style.update(transform=ax.get_xaxis_transform(), zorder=0.9)
            if sr.get("notched_box", {}).get("part") == "mean":
                plot_style["zorder"] = 1.5  # Over the box body, under its median line.
            width = (
                float(plot_style.pop("linewidth", 2.0))
                if native
                else float(plot_style.pop("linewidth", 2.0) or 2.0)
            )
            if ref := sr.get("reference_line"):
                pen = dict(plot_style, linewidth=width / render_scale, label=label or None)
                _reference_line(ax, pen, render_scale, reference=ref)
            else:
                ax.plot(xs, ys, linewidth=width / render_scale, label=label or None, **plot_style)
            artists = [ax.lines[-1]]
            if native and (
                "line_join" in sr
                or "segment_heads" in sr
                or any("stroke_cap" in m for m in sr.get("marker_geometry", ()))
            ):
                from .chartpathclip import preserve_rows

                preserve_rows(artists[0])
            if "line_cap" in sr:
                artists[0].set_solid_capstyle(sr["line_cap"])
            if "line_join" in sr:
                artists[0].set_solid_joinstyle(sr["line_join"])
                artists[0].set_dash_joinstyle(sr["line_join"])
            if ref or "dash_stroke" in sr:
                stroke = sr.get("dash_stroke", {"patterns": {}})
                chartconnections.apply_dash_stroke(
                    artists[0],
                    stroke,
                    unit=stroke.get("unit_pt", 0) / render_scale,
                    curve=True,
                    reference=bool(ref),
                )
            if "interval" in sr or sr.get("separate_strokes"):
                chartconnections.separate_strokes(artists[0])
            if "segment_heads" in sr:
                from . import chartarrows

                chartarrows.attach(artists[0], sr["segment_heads"], render_scale)
            if "interval" in sr and "cap" not in sr["interval"]:
                artists[0]._tavotto_vertical_sample = True
            if "marker_geometry" in sr:
                artists[0]._tavotto_sample_profiles = sr["marker_geometry"]
            data_transform = ax.transData
            if offset := displacements[sr["id"]]:
                from matplotlib.transforms import Affine2D

                data_transform = Affine2D().translate(0, offset) + data_transform
                artists[0].set_transform(data_transform)
            if gap := sr.get("sample_means", {}).get("marker_gap"):
                chartconnections.trim_marker_gaps(artists[0], gap)
            if "event_span" in sr:
                span = sr["event_span"]
                if "end_column" in span:
                    strokes = chartconnections.event_strokes(
                        span["axis"], endpoints=columns[span["end_column"]]
                    )
                else:
                    strokes = chartconnections.event_strokes(
                        span["axis"], span.get("length"), baseline=span.get("baseline")
                    )
                calibrated = "angle_scale" in configs[sr["axes"]].get("polar", {})
                if head := span.get("head_pt"):
                    chartconnections.draw_endpoint_heads(
                        artists[0],
                        span["axis"],
                        *(size / render_scale for size in head),
                        at_start="baseline" in span,
                        filled_head=span.get("filled_head", True if calibrated else None),
                    )
                artists[0].set_transform(strokes + data_transform)
                if calibrated:
                    # Viewer intersects the layer rectangle with a sector. The
                    # shaft and its endpoint head share this graphics context.
                    artists[0].set_clip_path(ax._angular_clip)
                    artists[0].set_clip_box(ax.bbox)
            if anchor and anchor.get("gaps"):
                bars = ownership["series:" + anchor["series"]].patches
                artists[0].set_transform(chartconnections.gap_strokes(bars) + data_transform)
            if sr.get("connection") == "akima":
                artists[0].set_transform(chartconnections.akima(ax) + data_transform)
            elif sr.get("connection") == "delaunay":
                artists[0].set_transform(chartconnections.delaunay() + data_transform)
            elif sr.get("connection") in ("modified_bezier", "bspline"):
                stroke = chartconnections.smooth(sr["connection"], ax)
                artists[0].set_transform(artists[0].get_transform() + stroke)
            if "ternary" in sr:
                # A pure component sits on a vertex; the complete marker is visible there.
                artists[0].set_clip_on(False)
        # 语义角色标记：完整产物（线/柱/marker/误差成员）都带角色 id（matplotlib gid → SVG id）
        ownership[f"series:{sr['id']}"] = artists
        for j, artist in enumerate(_iter_artists(artists)):
            if not configs[sr["axes"]].get("data_visible", True):
                if native:
                    hidden_data_artists.append(artist)
                else:
                    artist.set_visible(False)
            if (kind in ("line", "scatter") or "boundary_series" in sr) and cfg.get("line_frame"):
                artist.set(**_frame_options(ax, cfg["line_frame"]))
            if "bar_plane" in sr and sr["id"] not in solid_planes:
                chartspatial.place_bar(artist, ax, projection, sr["bar_plane"])
            elif projection and "bar_volume" not in sr and sr["id"] not in solid_planes:
                from . import chartdepth

                if anchor and anchor["series"] in solid_planes:
                    low, high = projection["limits"]
                    level = (solid_planes[anchor["series"]]["position"] - low) / (high - low)
                else:
                    level = chartmodel.series_depth(projection, model["column_metadata"], sr["y"])
                chartdepth.place(artist, ax, projection, level, ordinate=ordinate)
            artist.set_gid(f"{role}-{j + 1}" if j else role)
    span_artists = {}
    for key, ax in axes.items():
        if spans := configs[key].get("x_spans"):
            from tavotto.engine import chartregions

            group = [chartregions.add_span(ax, span, render_scale) for span in spans]
            role = "axes:" + key
            previous = ownership[role]
            ownership[role] = [*(previous if isinstance(previous, list) else [previous]), *group]
            span_artists[key] = group
    band_label_groups = []
    for key, cfg in configs.items():
        if group := cfg.get("band_end_labels"):
            labels = chartspatial.add_band_labels(axes[key], group, ownership, render_scale)
            ownership["axes:" + key].extend(labels)
            band_label_groups.append(labels)
    if native:
        for item in model.get("texts", []):
            if "series_end" in item:
                line = ownership["series:" + item["series_end"]][0]
                ownership["text:" + item["id"]] = _line_end_label(
                    line.axes, item, line, displacements[item["series_end"]]
                )
    mean_marker_groups = {}
    mean_artists = {}
    identity_artists = {}
    power_artists = {}
    panel_strips = {}
    bound_artists = {}
    guide_labels = []
    top_titles = []
    label_tables = {}
    edge_length_ratios = {}
    tick_geometries = {}
    inherited_tick_inks = []
    axis_inks = [
        (axes[key], side, ownership["series:" + link["series"]], link["shade"])
        for key, cfg in configs.items()
        for side, link in cfg.get("spine_fill_links", {}).items()
    ] + [
        (axes[key], target, ownership["series:" + sid][0], None)
        for key, cfg in configs.items()
        for target, sid in cfg.get("curve_inks", {}).items()
    ]
    # Capture the inherited pen as the original before instrumenting the axes.
    if axis_inks:
        chartbars.apply_axis_inks(axis_inks)
    for key, ax_cfg in configs.items():
        ax = axes[key]
        # Keep the existing plot gids when a chart gains drawing objects.
        if "direction_arrows" in ax_cfg:
            _direction_arrows(ax, ax_cfg, ownership, render_scale, overlays=True)
        if spec := ax_cfg.get("mean_markers"):
            from . import chartmeanmarkers

            group = chartmeanmarkers.draw(
                ax, spec, model["dataset"]["columns"], ownership, render_scale
            )
            # The final SVG places each box at its own source node. Keep the
            # mean in that box's paint slot, above its fill and below its data.
            for sample, (marker, _) in zip(spec["samples"], group, strict=True):
                ownership["series:" + sample["edge_series"]].append(marker)
            mean_marker_groups[key] = group
        if bounds := ax_cfg.get("bound_guides"):
            count = len(panel_groups[key][0]) if key in panel_groups else 1
            lines = _bound_lines(ax, bounds, count, render_scale)
            role = "axes:" + key
            members = ownership[role]
            ownership[role] = (
                [*members, *lines.values()]
                if isinstance(members, list)
                else [members, *lines.values()]
            )
            bound_artists[key] = lines
        if key in panel_groups:
            levels, header = panel_groups[key]
            if header:
                strip = chartbars.panel_strip(ax, levels, header)
                panel_strips[key] = strip
                role = "axes:" + key
                members = ownership[role]
                ownership[role] = (
                    [*members, *strip] if isinstance(members, list) else [members, *strip]
                )
        if guide := ax_cfg.get("identity_line"):
            line = _reference_line(ax, guide, render_scale)
            line.set_gid("tv-identity-" + key)
            _reference_dashes(line, ax_cfg, render_scale)
            role = "axes:" + key
            members = ownership[role]
            ownership[role] = [*members, line] if isinstance(members, list) else [members, line]
            identity_artists[key] = line
        if guides := ax_cfg.get("power_guides"):
            lines = []
            for index, guide in enumerate(guides):
                line = _reference_line(ax, guide["pen"], render_scale, power=guide)
                line.set_gid(f"tv-guide-{key}-{index}")
                lines.append(line)
                if native and "caption" in guide:
                    label = ownership["text:" + guide["caption"]]
                    label.set(ha="center", va="bottom", rotation_mode="anchor")
                    guide_labels.append((line, label))
            role = "axes:" + key
            members = ownership[role]
            ownership[role] = [*members, *lines] if isinstance(members, list) else [members, *lines]
            power_artists[key] = lines
        for dim, guide in ax_cfg.get("mean_lines", {}).items():
            location = _pooled_mean(model["dataset"]["columns"], guide["columns"])
            draw = ax.axvline if dim == "x" else ax.axhline
            artist = draw(
                location,
                color=guide["color"],
                linewidth=guide["linewidth"] / render_scale,
                linestyle=guide["linestyle"],
                label="_nolegend_",
                zorder=1.9,
            )
            artist.set_gid(f"tv-mean-{key}-{dim}")
            _reference_dashes(artist, ax_cfg, render_scale)
            role = "axes:" + key
            members = ownership[role]
            ownership[role] = [*members, artist] if isinstance(members, list) else [members, artist]
            mean_artists.setdefault(key, {})[dim] = artist
        cats = ax_cfg.get("categories")
        if cats:
            ax.set_xticks(list(range(len(cats))))
            ax.set_xticklabels(cats)
        elif key in category_ticks:
            ticks = category_ticks[key]
            ax.xaxis.set_major_locator(matplotlib.ticker.FixedLocator(list(ticks)))
            ax.xaxis.set_major_formatter(lambda x, _, names=ticks: names.get(x, ""))
        if column := ax_cfg.get("y_category_column"):
            levels = chartmodel.category_positions(model["dataset"]["columns"][column])
            ticks = (
                {start: label for start, (_, label) in grouped_row_ticks[key].items()}
                if key in grouped_row_ticks
                else {i: name for name, i in levels.items()}
            )
            ax.yaxis.set_major_locator(matplotlib.ticker.FixedLocator(list(ticks)))
            ax.yaxis.set_major_formatter(lambda y, _, names=ticks: names.get(y, ""))
        # 轴家具的 pt 量按用户单位换算（刻度字号/线长/线宽）
        ax.tick_params(
            labelsize=10.0 / render_scale, length=3.5 / render_scale, width=0.8 / render_scale
        )
        mark_geometry = ax_cfg.get("tick_geometry")
        if mark_geometry:
            for dim in {name[0] for name in ax_cfg["tick_marks"]}:
                tick_geometries[getattr(ax, dim + "axis")] = mark_geometry
        for dim, marks in sorted(ax_cfg.get("secondary_ticks", {}).items()):
            edge = _secondary_ticks(
                ax,
                dim,
                marks,
                ax_cfg.get("tick_divisors", {}),
                ax_cfg.get("opposite_ticks", {}).get(dim),
                near=dim + "_axis_side" in ax_cfg
                and (
                    dim == "x"
                    or dim in ax_cfg.get("opposite_ticks", {})
                    or "tick_anchors" in ax_cfg
                ),
            )
            if mark_geometry:
                tick_geometries[getattr(edge, dim + "axis")] = mark_geometry
            if native and dim == "x" and (policy := ax_cfg.get("top_xlabel_layout")):
                family = layout_family(policy["fontfamily"])
                title = ownership["text:" + policy["text"]]
                title.set_fontfamily(family)
                edge.tick_params(axis="x", which="major", labelfontfamily=family)
                top_titles.append((ax, edge.xaxis, title, policy))
            if dim in (ratios := ax_cfg.get("secondary_minor_tick_length_ratio", {})):
                edge_length_ratios[edge] = {dim: ratios[dim]}
            owned = ownership["axes:" + key]
            ownership["axes:" + key] = [*(owned if isinstance(owned, list) else [owned]), edge]
        if table := ax_cfg.get("tick_label_table"):
            from matplotlib.ticker import FixedLocator

            seats = list(range(1, len(table["columns"]) + 1))
            labels = (
                [table["text"]] * len(seats)
                if "text" in table
                else [
                    table["prefix"]
                    + str(sum(v != "" and v is not None for v in columns[k]))
                    + table["suffix"]
                    for k in table["columns"]
                ]
            )
            ax.xaxis.set_major_locator(FixedLocator(seats))
            chartbars.set_row_tick_labels(ax.xaxis, labels)
            inner = ax.secondary_xaxis("bottom")
            for spine in inner.spines.values():
                spine.set_visible(False)
            inner.xaxis.set_major_locator(FixedLocator(seats))
            chartbars.set_row_tick_labels(inner.xaxis, table["labels"])
            inner.tick_params(
                axis="x",
                which="both",
                length=0,
                top=False,
                bottom=False,
                labelbottom=True,
                labeltop=False,
            )
            owned = ownership["axes:" + key]
            ownership["axes:" + key] = [*(owned if isinstance(owned, list) else [owned]), inner]
            label_tables[ax] = inner, table.get("padding_em", 0)
        for dim in ax_cfg.get("mirrored_tick_labels", ()):
            side = "labelright" if dim == "y" else "labeltop"
            ax.tick_params(axis=dim, which="major", **{side: True})
        owner = configs[ax_cfg.get("right_y_of", key)]
        if front := owner.get("depth_projection", {}).get("camera", {}).get("front_ticks"):
            # 次刻度长是主刻度的一半。写在刻度本身上，用户改过后画的就是用户的值。
            ax.tick_params(axis="both", which="minor", length=front["length"] / 2 / render_scale)
        if (
            spatial_ticks := ax_cfg.get("depth_projection", {})
            .get("camera", {})
            .get("spatial_ticks")
        ):
            if spatial_ticks["labels"] == "auto_numeric":
                from .chartplanetext import NumericScaleLabels

                ax.xaxis.set_major_formatter(NumericScaleLabels())
                ax.yaxis.set_major_formatter(NumericScaleLabels())

            def set_arms(level, style, factor=1):
                inward, outward = style["inward"], style["outward"]
                direction = "inout" if inward and outward else "in" if inward else "out"
                length = style["length"] * (int(inward) + int(outward)) * factor / render_scale
                ax.tick_params(which=level, direction=direction, length=length)
                if hasattr(ax, "zaxis"):
                    ax.tick_params(axis="z", which=level, direction=direction, length=length)

            set_arms("major", spatial_ticks)
            if minor := spatial_ticks.get("minor"):
                set_arms("minor", minor)
            elif "back_planes" in ax_cfg["depth_projection"]["camera"]:
                set_arms("minor", spatial_ticks, 0.5)
        for group, marks in ax_cfg.get("tick_marks", {}).items():
            dimension, level = group.split("_")
            near, far = ("bottom", "top") if dimension in ("x", "z") else ("left", "right")
            style = {prop: marks[prop] for prop in ("width", "length", "color") if prop in marks}
            if "cap" in marks:
                _cap_ticks(
                    getattr(ax, dimension + "axis"),
                    level,
                    marks["cap"],
                    scale=mark_geometry["length_scale"]
                    if mark_geometry and "tick_anchors" in ax_cfg
                    else 1,
                )
            if style.get("color") == "spine":
                host = axes[ax_cfg.get("right_y_of", key)]
                right_ordinate = dimension == "y" and (
                    "right_y_of" in ax_cfg or ax_cfg.get("y_axis_side") == "right"
                )
                spine = far if marks["far"] or (right_ordinate and not marks["near"]) else near
                source = host.spines[spine]
                style["color"] = source.get_edgecolor()
                inherited_tick_inks.append((ax, dimension, level, source, "color"))
            ax.tick_params(
                axis=dimension,
                which=level,
                direction=marks["direction"],
                **style,
                **{near: marks["near"], far: marks["far"]},
            )
        # A mirrored frame supplies the fallback ink, never an override
        # for explicitly coloured marks. Resolve both links in the same pass.
        for dimension, mirror in ax_cfg.get("mirrored_axis_pens", {}).items():
            sides = ("bottom", "top") if dimension == "x" else ("left", "right")
            source = ax.spines[sides[0 if mirror["source"] == "near" else 1]]
            for level in ("major", "minor"):
                if "color" not in ax_cfg.get("tick_marks", {}).get(f"{dimension}_{level}", {}):
                    inherited_tick_inks.append((ax, dimension, level, source, "color"))
        for dimension, side in ax_cfg.get("tick_label_spines", {}).items():
            host = axes[ax_cfg.get("right_y_of", key)]
            source = host.spines[side]
            ax.tick_params(axis=dimension, which="both", labelcolor=source.get_edgecolor())
            inherited_tick_inks.append((ax, dimension, "both", source, "labelcolor"))
        for spine in ax.spines.values():
            spine.set_linewidth(0.8 / render_scale)
        if rim := ax_cfg.get("polar", {}).get("angular_ticks", {}).get("rim"):
            width = rim["linewidth"] / render_scale
            for spine in ax.spines.values():
                spine.set_linewidth(width)
            ax.tick_params(axis="x", which="both", width=width)
        if rim := ax_cfg.get("polar", {}).get("category_rim"):
            width = rim["linewidth"] / render_scale
            spine = ax.spines["polar"]
            spine.set_linewidth(width)
            spine.set_edgecolor(rim["color"])
            spine.set_visible(rim["visible"])
            for level, share in (("major", 1), ("minor", 0.5)):
                direction = rim[level]
                # 角度轴的外侧刻度是 tick2；次刻度长度是主刻度的一半。
                ax.tick_params(
                    axis="x",
                    which=level,
                    bottom=False,
                    top=rim["visible"] and direction is not None,
                    direction=direction or "in",
                    length=rim["length"] * share / render_scale,
                    width=width,
                    color=rim["color"],
                )
        if rim := ax_cfg.get("polar", {}).get("angular_rim"):
            _outer_angle_ticks(ax, rim, ax_cfg["polar"]["angular_step_deg"], render_scale)
        if box := ax_cfg.get("polar", {}).get("label_box"):
            ax._label_box = {key: value / render_scale for key, value in box.items()}
        if "rulers" in ax_cfg.get("polar", {}):
            for dim, side in (("x", "top"), ("y", "left")):
                marks = ax_cfg["tick_marks"][dim + "_major"]
                ax.spines[side].set_linewidth(marks["width"])
                ax.spines[side].set_edgecolor(marks["color"])
                ax.tick_params(axis=dim, which="minor", direction=marks["direction"])
        if angular := ax_cfg.get("inner_angular_axis"):
            ax.spines["bottom"].set_linewidth(angular["linewidth"] / render_scale)
        if "sector_column" in ax_cfg.get("polar", {}):
            ax.spines["polar"].set_linewidth(
                ax_cfg["tick_marks"]["x_major"]["width"] / render_scale
            )
        if ax_cfg.get("xlabel"):
            ax.set_xlabel(str(ax_cfg["xlabel"]), fontsize=10.0 / render_scale)
        if ax_cfg.get("ylabel"):
            ax.set_ylabel(str(ax_cfg["ylabel"]), fontsize=10.0 / render_scale)
        if native:
            for dim, name in (
                ("x", "xlabel_tick_clearance"),
                ("y", "left_ylabel_layout"),
                ("y", "right_ylabel_layout"),
            ):
                policy = ax_cfg.get(name, {})
                if anchor := policy.get("alignment"):
                    title = getattr(ax, dim + "axis").label
                    title.set(ha=anchor["ha"], va=anchor["va"], rotation_mode="anchor")
                if name == "left_ylabel_layout" or anchor:
                    if "fontfamily" in policy:
                        getattr(ax, dim + "axis").label.set_fontfamily(
                            layout_family(policy["fontfamily"])
                        )
                    if "tick_fontfamily" in policy:
                        ax.tick_params(
                            axis=dim,
                            which="major",
                            labelfontfamily=layout_family(policy["tick_fontfamily"]),
                        )
    tick_length_ratios = {
        axes[key]: cfg["minor_tick_length_ratio"]
        for key, cfg in configs.items()
        if "minor_tick_length_ratio" in cfg
    }
    tick_length_ratios.update(edge_length_ratios)
    for sr in model["series"]:
        if "height_colors" in sr.get("bar_volume", {}):
            for patch in ownership["series:" + sr["id"]].patches:
                patch.svg_height_fills = []
    paired = None
    column_symbols = [
        (ownership["series:" + sid][0], anchor["markers"])
        for sid, anchor in anchors.items()
        if "markers" in anchor
    ]
    if column_symbols:
        for line, profiles in column_symbols:
            chartconnections.apply_marker_geometry(line, profiles, column_top=True)
    if not native:
        for key, panel in panel_groups.items():
            chartbars.panel_ticks(axes[key], category_ticks[key], panel[0])
    for key, cfg in configs.items():
        if cfg.get("data_on_top"):
            _draw_data_on_top(axes[key], clip=cfg.get("clip_data", False))
        if cfg.get("grid_x_over_y"):
            axes[key].yaxis.set_zorder(axes[key].xaxis.get_zorder() - 0.01)
        edges = _paired_edges(axes[key], cfg)
        if "axis_paint" in cfg:
            _paint_axes(
                axes[key],
                cfg["axis_paint"],
                paired=bool(edges),
                clipped=cfg.get("clipped_spines", ()),
            )
        if cfg.get("labels_over_data"):
            _draw_labels_over_data(
                axes[key], "axis_paint" in cfg, anchored="tick_anchors" in cfg, edges=edges
            )
    grid_strokes = [
        (axes[key], stroke, stroke.get("unit_pt", 0) / render_scale)
        for key, cfg in configs.items()
        if (stroke := cfg.get("grid_dash_stroke"))
    ]
    hidden_scales = {
        axes[key]: cfg["hidden_scales"] for key, cfg in configs.items() if cfg.get("hidden_scales")
    }
    scatter_orders = [
        (
            ownership["series:" + sr["id"]][0],
            chartmodel.marker_order(sr, model["dataset"]["columns"]),
        )
        for sr in model["series"]
        if "row_order" in sr and sr["kind"] == "scatter"
    ]
    bar_orders = [
        (ownership["series:" + sr["id"]].patches, sr["row_order"])
        for sr in model["series"]
        if "row_order" in sr and sr["kind"] == "bar"
    ]
    if native:
        from tavotto.engine.bridgeboot import load_render_modules
        from tavotto.engine.chartmanifest import render_scaffold

        legend_follow = (
            _scaffold_legends(
                fig,
                axes[first["id"]],
                ownership,
                legend,
                metadata=model.get("column_metadata", {}),
                axes=axes,
                series_axes={
                    sr["id"]: axes[configs[sr["axes"]].get("right_y_of", sr["axes"])]
                    for sr in model["series"]
                },
                box_handles={
                    ownership["series:" + sr["id"]][0]: part
                    for sr in model["series"]
                    if (part := sr.get("quartile_box", {}).get("part"))
                    in ("upper", "lower", "body", "median")
                },
                key_edges={
                    sr["id"]: color
                    for sr in model["series"]
                    if (color := sr.get("bar_plane", {}).get("key_edge"))
                },
                marker_gaps={
                    line: None if symbols.get("legend_marker_only") else symbols["legend_gap"]
                    for sr in model["series"]
                    if sr["kind"] == "line" and (symbols := sr.get("row_groups", {}).get("symbols"))
                    if "legend_gap" in symbols or symbols.get("legend_marker_only")
                    for line in ownership["series:" + sr["id"]]
                }
                | {
                    ownership["series:" + sr["id"]][0]: None
                    for sr in model["series"]
                    if "end_column" in sr.get("event_span", {})
                },
                region_handles={
                    ownership["series:" + sr["id"]][0]: (
                        ownership["series:" + sr["region"]["center_series"]][0]
                        if "center_series" in sr["region"]
                        else None
                    )
                    for sr in model["series"]
                    if "region" in sr
                },
                u2pt=u2pt,
                w_pt=w_pt,
                h_pt=h_pt,
                render_scale=render_scale,
                runtime=load_render_modules(),
            )
            if legend
            else None
        )
        bar_value_labels = []
        interval_series = {s["id"] for s in model["series"] if "grouped_intervals" in s}
        for note in model.get("texts", []):
            if value := note.get("bar_value"):
                bar = ownership["series:" + value["series"]].patches[value["row"]]
                label = ownership["text:" + note["id"]]
                label._tavotto_data_axes = bar.axes
                # Task names beside floating bars mask the grid behind them.
                if (
                    "end_label_column" in value
                    and value["series"] in interval_series
                    and chartlooks.applies("interval_rows")
                ):
                    label.set_bbox(
                        dict(facecolor="white", edgecolor="none", boxstyle="square,pad=0.2")
                    )
                chartbars.position_value_label(label, note, bar, ())
                bar_value_labels.append((note, bar))
        # 边缘直方图那层盖在主图上面，Origin 里主图的对角线仍压在柱子上。
        # 多个旋转图层时挪到最后画的那一层。
        rotated = [key for key, cfg in configs.items() if "rotation" in cfg]
        if rotated and identity_artists and chartlooks.applies("rotated_layers"):
            for line in identity_artists.values():
                _draw_above(axes[rotated[-1]], line)
        fig._tavotto_line_step = model.get("line_step")
        paired = render_scaffold(
            fig,
            ownership,
            frame,
            list(patches),
            salt=salt,
            coordinate_space="scene-viewport-pt",
            check_font_faces=check_font_faces,
            binned_scales=binned_scales,
            legend_follow=legend_follow,
            visibility_titles=[
                (
                    getattr(axes[key], dim + "axis"),
                    [
                        (
                            ownership["series:" + row["series"]],
                            chartmodel.worksheet_caption(
                                {
                                    **cfg["axis_label_links"][dim],
                                    "column": series_by_id[row["series"]][dim],
                                },
                                row["fallback"],
                                metadata,
                            ),
                        )
                        for row in rows
                    ],
                )
                for key, cfg in configs.items()
                for dim, rows in cfg.get("axis_label_sources", {}).items()
            ],
            visibility_legends=[item["id"] for item in legend if item.get("follow_visibility")],
            frames_over_keys=[item["id"] for item in legend if item.get("frame_over_keys")],
            mirrored_axis_pens={
                axes[key]: cfg["mirrored_axis_pens"]
                for key, cfg in configs.items()
                if "mirrored_axis_pens" in cfg
            },
            inherited_tick_inks=inherited_tick_inks,
            axis_inks=axis_inks,
            gradient_bars=[
                sr["id"]
                for sr in model["series"]
                if "bar_gradient" in sr or sr.get("style", {}).get("marker_shading")
            ],
            grouped_lines=grouped_lines,
            row_tables={axes[key]: table for key, table in grouped_row_ticks.items()},
            open_edges=[
                axes[s["axes"]]
                for s in model["series"]
                if "group_column" in s.get("grouped_intervals", {})
                and chartlooks.applies("interval_rows")
            ],
            panel_ticks={
                axes[key]: (category_ticks[key], panel[0], panel_strips.get(key))
                for key, panel in panel_groups.items()
            },
            anchored_edges={
                axes[key]: {
                    dim: cfg[field]
                    for dim, field in (("x", "x_axis_at_y_min"), ("y", "y_axis_at_x_min"))
                    if field in cfg
                }
                for key, cfg in configs.items()
                if "x_axis_at_y_min" in cfg or "y_axis_at_x_min" in cfg
            },
            range_views=chartregions.bind_views(
                model["range_views"], span_artists, configs, axes, ownership
            )
            if model.get("range_views")
            else (),
            hidden_data_artists=hidden_data_artists,
            empty_bars=empty_bars,
            hidden_scales=hidden_scales,
            grid_strokes=grid_strokes,
            translated_range=(model["translated_range"], axes)
            if "translated_range" in model
            else None,
            shared_x_ranges=[
                [axes[key] for key in group] for group in model.get("shared_x_ranges", ())
            ],
            category_fills=category_fills,
            label_visibility_groups=task_label_groups.values(),
            signed_fills={
                "series:" + sr["id"]: (sr["signed_fill"], model["dataset"]["columns"][sr["y"]])
                for sr in model["series"]
                if "signed_fill" in sr
            },
            unlabelled_ticks=[
                (
                    getattr(axes[key], dim + "axis"),
                    chartmodel.tick_positions(binding, model["dataset"]["columns"]),
                    binding["unlabelled_step"],
                )
                for key, cfg in configs.items()
                for dim, binding in cfg.get("tick_columns", {}).items()
                if "unlabelled_step" in binding
            ],
            independent_scale_edges=independent_scale_edges,
            scale_title_gaps=scale_title_gaps,
            top_xlabels=top_titles,
            font_cells=font_cells,
            guide_labels=guide_labels,
            label_tables=label_tables,
            ylabels={
                axes[key]: policy
                for key, cfg in configs.items()
                if (policy := cfg.get("left_ylabel_layout") or cfg.get("right_ylabel_layout"))
            },
            tick_clearances=_tick_clearances(
                model, configs, axes, label_tables, {axes[key] for key in grouped_row_ticks}
            ),
            date_tick_units=[
                (axes[key].xaxis, cfg["date_tick_unit_pt"])
                for key, cfg in configs.items()
                if "date_tick_unit_pt" in cfg
            ],
            xlabel_clearances={
                axes[key]: cfg["xlabel_tick_clearance"]
                for key, cfg in configs.items()
                if "xlabel_tick_clearance" in cfg
            },
            stroke_sources={id(stroke): stroke.lines for stroke in linked_frames.values()},
            tick_length_ratios=tick_length_ratios,
            tick_geometries=tick_geometries,
            indexed_bars=clusters,
            collapse_hidden_columns={
                key for key, cfg in configs.items() if cfg.get("collapse_hidden_columns")
            },
            bar_positions=stacked,
            series_anchors=anchors,
            linked_line_styles=shared_ink,
            band_label_groups=band_label_groups,
            bar_value_labels=bar_value_labels,
            sector_label_inks=[
                (label, wedge, ink_for)
                for labels in sector_labels.values()
                for label, wedge, ink_for in labels
                if ink_for is not None
            ],
            line_label_colors={
                "text:" + note["id"]: ownership["series:" + note["series_end"]][0]
                for note in model.get("texts", [])
                if "series_end" in note and note["color"] == "auto"
            },
            linked_error_pens=shared_error_pens,
            column_symbols=column_symbols,
            scatter_orders=scatter_orders,
            bar_orders=bar_orders,
            marker_geometry=[
                (ownership["series:" + sr["id"]][0], geometry)
                for sr in model["series"]
                if (
                    geometry := sr.get("marker_geometry")
                    or sr.get("quartile_box", {}).get("markers")
                )
            ],
            relative_marker_edges=[
                (ownership["series:" + sr["id"]][0], spec["edge_width_ratio"])
                for sr in model["series"]
                if "edge_width_ratio" in (spec := sr.get("quartile_box", {}))
            ],
            mean_marker_groups=[
                (members, configs[key]["mean_markers"].get("edge_width_ratio"))
                for key, members in mean_marker_groups.items()
            ],
            bar_fills=[
                (ownership["series:" + sr["id"]], sr["style"])
                for sr in model["series"]
                if sr["kind"] == "bar"
                and ("fill_opacity" in sr.get("style", {}) or "face_tint" in sr.get("style", {}))
            ],
            face_edges=[
                ownership["series:" + sr["id"]]
                for sr in model["series"]
                if sr["kind"] == "bar" and sr.get("style", {}).get("edgecolor") == "face"
            ],
            series_orders=[
                cfg["series_order"] for cfg in configs.values() if "series_order" in cfg
            ],
            alpha_steps={
                "series:" + sr["id"]: sr["style"]["alpha_steps"]
                for sr in model["series"]
                if "alpha_steps" in sr.get("style", {})
            },
            outline_text=outline_text,
            **({"complete_frame": True} if complete_frame else {}),
        )
    else:
        if anchors:
            chartbars.follow_series_anchors(anchors, ownership, set())
        if grid_strokes:
            chartconnections.apply_grid_strokes(grid_strokes)
        fig.canvas.draw()  # realize transforms & locators（exp2 口径）
    # 轴分数（matplotlib 原生、y-up）：display(72dpi) 减轴原点、除轴尺寸。
    # figure 1 display px = 1 场景用户单位；display y-up 的轴底 = vb_h - (rect 底偏移)。
    # These coordinates are a separate compute result. Native previews use
    # the manifest and layout facts, which always describe the full drawing.
    for sr in model["series"] if include_series_points else ():
        if sr["kind"] in ("image", "contour", "chord"):
            continue
        ax = axes[sr["axes"]]
        if (
            projection := chartmodel.series_projection(configs, sr["axes"])
        ) and "source" in projection:
            if chartmodel.series_depth(projection, model["column_metadata"], sr["y"]) is None:
                points[sr["id"]] = []
                continue
        cats = configs[sr["axes"]].get("categories")
        ax_disp_left, ax_disp_bottom, ax_w_px, ax_h_px = ax.bbox.bounds
        if not native:
            ax_x, ax_y, ax_w_px, ax_h_px = configs[sr["axes"]]["rect"]
            ax_disp_left = ax_x - vb_x
            ax_disp_bottom = vb_h - (ax_y + ax_h_px - vb_y)
        if "reference_line" in sr:
            xs, ys = ownership[f"series:{sr['id']}"][0].get_data()
        elif sr.get("region", {}).get("shape") == "panel_span":
            xs, ys = chartregions.panel_corners(
                sr, model["dataset"]["columns"], ax.get_xlim(), ax.get_ylim()
            )
        elif "interval" in sr:
            # One anchor per observation. Caps and pen lifts are only drawing instructions.
            xs, ys = (model["dataset"]["columns"][sr[k]] for k in ("x", "y"))
        else:
            xs, ys = chartmodel.series_coordinates(
                sr, model["dataset"]["columns"], configs[sr["axes"]]
            )
        if cats:
            xs = list(range(len(cats)))  # 类别位置 = 序号（与绘制同一映射）
        elif sr["axes"] in series_x:
            xs = series_x[sr["axes"]]
        bar_id = sr.get("bar_anchor", {}).get("series", sr["id"])
        if bar_id in stacked:
            bars = ownership["series:" + bar_id].patches
            xs, ys = chartbars.bar_tops(bars, sr.get("bar_anchor", {}))
        transform = ax.transData
        if sr["kind"] in ("line", "scatter") or projection:
            artist = ownership[f"series:{sr['id']}"][0]
            transform = (
                artist.get_offset_transform()
                if "point_scale" in sr or "square_cells" in sr
                else artist.get_transform()
            )
        if sr["id"] in sector_centers:
            circle, centers = sector_centers[sr["id"]]
            disp = circle.transform(centers)
        elif "bar_volume" in sr or sr["id"] in solid_planes:
            disp = [bar.top_position() for bar in ownership["series:" + sr["id"]].patches]
        elif "bridge" in sr or "bar_plane" in sr:
            disp = [
                bar.get_transform().transform((0.5, 1))
                for bar in ownership["series:" + sr["id"]].patches
            ]
        else:
            disp = transform.transform(list(zip(xs, ys))) if len(xs) else []
        points[sr["id"]] = [
            {"x": (p[0] - ax_disp_left) / ax_w_px, "y": (p[1] - ax_disp_bottom) / ax_h_px}
            for p in disp
            if ("missing_rows" not in sr and sr.get("region", {}).get("shape") != "radar_polygon")
            or all(math.isfinite(component) for component in p)
        ]

    axes_facts = {
        key: {"ticks": _tick_facts(axes[key]), "axes_rect_user": list(cfg["rect"])}
        for key, cfg in configs.items()
    }
    facts = {"series_points": points} if include_series_points else {}
    facts.update(axes_facts[first["id"]])
    if len(axes) > 1:
        facts["axes"] = axes_facts
    if paired is not None:
        from tavotto.engine.chartgradient import paint_fills

        paired["fragment"] = paint_fills(paired["fragment"], model["series"], ownership)
        spatial = [
            ax for key, ax in axes.items() if "camera" in configs[key].get("depth_projection", {})
        ]
        if spatial:
            from . import chartspatialmarkers

            chartspatialmarkers.paint_markers(paired, spatial)
        marker_choices = {
            "series:" + sid: [marker["shape"] for marker in anchor["markers"]]
            for sid, anchor in anchors.items()
            if "markers" in anchor
        }
        hatch_choices = {
            "series:" + sr["id"]: sorted(pitches)
            for sr in model["series"]
            if isinstance(pitches := sr.get("style", {}).get("hatch_spacing_pt"), dict)
        }
        if hatch_choices or marker_choices:
            for element in paired["manifest"]["elements"]:
                role = paired["gid_roles"].get(element["gid"])
                for field in element["editable"]:
                    choices = (
                        hatch_choices.get(role)
                        if field["prop"] == "hatch"
                        else marker_choices.get(role)
                        if field["prop"] == "marker"
                        else None
                    )
                    if choices:
                        field["options"] = list(dict.fromkeys([*field["options"], *choices]))
        for sr in model["series"]:
            if "row_groups" in sr or sr["kind"] == "pie":
                role = "series:" + sr["id"]
                members = ownership[role]
                if sr["kind"] == "pie":
                    members = [m for m in members if hasattr(m, "_tavotto_sector_rows")]
                gids = [member.get_gid() for member in members]
                facts.setdefault("grouped_series_gids", {})[role] = gids
                if sector_labels.get(sr["id"]):
                    paired["roles"][role]["data_gids"] = gids
        if spatial_titles:
            facts["spatial_title_offsets"] = {
                gid: offsets
                for title in spatial_titles
                if (gid := title.get_gid())
                and (offsets := title.get_transform().native_offsets()) is not None
            }
        for prop in (
            "missing_font_face",
            "title_anchors",
            "fixed_title_y",
            "range_view_edits",
            "cluster_width_edits",
            "scale_font_sizes",
        ):
            if derived := paired.pop(prop, None):
                facts[prop] = derived
        paired["facts"] = facts
        for key, group in span_artists.items():
            axes_facts[key]["x_span_gids"] = [p.get_gid() for p in group]
        if first["id"] in span_artists:
            facts["x_span_gids"] = axes_facts[first["id"]]["x_span_gids"]
        for key, group in mean_marker_groups.items():
            gids = [line.get_gid() for line, _ in group]
            axes_facts[key]["mean_marker_gids"] = gids
            if key == first["id"]:
                facts["mean_marker_gids"] = gids
        for key, line in identity_artists.items():
            axes_facts[key]["identity_line_gid"] = line.get_gid()
            if key == first["id"]:
                facts["identity_line_gid"] = line.get_gid()
        for key, lines in bound_artists.items():
            gids = {name: line.get_gid() for name, line in lines.items()}
            axes_facts[key]["bound_guide_gids"] = gids
            if key == first["id"]:
                facts["bound_guide_gids"] = gids
        for key, (band, labels) in panel_strips.items():
            gids = [band.get_gid(), *(label.get_gid() for label in labels)]
            axes_facts[key]["panel_strip_gids"] = gids
            if key == first["id"]:
                facts["panel_strip_gids"] = gids
        for key, lines in power_artists.items():
            gids = [line.get_gid() for line in lines]
            axes_facts[key]["power_guide_gids"] = gids
            if key == first["id"]:
                facts["power_guide_gids"] = gids
        for key, artists in mean_artists.items():
            gids = {dim: line.get_gid() for dim, line in artists.items()}
            axes_facts[key]["mean_line_gids"] = gids
            if key == first["id"]:
                facts["mean_line_gids"] = gids
        for key, stroke in linked_frames.items():
            axes_facts[key]["linked_frame_gid"] = stroke.get_gid()
        if first["id"] in linked_frames:
            facts["linked_frame_gid"] = linked_frames[first["id"]].get_gid()
        for item in model.get("texts", []):
            if "data_anchor" in item:
                artist = ownership["text:" + item["id"]]
                paired["facts"].setdefault("text_data_positions", {})[item["id"]] = [
                    float(v) for v in artist.get_position()
                ]
                if item.get("rotation_mode") == "anchor":
                    facts.setdefault("anchor_rotations", []).append("text:" + item["id"])
        for key, ax in axes.items():
            marks = {}
            if "rulers" in configs[key].get("polar", {}):
                axes_facts[key]["linked_ruler_pens"] = True
                if key == first["id"]:
                    facts["linked_ruler_pens"] = True
            axes_facts[key]["tick_marks"] = marks
            for dimension in ("x", "y"):
                axis = getattr(ax, dimension + "axis")
                interval = getattr(axis.get_major_locator(), "_tavotto_major_interval", None)
                if interval is not None:
                    gid = f"{ax.get_gid()}.{dimension}ticks"
                    facts.setdefault("major_intervals", {})[gid] = interval()
                for level in ("major", "minor"):
                    # Also measure the template when its locator currently yields no rows.
                    tick = getattr(axis, "get_" + level + "_ticks")(1)[0]
                    marks[dimension + "_" + level] = dict(
                        near=tick.tick1line.get_visible(),
                        far=tick.tick2line.get_visible(),
                        direction=tick.get_tickdir(),
                        length=float(tick.tick1line.get_markersize()),
                        width=float(tick.tick1line.get_markeredgewidth()),
                    )
                if named := configs[key].get("named_ticks", {}).get(dimension):
                    locations = {tick["value"]: i for i, tick in enumerate(named)}
                    marks[dimension + "_major"]["named_indices"] = {
                        str(j): locations[value]
                        for j, value in enumerate(axis.get_majorticklocs())
                        if value in locations
                    }
        facts["tick_marks"] = axes_facts[first["id"]]["tick_marks"]
        palettes = {}
        for sr in model["series"]:
            # All linked planes refer to one colour scale, including its
            # tick selection. Measure each artist's own colours and limits.
            owner = series_by_id[sr.get("interval_scale_source", sr["id"])]
            spec = chartmodel.series_color_scale(owner)
            if spec:
                image = ownership[f"series:{sr['id']}"]
                if sr["id"] in sector_mappables:
                    image = sector_mappables[sr["id"]]
                elif sr["kind"] != "image":
                    image = image[0]
                levels = image.norm.boundaries.tolist()
                swatches = _palette_facts(image.get_cmap(), image.norm, levels)
                swatches["levels"] = levels
                if owner.get("cbar_node"):
                    bar = ownership[f"colorbar:{owner['id']}"]
                    axis = bar.ax.xaxis if bar.orientation == "horizontal" else bar.ax.yaxis
                    # Keep exact rendered positions before inspector rounding.
                    swatches["ticks"] = [float(t) for t in axis.get_majorticklocs()]
                palettes[sr["id"]] = swatches
                if "missing_color" in spec:
                    palettes[sr["id"]]["missing_color"] = _palette_fill(image.get_cmap().get_bad())
        if palettes:
            paired["facts"]["image_palettes"] = palettes
        return paired
    if tick_length_ratios:
        from tavotto.engine.chartmanifest import apply_minor_tick_ratio

        for ax, ratios in tick_length_ratios.items():
            for dim, ratio in ratios.items():
                axis = getattr(ax, dim + "axis")
                apply_minor_tick_ratio(axis, ratio, tick_geometries.get(axis, {}))
    if tick_geometries:
        from tavotto.engine.chartmanifest import scale_tick_marks

        scale_tick_marks(tick_geometries)
    if hidden_scales:
        from .chartmanifest import hide_scale_marks

        hide_scale_marks(hidden_scales)
    with matplotlib.rc_context({"svg.fonttype": "none", "svg.hashsalt": salt}):
        buf = io.BytesIO()
        fig.savefig(buf, format="svg")
    text = buf.getvalue().decode("utf-8")
    text = re.sub(r"<dc:date>[^<]*</dc:date>\s*", "", text)
    text = re.sub(r"<dc:creator>.*?</dc:creator>\s*", "", text, flags=re.S)
    from tavotto.engine.chartgradient import paint_fills

    fragment = paint_fills(text.encode("utf-8"), model["series"], ownership)
    if scatter_orders or bar_orders:
        from xml.etree import ElementTree as ET

        from tavotto.rendercore.svgcheck import parse_svg, strip_matplotlib_doctype

        from . import chartmarkerorder

        root = parse_svg(strip_matplotlib_doctype(fragment))
        marker_runs = chartmarkerorder.paint(root, scatter_orders)
        if chartmarkerorder.paint_bars(root, bar_orders) or marker_runs:
            fragment = ET.tostring(root, encoding="utf-8")
    return {"fragment": fragment, "facts": facts}


def _line_end_label(ax, item, line, y_offset):
    """Bind a normal editable annotation to the last plotted row inside the X range."""
    import numpy as np

    at_right = item.get("end_at_right", False)

    def right_anchor(renderer):
        from matplotlib.transforms import Affine2D

        # The label clears half of the current symbol, also after a size override.
        inset = renderer.points_to_pixels(line.get_markersize() / 2)
        return ax.transAxes + Affine2D().translate(-inset, 0)

    label = ax.annotate(
        item["text"],
        xy=(0, 0),
        xytext=(item["x"], item["y"]),
        xycoords=(right_anchor, "data") if at_right else "data",
        textcoords="offset points",
        annotation_clip=True,
        va="baseline",
        ha="right" if at_right else "left",
        fontsize=item["fontsize"],
        color=line.get_color() if item["color"] == "auto" else item["color"],
        parse_math=False,
        gid="tv-text-" + item["id"],
    )

    def follow(_):
        samples = line.get_xydata()
        low, high = sorted(ax.get_xlim())
        visible = np.flatnonzero((samples[:, 0] >= low) & (samples[:, 0] <= high))
        # With no matching row this last point is outside the layer and the
        # normal matplotlib annotation clipping also suppresses its hit geometry.
        x, y = samples[visible[-1] if len(visible) else -1]
        if at_right:
            x = 1 if len(visible) else -1
        label.xy = (x, y + y_offset)

    follow(ax)
    ax.callbacks.connect("xlim_changed", follow)
    return label


def _palette_fill(rgba):
    from matplotlib.colors import to_hex

    return "none" if rgba[3] == 0 else to_hex(rgba, keep_alpha=rgba[3] != 1).upper()


def _palette_facts(cmap, norm, levels):
    """Sample the same artist and intervals used for the image and its colour scale."""
    import numpy as np

    return {
        "name": cmap.name,
        "colors": [_palette_fill(c) for c in cmap(norm(np.asarray(levels[:-1])))],
        "under": _palette_fill(cmap.get_under()),
        "over": _palette_fill(cmap.get_over()),
    }


def _matching_category_palette(colors, positions):
    """Identify a preset only when it reproduces the complete indexed list at file precision."""
    from matplotlib import colormaps

    from .colorscale import CMAPS

    wanted = [c.upper() for c in colors]
    # The file records swatches, including currently unused ones. Prefer the
    # shared inspector spelling when Matplotlib registers aliases for a preset.
    for names in (CMAPS, (name for name in colormaps if name not in CMAPS)):
        match = None
        for name in names:
            candidate = colormaps[name]
            if _palette_fill(candidate(positions[0])) != wanted[0]:
                continue
            if [_palette_fill(rgba) for rgba in candidate(positions)] == wanted:
                if match is not None:
                    return None
                match = candidate
        if match is not None:
            return match
    return None


def _binned_palette(spec):
    import numpy as np
    from matplotlib.colors import BoundaryNorm, ListedColormap

    class PaletteNorm(BoundaryNorm):
        """Return relative palette positions so swapping to any LUT size keeps every bin."""

        def __call__(self, value, clip=None):
            result = super().__call__(value, clip)
            # BoundaryNorm returns integer indices. Convert to fractions before
            # the colormap sees them, preserving its under/over/bad colours.
            index = np.ma.where(np.ma.asarray(value) == self.vmax, self.Ncmap - 1, result)
            fraction = (index + 0.5) / self.Ncmap
            return fraction[()] if fraction.ndim == 0 else fraction

    levels = spec["levels"]
    under, over = spec.get("under", "none"), spec.get("over", "none")
    palette = ListedColormap(spec["colors"], name="custom").with_extremes(under=under, over=over)
    norm = PaletteNorm(levels, palette.N)
    if "palette" in spec:
        from matplotlib import colormaps

        # A palette filename is just a hint. Explicit native swatches, including
        # both out-of-range fills, remain authoritative if the registry differs.
        name = spec["palette"]
        if name in colormaps:
            candidate = colormaps[name]
            expected = _palette_facts(palette, norm, levels)
            actual = _palette_facts(candidate, norm, levels)
            if all(expected[k] == actual[k] for k in ("colors", "under", "over")):
                palette = candidate
    elif spec.get("category_color") and not {
        "under",
        "over",
        "colorbar_rect",
        "missing_color",
    }.intersection(spec):
        match = _matching_category_palette(spec["colors"], norm(np.asarray(levels[:-1])))
        if match is not None:
            palette = match
    if "missing_color" in spec:
        palette = palette.with_extremes(bad=spec["missing_color"])
    return palette, norm


def _grid_image(ax, series, rows, columns, style, render_scale, mapping, figure_size):
    """Draw a grid once. The surface artist builds its own masked array from rows."""
    palette, norm = mapping
    spec = series.get("image_spec", {})
    if "contour_axes" in spec:
        from .chartcontours import FilledContours

        image = FilledContours(
            *spec["contour_axes"], rows, spec["levels"], palette, norm, style.get("alpha", 1)
        )
        ax.add_collection(image)
        return image
    if "height_surface" in series:
        from .chartsurface import HeightSurface

        image = HeightSurface(
            ax, rows, spec["extent"], palette, norm, style, series["height_surface"]
        )
        ax.add_image(image)
        return image

    import numpy as np

    values = np.ma.masked_invalid(np.asarray(rows, dtype=float))
    options = _safe_style(
        {k: v for k, v in style.items() if k in ("cmap", "vmin", "vmax", "alpha")}
    )
    if "raster_extent" in series:
        ax.set_axis_off()
        return ax.imshow(
            values,
            extent=series["raster_extent"],
            origin="upper",
            aspect="auto",
            interpolation="none",
            **options,
        )
    if not spec:
        return ax.imshow(values, origin="upper", **options)
    if "cell_groups" in spec or "cell_gaps" in spec:
        options.update(_safe_style({k: v for k, v in style.items() if k == "edgecolor"}))
        options["linewidth"] = style.get("linewidth", 0) / render_scale
    if "masked_value" in spec:
        values = np.ma.masked_equal(values, spec["masked_value"])
    if getattr(ax, "_matrix_sectors", False):
        from . import chartcells

        image = chartcells.draw_sectors(
            ax, values, spec["extent"], palette, norm, options, render_scale
        )
    elif "cell_groups" in spec or "cell_gaps" in spec:
        from . import chartcells

        image = chartcells.draw(
            ax,
            values,
            spec["extent"],
            spec.get("cell_groups", {}),
            palette,
            norm,
            options,
            columns=columns,
            cell_gaps=spec.get("cell_gaps"),
            render_scale=render_scale,
        )
    else:
        # Keep every cell in vector exports when the matrix exceeds its display
        # rectangle. Agg uses nearest-neighbour sampling for "none".
        figure_w, figure_h = figure_size
        bounds = ax.get_position()
        preserve_cells = (
            values.shape[1] > bounds.width * figure_w or values.shape[0] > bounds.height * figure_h
        )
        image = ax.imshow(
            values,
            origin="lower",
            aspect="auto",
            interpolation="none" if preserve_cells else "nearest",
            extent=spec["extent"],
            cmap=palette,
            norm=norm,
            **options,
        )
    if "missing_color" in spec:
        image._tavotto_missing_color = spec["missing_color"]
    return image


# The strip Origin draws as the key of an image plot: eight equal blocks, sampled
# evenly from the first to the last colour of the map, whatever the data range.
_COLOR_KEY_BLOCKS = 8


def _colormap_key(image, drop):
    """A legend handle that shows an image's colour map, and its handler."""
    from matplotlib.legend_handler import HandlerBase
    from matplotlib.patches import Patch, Rectangle

    class Block(Rectangle):
        """One block of the strip, coloured from the image's map when drawn."""

        def __init__(self, *args, position, **kwargs):
            super().__init__(*args, **kwargs)
            self.position = position
            self.set_facecolor(image.get_cmap()(position))

        def draw(self, renderer):
            self.set_facecolor(image.get_cmap()(self.position))
            super().draw(renderer)

    class ColorStrip(HandlerBase):
        def create_artists(self, legend, orig, x0, y0, width, height, fontsize, trans):
            step = width / _COLOR_KEY_BLOCKS
            return [
                Block(
                    (x0 + k * step, y0 - drop * fontsize),
                    step,
                    height,
                    position=k / (_COLOR_KEY_BLOCKS - 1),
                    linewidth=0,
                    transform=trans,
                )
                for k in range(_COLOR_KEY_BLOCKS)
            ]

    return Patch(), ColorStrip()


def _colorbar_edges(cax, edges):
    from .chartmanifest import apply_colorbar_edge_marks

    # Both sides use one locator. Seed the normal tick group from the labelled
    # side, then retain independent marker styles on any differing edge.
    horizontal = "top" in edges
    near, far = ("bottom", "top") if horizontal else ("left", "right")
    base = edges[near] if edges[near]["labels"] and not edges[far]["labels"] else edges[far]
    cax.tick_params(
        axis="x" if horizontal else "y",
        which="major",
        direction="out" if base["direction"] == "none" else base["direction"],
        length=base["length"],
        width=base["width"],
        color=base["color"],
        **{side: edge["visible"] and edge["direction"] != "none" for side, edge in edges.items()},
        **{"label" + side: edge["labels"] for side, edge in edges.items()},
    )
    for side, edge in edges.items():
        spine = cax.spines[side]
        spine.set_visible(edge["visible"])
        spine.set_color(edge["color"])
        spine.set_linewidth(edge["width"])
    apply_colorbar_edge_marks(cax, edges)


def _scale_number_formatter(spec):
    """Carry the scale's number conventions through tick edits and redraws."""
    from matplotlib.ticker import FuncFormatter

    from .chartplanetext import FixedScaleLabels

    significant = "colorbar_significant_digits" in spec
    minus = spec.get("colorbar_style", {}).get("minus_sign", "−" if significant else "-")

    fixed = partial(FixedScaleLabels, minus=minus)
    if significant:
        mode = {"mode": "significant", "digits": spec["colorbar_significant_digits"]}
        fmt = FuncFormatter(lambda v, _: chartbars.format_row_number(v, mode).replace("-", minus))
    else:
        places = spec["colorbar_decimal_places"]
        if spec.get("colorbar_trim_zeros"):
            from .chartcells import decimal_label

            fmt = FuncFormatter(lambda v, _: decimal_label(v, places).replace("-", minus))
        else:
            fmt = fixed(f"%.{places}f")
    fmt._tavotto_fixed_formatter = fixed
    return fmt


def _binned_colorbar(ax, image, spec, transform, view_box, figure_w, figure_h):
    if "colorbar_rect" not in spec:
        return None
    levels = spec["levels"]
    x, y, w, h = spec["colorbar_rect"]

    def bounds_at(top, width, height, *, left=x):
        if transform is None:
            x0, y0 = left - view_box[0], top - view_box[1]
            return x0, y0, x0 + width, y0 + height
        return *apply(transform, left, top), *apply(transform, left + width, top + height)

    def position(x0, y0, x1, y1):
        return [x0 / figure_w, 1 - y1 / figure_h, (x1 - x0) / figure_w, (y1 - y0) / figure_h]

    x0, y0, x1, y1 = bounds_at(y, w, h)
    cax = ax.figure.add_axes(position(x0, y0, x1, y1))
    left_inset = 0.0
    if anchor := spec.get("colorbar_style", {}).get("layer_anchor"):
        from matplotlib.transforms import Bbox

        original = cax.get_position(original=True).frozen()
        # Attachment units belong to the page transform. Inferring their size
        # from the mutable strip width changes the last bits of clip bounds.
        if transform is None:
            sx, sy, ox, oy = 1, 1, -view_box[0], -view_box[1]
        else:
            sx, _, _, sy, ox, oy = transform
        ux, uy = anchor["unit_pt"] * sx, anchor["unit_pt"] * sy

        def locate_scale(child, renderer):
            requested = child.get_position(original=True)
            if requested.bounds != original.bounds:
                return requested  # An explicit edit to the scale itself takes precedence.
            parent = ax.get_position()
            left = figure_w * (parent.x0 + anchor["x"] * parent.width)
            top = figure_h * (1 - parent.y1 + anchor["y"] * parent.height)
            left = ox + ux * round((left - ox) / ux)
            top = oy + uy * round((top - oy) / uy)
            height = uy * round(figure_h * parent.height * anchor["height"] / uy)
            width = original.width
            if "width" in anchor:
                from matplotlib.lines import TICKDOWN

                width = ux * round(figure_w * parent.width * anchor["width"] / ux) / figure_w
                # The bottom of the attachment encloses the tick ink as well as the strip.
                # Read the live pens so changing their length repositions that same strip.
                tick = child.xaxis.get_major_ticks(1)[0]
                strip = original.height * figure_h
                if spec["colorbar_style"].get("title", {}).get("side") == "bottom":
                    height = strip
                overflow = 0.0
                for line, inside in ((tick.tick1line, 0), (tick.tick2line, strip)):
                    if line.get_visible():
                        arm = {TICKDOWN: 1, "|": 0.5}.get(line.get_marker(), 0)
                        overflow = max(overflow, arm * line.get_markersize() - inside)
                bottom = top + height - uy * round(overflow / uy)
                return Bbox.from_bounds(
                    left / figure_w, 1 - bottom / figure_h, width, original.height
                )
            return Bbox.from_bounds(
                (left + sx * left_inset) / figure_w,
                1 - (top + height) / figure_h,
                width,
                height / figure_h,
            )

        cax.set_axes_locator(locate_scale)
    from .chartmanifest import scale_ticks

    ticks = scale_ticks(spec, levels)
    explicit_ticks = "colorbar_ticks" in spec or "colorbar_tick_count" in spec
    formatter = "{x:g}" if explicit_ticks else None
    if "colorbar_significant_digits" in spec or "colorbar_decimal_places" in spec:
        formatter = _scale_number_formatter(spec)
    cap = spec.get("horizontal_endcap_pt")
    horizontal = cap is not None or "top" in spec.get("colorbar_style", {}).get("edges", {})

    def end_fraction(extend, width, endcap):
        # Each enabled triangle occupies a fixed physical length within
        # the strip. Matplotlib expresses it relative to the remaining mesh.
        count = int(extend in ("min", "both")) + int(extend in ("max", "both"))
        return endcap / (width - count * endcap) if endcap else "auto"

    extend = spec.get("colorbar_extend", "both")
    cbar = ax.figure.colorbar(
        image,
        cax=cax,
        orientation="horizontal" if horizontal else "vertical",
        ticks=ticks,
        format=formatter,
        extend=extend,
        extendrect=not cap,
        extendfrac=end_fraction(extend, w, cap),
    )
    # The model bounds the swatch count. Keep the individual fills in vector
    # exports, including after an inspector palette change rebuilds the mesh.
    cbar.n_rasterize = len(levels) + 2
    if cbar.solids is not None:
        cbar.solids.set_rasterized(False)
    if "colorbar_style" in spec:
        appearance = spec["colorbar_style"]
        for name, setter in (
            ("outline_color", cbar.outline.set_edgecolor),
            ("outline_width", cbar.outline.set_linewidth),
            ("outline_visible", cbar.outline.set_visible),
        ):
            if name in appearance:
                setter(appearance[name])
        if "label_pad" in appearance:
            cax.tick_params(
                axis="x" if horizontal else "y", which="major", pad=appearance["label_pad"]
            )
        if edges := appearance.get("edges"):
            _colorbar_edges(cax, edges)
        if family := appearance.get("label_fontfamily"):
            from .bridgeboot import load_render_modules

            chain = load_render_modules().overrides.chart_font_family(family)
            for tick in cax.get_xticklabels() if horizontal else cax.get_yticklabels():
                tick.set_fontfamily(chain)
        if explicit_ticks:
            cbar.minorticks_off()

    def place_end_labels(pad):
        from matplotlib.transforms import AffineDeltaTransform, ScaledTranslation

        bounds = cbar.outline.get_path().get_extents()
        pad_inches = pad / 72
        for tick, sign in zip(cax.xaxis.get_major_ticks(), (-1, 1), strict=True):
            label = tick.label1
            label.set_y(0.5)
            cell = style.get("label_cell", {})
            baseline = 0
            if cell.get("center_end_labels"):
                # Align the full font cell, independently of the glyphs in this number.
                unit = cell["unit_pt"]
                ascent, descent, _ = chartmodel.colorbar_font_metrics(cell, label.get_fontsize())
                baseline = unit * (ascent - (ascent + descent) // 2)
                label.set_verticalalignment("baseline")
            else:
                label.set_verticalalignment("center")
            label.set_horizontalalignment("right" if sign < 0 else "left")
            # Tick X still follows its endpoint when the axis is resized.
            offset = bounds.xmin if sign < 0 else bounds.xmax - 1
            shift = ScaledTranslation(offset, 0, AffineDeltaTransform(cax.transAxes))
            label.set_transform(
                cax.get_xaxis_transform()
                + shift
                + ScaledTranslation(sign * pad_inches, -baseline / 72, cax.figure.dpi_scale_trans)
            )

    style = spec.get("colorbar_style", {})
    if cap is not None:
        cax.tick_params(axis="x", length=0)
        place_end_labels(style.get("label_pad", 0))
    if cell := style.get("label_cell"):

        def follow_label_size(applied):
            # Read the resolved text after both the colourbar broadcast and the
            # tick-group setter. Preserve manual placement, including layer offsets.
            nonlocal original, left_inset
            if cbar.orientation != ("horizontal" if horizontal else "vertical"):
                return
            tick = (cax.xaxis if horizontal else cax.yaxis).get_major_ticks(1)[0]
            label = tick.label2 if tick.label2.get_visible() else tick.label1
            # The original font already has device metrics in the model.
            # A different family can have a different cell at the same size.
            measure = None
            if label.get_fontfamily()[0] != style.get("label_fontfamily"):
                from .chartmanifest import scale_label_cell

                measure = partial(
                    scale_label_cell, label, include_leading=cell.get("include_leading", True)
                )
            strip, gap, endcap, inset = chartmodel.colorbar_cell_dimensions(
                cell, label.get_fontsize(), measure=measure
            )
            pad = gap / 2 if horizontal else gap
            positioned = (cax.get_gid(), "position") in applied
            width = w
            if cap and positioned:
                width *= cax.get_position(original=True).width * figure_w / (x1 - x0)
            if strip <= 0 or (cap and 2 * endcap >= width):
                raise ValueError("Invalid colour scale thickness or extensions")
            if "left_tick_scale" in cell and not positioned:
                # The attachment starts at the tip of an outward tick. Only
                # half of a two-sided marker extends beyond the strip.
                edge = style["edges"]["left"]
                group = cax.get_gid() + ".yticks"
                direction = applied.get((group, "direction"), edge["direction"])
                length = applied.get((group, "length"), edge["length"])
                left_inset = chartmodel.colorbar_left_inset(cell, edge, direction, length)
            if not positioned and (left_inset or strip != (h if horizontal else w)):
                top = y
                if cap:
                    top = cell["top_pt"] + inset
                elif horizontal and cap is None:
                    top = y + h - strip
                rect = bounds_at(
                    top, w if horizontal else strip, strip if horizontal else h, left=x + left_inset
                )
                cax.set_position(position(*rect))
                original = cax.get_position(original=True).frozen()
            if pad != style.get("label_pad"):
                cax.tick_params(axis="x" if horizontal else "y", which="major", pad=pad)
            if cap is not None:
                fraction = end_fraction(cbar.extend, width, endcap if cap else 0)
                if fraction != cbar.extendfrac:
                    cbar.extendfrac = fraction
                    cbar._do_extends()
                place_end_labels(pad)
            return label.get_fontsize()

        cax._tavotto_scale_layout = follow_label_size
    title_style = style.get("title", {})
    below = title_style.get("side") == "bottom"
    cax.set_title(
        spec["colorbar_title"],
        parse_math=False,
        # Explicit title clearance disables the automatic vertical offset.
        y=1 if title_style else None,
        **{key: value for key, value in title_style.items() if key not in ("gap", "side", "cell")},
    )
    if title_style or (horizontal and spec["colorbar_title"]):
        from .chartmanifest import place_scale_title

        if "cell" in title_style:
            cax.title._tavotto_scale_cell = title_style["cell"]
        cax.title._tavotto_below_scale = below
        place_scale_title(cax, title_style.get("gap"))
    return cbar


def _keyed_legend(background: str, inset: float, rise: float, edge=None):
    """``(handler, patch class)`` for a legend key drawn inset on its own background.

    One artist per key: its box is the whole cell (that is what entries and the
    title align to), the background fills it and the colour sits ``inset``
    font sizes inside. ``rise`` moves the drawn key up against its label. A
    rebuilt or copied key keeps all three.
    """
    from matplotlib.colors import to_rgba
    from matplotlib.legend_handler import HandlerPatch, update_from_first_child
    from matplotlib.patches import Patch, Rectangle
    from matplotlib.transforms import Bbox, BboxTransformTo

    class KeyPatch(Rectangle):
        # Both in the key box's own unit, points.
        rise_pt = inset_pt = shrink_pt = 0.0
        _tavotto_swatch = True

        def get_patch_transform(self):
            box = Bbox.from_bounds(
                self.get_x(), self.get_y() + self.rise_pt, self.get_width(), self.get_height()
            )
            return BboxTransformTo(box.padded(-self.shrink_pt))

        def draw(self, renderer):
            if not self.get_visible():
                return
            self.shrink_pt = 0.0
            if background != "none" or edge:
                gc = renderer.new_gc()
                gc.set_linewidth(edge["width"] if edge else 0)
                if edge:
                    gc.set_foreground(edge["color"])
                    gc.set_joinstyle("round")
                if self.get_clip_on() and self.get_clip_box() is not None:
                    self._set_gc_clip(gc)
                face = None if background == "none" else to_rgba(background)
                renderer.draw_path(gc, self.get_path(), self.get_transform(), face)
                gc.restore()
            self.shrink_pt = self.inset_pt
            super().draw(renderer)

    def patch(legend, orig_handle, xdescent, ydescent, width, height, fontsize):
        key = KeyPatch((-xdescent, -ydescent), width, height)
        key.rise_pt, key.inset_pt = rise * fontsize, inset * fontsize
        return key

    def update(target, source):
        if isinstance(source, Patch):
            target.update_from(source)
        elif all(isinstance(child, Patch) for child in source):
            update_from_first_child(target, source)
        else:
            raise ValueError("a key background only applies to patch keys")

    return HandlerPatch(patch_func=patch, update_func=update), KeyPatch


def _line_key(
    backing, overlay, source_visible, sample_style=None, *, outline=False, distribution=None
):
    """Paint a key in layer order. A band pen may follow its own brush."""
    from matplotlib.collections import PolyCollection
    from matplotlib.colors import to_rgba
    from matplotlib.container import BarContainer
    from matplotlib.legend_handler import HandlerLine2D, HandlerPolyCollection
    from matplotlib.patches import Rectangle

    class LineKey(HandlerLine2D):
        def legend_artist(self, legend, orig_handle, fontsize, handlebox):
            width, height = handlebox.width, handlebox.height
            left = -handlebox.xdescent
            bottom = -handlebox.ydescent + backing.get("rise", 0) * fontsize
            inset = backing["inset"] * fontsize
            edge = backing.get("edge")
            if backing["color"] != "none" or edge:
                border = (
                    dict(edgecolor=edge["color"], linewidth=edge["width"], joinstyle="round")
                    if edge
                    else dict(edgecolor="none")
                )
                handlebox.add_artist(
                    Rectangle((left, bottom), width, height, facecolor=backing["color"], **border)
                )
            samples = []
            if distribution:
                from .chartregions import distribution_key

                group, direction, scale = distribution
                patch = distribution_key(
                    group,
                    sample_style,
                    direction,
                    scale,
                    source_visible,
                    (left, bottom, width, height),
                )
                patch.set_transform(handlebox.get_transform())
                handlebox.add_artist(patch)
                samples.append(patch)
                sources = overlay
            elif isinstance(orig_handle, BarContainer):
                # The cell has already drawn its background. The returned
                # sample is the patch that follows the whole series' style.
                handler, _ = _keyed_legend("none", backing["inset"], backing.get("rise", 0))
                patch = handler.legend_artist(legend, orig_handle, fontsize, handlebox)
                patch.set_visible(source_visible(orig_handle))
                samples.append(patch)
                sources = overlay
            else:
                sources = (orig_handle, *overlay)
            members = iter(sources)
            for source in members:
                if isinstance(source, PolyCollection):
                    _, key = _keyed_legend("none", backing["inset"], 0)
                    patch = key((left, bottom), width, height)
                    patch.inset_pt = inset
                    HandlerPolyCollection().update_prop(patch, source, legend)
                    patch.set_transform(handlebox.get_transform())
                    if outline:
                        # Two artists own this rectangle. Never transfer the
                        # collection's global alpha to its independent pen.
                        pen = next(members)
                        faces = source.get_facecolor()
                        patch.set_alpha(None)
                        face = faces[0] if len(faces) else "none"
                        if not len(faces) and sample_style and "facecolor" in sample_style:
                            # HandlerPolyCollection also copied the empty
                            # band's fill=False. Only its key should paint.
                            patch.set_fill(True)
                            face = to_rgba(sample_style["facecolor"], source.get_alpha())
                        patch.set_facecolor(face if source_visible(source) else "none")
                        patch.set_edgecolor(
                            to_rgba(pen.get_color(), pen.get_alpha())
                            if source_visible(pen)
                            else "none"
                        )
                        patch.set_linewidth(pen.get_linewidth())
                        patch.set_joinstyle(pen.get_solid_joinstyle())
                        patch.set_linestyle(pen.get_linestyle())
                        # The key shrinks by one physical pen size in mm.
                        # A point of stroke width represents 4/3 printer's pt.
                        patch.inset_pt = pen.get_linewidth() * 48 / 72.27
                        patch.set_visible(True)
                    elif not source_visible(source):
                        # Preserve the empty slot for the swatch check even if
                        # its last coat of ink was hidden. Other layers remain.
                        patch.set_alpha(None)
                        patch.set_facecolor("none")
                        patch.set_edgecolor("none")
                        patch.set_visible(True)
                    handlebox.add_artist(patch)
                    samples.append(patch)
                    continue
                line = self.create_artists(
                    legend,
                    source,
                    -left,
                    -bottom,
                    width,
                    height,
                    fontsize,
                    handlebox.get_transform(),
                )[0]
                if getattr(source, "_tavotto_vertical_sample", False):
                    line._tavotto_vertical_sample = True
                if sample_style and source is orig_handle:
                    style = dict(sample_style)
                    if line.get_linestyle().lower() == "none" and "linewidth" in style:
                        style["markeredgewidth"] = style.pop("linewidth")
                    line.set(**style)
                    if "marker" in style and (
                        profiles := getattr(source, "_tavotto_sample_profiles", None)
                    ):
                        from . import chartconnections

                        chartconnections.apply_marker_geometry(line, profiles)
                points = [left + inset, left + width - inset]
                if line.get_marker() not in (None, "", "None", "none", " "):
                    points.insert(1, left + width / 2)
                    line.set_markevery([1])
                line.set_data(points, [bottom + height / 2] * len(points))
                line.set_visible(source.get_visible())
                handlebox.add_artist(line)
                samples.append(line)
            return samples[0]

    return LineKey()


def _scaffold_legends(
    fig,
    main_ax,
    ownership,
    legend,
    *,
    axes,
    series_axes,
    metadata,
    region_handles,
    box_handles,
    marker_gaps,
    key_edges,
    u2pt,
    w_pt,
    h_pt,
    render_scale,
    runtime,
):
    """按 legend 合同在 scaffold 里创建真 Legend（N4），返回条目 → 系列映射。

    follow 条目的 handle 取**系列的实际 artist/容器**（matplotlib 自己的
    handler 从它派生示意线，与真实 Figure 的 ``ax.legend()`` 逐字同一条路；
    ``chartmanifest._claims`` 已把误差成员归进同一角色）；custom 条目造代理
    Line2D——样式取缺省、文字取合同 label（不从旧 SVG 色值捕获初始样式，
    那是按色猜；示意线 = pristine 快照，后续可用既有 handle_* override 编辑）。

    合同指定 anchor 时用 matplotlib 的同名角固定图例。缺省位置按合同 rect
    （场景用户单位）经 u2pt 换算写进 ``legendmodel`` 位置模型的
    loc_frac 槽：**区域外接矩形左上角对齐 legend 盒左上角**（N4 冻结决策 A）。
    tuple loc 的 matplotlib 语义锚的是盒的**左下**角（``Legend._findoffset``），
    所以量一次盒高把锚点从左上角下移到左下角。复用现有位置模型，不新发明
    位置表达；字号与刻度标签同一换算（``10.0 / render_scale``）。

    返回 ``{"legend:<id>": ["series:<sid>" | None, …]}``（按新图例条目位置），
    交给 ``render_scaffold`` 在 instrument 后落进条目模型——判据主语是用户
    指认，不是指纹猜测。
    """
    from matplotlib import font_manager
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.collections import PolyCollection
    from matplotlib.lines import Line2D

    from .chartmanifest import line_metrics, typographic_extents

    def measure(prop):
        return typographic_extents(runtime.overrides.font_file_key(font_manager.findfont(prop)))

    def measure_line(prop):
        return line_metrics(runtime.overrides.font_file_key(font_manager.findfont(prop)))

    legendmodel = runtime.legendmodel
    renderer = FigureCanvasAgg(fig).get_renderer()
    legend_follow: dict[str, list] = {}
    occupied = set()
    groups = {}
    for item in legend:
        entries = sorted(item["entries"], key=lambda e: e["index"])
        handles, labels, series_roles = [], [], []
        ramps = {}
        for entry in entries:
            sid = entry.get("series")
            if entry.get("sample") == "colormap":
                # Beside its name the strip reaches 0.09 em under the baseline.
                drop = 0 if item.get("column_layout") == "stacked" else 0.21
                # 色条在上、名字在下时，Origin 的色条更贴近名字：只下移色条本身。
                if not drop and chartlooks.applies("image_key_drop"):
                    drop = 0.135
                handle, ramps_for_handle = _colormap_key(ownership[f"series:{sid}"], drop)
                ramps[handle] = ramps_for_handle
                handles.append(handle)
                labels.append(entry["label"])
                series_roles.append(None)
                continue
            if "member" in entry:
                members = ownership[f"series:{sid}"]
                ordinal = entry["member"]
                groups = getattr(members, "_tavotto_group_rows", None)
                if groups is not None and ordinal < len(groups):
                    name, row = groups[ordinal]
                    handles.append(members[row])
                    labels.append(name if entry.get("group_label") else entry["label"])
                    series_roles.append((f"series:{sid}", row))
                    continue
                swatches = getattr(members[0], "_tavotto_category_labels", None)
                if swatches is not None and ordinal < len(swatches):
                    from matplotlib.patches import Patch

                    points = members[0]
                    name, code = swatches[ordinal]
                    handles.append(Patch(facecolor=points.to_rgba(code)))
                    labels.append(name if entry.get("group_label") else entry["label"])
                    series_roles.append(entry)
                    continue
                if (
                    groups is not None
                    or ordinal >= len(members)
                    or getattr(members[ordinal], "_tavotto_sector_depth", 0) > 1
                    or hasattr(members[ordinal], "_tavotto_sector_label_row")
                ):
                    labels.append(entry["label"])
                    handles.append(Line2D([], [], linestyle="none", marker="none"))
                    series_roles.append(None)
                    continue
                line = members[ordinal]
                labels.append(line.get_label() if entry.get("group_label") else entry["label"])
                handles.append(line)
                series_roles.append((f"series:{sid}", ordinal))
                continue
            labels.append(chartmodel.legend_caption(entry, metadata))
            if sid is None:
                style = (
                    {"linestyle": "none", "marker": "none"} if entry.get("sample") == "none" else {}
                )
                handles.append(Line2D([], [], color="black", **style))
                series_roles.append(None)
            else:
                role = f"series:{sid}"
                if "when_hidden" in entry:
                    from .chartmanifest import column_legend_source

                    role = column_legend_source(entry, ownership)
                source = ownership[role]
                handles.append(
                    source[0] if isinstance(source, list) and len(source) == 1 else source
                )
                if (
                    entry.get("sample") == "series_style"
                    and "overlay" in entry
                    and isinstance(handles[-1], PolyCollection)
                ):
                    # The key's pen is the next series. Only bar handles need
                    # a later restoration of group style over individual bars.
                    series_roles.append(dict(series=sid, overlay=entry["overlay"]))
                elif entry.get("sample") == "series_style" and "overlay" not in entry:
                    series_roles.append({"series_style": role})
                else:
                    series_roles.append(
                        entry if "when_hidden" in entry or "overlay" in entry else role
                    )
        # 第一条挂 axes（instrument 登记 axes_0.legend）；同 axes 的第二条会被
        # matplotlib 顶掉，所以后续挂 figure 级（fig.legends，登记 fig.legend_i）
        owners = {series_axes[e["series"]] for e in entries if "series" in e}
        if "axes" in item:
            ax = axes[item["axes"]]
        else:
            ax = next(iter(owners)) if len(owners) == 1 else main_ax if not owners else None
        use_axes = ax is not None and ax not in occupied
        occupied.add(ax)
        kwargs = {"fontsize": 10.0 / render_scale}
        if ramps:
            kwargs["handler_map"] = dict(ramps)
        if "handle_height" in item:
            kwargs["handleheight"] = item["handle_height"]
        if region_handles:
            from . import chartregions

            kwargs["handler_map"] = {
                artist: chartregions.legend_handler(center)
                for artist, center in region_handles.items()
            }
        for handle, entry in zip(handles, entries, strict=True):
            if color := key_edges.get(entry.get("series")):
                from . import chartregions

                kwargs.setdefault("handler_map", {})[handle] = chartregions.edged_key_handler(color)
        if box_handles:
            from . import chartregions

            kwargs.setdefault("handler_map", {}).update(
                {
                    line: chartregions.box_legend_handler(box_handles[line])
                    for line in handles
                    if line in box_handles
                }
            )
        if marker_gaps:
            from . import chartconnections

            kwargs.setdefault("handler_map", {}).update(
                {
                    line: chartconnections.marker_legend_handler(marker_gaps[line])
                    for line in handles
                    if line in marker_gaps
                }
            )
        if "key_background" in item:
            backing = item["key_background"]
            handler, key_class = _keyed_legend(
                backing["color"], backing["inset"], backing.get("rise", 0), backing.get("edge")
            )
            from matplotlib.container import BarContainer
            from matplotlib.patches import Patch

            if not all(
                isinstance(handle, (BarContainer, Patch, Line2D))
                or "grid_layout" in item
                and isinstance(handle, PolyCollection)
                for handle in handles
            ):
                raise ValueError("a key background requires a line or patch")
            # By type, never by object: a legend hands a bar group's key to another
            # of its bars when one bar is edited, unless that object has its own handler.
            kwargs.setdefault("handler_map", {}).update({BarContainer: handler, key_class: handler})
        for entry, handle in zip(entries, handles):
            # Only the new grid key has a band inset. Other collections keep
            # their original handler (including Origin's own region handlers).
            if isinstance(handle, PolyCollection) and "grid_layout" not in item:
                continue
            if (
                "overlay" in entry
                or "sample_style" in entry
                or isinstance(handle, (Line2D, PolyCollection))
                and "key_background" in item
            ):
                backing = item.get("key_background", {"color": "none", "inset": 0})
                overlay = [ownership[f"series:{sid}"][0] for sid in entry.get("overlay", ())]
                distribution = None
                if "members" in entry:
                    distribution = (
                        [ownership[f"series:{sid}"][0] for sid in entry["members"]],
                        entry.get("box_orientation"),
                        render_scale,
                    )
                kwargs.setdefault("handler_map", {})[handle] = _line_key(
                    backing,
                    overlay,
                    legendmodel.source_visible,
                    entry.get("sample_style"),
                    distribution=distribution,
                    outline=entry.get("sample") == "series_style" and bool(overlay),
                )
        if "title_align" in item:
            kwargs["alignment"] = item["title_align"]
        for entry in entries:
            if "when_hidden" in entry:
                from . import chartconnections

                symbol = ownership["series:" + entry["when_hidden"]][0]
                kwargs.setdefault("handler_map", {})[symbol] = (
                    chartconnections.marker_legend_handler(None, center_in_box=True)
                )
        x, y, width, height = item["rect"]
        grid = item.get("grid_layout")
        if grid:
            kwargs.update(
                ncols=len(grid["widths"]),
                borderpad=0,
                labelspacing=0,
                handlelength=1,
                handletextpad=0,
                columnspacing=0,
            )
        corner = "upper left" if grid else item.get("anchor")
        if corner:
            x_pt, y_pt = apply(
                u2pt,
                x + (width if corner.endswith("right") else 0),
                y + (height if corner.startswith("lower") else 0),
            )
            point = (x_pt / w_pt, 1 - y_pt / h_pt)
            # Store the anchor in its parent's units so moving the axes carries its legend.
            parent = ax.transAxes if use_axes else fig.transFigure
            anchor = parent.inverted().transform(fig.transFigure.transform(point))
            # A key with only its saved rectangle keeps the margin inside the
            # attached corner: the corner is the painted frame's, not the text's.
            row_box = not {"handle_height", "row_padding"} & item.keys() and not all(
                "member" in e for e in item["entries"]
            )
            inward = item.get("frame_outset", 0) if row_box else 0
            kwargs.update(loc=corner, bbox_to_anchor=tuple(anchor), borderaxespad=inward)
        leg = (
            ax.legend(handles, labels, **kwargs)
            if use_axes
            else fig.legend(handles, labels, **kwargs)
        )
        if "frame_outset" in item and all("member" in e for e in item["entries"]):
            _trim_row_key_frame(leg, item["frame_outset"])
        elif "frame_outset" in item:
            leg._tavotto_frame_outset = item["frame_outset"]
            leg.get_frame().get_boxstyle().pad = leg._tavotto_frame_outset
        if padding := item.get("row_padding"):
            leg._tavotto_row_padding = padding
            # The colour key of a radial bubble plot reads its row spacing from
            # the saved box. Text heights differ between matplotlib versions.
            if padding["clear"] == chartlooks.BUBBLE_KEY_PADDING:
                leg._tavotto_row_line = chartlooks.BUBBLE_TEXT_LINE
        leg._tavotto_measure = measure
        leg._tavotto_line = measure_line
        leg._tavotto_label_metrics = item.get("label_metrics")
        leg._tavotto_sample_ink = item.get("sample_ink")
        leg._tavotto_row_offset = item.get("row_offset")
        leg._tavotto_sample_box = item.get("sample_box")
        # A key whose name is written under its sample instead of beside it.
        leg._tavotto_stacked_keys = item.get("column_layout") == "stacked"
        if item.get("column_layout") == "tabs":
            # Re-evaluate after each rebuild with the same row order used on save.
            from .manifest_fields import legend_rows

            leg._tavotto_tab_rows = legend_rows
        if "title_gap" in item:
            leg._tavotto_title_gap = item["title_gap"]
        if grid:
            from .chartlegend import GridLegend

            x2, y2 = apply(u2pt, x + width, y + height)
            group = tuple(item["rect"]), tuple(grid["position"]), tuple(grid["justify"])
            peers = groups.setdefault(group, [])
            peers.append(leg)
            # Matplotlib collapses a single handle to one column, even when
            # the declared grid still reserves more space.
            leg._ncols = len(grid["widths"])
            leg._tavotto_grid = grid, (x2 - x_pt, y2 - y_pt), peers
            leg._tavotto_grid_id = f"grid_legend_{len(legend_follow)}"
            leg._tavotto_grid_box = GridLegend
            leg._tavotto_grid_entries = entries
            leg._tavotto_grid_anchor = leg._bbox_to_anchor
        legendmodel.build_row_layout(leg)
        # instrument 会把 gid 重登记为 axes_0.legend / fig.legend_i；这里先挂
        # 合同 id，让 roles 的 input_gids 留下合同 id 的痕迹（可追溯）。
        leg.set_gid(f"tv-legend-{item['id']}")
        ownership[f"legend:{item['id']}"] = leg
        if not corner:
            x_pt, y_pt = apply(u2pt, x, y)
            box = leg.get_window_extent(renderer)
            cfg = legendmodel.legend_pos_cfg(leg)
            cfg["loc_frac"] = [x_pt / w_pt, (y_pt + box.height) / h_pt]
            legendmodel.apply_legend_pos_model(leg)
        legend_follow[f"legend:{item['id']}"] = series_roles
    return legend_follow


def _iter_artists(item):
    """bar/errorbar 容器或单个 artist → 全部**可绘制**成员。

    完整产物（N4）：BarContainer 的 tuple 内容只有柱矩形——误差成员挂在
    ``.errorbar`` 属性（ErrorbarContainer），其 get_children 才是
    数据线/端帽/误差线集合。规则：`.errorbar` 属性先收；`get_children()` 非空
    就递归子成员（Line2D/LineCollection/Rectangle 返回空 → 叶子，gid 落在
    会真实出现的元素上）；裸 list/tuple 递归。
    """
    if item is None:
        return []
    if isinstance(item, (list, tuple)):
        # BarContainer/ErrorbarContainer 都是 tuple 子类；tuple 内容之外，
        # BarContainer 的误差成员挂在 .errorbar 属性（N4）。
        out = []
        for sub in item:
            out.extend(_iter_artists(sub))
        errorbar = getattr(item, "errorbar", None)
        if errorbar is not None:
            out.extend(_iter_artists(errorbar))
        return out
    out = []
    children = item.get_children() if hasattr(item, "get_children") else []
    if children:
        for child in children:
            out.extend(_iter_artists(child))
        return out
    out.append(item)
    return out


def _safe_style(style: dict) -> dict:
    """系列样式 → matplotlib kwargs（闭集已在 chartmodel 校验；这里只做类型钉）。"""
    out = {}
    allowed = {
        "color": str,
        "linewidth": float,
        "linestyle": str,
        "marker": str,
        "markersize": float,
        "markerfacecolor": str,
        "markeredgecolor": str,
        "markeredgewidth": float,
        "alpha": float,
        "facecolor": str,
        "edgecolor": str,
        "bar_width": float,
        "visible": bool,
        "hatch": str,
        "capsize": float,
        "cmap": str,
        "vmin": float,
        "vmax": float,
    }
    for key, kind in allowed.items():
        if key in style and style[key] is not None:
            out[key] = kind(style[key])
    return out


def _tick_facts(ax) -> dict:
    """视区内刻度事实（tickmodel 同款口径：`_update_ticks` 的取舍）。"""

    def one(axis, horizontal: bool) -> dict:
        drawn = axis._update_ticks()  # noqa: SLF001 — 渲染器自己的视区取舍
        ticks = []
        for t in drawn:
            loc = float(t.get_loc())
            label = t.label1.get_text()
            ticks.append({"value": loc, "label": label, "mathtext": label.startswith("$")})
        lo, hi = sorted(axis.get_view_interval())
        eps = (hi - lo) * 1e-9
        minor = [float(v) for v in axis.get_minorticklocs() if lo - eps <= v <= hi + eps]
        return {"ticks": ticks, "minor": minor, "offset_text": axis.get_offset_text().get_text()}

    return {"x": one(ax.xaxis, True), "y": one(ax.yaxis, False)}


def execute_request(req: dict) -> dict:
    """Fixed chart computation inside a pooled safe worker; no user script."""
    import base64

    import matplotlib
    import matplotlib.pyplot as plt
    from matplotlib.artist import ArtistInspector

    from . import chartwire

    # A task session is reused: success and failure must release its Figures.
    with matplotlib.rc_context():
        try:
            import numpy

            from tavotto import __version__

            engine = {
                "matplotlib": matplotlib.__version__,
                "numpy": numpy.__version__,
                "tavotto": __version__,
            }
            if req.get("action") is not None:
                from tavotto.rendercore.epscontainer import SceneEPSError, pack_prepared_eps

                if set(req) != {"action", "prepared"} or req["action"] != "pack_eps":
                    raise SceneEPSError("native_eps_invalid_payload", "Unknown fixed chart action")
                prepared = req["prepared"]
                eps = pack_prepared_eps(prepared)
                out = {
                    "engine": engine,
                    "eps_b64": base64.b64encode(eps).decode("ascii"),
                    **{
                        key: prepared[key]
                        for key in ("source_svg_sha256", "ps_sha256", "width_pt", "height_pt")
                    },
                }
            elif req.get("probe"):
                out = {"engine": engine}
            else:
                outline_text = req.get("outline_text", False)
                if not isinstance(outline_text, bool):
                    raise ValueError("outline_text must be a boolean")
                result = scaffold_fragment(
                    req.get("model", {}),
                    req.get("frame", {}),
                    salt=str(req.get("salt", "tavotto")),
                    render_profile=req.get("render_profile", LEGACY_PROFILE),
                    patches=req.get("patches", ()),
                    legend=req.get("legend", ()),
                    outline_text=outline_text,
                    include_series_points=req.get("include_series_points", True),
                    check_font_faces=req.get("check_font_faces", False),
                    archive_order=req.get("archive_order"),
                    simplify_paths=req.get("simplify_paths", False),
                    former_looks=req.get("former_looks", ()),
                )
                out = {
                    "fragment_b64": base64.b64encode(result["fragment"]).decode("ascii"),
                    **{key: value for key, value in result.items() if key != "fragment"},
                    "engine": engine,
                }
            chartwire.check_json(out, chartwire.MAX_STDOUT_BYTES)
            return out
        finally:
            plt.close("all")
            # ArtistInspector can cache bound legend getters and local artist
            # methods that close over an Axes. Both keep the whole Figure alive.
            for name in ("is_alias", "number_of_parameters"):
                method = getattr(ArtistInspector, name, None)
                if hasattr(method, "cache_clear"):
                    method.cache_clear()
