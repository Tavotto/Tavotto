"""Grouped quartile boxes with a single worksheet-driven mean connector."""

import struct

from . import opju, originbox, origingroupstyle, originquartiles
from .opju import OriginFormatError

_RESAVED_GAPS = bytes.fromhex("9a9999999999993f") * 2


def add_layer(
    raw, curves, locations, stop, cfg, cfg_span, data, use, add, remember, layout, linestyles
):
    colors = origingroupstyle._sequential_slots(
        raw, curves, ((0,), (0, 1)), group_flags=5, group_fill=True
    )
    leader = curves[0][0]
    width = opju.uint16(leader, opju.COLUMN_HALF_WIDTH) / opju.COLUMN_SPAN_STEPS
    if (
        not 0 < width <= 1
        or leader[23:25] != b"\x02\x01"
        or leader[200:202] != bytes(2)
        or leader[206]
        or leader[286]
    ):
        raise OriginFormatError("Unsupported connected box geometry")
    _, pen_at = originbox._packet(raw, locations[0][1], stop)
    settings, after = originbox._packet(raw, pen_at, stop)
    pen_frame = (pen_at, after - 1)
    pen = opju.sparse(settings, 0, 950)
    shift = 0
    if opju.plot_style_version(pen, 148) == 0x7C:
        # Origin 2027 adds two doubles before the pens read at the end.
        pen = opju.sparse(settings, 0, 950 + len(_RESAVED_GAPS))
        if pen[769:785] == _RESAVED_GAPS:
            del pen[769:785]
            shift = len(_RESAVED_GAPS)
            opju.note_resaved_layout("connected box pens")
    # Version 14 is what Origin 2027 writes; the pen code keeps its place.
    records = [bytes.fromhex("75111111" + v + "0100") for v in ("0c00", "0e00")]
    if pen[929:937] not in records or pen[947] >= len(linestyles):
        raise OriginFormatError("Unresolved box connector pen")
    if pen[929:937] == records[1]:
        opju.note_resaved_layout("connected box pens")
    cap_fraction = struct.unpack_from("<d", pen, 233)[0] / 100
    if (
        not 0 < cap_fraction <= 1
        or pen[244] & 16
        or any(pen[j : j + 4] != opju.AUTO_COLOR for j in (209, 217))
        or leader[302:306] != bytes.fromhex("fcffffff")
    ):
        raise OriginFormatError("Unknown connected box marks or whisker style")
    outlier_size = opju.uint16(leader, 25) / 500
    outlier_ink = (
        "#000000" if leader[306:310] == bytes.fromhex("65000800") else opju.color(leader, 306)
    )
    samples = []
    for i, ((header, xcol, key, first, last), record) in enumerate(
        zip(curves, locations, strict=True), 1
    ):
        if header[6] & 48 != (32 if i == 1 else 16) or xcol is not None or header[76] != 206:
            raise OriginFormatError("Unsupported connected box grouping")
        limit = locations[i][0] if i < len(curves) else stop
        _, result = originbox._results(raw, record[1], limit, 0x74)
        source = use(key, first, last, skip_missing=True)
        values = data[source]
        originquartiles.verify_sample(result, values)
        samples.append(source)
        sid, seat, slot = originquartiles.group_body(
            i, source, data, colors, locations, width, opju.uint16(leader, 208) / 500, add, remember
        )
        for part in ("lower", "upper", "low_cap", "high_cap"):
            is_cap = part.endswith("_cap")
            offset = 221 if is_cap else 213
            basic = "plot1_low_cap" if is_cap else "plot1_lower"
            name = sid + "_" + part
            links = {"color": sid}
            style = {}
            if name == basic:
                style["linewidth"] = opju.uint16(pen, offset) / 500
            else:
                links["linewidth"] = basic
            spec = {"part": part}
            if is_cap:
                spec["width"] = width * cap_fraction
            add(name, "line", seat, source, style, quartile_box=spec, style_sources=links)
            remember("series:" + name, "color", record, (210, slot), "shared_group_color")
            remember("series:" + name, "linewidth", pen_frame, offset, "shared_packet_points")
        # Origin sizes the hollow circle including its stroke; matplotlib sizes its centreline.
        outline = dict(markeredgecolor=outlier_ink) if i == 1 else {}
        add(
            sid + "_outliers",
            "scatter",
            seat,
            source,
            dict(
                marker="o",
                markersize=outlier_size * 0.70,
                markeredgewidth=outlier_size * 0.30,
                markerfacecolor="none",
                **outline,
            ),
            quartile_box={"part": "outliers"},
            **({"style_sources": {"markeredgecolor": "plot1_outliers"}} if i > 1 else {}),
        )
        remember(
            "series:" + sid + "_outliers", "markeredgecolor", locations[0], 306, "shared_color"
        )
        if layout is not None:
            layout.setdefault("box_histograms", []).append((source, result))
            layout.setdefault("box_summaries", {})[result.frame] = (source, None)

    x = "mean_positions"
    if x in data:
        raise OriginFormatError("Ambiguous sample mean positions")
    data[x] = list(range(1, len(samples) + 1))
    add(
        "means",
        "line",
        x,
        samples[0],
        dict(
            color=opju.color(pen, 941),
            linewidth=opju.uint16(pen, 945) / 500,
            linestyle=linestyles[pen[947]],
            marker="o",
            markersize=opju.uint16(cfg, 108) / 500,
            markeredgewidth=0,
            markerfacecolor=opju.color(cfg, 272),
        ),
        # The native gap radius is about 78% of the requested symbol size in page points.
        sample_means=dict(columns=samples, marker_gap=0.78),
    )
    for prop, offset, encoding in (
        ("color", 941, "packet_color"),
        ("linewidth", 945, "packet_points"),
        ("linestyle", 947, "packet_linestyle"),
    ):
        remember("series:means", prop, pen_frame, offset + shift, encoding)
    remember("series:means", "markersize", cfg_span, 108, "box_symbol")
    remember("series:means", "markerfacecolor", cfg_span, 272, "box_symbol")
