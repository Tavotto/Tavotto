"""Worksheet-backed boxes, raw observation stacks and sample-limited density profiles."""

import math
import struct

from . import (
    boxstats,
    chartmodel,
    opju,
    originbox,
    originboxstorage,
    origingroupstyle,
    originviolin,
)


def _components(q1, median, q3, low, high):
    return {"body": [q1, q3], "median": [median], "lower": [low, q1], "upper": [q3, high]}


def _stored_components(result):
    pos = 8
    for _ in range(5):
        bounds, pos = originboxstorage.section(result.stats, pos)
    if len(bounds) != 104:
        raise opju.OriginFormatError("Incomplete box limits")
    values = struct.unpack("<13d", bounds)
    q1, median, q3, low, high = (values[j] for j in (5, 6, 3, 8, 7))
    if (
        not all(math.isfinite(v) and not opju.is_missing(v) for v in (q1, median, q3, low, high))
        or not low <= q1 <= median <= q3 <= high
    ):
        raise opju.OriginFormatError("Invalid stored box ranges")
    return _components(q1, median, q3, low, high)


def add_layer(
    raw, curves, locations, stop, cfg, data, use, add, remember, layout, *, density, fill
):
    slots, _ = origingroupstyle._group_slots_with_mode(
        raw,
        curves,
        ((18, 12, 5, 4),) if density else ((0, 5, 4), (0, 1, 5, 4)),
        group_flags=5,
        group_fill=fill or not density,
    )
    head = curves[0][0]
    if not 0 < head[20] <= 100:
        raise opju.OriginFormatError("Unsupported horizontal distribution width")
    width = 0.38 * head[20] / 100
    leader = locations[0]
    for n, ((header, x, key, first, last), record) in enumerate(
        zip(curves, locations, strict=True), 1
    ):
        if x is not None or header[76] != 206 or header[6] & 48 != (32 if n == 1 else 16):
            raise opju.OriginFormatError("Unresolved horizontal distribution group")
        sample = use(key, first, last, skip_missing=True)
        observations = data[sample]
        end = locations[n][0] if n < len(locations) else stop
        _, result = originbox._results(raw, record[1], end, 0x74)
        if (
            len(observations) < 2
            or result.whisker_rule() != ("density_only" if density else "min_max", 1.5)
            or result.averaged_percentiles(observations) is False
        ):
            raise opju.OriginFormatError("Unresolved horizontal distribution statistics")
        if layout is not None:
            layout.setdefault("box_histograms", []).append((sample, result))
            layout.setdefault("box_summaries", {})[result.frame] = (sample, None)
        sid = f"plot{n}"
        stroke = opju.uint16(head, 21 if density else 208) / 500
        inherited = dict(style_sources={"linewidth": "plot1"}) if n > 1 else {}
        style = {} if n > 1 else dict(linewidth=stroke)
        if density:
            factor = struct.unpack_from("<d", cfg, 80)[0]
            height = 0.38 * struct.unpack_from("<d", cfg, 288)[0]
            if not all(math.isfinite(v) and v > 0 for v in (factor, height)):
                raise opju.OriginFormatError("Invalid density scale")
            # The automatic fill follows the group's line colour. Other fill
            # settings have no drawn example, so they are not guessed.
            # A filled density takes its group's fill increment. Other fill
            # settings have no drawn example, so they are not guessed.
            if fill and header[194:198] != b"\x17\0\0\0":
                raise opju.OriginFormatError("Unsupported density fill")
            ink, slot = slots[n, "linecolor"]
            face, face_slot = slots[n, "facecolor"] if fill else ("none", None)
            style.update(edgecolor=ink, facecolor=face)
            add(
                sid,
                "region",
                sample,
                sample,
                style,
                region=dict(
                    shape="half_violin",
                    side="bottom",
                    position=n - 0.01,
                    width=height,
                    sample_bandwidth_sd=factor,
                ),
                **inherited,
            )
            remember("series:" + sid, "edgecolor", record, (362, slot), "group_color")
            if fill:
                remember("series:" + sid, "facecolor", record, (222, face_slot), "group_color")
            remember("series:" + sid, "linewidth", leader, 21, "shared_points")
            continue
        # Pending recalculation leaves the drawn quartiles at their stored values.
        # The shared component cache expires on the next actual worksheet edit.
        native = _stored_components(result)
        derived = _components(*boxstats.five_numbers(sorted(observations)))
        seat = sample + "_box_seat"
        if seat in data:
            raise opju.OriginFormatError("Ambiguous horizontal box position")
        # The box is centred in the left half of a 0.8 category slot.
        data[seat] = [n - 0.2]
        ink, slot = slots[n, "color"]
        fill, fill_slot = slots[n, "facecolor"]
        style["edgecolor"] = ink
        if fill is None:
            style["face_tint"] = 65
        else:
            style["facecolor"] = fill
        for part in native:
            spec = dict(part=part, orientation="horizontal", whiskers="min_max")
            if part in ("body", "median"):
                spec["width"] = width
            if not all(
                math.isclose(v, w, rel_tol=1e-12, abs_tol=1e-12)
                for v, w in zip(derived[part], native[part], strict=True)
            ):
                spec["cache"] = dict(digest=chartmodel.digest_of(observations), values=native[part])
            name = sid if part == "body" else sid + "_" + part
            prop = "edgecolor" if part == "body" else "color"
            if part == "body":
                add(name, "region", seat, sample, style, quartile_box=spec, **inherited)
                remember("series:" + sid, "facecolor", record, (194, fill_slot), "group_color")
            else:
                add(
                    name,
                    "line",
                    seat,
                    sample,
                    {},
                    quartile_box=spec,
                    style_sources=dict(color=sid, linewidth="plot1"),
                )
            remember("series:" + name, prop, record, (210, slot), "shared_group_color")
            remember("series:" + name, "linewidth", leader, 208, "shared_points")
        height = 0.38 * struct.unpack_from("<d", cfg, 344)[0] / 100
        if not 0 < height <= 0.38:
            raise opju.OriginFormatError("Unsupported observation stack height")
        originviolin.add_binned_points(
            n,
            head,
            cfg,
            leader,
            record,
            slots[n, "markeredgecolor"],
            result,
            sample,
            observations,
            height,
            n - 0.075,
            data,
            add,
            remember,
            sample_positions=True,
        )
