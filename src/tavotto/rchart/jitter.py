"""Freeze per-row positions while keeping the original scatter measurements."""

from __future__ import annotations

import math
from collections import Counter

from . import _literal


def offsets(item, rows):
    if "observed" not in rows[0]:
        return
    pairs = []
    for row in rows:
        pair = []
        for dim in "xy":
            x = row["observed"][dim]
            if x is None:
                item["missing_rows"] = "break"
            pair.append(0 if x is None else row[dim] - x)
        pairs.append(pair)
    item["point_offsets"] = pairs


def locate(records, layers):
    """Save only row locators. Positions must come from the opened document."""
    if not records:
        return
    for layer in layers:
        if layer.kind == "points" and "observed" in layer.rows[0]:
            records[0].setdefault("positions", []).append(
                dict(
                    layer=layer.index,
                    kinds=[layer.axes[d]["kind"] for d in "xy"],
                    swapped=layer.rows[0]["observed"]["swapped"],
                    keys=[s.id for s in layer.series],
                    levels=[r["level"] for r in layer.rows],
                )
            )


def _at(data, series, dim, i, j, kind):
    raw = data[series[dim]][i]
    if raw == "":
        return "NA_real_"
    v = raw + series["point_offsets"][i][j]
    return _literal(math.log10(v) if kind == "log" else -v if kind == "reverse" else v)


def write(folder, document, records):
    if not (positions := records[0].get("positions")):
        return []

    def vector(values):
        rows = [", ".join(values[start : start + 10]) for start in range(0, len(values), 10)]
        return "c(\n  " + ",\n  ".join(rows) + "\n)"

    lines = [(folder / "r_layer_offsets.R").read_text("utf-8").rstrip()]
    model = document["chart"]["model"]
    series = {s["id"]: s for s in model["series"]}
    data = model["dataset"]["columns"]
    for spec in positions:
        count = Counter()
        xy = [[], []]
        for level in spec["levels"]:
            item = series[spec["keys"][level - 1]]
            for j, dim in enumerate("xy"):
                xy[j].append(_at(data, item, dim, count[level], j, spec["kinds"][j]))
            count[level] += 1
        if spec["swapped"]:
            xy.reverse()
        x, y = map(vector, xy)
        lines.append(f".plot <- tavotto_positions(.plot, {spec['layer']}L, {x}, {y})")
    return lines
