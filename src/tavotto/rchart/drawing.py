"""Compare visible paint, individual marks and their stacking order, regardless of geometry."""

from __future__ import annotations

import math
import re
from collections import defaultdict
from itertools import chain, product
from xml.etree import ElementTree as ET

from . import TOLERANCE_PT, _diff, _need
from .svg import (
    _SVG,
    _box,
    _corners,
    _default_fill,
    _default_stroke,
    _edge,
    _fill,
    _items,
    _look,
    _numbers,
    _style,
    _text,
    _word,
    background,
    circle,
    dashed_rectangle,
    point_distance,
    polygon,
    polyline,
)
from .text import _placed


def segments(svg: str, legend_left: float) -> list:
    """Every straight axis-parallel stroke as it shows: (colour, direction, position,
    from, to, width), after clipping.

    Covers grid lines, panel border, axis lines and tick marks of both drawings.
    """
    root = ET.fromstring(svg.encode("utf-8"))
    default = _default_stroke(root)
    found = []
    parents = {child: node for node in root.iter() for child in node}
    areas = {
        node.get("id"): [b for b in (_box(shape) for shape in node) if b]
        for node in root.iter(_SVG + "clipPath")
    }

    def clips(node):
        while node is not None:
            used = re.match(r"url\(#(.+)\)", node.get("clip-path") or "")
            yield from areas.get(used[1], []) if used else []
            node = parents.get(node)

    def add(node, shape, points):
        x0, y0, x1, y1 = points
        color = _edge(shape, default)
        if color in (None, "NONE") or min(x0, x1) >= legend_left:
            return
        if (x0, y0) == (x1, y1) and (
            shape.tag in (_SVG + "line", _SVG + "polyline")
            or (
                shape.tag == _SVG + "path"
                and (node.tag == _SVG + "use" or node.get("d", "").count("M") == 1)
                and polyline(shape, None, default) is not None
            )
        ):
            # A solid, open, single segment with coincident endpoints draws
            # nothing with a butt cap. Round and square caps still leave ink.
            def inherited(name, fallback):
                item = node
                value = _word(shape, name)
                while item is not None:
                    value = value or _word(item, name) or item.get(name)
                    if value == "initial":
                        # The native SVG wrapper resets these to their CSS initial values.
                        return "butt" if name == "stroke-linecap" else "none"
                    if value and value != "inherit":
                        return value
                    item, value = parents.get(item), None
                return fallback

            cap = inherited("stroke-linecap", "round" if default else "butt")
            if cap == "butt" and inherited("stroke-dasharray", "none") == "none":
                return
        width = float(_style(shape, "stroke-width") or (0.75 if default else 1.0))
        if abs(y0 - y1) < 1e-3:
            direction, at, ends, across = "y", y0, sorted((x0, x1)), 1
        elif abs(x0 - x1) < 1e-3:
            direction, at, ends, across = "x", x0, sorted((y0, y1)), 0
        else:
            return
        low, high = at - width / 2, at + width / 2
        for box in clips(node):
            low, high = max(low, box[across]), min(high, box[across + 2])
            along = 1 - across
            ends = [max(ends[0], box[along]), min(ends[1], box[along + 2])]
        if high - low > 1e-3 and ends[1] >= ends[0]:
            found.append((color, direction, (low + high) / 2, ends[0], ends[1], high - low))

    for node, shape in _items(root):
        if line := polyline(shape, None, default):
            if len(line.points) == 4:
                add(node, shape, line.points)
        elif node.tag in (_SVG + "rect", _SVG + "use", _SVG + "path"):
            # A standalone SVG path defaults to a black fill. Only explicit
            # fill:none and a closed perimeter can represent an empty box.
            fill = _style(shape, "fill")
            if fill not in (None, "NONE") or (fill is None and node.tag == _SVG + "path"):
                continue
            box = _box(shape)
            if box and box[0] > 0:  # the page's own outline is not part of the axes
                x0, y0, x1, y1 = box
                for side in (
                    (x0, y0, x1, y0),
                    (x0, y1, x1, y1),
                    (x0, y0, x0, y1),
                    (x1, y0, x1, y1),
                ):
                    add(node, shape, side)
    shown = [s for i, s in enumerate(found) if not any(_covers(t, s) for t in found[i + 1 :])]
    return _merged(shown)


def painted(svg: str, legend_left: float) -> list:
    """Filled rectangles and axis-parallel strokes as (x0, y0, x1, y1, colour), in paint order.

    A stroke counts with its width and with what its cap adds past the ends, so
    two drawings of the same lines differ here when a cap or the order differs.
    """
    root = ET.fromstring(svg.encode("utf-8"))
    stroke_default, fill_default = _default_stroke(root), _default_fill(root)
    cap_default = "ROUND" if stroke_default else "BUTT"
    parents = {child: node for node in root.iter() for child in node}
    areas = {
        node.get("id"): [b for b in (_box(shape) for shape in node) if b]
        for node in root.iter(_SVG + "clipPath")
    }
    found = []

    def add(node, color, box):
        x0, y0, x1, y1 = box
        at = node
        while at is not None:
            used = re.match(r"url\(#(.+)\)", at.get("clip-path") or "")
            for c0, d0, c1, d1 in areas.get(used[1], []) if used else []:
                x0, y0, x1, y1 = max(x0, c0), max(y0, d0), min(x1, c1), min(y1, d1)
            at = parents.get(at)
        x1 = min(x1, legend_left)
        if x1 > x0 and y1 > y0:
            found.append((x0, y0, x1, y1, color))

    def line(node, points, color, width, cap):
        x0, y0, x1, y1 = points
        half = width / 2
        # a round end is taken as two steps, so it differs from a square one at the corners
        ends = {"BUTT": [(0.0, half)], "ROUND": [(0.7 * half, half), (half, 0.7 * half)]}
        for past, wide in ends.get(cap, [(half, half)]):
            if abs(y0 - y1) < 1e-3:
                add(node, color, (min(x0, x1) - past, y0 - wide, max(x0, x1) + past, y0 + wide))
            elif abs(x0 - x1) < 1e-3:
                add(node, color, (x0 - wide, min(y0, y1) - past, x0 + wide, max(y0, y1) + past))

    for node, shape in _items(root):
        trace = polyline(shape, None, stroke_default)
        box = _box(shape)
        if not box and (not trace or len(trace.points) != 4):
            continue
        stroke = _edge(shape, stroke_default)
        width = float(_style(shape, "stroke-width") or (0.75 if stroke_default else 1.0))
        cap = (_word(shape, "stroke-linecap") or cap_default).upper()
        join = (_word(shape, "stroke-linejoin") or "ROUND").upper()
        stroked = stroke not in (None, "NONE") and width > 0
        if stroked:
            stroke += _look(shape, "stroke")
        if trace:
            if stroked:
                line(node, trace.points, stroke, width, cap)
            continue
        if (color := _fill(shape, fill_default)) != "NONE":
            add(node, color + _look(shape, "fill"), box)
        if stroked:
            x0, y0, x1, y1 = box
            for side in ((x0, y0, x1, y0), (x0, y1, x1, y1), (x0, y0, x0, y1), (x1, y0, x1, y1)):
                corner = "SQUARE" if join.startswith("MIT") else "ROUND"
                line(node, side, stroke, width, corner)
    return found


def _unlike(theirs: list, mine: list) -> list:
    """Areas wider and taller than the tolerance where the two drawings show other colours."""

    def cuts(low, high):
        values = sorted({r[i] for r in theirs + mine for i in (low, high)})
        return [(a, b) for a, b in zip(values, values[1:]) if b - a > TOLERANCE_PT]

    def top(rects, x, y):
        for x0, y0, x1, y1, color in reversed(rects):
            if x0 < x < x1 and y0 < y < y1:
                return color
        return "#FFFFFF"

    found = []
    for x0, x1 in cuts(0, 2):
        column = [r for r in theirs if r[0] < (x0 + x1) / 2 < r[2]]
        other = [r for r in mine if r[0] < (x0 + x1) / 2 < r[2]]
        for y0, y1 in cuts(1, 3):
            x, y = (x0 + x1) / 2, (y0 + y1) / 2
            want, got = top(column, x, y), top(other, x, y)
            if want != got:
                found.append((want, got, x, y))
    return found


def _covers(top: tuple, under: tuple) -> bool:
    """Whether a stroke drawn later hides an earlier one of another colour."""
    color, direction, at, start, end, width = top
    return (
        color != under[0]
        and direction == under[1]
        and abs(at - under[2]) + under[5] / 2 <= width / 2 + 0.02
        and start <= under[3] + 0.5
        and end >= under[4] - 0.5
    )


def _merged(strokes: list) -> list:
    """Strokes of one colour lying over each other show as one, wider stroke."""
    out: list = []
    for stroke in sorted(strokes):
        color, direction, at, start, end, width = stroke
        for i, (c, d, other, s, e, w) in enumerate(out):
            if (c, d) != (color, direction) or max(abs(s - start), abs(e - end)) > 0.5:
                continue
            low = min(at - width / 2, other - w / 2)
            high = max(at + width / 2, other + w / 2)
            if high - low < width + w - 1e-3:
                out[i] = (c, d, (low + high) / 2, s, e, high - low)
                break
        else:
            out.append(stroke)
    return out


def _dashes(shape):
    values = _numbers(_word(shape, "stroke-dasharray") or "")
    if values:
        values.insert(0, float(_word(shape, "stroke-dashoffset") or 0))
    return tuple(values)


def _measure_text(label: dict, measurements) -> None:
    entry = next(measurements, None)
    _need(isinstance(entry, tuple) and len(entry) == 2 and entry[0] == label, code="r_label_layout")
    if (ink := entry[1]) is not None:
        _need(
            isinstance(ink, tuple)
            and len(ink) == 2
            and all(type(v) in (int, float) and math.isfinite(v) for v in ink),
            code="r_label_layout",
        )
        label["ink"] = ink


def display(svg: str, *, text_metrics=None, text_clips=False, keep_covered=False) -> list:
    """What a drawing paints, in paint order, including the vertices of data marks.

    An outline is its four strokes, so a border drawn as one rectangle and one
    drawn as four lines read alike. What a later opaque box or stroke hides
    altogether is left out, as is white paint with nothing under it.

    For data labels, supply (text landmark, (ascent, descent) or None) for
    every nonblank SVG text in order. On redraw the texts can move in the
    paint stack: match each to its original before using the measurements.
    """
    root = ET.fromstring(svg.encode("utf-8"))
    stroke_default, fill_default = _default_stroke(root), _default_fill(root)
    if keep_covered and root.get("class") == "svglite":
        # A separately extracted guide keeps the device class on its root.
        stroke_default, fill_default = "#000000", "NONE"
    cap_default = "ROUND" if stroke_default else "BUTT"
    parents = {child: node for node in root.iter() for child in node}
    areas = {
        node.get("id"): [b for b in (_box(shape) for shape in node) if b]
        for node in root.iter(_SVG + "clipPath")
    }
    found = []

    def clipped(node, box):
        x0, y0, x1, y1 = box
        while node is not None:
            used = re.match(r"url\(#(.+)\)", node.get("clip-path") or "")
            for c0, d0, c1, d1 in areas.get(used[1], []) if used else []:
                x0, y0, x1, y1 = max(x0, c0), max(y0, d0), min(x1, c1), min(y1, d1)
            node = parents.get(node)
        return (x0, y0, x1, y1) if x1 - x0 > 1e-3 and y1 - y0 > 1e-3 else None

    measurements = iter(text_metrics) if text_metrics is not None else None
    if measurements is not None or text_clips:
        frame = _numbers(root.get("viewBox", ""))
        _need(len(frame) == 4, code="r_label_layout")
        x, y, w, h = frame
        page = x, y, x + w, y + h
    else:
        page = None

    stroke_groups = {}

    def group(node, paint):
        # An SVG path covers the union of its subpaths in one coat of ink.
        # Keep the original node's identity when _items splits its geometry.
        if "@" in paint:
            return {"stroke_group": stroke_groups.setdefault(node, len(stroke_groups))}
        return {}

    def stroke(node, points, paint, width, cap, corner=False, dashes=()):
        x0, y0, x1, y1 = points
        half = width / 2
        past = 0.0 if cap == "BUTT" else half
        if abs(y0 - y1) < 1e-3:
            box = (min(x0, x1) - past, y0 - half, max(x0, x1) + past, y0 + half)
        elif abs(x0 - x1) < 1e-3:
            box = (x0 - half, min(y0, y1) - past, x0 + half, max(y0, y1) + past)
        else:
            return False
        if box := clipped(node, box):
            # how an end looks matters only where clipping leaves it
            ends = (box[0] < min(x0, x1) - 0.05, box[1] < min(y0, y1) - 0.05)
            ends += (box[2] > max(x0, x1) + 0.05, box[3] > max(y0, y1) + 0.05)
            along = ends[0::2] if abs(y0 - y1) < 1e-3 else ends[1::2]
            found.append(
                dict(
                    kind="stroke",
                    paint=paint,
                    box=box,
                    cap=cap if any(along) else "",
                    corner=corner,
                    dashes=dashes,
                    **group(node, paint),
                )
            )
        return True

    for node, shape in _items(root):
        if node.tag == _SVG + "text":
            if "".join(node.itertext()).strip():
                label = _text(node)
                if measurements is not None:
                    _measure_text(label, measurements)
                if page is not None:
                    # The page itself is the implicit clip. An empty intersection
                    # still describes a text that must be present and match.
                    label["clip"] = clipped(node, page) or ()
                found.append(dict(label, kind="text"))
            continue
        if shape.tag.removeprefix(_SVG) not in (
            "rect",
            "path",
            "line",
            "polyline",
            "circle",
            "polygon",
            "use",
        ):
            continue
        color = _edge(shape, stroke_default)
        width = float(_style(shape, "stroke-width") or (0.75 if stroke_default else 1.0))
        cap = (_word(shape, "stroke-linecap") or cap_default).upper()
        join = (_word(shape, "stroke-linejoin") or "ROUND").upper()
        stroked = color not in (None, "NONE") and width > 0
        if stroked:
            color += _look(shape, "stroke")
        fill = _fill(shape, fill_default)
        if fill != "NONE":
            fill += _look(shape, "fill")
        trace = polyline(shape, fill_default, stroke_default)
        if (
            trace
            and len(trace.points) == 4
            and (
                not stroked or stroke(node, trace.points, color, width, cap, dashes=_dashes(shape))
            )
        ):
            continue
        mark = (
            trace
            or circle(shape, fill_default, stroke_default)
            or polygon(shape, fill_default, stroke_default)
            or (stroked and dashed_rectangle(shape, fill_default, stroke_default))
        )
        if mark:
            points = mark.points
            if mark.kind == "circle":
                x, y, r = points
                xs, ys = (x - r, x + r), (y - r, y + r)
            else:
                xs, ys = points[::2], points[1::2]
            half = width / 2 if stroked else 0
            box = min(xs) - half, min(ys) - half, max(xs) + half, max(ys) + half
            if trace and len(points) == 4:
                fill = "NONE"  # a single open segment encloses no area
            if (stroked or fill != "NONE") and (inside := clipped(node, box)):
                found.append(
                    dict(
                        kind=mark.kind,
                        points=points,
                        box=inside,
                        paint=f"{fill}/{color if stroked else 'NONE'}",
                        cap=cap if stroked and (trace or mark.dashed) else "",
                        join=join if stroked and len(points) > 4 else "",
                        width=width if stroked else 0,
                        dashes=_dashes(shape) if stroked else (),
                        **(group(node, color) if trace and stroked else {}),
                    )
                )
            continue
        box = _box(shape)
        if not box:
            if shape.get("d") or shape.get("points") or shape.tag == _SVG + "use":
                found.append(dict(kind="other", paint=shape.tag, box=(0.0, 0.0, 0.0, 0.0)))
            continue
        x0, y0, x1, y1 = box
        if fill != "NONE":
            if inside := clipped(node, (x0, y0, x1, y1)):
                found.append(dict(kind="fill", paint=fill, box=inside))
        if stroked:
            corner = "SQUARE" if join.startswith("MIT") else "ROUND"
            for side in ((x0, y0, x1, y0), (x0, y1, x1, y1), (x0, y0, x0, y1), (x1, y0, x1, y1)):
                stroke(node, side, color, width, corner, True, _dashes(shape))
    if measurements is not None:
        end = object()
        _need(next(measurements, end) is end, code="r_label_layout")
    return found if keep_covered else _showing(found)


def _showing(found: list) -> list:
    """``found`` without what nobody can see."""

    def within(a, b):
        return all(x >= y - 0.05 for x, y in zip(a[:2], b[:2])) and all(
            x <= y + 0.05 for x, y in zip(a[2:], b[2:])
        )

    shown = []
    for i, mark in enumerate(found):
        if mark["kind"] in ("fill", "stroke") and any(
            over["kind"] in ("fill", "stroke")
            and "@" not in over["paint"]
            and "~" not in over["paint"]
            and within(mark["box"], over["box"])
            for over in found[i + 1 :]
        ):
            continue
        if (
            mark["kind"] != "text"
            and mark["paint"] == "#FFFFFF"
            and not any(
                under.get("paint") != "#FFFFFF" and _overlap(under, mark) for under in shown
            )
        ):
            continue
        shown.append(mark)
    return shown


def _clip_text(points, box):
    """Intersect a rotated label with the four half-planes of its clip."""
    if not box:
        return []
    for i, edge in enumerate(box):
        axis, direction = i % 2, 1 if i < 2 else -1
        inside = []
        previous = points[-1]
        before = direction * (previous[axis] - edge)
        for point in points:
            after = direction * (point[axis] - edge)
            if (before < 0) != (after < 0):
                t = before / (before - after)
                inside.append(tuple(a + t * (b - a) for a, b in zip(previous, point)))
            if after >= 0:
                inside.append(point)
            previous, before = point, after
        if not inside:
            return []
        points = inside
    # Touching the boundary with a single point or line leaves no ink.
    x, y = points[0]
    area = sum((u - x) * (b - y) - (v - y) * (a - x) for (u, v), (a, b) in zip(points, points[1:]))
    return points if abs(area) > 1e-9 else []


def _corners_of(mark: dict) -> list:
    """The corners of what a mark covers; a text's from its anchor and its width."""
    if mark["kind"] != "text":
        x0, y0, x1, y1 = mark["box"]
        return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    size = mark["size"]
    width = mark["width"] or 0.5 * size * len(mark["text"])
    left = -width * {"center": 0.5, "right": 1.0}.get(mark["align"], 0.0)
    turned = math.radians(mark["angle"])
    along, up = (math.cos(turned), -math.sin(turned)), (-math.sin(turned), -math.cos(turned))
    # Without a measurement keep the original capital-height estimate.
    ascent, descent = mark.get("ink") or (0.7 * size, 0.0)
    points = [
        (mark["x"] + a * along[0] + u * up[0], mark["y"] + a * along[1] + u * up[1])
        for a, u in (
            (left, -descent),
            (left + width, -descent),
            (left + width, ascent),
            (left, ascent),
        )
    ]
    return _clip_text(points, mark["clip"]) if "clip" in mark else points


def _overlap(one: dict, other: dict, depth: float = 0.25) -> bool:
    """Whether two marks cover common ground, deeper than rounding would."""
    a, b = _corners_of(one), _corners_of(other)
    if not a or not b:
        return False
    for shape, mark in ((a, one), (b, other)):
        # For a rectangle the last edge is parallel to the second. After
        # clipping it can define a separate axis of its own.
        following = shape[1:]
        if "clip" in mark:
            following.append(shape[0])
        for (x0, y0), (x1, y1) in zip(shape, following):
            length = math.hypot(x1 - x0, y1 - y0)
            if length < 1e-9:
                continue
            axis = ((y0 - y1) / length, (x1 - x0) / length)
            first = [x * axis[0] + y * axis[1] for x, y in a]
            second = [x * axis[0] + y * axis[1] for x, y in b]
            common = min(max(first), max(second)) - max(min(first), min(second))
            thinnest = min(max(first) - min(first), max(second) - min(second))
            if common <= min(depth, 0.9 * thinnest):
                return False
    return True


def _apart(want: dict, got: dict):
    """How far two marks of one look are from each other; None when they are not one."""
    if want["kind"] != got["kind"]:
        return None
    if want["kind"] == "text":
        got = _placed(got, want)
        same = all(want[k] == got[k] for k in ("text", "face", "outline"))
        same = same and str(want["color"]).lower() == str(got["color"]).lower()
        same = same and str(want["family"]).lower() == str(got["family"]).lower()
        same = same and abs(want["size"] - got["size"]) <= 0.05
        same = same and abs((got["angle"] - want["angle"] + 180) % 360 - 180) <= 0.1
        off = max(abs(got["x"] - want["x"]), abs(got["y"] - want["y"]))
        if "clip" in want or "clip" in got:
            if not same or off > TOLERANCE_PT or "clip" not in want or "clip" not in got:
                return None
            before, after = want["clip"], got["clip"]
            if len(before) != len(after):
                return None
            for a, b in zip(before, after):
                off = max(off, abs(a - b))
            # Matplotlib can omit textLength and has no baseline metrics.
            # _placed has already converted the start to R's alignment anchor.
            actual = dict(
                got, width=got["width"] or want["width"], ink=got.get("ink", want.get("ink"))
            )
            if actual["align"] == "left":
                actual["align"] = want["align"]
            if bool(_corners_of(want)) != bool(_corners_of(actual)):
                return None
        return off if same and off <= TOLERANCE_PT else None
    if want["paint"] != got["paint"]:
        return None
    off = max(abs(x - y) for x, y in zip(want["box"], got["box"]))
    before, after = want.get("dashes", ()), got.get("dashes", ())
    if len(before) != len(after) or any(abs(a - b) > 0.01 for a, b in zip(before, after)):
        return None
    if "points" in want:
        if (
            want["cap"] != got["cap"]
            or want["join"] != got["join"]
            or abs(want["width"] - got["width"]) > 0.1
        ):
            return None
        ring = want["kind"] == "polygon" and not before
        off = max(off, point_distance(want["points"], got["points"], ring=ring))
    if want["kind"] == "stroke":  # a width shows however thin the line is
        across = [min(m["box"][2] - m["box"][0], m["box"][3] - m["box"][1]) for m in (want, got)]
        # a side of a rectangle turns a corner; only the ends of a line can be told apart
        ends = not (want["corner"] or got["corner"]) and want["cap"] != got["cap"]
        if abs(across[0] - across[1]) > 0.1 or ends:
            return None
    return off if off <= TOLERANCE_PT else None


def _nearby(mine):
    """A possible match must have the same paint and a nearby corner.

    Keep text by content, since _placed may change the alignment anchor.
    _apart and the original paint index still decide every tie.
    """

    def keys(mark, margin):
        if mark["kind"] == "text":
            yield "text", mark["text"]
        else:
            # Round the radius outward. At a cell boundary, a coordinate just
            # below zero can be exactly half a point from 0.5 after subtraction.
            x, y = map(math.floor, mark["box"][:2])
            for u in range(x - margin, x + margin + 1):
                for v in range(y - margin, y + margin + 1):
                    yield mark["kind"], mark["paint"], u, v

    cells = defaultdict(list)
    for j, got in enumerate(mine):
        cells[next(keys(got, 0))].append(j)
    radius = math.ceil(TOLERANCE_PT)
    return lambda want: chain.from_iterable(cells.get(k, ()) for k in keys(want, radius))


def _neighbors(pairs, theirs, mine):
    """Compare small marks sharing space in either picture, in the original order."""
    # Large strokes, degenerate boxes and rotated text are compared with every
    # mark. A marker fits in up to four cells. Cover both placements because
    # even a sub-point change can make two translucent strokes cross.
    cells, broad, spans = defaultdict(list), [], []
    for n, (i, j) in enumerate(pairs):
        span = ()
        if theirs[i]["kind"] != "text":
            a, b = theirs[i]["box"], mine[j]["box"]
            x, y, w, h = min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])
            if (
                0 < w - x <= 8
                and 0 < h - y <= 8
                and all(c[2] - c[0] >= 1e-9 and c[3] - c[1] >= 1e-9 for c in (a, b))
            ):
                span = tuple(
                    product(
                        range(math.floor(x / 8), math.floor(w / 8) + 1),
                        range(math.floor(y / 8), math.floor(h / 8) + 1),
                    )
                )
        spans.append(span)
        if not span:
            broad.append(n)
        for cell in span:
            cells[cell].append(n)
    for n, span in enumerate(spans):
        if not span:
            yield pairs[n + 1 :]
        else:
            indices = set(broad).union(*(cells[c] for c in span))
            yield [pairs[k] for k in sorted(indices) if k > n]


def _compare(theirs: list, mine: list) -> list[dict]:
    """Every mark against its counterpart, then the order of those that overlap."""

    def together(a, b):
        return "stroke_group" in a and a["stroke_group"] == b.get("stroke_group")

    nearby = _nearby(mine)
    taken, pairs, lost = set(), [], []
    for i, want in enumerate(theirs):
        near = [
            (off, j)
            for j in nearby(want)
            if j not in taken and (off := _apart(want, mine[j])) is not None
        ]
        if not near:
            lost.append(want)
            continue
        j = min(near)[1]
        taken.add(j)
        pairs.append((i, j))
    wrong = []
    extra = [got for j, got in enumerate(mine) if j not in taken]
    for name, marks in (("marks_missing", lost), ("marks_extra", extra)):
        if marks:
            what = sorted({f"{m['kind']} {m.get('text') or m['paint']}" for m in marks})
            wrong.append(_diff(name, count=len(marks), what=what[:5]))
    swapped = []
    for (i, j), neighbors in zip(pairs, _neighbors(pairs, theirs, mine), strict=True):
        for k, m in neighbors:
            one, other = theirs[i], theirs[k]
            if together(one, other) != together(mine[j], mine[m]) and (
                _overlap(one, other, 0) or _overlap(mine[j], mine[m], 0)
            ):
                return [*wrong, _diff("stroke_groups")]
            look = "color" if one["kind"] == "text" else "paint"
            if (
                m < j
                and not (one["kind"] != "text" and other.get(look) == one[look])
                and _overlap(one, other)
            ):
                swapped.append([f"{a['kind']} {a.get('text') or a['paint']}" for a in (one, other)])
    if swapped:
        wrong.append(_diff("paint_order", count=len(swapped), what=swapped[:5]))
    return wrong


def compare_svg(theirs: list, svg: str) -> list[dict]:
    return _compare(theirs, display(svg, text_clips=any("clip" in m for m in theirs)))


def verify(found: dict, svg: str, left: float) -> list[dict]:
    """Check every mark, including ones that no model field names."""
    wrong = []

    def alike(a, b):
        return (
            a[:2] == b[:2]
            and max(abs(x - y) for x, y in zip(a[2:5], b[2:5])) <= TOLERANCE_PT
            and abs(a[5] - b[5]) <= 0.1
        )

    theirs, mine = found["source_segments"], segments(svg, left)
    for one, other, name in ((theirs, mine, "strokes_missing"), (mine, theirs, "strokes_extra")):
        missed = [a for a in one if not any(alike(a, b) for b in other)]
        if missed:
            colors = sorted({m[0] for m in missed})
            wrong.append(_diff(name, count=len(missed), colors=colors))
    if unlike := _unlike(found["source_areas"], painted(svg, left)):
        want, got, x, y = unlike[0]
        where = [round(x, 2), round(y, 2)]
        wrong.append(_diff("paint", count=len(unlike), want=want, got=got, at_pt=where))
    wrong += compare_svg(found["source_marks"], svg)
    paper = background(svg, _corners(found["panel"]))
    if paper != found["source_background"]:
        wrong.append(_diff("background", got=paper, want=found["source_background"]))
    return wrong
