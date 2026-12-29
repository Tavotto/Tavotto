"""Intervals in data coordinates. A crossbar paints its boxes before its centre lines."""

from __future__ import annotations

import re

from tavotto.engine.chartmodel import interval_segments

from . import _diff, _literal, _need, axes, bars, svg
from .lines import dash_style, stroke

OBJECT = re.compile(r"axes_0\.(lines|barseries)_(\d+)(?:\.bar_(\d+))?")


def objects(item):
    box = [("containers", "barseries", 1)] if item["scale"]["box"] else []
    return [*box, ("lines", "lines", 1)]


def keys(layer):
    return ()


def readers():
    return svg.polyline, svg.rectangle, svg.polygon


def translucent(layer):
    return bool(layer.scale["box"]) and layer.scale["opacity"] < 1


def read(item):
    rows, scale = item["data"], item["scale"]
    _need(all(r["ymin"] <= r["ymax"] for r in rows), code="r_interval_style", part="bounds")
    if scale["box"] or scale["capped"]:
        _need(all(r["xmin"] < r["xmax"] for r in rows), code="r_interval_style", part="width")
    # The middle stroke crosses the box from side to side. Its endpoints are
    # the observed left and right limits, even after a position adjustment.
    keys = ("y", "xmin", "xmax") if scale["box"] else ("x", "ymin", "ymax")
    data = {name: [r[k] for r in rows] for name, k in zip(("center", "low", "high"), keys)}
    if scale["capped"]:
        data["cap"] = [r["xmax"] - r["xmin"] for r in rows]
    return data


def _horizontal(layer):
    return layer.scale["horizontal"] != bool(layer.scale["box"])


def measure(layer, panel):
    def points(segment):
        return tuple(
            axes.position(layer.axes, panel, dim, value) for dim, value in zip("xyxy", segment)
        )

    expected = []
    if box := layer.scale["box"]:
        style = box["fill"].upper(), box["color"] if box["color"] != "none" else None
        for row in layer.rows:
            area = bars.bounds(layer, panel, row["xmin"], row["xmax"], row["ymin"], row["ymax"])
            expected.append(svg.Primitive("rect", area, style, layer.series[0].gid))
    style = (layer.scale["line"]["color"],)
    for segment in interval_segments(**layer.data, horizontal=_horizontal(layer)):
        expected.append(svg.Primitive("line", points(segment), style, layer.series[-1].gid))
    return expected


def verify(original, drawn):
    if len(original) != len(drawn) or any(
        a.owner != b.owner or not a.matches(b) for a, b in zip(original, drawn)
    ):
        return [_diff("ranges")]
    return []


def _interval(layer):
    key = layer.series[-1].id
    return {name: f"{'position' if name == 'center' else name}_{key}" for name in layer.data}


def data_records(layer):
    if layer.scale["box"]:
        box = layer.series[0]
        for name, field in (("position", "x"), ("baseline", "ymin"), ("end", "ymax")):
            yield box, f"{name}_{box.id}", [row[field] for row in layer.rows]
        yield box, f"width_{box.id}", [row["xmax"] - row["xmin"] for row in layer.rows]
    line = layer.series[-1]
    for name, column in _interval(layer).items():
        yield line, column, layer.data[name]


def build(layer, sections, marks, names, put):
    metadata = sections["column_metadata"]
    opacity = layer.scale["opacity"]
    if box := layer.scale["box"]:
        key = layer.series[0].id
        item = dict(
            kind="bar",
            id=key,
            node=key,
            axes="panel",
            x=f"position_{key}",
            y=f"end_{key}",
            baseline_column=f"baseline_{key}",
            width_column=f"width_{key}",
            style=dict(
                facecolor=box["fill"],
                edgecolor=box["color"],
                linewidth=box["linewidth"],
            ),
        )
        if layer.scale["horizontal"]:
            item.update(x=item["y"], y=item["x"], orientation="horizontal")
        if opacity < 1 and box["fill"] != "none":
            item["style"]["fill_opacity"] = opacity
        sections["series"].append(item)
    key = layer.series[-1].id
    interval = _interval(layer)
    linetype = layer.scale["linetype"]
    line = dict(
        kind="line",
        id=key,
        node=key,
        axes="panel",
        x=interval["center"],
        y=interval["high"],
        interval=interval,
        style=dict(linestyle=dash_style(linetype)[0], **layer.scale["line"]),
        **stroke(linetype, layer.scale["cap"], layer.scale["join"]),
    )
    if _horizontal(layer):
        line.update(x=line["y"], y=line["x"], orientation="horizontal")
    if not box and opacity < 1:
        line["style"]["alpha"] = opacity
    sections["series"].append(line)
    for _, column, _ in data_records(layer):
        metadata[column] = {"result": True}


def plan(layer, level, record, at, given):
    prop = record["prop"]
    props = (
        ("edgecolor", "facecolor", "linewidth")
        if at[1] == "barseries"
        else ("color", "linewidth", "linestyle")
    )
    if at[3] is not None or prop not in props or (prop == "linewidth" and record["after"] == 0):
        record["reason"] = "r_write_interval_style"
        return
    if prop == "linestyle":
        patterns = {"-": "solid", **dash_style(layer.scale["linetype"])[1]}
        if record["after"] not in patterns:
            record["reason"] = "r_line_style"
            return
        record["linetype"] = patterns[record["after"]]
    elif reason := bars.invalid_pen(prop, record["after"]):
        record["reason"] = reason
        return
    part = "data"
    if layer.scale["box"] and prop != "facecolor":
        part = "box_gp" if at[1] == "barseries" else "middle_gp"
    record.update(writable=True, locators=[dict(part=part)])


def helper():
    return "r_layer_ranges.R"


def calls(name, record, at):
    part = record["locators"][0]["part"]
    if "linetype" in record:
        field, value = "linetype", _literal(record["linetype"])
    else:
        field, value = bars.pen(record["prop"], record["after"])
    return [
        f"{name} <- tavotto_range({name}, {record['layer']}L, {_literal(part)}, "
        f"{_literal(field)}, {value})"
    ]
