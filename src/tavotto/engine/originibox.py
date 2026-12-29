"""I-shaped boxes with a worksheet sample and independently stored percentile marks."""

import math
import struct

from . import boxstats, chartmodel, opju, originbox, originboxstorage, origingroupstyle
from .opju import OriginFormatError


def archived_positions(model, previous):
    """Reproduce the redundant constant X vector owned by an older box capture."""
    old_series = {s["id"]: s for s in previous["series"] if "stored_box_summary" in s}
    if not old_series:
        return model
    series = model["series"].copy()
    columns = model["dataset"]["columns"].copy()
    changed = False
    for i, sr in enumerate(series):
        if "stored_box_summary" not in sr or not (old := old_series.get(sr["id"])):
            continue
        seat, key = sr["x"], old["x"]
        if key == seat or not seat.endswith("_centres_1"):
            continue
        n = len(previous["dataset"]["columns"].get(key, []))
        if not n or key != seat.removesuffix("1") + str(n):
            continue
        spec = sr["stored_box_summary"].copy()
        if key not in spec["positions"]:
            if key in columns:
                raise OriginFormatError("Ambiguous archived box position column")
            columns[key] = columns[seat] * n
            spec["positions"] = [*spec["positions"], key]
        series[i] = {**sr, "x": key, "stored_box_summary": spec}
        changed = True
    if not changed:
        return model
    data = {**model["dataset"], "columns": columns}
    return {**model, "series": series, "dataset": data, "data_digest": chartmodel.digest_of(data)}


def _saved_statistics(result):
    parts = []
    at = 8
    for _ in range(5):
        part, at = originboxstorage.section(result.stats, at)
        parts.append(part)
    description, _, values, levels, bounds = parts
    if (
        not originboxstorage.is_description(description)
        or len(bounds) < 72
        or len(values) != len(levels)
        or len(values) % 8
    ):
        raise OriginFormatError("Incomplete I-shaped box statistics")
    ranks = {
        p: v
        for (p,), (v,) in zip(
            struct.iter_unpack("<d", levels), struct.iter_unpack("<d", values), strict=True
        )
    }
    if len(ranks) * 8 != len(values) or not {1, 50, 99} <= ranks.keys():
        raise OriginFormatError("Missing or ambiguous I-shaped box percentiles")
    outer_high, high, outer_low, low, _, upper, lower = struct.unpack_from("<7d", bounds, 16)
    # Origin draws small intermediate verticals over its solid whisker spine.
    # This representation covers both endpoints of those verticals.
    if not lower <= outer_low <= low <= ranks[50] <= high <= outer_high <= upper:
        raise OriginFormatError("Unsupported I-shaped box range")
    return dict(
        whiskers=[lower, upper],
        quartiles=[low, ranks[50], high],
        extrema=list(struct.unpack_from("<2d", description, 8)),
        mean=[struct.unpack_from("<d", description, 32)[0]],
        percentiles=[ranks[1], ranks[99]],
    )


def add_layer(raw, curves, locations, stop, cfg, data, use, add, remember, layout, *, live_summary):
    if (
        len(cfg) < 360
        or cfg[352:356] != bytes.fromhex("1f 12 03 00")
        or cfg[272:280] != opju.AUTO_COLOR * 2
        or cfg[:11] != bytes.fromhex("07 07 01 09 09 03 03 03 03 03 01")
        or cfg[99:103] != bytes.fromhex("01000100")
    ):
        raise OriginFormatError("Unsupported I-shaped box percentile symbols")
    inks = origingroupstyle._sequential_slots(raw, curves, {(0, 5, 4)}, group_flags=3)
    has_stored_only = False
    head = curves[0][0]
    width = 0.8 * head[20] / 100
    if not 0 < width <= 0.8 or (head[23], head[24]) != (2, 1):
        raise OriginFormatError("Unsupported I-shaped box width or observation symbol")
    pen = opju.uint16(head, 208) / 500
    size = opju.uint16(head, 25) / 500
    alpha = 1 - head[313] / 255
    symbol_size = opju.uint16(cfg, 108) / 500
    _, settings_at = originbox._packet(raw, locations[0][1], stop)
    settings, following = originbox._packet(raw, settings_at, stop)
    cap_settings = opju.sparse(settings, 0, 246)
    cap = struct.unpack_from("<d", cap_settings, 233)[0] / 100
    if not 0 < cap <= 1 or cap_settings[217:221] != opju.AUTO_COLOR:
        raise OriginFormatError("Unsupported I-shaped box caps")
    cap_frame = (settings_at, following - 1)

    def column(name, vals):
        if name in data or not all(math.isfinite(v) and not opju.is_missing(v) for v in vals):
            raise OriginFormatError("Invalid I-shaped box column")
        data[name] = vals
        return name

    for i, ((header, xcol, key, first, last), record) in enumerate(
        zip(curves, locations, strict=True), 1
    ):
        if header[76] != 206 or xcol is not None or header[6] & 48 != (32 if i == 1 else 16):
            raise OriginFormatError("Unsupported I-shaped box grouping")
        y = use(key, first, last, skip_missing=True)
        limit = locations[i][0] if i < len(locations) else stop
        _, result = originbox._results(raw, record[1], limit, 0x54)
        if result.update_bins(data[y], data[y]):
            raise OriginFormatError("Unresolved native observation visibility")
        base = f"plot{i}"
        summary = {
            key: column(f"{base}_{key}", values)
            for key, values in _saved_statistics(result).items()
        }
        xs = {n: column(f"{base}_centres_{n}", [i] * n) for n in (1, 2, 3)}
        summary["positions"] = list(xs.values())
        if (
            live_summary
            and result.whisker_rule() == ("min_max", 1.5)
            and result.averaged_percentiles(data[y])
        ):
            calculated = {
                **summary,
                "calculation": {"quantiles": "averaged_inverted_cdf", "whiskers": "min_max"},
            }
            expected = boxstats.derived(calculated, data[y])
            if all(
                all(
                    math.isclose(a, b, rel_tol=1e-12, abs_tol=1e-12)
                    for a, b in zip(data[name], rows, strict=True)
                )
                for name, rows in expected.items()
            ):
                summary = calculated
        if "calculation" not in summary:
            has_stored_only = True
        colour, ink_slot = inks[i, "color"]
        border, edge_slot = inks[i, "markeredgecolor"]
        fill, fill_slot = inks[i, "markerfacecolor"]
        # The leader owns both pens; the active project palette owns each group's ink.
        add(
            base,
            "line",
            xs[3],
            summary["quartiles"],
            {"color": colour, **({"linewidth": pen} if i == 1 else {})},
            event_span=dict(axis="x", length=width),
            **({"style_sources": {"linewidth": "plot1"}} if i > 1 else {}),
        )
        linked_ink = {"color": base}
        add(
            base + "_stem",
            "line",
            xs[2],
            summary["whiskers"],
            # The spine has its own pen beside the caps'. Zero width means Origin draws none.
            {"linewidth": opju.uint16(cap_settings, 213) / 500} if i == 1 else {},
            style_sources=linked_ink if i == 1 else {**linked_ink, "linewidth": "plot1_stem"},
        )
        caps = base + "_caps"
        cap_links = linked_ink if i == 1 else {**linked_ink, "linewidth": "plot1_caps"}
        cap_style = {"linewidth": opju.uint16(cap_settings, 221) / 500} if i == 1 else {}
        add(
            caps,
            "line",
            xs[2],
            summary["whiskers"],
            cap_style,
            style_sources=cap_links,
            event_span=dict(axis="x", length=cap * width),
        )
        remember("series:" + caps, "linewidth", cap_frame, 221, "shared_packet_points")
        remember("series:" + base, "linewidth", locations[0], 208, "shared_points")
        remember("series:" + base + "_stem", "linewidth", cap_frame, 213, "shared_packet_points")
        marks = (
            ("ends", "extrema", "_", 1),
            ("tails", "percentiles", "x", 1.15),
            ("mean", "mean", "s", 1),
        )
        for suffix, field, marker, scale in marks:
            vals = summary[field]
            add(
                base + "_" + suffix,
                "scatter",
                xs[len(data[vals])],
                vals,
                dict(
                    marker=marker,
                    markersize=symbol_size * scale,
                    markerfacecolor="none",
                    alpha=alpha,
                    markeredgewidth=symbol_size * 0.08,
                ),
                style_sources=linked_ink,
            )
        for sid in (base, base + "_stem", caps, *(base + "_" + mark[0] for mark in marks)):
            remember("series:" + sid, "color", record, (210, ink_slot), "shared_group_color")
        dots = base + "_observations"
        add(
            dots,
            "scatter",
            xs[1],
            y,
            dict(
                marker="o",
                markersize=size * 1.10,
                markeredgewidth=size * 0.08,
                markerfacecolor=fill,
                markeredgecolor=border,
                alpha=alpha,
            ),
            stored_box_summary=summary,
        )
        for prop, offset, slot in (
            ("markeredgecolor", 306, edge_slot),
            ("markerfacecolor", 302, fill_slot),
        ):
            remember("series:" + dots, prop, record, (offset, slot), "group_color")
        if layout is not None:
            layout.setdefault("box_histograms", []).append((y, result))
            if "calculation" in summary:
                layout.setdefault("box_summaries", {})[result.frame] = (y, summary)
    return has_stored_only
