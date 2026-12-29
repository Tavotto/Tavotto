"""Worksheet-backed, peak-normalized normal curves in a native histogram group."""

import math
import statistics
import struct

from . import opju, originbox, originboxstorage, origingroupstyle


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
    opacity_steps,
    linestyles,
    *,
    check_bins,
):
    if any(r[76] != 219 or x is not None for r, x, *_ in curves):
        raise opju.OriginFormatError("Unsupported mixed histogram group")
    if not origingroupstyle.sequential_group(curves):
        raise opju.OriginFormatError("Unresolved histogram group membership")
    colors = origingroupstyle._sequential_slots(raw, curves, ((18,),), group_flags=3)
    head = curves[0][0]
    if head[18] >= len(linestyles):
        raise opju.OriginFormatError("Unsupported normal curve pen style")
    stroke = dict(
        color=opju.color(head, 362),
        linewidth=opju.uint16(head, 21) / 500,
        linestyle=linestyles[head[18]],
    )
    for i, ((_, _, key, first, last), record) in enumerate(zip(curves, locations, strict=True)):
        limit = locations[i + 1][0] if i + 1 < len(locations) else stop
        _, settings = opju.plot_settings(raw, record[1], limit)
        symbols = 653
        if settings[symbols : symbols + 12] != bytes.fromhex("75111111 09000100 54000000"):
            # Origin 2027 writes version 14, further into the settings.
            resaved = bytes.fromhex("75111111 0e000100 6c000000")
            symbols = settings.find(resaved) if settings.count(resaved) == 1 else len(settings)
            opju.note_resaved_layout("component symbols")
        if settings[symbols + 44 : symbols + 60] != bytes.fromhex(
            "3c300000 00030000 0000803f 02010000"
        ):
            raise opju.OriginFormatError("Unsupported histogram distribution settings")
        _, result = originbox._results(raw, record[1], limit, 0x54)
        sample = use(key, first, last, skip_missing=True)
        values = data[sample]
        desc, _ = originboxstorage.section(result.stats, 8)
        if result.whisker_rule() != ("percentile_5_95", 1.5) or not result.averaged_percentiles(
            values
        ):
            raise opju.OriginFormatError("Stored distribution differs from worksheet observations")
        mean, sd = struct.unpack_from("<2d", desc, 32)
        if not sd > 0 or not all(
            math.isclose(a, b, rel_tol=1e-10, abs_tol=1e-12)
            for a, b in ((statistics.mean(values), mean), (statistics.stdev(values), sd))
        ):
            raise opju.OriginFormatError("Stored normal curve differs from worksheet observations")
        result.check_profile_bins(values, density=True)
        check_bins(result.histogram, values)
        low, _, step, _ = struct.unpack_from("<3dI", result.histogram)
        # Density depends on the bin grid, even after the native cache grows at either end.
        spec = dict(start=low % step, step=step)
        sid = f"plot{i + 1}"
        color, slot = colors[i + 1, "facecolor"]
        style = dict(facecolor=color, edgecolor="none", linewidth=0, alpha_steps=opacity_steps)
        links = {}
        if i:
            links = dict(style_sources=dict(alpha="plot1"))
        else:
            style["alpha"] = (opacity_steps - head[229]) / opacity_steps
        add(sid, "band", sample, sample, style, histogram_normal=spec, **links)
        remember("series:" + sid, "facecolor", record, (222, slot), "group_color")
        remember("series:" + sid, "alpha", locations[0], 229, "shared_opacity")
        pen = sid + "_curve"
        links = dict(style_sources=dict.fromkeys(stroke, "plot1_curve")) if i else {}
        add(pen, "line", sample, sample, {} if i else stroke, histogram_normal=spec, **links)
        remember("series:" + pen, "linestyle", locations[0], 18, "shared_linestyle")
        remember("series:" + pen, "color", locations[0], 362, "shared_color")
        remember("series:" + pen, "linewidth", locations[0], 21, "shared_points")
        if layout is not None:
            result.fixed_bins = True
            layout.setdefault("box_histograms", []).append((sample, result))
            layout.setdefault("box_summaries", {})[result.frame] = (sample, None)
