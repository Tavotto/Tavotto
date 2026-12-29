"""One geom_col/geom_bar layer, from source rows to series, picture checks and R edits."""

from __future__ import annotations

import math
import re
from typing import TYPE_CHECKING

from . import _diff, _literal, _need
from .svg import Primitive, rectangle

if TYPE_CHECKING:
    from .layers import Layer

OBJECT = re.compile(r"axes_0\.barseries_(\d+)(?:\.bar_(\d+))?")
# r_theme.R's stroke(): ggplot2 linewidth -> points
_POINTS_PER_LINEWIDTH = 72.27 / 25.4 * 0.75


def objects(item: dict) -> tuple[str, str, int]:
    return "containers", "barseries", len(item["scale"]["fills"])


def read(item: dict) -> dict[int, list[dict]]:
    """Keep source paint order separate from the category-sorted object ids."""
    groups = {}
    for row in item["data"]:
        groups.setdefault(row["level"], []).append(row)
    for group in groups.values():
        group.sort(key=lambda row: row["x"])
    return groups


def keys(layer: Layer):
    scale = layer.scale
    for series, level, color in zip(layer.series, scale["levels"], scale["fills"]):
        yield (scale["mapping"], level), (series.id, color)


def readers():
    return (rectangle,)


def measure(layer: Layer, panel: dict) -> list[Primitive]:
    """Claim by actual geometry and layer order, even for equal or invisible fills."""

    def position(d, value):
        low, high = layer.axes[d]["limits"]
        start, end = (panel["x0"], panel["x1"]) if d == "x" else (panel["y1"], panel["y0"])
        return start + (value - low) * (end - start) / (high - low)

    expected = []
    for row in layer.rows:
        x, half = row["x"], row["width"] / 2
        left, right = x - half, x + half
        low, high = sorted((row["baseline"], row["value"]))
        if layer.scale["horizontal"]:
            left, right, low, high = low, high, left, right
        box = position("x", left), position("y", high), position("x", right), position("y", low)
        fill = row["fill"] or layer.scale["fills"][row["level"] - 1]
        edge = row["edge"] if row["edge_width"] and row["edge"] != "none" else None
        expected.append(
            Primitive("rect", box, (fill.upper(), edge), layer.series[row["level"] - 1].gid)
        )
    return expected


def _fields(bars):
    yield "x"
    yield "value"
    if any(b["baseline"] for b in bars):
        yield "baseline"
    if len({round(b["width"], 9) for b in bars}) > 1:
        yield "width"


def build(layer: Layer, sections: dict, marks: dict, names: dict, put) -> None:
    metadata = sections["column_metadata"]
    series = sections["series"]
    horizontal = layer.scale["horizontal"]
    for index, color in enumerate(layer.scale["fills"], 1):
        bars = layer.data.get(index, [])
        _need(bars, "r_legend_group_without_bar")
        owner = layer.series[index - 1]
        key = owner.id
        # The series carries what its legend key shows, so each bar says its own outline.
        sample = marks["key_edges"].get(color) if layer.scale["levels"] else layer.scale["edge"]
        for at, bar in enumerate(bars):
            gid = f"{owner.gid}.bar_{at}"
            if bar.get("fill"):
                put(gid, facecolor=bar["fill"])
            if bar.get("edge"):
                put(gid, edgecolor=bar["edge"], linewidth=bar["edge_width"])
            elif sample:
                put(gid, edgecolor="none", linewidth=0)
        position, value = f"x_{key}", f"value_{key}"
        title = layer.axes["x" if horizontal else "y"]["title"]
        metadata[value] = {"label": title or "value", "result": True}
        style = dict(
            facecolor=color,
            edgecolor=sample[0] if sample else "none",
            linewidth=round(sample[1], 2) if sample else 0,
            label=names.get(key, ""),
        )
        item = dict(id=key, kind="bar", axes="panel", node=key, x=position, y=value, style=style)
        if horizontal:
            item.update(orientation="horizontal", x=value, y=position)
        fields = tuple(_fields(bars))
        # Stack offsets and bin locations are computed by ggplot2, never input samples.
        for field in fields[2:]:
            metadata[f"{field}_{key}"] = {"result": True}
        if bars[0]["row"] is not None:
            metadata[position] = {"result": True}
        if "baseline" in fields:
            item["baseline_column"] = f"baseline_{key}"
        if "width" in fields:
            _need(not horizontal and "baseline" not in fields, "r_bar_width_mixed")
            item["width_column"] = f"width_{key}"
        else:
            style["bar_width"] = bars[0]["width"]
        series.append(item)


def verify(bars: list[Primitive], got: list[Primitive]) -> list[dict]:
    def place(mark):
        return mark.owner or "", mark.points[:2]

    if len(got) != len(bars) or any(
        a.owner != b.owner or not a.matches(b)
        for a, b in zip(sorted(bars, key=place), sorted(got, key=place))
    ):
        return [_diff("bars")]
    return []


def data_records(layer: Layer):
    for level, series in enumerate(layer.series, 1):
        bars = layer.data.get(level, [])
        for field in _fields(bars):
            yield series, f"{field}_{series.id}", [bar[field] for bar in bars]


def plan(layer: Layer, level: int, record: dict, at: re.Match, given: set) -> None:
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
    bars = layer.data.get(level, [])
    if at[2] is not None:  # one bar; without it, the whole group
        bars = bars[int(at[2]) : int(at[2]) + 1]
    if not bars:
        record["reason"] = "r_bar_not_found"
        return
    # an outline shows only once it has a colour and a width; a picture without one needs both edits
    other = {"edgecolor": "linewidth", "linewidth": "edgecolor"}.get(prop)
    owners = {gid, layer.series[level - 1].gid}
    if other and not all(bar.get("edge_width") for bar in bars):
        if not any((gid, other) in given for gid in owners):
            record["reason"] = "r_edge_not_drawn"
            return
    horizontal = layer.scale["horizontal"]
    axis = layer.axes["y" if horizontal else "x"]
    group = layer.scale["levels"][level - 1] if layer.scale["levels"] else None
    if horizontal or group is None or bars[0]["row"] is not None:
        record.update(layer=layer.index, geometry=layer.kind)
    record["locators"] = [
        dict(
            category=axis["categories"][bar["category"] - 1] if bar["category"] else None,
            group=group,
            **({"row": bar["row"]} if bar["row"] is not None else {}),
        )
        for bar in bars
    ]
    if at[2] is None:
        record["affected"] += [f"{gid}.bar_{i}" for i in range(len(bars))]
    record["writable"] = True


def helper() -> str:
    return "r_layer_bars.R"


def calls(name: str, record: dict, at: re.Match) -> list[str]:
    column = {"facecolor": "fill", "edgecolor": "colour", "linewidth": "linewidth"}
    column = column[record["prop"]]
    value = (  # points back to ggplot2's millimetres
        f"{record['after'] / _POINTS_PER_LINEWIDTH:.6g}"
        if column == "linewidth"
        else f'"{record["after"]}"'
    )
    group = record["locators"][0]["group"]
    where = [(found["category"], found["group"]) for found in record["locators"]]
    if "layer" in record:
        category = None if at[2] is None else where[0][0]
        row = record["locators"][0].get("row") if at[2] is not None else None
        selector = f"row = {row}L, " if row else ""
        return [
            f"{name} <- tavotto_layer_bar({name}, layer = {record['layer']}L, "
            f"category = {_literal(category)}, group = {_literal(group)}, {selector}{column} = {value})"
        ]
    if at[2] is None and group is not None:
        # A whole group also repaints its legend key; its fill lives in the scale.
        if column == "fill":
            return [f"{name} <- tavotto_group({name}, group = {_literal(group)}, fill = {value})"]
        where = [(None, group)]
    return [
        f"{name} <- tavotto_bar({name}, category = {_literal(category)}, "
        f"group = {_literal(level)}, {column} = {value})"
        for category, level in where
    ]
