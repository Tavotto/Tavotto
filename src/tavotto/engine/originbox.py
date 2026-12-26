"""Read stored box statistics alongside the observations actually displayed by Origin."""

import math
import random
import statistics
import struct
from functools import partial

from . import boxstats, chartmodel, opju, originboxstorage
from .opju import OriginFormatError


def _packet(raw, start, stop):
    length, body = opju.varint(raw, start)
    end = body + length
    if not length or end >= stop or raw[end] != 10:
        raise OriginFormatError("Invalid box plot extension")
    return memoryview(raw)[body:end], end + 1


def is_profile_layer(config):
    return (
        config is not None
        and len(config) >= 356
        and config[:16] == bytes.fromhex("07070109090303030303011202060200")
        and config[64:68] == bytes.fromhex("02284000")
        # 1b is 1f without the mean; Origin 2027 draws it like 00.
        and config[352:356]
        in (bytes.fromhex("1f120300"), bytes.fromhex("1b120300"), bytes.fromhex("00120300"))
    )


def is_horizontal_quartile_layer(cfg):
    return (
        cfg is not None
        and len(cfg) >= 360
        and cfg[:2] == bytes.fromhex("07 07")
        and cfg[2] in (1, 5)
        and cfg[3:16] == bytes.fromhex("09 09 03 03 01 03 03 01 12 02 06 02 00")
        and cfg[64:68] == bytes.fromhex("42 00 60 00")
        and cfg[352:356] == bytes.fromhex("04 12 03 00")
    )


def is_marginal_histogram(cfg):
    return (
        cfg is not None
        and len(cfg) >= 384
        and cfg[:16] == bytes.fromhex("07 07 01 09 09 03 03 03 03 03 01 12 02 07 02 00")
        and cfg[64:68] == bytes.fromhex("36 26 61 00")
        and cfg[352:356] == bytes.fromhex("00 12 03 00")
    )


def distribution_mode(cfg):
    if cfg is None or len(cfg) < 356 or cfg[352:356] != bytes.fromhex("00120300"):
        return None
    return {
        (bytes.fromhex("07070209090303000303011202070200"), bytes.fromhex("26304800")): "box",
        (bytes.fromhex("07070209090303000303011202000200"), bytes.fromhex("22304810")): "density",
    }.get((bytes(cfg[:16]), bytes(cfg[64:68])))


def is_violin(config, *, rain=False):
    return (
        config is not None
        and len(config) >= 360
        and config[:16]
        == bytes.fromhex(
            "07070209090303000303011202040200" if rain else "07070209090303000303011202020200"
        )
        and (not rain or config[65] == 0x30)
        # A raincloud with hand-set bins carries one more bit (see manual_bins).
        and (
            config[64:68] in (bytes.fromhex("23204810"), bytes.fromhex("23304810"))
            or (rain and config[64:68] == bytes.fromhex("23304910"))
        )
        and config[352:356] == bytes.fromhex("04120300")
    )


def _layer_configs(raw, headers, stop, spans=None):
    modes = []
    for hdr, _, end in headers(77):
        if hdr[:3] != b"\0\0\x23" or hdr[70:77] != b"__BCO2\0":
            continue
        if raw[end : end + 2] != b"\0\x80":
            raise OriginFormatError("Invalid box layer settings")
        length, pos = opju.varint(raw, end + 2)
        begin = pos + length
        cfg = opju.lz4_object(raw, begin, stop, limit=8192)
        if spans is not None:
            _, p = opju.varint(raw, begin + 1)
            packed, p = opju.varint(raw, p)
            spans.append((begin, p + packed))
        # Box + Data Overlap uses ordinary vertical boxes with raw points and
        # both whiskers. Side histograms and box-only layers have different modes.
        modes.append(cfg)
    return modes


def manual_bins(config):
    """Whether Origin draws the saved bins. Otherwise it bins the data again.

    Origin 2027 recomputes automatic bins when it opens a project, with a rule
    that the file does not record. Setting the bin size, even to the saved value,
    sets the low bit of byte 66 of the layer configuration and nothing else.
    """
    return len(config) > 66 and bool(config[66] & 1)


def require_manual_bins(config):
    if not manual_bins(config):
        raise OriginFormatError(
            "Automatic histogram bins are not supported", code="origin_automatic_bins"
        )


def bin_check(raw, headers, stop, *, bars=True):
    """A check of a histogram's cached intervals against its saved bin settings.

    Origin keeps the result cache when the bin size or range changes, so a graph
    can show other bins than its cache holds. The layer's configuration has the
    settings in use: bin size, then end and begin, at bytes 16, 32 and 40.
    Bars also need saved bins: a fitted curve alone looks the same either way.
    """

    def check(histogram, values):
        configs = [c for c in _layer_configs(raw, headers, stop) if c is not None]
        if len(configs) != 1 or len(configs[0]) < 48 or len(histogram) != 40:
            raise OriginFormatError("Unresolved histogram bin settings")
        step, _, end, begin = struct.unpack_from("<4d", configs[0], 16)
        if not all(map(math.isfinite, (step, end, begin))) or step <= 0 or end <= begin:
            raise OriginFormatError("Unresolved histogram bin settings")
        low, high, cached = struct.unpack_from("<3d", histogram)
        close = partial(math.isclose, rel_tol=1e-12, abs_tol=step * 1e-9)
        if not (close(low, begin) and close(high, end) and close(cached, step)):
            raise OriginFormatError("Stored histogram bins differ from the graph settings")
        if bars:
            require_manual_bins(configs[0])
        count = round((end - begin) / step)
        # Origin 2027 draws no bar for an observation outside the saved range.
        if any(
            not 0 <= boxstats.bin_index(v, begin, step) < count for v in values if math.isfinite(v)
        ):
            raise OriginFormatError("Histogram data fall outside the graph's bin range")

    return check


def check_layer(raw, headers, stop, *, horizontal=False, spans=None):
    modes = _layer_configs(raw, headers, stop, spans)
    if len(modes) != 1:
        raise OriginFormatError("Unsupported box layer drawing mode")
    config = modes[0]
    return config, _layer_kind(config, horizontal)


def _layer_kind(config, horizontal):
    """Choose one renderer using the stored flags, before interpreting any sample."""
    if horizontal:
        if is_horizontal_quartile_layer(config):
            return "horizontal_quartiles"
        if is_marginal_histogram(config):
            return "marginal_histogram"
        if mode := distribution_mode(config):
            return mode
        if is_violin(config, rain=True):
            return "raincloud"
    else:
        if is_profile_layer(config):
            return "profiles"
        if is_violin(config):
            return "violin"
        if len(config) >= 360 and config[352:356] == bytes.fromhex("04 12 03 00"):
            group = (config[:16], config[64:68])
            for mode, flags, brush in (
                ("quartiles", "07 07 01 09 09 03 03 01 03 03 01 12 02 06 02 00", "42 00 60 00"),
                ("notched", "07 07 02 09 09 03 03 01 03 03 01 12 02 06 02 00", "42 00 60 00"),
                (
                    "connected_mean",
                    "07 07 02 09 09 03 03 00 03 03 01 12 02 06 02 00",
                    "42 00 61 00",
                ),
            ):
                if group == (bytes.fromhex(flags), bytes.fromhex(brush)):
                    return mode
    if config[64:68] == bytes.fromhex("06 20 40 00"):
        if horizontal and config[11:16] == bytes.fromhex("12 02 00 05 00"):
            return "horizontal"
        if not horizontal:
            if config[11:16] == bytes.fromhex("12 02 06 02 00"):
                return "vertical"
            if config[11:16] == bytes.fromhex("12 02 07 02 00"):
                return "i_shape"
    raise OriginFormatError("Unsupported box layer drawing mode")


def mean_sample(source, index, results, values):
    description, _ = originboxstorage.section(results.stats, 8)
    if len(description) != 72:
        raise OriginFormatError("Incomplete box mean")
    stored = struct.unpack_from("<d", description, 32)[0]
    if not math.isfinite(stored) or opju.is_missing(stored):
        raise OriginFormatError("Invalid box mean")
    sample = dict(column=source, x=index, edge_series=f"plot{index}")
    # Origin draws the stored result even when a worksheet has changed since
    # the last calculation. Keep it until the user edits this particular column.
    if stored != statistics.mean(values):
        sample["cache"] = {"digest": chartmodel.digest_of(values), "value": stored}
    return sample


def mean_style(cfg, *, symbol=None):
    # In this box template bit two enables the mean. The other bits enable
    # unrelated percentile marks. Keep their settings untouched on write.
    if (
        len(cfg) < 360
        or (symbol is None and cfg[2] != 1)
        or cfg[352] not in (0, 4)
        or cfg[353:356] != bytes.fromhex("12 03 00")
        or not opju.uint16(cfg, 108)
    ):
        return None
    edge, fill = cfg[272:276], cfg[276:280]
    width = struct.unpack_from("<i", cfg, 332)[0]
    if width < -1:
        return None
    shown = bool(cfg[352] & 4)

    def ink(at):
        try:
            return opju.color(cfg, at)
        except OriginFormatError:
            if not shown:
                raise
            opju.note_unread("box_layout")
            return "auto"

    try:
        return dict(
            marker=symbol or "s",
            **({"edge_width_ratio": 0.08} if width == -1 else {"markeredgewidth": width / 500}),
            visible=shown,
            markersize=opju.uint16(cfg, 108) / 500,
            markeredgecolor="auto" if edge == opju.AUTO_COLOR else ink(272),
            markerfacecolor="none" if fill == bytes.fromhex("fcffffff") else ink(276),
        )
    except OriginFormatError:
        # A hidden mean symbol may keep another colour mode; nothing draws it.
        return None


def _results(raw, start, stop, version):
    system, at = _packet(raw, start, stop)
    if system[:8] != b"\x01\x0bSYSTEM":
        raise OriginFormatError("Missing box plot storage")
    settings, at = _packet(raw, at, stop)
    prefix = opju.sparse(settings, 0, 246)
    # 10.4 re-saves version 0x74 as 0x7C; the fields read here keep their places.
    saved = (version, 0x7C) if version == 0x74 else (version,)
    if prefix[148:156] not in [
        bytes.fromhex("51111111") + v.to_bytes(2, "little") + b"\x01\x00" for v in saved
    ]:
        raise OriginFormatError("Unknown box settings")
    if prefix[152] != version:
        opju.note_resaved_layout("box settings")
    block, following = _packet(raw, at, stop)
    return prefix, originboxstorage.Results.read(block, at, following - 1)


def _stats(raw, start, stop):
    prefix, results = _results(raw, start, stop, 0x72)
    cap_percent = struct.unpack_from("<d", prefix, 233)[0]
    if not 0 <= cap_percent <= 100:
        raise OriginFormatError("Invalid box whisker cap width")
    stats = results.stats
    section = originboxstorage.section
    _, pos = section(stats, 8)  # descriptive statistics
    _, pos = section(stats, pos)  # bin counts
    values, pos = section(stats, pos)
    percentiles, pos = section(stats, pos)
    bounds, _ = section(stats, pos)
    if len(percentiles) != len(values) or len(values) % 8 or len(bounds) < 72:
        raise OriginFormatError("Incomplete box percentiles or ranges")
    medians = [
        struct.unpack_from("<d", values, i)[0]
        for i in range(0, len(values), 8)
        if struct.unpack_from("<d", percentiles, i)[0] == 50
    ]
    if len(medians) != 1:
        raise OriginFormatError("Unresolved box median")
    # The Viewer draws the median from the percentile table. The box edges and
    # whiskers use the active ranges, even if worksheet values have since changed.
    high, low, upper, lower = (struct.unpack_from("<d", bounds, i)[0] for i in (24, 40, 56, 64))
    if not all(map(math.isfinite, (low, high, upper, lower, *medians))) or not (
        lower <= low <= medians[0] <= high <= upper
    ):
        raise OriginFormatError("Unsupported box ranges")
    return low, medians[0], high, lower, upper, cap_percent, bool(prefix[244] & 16), results


def add_box(raw, record, stop, header, index, source_y, data, add, remember, live_summary):
    if (
        opju.uint16(header, 35)
        or header[38] not in (0x60, 0x70)
        or header[23] not in opju.MARKERS
        or header[24] != 0
        or header[206]
        or header[207]
        or header[156]
        or header[286]
    ):
        raise OriginFormatError("Unsupported box plot configuration")
    low, median, high, lower, upper, cap_percent, show_median, results = _stats(
        raw, record[1], stop
    )
    sid = f"plot{index}"

    def column(suffix, values):
        key = f"{sid}_{suffix}"
        if key in data:
            raise OriginFormatError("Ambiguous box column")
        data[key] = values
        return key

    # Width in an ordinary, equally spaced Box + Data Overlap template. Other
    # spacing modes need their layer settings before absolute X is known.
    width = header[20] / 160
    if not 0 < width <= 1:
        raise OriginFormatError("Unsupported box width")
    side = column("sides", [index - width / 2, index + width / 2])
    border = opju.color(header, 210)
    stroke = opju.uint16(header, 208) / 500
    add(
        sid,
        "band",
        side,
        column("q3", [high, high]),
        dict(facecolor=opju.color(header, 194), edgecolor=border, linewidth=stroke),
        y2=column("q1", [low, low]),
    )
    remember("series:" + sid, "facecolor", record, 194, "color")
    remember("series:" + sid, "edgecolor", record, 210, "color")
    cap = width * cap_percent / 200
    whisker_x = column("whisker_x", [index, index, index - cap, index + cap])
    for label, edge, tip in (("lower", low, lower), ("upper", high, upper)):
        add(
            sid + "_" + label,
            "line",
            whisker_x,
            column(label, [edge, tip, tip, tip]),
            dict(color=border, linewidth=stroke),
        )
        remember("series:" + sid + "_" + label, "color", record, 210, "color")
    # Only Y is a measurement. This template generates horizontal jitter when
    # it draws. Keep our display offsets repeatable across edits and reopens.
    rng = random.Random(index)
    raw_x = column(
        "display_x", [round(index + rng.gauss(0, width / 12), 9) for _ in data[source_y]]
    )
    dots = sid + "_observations"
    marker = opju.MARKERS[header[23]]
    point_style = dict(
        color=opju.color(header, 306), marker=marker, markersize=opju.uint16(header, 25) / 500
    )
    if marker not in ("+", "x"):  # Plus and cross are made entirely of strokes.
        point_style["markeredgewidth"] = 0
    summary = None
    if live_summary and (factor := results.whisker_iqr()) is not None:
        names = ["q1", "q3", "lower", "upper"] + (["median"] if show_median else [])
        summary = {name: f"{sid}_{name}" for name in names} | {
            "whisker_iqr": factor,
            "quantile_method": "averaged_inverted_cdf",
        }
    add(
        dots,
        "scatter",
        raw_x,
        source_y,
        point_style,
        **({"box_summary": summary} if summary else {}),
    )
    remember("series:" + dots, "color", record, 306, "color")
    remember("series:" + dots, "markersize", record, 25, "points")
    if show_median:
        add(
            sid + "_median",
            "line",
            side,
            column("median", [median, median]),
            dict(color=border, linewidth=stroke),
        )
        remember("series:" + sid + "_median", "color", record, 210, "color")
    return results, summary


def add_horizontal(raw, curves, locations, stop, settings, data, use, add, remember, layout):
    """A grouped range rectangle and the independent strokes of each source worksheet."""
    leader, record = curves[0][0], locations[0]
    if len(settings) < 92:
        raise OriginFormatError("Incomplete horizontal box spacing")
    stroke_percent = struct.unpack_from("<I", settings, 88)[0]
    if not 0 < stroke_percent <= 100 or not 0 < leader[20] <= 100:
        raise OriginFormatError("Unsupported horizontal box spacing")
    # The slot is four fifths of a category interval. The layer owns the
    # observation length; the group leader independently owns the box height.
    span = 0.8 * stroke_percent / 100
    half_height = 0.8 * leader[20] / 200
    centres, radii, sources = [], [], []
    for i, ((header, x, key, first, last), location) in enumerate(
        zip(curves, locations, strict=True)
    ):
        if (
            x is not None
            or header[76] != 206
            or header[6] & 48 != (16 if i else 32)
            or header[38] != (97 if i else 81)
            or header[23:25] != b"\x05\x00"
            or any(header[j] for j in (28, 156, 206, 207, 286))
        ):
            raise OriginFormatError("Unsupported horizontal box group")
        source = use(key, first, last, skip_missing=True)
        _, result = _results(
            raw, location[1], locations[i + 1][0] if i + 1 < len(curves) else stop, 0x74
        )
        p = 8
        for _ in range(4):
            _, p = originboxstorage.section(result.stats, p)
        bounds, _ = originboxstorage.section(result.stats, p)
        if len(bounds) < 48:
            raise OriginFormatError("Incomplete horizontal box ranges")
        high, low = (struct.unpack_from("<d", bounds, at)[0] for at in (24, 40))
        if not math.isfinite(low) or not math.isfinite(high) or high < low:
            raise OriginFormatError("Invalid horizontal box limits")
        if result.update_bins(data[source], data[source]):
            raise OriginFormatError("Unresolved native observation visibility")
        centres.append(low + (high - low) / 2)
        radii.append((high - low) / 2)
        sources.append(source)
        if layout is not None:
            layout.setdefault("box_histograms", []).append((source, result))

    positions = list(range(1, len(curves) + 1))

    def derived(key, values):
        if key in data:
            raise OriginFormatError("Ambiguous horizontal box column")
        data[key] = values
        return key

    style = dict(
        facecolor=opju.color(leader, 194),
        edgecolor=opju.color(leader, 210),
        linewidth=opju.uint16(leader, 208) / 500,
    )
    add(
        "ranges",
        "region",
        derived("range_centres", centres),
        derived("group_positions", positions),
        style,
        region=dict(
            shape="rectangle",
            radius_x=derived("range_radii", radii),
            radius_y=derived("range_half_heights", [half_height] * len(positions)),
        ),
    )
    for prop, off in (("facecolor", 194), ("edgecolor", 210)):
        remember("series:ranges", prop, record, off, "color")
    remember("series:ranges", "linewidth", record, 208, "shared_points")
    for i, source in zip(positions, sources, strict=True):
        sid = f"plot{i}"
        links = {"linewidth": "ranges"}
        ink = {}
        if i == 1:
            ink["color"] = opju.color(leader, 306)
        else:
            links["color"] = "plot1"
        add(
            sid,
            "line",
            source,
            derived(sid + "_group", [i] * len(data[source])),
            ink,
            event_span=dict(axis="y", length=span),
            style_sources=links,
        )
        remember("series:" + sid, "color", record, 306, "shared_color")
        remember("series:" + sid, "linewidth", record, 208, "shared_points")
    return {"column": "group_positions", "include_min": False, "unlabelled_step": 1.0}


def outliers_missing(series, columns):
    """Whether a box leaves observations beyond its whiskers undrawn.

    A layout whose outlier settings are not read still has to say so, so this
    looks at what was built rather than at settings.
    """
    boxes = {}
    for item in series:
        if spec := item.get("quartile_box") or item.get("notched_box"):
            boxes.setdefault((item["axes"], item["y"]), {})[spec["part"]] = (item, spec)
    for (_, sample), parts in boxes.items():
        if parts.keys() & {"outliers", "inner_outliers", "extreme_outliers", "binned_points"}:
            continue
        drawn = [parts[part] for part in ("body", "lower", "upper") if part in parts]
        if not parts.keys() & {"lower", "upper"}:
            continue
        axis = 0 if drawn[0][1].get("orientation") == "horizontal" else 1
        ends = [v for item, _ in drawn for v in chartmodel.series_coordinates(item, columns)[axis]]
        low, high = min(ends), max(ends)
        slack = (high - low) * 1e-9
        if any(
            isinstance(v, (int, float)) and (v < low - slack or v > high + slack)
            for v in columns[sample]
        ):
            return True
    return False
