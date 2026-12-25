"""A histogram DataPlot can own one results block per worksheet category."""

import re
import struct
from dataclasses import dataclass, replace

from . import boxstats, chartmodel, opju, originbarcolors, originbox, originboxstorage


@dataclass(frozen=True)
class GroupHistogram:
    column: str
    group_column: str
    group_count: int
    results: tuple

    def update(self, before, after):
        old, new = self.samples(before), self.samples(after)
        original = self.results[0]
        start, high, step, bins = struct.unpack_from("<3dI", original.histogram)
        left, right = boxstats.histogram_extent(
            after[self.column], dict(start=start, step=step, bins=bins), opju.MAX_JSON_NODES
        )
        if (right - left) * len(new) > opju.MAX_JSON_NODES:
            raise opju.OriginFormatError("Grouped histogram exceeds its bin budget")
        chunks = []
        cursor = 0
        for cached, previous, values in zip(self.results, old, new, strict=True):
            cached.grouped_counts(previous)
            counts = [0] * (right - left)
            for v in values:
                counts[boxstats.bin_index(v, start, step) - left] += 1
            head, middle = cached._summary_sections(previous, values, ("percentile_5_95", 1.5))
            _, at = originboxstorage.section(cached.stats, 8)
            for _ in range(4):
                _, at = originboxstorage.section(cached.stats, at)
            _, at = originboxstorage.section(cached.stats, at + 4)
            _, tail = originboxstorage.section(cached.stats, at)
            result = cached.frequency_tables(head, middle, tail, counts, len(values), step)
            chunks.extend(
                (original.container[cursor : cached.stats_at], originboxstorage._framed(result))
            )
            cursor = cached.stats_at + 4 + len(cached.stats)
        chunks.append(original.container[cursor:])
        container = bytearray(b"".join(chunks))
        struct.pack_into(
            "<3dI",
            container,
            12,
            start + left * step,
            high + (right - bins) * step,
            step,
            right - left,
        )
        return original.replace_container(container)

    def samples(self, columns):
        keys, values = columns[self.group_column], columns[self.column]
        if len(set(keys)) != self.group_count or len(keys) != len(values):
            raise opju.OriginFormatError("Changed histogram group ownership")
        samples = {k: [] for k in dict.fromkeys(keys)}
        for key, v in zip(keys, values, strict=True):
            samples[key].append(v)
        return samples.values()


def _group_column(cartesian, records):
    record = cartesian.scale_record("x") if cartesian else b""
    # The X scale's grouping control carries both a counted dataset name and its column short name.
    prefix = bytes.fromhex("0d04089506 c00110000045a08008000001")
    if not record.startswith(prefix):
        raise opju.OriginFormatError("Unresolved histogram grouping control")
    n, pos = opju.varint(record, len(prefix))
    name = record[pos : pos + n].decode("utf-8")
    column = records.get(name)
    if not column or not column.labels:
        raise opju.OriginFormatError("Unresolved histogram group worksheet")
    short = column.labels.short.encode("utf-8")
    if record[pos + n :] != b"\x02\0\0\0" + opju.encode_varint(len(short)) + short + b"\0":
        raise opju.OriginFormatError("Histogram group reference differs from worksheet")
    return name


def difference_operands(raw, records, target):
    """Resolve a column's worksheet formula from the annotation owned by its sheet."""
    header = records[target].labels
    if not header or header.sheet_header_end is None:
        raise opju.OriginFormatError("Unresolved histogram worksheet")
    sheet = {
        v.labels.short: (key, v.labels.header_start)
        for key, v in records.items()
        if v.labels and v.labels.sheet_header_start == header.sheet_header_start
    }
    stop = min(at for _, at in sheet.values())
    names = ()
    formulas = set()
    for short, end in opju.worksheet_annotations(raw, header.sheet_header_end, stop):
        formulas.add(short)
        if short != header.short.encode():
            continue
        if raw[end : end + 2] != b"\0\x80" or names:
            raise opju.OriginFormatError("Ambiguous worksheet formula")
        length, begin = opju.varint(raw, end + 2)
        if not 0 < length <= 512 or begin + length > stop:
            raise opju.OriginFormatError("Unsupported histogram worksheet formula")
        block = raw[begin : begin + length]
        decoded = opju.sparse_packet(block, 512, invalid="Invalid formula command")
        command = bytes(decoded).rstrip(b"\0")
        match = re.fullmatch(rb"([A-Za-z][A-Za-z0-9_]*)\s*-\s*([A-Za-z][A-Za-z0-9_]*)", command)
        if not match or any(name.decode() not in sheet for name in match.groups()):
            raise opju.OriginFormatError("Unsupported histogram worksheet formula")
        names = match.groups()
    if formulas.intersection(names):
        raise opju.OriginFormatError("Histogram inputs depend on another worksheet formula")
    return [sheet[name.decode()][0] for name in names]


def add(
    raw,
    curve,
    location,
    stop,
    cartesian,
    records,
    use,
    use_text,
    data,
    add_series,
    remember,
    layout,
    *,
    check_bins,
):
    header, x, y, first, last = curve
    if (
        x
        or header[76] != 219
        or header[6] & 48
        or header[156:158] != b"\x00\x0e"
        or header[194:198] != opju.AUTO_COLOR
        or header[210:214] != bytes.fromhex("00000020")
    ):
        raise opju.OriginFormatError("Unsupported grouped histogram brushes")
    groups = use_text(_group_column(cartesian, records), first, last)
    sample = use(y, first, last)
    levels = tuple(dict.fromkeys(data[groups]))
    _, original = originbox._results(raw, location[1], stop, 0x74)
    p = original.stats_at
    if (
        len(original.histogram) != 40
        or not levels
        or struct.unpack_from("<I", original.container, p - 16)[0] != len(levels)
    ):
        raise opju.OriginFormatError("Stored histogram group count differs from worksheet")
    box, at = originboxstorage.section(original.container, 12 + len(original.histogram))
    whisker, _ = originboxstorage.section(original.container, at)
    if box != struct.pack("<IId", 1, 2, 1) or whisker != struct.pack("<IId", 2, 0, 1.5):
        raise opju.OriginFormatError("Unsupported grouped histogram ranges")
    palette, packet, slots = originbarcolors.point_lists(
        opju.plot_settings(raw, location[1], stop), 0x74
    )
    first_ink, size = originbarcolors.color_list(slots, 43, "Missing grouped histogram pens")
    check_bins(original.histogram, data[sample])
    low, _, step, bins = struct.unpack_from("<3dI", original.histogram)
    if max(bins, len(data[sample])) * len(levels) > opju.MAX_JSON_NODES:
        raise opju.OriginFormatError("Grouped histogram exceeds its bin budget")
    results = []
    recipes = []
    for index in range(len(levels)):
        if original.container[p - 12 : p] != struct.pack("<3I", 0, 1, 0):
            raise opju.OriginFormatError("Unresolved histogram group result")
        stats, end = originboxstorage.section(original.container, p)
        if stats[:8] != bytes.fromhex("7b11111103000100"):
            raise opju.OriginFormatError("Missing histogram group statistics")
        result = replace(original, stats=stats, stats_at=p)
        results.append(result)
        p = end + 12
        sid = f"histogram{index + 1}"
        ink = first_ink + (index % size) * 4
        style = dict(
            edgecolor=opju.color(packet, ink),
            face_tint=65,
            fill_opacity=1 - header[286] / 255,
        )
        links = {"style_sources": {"linewidth": "histogram1"}} if index else {}
        if not index:
            style["linewidth"] = opju.uint16(header, 208) / 500
        recipe = dict(
            normalization="count",
            start=low,
            step=step,
            bins=bins,
            baseline=0,
            group_column=groups,
            group_index=index,
            group_count=len(levels),
        )
        recipes.append(recipe)
        add_series(sid, "bar", sample, sample, style, **links, sample_histogram=recipe)
        remember("series:" + sid, "edgecolor", palette, ink, "point_color")
        remember("series:" + sid, "linewidth", location, 208, "shared_points")
    owner = GroupHistogram(sample, groups, len(levels), tuple(results))
    for result, values, recipe in zip(results, owner.samples(data), recipes, strict=True):
        if not result.averaged_percentiles(values):
            raise opju.OriginFormatError("Stored histogram summaries differ from the worksheet")
        if saved := result.grouped_counts(values):
            recipe["cache"] = dict(
                digest=chartmodel.histogram_digest(data[sample], data[groups], recipe),
                counts=list(saved),
            )
    if layout is not None:
        layout.setdefault("group_histograms", []).append(owner)
