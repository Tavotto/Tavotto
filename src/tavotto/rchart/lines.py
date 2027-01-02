"""Ordered paths, lines, steps and point groups, including R copy edits."""

from __future__ import annotations

import math
import re
from typing import TYPE_CHECKING

from . import _diff, _literal, _need, axes, jitter, markers, svg

if TYPE_CHECKING:
    from .layers import Layer

OBJECT = re.compile(r"axes_0\.lines_(\d+)")
_PATTERNS = {"--": "44", ":": "13", "-.": "1343"}
_TYPES = ("solid", "dashed", "dotted", "dotdash", "longdash", "twodash")
_DASHES = ("", "44", "13", "1343", "73", "2262")


def objects(item):
    return "lines", "lines", len(item["scale"]["groups"])


def read(item):
    groups = [[] for _ in item["scale"]["groups"]]
    for row in item["data"]:
        groups[row["level"] - 1].append(row)
    _need(all(groups), "r_missing_values")
    return groups


def keys(layer: Layer):
    scale = layer.scale
    for series, group in zip(layer.series, scale["groups"]):
        if samples := group.get("samples"):
            for sample in samples:
                if sample["glyph"]:
                    yield (sample["mapping"], sample["level"]), (series.id, sample["key"])
        elif key := group["key"]:
            level = scale["levels"][key - 1]
            yield (scale["mapping"], level), (series.id, key)


def readers():
    return svg.polyline, svg.circle, svg.rectangle, svg.polygon


def translucent(layer):
    return any(0 < r["alpha"] < 1 or 0 < r.get("fill_alpha", 0) < 1 for r in layer.rows)


def _location(layer, panel, row):
    return tuple(axes.position(layer.axes, panel, d, row[d]) for d in ("x", "y"))


def _runs(rows):
    run = []
    for row in rows:
        if row["x"] is not None and row["y"] is not None:
            run.append(row)
        else:
            if len(run) > 1:
                yield run
            run = []
    if len(run) > 1:
        yield run


def measure(layer, panel):
    expected = []
    hidden = False
    if layer.kind == "points":
        for row in layer.rows:
            if "observed" in row and (row["x"] is None or row["y"] is None):
                continue
            owner = layer.series[row["level"] - 1].gid
            expected.extend(markers.measure(row, *_location(layer, panel, row), owner))
    else:
        for series, rows, group in zip(layer.series, layer.data, layer.scale["groups"]):
            if group.get("reference") and group.get("visible") is False:
                hidden = True
                continue
            for run in _runs(rows):
                points = tuple(v for row in run for v in _location(layer, panel, row))
                color = run[0]["colour"] if run[0]["alpha"] else "NONE"
                expected.append(svg.Primitive("line", points, (color,), series.gid))
                if heads := group.get("heads_on_segment"):
                    from ..engine.chartarrows import vertices

                    _need(len(points) == 4, "r_line_style")
                    closed = heads["type"] == "closed"
                    fill = heads.get("fill", color).upper() if run[0]["alpha"] else "NONE"
                    for path in vertices(points[:2], points[2:], heads, y_down=True):
                        expected.append(
                            svg.Primitive(
                                "polygon" if closed else "line",
                                svg.polygon_points(path),
                                (fill, color) if closed else (color,),
                                series.gid,
                            )
                        )
    _need(expected or hidden, "r_missing_values")
    return expected


def verify(source, drawn):
    # svglite interleaves groups of points in row order. The model has one
    # selectable artist per group. drawing._compare checks overlapping paint.
    by_group = {}
    for shape in source:
        by_group.setdefault(shape.owner, []).append(shape)
    actual = {}
    for shape in drawn:
        actual.setdefault(shape.owner, []).append(shape)
    if by_group.keys() != actual.keys() or any(
        len(group) != len(actual[key]) or not all(a.matches(b) for a, b in zip(group, actual[key]))
        for key, group in by_group.items()
    ):
        return [_diff("trace")]
    return []


def dash_style(line):
    if line in _TYPES:
        line = _DASHES[_TYPES.index(line)]
    elif line in ("1", "2", "3", "4", "5", "6"):
        line = _DASHES[int(line) - 1]
    if not line:
        return "-", _PATTERNS
    _need(re.fullmatch(r"(?:[1-9a-fA-F]{2}){1,4}", line), "r_line_style")
    choice = "-." if len(line) > 2 else ":" if line.startswith("1") else "--"
    return choice, {**_PATTERNS, choice: line}


def _line(row):
    style, _ = dash_style(row["linetype"])
    return dict(
        color=row["colour"], alpha=row["alpha"], linewidth=row["linewidth"], linestyle=style
    )


def stroke(linetype, cap="butt", join="round"):
    _, patterns = dash_style(linetype)
    cap = {"square": "projecting"}.get(cap, cap)
    return dict(
        line_cap=cap,
        line_join={"mitre": "miter"}.get(join, join),
        dash_stroke=dict(
            capstyle=cap,
            patterns={k: [int(c, 16) * 4 / 3 for c in digits] for k, digits in patterns.items()},
        ),
    )


def _reference_columns(key, ref):
    if "slope" in ref:
        return f"slope_{key}", f"intercept_{key}"
    return (f"reference_{key}",) * 2


def data_records(layer):
    for series, rows, group in zip(layer.series, layer.data, layer.scale["groups"]):
        if ref := group.get("reference"):
            x, y = _reference_columns(series.id, ref)
            if "slope" in ref:
                yield series, x, [ref["slope"]]
                yield series, y, [ref["intercept"]]
            else:
                yield series, x, [next(iter(ref.values()))]
            continue
        for dim, key in (("x", "x"), ("y", "value")):
            values = [r.get("observed", r)[dim] for r in rows]
            yield series, f"{key}_{series.id}", [v if v is not None else "" for v in values]


def build(layer, sections, marks, names, put):
    point = layer.kind == "points"
    order = layer.row_order() if point else {}
    for series, rows, group in zip(layer.series, layer.data, layer.scale["groups"]):
        key = series.id
        x, y = f"x_{key}", f"value_{key}"
        if ref := group.get("reference"):
            x, y = _reference_columns(key, ref)
        styles = [markers.style(row) if point else _line(row) for row in rows]
        _need(all(s == styles[0] for s in styles), "r_line_style")
        label = names.get(key, "")
        sections["column_metadata"][y] = dict(
            label=label or layer.axes["y"]["title"] or "value", result=True
        )
        item = dict(
            id=key,
            axes="panel",
            node=key,
            x=x,
            y=y,
            kind="scatter" if point else "line",
            style=dict(styles[0], label=label),
        )
        if point:
            item["marker_geometry"] = markers.profiles(rows[0])
            jitter.offsets(item, rows)
            if order:
                item["row_order"] = order[key]
            if group.get("links"):
                source = layer.series[group["head"] - 1].id
                if source != key:
                    item["style_sources"] = {k: source for k in group["links"]}
                    for prop in group["links"]:
                        del item["style"][prop]
        else:
            item.update(stroke(rows[0]["linetype"], layer.scale["cap"], layer.scale["join"]))
            if ref := group.get("reference"):
                item["reference_line"] = ref
                if group.get("visible") is False:
                    put(series.gid, visible=False)
            if heads := group.get("heads_on_segment"):
                item["segment_heads"] = heads
            if any(row["x"] is None or row["y"] is None for row in rows):
                item.update(missing_rows="break", separate_strokes=True)
        for prop, head in group.get("heads", {}).items():
            source = layer.series[head - 1].id
            if key != source and prop in item["style"]:
                item.setdefault("style_sources", {})[prop] = source
                del item["style"][prop]
        sections["series"].append(item)


def sample_styles(layer):
    """Only the mapped channels of a separate guide follow its representative."""
    for series, group in zip(layer.series, layer.scale["groups"]):
        for sample in group.get("samples", ()):
            if not (glyph := sample["glyph"]):
                continue
            if "shape" in glyph:
                style = markers.style(glyph)
                style["linewidth"] = style.pop("markeredgewidth")
            else:
                style = _line(glyph)
            detached = {k: v for k, v in style.items() if k not in sample["fields"]}
            yield (series.id, sample["mapping"]), detached


def plan(layer, level, record, at, given):
    point = layer.kind == "points"
    rows = layer.data[level - 1]
    row = rows[0]
    prop, value = record["prop"], record["after"]
    style = {"color": "colour", "alpha": "alpha"}
    groups = layer.scale["groups"]
    target = groups[level - 1]
    if target.get("reference") and isinstance(value, bool):
        style["visible"] = "visible"
    if point:
        style.update(marker="shape", markersize="size")
        if row["shape"] >= 21:
            if not markers.style(row)["markeredgewidth"]:
                style["color"] = "fill"
            else:
                # The outline follows color. An independent markeredgecolor
                # would leave two values for the one colour field on reopen.
                style["markerfacecolor"] = "fill"
    else:
        style.update(linewidth="linewidth", linestyle="linetype")
    column = style.get(prop)
    if column is None:
        record["reason"] = "r_trace_style_unsupported"
        return
    if column in ("colour", "fill"):
        if not (isinstance(value, str) and re.fullmatch(r"#[0-9A-Fa-f]{6}", value)):
            record["reason"] = "r_colour_unrecognised"
            return
    elif column == "shape":
        value = markers.choices(row["shape"]).get(value)
        if value is None:
            record["reason"] = "r_shape_unrecognised"
            return
    elif column == "linetype":
        segment = layer.scale["groups"][level - 1].get("heads_on_segment", {})
        if segment.get("type") == "closed" and value != "-":
            record["reason"] = "r_line_style"
            return
        value = {"-": "solid", **dash_style(row["linetype"])[1]}.get(value)
        if value is None:
            record["reason"] = "r_line_style"
            return
    elif column != "visible" and not (
        type(value) in (int, float)
        and math.isfinite(value)
        and (0 <= value <= 1 if column == "alpha" else value > 0)
        and (column != "size" or all(value > markers.pen(r) for r in rows))
    ):
        record["reason"] = "r_width_unrecognised"
        return
    location = dict(groups=target["groups"], key=target["key"])
    if samples := target.get("samples"):
        sample = next((s for s in samples if prop in s["fields"]), None)
        location["key"] = sample["key"] if sample else None
        if sample:
            location["guide"] = sample["mapping"]
    if head := target.get("heads", {}).get(prop):
        members = [
            (s, g) for s, g in zip(layer.series, groups) if g.get("heads", {}).get(prop) == head
        ]
        record["affected"] = [s.gid for s, _ in members]
        location["groups"] = sorted({v for _, g in members for v in g["groups"]})
    elif prop in target.get("links", ()):
        members = [(s, g) for s, g in zip(layer.series, groups) if g.get("head") == target["head"]]
        record["affected"] = [s.gid for s, _ in members]
        location["groups"] = sorted({v for _, g in members for v in g["groups"]})
    elif "rows" in target:
        location["rows"] = target["rows"]
    record["locators"] = [
        dict(location, property=column, value=value, solid_fill=point and row["shape"] in (19, 20))
    ]
    record["writable"] = True


def helper():
    return "r_layer_lines.R"


def calls(name, record, at):
    target = record["locators"][0]
    value = _literal(target["value"])
    if target["property"] == "visible":
        value = "TRUE" if target["value"] else "FALSE"
    groups = ", ".join(str(int(group)) for group in target["groups"])
    rows = ""
    if "rows" in target:
        rows = ", rows = c(" + ", ".join(str(int(i)) for i in target["rows"]) + ")"
    if "guide" in target:
        rows += f", guide = {int(target['guide'])}L"
    return [
        f"{name} <- tavotto_trace({name}, layer = {record['layer']}L, "
        f"groups = c({groups}), key = {_literal(target['key'])}, "
        f"property = {_literal(target['property'])}, value = {value}, "
        f"solid_fill = {'TRUE' if target['solid_fill'] else 'FALSE'}{rows})"
    ]
