"""Reconstruct the reader settings of an archived Origin chart.

These are internal import options, never project or request fields. A fresh
import uses the defaults of ReadOptions. Original bytes are always
re-read and checked against the complete binding before writing a copy.
"""

from __future__ import annotations

import copy
import math
import re
from collections.abc import Collection
from dataclasses import asdict, dataclass, replace

from . import (
    chartmodel,
    opju,
    originaxisstyle,
    originfloating,
    origingroupstyle,
    originlayers,
    originprofiles,
    originrowgroups,
    origintext,
)

# 存回复核里，写出的副本按旧面板的这些读法开关重读。新读法开关必须登记在这里、
# `annotation_options`、复核自己指定的几项或下面的不参与名单之一（有用例核对）。
VERIFIED_SWITCHES = (
    "saved_split_ticks",
    "saved_tick_pad",
    "native_waterfall_planes",
    "native_depth_plane",
    "native_polar_scale",
    # A copy of an older panel is compared in the look that panel has.
    "native_title_share",
    "native_title_full_steps",
    "native_half_point_text",
    "native_tall_column_key",
    "native_reduced_keys",
    "native_mean_slots",
    "native_column_edge_scale",
    "native_layer_names",
    "native_device_faces",
    "native_key_margins",
    "native_bare_keys",
    "native_mixed_rows",
    "native_unscaled_box",
    "native_tall_image_key",
    "native_key_overflow",
    "native_plain_keys",
    "native_framed_outset",
    "native_line_box",
    "layer_standalone",
    "native_guide_grid_color",
    "native_page_formulas",
    "native_title_formulas",
)

# 复核那次读取按本次要写的内容自己给值。
SET_BY_REREAD = (
    "legacy_group_rows",
    "native_frame",
    "native_spatial_view",
    "native_worksheet_titles",
    "native_plot_order",
    "omit_hidden_titles",
)

# 不参与复核，按理由分组。
UNVERIFIED_SWITCHES = {
    "只用来在旧素材里找回字段，写出的副本不需要": (
        "saved_sample_notes",
        "saved_note_positions",
        "saved_segments",
        "saved_table_columns",
        "saved_column_pens",
        "legacy_text",
        "legacy_captions",
        "legacy_caption_mode",
        "archived_report_labels",
        "archived_scatter_defaults",
        "archived_star_rays",
        "archived_bare_star",
    ),
    # 副本重新导入就是今天的画面。旧读法与它不同时要让用户先预览（409），
    # 按旧读法复核会直接写入、把差异藏起来。
    "按今天的读法复核，差异须先给用户预览": (
        "decimal_axes",
        "hidden_axis_lines",
        "hidden_grids",
        "log_tick_axes",
        "native_axis_breaks",
        "native_axis_lines",
        "native_band_end_labels",
        "native_band_opacity",
        "native_bubble_opacity",
        "native_base_ticks",
        "native_box_summaries",
        "native_calendar",
        "native_cartesian_captions",
        "native_cartesian_scale",
        "native_colorbar_style",
        "native_column_bodies",
        "native_column_widths",
        "native_curve_gaps",
        "native_dash_strokes",
        "native_depth_label_shift",
        "native_drawing_outlines",
        "native_drawing_polygons",
        "native_edge_lengths",
        "native_far_axes",
        "native_floor_axes",
        "native_floor_frames",
        "native_front_ticks",
        "native_group_pens",
        "native_header_captions",
        "native_identity_line",
        "native_mean_lines",
        "native_mean_markers",
        "native_numeric_scales",
        "native_palette",
        "native_panel_layout",
        "native_pen_floor",
        "native_plot_opacity",
        "native_point_units",
        "native_power_guides",
        "native_row_positions",
        "native_spatial_grid",
        "native_spatial_ticks",
        "native_spatial_titles",
        "native_symbols",
        "native_ternary_grid",
        "native_tick_marks",
        "native_tick_styles",
        "native_title_alignment",
        "native_title_spacing",
        "native_top_title_spacing",
        "native_vertex_anchors",
        "native_vertex_titles",
        "native_worksheet_legends",
        "native_y_stack",
        "native_ylabel_layout",
    ),
}

# 只决定怎么画、后来才记进模型的字段；旧归档没有它们。
DRAWING_KEYS = (
    "default_fontfamily",
    "long_minus",
    "page_formulas",
    "title_formulas",
    "tick_label_arms",
    "axis_links",
    "locked_ranges",
    "frame_links",
)

#: 名字在色条下方的图像图例：色条连同行框的高（em）。
TALL_IMAGE_KEY_EM = 1.01

#: 10.4 单组柱图例的色块高（em）。早先不看图例里的内距、一律按这一档。
SHORT_COLUMN_KEY_EM = 0.95


def drawn_like(chart, like):
    """按 ``like`` 那份归档的画法重读来源，否则重画结果对不上，旧图就写不回去了。"""
    model = chart["model"]
    model = {k: v for k, v in model.items() if k not in DRAWING_KEYS or k in like}
    stored_axes = {a["id"]: a for a in like["axes"]}
    model["axes"] = [
        {k: v for k, v in a.items() if k != "tick_label_shift" or k in stored_axes.get(a["id"], a)}
        for a in model["axes"]
    ]
    for axis in model["axes"]:
        projection = axis.get("depth_projection", {})
        stored = stored_axes.get(axis["id"], {}).get("depth_projection", {})
        if "front_ticks" in projection.get("camera", {}) and "front_ticks" not in stored.get(
            "camera", {}
        ):
            camera = {k: v for k, v in projection["camera"].items() if k != "front_ticks"}
            axis["depth_projection"] = {**projection, "camera": camera}
            projection = axis["depth_projection"]
        if "depth_divisor" in projection.get("camera", {}) and "depth_divisor" not in stored.get(
            "camera", {}
        ):
            camera = {k: v for k, v in projection["camera"].items() if k != "depth_divisor"}
            axis["depth_projection"] = {**projection, "camera": camera}
        if "edges" in projection and any(
            "label_shift_em" in edge for edge in projection["edges"].values()
        ):
            old = stored.get("edges", {})
            edges = {
                side: {
                    k: v for k, v in edge.items() if k != "label_shift_em" or k in old.get(side, {})
                }
                for side, edge in projection["edges"].items()
            }
            axis["depth_projection"] = {**axis["depth_projection"], "edges": edges}
        title = "xlabel_tick_clearance"
        if "lift_em" in axis.get(title, {}) and "lift_em" not in stored_axes.get(
            axis["id"], {}
        ).get(title, {}):
            axis[title] = {k: v for k, v in axis[title].items() if k != "lift_em"}
    for axis in model["axes"]:
        stored = stored_axes.get(axis["id"], {}).get("tick_marks", {})
        marks = axis.get("tick_marks", {})
        # 有轴对象的层，至少一组刻度线带颜色；只看单组会错认没记颜色的那一组。
        thin = {
            k
            for k, v in marks.items()
            if "width" in v
            and "width" not in stored.get(k, v)
            and not any("color" in m for m in marks.values())
        }
        if thin:
            # 早先没给无轴对象的刻度线读线宽的归档，仍按默认线宽重读；来自轴对象
            # 的线宽要照实读回（可能是刚写进副本的新值）。
            axis["tick_marks"] = {
                k: {n: x for n, x in v.items() if n != "width" or k not in thin}
                for k, v in marks.items()
            }
    for switch in ("page_formulas", "title_formulas"):
        if switch not in like:
            model.pop(switch, None)
    if "long_minus" not in like:
        # 那时曲面、环形色标的负号不跟页面开关走：按归档自己存的写法。
        model["series"] = copy.deepcopy(model["series"])
        stored = {s["id"]: chartmodel.series_color_scale(s) for s in like["series"]}
        for series in model["series"]:
            style = chartmodel.series_color_scale(series).get("colorbar_style")
            old = stored.get(series["id"], {}).get("colorbar_style")
            if style is None or old is None:
                continue
            style.pop("minus_sign", None)
            if "minus_sign" in old:
                style["minus_sign"] = old["minus_sign"]
    return {**chart, "model": model}


#: 混合图层里缩小的柱形色块：平移、长度倍数、高（em）。
REDUCED_KEY_SAMPLE_BOX = (0.0, 0.88, 0.78)


@dataclass(frozen=True, kw_only=True)
class _Standalone:
    """Older readers applied these settings only to a standalone layer."""

    hidden_grids: bool = True
    legacy_captions: bool = False
    legacy_text: bool = False
    omit_hidden_titles: Collection[str] = ()
    saved_note_positions: dict[str, tuple[float, float]] | None = None
    legacy_group_rows: bool = False
    decimal_axes: dict | None = None
    log_tick_axes: dict | None = None
    native_tick_marks: bool = True
    native_tick_styles: bool = True
    native_band_opacity: bool = True
    native_plot_order: bool = True
    native_symbols: bool = True
    native_pen_floor: bool = True
    native_key_margins: bool = True
    native_bare_keys: bool = True
    native_mixed_rows: bool = True
    native_unscaled_box: bool = True
    native_tall_image_key: bool = True
    native_key_overflow: bool = True
    native_plain_keys: bool = True
    native_tall_column_key: bool = True
    native_reduced_keys: bool = True
    native_frame: bool = True
    native_vertex_titles: bool = True


@dataclass(frozen=True, kw_only=True)
class ReadOptions(_Standalone):
    """Settings that follow the source into each layer of a composite page."""

    native_plot_opacity: bool = True
    # Older reads drew a matrix bubble page opaque whatever its DataPlot said.
    native_bubble_opacity: bool = True
    native_numeric_scales: bool = True
    native_axis_breaks: bool = True
    native_cartesian_scale: bool = True
    native_polar_scale: bool = True
    native_column_widths: bool = True
    native_device_faces: bool = True
    native_title_share: bool = True
    native_title_full_steps: bool = True
    # Older reads dropped the half of a half point text size.
    native_half_point_text: bool = True
    native_row_positions: bool = True
    saved_column_pens: dict[str, tuple[bool, bool]] | None = None
    native_title_spacing: bool = True
    native_top_title_spacing: bool = True
    native_vertex_anchors: bool = True
    native_header_captions: bool = True
    native_cartesian_captions: bool = True
    native_worksheet_titles: bool = True
    native_ternary_grid: bool = True
    native_base_ticks: bool = True
    native_front_ticks: bool = True
    native_depth_label_shift: bool = True
    native_title_alignment: bool = True
    native_edge_lengths: bool = True
    native_mean_lines: bool = True
    native_dash_strokes: bool = True
    native_identity_line: bool = True
    native_power_guides: bool = True
    native_panel_layout: bool = True
    native_group_pens: bool = True
    # 旧读法不管“跟随网格色”，幂律参考线一律用记录里存的颜色。
    native_guide_grid_color: bool = True
    # Older panels draw a formula newly typed into a page text as the characters.
    native_page_formulas: bool = True
    # Older panels draw title and legend scripts as Unicode characters.
    native_title_formulas: bool = True
    # Per layer of an archived composite page: the switches `_layer_switches` judges.
    layer_standalone: dict[int, dict] | None = None
    archived_scatter_defaults: bool = False
    # 旧导入把实心星按八线星号的几何画；新导入的实心星几何宽高不等
    archived_star_rays: bool = False
    # 旧导入的星号序列没有实测几何，重放时不补
    archived_bare_star: bool = False
    native_column_bodies: bool = True
    # 旧读法不给模式 3 的实体描边；其中一版另记了只给图例色块用的边色。
    native_column_rims: bool = True
    column_key_edges: bool = False
    native_far_axes: bool = True
    # Not reset for composite children: an old layer keeps its row box unmoved.
    native_framed_outset: bool = True
    # Each of these changed what an archived page looks like; see drawing_options.
    native_opposite_lines: bool = True
    native_density_fill: bool = True
    native_box_labels: bool = True
    native_report_outliers: bool = True
    native_shaded_symbols: bool = True
    native_hidden_heads: bool = True
    # None for a fresh import. A replay names the axes its archived chart split
    # into two tick groups, and adds no refusal: that chart opened already.
    saved_split_ticks: frozenset[str] | None = None
    saved_tick_pad: bool = False
    native_axis_lines: bool = True
    hidden_axis_lines: bool = True
    native_box_summaries: bool = True
    native_mean_markers: bool = True
    native_calendar: bool = True
    # 旧读法把凹口箱线的均值槽位排在所有箱体之后，画面上盖住中位线。
    native_mean_slots: bool = True
    # 旧读法的柱框线不随图层缩放。
    native_column_edge_scale: bool = True
    # 旧读法漏掉自己有名字的图层（“TopX”）的坐标轴设置，以及整页存下的刻度线笔宽。
    native_layer_names: bool = True
    native_y_stack: bool = True
    native_spatial_view: bool = True
    native_spatial_titles: bool = True
    native_band_end_labels: bool = True
    native_spatial_grid: bool = True
    native_spatial_ticks: bool = True
    native_floor_axes: bool = True
    native_floor_frames: bool = True
    native_worksheet_legends: bool = True
    native_ylabel_layout: bool = True
    native_colorbar_style: bool = True
    native_point_units: bool = True
    native_curve_gaps: bool = True
    native_drawing_polygons: bool = True
    native_drawing_outlines: bool = True
    saved_segments: dict[str, int] | None = None
    native_palette: bool = True
    native_cell_notes: bool = True
    native_note_lines: bool = True
    saved_sample_notes: Collection[str] = ()
    saved_table_columns: set[tuple[str, ...]] | None = None
    archived_report_labels: bool = False
    native_angular_ticks: bool = True
    native_angular_rim: bool = True
    native_data_on_top: bool = True
    native_clip_data: bool = True
    native_grid_on_top: bool = True
    native_radial_grid: bool = True
    native_outer_ticks: bool = True
    native_label_box: bool = True
    native_stroked_heads: bool = True
    native_cell_strokes: bool = True
    native_interval_pens: bool = True
    native_flat_ramps: bool = True
    native_profile_means: bool = True
    native_waterfall_planes: bool = True
    native_depth_plane: bool = True
    legacy_caption_mode: str | None = None
    # Follows into the layers of a composite page: an old panel's notes keep their box there too.
    native_line_box: bool = True

    def for_composite(self):
        # Children use their own plot order and start with fresh standalone
        # defaults. The page supplies each child's actual caption context.
        return replace(self, **asdict(_Standalone(native_plot_order=False)))


def layer_control(saved, sid, layer):
    """Look up the archived binding in this layer, including single-layer views."""
    if saved is None:
        return None
    key = sid if sid in saved else originlayers.layer_prefix(layer) + sid
    return saved.get(key)


def column_controls(saved, sid, layer):
    if saved is None:
        return True, True
    return layer_control(saved, sid, layer) or (False, False)


def _archived_features(model):
    series = model["series"]
    return dict(
        native_opposite_lines=any("mirrored_axis_pens" in ax for ax in model["axes"]),
        native_density_fill=any(
            "region" in s and s.get("style", {}).get("facecolor") != "none" for s in series
        ),
        native_box_labels=any(
            "plot1_percentile_" in t["id"] and "decimal_places" in t.get("data_anchor", {})
            for t in model.get("texts", ())
        ),
        native_report_outliers=any(
            s.get("quartile_box", {}).get("part") in ("inner_outliers", "extreme_outliers")
            for s in series
        ),
        native_shaded_symbols=any("marker_shading" in s.get("style", {}) for s in series),
        # Older reads drew a hidden plot that heads a group.
        native_hidden_heads=any(s.get("style", {}).get("visible") is False for s in series),
    )


_BOX_SLOT = re.compile(rb'id="((?:layer\d+_)?plot\d+)_(mean|median)"')


def means_painted_last(source_svg):
    """归档来源里均值槽位在中位线槽位之后。只有凹口箱线的读法看这一项。"""
    # 组合图层的节点号带图层前缀，同一图层、同一序号的均值与中位线才配对。
    medians = {}
    for match in _BOX_SLOT.finditer(source_svg):
        plot, part = match.groups()
        if part == b"median":
            medians[plot] = match.start()
        elif plot in medians:
            return True
    return False


def scaled_column_edges(displayed, today):
    """归档的柱框线宽与今天读出的一致；``today`` 打不开时按今天的读法。"""
    if today is None:
        return True
    old, new = (
        [s.get("style", {}).get("linewidth") for s in m["series"] if s["kind"] == "bar"]
        for m in (displayed, today)
    )
    return old == new


def named_layer_marks(displayed, today):
    """归档的刻度线与今天读出的一致；``today`` 打不开时按今天的读法。"""
    if today is None:
        return True
    old, new = (
        [(ax.get("tick_marks"), ax.get("minor_tick_length_ratio")) for ax in m["axes"]]
        for m in (displayed, today)
    )
    return old == new


def drawing_options(displayed, today):
    """Read an archived chart the way it was drawn.

    A drawing change is left out only when the archive lacks it and today's
    reading of the same page (``None`` if it no longer opens) would add it.
    """
    old = _archived_features(displayed)
    new = _archived_features(today) if today else dict.fromkeys(old, True)
    return {k: old[k] or not new[k] for k in old}


def _title_offsets(model):
    return {
        (axis["id"], key): axis[key]["offset_pt"]
        for axis in model["axes"]
        for key in ("xlabel_tick_clearance", "left_ylabel_layout", "right_ylabel_layout")
        if "offset_pt" in axis.get(key, {})
    }


def moved_titles(displayed, today):
    """Titles that today's reading places elsewhere than the archived panel does."""
    old, new = _title_offsets(displayed), _title_offsets(today)
    return {k: old[k] for k in old.keys() & new.keys() if old[k] != new[k]}


def whole_step_titles(moved, whole):
    """Whether every such title sits where the reading by the counts alone puts it."""
    offsets = _title_offsets(whole)
    return bool(moved) and all(offsets.get(k) == v for k, v in moved.items())


def _text_sizes(model, patches):
    sizes = {t["id"]: t["fontsize"] for t in model.get("texts", ()) if "fontsize" in t}
    sizes.update((p["gid"], p["value"]) for p in patches if p["prop"] == "fontsize")
    return sizes


def resized_texts(model, patches, today_model, today_patches):
    """Text sizes that two readings give differently, keyed to the first one's value."""
    old, new = _text_sizes(model, patches), _text_sizes(today_model, today_patches)
    return {k: old[k] for k in old.keys() & new.keys() if old[k] != new[k]}


def whole_point_texts(halved, model, patches):
    """Whether the archive holds the whole size of every text that has a half point.

    ``halved`` maps those texts to their size without it. Other sizes may differ
    from today's reading for unrelated reasons and say nothing about this.
    """
    sizes = _text_sizes(model, patches)
    return bool(halved) and all(sizes.get(k) == v for k, v in halved.items())


def annotation_options(model):
    """The fresh verification render keeps only the archived annotation bindings."""
    series = model.get("series", ())
    columns = [s for s in series if "width_fraction" in s.get("bar_plane", {})]
    polar = [ax["polar"] for ax in model["axes"] if "polar" in ax]
    # A caption filled from the worksheet never records its line advance.
    notes = [
        t
        for t in model.get("texts", ())
        if re.fullmatch(r"(?:layer[1-9]\d*_)?(?:note\d+|axis_title_x_top)", t["id"])
        and not {"caption_parts", "cell_value"} & t.keys()
    ]
    return dict(
        # 旧读法不管“跟随网格色”；存回的每一次复核都要照旧画，否则整页对不上。
        native_guide_grid_color=not any(
            guide["pen"]["color"] != ax["gridlines"][f"{dim}_major"]["color"]
            for ax in model["axes"]
            for guide in ax.get("power_guides", ())
            # 正比式写在 X 轴上，反比式写在 Y 轴上，各跟各的网格。
            for dim in ("x" if guide["exponent"] == 1 else "y",)
            if f"{dim}_major" in ax.get("gridlines", {})
        ),
        # 旧面板的页面文字里新写的公式按原文画，存回也要照原文写。
        native_page_formulas=not model.get("texts") or "page_formulas" in model,
        native_title_formulas="title_formulas" in model,
        native_column_rims=not any(s["style"].get("edgecolor") == "none" for s in columns),
        column_key_edges=any("key_edge" in s["bar_plane"] for s in columns),
        # Older readers drew every note in one style, 80% down its box.
        native_note_lines=not notes or any("line_step" in t or "runs" in t for t in notes),
        native_cell_notes=any("cell_value" in t for t in model.get("texts", ())),
        native_angular_ticks=any("angular_ticks" in p for p in polar),
        native_angular_rim=any("rim" in p.get("angular_ticks", {}) or "rulers" in p for p in polar),
        native_radial_grid=any("radial_grid" in p for p in polar),
        native_outer_ticks=any("angular_rim" in p for p in polar),
        native_label_box=any("label_box" in p for p in polar),
        native_stroked_heads=any("filled_head" in s.get("event_span", {}) for s in series),
        native_interval_pens=not any(
            {"baseline_column", "bar_volume"} <= s.keys()
            and s.get("style", {}).get("edgecolor") == "none"
            for s in series
        ),
        # An earlier reader kept the ramp of every direction.
        native_flat_ramps=not any("bar_gradient" in s for s in series),
        native_cell_strokes=any(
            "edge_segments" in s.get("image_spec", {}).get("cell_groups", {}) for s in series
        ),
        native_profile_means=any(s["id"] == "profile_means" for s in series),
        native_data_on_top=any("data_on_top" in ax for ax in model["axes"]),
        native_clip_data=any("clip_data" in ax for ax in model["axes"]),
        native_grid_on_top=any("grid_on_top" in ax for ax in model["axes"]),
    )


def annotation_records(scaffold, fields):
    """Identify original objects by their record in the same immutable project."""
    records = {}
    for gid, owner in scaffold["gid_roles"].items():
        if gid.startswith("fig.texts_"):
            key = owner, "text"
        elif ".tables_" in gid:
            key = owner, "visible"
        else:
            continue
        if key in fields:
            records[gid] = fields[key][0]
    for (gid, prop), field in fields.items():
        if gid.endswith(".legend") and prop == "visible":
            records[gid] = field[0]
    return records


def caption_preview(defaults, original, requested):
    # The literal caption is unchanged in older panels. Offer its missing
    # defaults only while the user has left the caption and appearance alone.
    def values(patches):
        return {(p["gid"], p["prop"]): p["value"] for p in patches}

    archived, shown = values(original), values(requested)
    labels = {
        p["gid"]
        for p in defaults
        if p["prop"] == "text"
        and (
            p["gid"].startswith("fig.texts_")
            or p["gid"].endswith((".xlabel", ".ylabel"))
            or ".legend.texts_" in p["gid"]
        )
    }
    captions = []
    for p in defaults:
        gid, prop = p["gid"], p["prop"]
        if gid not in labels or shown.get((gid, "text")) != archived.get((gid, "text")):
            continue
        key = gid, prop
        if shown.get(key) != archived.get(key) or shown.get(key) == p["value"]:
            continue
        if (
            prop == "text"
            or (prop in ("fontsize", "color") and ".legend.texts_" not in gid)
            or (prop in ("weight", "style") and key not in shown and ".legend.texts_" not in gid)
            or (
                prop == "pos_frac"
                and gid.startswith("fig.texts_")
                and (gid, "text") not in shown
                and key not in shown
            )
        ):
            captions.append(p)
    return captions


def annotation_preview(embedded, hot, modern, defaults, before, after):
    """Restore native page objects without retargeting edits on numbered notes."""
    old, live, new = embedded.model, hot.chart["model"], modern["model"]

    def affected(p):
        gid = p["gid"]
        # A legend and each of its entries belong to one native text box.
        if ".legend" in gid:
            gid = gid.partition(".legend")[0] + ".legend"
        elif not (gid.startswith("fig.texts_") or ".tables_" in gid):
            return False
        return gid not in before or before[gid] != after.get(gid)

    def values(patches):
        return {(p["gid"], p["prop"]): p["value"] for p in patches if affected(p)}

    if values(embedded.overrides) != values(hot.overrides):
        raise ValueError("Cannot reassign edited annotations to new Origin objects")
    reset = sorted({p["gid"] for p in embedded.overrides if affected(p)})
    patches = [p for p in defaults if affected(p)]
    # A user may have already changed the plotted observations. Only
    # table columns read from this same source may join the dataset.
    columns = new["dataset"]["columns"]
    previous = old["dataset"]["columns"]
    current = live["dataset"]["columns"]
    reports = {k for t in new.get("tables", ()) for k in t["columns"]}
    if (
        live != {**old, "dataset": live["dataset"], "data_digest": live["data_digest"]}
        or hot.chart["binding"] != embedded.binding
        or previous.keys() != current.keys()
        or not previous.keys() <= columns.keys()
        or columns.keys() - previous.keys() - reports
        or any(columns[k] != v and k not in reports for k, v in previous.items())
        or any(current[k] != previous[k] for k in reports & previous.keys())
    ):
        raise ValueError("Origin annotations conflict with the current worksheet or chart")
    dataset = {
        **live["dataset"],
        "columns": {k: v if k in reports else current[k] for k, v in columns.items()},
    }
    model = {**new, "dataset": dataset, "data_digest": chartmodel.digest_of(dataset)}
    return model, patches, reset


def _source_options(embedded):
    """Inherit worksheet links and labels from the asset, before live edits."""
    model = embedded["model"]
    texts = model.get("texts", ())
    series = model["series"]
    entries = [
        entry for legend in embedded["binding"].get("legend", ()) for entry in legend["entries"]
    ]
    ternary = {s["id"] for s in series if "ternary" in s}
    axes = [ax for ax in model["axes"] if ax.get("kind") == "ternary"]
    bars = [s for s in series if s["kind"] == "bar"]
    # A hatch on one layer proves nothing about another layer's brushes.
    # Only restore the width record on a leader if a member used its pen.
    width_owners = {s.get("style_sources", {}).get("linewidth") for s in bars}
    stars = [
        m
        for s in series
        for m in s.get("marker_geometry", ())
        if m["shape"] == "*" and "stem_bounds" not in m
    ]
    return dict(
        **annotation_options(model),
        # Old panels could expose a sample box as a note. Match it when
        # locating source fields, never when verifying a freshly opened copy.
        saved_sample_notes=frozenset(
            t["text"].replace("\r\n", "\n") for t in texts if r"\l(" in t.get("text", "")
        ),
        archived_star_rays=bool(stars) and all(m["width"] == m["height"] for m in stars),
        archived_bare_star=any(
            s.get("style", {}).get("marker") == "*"
            and not any(m["shape"] == "*" for m in s.get("marker_geometry", ()))
            for s in series
        ),
        saved_table_columns={tuple(t["columns"]) for t in model.get("tables", ())},
        archived_report_labels=any("number_format" not in t for t in model.get("tables", ())),
        saved_segments={
            ax["id"]: sum("space" in a for a in ax.get("direction_arrows", ()))
            for ax in model["axes"]
        },
        saved_column_pens={
            s["id"]: (
                "alpha_steps" in s.get("style", {}),
                s["id"] in width_owners or "linewidth" in s.get("style_sources", {}),
            )
            for s in bars
        },
        native_vertex_anchors=any("font_cell_anchor" in t for t in texts),
        native_ternary_grid=any("linear_ticks" in ax for ax in axes),
        native_base_ticks=any("z" in ax.get("linear_ticks", {}) for ax in axes),
        native_header_captions=any("caption_parts" in t for t in texts)
        or any(entry.get("series") in ternary and "worksheet_label" in entry for entry in entries),
        # Even pages with literal captions can have worksheet comments.
        native_worksheet_legends=any(entry.get("worksheet_label") for entry in entries)
        or any("comment" in info for info in model.get("column_metadata", {}).values()),
        native_drawing_outlines=any(s.get("missing_rows") == "close" for s in series),
        native_drawing_polygons=any(s.get("region", {}).get("shape") == "polygon" for s in series),
    )


def _axis_options(axes, texts):
    first = axes[0]
    keys = {key for ax in axes for key in ax}
    cameras = [
        ax["depth_projection"]["camera"]
        for ax in axes
        if ax.get("depth_projection", {}).get("camera")
    ]
    return dict(
        native_depth_label_shift=any(
            "label_shift_em" in edge
            for ax in axes
            for edge in ax.get("depth_projection", {}).get("edges", {}).values()
        ),
        # 只有开着该项的页面才写这个键；没有它的存档按正放的字重读。
        native_depth_plane=any("labels_in_plane" in ax.get("depth_projection", {}) for ax in axes),
        native_front_ticks=any("front_ticks" in camera for camera in cameras),
        # Earlier layouts omitted dormant grids; visible native lines still have to agree.
        hidden_grids="gridlines" in first,
        decimal_axes=first.get("decimal_exponents", {}),
        log_tick_axes=first.get("log_ticks", {}),
        native_frame="frame_stroke" in first,
        native_tick_marks="tick_marks" in first,
        # Older readers linked every minor mark to its major length. When
        # opposite edges disagree, current readers expose neither a single
        # length nor that automatic ratio, even if all widths are ambiguous.
        native_tick_styles=any(
            "width" in group
            or "length" in group
            or (name.endswith("_minor") and name[0] not in first.get("minor_tick_length_ratio", {}))
            for name, group in first.get("tick_marks", {}).items()
        ),
        native_mean_lines="mean_lines" in keys,
        # Earlier layouts scaled every dash by the pen width.
        native_dash_strokes=bool(keys & {"grid_dash_stroke", "reference_dash_stroke"}),
        native_identity_line="identity_line" in keys,
        native_power_guides="power_guides" in keys,
        native_panel_layout="bound_guides" in keys
        or any("x_major" in ax.get("tick_marks", {}) for ax in axes),
        native_spatial_view=all("view" in camera for camera in cameras),
        native_spatial_grid="spatial_major_grid" in keys
        or any("z_major" in ax.get("gridlines", {}) for ax in axes),
        native_floor_axes=any("floor_axes" in camera for camera in cameras),
        native_floor_frames=any("frame" in camera.get("floor_axes", {}) for camera in cameras),
        native_spatial_ticks=any("spatial_ticks" in camera for camera in cameras),
        native_spatial_titles="spatial_titles" in keys,
        native_band_end_labels="band_end_labels" in keys,
        native_ylabel_layout=bool(keys & {"left_ylabel_layout", "right_ylabel_layout"}),
        native_y_stack="y_stack" in keys,
        native_calendar="calendar_ticks" in keys,
        native_mean_markers="mean_markers" in keys,
        native_axis_lines="zero_lines" in keys,
        hidden_axis_lines="hidden_axis_lines" in keys,
        native_far_axes=bool(
            keys & {"mirrored_tick_labels", "secondary_ticks", "right_y_of", "y_axis_side"}
        )
        or any(re.fullmatch(r"(?:layer[1-9]\d*_)?axis_title_x_top", t["id"]) for t in texts),
        # 一页多层时各层的轴各算各的：顶轴拆开了，底轴那层照旧。
        saved_split_ticks=frozenset(
            (found[0] if (found := re.match(r"layer[1-9]\d*_", ax["id"])) else "") + d
            for ax in axes
            for d in ax.get("secondary_ticks", ())
        ),
        saved_tick_pad=any(
            "x" in ax.get("secondary_ticks", ())
            and isinstance(pad := ax.get("tick_label_pad", {}).get("x"), dict)
            and pad.get("anchor") == "auto"
            for ax in axes
        ),
        native_edge_lengths="secondary_minor_tick_length_ratio" in keys
        or any("right_y_of" in ax and "y" in ax.get("minor_tick_length_ratio", {}) for ax in axes),
        native_title_alignment=any(
            any(
                "alignment" in ax.get(key, {})
                for key in ("xlabel_tick_clearance", "left_ylabel_layout")
            )
            or (
                isinstance(pad := ax.get("tick_label_pad", {}).get("x"), dict)
                and "anchor" not in pad
            )
            for ax in axes
        ),
        native_top_title_spacing="top_xlabel_layout" in keys,
        native_title_spacing="xlabel_tick_clearance" in keys,
        native_plot_order="series_order" in keys,
        # 底面填色和页面虚线笔一起加入瀑布图；两样都没有的面板按原样重读
        native_waterfall_planes=not any(
            "camera" not in ax["depth_projection"]
            and "floor_fill" not in ax["depth_projection"]
            and "grid_dash_stroke" not in ax
            for ax in axes
            if "depth_projection" in ax
        ),
        native_axis_breaks=any(
            "linear_break" in tick for ax in axes for tick in ax.get("log_ticks", {}).values()
        ),
        native_numeric_scales=any(
            tick.get("switchable") for ax in axes for tick in ax.get("log_ticks", {}).values()
        ),
    )


def _layer_switches(legends, series, texts):
    """Switches of `_Standalone` that a composite page reads layer by layer.

    Each was added after composite pages could already be saved, so an archived
    layer may need the older reading even though `for_composite` resets them.
    Judged on one layer's own legends: two layers of a page can differ.
    """
    return dict(
        # Prior grouped matrices placed row one at the high end of the shared Y axis.
        legacy_group_rows=any(
            spec.get("cell_groups") and spec["extent"][2] > spec["extent"][3]
            for s in series
            if (spec := s.get("image_spec"))
        ),
        native_pen_floor=any(
            "min_stroke" in mark for s in series for mark in s.get("marker_geometry", ())
        ),
        # Text legends always had their margin; other keys gained it later. A
        # margin that follows the frame also marks a later read with no box.
        native_key_margins=any(
            "framed_outset" in leg or (leg.get("frame_outset") and "label_metrics" not in leg)
            for leg in legends
        ),
        # A saved margin may sit on a legend with no box, which newer reads leave
        # out; reread such panels the way they were saved.
        native_bare_keys=any("framed_outset" in leg for leg in legends)
        or not any(leg.get("frame_outset") and "label_metrics" not in leg for leg in legends),
        # Boxes mixing columns with other plots gained the row offset later.
        native_mixed_rows=any(
            "row_offset" in leg
            # 混合图层里缩小的柱形色块自带 sample_box，其余带它的行框不是混合图层。
            and leg.get("sample_box") in (None, list(REDUCED_KEY_SAMPLE_BOX))
            for leg in legends
        ),
        # Unscaled one-row boxes took their saved size later.
        native_unscaled_box=any("row_padding" in leg for leg in legends),
        # 名字在色条下方的图像图例后来加高；旧面板存的是 0.9 em 那一档。
        native_tall_image_key=not any(
            math.isclose(leg.get("handle_height", 0), (0.9 - 0.35 * 0.7) / 0.65) for leg in legends
        ),
        # 会被页面右缘裁掉的图像图例名后来挪到色条下方；旧面板存的是并排的那一种。
        native_key_overflow=not any(leg.get("column_layout") != "stacked" for leg in legends),
        # 无框图例的柱色块后来才按标准样本读；旧面板的图例不带样本尺寸。
        native_plain_keys=any({"handle_height", "sample_ink"} & leg.keys() for leg in legends),
        # 带旧内距的单组柱图例后来读成与旧版本一样高；旧面板存的是矮的那一档。
        native_tall_column_key=not any(
            math.isclose(leg.get("handle_height", 0), (SHORT_COLUMN_KEY_EM - 0.35 * 0.7) / 0.65)
            for leg in legends
        ),
        # 缩小的柱色块是后来才按此尺寸画的；旧面板里没有它，重读时不能凭空多出来。
        native_reduced_keys=any(
            leg.get("sample_box") == list(REDUCED_KEY_SAMPLE_BOX) for leg in legends
        ),
        native_vertex_titles=any("font_cell_edge" in t for t in texts),
    )


def _composite_switches(embedded, series, texts):
    legends = embedded["binding"].get("legend", ())
    numbers = {int(found[1]) for item in series if (found := re.match(r"layer(\d+)_", item["id"]))}
    result = {}
    for number in sorted(numbers):
        prefix = originlayers.layer_prefix(number)
        result[number] = _layer_switches(
            [leg for leg in legends if leg.get("id", "").startswith(prefix)],
            [item for item in series if item["id"].startswith(prefix)],
            [item for item in texts if item["id"].startswith(prefix)],
        )
    return result or None


def archive_options(embedded, displayed):
    """Match the displayed layout while recovering the original asset's bindings."""
    series = displayed["series"]
    texts = displayed.get("texts", ())
    return dict(
        **_source_options(embedded),
        **_axis_options(displayed["axes"], texts),
        **_layer_switches(embedded["binding"].get("legend", ()), series, texts),
        layer_standalone=_composite_switches(embedded, series, texts),
        native_cartesian_scale=True,
        # The margin followed the frame only in later reads.
        native_framed_outset=any(
            "framed_outset" in leg for leg in embedded["binding"].get("legend", ())
        ),
        # 说明的文字框后来按行高画；旧面板的说明没有这一项。
        native_line_box=not texts or any("box_fit" in t for t in texts),
        # 更早导入的分类极坐标层没有套用层缩放，重读时照旧。
        native_polar_scale=any(
            {"layer_scale", "category_rim"} & a.get("polar", {}).keys() for a in displayed["axes"]
        ),
        saved_note_positions={
            t["id"]: (t["x"], t["y"])
            for t in texts
            if "x" in t and "y" in t and "data_anchor" not in t
        },
        native_row_positions=any("row_x_start" in s for s in series),
        native_column_widths=any("bar_width_fraction" in s.get("style", {}) for s in series),
        # Settled by rereading: see the retry in the save plan.
        native_device_faces=True,
        # A waterfall title took its stored share of the layer width later.
        native_title_share=any(
            "offset_share" in a.get("xlabel_tick_clearance", {}) for a in displayed["axes"]
        ),
        native_column_bodies=any(
            s["kind"] == "bar" and "visible" in s.get("style", {}) for s in series
        ),
        native_curve_gaps=any(
            "missing_rows" in s for group in (embedded["model"]["series"], series) for s in group
        ),
        native_point_units=any("float32_diameter_unit" in s.get("point_scale", {}) for s in series),
        native_colorbar_style=any(
            "colorbar_style" in chartmodel.series_color_scale(s) for s in series
        ),
        native_box_summaries=any(
            "box_summary" in s or "calculation" in s.get("stored_box_summary", {}) for s in series
        ),
        native_group_pens=any(
            "linewidth" in s.get("style_sources", {}) and "bar_anchor" not in s for s in series
        ),
        native_plot_opacity=any(
            s["kind"] in ("line", "scatter") and "alpha_steps" in s.get("style", {}) for s in series
        ),
        native_bubble_opacity=any(
            "size_column" in s.get("point_scale", {}) and "alpha" in s.get("style", {})
            for s in series
        ),
        native_band_opacity=any(
            s["kind"] == "band" and "alpha_steps" in s.get("style", {}) for s in series
        ),
        # Grouped markers may omit both ink fields. XY opacity arrived after
        # the separate stroke reader, so these lines also use the stroke pen.
        native_symbols=any(
            {"marker_stride", "markerfacecolor", "markeredgecolor"}.intersection(s.get("style", {}))
            or s["kind"] == "line"
            and {"marker", "alpha_steps"} <= s.get("style", {}).keys()
            for s in series
        ),
    )


def archived_curve_styles(fields, layout, model, archived):
    """Restore only the shape and point units explained by the original records."""
    series = model["series"]
    if series == archived or len(series) != len(archived):
        return model
    restored = list(series)
    scales = originaxisstyle.cartesian_scales(model["axes"], layout)
    units = {ax["id"]: scales.get(f"axes_{i}") for i, ax in enumerate(model["axes"])}
    for i, (current, old) in enumerate(zip(series, archived, strict=True)):
        if current == old or "bar_anchor" in current:
            continue
        owner = "series:" + current["id"]
        style = dict(current.get("style", {}))
        prior = old.get("style", {})
        field = fields.get((owner, "marker"))
        if field and field[2] in ("group_marker", "ray_group_marker") and not field[1][1].activate:
            for code in (6, 7, 8):
                if (
                    style.get("marker") == origingroupstyle.GROUP_SYMBOLS[code]
                    and prior.get("marker") == opju.MARKERS[code]
                ):
                    style["marker"] = prior["marker"]
        if scale := units.get(current["axes"]):
            for prop in ("markersize", "linewidth"):
                if (
                    type(prior.get(prop)) in (float, int)
                    and originaxisstyle.scaled_curve_pen(fields.get((owner, prop)), scale)
                    and origintext.page_points(prior[prop], scale) == style.get(prop)
                ):
                    style[prop] = prior[prop]
        if style != current.get("style", {}) and {**current, "style": style} == old:
            restored[i] = old
            layout["archived_scatter_groups"] = True
    return {**model, "series": restored}


def archived_axis_labels(raw, fields, layout, model, original, displayed):
    """Recognise only omissions and offsets explained by the same archived axis records."""
    raw = layout.get("record_source", raw)
    axes = model["axes"]
    if axes == displayed["axes"]:
        return model
    if not len(axes) == len(original["axes"]) == len(displayed["axes"]):
        return model
    restored = list(axes)
    for i, axis in enumerate(axes):
        saved, live = original["axes"][i], displayed["axes"][i]
        if "tick_divisors" in axis and "tick_divisors" not in saved and "tick_divisors" not in live:
            restored[i] = dict(axis)
            layout.setdefault("axis_label_updates", {}).setdefault(axis["id"], {})[
                "tick_divisors"
            ] = restored[i].pop("tick_divisors")
        if not opju.short_plot_layout(raw):
            continue
        for key in ("xlabel_tick_clearance", "left_ylabel_layout", "right_ylabel_layout"):
            native = axis.get(key)
            previous = saved.get(key)
            if not native or previous == native or previous != live.get(key):
                continue
            label = "xlabel" if key == "xlabel_tick_clearance" else "ylabel"
            field = fields.get((f"axes_{i}.{label}", "pos_frac"))
            if not field or field[2] != "axis_title_offset":
                continue
            (start, end), (steps, *_), _ = field
            header = opju.sparse(memoryview(raw)[start:end], 0, 56)
            counts = opju.title_counts(header, opju.TITLE_OFFSET_WORD)
            offset = [s * n for s, n in zip(steps, counts, strict=True)]
            if previous == {**native, "offset_pt": offset}:
                restored[i] = {**restored[i], key: previous}
                layout.setdefault("axis_label_updates", {}).setdefault(axis["id"], {})[key] = native
    return {**model, "axes": restored}


def unbound_titles(layout, axis_id):
    for layer in layout.get("layers", ()):
        if axis_id.startswith(layer["prefix"]):
            return layer["layout"].get("unbound_titles", {})
    return layout.get("unbound_titles", {})


#: Key height of every rectangular sample before readers knew the 10.4 metrics.
_TEXT_LINE_KEY = (1.09 - 0.35 * 0.7) / 0.65


def _legend_layout(leg, previous, displayed, boxes):
    updates = _legend_features(leg, previous, displayed, boxes)
    height = leg.get("handle_height")
    if (
        height is not None
        and height != _TEXT_LINE_KEY
        and previous.get("handle_height") == displayed.get("handle_height") == _TEXT_LINE_KEY
    ):
        updates["handle_height"] = height
    # How a key is painted follows the panel: offer it where the saved one predates it.
    updates.update(
        (k, leg[k])
        for k in ("sample_ink", "row_offset", "sample_box")
        if k in leg and k not in previous and k not in displayed
    )
    return updates


def _legend_features(leg, previous, displayed, boxes):
    # Restore only inherited geometry. Free placement on either copy must survive.
    feature = "frame_outset" if "frame_outset" in leg else "frame_over_keys"
    if feature not in leg:
        return {}
    if feature in previous:
        updates = {}
        if (
            "column_layout" in leg
            and "column_layout" not in previous
            and "column_layout" not in displayed
        ):
            updates["column_layout"] = leg["column_layout"]
        # Older text legends always placed the frame outside their anchor.
        padding = leg.get("row_padding", {})
        old_padding = dict(clear=padding.get("clear"), painted=padding.get("clear"))
        if (
            feature == "frame_outset"
            and leg[feature] == 0
            and previous[feature] == displayed.get(feature) == 0.125
            and previous.get("row_padding") == displayed.get("row_padding") == old_padding
        ):
            updates.update(frame_outset=leg[feature], row_padding=padding)
        return updates
    sample_keys = (
        "anchor",
        "handle_height",
        "row_padding",
        "frame_over_keys",
        "frame_outset",
        "column_layout",
    )
    additions = {
        k: leg[k] for k in sample_keys if k in leg and k not in previous and k not in displayed
    }
    old_rect = boxes[leg["id"]][1].previous_rect
    if (
        feature in additions
        and old_rect
        and leg["rect"] != list(old_rect)
        and previous["rect"] == displayed["rect"] == list(old_rect)
    ):
        additions["rect"] = leg["rect"]

    return additions


class ArchivedPage:
    """Compare independent reads of the source against the same saved and live state."""

    def __init__(self, original, expected, *, axes, edits, legends, boxes):
        self.original = original["model"]
        self.expected = expected
        # Earlier caption readers knew literal templates but lacked worksheet
        # links. Only restore the links proved by the first read of the source.
        self.caption_axes = {ax["id"]: ax for ax in axes}
        self.edited_text = {p["gid"] for p in edits if p["prop"] == "text"}
        self.archived = {leg["id"]: leg for leg in original["binding"].get("legend", ())}
        self.displayed = {leg["id"]: leg for leg in expected["binding"].get("legend", ())}
        self.sample_layouts = {}
        self.metric_ids = []
        for leg in legends:
            key = leg["id"]
            old, live = self.archived.get(key), self.displayed.get(key)
            if not old or not live:
                continue
            if (
                leg.get("label_metrics") == "typographic"
                and "label_metrics" not in old
                and "label_metrics" not in live
            ):
                self.metric_ids.append(key)
            if changes := _legend_layout(leg, old, live, boxes):
                self.sample_layouts[key] = changes

    def _legend(self, leg):
        key = leg["id"]
        old = self.archived.get(key, {})
        restored = dict(leg)
        if "follow_visibility" not in old and "follow_visibility" not in self.displayed.get(
            key, {}
        ):
            restored.pop("follow_visibility", None)
        for field in self.sample_layouts.get(key, {}):
            if field in old:
                restored[field] = old[field]
            else:
                restored.pop(field, None)
        for added in ("sample_ink", "row_offset", "sample_box"):
            if added not in old and added not in self.displayed.get(key, {}):
                restored.pop(added, None)
        if key in self.metric_ids:
            restored.pop("label_metrics", None)
        return restored

    def matches(self, chart, layout):
        # A newly imported chart normally matches without any projection.
        if chart == self.expected:
            return True
        binding = chart["binding"]
        if "legend" in binding:
            binding = {**binding, "legend": [self._legend(leg) for leg in binding["legend"]]}
        model = dict(chart["model"])
        expected = self.expected["model"]
        # A column slice or caption that both stored copies predate can be
        # projected out. Losing it in the live chart alone breaks ownership.
        for key in ("column_views", "column_metadata", *DRAWING_KEYS):
            if key not in self.original and key not in expected:
                model.pop(key, None)
        if not any("tick_label_shift" in a for a in (*self.original["axes"], *expected["axes"])):
            model["axes"] = [
                {k: v for k, v in a.items() if k != "tick_label_shift"} for a in model["axes"]
            ]
        restored = {**chart, "binding": binding, "model": model}
        if restored == self.expected:
            return True
        for key in ("series", "axes"):
            if not len(model[key]) == len(self.original[key]) == len(expected[key]):
                return False
        # Failed probes must not contribute layout changes to later attempts.
        changes = {}
        model["axes"] = [
            self._axis(i, ax, old, live, model["series"], layout, changes)
            for i, (ax, old, live) in enumerate(
                zip(model["axes"], self.original["axes"], expected["axes"], strict=True)
            )
        ]
        model["series"] = _series(
            model["series"], self.original["series"], expected["series"], layout, changes
        )
        if restored != self.expected:
            return False
        if scales := changes.pop("source_scale_layouts", None):
            layout.setdefault("source_scale_layouts", {}).update(scales)
        layout.update(changes)
        return True

    def _axis(self, i, ax, old_ax, live_ax, series, layout, changes):
        axis = originaxisstyle.archived_tick_widths(
            origingroupstyle.archived_row_label_axis(ax, old_ax, series), old_ax, layout
        )
        if "axis_label_links" not in axis and "axis_label_links" in old_ax:
            current = self.caption_axes.get(old_ax["id"], {})
            links = current.get("axis_label_links")
            # A stale literal may not replace a worksheet title silently.
            # An explicit text edit supersedes that literal on replay.
            if links == old_ax["axis_label_links"] == live_ax.get("axis_label_links") and all(
                axis.get(dim + "label") == current.get(dim + "label")
                or f"axes_{i}.{dim}label" in self.edited_text
                for dim in links
            ):
                axis = {**axis, "axis_label_links": links}
                # A project with an older legend formula can already know
                # which visible plots supply the axis title. Restore only
                # the exact source order proved by the original page.
                sources = current.get("axis_label_sources")
                if (
                    sources
                    and "axis_label_sources" not in axis
                    and sources
                    == old_ax.get("axis_label_sources")
                    == live_ax.get("axis_label_sources")
                ):
                    axis["axis_label_sources"] = sources
        if missing := originaxisstyle.missing_axis_styles(axis, old_ax, live_ax):
            axis = {k: v for k, v in axis.items() if k not in missing}
        missing_marks, missing_labels = originaxisstyle.missing_tick_inks(axis, old_ax, live_ax)
        if originaxisstyle.missing_bottom_anchor(axis, old_ax, live_ax):
            axis = dict(axis)
            other = {k: v for k, v in axis.pop("tick_label_pad").items() if k != "x"}
            if other:
                axis["tick_label_pad"] = other
        if (
            layout.get("matrix_frame")
            and "mirrored_axis_pens" in axis
            and "mirrored_axis_pens" not in old_ax
            and "mirrored_axis_pens" not in live_ax
        ):
            axis = {key: v for key, v in axis.items() if key != "mirrored_axis_pens"}
            changes["legacy_matrix_frame"] = True
        if missing_marks:
            axis = {
                **axis,
                "tick_marks": {
                    name: {k: v for k, v in mark.items() if k != "color"}
                    if name in missing_marks
                    else mark
                    for name, mark in axis["tick_marks"].items()
                },
            }
        if missing_labels:
            axis = dict(axis)
            labels = {
                dim: side
                for dim, side in axis.pop("tick_label_spines").items()
                if dim not in missing_labels
            }
            if labels:
                axis["tick_label_spines"] = labels
        projection = axis.get("depth_projection", {})
        camera = projection.get("camera", {})
        ticks = camera.get("spatial_ticks", {})
        if "minor" in ticks:
            previous = {k: v for k, v in ticks.items() if k != "minor"}
            if previous["labels"] == "auto_numeric":
                previous["labels"] = "numeric"
            if all(
                ax.get("depth_projection", {}).get("camera", {}).get("spatial_ticks") == previous
                for ax in (old_ax, live_ax)
            ):
                prior = {**projection, "camera": {**camera, "spatial_ticks": previous}}
                # A pair with different subdivision counts previously omitted
                # the entire minor group. Still compare both limits and steps.
                if "minor_count" in projection.get("secondary_z", {}):
                    prior["secondary_z"] = {
                        k: v for k, v in projection["secondary_z"].items() if k != "minor_count"
                    }
                axis = {**axis, "depth_projection": prior}
        for key, (previous, displayed) in unbound_titles(layout, old_ax["id"]).items():
            if old_ax.get(key) == live_ax.get(key) in previous and axis.get(key) == displayed:
                axis = {**axis, key: old_ax[key]}
        for key in (
            "bar_frame",
            "axis_label_sources",
            "collapse_hidden_columns",
            "line_frame",
            "inner_angular_axis",
            "tick_label_pad",
            "date_tick_unit_pt",
            "named_ticks",
        ):
            if key in axis and key not in old_ax and key not in live_ax:
                axis = {k: v for k, v in axis.items() if k != key}

        return axis


def _series(native, archived, live_series, layout, changes):
    marker_updates = originprofiles.archived_marker_updates(native, archived)
    result = []
    for sr, old, live in zip(native, archived, live_series, strict=True):
        if sr["id"] in marker_updates and old == live:
            sr = old
        else:
            sr = originrowgroups.archived_scatter_series(sr, old)
            sr = origingroupstyle.archived_column_brush(sr, old, live)
            sr = originfloating.archived_captions(sr, old, live)
        # Older imports had separate fill and boundary artists, both shown.
        # Accept only the missing link and its true default, never lost edits.
        if sr["kind"] == "band" and sr.get("style", {}).get("visible") is True:
            sr = _without_inherited(sr, old, live, "style", "visible", keep_empty=True)
        elif sr["kind"] == "line" and "visible" in sr.get("style_sources", {}):
            sr = _without_inherited(sr, old, live, "style_sources", "visible")
        sr = _without_inherited(sr, old, live, "pie", "labels", keep_empty=True)
        for prior in layout.get("previous_scale_layouts", {}).get(sr["id"], ()):
            current = chartmodel.series_color_scale(sr)
            if all(
                all(chartmodel.series_color_scale(s).get(k) == v for k, v in prior.items())
                for s in (old, live)
            ):
                changes.setdefault("source_scale_layouts", {})[sr["id"]] = {
                    k: current[k] for k in prior
                }
                # Some scales belong to a nested matrix or ring definition.
                sr = copy.deepcopy(sr)
                archived_scale = chartmodel.series_color_scale(sr)
                for key, value in prior.items():
                    if value is None:
                        archived_scale.pop(key, None)
                    else:
                        archived_scale[key] = value
                break

        # Earlier finite-only grids omitted the colour of missing cells.
        result.append(
            _without_inherited(sr, old, live, "image_spec", "missing_color", keep_empty=True)
        )
    return result


def _without_inherited(sr, old, live, group, key, *, keep_empty=False):
    if key not in sr.get(group, {}) or key in old.get(group, {}) or key in live.get(group, {}):
        return sr
    restored = dict(sr)
    remaining = {k: v for k, v in restored.pop(group).items() if k != key}
    if remaining or keep_empty:
        restored[group] = remaining
    return restored
