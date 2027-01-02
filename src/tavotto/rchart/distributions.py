"""A fitted violin boundary or one source-supplied box summary per object."""

from __future__ import annotations

import re

from . import _literal, _need, axes, bars, lines, markers, svg

OBJECT = re.compile(r"axes_0\.fill_(\d+)")


def objects(item):
    return "collections", "fill", len(item["data"])


def read(item):
    scale = item["scale"]
    _need(not scale["notch"], code="r_box_notch")
    _need(not scale["quantiles"], code="r_violin_quantiles")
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
        0 < row["opacity"] < 1 or (row.get("dots") and 0 < row["dots"]["alpha"] < 1)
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
            continue

        def line(x, y, u, v):
            expected.append(svg.Primitive("line", point(x, y) + point(u, v), (ink,), owner))

        x = row["x"][0]
        low, first, middle, last, high = row["y"]
        if dots := row["dots"]:
            for value in dots["values"]:
                expected.extend(markers.measure(dots, *point(x, value), owner))
        if cap := row["cap"]:
            for end in high, low:
                line(x - cap / 2, end, x + cap / 2, end)
        line(x, last, x, high)
        line(x, first, x, low)
        half = row["width"] / 2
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
        for name in [item["x"], item["y"], *([f"outliers_{key}"] if row.get("dots") else [])]:
            sections["column_metadata"][name] = dict(
                label=label or layer.axes["y"]["title"] or "value", result=True
            )
        sections["series"].append(item)


def plan(layer, level, record, at, given):
    prop, value = record["prop"], record["after"]
    group = layer.scale["groups"][level - 1]
    key = {"facecolor": "fill", "edgecolor": "colour", "linewidth": "linewidth"}.get(prop)
    if prop == "visible" and isinstance(value, bool) and "width" in layer.rows[level - 1]:
        key = "visible"
    if key is None:
        record["reason"] = "r_trace_style_unsupported"
    elif key != "visible" and (reason := bars.invalid_pen(prop, value)):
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
