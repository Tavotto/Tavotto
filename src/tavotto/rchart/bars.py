"""One geom_col/geom_bar layer, from source rows to series, picture checks and R edits."""

from __future__ import annotations

import math
import re
from typing import TYPE_CHECKING

from . import _diff, _interleaved, _literal, _need, axes
from .svg import Primitive, rectangle

if TYPE_CHECKING:
    from .layers import Layer

OBJECT = re.compile(r"axes_0\.barseries_(\d+)(?:\.bar_(\d+))?")
# r_theme.R's stroke(): ggplot2 linewidth -> points
_POINTS_PER_LINEWIDTH = 72.27 / 25.4 * 0.75


def objects(item: dict) -> tuple[str, str, int]:
    return "containers", "barseries", len(item["scale"]["fills"])


def read(item: dict) -> dict[int, list[dict]]:
    """Keep historical x-sorted IDs unless rows must be interleaved across series."""
    groups = {}
    for row in item["data"]:
        groups.setdefault(row["level"], []).append(row)
    if not _interleaved(item["data"]):
        for group in groups.values():
            group.sort(key=lambda row: row["x"])
    return groups


def keys(layer: Layer):
    scale = layer.scale
    shown = set(scale.get("shown", scale["levels"]))
    for series, level, color in zip(layer.series, scale["levels"], scale["fills"]):
        if level in shown:
            yield (scale["mapping"], level), (series.id, color)


def readers():
    return (rectangle,)


def translucent(layer: Layer) -> bool:
    return layer.scale["opacity"] < 1


def bounds(layer: Layer, panel: dict, left, right, low, high):
    if layer.scale["horizontal"]:
        left, right, low, high = low, high, left, right
    x0, x1 = sorted(axes.position(layer.axes, panel, "x", v) for v in (left, right))
    y0, y1 = sorted(axes.position(layer.axes, panel, "y", v) for v in (low, high))
    return x0, y0, x1, y1


def _empty(row: dict) -> bool:
    return row["value"] == row["baseline"]


def measure(layer: Layer, panel: dict) -> list[Primitive]:
    """Claim by actual geometry and layer order, even for equal or invisible fills."""
    expected = []
    for row in layer.rows:
        x, half = row["x"], row["width"] / 2
        box = bounds(layer, panel, x - half, x + half, row["baseline"], row["value"])
        fill = row["fill"] or layer.scale["fills"][row["level"] - 1]
        edge = (
            row["edge"] if row["edge_width"] and row["edge"] != "none" and not _empty(row) else None
        )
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
    order = layer.row_order()
    for index, color in enumerate(layer.scale["fills"], 1):
        bars = layer.data.get(index, [])
        _need(bars, "r_legend_group_without_bar")
        owner = layer.series[index - 1]
        key = owner.id
        # The series carries what its legend key shows, so each bar says its own outline.
        sample = marks["key_edges"].get(key) if layer.scale["levels"] else layer.scale["edge"]
        for at, bar in enumerate(bars):
            gid = f"{owner.gid}.bar_{at}"
            if bar.get("fill"):
                put(gid, facecolor=bar["fill"])
            # A zero-height SVG rect paints nothing. A closed path of the same
            # height would still draw its pen across the empty bin.
            if _empty(bar) and (sample or bar.get("edge")):
                put(gid, edgecolor="none", linewidth=0)
            elif bar.get("edge"):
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
        if translucent(layer):
            style["fill_opacity"] = layer.scale["opacity"]
        item = dict(id=key, kind="bar", axes="panel", node=key, x=position, y=value, style=style)
        if order:
            item["row_order"] = order[key]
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


def needs_layer_edits(layer, edits):
    """Keep the unedited scale available when group fills could coincide."""
    if layer.scale.get("layer_fills"):
        return True
    changes = {e["gid"]: e["value"] for e in edits if e["prop"] == "facecolor"}
    seen = set()
    for series, original in zip(layer.series, layer.scale["fills"], strict=True):
        color = str(changes.get(series.gid, original)).upper()
        if color in seen:
            return True
        seen.add(color)
    return False


def invalid_pen(prop, value):
    if prop == "linewidth":
        if not (type(value) in (int, float) and 0 <= value < math.inf):
            return "r_width_unrecognised"
    elif not (isinstance(value, str) and re.fullmatch(r"#[0-9A-Fa-f]{6}", value)):
        return "r_colour_unrecognised"


def plan(layer: Layer, level: int, record: dict, at: re.Match, given: set) -> None:
    gid, prop, value = record["object"], record["prop"], record["after"]
    if prop not in ("facecolor", "edgecolor", "linewidth"):
        record["reason"] = "r_write_only_bar_colours"
        return
    if reason := invalid_pen(prop, value):
        record["reason"] = reason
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
    if other and any(map(_empty, bars)) and (at[2] is not None or (gid, other) in given):
        record["reason"] = "r_zero_bar_edge"
        return
    if other and not all(bar.get("edge_width") for bar in bars):
        if not any((gid, other) in given for gid in owners):
            record["reason"] = "r_edge_not_drawn"
            return
    horizontal = layer.scale["horizontal"]
    axis = layer.axes["y" if horizontal else "x"]
    levels = layer.scale["levels"]
    group = levels[level - 1] if levels else None
    # Every bar in a layer uses the same locator, including group and individual
    # edits made together. A dropped peer needs its rank only for the copy.
    row_key = "copy_row" if "copy_row" in bars[0] else "row"
    if horizontal or not levels or None in levels or bars[0][row_key] is not None:
        record.update(layer=layer.index, geometry=layer.kind)
    record["locators"] = [
        dict(
            category=axis["categories"][bar["category"] - 1] if bar["category"] else None,
            group=group,
            **({"missing_group": True} if levels and group is None else {}),
            **({"row": bar[row_key]} if bar[row_key] is not None else {}),
        )
        for bar in bars
    ]
    if at[2] is None:
        record["affected"] += [f"{gid}.bar_{i}" for i in range(len(bars))]
    record["writable"] = True


def helper() -> str:
    return "r_layer_bars.R"


def pen(prop, value):
    if prop == "linewidth":
        return "linewidth", f"{value / _POINTS_PER_LINEWIDTH:.6g}"
    return "fill" if prop == "facecolor" else "colour", _literal(value)


def calls(name: str, record: dict, at: re.Match) -> list[str]:
    column, value = pen(record["prop"], record["after"])
    first = record["locators"][0]
    group = first["group"]
    where = [(found["category"], found["group"]) for found in record["locators"]]
    if "layer" in record:
        category = None if at[2] is None else where[0][0]
        row = first.get("row") if at[2] is not None else None
        selector = f"row = {row}L, " if row else ""
        # Missing mapped values have a real scale entry, distinct from no mapping.
        mapped = "NA_character_" if first.get("missing_group") else _literal(group)
        return [
            f"{name} <- tavotto_layer_bar({name}, layer = {record['layer']}L, "
            f"category = {_literal(category)}, group = {mapped}, {selector}{column} = {value})"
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
