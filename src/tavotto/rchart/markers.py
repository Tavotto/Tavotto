"""Point sizes, symbol profiles and paint in the graphics device's big points."""

from __future__ import annotations

import math

from . import _need, svg

_OPEN = {"s": 0, "o": 1, "^": 2, "+": 3, "x": 4, "D": 5, "v": 6}
_SOLID = {"s": 15, "o": 16, "^": 17, "D": 18}
_FILLED = {"o": 21, "s": 22, "D": 23, "^": 24, "v": 25}
# The equilateral symbol and a circle of the nominal diameter have equal area.
_TRIANGLE = math.sqrt(4 * math.pi / (3 * math.sqrt(3)))


def choices(code):
    if code < 7:
        return _OPEN
    if code in (19, 20):
        return {**_FILLED, "o": code}
    return _SOLID if code < 19 else _FILLED


def marker(code):
    return next(name for name, shape in choices(code).items() if shape == code)


def pen(row):
    return row["stroke"] * (96 / 25.4 / 2) * 0.75


def diameter(row):
    # gg_par adds half the device stroke to the nominal size, even for
    # symbols such as pch 16 that never draw a separate outline.
    return row["size"] * (72.27 / 25.4) * 0.75 + pen(row)


def _profile(name, code):
    width = height = 1.0
    dy = 0.0
    if code in (2, 6, 17, 24, 25):
        width = _TRIANGLE * math.sqrt(3) / 2
        height = 0.75 * _TRIANGLE
        dy = _TRIANGLE / 8 * (1 if name == "^" else -1)
    elif code in (3, 5):
        width = height = math.sqrt(2)
    elif code == 20:
        width = height = 2 / 3
    elif code == 22:
        width = height = math.sqrt(math.pi) / 2
    elif code == 23:
        width = height = math.sqrt(math.pi / 2)
    return dict(
        shape=name, width=width, height=height, offset_y=dy, stroke_cap="round", stroke_join="round"
    )


def profiles(row):
    return [_profile(k, v) for k, v in choices(row["shape"]).items()]


def style(row):
    code = row["shape"]
    edge = code < 21 or row.get("edge_ink", row["alpha"])
    outline = pen(row) if edge and not 15 <= code <= 18 else 0
    result = dict(
        marker=marker(code),
        markersize=diameter(row),
        color=row["colour"],
        markeredgewidth=outline,
        alpha=row["alpha"],
    )
    if code < 7:
        result["markerfacecolor"] = "none"
    elif code >= 21:
        if not outline:
            result.update(color=row["fill"], alpha=row["fill_alpha"])
        else:
            _need(row["fill_alpha"] in (0, row["alpha"]), "r_translucent_colour")
            result["markerfacecolor"] = (
                row["fill"] if row.get("fill_ink", row["fill_alpha"]) else "none"
            )
    return result


def measure(row, x, y, owner):
    code = row["shape"]
    name = marker(code)
    profile = _profile(name, code)
    size = diameter(row)
    dx = size * profile["width"] / 2
    dy = size * profile["height"] / 2
    y -= size * profile["offset_y"]
    paint = style(row)
    edge = row["colour"] if paint["markeredgewidth"] and paint["alpha"] else None
    face = paint.get("markerfacecolor", paint["color"]) if paint["alpha"] else "NONE"
    colors = face.upper(), edge
    if name == "o":
        yield svg.Primitive("circle", (x, y, dx), colors, owner)
    elif name == "s":
        yield svg.Primitive("rect", (x - dx, y - dy, x + dx, y + dy), colors, owner)
    elif name in ("+", "x"):
        for sign in (1, -1):
            w, h = (dx, sign * dy) if name == "x" else ((dx, 0) if sign == 1 else (0, dy))
            yield svg.Primitive("line", (x - w, y + h, x + w, y - h), (edge or "NONE",), owner)
    else:
        if name == "D":
            points = [(x - dx, y), (x, y - dy), (x + dx, y), (x, y + dy)]
        else:
            h = dy if name == "^" else -dy
            points = [(x, y - h), (x + dx, y + h), (x - dx, y + h)]
        yield svg.Primitive("polygon", svg.polygon_points(points), colors, owner)
