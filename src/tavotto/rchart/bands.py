"""Use ggplot2's fitted coordinates and painted polygon boundaries verbatim."""

from __future__ import annotations

import re
from dataclasses import dataclass

from . import _literal, axes, bars, lines, svg

OBJECT = re.compile(r"axes_0\.(fill|lines)_(\d+)")


@dataclass(frozen=True)
class Part:
    group: int
    kind: str
    columns: dict
    style: dict


def _bounds(run):
    padding = set(run["padding"])
    upper = [(x, y) for i, (x, y) in enumerate(zip(run["x"], run["upper"]), 1) if i not in padding]
    lower = list(zip(run["x"], run["lower"]))[::-1]
    return upper, lower


def _edges(run, outline):
    upper, lower = _bounds(run)
    if len(upper) > 1 and outline in ("both", "upper"):
        yield upper
    if len(lower) > 1 and outline in ("both", "lower"):
        yield lower


def _coordinates(runs, horizontal):
    rows = []
    for run in runs:
        if rows:
            rows.append(("", ""))
        rows.extend(run)
    x, y = map(list, zip(*rows))
    return dict(x=y, y=x) if horizontal else dict(x=x, y=y)


def _band(runs):
    def column(name):
        rows = []
        for run in runs:
            if rows:
                rows.append("")
            rows.extend(run[name])
        return rows

    return dict(x=column("x"), y=column("upper"), y2=column("lower"))


def _parts(item):
    scale = item["scale"]
    horizontal, outline = scale["horizontal"], scale.get("outline")
    for i, row in enumerate(item["data"]):
        runs, pen = row["runs"], row["pen"]
        if brush := row["fill"]:
            if horizontal or outline == "full" or any(r["padding"] for r in runs):
                rings = []
                for run in runs:
                    upper, lower = _bounds(run)
                    # An isolated sample is a zero-width closed rectangle.
                    rings.append(upper + lower if len(upper + lower) > 2 else upper * 2 + lower * 2)
                yield Part(i, "region", _coordinates(rings, horizontal), brush)
            else:
                yield Part(i, "band", _band(runs), brush)
        if pen and outline != "full":
            if scale["smooth"]:
                edges = [list(zip(r["x"], r["y"])) for r in runs]
            else:
                edges = [e for run in runs for e in _edges(run, outline)]
            if edges:
                yield Part(i, "line", _coordinates(edges, horizontal), pen)


def objects(item):
    return [
        ("lines", "lines", 1) if p.kind == "line" else ("collections", "fill", 1)
        for p in _parts(item)
    ]


def read(item):
    return list(_parts(item))


def keys(layer):
    for series, part in zip(layer.series, layer.data):
        group = layer.scale["groups"][part.group]
        if key := group["key"]:
            level = layer.scale["levels"][key - 1]
            ink = key
            if part.kind != "line":
                visible = part.style["visible"] and part.style["alpha"] > 0
                ink = part.style.get("key_fill", part.style["colour"]) if visible else "none"
            yield (layer.scale["mapping"], level), (series.id, ink)


def sample_styles(layer):
    for series, part in zip(layer.series, layer.data):
        if fill := part.style.get("key_fill"):
            yield (series.id, layer.scale["mapping"]), dict(facecolor=fill)


def key_edges(layer):
    """A ribbon's pen outlines the key. A fit's pen crosses the key."""
    if not layer.scale["smooth"]:
        for series, part in zip(layer.series, layer.data):
            if part.kind == "line":
                yield series.id


def readers():
    return svg.polyline, svg.rectangle, svg.polygon


def translucent(layer):
    return any(0 < part.style["alpha"] < 1 for part in layer.data)


def _polygon(points, style, owner):
    if area := svg.closed_box(points, singleton=True):
        return svg.Primitive("rect", area, style, owner)
    return svg.Primitive("polygon", svg.polygon_points(points), style, owner)


def measure(layer, panel):
    horizontal = layer.scale["horizontal"]
    outline = layer.scale.get("outline")

    def project(points):
        return [
            tuple(
                axes.position(layer.axes, panel, d, v)
                for d, v in zip("xy", p[::-1] if horizontal else p)
            )
            for p in points
        ]

    expected = []
    for i, row in enumerate(layer.rows):
        parts = [(s, p) for s, p in zip(layer.series, layer.data) if p.group == i]
        owner = next((s.gid for s, p in parts if p.kind != "line" and p.style["visible"]), None)
        line = next((s.gid for s, p in parts if p.kind == "line" and p.style["visible"]), None)
        pen = row["pen"]
        edge = pen["colour"] if pen and pen["alpha"] and pen["visible"] else "NONE"
        for run in row["runs"]:
            if fill := row["fill"]:
                upper, lower = _bounds(run)
                face = fill["colour"].upper() if fill["visible"] and fill["alpha"] else "NONE"
                stroke = edge if outline == "full" and edge != "NONE" else None
                expected.append(_polygon(project(upper + lower), (face, stroke), owner))
                for side in _edges(run, outline):
                    points = tuple(v for p in project(side) for v in p)
                    hidden = layer.scale["smooth"]
                    expected.append(
                        svg.Primitive(
                            "line", points, ("NONE" if hidden else edge,), None if hidden else line
                        )
                    )
            if layer.scale["smooth"]:
                points = tuple(v for p in project(zip(run["x"], run["y"])) for v in p)
                expected.append(svg.Primitive("line", points, (edge,), line))
    return expected


verify = lines.verify


def data_records(layer):
    for series, part in zip(layer.series, layer.data):
        for name, values in part.columns.items():
            yield series, f"{name}_{series.id}", values


def build(layer, sections, marks, names, put):
    for series, part in zip(layer.series, layer.data):
        key, ink = series.id, part.style
        label = names.get(key, "")
        item = dict(id=key, node=key, kind=part.kind, axes="panel")
        item.update({name: f"{name}_{key}" for name in part.columns})
        sections["column_metadata"][item["y"]] = dict(
            label=label or layer.axes["y"]["title"] or "value", result=True
        )
        if part.kind == "line":
            item.update(lines.stroke(ink["linetype"], layer.scale["cap"], layer.scale["join"]))
            style = dict(
                color=ink["colour"],
                linewidth=ink["linewidth"],
                linestyle=lines.dash_style(ink["linetype"])[0],
            )
        else:
            style = dict(facecolor=ink["colour"], linewidth=0, edgecolor="none")
            if part.kind == "region":
                item["region"] = dict(shape="polygon")
                if layer.scale.get("outline") == "full" and (pen := layer.rows[part.group]["pen"]):
                    style.update(edgecolor=pen["colour"], linewidth=pen["linewidth"])
                    if pen["alpha"] != ink["alpha"]:
                        style["fill_opacity"] = ink["alpha"]
        if "fill_opacity" not in style:
            style["alpha"] = ink["alpha"]
        if "" in part.columns["x"]:
            item["missing_rows"] = "break"
            if part.kind == "line":
                item["separate_strokes"] = True
        if not ink["visible"]:
            put(series.gid, visible=False)
        item["style"] = dict(style, label=label)
        sections["series"].append(item)


def plan(layer, level, record, at, given):
    part = layer.data[level - 1]
    group = layer.scale["groups"][part.group]
    prop, value = record["prop"], record["after"]
    line = part.kind == "line"
    closed = layer.scale.get("outline") == "full" and layer.rows[part.group]["pen"] is not None
    allowed = ("color", "linestyle", "linewidth") if line else ("facecolor",)
    if closed:
        allowed += ("edgecolor", "linewidth")
    if prop not in (*allowed, "alpha", "visible"):
        record["reason"] = "r_trace_style_unsupported"
        return
    if prop == "linestyle":
        if not layer.scale["smooth"] and group["key"] and value != "-":
            record["reason"] = "r_dashed_line"
            return
        value = {"-": "solid", **lines.dash_style(part.style["linetype"])[1]}.get(value)
        if value is None:
            record["reason"] = "r_line_style"
            return
    elif prop not in ("alpha", "visible") and (reason := bars.invalid_pen(prop, value)):
        record["reason"] = reason
        return
    # A full contour and its brush share one region. Its visibility and
    # overall opacity apply to both inks; a separate outline is its own line.
    pens = [line or prop in ("edgecolor", "linewidth")]
    if closed and prop in ("alpha", "visible"):
        pens.append(True)
    record.update(writable=True, locators=[dict(**group, pen=pen, value=value) for pen in pens])


def helper():
    return "r_layer_bands.R"


def calls(name, record, at):
    loc = record["locators"][0]
    prop = "color" if record["prop"] == "edgecolor" else record["prop"]
    groups = ", ".join(str(int(i)) for i in loc["groups"])
    row = f", row = {loc['row']}L" if "row" in loc else ""
    value = loc["value"]
    value = str(value).upper() if type(value) is bool else _literal(value)
    return [
        f"{name} <- tavotto_band({name}, {record['layer']}L, c({groups}), {_literal(loc['key'])}, "
        f"{str(target['pen']).upper()}, {_literal(prop)}, {value}{row})"
        for target in record["locators"]
    ]
