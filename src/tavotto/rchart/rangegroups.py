"""Discrete interval series use the same per-group reader as a single interval layer."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import replace

from . import _diff, _literal, bars, ranges
from .ranges import OBJECT as OBJECT, readers as readers


def objects(item):
    return [spec for part in item["scale"]["parts"] for spec in ranges.objects({"scale": part})]


def read(item):
    rows = defaultdict(list)
    for row in item["data"]:
        rows[row[".level"]].append(row)
    return [
        (rows[i], ranges.read(dict(data=rows[i], scale=part)))
        for i, part in enumerate(item["scale"]["parts"], 1)
    ]


def _parts(layer):
    start = 0
    for scale, (rows, data) in zip(layer.scale["parts"], layer.data, strict=True):
        end = start + 1 + bool(scale["point"])
        yield replace(layer, scale=scale, data=data, rows=rows, series=layer.series[start:end])
        start = end


def keys(layer):
    for level, part in zip(layer.scale["levels"], _parts(layer), strict=True):
        if key := part.scale.get("key"):
            for series in part.series:
                yield (layer.scale["mapping"], level), (series.id, key)


def translucent(layer):
    return any(ranges.translucent(part) for part in _parts(layer))


def measure(layer, panel):
    # The device paints the complete line layer in row order, then all points.
    # Assign owners in that same order, before comparing the renderer's groups.
    lines, points = [], []
    for part in _parts(layer):
        for row in part.rows:
            data = ranges.read(dict(data=[row], scale=part.scale))
            for mark in ranges.measure(replace(part, rows=[row], data=data), panel):
                out = lines if mark.owner == part.series[0].gid else points
                out.append((row[".order"], mark))
    return [mark for items in (lines, points) for _, mark in sorted(items, key=lambda x: x[0])]


def verify(original, drawn):
    def groups(marks):
        by_owner = defaultdict(list)
        for mark in marks:
            by_owner[mark.owner].append(mark)
        return by_owner

    expected, actual = groups(original), groups(drawn)
    if expected.keys() != actual.keys() or any(
        ranges.verify(marks, actual[owner]) for owner, marks in expected.items()
    ):
        return [_diff("ranges")]
    return []


def data_records(layer):
    for part in _parts(layer):
        yield from ranges.data_records(part)


def build(layer, sections, marks, names, put):
    for part in _parts(layer):
        ranges.build(part, sections, marks, names, put)


def plan(layer, level, record, at, given):
    for part in _parts(layer):
        if level <= len(part.series):
            ranges.plan(part, level, record, at, given)
            if record["writable"]:
                record["locators"][0].update(groups=part.scale["groups"], key=part.scale.get("key"))
            return
        level -= len(part.series)


def helper():
    return "r_layer_grouped_ranges.R"


def calls(name, record, at):
    target = record["locators"][0]
    if target["part"] == "face":
        field, value = "fill", _literal(record["after"])
    elif "linetype" in record:
        field, value = "linetype", _literal(record["linetype"])
    elif record["prop"] == "markersize":
        field, value = "size", _literal(record["after"])
    else:
        field, value = bars.pen(record["prop"], record["after"])
    groups = ", ".join(str(int(g)) for g in target["groups"])
    return [
        f"{name} <- tavotto_range_group({name}, {record['layer']}L, c({groups}), "
        f"{_literal(target['key'])}, {_literal(field)}, {value})"
    ]
