"""Native notched boxes whose visible marks are derived from the measured worksheet."""

import math
import statistics
import struct

from . import boxstats, opju, originbox, originboxstorage, origingroupstyle
from .opju import OriginFormatError


def add_layer(
    raw,
    curves,
    locations,
    stop,
    data,
    use,
    add,
    remember,
    layout,
    *,
    cfg,
    cfg_span,
    diagnostics,
    mean_under_median=True,
):
    fills = origingroupstyle._sequential_slots(raw, curves, {(1,)}, group_flags=3, binned_fill=True)
    head = curves[0][0]
    width = 0.8 * head[20] / 100
    if not 0 < width <= 0.8 or head[23:25] != bytes((5, 0)):
        raise OriginFormatError("Unsupported notched box width or outlier symbol")
    border = opju.color(head, 210)
    stroke = opju.uint16(head, 208) / 500
    alpha = 1 - head[286] / 255
    # This template draws the mean as a circle. The layer owns its size and fill.
    mean = originbox.mean_style(cfg, symbol="o")
    # Origin 2027 writes the zero width of this template's symbol edge back as
    # "automatic" and still draws the same page.
    limit = locations[1][0] if len(locations) > 1 else stop
    first_box, _ = originbox._results(raw, locations[0][1], limit, 0x54)
    if mean and first_box[152] != 0x54 and mean.pop("edge_width_ratio", None) is not None:
        mean["markeredgewidth"] = 0.0
        opju.note_resaved_layout("notch mean symbol")
    if not mean or mean["markeredgecolor"] != "auto" or mean.get("markeredgewidth") != 0:
        # An unread symbol style leaves the boxes usable; the notice says what is missing.
        diagnostics.append("drawing_overlay")
        mean = None
    means = []
    for i, ((header, xcol, key, first, last), record) in enumerate(
        zip(curves, locations, strict=True), 1
    ):
        if xcol is not None or header[76] != 206 or header[6] & 48 != (32 if i == 1 else 16):
            raise OriginFormatError("Unsupported notched box group")
        source = use(key, first, last, skip_missing=True)
        sample = data[source]
        limit = locations[i][0] if i < len(locations) else stop
        prefix, result = originbox._results(raw, record[1], limit, 0x54)
        if result.whisker_rule() != ("notched_iqr", 1.5) or not result.averaged_percentiles(sample):
            raise OriginFormatError("Unresolved notched box calculation")
        p = 8
        for _ in range(4):
            _, p = originboxstorage.section(result.stats, p)
        bounds, _ = originboxstorage.section(result.stats, p)
        if len(bounds) != 104:
            raise OriginFormatError("Incomplete notched box limits")
        q1, median, q3, low, high = boxstats.five_numbers(sorted(sample), 1.5)
        bottom, top = boxstats.notch_limits(q1, median, q3, len(sample))
        if not all(
            math.isclose(v, w, rel_tol=1e-12, abs_tol=1e-12)
            for v, w in zip(
                struct.unpack_from("<7d", bounds, 16),
                (top, q3, bottom, q1, median, high, low),
                strict=True,
            )
        ):
            raise OriginFormatError("Notched box limits differ from their source observations")
        if i == 1:
            _, pen_at = originbox._packet(raw, record[1], limit)
            _, after_pen = originbox._packet(raw, pen_at, limit)
            pen_frame = (pen_at, after_pen - 1)
            if (
                any(prefix[j : j + 4] != opju.AUTO_COLOR for j in (209, 217, 225))
                or any(opju.uint16(prefix, j) for j in (213, 221))
                or not opju.is_missing(struct.unpack_from("<d", prefix, 233)[0])
            ):
                raise OriginFormatError("Unsupported notched whisker pens or cap length")
            median_pen = opju.uint16(prefix, 229) / 500
        sid = f"plot{i}"
        seat = sid + "_position"
        if seat in data:
            raise OriginFormatError("Ambiguous box position")
        data[seat] = [i]
        fill, slot = fills[i, "facecolor"]
        common = dict(edgecolor=border, linewidth=stroke, alpha=alpha)
        style = {"facecolor": fill, "alpha_steps": 255, **(common if i == 1 else {})}
        links = {} if i == 1 else {"style_sources": dict.fromkeys(common, "plot1")}
        add(
            sid,
            "region",
            seat,
            source,
            style,
            notched_box=dict(part="body", width=width, neck_fraction=0.25),
            **links,
        )
        leader = locations[0]
        owner = "series:" + sid
        remember(owner, "facecolor", record, (194, slot), "group_color")
        remember(owner, "edgecolor", leader, 210, "shared_color")
        remember(owner, "linewidth", leader, 208, "shared_points")
        remember(owner, "alpha", leader, 286, "shared_bar_opacity")
        for part in ("upper", "lower", "high_cap", "low_cap", "median"):
            name = sid + "_" + part
            spec = {"part": part}
            links = {"color": "plot1"}
            style = {}
            if part == "median":
                spec["width"] = width / 4
                if i == 1:
                    style["linewidth"] = median_pen
                else:
                    links["linewidth"] = "plot1_median"
                remember("series:" + name, "linewidth", pen_frame, 229, "shared_packet_points")
            else:
                links["linewidth"] = "plot1"
                if part.endswith("_cap"):
                    spec["width"] = width / 8
                remember("series:" + name, "linewidth", leader, 208, "shared_points")
            add(name, "line", seat, source, style, notched_box=spec, style_sources=links)
            remember("series:" + name, "color", leader, 210, "shared_color")
        name = sid + "_outliers"
        style = {"marker": "D", "markeredgewidth": 0}
        links = {"color": "plot1"}
        if i == 1:
            style["markersize"] = opju.uint16(head, 25) / 500
        else:
            links["markersize"] = "plot1_outliers"
        add(
            name,
            "scatter",
            seat,
            source,
            style,
            notched_box={"part": "outliers"},
            style_sources=links,
        )
        remember("series:" + name, "color", leader, 210, "shared_color")
        remember("series:" + name, "markersize", leader, 25, "shared_points")
        if mean and mean["visible"]:
            stored = originbox.mean_sample(source, i, result, sample).get("cache")
            if stored and not math.isclose(
                stored["value"], statistics.mean(sample), rel_tol=1e-12, abs_tol=1e-12
            ):
                diagnostics.append("box_layout")  # The mark follows the observations.
            means.append((i, sid + "_mean", sid + "_median", seat, source))
        if layout is not None:
            layout.setdefault("box_histograms", []).append((source, result))
            layout.setdefault("box_summaries", {})[result.frame] = (source, None)
    # After every box, so the marks already on the page keep their numbers.
    for i, name, median, seat, source in means:
        # Origin strokes an automatic zero-width symbol edge as a black hairline.
        style = {"marker": "o", "markeredgecolor": "#000000", "markeredgewidth": 0.48}
        links = {"color": "plot1"}
        if i == 1:
            style.update({k: mean[k] for k in ("markersize", "markerfacecolor")})
        else:
            links.update(dict.fromkeys(("markersize", "markerfacecolor"), "plot1_mean"))
        add(
            name,
            "scatter",
            seat,
            source,
            style,
            notched_box={"part": "mean"},
            style_sources=links,
            # 组合画面按来源槽位的次序叠放；Origin 2027 里中位线压在均值圆点之上。
            **({"behind": median} if mean_under_median else {}),
        )
        remember("series:" + name, "color", locations[0], 210, "shared_color")
        remember("series:" + name, "markersize", cfg_span, 108, "box_symbol")
        remember("series:" + name, "markerfacecolor", cfg_span, 276, "box_symbol")
