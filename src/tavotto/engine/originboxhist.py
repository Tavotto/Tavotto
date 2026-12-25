"""A marginal histogram and its percentile box share the plotted worksheet sample."""

import math
import struct

from . import boxstats, opju, originbox, originboxstorage, origintext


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
    check_bins,
    styled_labels,
    strict,
):
    if len(curves) != 1:
        raise opju.OriginFormatError("Unresolved placement of multiple marginal histograms")
    ((header, xkey, key, first, last),) = curves
    (record,) = locations
    if xkey is not None or not 0 < header[20] <= 100:
        raise opju.OriginFormatError("Unresolved marginal box width or sample")
    sample = use(key, first, last, skip_missing=True)
    values = data[sample]
    pen, result = originbox._results(raw, record[1], stop, 0x74)
    if result.whisker_rule() != ("min_max", 1.5) or not result.averaged_percentiles(values):
        raise opju.OriginFormatError("Unresolved marginal box statistics")
    result.check_profile_bins(values)
    p = 8
    for _ in range(4):
        _, p = originboxstorage.section(result.stats, p)
    bounds, _ = originboxstorage.section(result.stats, p)
    if len(bounds) != 104:
        raise opju.OriginFormatError("Missing marginal box results")
    q1, median, q3, lo, hi = boxstats.five_numbers(sorted(values))
    if not all(
        math.isclose(actual, expected, rel_tol=1e-12, abs_tol=1e-12)
        for actual, expected in zip(
            struct.unpack_from("<7d", bounds, 16), (q3, q3, q1, q1, median, hi, lo), strict=True
        )
    ):
        raise opju.OriginFormatError("Marginal box differs from the source observations")
    check_bins(result.histogram, values)
    low, high, step, bins = struct.unpack_from("<3dI", result.histogram)
    if not math.isclose(high - low, bins * step):
        raise opju.OriginFormatError("Unknown marginal histogram spacing")
    # In this side-by-side display the 0.8 category slot has two halves.
    # The native histogram spans 0.61..0.99 at group 1 across axis ranges.
    height = 0.38
    centre, baseline = 1.2, 0.8 - height / 2
    width = height * header[20] / 100
    seat = "plot1_position"
    if seat in data:
        raise opju.OriginFormatError("Ambiguous marginal box position")
    data[seat] = [centre]
    owner = "plot1"
    stroke = opju.uint16(header, 208) / 500
    ink = opju.color(header, 210)
    fill = opju.optional_color(header, 194)
    geometry = dict(orientation="horizontal", whiskers="min_max")
    add(
        owner,
        "region",
        seat,
        sample,
        dict(edgecolor=ink, facecolor=fill, linewidth=stroke),
        quartile_box=dict(part="body", width=width, **geometry),
    )
    for prop, off in (("edgecolor", 210), ("linewidth", 208)):
        remember(
            "series:" + owner,
            prop,
            record,
            off,
            "shared_color" if prop == "edgecolor" else "shared_points",
        )
    remember("series:" + owner, "facecolor", record, 194, "shared_optional_color")
    frame, _ = opju.plot_settings(raw, record[1], stop)
    for name in ("lower", "upper", "median"):
        sid = owner + "_" + name
        part = dict(part=name, **geometry)
        links = dict(linewidth=owner)
        style = {}
        if name == "median":
            part["width"] = width
            style["color"] = opju.color(pen, 228)
            remember("series:" + sid, "color", frame, 228, "shared_packet_color")
        else:
            links["color"] = owner
            remember("series:" + sid, "color", record, 210, "shared_color")
        add(sid, "line", seat, sample, style, quartile_box=part, style_sources=links)
        remember("series:" + sid, "linewidth", record, 208, "shared_points")
    histogram = "histogram"
    add(
        histogram,
        "bar",
        sample,
        sample,
        {},
        sample_histogram=dict(start=low, step=step, bins=bins, baseline=baseline, height=height),
        style_sources=dict(facecolor=owner, edgecolor=owner, linewidth=owner),
    )
    remember("series:" + histogram, "facecolor", record, 194, "shared_optional_color")
    remember("series:" + histogram, "edgecolor", record, 210, "shared_color")
    remember("series:" + histogram, "linewidth", record, 208, "shared_points")
    if layout is not None:
        result.fixed_bins = True
        layout.setdefault("box_histograms", []).append((sample, result))
        layout.setdefault("box_summaries", {})[result.frame] = (sample, None)
    fontsize = opju.uint16(header, 122) or origintext.INHERITED_SIZE_PT
    family = origintext.native_family(header, 118)
    if family is None:
        raise opju.OriginFormatError("Unresolved marginal box label font")
    ink = opju.color(header, 134)
    # 8 is bold and 32 the white backing that interrupts the guide behind a label.
    if strict and header[131] & ~40:
        raise opju.OriginFormatError("Unresolved marginal box label style")
    appearance = {"ha": "left", "fontfamily": family or origintext.INHERITED_FAMILY}
    if styled_labels and header[131] & 8:
        appearance["weight"] = "bold"
    if styled_labels and header[131] & 32:
        appearance.update(bbox_visible=True, bbox_pad=0)
    places = dict(decimal_places=2) if styled_labels else {}
    dx, dy = struct.unpack_from("<hh", header, 126)
    # The percentage offsets use a Windows text line, relative to the text's
    # left edge and a baseline inset from the statistic marker.
    line_height = fontsize * 1.14
    labels = []
    for number in (25, 75, 100, 0):
        sid = f"plot1_percentile_{number}"
        y = centre + width * (0.55 if number in (25, 75) else 0.05)
        labels.append(
            (
                dict(
                    id=sid,
                    node=sid,
                    x=line_height * dx / 100,
                    y=line_height * dy / 100 - fontsize * 0.356,
                    text="",
                    fontsize=fontsize,
                    color=ink,
                    # Origin 2027 prints these statistics to two places, zeros trimmed.
                    data_anchor=dict(axes="axis", sample=sample, percentile=number, y=y, **places),
                ),
                appearance,
            )
        )
    return labels
