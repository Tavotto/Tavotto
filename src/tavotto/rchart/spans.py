"""Rectangle annotations with one or more ends at a panel boundary."""

import re

from . import axes, bands, bars, svg

OBJECT = re.compile(r"axes_0\.fill_(\d+)")
readers = bars.readers
verify = bars.verify
helper = bands.helper
calls = bands.calls


def objects(item):
    return "collections", "fill", len(item["data"])


def keys(layer):
    return ()


def read(item):
    def columns(row):
        if row["edges"]:
            return row["x"], row["y"]
        # A vector annotation can mix ordinary and unbounded rectangles.
        (left, right), (low, high) = row["x"], row["y"]
        return [left, right, right, left], [low, low, high, high]

    return [columns(row) for row in item["data"]]


def translucent(layer):
    return any(row["opacity"] < 1 for row in layer.rows)


def measure(layer, panel):
    def positions(dim, row):
        limits = layer.axes[dim]["limits"]
        points = list(row[dim])
        for i, end in enumerate(("min", "max")):
            if dim + end in row["edges"]:
                points.append(limits[i])
        return sorted(axes.position(layer.axes, panel, dim, v) for v in points)

    expected = []
    for owner, row in zip(layer.series, layer.rows):
        left, right = positions("x", row)
        top, bottom = positions("y", row)
        edge = row["edge"] if row["width"] and (row["opaque_edge"] or row["opacity"]) else None
        fill = row["fill"].upper() if row["opacity"] else "NONE"
        expected.append(svg.Primitive("rect", (left, top, right, bottom), (fill, edge), owner.gid))
    return expected


def data_records(layer):
    for owner, (xs, ys) in zip(layer.series, layer.data):
        yield owner, f"x_{owner.id}", xs
        yield owner, f"y_{owner.id}", ys


def build(layer, sections, marks, names, put):
    for owner, row in zip(layer.series, layer.rows):
        key = owner.id
        style = dict(
            facecolor=row["fill"],
            edgecolor=row["edge"],
            linewidth=row["width"],
        )
        if row["opaque_edge"] and row["opacity"] != 1:
            style["fill_opacity"] = row["opacity"]
        else:
            style["alpha"] = row["opacity"]
        region = dict(shape="polygon")
        if row["edges"]:
            region = dict(shape="panel_span", panel_edges=row["edges"])
        sections["series"].append(
            dict(
                id=key,
                node=key,
                kind="region",
                axes="panel",
                x=f"x_{key}",
                y=f"y_{key}",
                style=style,
                region=region,
            )
        )


def plan(layer, level, record, at, given):
    prop, value = record["prop"], record["after"]
    if prop not in ("facecolor", "edgecolor", "linewidth", "alpha"):
        record["reason"] = "r_trace_style_unsupported"
        return
    if prop != "alpha" and (reason := bars.invalid_pen(prop, value)):
        record["reason"] = reason
        return
    row = layer.rows[level - 1]
    pen = prop in ("edgecolor", "linewidth")
    if pen and not row["width"]:
        other = "edgecolor" if prop == "linewidth" else "linewidth"
        if (record["object"], other) not in given:
            record["reason"] = "r_edge_not_drawn"
            return
    loc = dict(groups=[], key=None, row=level, pen=pen, value=value)
    targets = [loc]
    if prop == "alpha" and row["width"]:
        targets.append(dict(loc, pen=True))
    record.update(writable=True, locators=targets)
