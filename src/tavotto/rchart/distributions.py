"""A fitted violin boundary or one source-supplied box summary per object."""

from __future__ import annotations

import re

from ..engine import chartfields
from . import _literal, _need, axes, bars, lines, markers, svg

OBJECT = re.compile(r"axes_0\.fill_(\d+)")


def objects(item):
    return "collections", "fill", len(item["data"])


def read(item):
    scale = item["scale"]
    _need(not scale["notch"], code="r_box_notch")
    for row in item["data"]:
        if "width" in row:
            lines.dash_style(row["linetype"])
        if stroke := row.get("interior"):
            paths = stroke["paths"]
            _need(
                len(paths) <= chartfields.MAX_INTERIOR_PATHS
                and all(len(path) >= 2 for path in paths)
                and sum(map(len, paths)) <= chartfields.MAX_INTERIOR_VERTICES,
                code="r_violin_quantiles",
            )
    return item["data"]


def _key_groups(layer):
    groups = {}
    for series, group, row in zip(layer.series, layer.scale["groups"], layer.rows):
        if index := group["key"]:
            groups.setdefault(index, []).append((series.id, row))
    for index, members in groups.items():
        yield index, members, layer.scale["styles"][index - 1]


def keys(layer):
    for index, members, fallback in _key_groups(layer):
        label = layer.scale["levels"][index - 1]
        colors = {row["fill"] for _, row in members}
        opacity = {row["opacity"] for _, row in members}
        fill = colors.pop() if len(colors) == 1 else fallback["fill"]
        alpha = opacity.pop() if len(opacity) == 1 else fallback["opacity"]
        visible = any(row.get("visible", True) for _, row in members)
        yield (
            (layer.scale["mapping"], label),
            (members[0][0], fill if visible and alpha else "none"),
        )


def region_samples(layer):
    for _, members, original in _key_groups(layer):
        style = dict(
            facecolor=original["fill"],
            fill_opacity=original["opacity"],
            edgecolor=original["colour"],
            linewidth=original["linewidth"],
            linestyle=lines.dash_style(original["linetype"])[0],
        )
        key = dict(members=[sid for sid, _ in members], sample_style=style)
        if "width" in members[0][1] and layer.scale["key_horizontal"] != layer.scale["horizontal"]:
            key["box_orientation"] = "horizontal" if layer.scale["key_horizontal"] else "vertical"
        yield members[0][0], key


readers = lines.readers
verify = lines.verify


def translucent(layer):
    return any(
        0 < row["opacity"] < 1
        or (row.get("dots") and 0 < row["dots"]["alpha"] < 1)
        or (row.get("interior") and 0 < row["interior"]["alpha"] < 1)
        for row in layer.rows
    )


def measure(layer, panel):
    horizontal = layer.scale["horizontal"]

    def point(x, y):
        a, b = (y, x) if horizontal else (x, y)
        return axes.position(layer.axes, panel, "x", a), axes.position(layer.axes, panel, "y", b)

    expected = []
    for series, row in zip(layer.series, layer.rows):
        if row.get("visible") is False:
            continue
        owner = series.gid
        ink = row["colour"]
        face = row["fill"].upper() if row["opacity"] else "NONE"
        if "width" not in row:
            points = [point(x, y) for x, y in zip(row["x"], row["y"], strict=True)]
            expected.append(
                svg.Primitive("polygon", svg.polygon_points(points), (face, ink), owner)
            )
            if stroke := row.get("interior"):
                color = stroke["colour"] if stroke["alpha"] else "NONE"
                for path in stroke["paths"]:
                    vertices = tuple(v for i in path for v in points[i])
                    expected.append(svg.Primitive("line", vertices, (color,), owner))
            continue

        def line(x, y, u, v):
            expected.append(svg.Primitive("line", point(x, y) + point(u, v), (ink,), owner))

        x = row["x"][0]
        values = layer.axes["x" if horizontal else "y"]
        across = layer.axes["y" if horizontal else "x"]
        low, first, middle, last, high = row["y"][::-1] if values.get("invert") else row["y"]
        sign = -1 if across.get("invert") else 1
        if dots := row["dots"]:
            for value in dots["values"]:
                expected.extend(markers.measure(dots, *point(x, value), owner))
        if cap := row["cap"]:
            cap *= sign
            for end in high, low:
                line(x - cap / 2, end, x + cap / 2, end)
        line(x, last, x, high)
        line(x, first, x, low)
        half = sign * row["width"] / 2
        a, b = point(x - half, last)
        c, d = point(x + half, first)
        box = (min(a, c), min(b, d), max(a, c), max(b, d))
        expected.append(svg.Primitive("rect", box, (face, ink), owner))
        line(x - half, middle, x + half, middle)
    return expected


def data_records(layer):
    for series, row in zip(layer.series, layer.rows):
        horizontal = layer.scale["horizontal"] and "width" not in row
        yield series, f"x_{series.id}", row["y" if horizontal else "x"]
        yield series, f"y_{series.id}", row["x" if horizontal else "y"]
        if dots := row.get("dots"):
            yield series, f"outliers_{series.id}", dots["values"]


def dashed_boxes(layer, facts):
    """Only these body polygons and the box swatches at their recorded draw slots."""
    owners = {
        series.gid
        for series, row in zip(layer.series, layer.rows)
        if "width" in row and lines.dash_style(row["linetype"])[0] != "-"
    }
    boxes = []
    if owners:
        boxes = [
            p
            for p in measure(layer, facts["cells"]["panel"])
            if p.kind == "rect" and p.owner in owners
        ]
    slots = set()
    labels = {
        layer.scale["levels"][group["key"] - 1]
        for group, row in zip(layer.scale["groups"], layer.rows)
        if "width" in row and group["key"]
    }
    for guide in facts["guides"]:
        if guide["mapping"] != layer.scale["mapping"]:
            continue
        for label, at in zip(guide["levels"], guide["swatches"]):
            if label in labels and type(at) is int:
                slots.add(guide["span"][0] + at)
    return boxes, slots


def build(layer, sections, marks, names, put):
    for series, row in zip(layer.series, layer.rows):
        key = series.id
        if row.get("visible") is False:
            put(series.gid, visible=False)
        label = names.get(key, "")
        item = dict(
            id=key,
            node=key,
            axes="panel",
            kind="region",
            x=f"x_{key}",
            y=f"y_{key}",
            style=dict(
                facecolor=row["fill"],
                fill_opacity=row["opacity"],
                edgecolor=row["colour"],
                linewidth=row["linewidth"],
                label=label,
            ),
        )
        if "width" in row:
            item["style"]["linestyle"] = lines.dash_style(row["linetype"])[0]
            item["dash_stroke"] = lines.stroke(row["linetype"])["dash_stroke"]
            spec = dict(
                part="summary",
                width=row["width"],
                cap_width=row["cap"],
                median_width_ratio=row["ratio"],
            )
            if layer.scale["horizontal"]:
                spec["orientation"] = "horizontal"
            if dots := row["dots"]:
                pen = markers.style(dots)
                spec["outliers"] = dict(
                    column=f"outliers_{key}",
                    alpha=dots["alpha"],
                    markeredgewidth=pen["markeredgewidth"],
                    markersize=pen["markersize"] * (2 / 3 if dots["shape"] == 20 else 1),
                )
                if not dots["linked"]:
                    spec["outliers"]["color"] = dots["colour"]
                if pen["marker"] != "o":
                    spec["outliers"]["marker"] = next(
                        m for m in markers.profiles(dots) if m["shape"] == pen["marker"]
                    )
            item["quartile_box"] = spec
        else:
            item["region"] = dict(shape="polygon")
            if stroke := row.get("interior"):
                pen = dict(paths=stroke["paths"], alpha=stroke["alpha"])
                if not stroke["linked"]:
                    pen["color"] = stroke["colour"]
                if stroke["linewidth"] is not None:
                    pen["linewidth"] = stroke["linewidth"]
                linestyle, _ = lines.dash_style(stroke["linetype"])
                if linestyle != "-":
                    patterns = lines.stroke(stroke["linetype"])["dash_stroke"]["patterns"]
                    pen["dashes"] = patterns[linestyle]
                item["region"]["interior_lines"] = pen
        for name in [item["x"], item["y"], *([f"outliers_{key}"] if row.get("dots") else [])]:
            sections["column_metadata"][name] = dict(
                label=label or layer.axes["y"]["title"] or "value", result=True
            )
        sections["series"].append(item)


def plan(layer, level, record, at, given):
    prop, value = record["prop"], record["after"]
    group = layer.scale["groups"][level - 1]
    key = {"facecolor": "fill", "edgecolor": "colour", "linewidth": "linewidth"}.get(prop)
    row = layer.rows[level - 1]
    if prop == "linestyle" and "width" in row:
        key = "linetype"
        value = {"-": "solid", **lines.dash_style(row["linetype"])[1]}.get(value)
        if value is None:
            record["reason"] = "r_line_style"
            return
    if prop == "visible" and isinstance(value, bool) and "width" in row:
        key = "visible"
    if key is None:
        record["reason"] = "r_trace_style_unsupported"
    elif key not in {"visible", "linetype"} and (reason := bars.invalid_pen(prop, value)):
        record["reason"] = reason
    else:
        locator = dict(groups=group["groups"], key=group["key"], property=key, value=value)
        if group["key"]:
            locator["key_groups"] = [
                n for g in layer.scale["groups"] if g["key"] == group["key"] for n in g["groups"]
            ]
        record.update(writable=True, locators=[locator])


def helper():
    return "r_layer_distributions.R"


def calls(name, record, at):
    t = record["locators"][0]
    value = _literal(t["value"])
    if t["property"] == "visible":
        value = "TRUE" if t["value"] else "FALSE"
    groups = ", ".join(str(int(g)) for g in t["groups"])
    members = ", ".join(str(int(g)) for g in t.get("key_groups", ()))
    scope = f", c({members})" if members else ""
    return [
        f"{name} <- tavotto_distribution({name}, {record['layer']}L, c({groups}), "
        f"{_literal(t['key'])}, {_literal(t['property'])}, {value}{scope})"
    ]
