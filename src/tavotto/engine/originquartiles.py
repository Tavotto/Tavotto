"""Grouped quartile boxes with component legend keys and distinct inner and outer outliers."""

import math
import re
import statistics
import struct

from . import boxstats, opju, originbox, originboxstorage, origingroupstyle, originrowgroups
from .opju import OriginFormatError

# Outline of a report box's hollow outlier, in points, as Origin 2027 draws it.
REPORT_OUTLIER_PEN = 0.5
OUTLIER_MARKERS = {**{code: opju.MARKERS[code] for code in range(1, 6)}, 0x12: "*"}

# A legend can refer to any of the plotted samples and can have a literal caption.
_COMPONENTS = {
    "B": ("", "R", "25%~75%"),
    "W": ("_upper", "W", "Range within 1.5IQR"),
    "MDL": ("_median", "MDL", "Median Line"),
    "M": ("_mean", "M", "Mean"),
    "O": ("_inner_outliers", "O", "Outliers"),
    "OE": ("_extreme_outliers", "OE", "Extreme Values"),
}


def legend_entry(row, count):
    match = re.fullmatch(r"\\l\((\d+),(\w+)\)\s*(.*)", row, re.I)
    if not match:
        return None
    number, component, text = match.groups()
    component = component.upper()
    if component not in _COMPONENTS or not 1 <= int(number) <= count:
        raise OriginFormatError("Unresolved box component legend entry")
    suffix, field, description = _COMPONENTS[component]
    if text == f'%({number},@V"Box_{field}")':
        displayed = description
    elif not text or any(token in text for token in ("\\", "%(")):
        raise OriginFormatError("Unresolved box component legend label")
    else:
        displayed = text
    return f"plot{int(number)}{suffix}", text, displayed


def verify_sample(result, values):
    if result.whisker_rule() != ("iqr", 1.5) or not result.averaged_percentiles(values):
        raise OriginFormatError("Unresolved grouped box statistics")
    description, pos = originboxstorage.section(result.stats, 8)
    for _ in range(4):
        bounds, pos = originboxstorage.section(result.stats, pos)
    q1, median, q3, low, high = boxstats.five_numbers(sorted(values), 1.5)
    if len(bounds) != 104 or not all(
        math.isclose(a, b, rel_tol=1e-12, abs_tol=1e-12)
        for a, b in zip(
            (
                *struct.unpack_from("<7d", bounds, 16),
                struct.unpack_from("<d", description, 32)[0],
            ),
            (q3, q3, q1, q1, median, high, low, statistics.mean(values)),
            strict=True,
        )
    ):
        raise OriginFormatError("Grouped box statistics differ from their source observations")


def group_body(
    i, source, data, colors, locations, width, stroke, add, remember, *, width_samples=None
):
    record = locations[i - 1]
    sid = f"plot{i}"
    seat = sid + "_position"
    if seat in data:
        raise OriginFormatError("Ambiguous grouped box position")
    data[seat] = [i]
    color, slot = colors[i, "color"]
    ink = dict(edgecolor=color)
    fill, fill_slot = colors[i, "facecolor"]
    if fill is None:
        ink["face_tint"] = 65
    else:
        ink["facecolor"] = fill
    same_width = {"style_sources": {"linewidth": "plot1"}} if i > 1 else {}
    if i == 1:
        ink["linewidth"] = stroke
    add(
        sid,
        "region",
        seat,
        source,
        ink,
        quartile_box=dict(
            part="body", width=width, **({"width_samples": width_samples} if width_samples else {})
        ),
        **same_width,
    )
    owner = "series:" + sid
    remember(owner, "edgecolor", record, (210, slot), "shared_group_color")
    remember(owner, "facecolor", record, (194, fill_slot), "group_color")
    remember(owner, "linewidth", locations[0], 208, "shared_points")
    return sid, seat, slot


def add_layer(
    raw,
    curves,
    locations,
    stop,
    cfg,
    cfg_span,
    data,
    use,
    add,
    remember,
    layout,
    *,
    report_outliers,
):
    # __BCO2 selects the label row (200 = sample size) and its scaling factor.
    proportional = cfg[329] == 200
    if cfg[329] not in (0, 200) or (
        proportional and not opju.is_missing(struct.unpack_from("<d", cfg, 336)[0])
    ):
        raise OriginFormatError("Unsupported box width parameter or scaling factor")
    pen_frame, pen = opju.plot_settings(raw, locations[0][1], stop)
    version = opju.plot_style_version(pen, 148)
    report_pens = version == 0x76 or (
        version == 0x7C and pen.count(opju.resaved_symbols(report=True)) == 1
    )
    if proportional and not report_pens:
        raise OriginFormatError("Unsupported proportional box settings")
    increments = ((1,), (1, 0), (0, 1)) if report_pens else ((0,), (0, 1))
    colors = origingroupstyle._sequential_slots(
        raw, curves, increments, group_flags=5, group_fill=True
    )
    leader = curves[0][0]
    width = 0.8 if proportional else 0.8 * leader[20] / 100
    stroke = opju.uint16(leader, 208) / 500
    mean = originbox.mean_style(cfg)
    if not 0 < width <= 0.8 or leader[286] or not mean or not mean["visible"]:
        raise OriginFormatError("Unsupported grouped quartile box appearance")
    # Each curve has its own settings copy. The active group's leader owns the pens.
    if len(pen) < 246:
        raise OriginFormatError("Truncated grouped box pens")
    prefix = pen[:246]
    cap = struct.unpack_from("<d", prefix, 233)[0] / 100
    if (
        not 0 < cap <= 1
        or not prefix[244] & 16
        or any(prefix[j : j + 4] != opju.AUTO_COLOR for j in (209, 217, 225))
        or any(opju.uint16(prefix, j) for j in (213, 221))
        or mean["markeredgecolor"] != "auto"
        or mean["markerfacecolor"] != "none"
    ):
        raise OriginFormatError("Unsupported grouped box pens")
    # The length-framed component-symbol record contains independent marker selectors.
    signature = bytes.fromhex(("e5000000" if report_pens else "8a000000") + " 75111111 0c000100")
    found = opju.component_symbols(pen, signature)
    if found is None:
        raise OriginFormatError("Unknown box outlier symbol settings")
    symbol, settings, _ = found
    settings = settings[:138]
    if report_pens:
        # A report box draws both kinds of outlier as hollow circles. Only that
        # stored choice has been checked against Origin.
        if (
            settings[56:84]
            != bytes.fromhex("0201b80b f7ffffff f7ffffff 00 02010300000000 f7ffffff f7ffffff")
            or leader[27]
            or prefix[229:233] != bytes.fromhex("0000ff00")
        ):
            raise OriginFormatError("Unsupported sample-size box component pens")
    elif (
        len(settings) != 138
        or settings[56] not in OUTLIER_MARKERS
        or settings[69] not in OUTLIER_MARKERS
        or settings[57:69] != bytes.fromhex("000000 f7ffffff f7ffffff 00")
        or settings[70:84] != bytes.fromhex("000300000000 f7ffffff f7ffffff")
        or leader[302:310] != opju.AUTO_COLOR * 2
    ):
        raise OriginFormatError("Unsupported box outlier shapes or colours")
    width_samples = (
        [use(key, first, last, skip_missing=True) for _, _, key, first, last in curves]
        if proportional
        else None
    )
    for i, ((header, xcol, key, first, last), record) in enumerate(
        zip(curves, locations, strict=True), 1
    ):
        if xcol is not None or header[76] != 206 or header[6] & 48 != (32 if i == 1 else 16):
            raise OriginFormatError("Unsupported grouped quartile box sample")
        source = width_samples[i - 1] if width_samples else use(key, first, last, skip_missing=True)
        limit = locations[i][0] if i < len(curves) else stop
        _, result = originbox._results(raw, record[1], limit, 0x76 if report_pens else 0x74)
        verify_sample(result, data[source])
        sid, seat, slot = group_body(
            i,
            source,
            data,
            colors,
            locations,
            width,
            stroke,
            add,
            remember,
            width_samples=width_samples,
        )
        owner = "series:" + sid
        for part in ("upper", "lower", "high_cap", "low_cap", "median"):
            spec = {"part": part}
            links = {"color": sid}
            style = {}
            if part.endswith("_cap"):
                spec["width"] = width * cap
            if part == "median":
                spec["width"] = width
                if report_pens:
                    links["linewidth"] = "plot1"
                elif i == 1:
                    style["linewidth"] = opju.uint16(prefix, 229) / 500
                else:
                    links["linewidth"] = "plot1_median"
                field = (
                    (locations[0], 208, "shared_points")
                    if report_pens
                    else (pen_frame, 229, "shared_packet_points")
                )
            else:
                links["linewidth"] = "plot1"
                field = locations[0], 208, "shared_points"
            if width_samples and "width" in spec:
                spec["width_samples"] = width_samples
            add(
                sid + "_" + part,
                "line",
                seat,
                source,
                style,
                quartile_box=spec,
                style_sources=links,
            )
            remember(owner + "_" + part, "linewidth", *field)
            remember(owner + "_" + part, "color", record, (210, slot), "shared_group_color")
        for part, selector in (("mean", None), ("inner_outliers", 56), ("extreme_outliers", 69)):
            if report_pens and selector is not None and not report_outliers:
                continue
            links = {"color": sid}
            style = {}
            spec = {"part": part}
            if selector is None:
                style.update(marker=mean["marker"], markerfacecolor="none")
                if "edge_width_ratio" in mean:
                    spec["edge_width_ratio"] = mean["edge_width_ratio"]
                else:
                    style["markeredgewidth"] = mean["markeredgewidth"]
                if i == 1:
                    style["markersize"] = mean["markersize"]
                else:
                    links["markersize"] = "plot1_mean"
                remember(owner + "_mean", "markersize", cfg_span, 108, "box_symbol")
            else:
                spec["markers"] = [
                    *originrowgroups.filled_markers(),
                    dict(shape="*", width=1.28, height=1.21, offset_y=0),
                ]
                style["markeredgewidth"] = REPORT_OUTLIER_PEN if report_pens else 0
                if report_pens:
                    style["markerfacecolor"] = "#FFFFFF"
                if i == 1:
                    style["marker"] = OUTLIER_MARKERS[settings[selector]]
                else:
                    links["marker"] = "plot1_" + part
                # One DataPlot size controls both kinds of outlier across all groups.
                if i == 1 and part == "inner_outliers":
                    style["markersize"] = opju.uint16(leader, 25) / 500
                else:
                    links["markersize"] = "plot1_inner_outliers"
                # A report box does not take its outlier size or shape from these
                # settings, so neither is written back there.
                if not report_pens:
                    remember(
                        owner + "_" + part,
                        "markersize",
                        locations[0],
                        25,
                        "shared_points",
                    )
                    remember(
                        owner + "_" + part,
                        "marker",
                        pen_frame,
                        symbol + selector,
                        "shared_packet_box_marker",
                    )
            add(
                sid + "_" + part,
                "scatter",
                seat,
                source,
                style,
                quartile_box=spec,
                style_sources=links,
            )
            remember(owner + "_" + part, "color", record, (210, slot), "shared_group_color")
        if layout is not None:
            layout.setdefault("box_histograms", []).append((source, result))
            layout.setdefault("box_summaries", {})[result.frame] = (source, None)


def add_horizontal(
    raw, curves, locations, stop, cfg, data, use, add, remember, layout, *, cfg_span
):
    """Read horizontal quartiles and their shared group pens, keeping every source sample."""
    leader, record = curves[0][0], locations[0]
    origingroupstyle._sequential_slots(raw, curves, ((),), group_flags=5)
    width = 0.8 * leader[20] / 100
    pen_frame, pen = opju.plot_settings(raw, record[1], stop)
    signature = bytes.fromhex("86000000 75111111 0b000100")
    found = opju.component_symbols(pen, signature)
    if not 0 < width <= 0.8 or found is None:
        raise OriginFormatError("Unsupported horizontal quartile settings")
    symbol, marks, shift = found
    marks = marks[:134]
    # The newer record also states a value the older one left empty.
    empty = (bytes.fromhex("010000000000"), *([bytes.fromhex("010300000000")] if shift else []))
    if len(marks) != 134 or marks[121] not in (1, 5):
        raise OriginFormatError("Unsupported horizontal mean symbol")
    # The plot packet owns the mean shape; the layer independently owns its size and fill.
    mean = originbox.mean_style(cfg, symbol=opju.MARKERS[marks[121]])
    if (
        not mean
        or not mean["visible"]
        or leader[23] not in range(1, 6)
        or leader[24]
        or leader[28]
        or leader[206]
        or leader[207]
        or leader[286]
        or leader[302:310] != opju.AUTO_COLOR * 2
        or marks[57:69] != bytes.fromhex("010000 f7ffffff f7ffffff 00")
        or marks[70:76] not in empty
        or marks[76:84] != bytes.fromhex("f7ffffff f7ffffff")
        or any(pen[j : j + 8] != bytes.fromhex("f7ffffff 0000ff00") for j in (209, 217, 225))
        or struct.unpack_from("<d", pen, 233)[0] != 0
        or pen[244] != 0x30
        or mean["markeredgecolor"] != "auto"
    ):
        raise OriginFormatError("Unsupported horizontal quartile pens")
    body = dict(
        facecolor=opju.color(leader, 194),
        edgecolor=opju.color(leader, 210),
        linewidth=opju.uint16(leader, 208) / 500,
    )
    for i, ((header, xcol, key, first, last), location) in enumerate(
        zip(curves, locations, strict=True), 1
    ):
        if xcol is not None or header[76] != 206 or header[6] & 48 != (32 if i == 1 else 16):
            raise OriginFormatError("Unsupported horizontal quartile sample")
        source = use(key, first, last, skip_missing=True)
        _, result = originbox._results(
            raw, location[1], locations[i][0] if i < len(curves) else stop, 0x70
        )
        verify_sample(result, data[source])
        sid = f"plot{i}"
        seat = sid + "_position"
        if seat in data:
            raise OriginFormatError("Ambiguous horizontal box position")
        data[seat] = [i]

        def component(part, kind, style, links, **geometry):
            name = sid if part == "body" else sid + "_" + part
            add(
                name,
                kind,
                seat,
                source,
                style,
                quartile_box=dict(part=part, orientation="horizontal", **geometry),
                **({"style_sources": links} if links else {}),
            )
            return "series:" + name

        owner = component(
            "body",
            "region",
            body if i == 1 else {},
            {} if i == 1 else dict.fromkeys(body, "plot1"),
            width=width,
        )
        for prop, offset in (("edgecolor", 210), ("facecolor", 194), ("linewidth", 208)):
            remember(
                owner,
                prop,
                record,
                offset,
                "shared_points" if prop == "linewidth" else "shared_color",
            )
        for part in ("lower", "upper", "median"):
            owner = component(
                part,
                "line",
                {},
                {"color": "plot1", "linewidth": "plot1"},
                **({"width": width} if part == "median" else {}),
            )
            remember(owner, "color", record, 210, "shared_color")
            remember(owner, "linewidth", record, 208, "shared_points")
        links = {"color": "plot1"}
        style = dict(
            marker=mean["marker"],
            markersize=mean["markersize"],
            markerfacecolor=mean["markerfacecolor"],
        )
        if i > 1:
            links.update(dict.fromkeys(style, "plot1_mean"))
            style = {}
        relative_edge = {}
        if "edge_width_ratio" in mean:
            relative_edge["edge_width_ratio"] = mean["edge_width_ratio"]
        else:
            style["markeredgewidth"] = mean["markeredgewidth"]
        owner = component("mean", "scatter", style, links, **relative_edge)
        remember(owner, "color", record, 210, "shared_color")
        remember(owner, "markersize", cfg_span, 108, "box_symbol")
        remember(owner, "markerfacecolor", cfg_span, 276, "box_symbol")
        remember(owner, "marker", pen_frame, symbol + 121 + shift, "shared_packet_box_marker")
        for part in ("inner_outliers", "extreme_outliers"):
            primary = i == 1 and part == "inner_outliers"
            style = dict(markeredgewidth=0)
            links = {"color": "plot1"}
            if primary:
                style.update(
                    marker=opju.MARKERS[leader[23]], markersize=opju.uint16(leader, 25) / 500
                )
            else:
                links.update(dict.fromkeys(("marker", "markersize"), "plot1_inner_outliers"))
            owner = component(
                part, "scatter", style, links, markers=originrowgroups.filled_markers()
            )
            remember(owner, "color", record, 210, "shared_color")
            remember(owner, "marker", record, 23, "shared_marker")
            remember(owner, "markersize", record, 25, "shared_points")
        if layout is not None:
            layout.setdefault("box_histograms", []).append((source, result))
            layout.setdefault("box_summaries", {})[result.frame] = (source, None)
    return {"ordinal_count": len(curves), "include_min": False, "unlabelled_step": 1.0}
