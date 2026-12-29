"""One geom_col/geom_bar layer, from source rows to series, picture checks and R edits."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

from . import TOLERANCE_PT, _diff, _literal, _need
from .svg import _corners, landmarks

OBJECT = re.compile(r"axes_0\.barseries_(\d+)(?:\.bar_(\d+))?")
# r_theme.R's stroke(): ggplot2 linewidth -> points
_POINTS_PER_LINEWIDTH = 72.27 / 25.4 * 0.75


@dataclass
class Bars:
    facts: dict
    groups: dict[int, list[dict]]


def read(facts: dict) -> Bars:
    """The x order defines bar ids in both the model and the write-back locators."""
    groups = {}
    for row in facts["bars"]:
        groups.setdefault(row["level"], []).append(row)
    for group in groups.values():
        group.sort(key=lambda row: row["x"])
    return Bars(facts, groups)


def measure(layer: Bars, source: str, left: float, panel: dict) -> list:
    facts = layer.facts
    colors = set(facts["fills"]) | {b["fill"] for b in facts["bars"] if b.get("fill")}
    return landmarks(source, left, colors, _corners(panel))["bars"]


def build(layer: Bars, sections: dict, marks: dict, names: list, put) -> None:
    facts = layer.facts
    columns, metadata = sections["dataset"]["columns"], sections["column_metadata"]
    series = sections["series"]
    for index, color in enumerate(facts["fills"], 1):
        bars = layer.groups.get(index, [])
        _need(bars, "r_legend_group_without_bar")
        _need(len({round(b["width"], 9) for b in bars}) == 1, "r_bar_width_mixed")
        key = f"g{index}"
        # The series carries what its legend key shows, so each bar says its own outline.
        sample = marks["key_edges"].get(color)
        for at, bar in enumerate(bars):
            gid = f"axes_0.barseries_{index - 1}.bar_{at}"
            if bar.get("fill"):
                put(gid, facecolor=bar["fill"])
            if bar.get("edge"):
                put(gid, edgecolor=bar["edge"], linewidth=bar["edge_width"])
            elif sample:
                put(gid, edgecolor="none", linewidth=0)
        columns[f"x_{key}"] = [b["x"] for b in bars]
        columns[f"value_{key}"] = [b["value"] for b in bars]
        metadata[f"value_{key}"] = {"label": facts["ylabel"] or "value", "result": True}
        series.append(
            dict(
                id=key,
                kind="bar",
                axes="panel",
                node=key,
                x=f"x_{key}",
                y=f"value_{key}",
                style=dict(
                    facecolor=color,
                    edgecolor=sample[0] if sample else "none",
                    linewidth=round(sample[1], 2) if sample else 0,
                    bar_width=bars[0]["width"],
                    label=names[index - 1] if names else "",
                ),
            )
        )


def _place(bar):
    return bar[1], bar[2]


def verify(bars: list, svg: str, left: float, panel: dict) -> list[dict]:
    got = landmarks(svg, left, {b[0] for b in bars}, _corners(panel))["bars"]
    if len(got) != len(bars) or any(
        (a[0], a[5]) != (b[0], b[5])
        or max(abs(x - y) for x, y in zip(a[1:5], b[1:5])) > TOLERANCE_PT
        for a, b in zip(sorted(bars, key=_place), sorted(got, key=_place))
    ):
        return [_diff("bars")]
    return []


def data_records(layer: Bars, document: dict) -> list[dict]:
    source, records = document["source"], []
    # Data is not an override: without this record a changed value would silently not be written.
    columns = document["chart"]["model"]["dataset"]["columns"]
    for level in range(1, len(layer.facts["fills"]) + 1):
        bars = layer.groups.get(level, [])
        was, now = [b["value"] for b in bars], columns[f"value_g{level}"]
        if was != now:
            records.append(
                dict(
                    source={"path": source["path"], "sha256": source["sha256"]},
                    object=f"series:g{level}",
                    prop="data",
                    before=was,
                    after=now,
                    locators=[],
                    affected=[f"axes_0.barseries_{level - 1}"],
                    writable=False,
                    reason="r_data_write_unsupported",
                )
            )
    return records


def plan(layer: Bars, record: dict, at: re.Match, given: set) -> None:
    facts = layer.facts
    gid, prop, value = record["object"], record["prop"], record["after"]
    if prop not in ("facecolor", "edgecolor", "linewidth"):
        record["reason"] = "r_write_only_bar_colours"
        return
    if prop == "linewidth":
        if not (type(value) in (int, float) and 0 <= value < math.inf):
            record["reason"] = "r_width_unrecognised"
            return
    elif not (isinstance(value, str) and re.fullmatch(r"#[0-9A-Fa-f]{6}", value)):
        record["reason"] = "r_colour_unrecognised"
        return
    level = int(at[1]) + 1
    bars = layer.groups.get(level, [])
    if at[2] is not None:  # one bar; without it, the whole group
        bars = bars[int(at[2]) : int(at[2]) + 1]
    if not bars:
        record["reason"] = "r_bar_not_found"
        return
    # an outline shows only once it has a colour and a width; a picture without one needs both edits
    other = {"edgecolor": "linewidth", "linewidth": "edgecolor"}.get(prop)
    owners = {gid, f"axes_0.barseries_{level - 1}"}
    if other and not all(bar.get("edge_width") for bar in bars):
        if not any((gid, other) in given for gid in owners):
            record["reason"] = "r_edge_not_drawn"
            return
    record["locators"] = [
        dict(
            category=facts["categories"][bar["category"] - 1],
            group=facts["levels"][level - 1] if facts["levels"] else None,
        )
        for bar in bars
    ]
    if at[2] is None:
        record["affected"] += [f"{gid}.bar_{i}" for i in range(len(bars))]
    record["writable"] = True


def calls(name: str, record: dict) -> list[str]:
    column = {"facecolor": "fill", "edgecolor": "colour", "linewidth": "linewidth"}
    column = column[record["prop"]]
    value = (  # points back to ggplot2's millimetres
        f"{record['after'] / _POINTS_PER_LINEWIDTH:.6g}"
        if column == "linewidth"
        else f'"{record["after"]}"'
    )
    group = record["locators"][0]["group"]
    where = [(found["category"], found["group"]) for found in record["locators"]]
    if ".bar_" not in record["object"] and group is not None:
        # A whole group also repaints its legend key; its fill lives in the scale.
        if column == "fill":
            return [f"{name} <- tavotto_group({name}, group = {_literal(group)}, fill = {value})"]
        where = [(None, group)]
    return [
        f"{name} <- tavotto_bar({name}, category = {_literal(category)}, "
        f"group = {_literal(level)}, {column} = {value})"
        for category, level in where
    ]
