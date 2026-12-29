"""Read worksheet-backed density contours, interval summaries and binned observations."""

import math
import struct

from . import (
    boxstats,
    chartmodel,
    opju,
    originbox,
    originboxstorage,
    origingroupstyle,
    originrowgroups,
)


def add_layer(
    raw, curves, locations, stop, cfg, cfg_span, data, use, add, remember, layout, *, rain=False
):
    # Split violins share one fill. Each raincloud owns separate distribution
    # and observation inks in the project palette.
    slots, _ = origingroupstyle._group_slots_with_mode(
        raw, curves, ((18, 5, 4),) if rain else ((),), group_flags=5
    )
    head = curves[0][0]
    direction = 1 if cfg[65] == 0x20 else -1
    box_width = head[20] / 100
    if not 0 < box_width <= 1:
        raise opju.OriginFormatError("Unsupported split interval spacing")
    stroke = opju.uint16(head, 208) / 500
    size = opju.uint16(cfg, 108) / 500
    fill, edge, pen = (opju.color(head, off) for off in (222, 362, 210))
    mean_shape = "o"
    if rain:
        limit = locations[1][0] if len(locations) > 1 else stop
        mean_frame, packet = opju.plot_settings(raw, locations[0][1], limit)
        # The group leader's counted symbol settings own every mean shape.
        tag = bytes.fromhex("8a000000 75111111 0c000100")
        found = opju.component_symbols(packet, tag)
        if found is None:
            raise opju.OriginFormatError("Unresolved raincloud mean symbol")
        start, _, shift = found
        mean_offset = start + 121 + shift
        if mean_offset >= len(packet) or packet[mean_offset] not in range(1, 6):
            raise opju.OriginFormatError("Unsupported raincloud mean symbol")
        mean_shape = opju.MARKERS[packet[mean_offset]]
    width = 0.38 if rain else 0.4
    for number, ((header, x, key, first, last), record) in enumerate(
        zip(curves, locations, strict=True), 1
    ):
        if x is not None or header[76] != 206 or header[6] & 48 != (32 if number == 1 else 16):
            raise opju.OriginFormatError("Unsupported split violin group")
        end = locations[number][0] if number < len(locations) else stop
        _, result = originbox._results(raw, record[1], end, 0x76 if rain else 0x74)
        sample = use(key, first, last, skip_missing=True)
        observations = data[sample]
        sid = f"plot{number}"
        seat = sample + "_interval_seat"
        if seat in data:
            raise opju.OriginFormatError("Ambiguous violin interval position")
        # Each raincloud occupies two halves of the 0.8 category slot, with a
        # 0.02 gap between their baselines. The interval sits inside the cloud.
        baseline = number - 0.01 if rain else number
        data[seat] = [baseline + direction * width / 2 * (1 - box_width)]

        shape = dict(
            shape="half_violin",
            side="bottom" if rain else "right" if direction == 1 else "left",
            position=baseline,
            width=width,
        )
        body = dict(facecolor=fill, edgecolor=edge, linewidth=stroke) if number == 1 else {}
        inherited = dict.fromkeys(("edgecolor", "linewidth"), "plot1") if number > 1 else {}
        if rain:
            body["facecolor"], slot = slots[number, "facecolor"]
            remember("series:" + sid, "facecolor", record, (222, slot), "group_color")
        elif number > 1:
            inherited["facecolor"] = "plot1"
        add(
            sid,
            "region",
            sample,
            sample,
            body,
            region=shape,
            **({"style_sources": inherited} if inherited else {}),
        )
        for prop, off, encoding in (
            ("facecolor", 222, "shared_color"),
            ("edgecolor", 362, "shared_color"),
            ("linewidth", 208, "shared_points"),
        ):
            if not rain or prop != "facecolor":
                remember("series:" + sid, prop, locations[0], off, encoding)

        pos = 8
        for _ in range(5):
            bounds, pos = originboxstorage.section(result.stats, pos)
        quantiles = result.averaged_percentiles(observations)
        if (
            len(bounds) != 104
            or len(observations) < 2
            or result.whisker_rule() != ("mean_sd" if rain else "split_percentile_5_95", 1.5)
            or quantiles is False
        ):
            raise opju.OriginFormatError("Incomplete split violin statistics")

        # Viewer takes the interval and mean from the native results even
        # when the original author last saved with recalculation pending.
        mean = struct.unpack_from("<d", bounds, 24)[0]
        high, low = struct.unpack_from("<2d", bounds, 56)
        if low > high or any(not math.isfinite(v) or opju.is_missing(v) for v in (mean, low, high)):
            raise opju.OriginFormatError("Invalid stored violin range")
        parts = {}
        interval = "sd_interval" if rain else "percentile_interval"
        for part, saved in (("mean", [mean]), (interval, [low, high])):
            spec = {"part": part}
            if rain:
                spec["orientation"] = "horizontal"
            _, calculated = boxstats.box_coordinates(spec, number, observations, notched=False)
            if not all(
                math.isclose(a, b, rel_tol=1e-12, abs_tol=1e-12)
                for a, b in zip(calculated, saved, strict=True)
            ):
                spec["cache"] = dict(digest=chartmodel.digest_of(observations), values=saved)
            parts[part] = spec
        links = {"linewidth": "plot1"}
        if number > 1:
            links["color"] = "plot1_interval"
        add(
            sid + "_interval",
            "line",
            seat,
            sample,
            {} if number > 1 else dict(color=pen),
            quartile_box=parts[interval],
            style_sources=links,
        )
        marker = dict(markeredgewidth=0)
        links = {"color": "plot1_interval"}
        if number == 1 or not rain:
            marker["marker"] = mean_shape
        else:
            links["marker"] = "plot1_mean"
        if rain:
            remember(
                "series:" + sid + "_mean",
                "marker",
                mean_frame,
                mean_offset,
                "shared_packet_box_marker",
            )
        if number == 1:
            marker["markersize"] = size
        else:
            links["markersize"] = "plot1_mean"
        parts["mean"]["markers"] = originrowgroups.filled_markers()
        add(
            sid + "_mean",
            "scatter",
            seat,
            sample,
            marker,
            quartile_box=parts["mean"],
            style_sources=links,
        )
        remember("series:" + sid + "_mean", "markersize", cfg_span, 108, "box_symbol")
        for suffix in ("_interval", "_mean"):
            remember("series:" + sid + suffix, "color", locations[0], 210, "shared_color")
        remember("series:" + sid + "_interval", "linewidth", locations[0], 208, "shared_points")
        if rain:
            add_binned_points(
                number,
                head,
                cfg,
                locations[0],
                record,
                slots[number, "markeredgecolor"],
                result,
                sample,
                observations,
                width,
                number + 0.01,
                data,
                add,
                remember,
            )
        if layout is not None:
            if not rain:
                if quantiles is True:
                    result.check_profile_bins(observations, density=True)
                layout.setdefault("violin_samples", set()).add(sample)
            layout.setdefault("box_histograms", []).append((sample, result))
            layout.setdefault("box_summaries", {})[result.frame] = (sample, None)


def add_binned_points(
    number,
    head,
    cfg,
    leader,
    record,
    paint,
    result,
    sample,
    observations,
    width,
    position,
    data,
    add,
    remember,
    *,
    sample_positions=False,
):
    # Native dot coordinates use the cached bin counts and the worksheet
    # row order. An inconsistent cache can omit individual source rows.
    saved = result.check_profile_bins(observations, density=True, allow_saved=True)
    low, _, step = struct.unpack_from("<3d", result.histogram)
    configured_step, start = struct.unpack_from("<2d", cfg, 16)
    # The calculated bin table expands at either end after a cell edit.
    # Its centres still use the worksheet plot's original bin origin.
    if step != configured_step or not math.isfinite(start):
        raise opju.OriginFormatError("Unresolved raincloud bin spacing")
    if not sample_positions:
        originbox.require_manual_bins(cfg)
    displacement = (low - start) / step
    if not math.isfinite(displacement) or not math.isclose(
        displacement, round(displacement), abs_tol=1e-10
    ):
        raise opju.OriginFormatError("Raincloud histogram has a different bin origin")
    bins = dict(start=start, step=step, height=width)
    if sample_positions:
        bins["placement"] = "sample"
    if saved:
        bins["cache"] = dict(
            digest=chartmodel.digest_of(observations),
            peak=max(saved),
            occupied=[round(displacement) + i for i, count in enumerate(saved) if count],
        )
    rain_seat = sample + "_dots_seat"
    if rain_seat in data:
        raise opju.OriginFormatError("Ambiguous binned observation position")
    data[rain_seat] = [position]
    ink, slot = paint
    dots = dict(color=ink, markeredgewidth=0)
    if head[23] not in opju.MARKERS or head[24] != 0:
        raise opju.OriginFormatError("Unsupported raincloud observation symbol")
    if number == 1:
        dots.update(marker=opju.MARKERS[head[23]], markersize=opju.uint16(head, 25) / 500)
    owner = f"plot{number}_dots"
    add(
        owner,
        "scatter",
        rain_seat,
        sample,
        dots,
        quartile_box=dict(
            part="binned_points",
            orientation="horizontal",
            markers=originrowgroups.paired_markers(),
            binning=bins,
        ),
        **(
            {"style_sources": dict(marker="plot1_dots", markersize="plot1_dots")}
            if number > 1
            else {}
        ),
    )
    remember("series:" + owner, "color", record, (306, slot), "group_color")
    # 雨点的 "*" 画的是八线星号，写回同一个形状
    remember("series:" + owner, "marker", leader, 23, "shared_ray_marker")
    remember("series:" + owner, "markersize", leader, 25, "shared_points")
