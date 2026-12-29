"""R (ggplot2) source for chart documents: run the script, fill the draft, write the copy.

The draft holds chart-model sections plus ``overrides``. Sizes and styles come from
the theme and the gtable; where text and legend keys must land comes from R's own
drawing of the same figure. ``calibrate`` turns those landing points into padding
and offsets by rendering the draft, so no measured number is written down here.
Figures this format cannot express are refused, never approximated.
"""

from __future__ import annotations

import copy
import functools
import hashlib
import json
import math
import os
import re
import subprocess
import tempfile
import threading
from pathlib import Path
from xml.etree import ElementTree as ET

from tavotto import chartjob, chartrender, svgscene
from tavotto.engine import chartmodel, chartpage, chartprofile, rlocate

_R = Path(__file__).parent / "resources" / "chart_r"
_SVG = "{http://www.w3.org/2000/svg}"
TOLERANCE_PT = 0.5


class Refusal(ValueError):
    """The figure or the edit cannot be expressed: a stable code and its parameters.

    The words the user reads are chosen from the code by whoever shows them.
    """

    def __init__(self, reason_code: str, **params):
        super().__init__(reason_code, params)
        self.reason_code, self.params = reason_code, params


def _need(condition, reason_code, **params):
    if not condition:
        raise Refusal(reason_code, **params)


_ran = threading.local()


def _run(script: Path, work: Path, home: str = "") -> dict:
    chartjob.checkpoint()
    rscript = rlocate.find_rscript()
    _need(rscript, "r_not_found")
    done = subprocess.run(
        [rscript, str(_R / "r_chart.R"), str(script), str(work)],
        capture_output=True,
        text=True,
        timeout=120,
        env=dict(os.environ, LANG="en_US.UTF-8", TAVOTTO_SCRIPT_DIR=home),
    )
    result = work / "r.json"
    _need(done.returncode == 0 and result.exists(), "r_script_failed", detail=done.stderr[-600:])
    facts = json.loads(result.read_text(encoding="utf-8"))
    if refused := facts.get("refuse"):
        raise Refusal(refused["code"], **(refused["params"] or {}))
    return facts


def _numbers(text):
    return [float(v) for v in re.findall(r"-?\d+(?:\.\d+)?", text)]


def _style(node, name):
    found = re.search(rf"(?<![\w-]){name}: *(#[0-9a-fA-F]{{6}}|none|[\d.]+)", node.get("style", ""))
    return found and found[1].upper()


def _fill(node, default):
    """The colour a shape is filled with: SVG fills with black unless told otherwise."""
    found = _style(node, "fill") or node.get("fill")
    return default if found is None else found.upper()


def _edge(node, default):
    """The colour of a shape's outline; a line of no width is no outline."""
    width = _style(node, "stroke-width")
    if width is not None and float(width) == 0:
        return "NONE"
    return _style(node, "stroke") or default


def _look(node, part: str) -> str:
    """What a colour alone does not say about one side of a shape or about a text:
    whether its line is broken and how opaque it is; empty for solid and opaque."""
    mark = ""
    if part == "stroke" and (_word(node, "stroke-dasharray") or "none") != "none":
        mark += "~broken"
    opacity = float(_style(node, "opacity") or 1) * float(_style(node, f"{part}-opacity") or 1)
    return mark if opacity > 0.999 else f"{mark}@{opacity:.2f}"


def _word(node, name):
    found = re.search(rf"(?<![\w-]){name}: *([^;]+)", node.get("style", ""))
    return found and found[1].strip().lower()


def _default_fill(root):
    """svglite's style sheet fills nothing; plain SVG fills black."""
    return "NONE" if any(n.get("class") == "svglite" for n in root) else "#000000"


def _box(node):
    """(x0, y0, x1, y1) of a rectangle written as <rect> or as a four-point path."""
    if node.tag == _SVG + "rect":
        x0, y0 = float(node.get("x", "0")), float(node.get("y", "0"))
        w, h = node.get("width", "0"), node.get("height", "0")
        if w.endswith("%") or h.endswith("%"):
            return None
        return x0, y0, x0 + float(w.rstrip("pt")), y0 + float(h.rstrip("pt"))
    values = _numbers(node.get("d", ""))
    if len(values) == 10 and values[:2] == values[8:]:  # closed by going back to the start
        values = values[:8]
    if len(values) != 8:
        return None
    return min(values[0::2]), min(values[1::2]), max(values[0::2]), max(values[1::2])


def _default_stroke(root):
    """svglite strokes whatever does not say otherwise in black, from its style sheet."""
    return "#000000" if any(n.get("class") == "svglite" for n in root) else None


def _defined(root) -> set:
    """Nodes that only define shapes or clip areas and are not drawn themselves."""
    hidden = (_SVG + "defs", _SVG + "clipPath")
    return {n for d in root.iter() if d.tag in hidden for n in d.iter()}


def segments(svg: str, legend_left: float) -> list:
    """Every straight axis-parallel stroke as it shows: (colour, direction, position,
    from, to, width), after clipping.

    Covers grid lines, panel border, axis lines and tick marks of both drawings.
    """
    root = ET.fromstring(svg.encode("utf-8"))
    shapes = {n.get("id"): n for n in root.iter(_SVG + "path") if n.get("id")}
    defined = _defined(root)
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

    def add(node, points, shift=(0.0, 0.0)):
        x0, y0, x1, y1 = (v + shift[i % 2] for i, v in enumerate(points))
        color = _style(node, "stroke") or default
        if color in (None, "NONE") or min(x0, x1) >= legend_left:
            return
        width = float(_style(node, "stroke-width") or 0.75)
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

    for node in root.iter():
        if node in defined:
            continue
        if node.tag == _SVG + "use":
            shape = shapes.get((node.get("{http://www.w3.org/1999/xlink}href") or "")[1:])
            ends = _numbers(shape.get("d", "")) if shape is not None else []
            if len(ends) == 4:
                add(node, ends, (float(node.get("x", "0")), float(node.get("y", "0"))))
        elif node.tag == _SVG + "line":
            add(node, [float(node.get(k)) for k in ("x1", "y1", "x2", "y2")])
        elif node.tag in (_SVG + "polyline", _SVG + "path"):
            ends = _numbers(node.get("points") or node.get("d") or "")
            if len(ends) == 4:
                add(node, ends)
        elif node.tag == _SVG + "rect" and _style(node, "fill") in (None, "NONE"):
            box = _box(node)
            if box and box[0] > 0:  # the page's own outline is not part of the axes
                x0, y0, x1, y1 = box
                for side in (
                    (x0, y0, x1, y0),
                    (x0, y1, x1, y1),
                    (x0, y0, x0, y1),
                    (x1, y0, x1, y1),
                ):
                    add(node, side)
    shown = [s for i, s in enumerate(found) if not any(_covers(t, s) for t in found[i + 1 :])]
    return _merged(shown)


def painted(svg: str, legend_left: float) -> list:
    """Filled rectangles and axis-parallel strokes as (x0, y0, x1, y1, colour), in paint order.

    A stroke counts with its width and with what its cap adds past the ends, so
    two drawings of the same lines differ here when a cap or the order differs.
    """
    root = ET.fromstring(svg.encode("utf-8"))
    shapes = {n.get("id"): n for n in root.iter(_SVG + "path") if n.get("id")}
    defined = _defined(root)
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

    def line(node, points, color, width, cap, shift):
        x0, y0, x1, y1 = (v + shift[i % 2] for i, v in enumerate(points))
        half = width / 2
        # a round end is taken as two steps, so it differs from a square one at the corners
        ends = {"BUTT": [(0.0, half)], "ROUND": [(0.7 * half, half), (half, 0.7 * half)]}
        for past, wide in ends.get(cap, [(half, half)]):
            if abs(y0 - y1) < 1e-3:
                add(node, color, (min(x0, x1) - past, y0 - wide, max(x0, x1) + past, y0 + wide))
            elif abs(x0 - x1) < 1e-3:
                add(node, color, (x0 - wide, min(y0, y1) - past, x0 + wide, max(y0, y1) + past))

    for node in root.iter():
        if node in defined:
            continue
        shift, shape = (0.0, 0.0), node
        if node.tag == _SVG + "use":
            shape = shapes.get((node.get("{http://www.w3.org/1999/xlink}href") or "")[1:])
            shift = float(node.get("x", "0")), float(node.get("y", "0"))
        if shape is None or shape.tag not in (
            _SVG + tag for tag in ("rect", "path", "line", "polyline")
        ):
            continue
        stroke = _style(node, "stroke") or stroke_default
        width = float(_style(node, "stroke-width") or (0.75 if stroke_default else 1.0))
        cap, join = (
            re.search(rf"stroke-line{k}: *(\w+)", node.get("style", "")) for k in ("cap", "join")
        )
        cap = cap[1].upper() if cap else cap_default
        join = join[1].upper() if join else "ROUND"
        stroked = stroke not in (None, "NONE") and width > 0
        if stroked:
            stroke += _look(node, "stroke")
        if shape.tag == _SVG + "line":
            points = [float(shape.get(k)) for k in ("x1", "y1", "x2", "y2")]
        else:
            points = _numbers(shape.get("points") or shape.get("d") or "")
        if len(points) == 4 and shape.tag != _SVG + "rect":
            if stroked:
                line(node, points, stroke, width, cap, shift)
            continue
        box = _box(shape)
        if not box:
            continue
        box = tuple(v + shift[i % 2] for i, v in enumerate(box))
        if (color := _fill(node, fill_default)) != "NONE":
            add(node, color + _look(node, "fill"), box)
        if stroked:
            x0, y0, x1, y1 = box
            for side in ((x0, y0, x1, y0), (x0, y1, x1, y1), (x0, y0, x0, y1), (x1, y0, x1, y1)):
                corner = "SQUARE" if join.startswith("MIT") else "ROUND"
                line(node, side, stroke, width, corner, (0.0, 0.0))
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


def background(svg: str, panel) -> str:
    """The colour filling the plotting area (white when nothing fills it)."""
    color = "#FFFFFF"
    root = ET.fromstring(svg.encode("utf-8"))
    unsaid, hidden = _default_fill(root), _defined(root)
    for node in root.iter():
        if node in hidden:
            continue
        if node.tag not in (_SVG + "rect", _SVG + "path"):
            continue
        fill, box = _fill(node, unsaid), _box(node)
        if fill and fill != "NONE" and box and max(abs(a - b) for a, b in zip(box, panel)) < 0.5:
            color = fill
    return color


def _holds(box, panel) -> bool:
    return all(a <= b + TOLERANCE_PT for a, b in zip(box[:2], panel[:2])) and all(
        a >= b - TOLERANCE_PT for a, b in zip(box[2:], panel[2:])
    )


def _plain(text):
    """Text that shows as written: R reads no math between dollar signs, matplotlib does."""
    return text and text.replace("$", r"\$")


# What may stand in R's drawing: every element, attribute and style value here is either
# read into the model or compared by ``verify``, or is one of svglite's fixed wrappers.
# Anything else would be dropped without a word, so a figure that has it is not opened.
_ATTRIBUTES = {
    "svg": {"class", "width", "height", "viewBox"},
    "style": {"type"},
    "defs": set(),
    "clipPath": {"id"},
    "g": {"class", "clip-path"},
    "rect": {"x", "y", "width", "height", "style"},
    "polyline": {"points", "style"},
    "text": {"x", "y", "transform", "text-anchor", "textLength", "lengthAdjust", "style"},
}
_HEX = r"#[0-9a-fA-F]{6}"
_NUMBER = r"\d+(\.\d+)?"
_SHAPE_STYLE = {
    "stroke": rf"{_HEX}|none",
    "stroke-width": _NUMBER,
    "stroke-linecap": "butt|square|round",
    "stroke-linejoin": "miter|round",
}
_STYLE = {
    "rect": {"fill": rf"{_HEX}|none", **_SHAPE_STYLE},
    "polyline": {"fill": "none", **_SHAPE_STYLE},
    "text": {
        "fill": _HEX,
        "font-family": ".+",
        "font-size": rf"{_NUMBER}px",
        "font-weight": "normal|0|400",
        "font-style": "normal",
    },
}
_REFUSED_ELEMENTS = {
    "linearGradient": "r_gradient_fill",
    "radialGradient": "r_gradient_fill",
    "pattern": "r_gradient_fill",
    "image": "r_image",
}
_REFUSED_STYLES = {
    "stroke-dasharray": "r_dashed_line",
    "opacity": "r_translucent_colour",
    "fill-opacity": "r_translucent_colour",
    "stroke-opacity": "r_translucent_colour",
    "font-weight": "r_styled_text",
    "font-style": "r_styled_text",
    "text-decoration": "r_styled_text",
    "letter-spacing": "r_styled_text",
    "word-spacing": "r_styled_text",
    "stroke-linecap": "r_line_style",
    "stroke-linejoin": "r_line_style",
    "stroke-miterlimit": "r_line_style",
}
_TURNED_TEXT = r"translate\([-\d.]+[ ,]+[-\d.]+\)( rotate\(-?[\d.]+\))?"


def _unread(svg: str):
    """The first thing in R's drawing that is neither read nor compared, as
    (reason code, what it is); None when there is none."""
    root = ET.fromstring(svg.encode("utf-8"))
    areas = {node.get("id") for node in root.iter(_SVG + "clipPath")}
    for node in root.iter():
        tag = node.tag.removeprefix(_SVG)
        if tag not in _ATTRIBUTES:
            return _REFUSED_ELEMENTS.get(tag, "r_shape_unrecognised"), tag
        for name, value in node.attrib.items():
            if name not in _ATTRIBUTES[tag]:
                return "r_style_unrecognised", f"{tag}.{name}"
            used = re.fullmatch(r"url\(#(.+)\)", value) if name == "clip-path" else None
            if name == "clip-path" and not (used and used[1] in areas):
                return "r_style_unrecognised", f"{tag}.{name}={value}"
            if name == "transform" and not re.fullmatch(_TURNED_TEXT, value):
                return "r_transform", value
        if tag == "polyline":  # only level and upright strokes are read
            ends = _numbers(node.get("points", ""))
            if len(ends) != 4 or min(abs(ends[0] - ends[2]), abs(ends[1] - ends[3])) > 1e-3:
                return "r_shape_unrecognised", "polyline that is not level or upright"
        if tag in _STYLE and (found := _unread_style(node, tag)):
            return found
    return None


def _unread_style(node, tag: str):
    pairs = dict(
        (part.split(":", 1)[0].strip(), part.split(":", 1)[1].strip())
        for part in node.get("style", "").split(";")
        if part.strip()
    )
    # svglite strokes in black what does not say otherwise; how an absent stroke looks is moot
    stroked = tag != "text" and pairs.get("stroke") != "none"
    for name, value in pairs.items():
        if not stroked and name.startswith("stroke-"):
            continue
        if value.lower() == "none" and name == "stroke-dasharray":
            continue
        pattern = _STYLE[tag].get(name)
        if pattern and re.fullmatch(pattern, value):
            continue
        if name == "fill" and value.startswith("url("):
            return "r_gradient_fill", value
        if name == "fill" and tag == "text" and value == "none":
            return "r_hidden_text", "".join(node.itertext()).strip()
        return _REFUSED_STYLES.get(name, "r_style_unrecognised"), f"{tag}.{name}={value}"
    return None


def _text(node) -> dict:
    """One text node: what it says, where its anchor is and how it looks."""
    at = re.search(r"translate\(([-\d.]+)[ ,]+([-\d.]+)\)", node.get("transform", ""))
    x, y = (node.get("x"), node.get("y")) if node.get("x") else at.groups()
    style = node.get("style", "")
    family = re.search(r"""font-family: *["']?([^"';,]+)""", style) or re.search(
        r"""font:[^;]*?[\d.]+px +["']?([^"';,]+)""", style
    )
    size = re.search(r"font(?:-size)?:[^;]*?([\d.]+)px", style)
    fill = re.search(r"fill: *(#[0-9a-fA-F]{6})", style)
    turned = re.search(r"rotate\((-?[\d.]+)", node.get("transform", ""))
    width = re.match(r"[\d.]+", node.get("textLength") or "")
    anchor = node.get("text-anchor") or re.search(r"text-anchor: *(\w+)", style)
    anchor = anchor if anchor is None or isinstance(anchor, str) else anchor[1]
    face = [_word(node, name) or node.get(name) or "" for name in ("font-weight", "font-style")]
    face.append((re.search(r"font:([^;]*?)[\d.]+px", style) or ["", ""])[1])
    return dict(
        text="".join(node.itertext()).strip(),
        x=float(x),
        y=float(y),
        family=family[1] if family else None,
        size=float(size[1]) if size else None,
        color=(fill[1].upper() if fill else "#000000") + _look(node, "fill"),
        face="".join(sorted(re.findall(r"bold|italic|oblique|[1-9]00", " ".join(face)))).replace(
            "400", ""
        ),
        outline=_style(node, "stroke") or "NONE",
        angle=-float(turned[1]) % 360 if turned else 0.0,
        align={"middle": "center", "end": "right"}.get(anchor, "left"),
        width=float(width[0]) if width else None,
    )


def display(svg: str) -> list:
    """What a drawing paints, in paint order: filled boxes, straight strokes and texts.

    An outline is its four strokes, so a border drawn as one rectangle and one
    drawn as four lines read alike. What a later opaque box or stroke hides
    altogether is left out, as is white paint with nothing under it.
    """
    root = ET.fromstring(svg.encode("utf-8"))
    shapes = {n.get("id"): n for n in root.iter(_SVG + "path") if n.get("id")}
    defined = _defined(root)
    stroke_default, fill_default = _default_stroke(root), _default_fill(root)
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

    def stroke(node, points, paint, width, cap, corner=False):
        x0, y0, x1, y1 = points
        half = width / 2
        past = 0.0 if cap == "BUTT" else half
        if abs(y0 - y1) < 1e-3:
            box = (min(x0, x1) - past, y0 - half, max(x0, x1) + past, y0 + half)
        elif abs(x0 - x1) < 1e-3:
            box = (x0 - half, min(y0, y1) - past, x0 + half, max(y0, y1) + past)
        else:  # no chart of this format has one; keep it so that it is noticed
            box = (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
            paint += "~slanting"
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
                )
            )

    for node in root.iter():
        if node in defined:
            continue
        if node.tag == _SVG + "text":
            if "".join(node.itertext()).strip():
                found.append(dict(_text(node), kind="text"))
            continue
        shift, shape = (0.0, 0.0), node
        if node.tag == _SVG + "use":
            shape = shapes.get((node.get("{http://www.w3.org/1999/xlink}href") or "")[1:])
            shift = float(node.get("x", "0")), float(node.get("y", "0"))
        if shape is None or shape.tag not in (
            _SVG + tag for tag in ("rect", "path", "line", "polyline")
        ):
            continue
        color = _style(node, "stroke") or stroke_default
        width = float(_style(node, "stroke-width") or (0.75 if stroke_default else 1.0))
        cap, join = (
            re.search(rf"stroke-line{k}: *(\w+)", node.get("style", "")) for k in ("cap", "join")
        )
        cap = cap[1].upper() if cap else cap_default
        join = join[1].upper() if join else "ROUND"
        stroked = color not in (None, "NONE") and width > 0
        if stroked:
            color += _look(node, "stroke")
        if shape.tag == _SVG + "line":
            points = [float(shape.get(k)) for k in ("x1", "y1", "x2", "y2")]
        else:
            points = _numbers(shape.get("points") or shape.get("d") or "")
        if len(points) == 4 and shape.tag != _SVG + "rect":
            if stroked:
                moved = [v + shift[i % 2] for i, v in enumerate(points)]
                stroke(node, moved, color, width, cap)
            continue
        box = _box(shape)
        if not box:
            if shape.get("d") or shape.get("points"):
                found.append(dict(kind="other", paint=shape.tag, box=(0.0, 0.0, 0.0, 0.0)))
            continue
        x0, y0, x1, y1 = (v + shift[i % 2] for i, v in enumerate(box))
        if (fill := _fill(node, fill_default)) != "NONE":
            if inside := clipped(node, (x0, y0, x1, y1)):
                found.append(dict(kind="fill", paint=fill + _look(node, "fill"), box=inside))
        if stroked:
            corner = "SQUARE" if join.startswith("MIT") else "ROUND"
            for side in ((x0, y0, x1, y0), (x0, y1, x1, y1), (x0, y0, x0, y1), (x1, y0, x1, y1)):
                stroke(node, side, color, width, corner, True)
    return _showing(found)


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
    # capitals and digits, without descenders: only ink that is surely there
    return [
        (mark["x"] + a * along[0] + u * up[0], mark["y"] + a * along[1] + u * up[1])
        for a, u in (
            (left, 0.0),
            (left + width, 0.0),
            (left + width, 0.7 * size),
            (left, 0.7 * size),
        )
    ]


def _overlap(one: dict, other: dict, depth: float = 0.25) -> bool:
    """Whether two marks cover common ground, deeper than rounding would."""
    a, b = _corners_of(one), _corners_of(other)
    for shape in (a, b):
        for (x0, y0), (x1, y1) in zip(shape, shape[1:]):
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
        return off if same and off <= TOLERANCE_PT else None
    if want["paint"] != got["paint"]:
        return None
    off = max(abs(x - y) for x, y in zip(want["box"], got["box"]))
    if want["kind"] == "stroke":  # a width shows however thin the line is
        across = [min(m["box"][2] - m["box"][0], m["box"][3] - m["box"][1]) for m in (want, got)]
        # a side of a rectangle turns a corner; only the ends of a line can be told apart
        ends = not (want["corner"] or got["corner"]) and want["cap"] != got["cap"]
        if abs(across[0] - across[1]) > 0.1 or ends:
            return None
    return off if off <= TOLERANCE_PT else None


def _compare(theirs: list, mine: list) -> list[dict]:
    """Every mark against its counterpart, then the order of those that overlap."""
    taken, pairs, lost = set(), [], []
    for i, want in enumerate(theirs):
        near = [
            (off, j)
            for j, got in enumerate(mine)
            if j not in taken and (off := _apart(want, got)) is not None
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
    for n, (i, j) in enumerate(pairs):
        for k, m in pairs[n + 1 :]:
            one, other = theirs[i], theirs[k]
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


def landmarks(svg: str, legend_left: float, fills, panel=None) -> dict:
    """Where the texts and legend keys of one drawing sit (top-left origin, pt)."""
    root = ET.fromstring(svg.encode("utf-8"))
    texts, keys, bars, edges = [], {}, [], {}
    hidden, unsaid = _defined(root), _default_fill(root)
    for node in root.iter():
        if node.tag == _SVG + "text":
            texts.append(_text(node))
        elif node.tag in (_SVG + "rect", _SVG + "path") and node not in hidden:
            fill = _fill(node, unsaid)
            if fill not in fills or not (box := _box(node)):
                continue
            x0, y0, x1, y1 = box
            if x0 >= legend_left:
                # a background of the same colour is always the larger box
                if fill not in keys or x1 - x0 <= keys[fill][2] - keys[fill][0]:
                    keys[fill] = box
                    edge = _edge(node, _default_stroke(root))
                    width = float(_style(node, "stroke-width") or 0.75)
                    edges[fill] = (edge, width) if edge not in (None, "NONE") else None
            elif not (panel and _holds(box, panel)):  # the page and the panel are no bars
                edge = _edge(node, _default_stroke(root))
                bars.append((fill, x0, y0, x1, y1, edge if edge != "NONE" else None))
    texts = [m for m in texts if m["text"]]  # a blank line is written but draws nothing
    return dict(texts=texts, keys=keys, bars=sorted(bars), key_edges=edges)


def _corners(panel: dict) -> tuple:
    return panel["x0"], panel["y0"], panel["x1"], panel["y1"]


def _inside(mark, box):
    return box and box["x0"] <= mark["x"] <= box["x1"] and box["y0"] <= mark["y"] <= box["y1"]


def _placed(got: dict, want: dict) -> dict:
    """``got`` told from the same end as ``want``.

    A line of a several-line text is drawn from its start; R names its middle or end
    and says how wide the line is.
    """
    if got["align"] != "left" or want["align"] == "left" or not want["width"]:
        return got
    along = want["width"] * {"center": 0.5, "right": 1.0}[want["align"]]
    turned = math.radians(got["angle"])
    x, y = got["x"] + along * math.cos(turned), got["y"] - along * math.sin(turned)
    return dict(got, x=x, y=y)


def _find(marks, box, text):
    """The mark of a text's first line; R draws every line as a text of its own."""
    first = text.split("\n")[0].strip()
    found = [m for m in marks["texts"] if m["text"] == first and (box is None or _inside(m, box))]
    _need(len(found) == 1, "r_text_unrecognised", text=text)
    return found[0]


def _line_step(drawn: list) -> float:
    """The baseline distance between the lines of one text, in multiples of its size."""
    first, second = drawn[0], drawn[1]
    turned = math.radians(first["angle"])
    across = (second["x"] - first["x"]) * math.sin(turned)
    down = (second["y"] - first["y"]) * math.cos(turned)
    return (across + down) / first["size"]


def _joined(drawn: list):
    """One text out of its lines, top to bottom: the first line's mark with all the words."""
    if not drawn:
        return None
    words = "\n".join(m["text"] for m in drawn)
    step = _line_step(drawn) if len(drawn) > 1 else None
    return dict(drawn[0], text=words, first=drawn[0]["text"], step=step)


def _legend_rows(marks: dict, box: dict, facts: dict):
    """(title mark or None, rows, key height) as R drew them, rows top to bottom.

    Levels are told apart by key colour and texts by where they sit, so labels may
    repeat, read like the title or be listed in any order.
    """
    cell_w = facts["legend_key"]["width"]
    rows = []
    # Two keys of one colour cannot be told apart, so neither can their labels.
    _need(len(set(facts["fills"])) == len(facts["fills"]), "r_legend_colours_repeated")
    for level, color in enumerate(facts["fills"], 1):
        _need(color in marks["keys"], "r_legend_unrecognised")
        # R grows a key to the height of a taller label; the colour box sits the
        # same distance inside it on every side, so read the height off the drawing.
        x0, y0, x1, y1 = marks["keys"][color]
        cell_h = y1 - y0 + cell_w - (x1 - x0)
        x0, y0, x1, y1 = marks["keys"][color]
        left, top = (x0 + x1 - cell_w) / 2, (y0 + y1 - cell_h) / 2
        rows.append(dict(level=level, color=color, key=(x0, y0, x1, y1), x=left, y=top))
    rows.sort(key=lambda r: r["y"])
    _need(max(r["x"] for r in rows) - min(r["x"] for r in rows) < 0.5, "r_legend_columns")
    texts = [m for m in marks["texts"] if _inside(m, box)]
    title = sorted((m for m in texts if m["y"] < rows[0]["y"]), key=lambda m: m["y"])
    taken = len(title)
    for row in rows:
        own = [
            m
            for m in texts
            if row["y"] <= m["y"] <= row["y"] + cell_h and m["x"] > row["x"] + cell_w
        ]
        # a taller entry moves the rows below it by a rule the model does not have
        _need(len(own) <= 1, "r_legend_text_multiline")
        row["text"] = _joined(own)
        taken += len(own)
    _need(taken == len(texts), "r_legend_text_multiline")
    return _joined(title), rows, cell_h


def _paint(svg: str, left: float) -> list:
    """Visible boxes in the legend area: (fill, outline, x0, y0, x1, y1).

    Covers key backgrounds, keys and a legend's own box.
    """
    root = ET.fromstring(svg.encode("utf-8"))
    default, hidden = _default_stroke(root), _defined(root)
    unsaid = _default_fill(root)
    found = []
    for node in root.iter():
        if node in hidden or node.tag not in (_SVG + "rect", _SVG + "path"):
            continue
        box = _box(node)
        if not box or box[0] < left:
            continue
        fill, stroke = _fill(node, unsaid), _edge(node, default)
        fill = "" if fill in (None, "NONE", "#FFFFFF") else fill
        stroke = "" if stroke in (None, "NONE") else stroke
        fill = fill and fill + _look(node, "fill")
        stroke = stroke and stroke + _look(node, "stroke")
        if fill or stroke:
            found.append((fill, stroke, *box))
    return sorted(found)


def draft(script: Path, home: str = "") -> tuple[dict, dict]:
    """(facts read from R, draft built from them); ``home`` is where its own files are."""
    script = Path(script).resolve()
    ran, _ran.copy = getattr(_ran, "copy", None), None
    if ran and ran[0] == (_hash(script), home):  # 刚写出副本时已经跑过同样的内容
        facts, source = ran[1]
    else:
        key = None if home else _what_ran(script)
        with tempfile.TemporaryDirectory() as tmp:
            facts = _run(script, Path(tmp), home)
            source = (Path(tmp) / "source.svg").read_text(encoding="utf-8")
        if key:
            _keep(key, copy.deepcopy(facts))
    return facts, build(facts, source)


def build(facts: dict, source: str) -> dict:
    cells, panel = facts["cells"], facts["cells"]["panel"]
    if found := _unread(source):
        raise Refusal(found[0], what=found[1])
    legend = cells.get("legend")
    levels = facts["levels"]
    # The cell edge and a legend's own box share a coordinate up to rounding.
    legend_left = legend["x0"] - 0.5 if legend else float("inf")
    marks = landmarks(source, legend_left, set(facts["fills"]))
    colors = set(facts["fills"]) | {b["fill"] for b in facts["bars"] if b.get("fill")}
    drawn = landmarks(source, legend_left, colors, _corners(panel))["bars"]
    family = next((m["family"] for m in marks["texts"] if m["family"]), None)
    _need(len({m["family"] for m in marks["texts"]}) <= 1, "r_mixed_fonts")
    rect = [panel["x0"], panel["y0"], panel["x1"] - panel["x0"], panel["y1"] - panel["y0"]]
    positions, categories = facts["positions"], facts["category_labels"]

    named = {"x": [{"value": v, "label": _plain(t)} for v, t in zip(positions, categories)]}
    named["y"] = [
        {"value": v, "label": _plain(t)} for v, t in zip(facts["y_major"], facts["y_labels"])
    ]
    axes = dict(
        id="panel",
        rect=rect,
        kind="numeric",
        xlim=facts["xlim"],
        ylim=facts["ylim"],
        xscale="linear",
        yscale="linear",
        invert_x=False,
        invert_y=False,
        xlabel=_plain(facts["xlabel"]),
        ylabel=_plain(facts["ylabel"]),
        named_ticks=named,
        data_on_top=True,
        labels_over_data=True,
        grid_x_over_y=True,
        gridlines={k: v for k, v in facts["grid"].items() if v},
        tick_marks={
            f"{d}_major": dict(
                direction="out",
                near=True,
                far=False,
                width=t["width"],
                color=t["color"],
                cap={"square": "projecting"}.get(t["cap"], t["cap"]),
            )
            for d, t in facts["ticks"].items()
            if t
        },
    )
    if facts["background"] not in (None, "none"):
        axes["background"] = {"color": facts["background"], "alpha": 1}

    overrides = []

    def put(gid, **values):
        # The manifest reports lengths to two places; ask for what can be read back.
        # Steps are in data units and must keep their digits.
        overrides.extend(
            dict(
                gid=gid,
                prop=k,
                value=round(v, 2) if isinstance(v, float) and k != "minor_step" else v,
            )
            for k, v in values.items()
        )

    # Frame: ggplot draws none unless the theme has a border or axis lines. Both
    # lie over the data: the border is drawn inside the panel's clip; an axis
    # line lies outside it, covers the border on its side and is painted later,
    # the y axis and its ticks before the x axis and its ticks.
    frame = []
    for rank, side, axis_line in (
        (0, "top", None),
        (0, "right", None),
        (2, "bottom", facts["axis_line"]["x"]),
        (1, "left", facts["axis_line"]["y"]),
    ):
        line = axis_line or facts["border"]
        if line and not axis_line and facts["clip"]:
            axes.setdefault("clipped_spines", []).append(side)
        if line:
            if axis_line:
                cap = {"square": "projecting"}.get(axis_line["cap"], axis_line["cap"])
            else:  # four lines make R's corners: round ends round them, long ends mitre them
                cap = "projecting" if line["join"] == "mitre" else "round"
            frame.append((rank if axis_line else 0, dict(side=side, cap=cap)))
        put("axes_0", **{f"spine_{side}": bool(line)})
        if line:
            put(
                "axes_0",
                **{f"spine_{side}_color": line["color"], f"spine_{side}_linewidth": line["width"]},
            )
    if frame:
        axes["axis_paint"] = [entry for _, entry in sorted(frame, key=lambda item: item[0])]
    for dim in ("x", "y"):
        label, tick = facts["text"][f"tick_{dim}"], facts["ticks"][dim]
        gid = f"axes_0.{dim}ticks"
        put(gid, fontsize=label["size"], color=label["color"])
        if tick:
            put(gid, direction="out", length=tick["length"], width=tick["width"])
            put(gid, mark_color=tick["color"])
        else:
            put(gid, length=0.0)
        # Only the ticks R shows; the named labels alone would leave the automatic ones.
        put(gid, major_mode="fixed", major_values=positions if dim == "x" else facts["y_major"])
    for dim in ("x", "y"):
        if facts[f"{dim}label"]:
            title = facts["text"][f"title_{dim}"]
            put(f"axes_0.{dim}label", fontsize=title["size"], color=title["color"])
    minor = sorted(facts["y_minor"])
    if "y_minor" in axes["gridlines"] and len(minor) > 1:
        steps = [b - a for a, b in zip(minor, minor[1:])]
        _need(max(steps) - min(steps) < 1e-9 * max(steps), "r_minor_grid_uneven")
        put("axes_0.yticks", minor_visible=True, minor_mode="step", minor_step=steps[0])
        put("axes_0.yticks", minor_length=0.0)

    names = [""] * len(levels)
    if levels:
        _need(legend and facts["legend_key"], "r_legend_unrecognised")
        for row in _legend_rows(marks, legend, facts)[1]:
            names[row["level"] - 1] = _plain(row["text"]["text"]) if row["text"] else ""
    columns, metadata, series = {}, {}, []
    for index, color in enumerate(facts["fills"], 1):
        bars = sorted((b for b in facts["bars"] if b["level"] == index), key=lambda b: b["x"])
        _need(bars, "r_legend_group_without_bar")
        _need(len({round(b["width"], 9) for b in bars}) == 1, "r_bar_width_mixed")
        key = f"g{index}"
        # The series carries what its legend key shows, so each bar says its own outline.
        sample = marks["key_edges"].get(color)
        for at, bar in enumerate(bars):
            gid = f"axes_0.barseries_{index - 1}.bar_{at}"
            if bar.get("fill"):
                put(gid, facecolor=bar["fill"])
            if bar.get("edge"):
                put(gid, edgecolor=bar["edge"], linewidth=bar["edge_width"])
            elif sample:
                put(gid, edgecolor="none", linewidth=0)
        columns[f"x_{key}"] = [b["x"] for b in bars]
        columns[f"value_{key}"] = [b["value"] for b in bars]
        metadata[f"value_{key}"] = {"label": facts["ylabel"] or "value", "result": True}
        series.append(
            dict(
                id=key,
                kind="bar",
                axes="panel",
                node=key,
                x=f"x_{key}",
                y=f"value_{key}",
                style=dict(
                    facecolor=color,
                    edgecolor=sample[0] if sample else "none",
                    linewidth=round(sample[1], 2) if sample else 0,
                    bar_width=bars[0]["width"],
                    label=names[index - 1] if levels else "",
                ),
            )
        )

    targets, steps, own_steps = {}, [], []
    texts, titled = [], []
    for title in facts["titles"]:
        cell = cells[title["name"]]
        _need(cell, "r_layout_unrecognised")
        # an anchor on the edge of its cell is written with two decimals
        room = dict(
            x0=cell["x0"] - 0.5, y0=cell["y0"] - 0.5, x1=cell["x1"] + 0.5, y1=cell["y1"] + 0.5
        )
        drawn_lines = sorted((m for m in marks["texts"] if _inside(m, room)), key=lambda m: m["y"])
        # R draws nothing for a blank line but still gives it its height
        lines = [t.strip() for t in title["text"].split("\n")]
        inked = [i for i, line in enumerate(lines) if line]
        _need(
            [m["text"] for m in drawn_lines] == [lines[i] for i in inked],
            "r_text_unrecognised",
            text=title["text"],
        )
        titled += drawn_lines
        size = title["size"]
        # R's device spaces lines 1.2 font sizes apart, times the theme's line height
        step = title["lineheight"] * 1.2
        # doubling a text of n lines also adds its n - 1 line steps
        em = (title["doubled"] - cell["y1"] + cell["y0"]) / size - (len(lines) - 1) * step
        if len(drawn_lines) > 1 and inked[-1] - inked[0] == len(inked) - 1:
            own_steps.append(_line_step(drawn_lines))
        first = drawn_lines[0]["y"] - inked[0] * step * size  # the baseline of the first line
        # A page text is placed by the baseline of its last line and reads no math.
        texts.append(
            dict(
                id=title["name"],
                node=title["name"],
                x=drawn_lines[0]["x"],
                y=round(first + (len(lines) - 1) * step * size, 4),
                text=_plain(title["text"]),
                fontsize=size,
                color=title["color"],
                line_step=round(step, 4),
                band=dict(
                    edge="bottom" if title["name"] == "caption" else "top",
                    em=round(em, 5),
                    baseline_em=round((first - cell["y0"] - title["margin_top"]) / size, 5),
                ),
            )
        )
        if title["hjust"]:
            put(f"fig.texts_{len(texts) - 1}", ha={0.5: "center", 1: "right"}[title["hjust"]])

    for dim, labels, along, sign in (("x", categories, "x", 1), ("y", facts["y_labels"], "y", -1)):
        cell = cells[f"axis_{dim}"]
        if cell and dim == "y":  # the label of a break at the panel's edge reaches past it
            reach = facts["text"]["tick_y"]["size"]
            cell = dict(cell, y0=cell["y0"] - reach, y1=cell["y1"] + reach)
        lines = [label.split("\n") for label in labels]
        drawn_ticks = sorted(
            # a title can sit as close to the panel as the label of a break at its edge
            (m for m in marks["texts"] if _inside(m, cell) and m not in titled),
            key=lambda m: (sign * m[along], m["y"]),
        )
        _need(
            [m["text"] for m in drawn_ticks] == [t.strip() for text in lines for t in text],
            "r_tick_text_rearranged",
        )
        firsts, at = [], 0
        for text in lines:
            own, at = drawn_ticks[at : at + len(text)], at + len(text)
            firsts.append(own[0])
            if len(own) > 1:
                steps.append(_line_step(own))
        targets[f"tick_{dim}"] = firsts
    slanted = {(round(m["angle"], 3), m["align"]) for m in targets["tick_x"]}
    _need(len(slanted) == 1, "r_tick_text_rearranged")
    if angle := next(iter(slanted))[0]:
        put("axes_0.xticks", rotation=angle)
    for dim, box in (("x", "xlab"), ("y", "ylab")):
        if text := facts[f"{dim}label"]:
            first = _find(marks, cells[box], text)
            targets[f"title_{dim}"] = first
            if "\n" in text:
                second = text.split("\n")[1].strip()
                steps.append(_line_step([first, _find(marks, cells[box], second)]))

    legends = []
    if levels:
        _need(legend and len(marks["keys"]) == len(levels), "r_legend_unrecognised")
        title, rows, cell_h = _legend_rows(marks, legend, facts)
        size = facts["text"]["legend"]["size"]
        cell_w = facts["legend_key"]["width"]
        first = rows[0]
        pitch = rows[1]["y"] - first["y"] if len(rows) > 1 else cell_h
        labelled = next((r for r in rows if r["text"]), None)
        pad = labelled["text"]["x"] - first["x"] - cell_w if labelled else 0.0
        x0, y0, x1, y1 = first["key"]
        # a sample with no outline fills its whole cell and is no background
        samples = [(r["color"], r["key"]) for r in rows]
        backing = [
            f
            for f in _paint(source, legend_left)
            if f[0]
            and abs(f[4] - f[2] - cell_w) < 0.1
            and abs(f[5] - f[3] - cell_h) < 0.1
            and not any(
                f[0] == color and max(abs(a - b) for a, b in zip(f[2:], box)) < 0.1
                for color, box in samples
            )
        ]
        spacing = (pitch - cell_h) / size
        # matplotlib: box = size * handle_height - 0.35 * size * (handle_height - 0.7)
        handle = (cell_h / size - 0.245) / 0.65
        # the chart model's own limits, said in terms of the legend R drew
        _need(0 < handle <= 10, "r_legend_key_size")
        _need(-1 <= spacing <= 10, "r_legend_spacing")
        legends.append(
            dict(
                id="main",
                axes="panel",
                node="legend",
                rect=[first["x"], first["y"], legend["x1"] - first["x"], pitch * len(rows)],
                anchor="upper left",
                handle_height=handle,
                title_align="left",
                plot_align=round(1 - facts["legend_align"], 5),
                title_gap=spacing,
                key_background=dict(
                    # the colour alone; verify still compares how opaque it is
                    color=re.split("[~@]", backing[0][0])[0] if backing else "none",
                    rise=0.0,
                    inset=max(0.0, (cell_w - (x1 - x0)) / 2 / size),
                ),
                entries=[
                    dict(
                        index=i,
                        series=f"g{r['level']}",
                        sample="series_style",
                        label=names[r["level"] - 1],
                    )
                    for i, r in enumerate(rows)
                ],
            )
        )
        put(
            "axes_0.legend",
            frameon=False,
            fontsize=size,
            borderpad=0.0,
            handlelength=cell_w / size,
            handletextpad=pad / size,
            labelspacing=spacing,
        )
        if title:
            put(
                "axes_0.legend",
                title=_plain(title["text"]),
                title_fontsize=facts["text"]["legend_title"]["size"],
            )
            targets["legend_title"] = title
        steps += [title["step"]] if title and title["step"] else []
        targets["key"] = first["key"]
        targets["key_color"] = first["color"]
        targets["key_label"] = first["text"]
        if len(rows) > 1:
            targets["last_key"] = dict(box=rows[-1]["key"], color=rows[-1]["color"])

    # A legend rebuild re-samples the series, so lay the legend out before any
    # single bar is painted: R's legend does not follow one painted bar.
    overrides.sort(key=lambda o: o["gid"] != "axes_0.legend")
    # A page text carries its own line spacing; it speaks for the chart only when
    # nothing else has two lines and the page texts agree.
    if not steps and own_steps and max(own_steps) - min(own_steps) < 0.02:
        steps = own_steps
    # one line spacing for the whole chart: every theme text has the same unless a script says so
    _need(not steps or max(steps) - min(steps) < 0.02, "r_line_spacing_mixed")
    return dict(
        page=facts["page"],
        line_step=round(steps[0], 3) if steps else None,
        default_fontfamily=family,
        axes=[axes],
        series=series,
        dataset={"columns": columns},
        column_metadata=metadata,
        legends=legends,
        texts=texts,
        overrides=overrides,
        targets=targets,
        source_texts=marks["texts"],
        source_keys=marks["keys"],
        panel=panel,
        legend_size=facts["text"]["legend"]["size"] if levels else None,
        source_bars=drawn,
        source_paint=_paint(source, legend_left),
        source_segments=segments(source, legend_left),
        source_areas=painted(source, legend_left),
        source_marks=display(source),
        source_background=background(source, _corners(panel)),
    )


def calibrate(found: dict, render, passes: int = 3) -> dict:
    """Fit padding and offsets by drawing: ``render(draft) -> svg``.

    This is an automatic fit, not a formula. The result is checked by ``verify``.
    """
    result = copy.deepcopy(found)
    targets, axes = result["targets"], result["axes"][0]
    pad = axes.setdefault("tick_label_pad", {"x": 3.0, "y": 3.0})
    titles = {"title_x": "xlabel_tick_clearance", "title_y": "left_ylabel_layout"}
    # R puts all category labels on one baseline, whatever characters each one has.
    panel, first = found["panel"], targets["tick_x"][0]
    below = first["y"] - panel["y1"]
    axes["tick_label_baseline"] = {"x": round(below, 3)}
    if first["angle"]:  # slanted names hang from R's anchor, beside their tick
        low, high = axes["xlim"]
        tick = (
            (axes["named_ticks"]["x"][0]["value"] - low)
            / (high - low)
            * (panel["x1"] - panel["x0"])
        )
        axes["tick_label_baseline"].update(
            dx=round(first["x"] - panel["x0"] - tick, 3), align=first["align"]
        )
    for name, key in titles.items():
        if name in targets:
            axes[key] = {"outward": 1, "inward": 0, "offset_pt": [0.0, 0.0]}
    if first["angle"] and "title_x" in targets:  # an aligned title keeps its offset here
        axes["xlabel_tick_clearance"]["alignment"] = {"ha": "center", "va": "top"}
    # R centres a y tick label on its tick by its own font measure; fit the offset.
    shift = axes.setdefault("tick_label_shift", {"y": [0.0, 0.0]})["y"]
    for _ in range(passes):
        marks = landmarks(
            render(result),
            result["legends"][0]["rect"][0] - 1 if result["legends"] else float("inf"),
            {s["style"]["facecolor"] for s in result["series"]},
        )

        def ours(target):
            drawn = target.get("first", target["text"])
            same = [m for m in marks["texts"] if m["text"] == drawn]
            _need(same, "r_render_missing_text", text=target["text"])
            same = [_placed(m, target) for m in same]
            return min(same, key=lambda m: abs(m["x"] - target["x"]) + abs(m["y"] - target["y"]))

        first_y = targets["tick_y"][0]
        pad["y"] += ours(first_y)["x"] - first_y["x"]
        shift[1] += (ours(first_y)["y"] - first_y["y"]) / first_y["size"]
        for name, key in titles.items():
            if name in targets:
                got, want = ours(targets[name]), targets[name]
                offset = axes[key]["offset_pt"]
                index, axis = (1, "y") if name == "title_x" else (0, "x")
                offset[index] += want[axis] - got[axis]
        if "key" in targets:
            first = marks["keys"].get(targets["key_color"])
            _need(first, "r_render_missing_key")
            entry, moved = result["legends"][0], 0.0
            if "legend_title" in targets:
                want, got = targets["legend_title"], ours(targets["legend_title"])
                moved = (targets["key"][1] - want["y"]) - (first[1] - got["y"])
                entry["title_gap"] += moved / found["legend_size"]
            # ggplot centres a label beside its key; match that by raising the key.
            raised, label = 0.0, targets.get("key_label")
            if label:
                got = ours(label)
                raised = (label["y"] - targets["key"][1]) - (got["y"] - first[1])
                entry["key_background"]["rise"] += raised / found["legend_size"]
            entry["rect"][1] += targets["key"][1] - first[1] - moved + raised
        if "last_key" in targets:
            # A label taller than its key makes matplotlib's row taller than the key,
            # so fit the row spacing to the distance R drew between first and last key.
            last, rows = targets["last_key"], len(result["legends"][0]["entries"])
            drawn = marks["keys"].get(last["color"])
            _need(drawn, "r_render_missing_key")
            drift = (last["box"][1] - targets["key"][1]) - (drawn[1] - first[1])
            spacing = next(
                o
                for o in result["overrides"]
                if o["gid"] == "axes_0.legend" and o["prop"] == "labelspacing"
            )
            fitted = spacing["value"] + drift / (rows - 1) / found["legend_size"]
            spacing["value"] = round(fitted, 3)  # the manifest reads back 3 places
    return result


def _place(bar):
    return bar[1], bar[2]


def _diff(reason_code: str, **params) -> dict:
    """One way the redrawn picture differs from R's."""
    return dict(code=reason_code, **params)


def verify(found: dict, svg: str) -> list[dict]:
    """Differences from R's drawing: texts, legend keys, bars, straight strokes, background,
    then every mark it paints and the order they overlap in."""
    keys = found["source_keys"]
    left = found["legends"][0]["rect"][0] - 1 if found["legends"] else float("inf")
    marks = landmarks(svg, left, set(keys))
    ours = landmarks(svg, float("inf"), set())["texts"]
    wrong = []
    for want in found["source_texts"]:
        same = [_placed(t, want) for t in ours if t["text"] == want["text"]]
        if not same:
            wrong.append(_diff("text_missing", text=want["text"]))
            continue
        got = min(same, key=lambda t: abs(t["x"] - want["x"]) + abs(t["y"] - want["y"]))
        off = max(abs(got["x"] - want["x"]), abs(got["y"] - want["y"]))
        if off > TOLERANCE_PT:
            wrong.append(_diff("text_position", text=want["text"], off_pt=round(off, 2)))
        if abs((got["angle"] - want["angle"] + 180) % 360 - 180) > 0.1:
            wrong.append(
                _diff("text_angle", text=want["text"], got=got["angle"], want=want["angle"])
            )
        for key in ("family", "color"):
            if want[key] and str(got[key]).lower() != str(want[key]).lower():
                wrong.append(_diff(f"text_{key}", text=want["text"], got=got[key], want=want[key]))
        if abs(got["size"] - want["size"]) > 0.05:
            wrong.append(_diff("text_size", text=want["text"], got=got["size"], want=want["size"]))
    if len(ours) != len(found["source_texts"]):
        wrong.append(_diff("text_count", got=len(ours), want=len(found["source_texts"])))
    theirs, mine = found["source_paint"], _paint(svg, left)
    if len(theirs) != len(mine) or any(
        a[:2] != b[:2] or max(abs(x - y) for x, y in zip(a[2:], b[2:])) > TOLERANCE_PT
        for a, b in zip(theirs, mine)
    ):
        wrong.append(_diff("legend_paint"))
    for color, box in keys.items():
        got = marks["keys"].get(color)
        if not got or max(abs(a - b) for a, b in zip(got, box)) > TOLERANCE_PT:
            wrong.append(_diff("legend_key", color=color))
    bars = found["source_bars"]
    got = landmarks(svg, left, {b[0] for b in bars}, _corners(found["panel"]))["bars"]
    if len(got) != len(bars) or any(
        (a[0], a[5]) != (b[0], b[5])
        or max(abs(x - y) for x, y in zip(a[1:5], b[1:5])) > TOLERANCE_PT
        for a, b in zip(sorted(bars, key=_place), sorted(got, key=_place))
    ):
        wrong.append(_diff("bars"))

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
    wrong += _compare(found["source_marks"], display(svg))
    paper = background(svg, _corners(found["panel"]))
    if paper != found["source_background"]:
        wrong.append(_diff("background", got=paper, want=found["source_background"]))
    return wrong


def _parts(found: dict, engine: dict) -> dict:
    width, height = found["page"]["width_pt"], found["page"]["height_pt"]
    names = ["panel", *(s["id"] for s in found["series"])]
    names += ["legend"] if found["legends"] else []
    names += [t["id"] for t in found["texts"]]
    nodes = "".join(f'<g id="{n}"><rect width="1" height="1" fill="none"/></g>' for n in names)
    root = ET.fromstring(
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}pt" height="{height}pt" '
        f'viewBox="0 0 {width} {height}">{nodes}</svg>'
    )
    entries = [{"object": f"series:{s['id']}", "node": s["id"]} for s in found["series"]]
    entries.append({"object": "axes:panel", "node": "panel"})
    entries += [{"object": f"text:{t['id']}", "node": t["node"]} for t in found["texts"]]
    family = found["default_fontfamily"]
    scene, chart, overrides, _ = chartpage.bound_page(
        root,
        engine,
        found["axes"],
        found["series"],
        found["dataset"],
        entries,
        found["overrides"],
        [],
        legends=found["legends"],
        texts=found["texts"],
        metric_compatible_fonts=True,
        column_metadata=found["column_metadata"],
        **({"default_fontfamily": family} if family else {}),
        **({"line_step": found["line_step"]} if found["line_step"] else {}),
    )
    return {"scene": scene, "chart": chart, "overrides": overrides}


def _render(folder: Path, parts: dict) -> str:
    scene = parts["scene"]
    inventory = svgscene.scene_inventory(scene)
    svg, _ = chartrender.compose_declared(
        scene,
        parts["chart"]["model"],
        parts["chart"]["binding"],
        chartrender.source_frame(scene, inventory),
        chartprofile.NATIVE_PROFILE,
        parts["overrides"],
        scaffold=functools.partial(chartrender.scaffold, folder),
    )
    return svg.decode("utf-8")


def _notices(texts: list) -> list[dict]:
    """What the user should know about a picture that did open."""
    from matplotlib import font_manager

    missing = []
    for family in sorted({t["family"] for t in texts if t["family"]}):
        try:
            font_manager.findfont(
                font_manager.FontProperties(family=[family]), fallback_to_default=False
            )
        except ValueError:
            missing.append(family)
    # Positions still follow R's anchors, which do not depend on the glyph widths.
    return [dict(code="r_font_unavailable", params={"family": family}) for family in missing]


def open_source(path: Path, engine: dict, home: str = "") -> dict:
    """The parts of a chart document for one script; refuses what does not match R."""
    _, found = draft(Path(path), home)
    with tempfile.TemporaryDirectory() as tmp:
        render = functools.partial(lambda folder, d: _render(folder, _parts(d, engine)), Path(tmp))
        fitted = calibrate(found, render)
        wrong = verify(fitted, render(fitted))
    _need(not wrong, "r_picture_mismatch", differences=wrong)
    notices = _notices(found["source_texts"])
    return {**_parts(fitted, engine), "notices": notices, "source_marks": found["source_marks"]}


_PRINT = re.compile(r"^\s*print\(\s*([A-Za-z.][A-Za-z0-9._]*)\s*\)\s*(#.*)?$")
_TITLE = re.compile(r"fig\.texts_(\d+)")
_BAR = re.compile(r"axes_0\.barseries_(\d+)(?:\.bar_(\d+))?")


_KEPT: dict[tuple, tuple] = {}


def _hash(path) -> str:
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return ""


def _stamp(path) -> tuple:
    try:
        found = os.stat(path)
    except OSError:
        return (str(path), None)
    return (str(path), found.st_mtime_ns, found.st_size)


def _what_ran(script: Path) -> tuple:
    """脚本本身与运行它的处境：路径、内容、运行目录、环境变量。"""
    environment = json.dumps(sorted(os.environ.items()))
    return (
        str(script),
        _hash(script),
        os.getcwd(),
        hashlib.sha256(environment.encode("utf-8", "surrogateescape")).hexdigest(),
    )


def _what_it_used(inputs: dict) -> tuple:
    """R 报上来的数据文件、R 与各包的版本；外加会改变脚本行为的启动文件。"""
    home = Path.home()
    profiles = [home / ".Rprofile", home / "Documents" / ".Rprofile", Path.cwd() / ".Rprofile"]
    profiles += [Path(inputs["rhome"]) / "etc" / "Rprofile.site"]
    profiles += [os.environ[k] for k in ("R_PROFILE", "R_PROFILE_USER") if os.environ.get(k)]
    return (
        tuple(_hash(path) for path in inputs["reads"]),
        _stamp(rlocate.find_rscript()),
        tuple(_stamp(Path(p) / "DESCRIPTION") for p in inputs["packages"]),
        tuple(_stamp(p) for p in inputs["libraries"]),
        tuple(_stamp(p) for p in profiles if Path(p).exists()),
    )


def _keep(key: tuple, facts: dict) -> None:
    inputs = facts.get("inputs")
    if not inputs or (used := _what_it_used(inputs))[-1]:  # 有启动文件：说不清读了什么
        return
    _KEPT[key] = (used, facts)
    while len(_KEPT) > 16:
        del _KEPT[next(iter(_KEPT))]


def _facts(script: Path) -> dict:
    """原脚本的 R 结果。编辑时输入一样就沿用上次的；存回时永远重跑。"""
    key = _what_ran(script)
    if chartjob.is_reusing() and (found := _KEPT.get(key)):
        used, facts = found
        if _what_it_used(facts["inputs"]) == used:
            return copy.deepcopy(facts)
    with tempfile.TemporaryDirectory() as tmp:
        facts = _run(script, Path(tmp))
    _keep(key, copy.deepcopy(facts))
    return facts


def plan(document: dict, view: dict) -> list[dict]:
    """One write-back record for every edit the user made."""
    source = document["source"]
    facts = _facts(Path(source["path"]))
    records = []
    # Data is not an override: without this record a changed value would silently not be written.
    columns = document["chart"]["model"]["dataset"]["columns"]
    for level in range(1, len(facts["fills"]) + 1):
        bars = sorted((b for b in facts["bars"] if b["level"] == level), key=lambda b: b["x"])
        was, now = [b["value"] for b in bars], columns[f"value_g{level}"]
        if was != now:
            records.append(
                dict(
                    source={"path": source["path"], "sha256": source["sha256"]},
                    object=f"series:g{level}",
                    prop="data",
                    before=was,
                    after=now,
                    locators=[],
                    affected=[f"axes_0.barseries_{level - 1}"],
                    writable=False,
                    reason="r_data_write_unsupported",
                )
            )
    # an outline shows only once it has a colour and a width; a picture without one needs both edits
    given = {(edit["gid"], edit["prop"]) for edit in document["overrides"]}
    for edit in document["overrides"]:
        record = dict(
            source={"path": source["path"], "sha256": source["sha256"]},
            object=edit["gid"],
            prop=edit["prop"],
            before=view["before"].get(edit["gid"], {}).get(edit["prop"]),
            after=edit["value"],
            locators=[],
            affected=[edit["gid"]],
            writable=False,
            reason="",
        )
        records.append(record)
        if at := _TITLE.fullmatch(edit["gid"]):
            _plan_title(record, document["chart"]["model"]["texts"][int(at[1])]["id"])
            continue
        at, value = _BAR.fullmatch(edit["gid"]), edit["value"]
        if not at or edit["prop"] not in ("facecolor", "edgecolor", "linewidth"):
            record["reason"] = "r_write_only_bar_colours"
            continue
        if edit["prop"] == "linewidth":
            if not (type(value) in (int, float) and 0 <= value < math.inf):
                record["reason"] = "r_width_unrecognised"
                continue
        elif not (isinstance(value, str) and re.fullmatch(r"#[0-9A-Fa-f]{6}", value)):
            record["reason"] = "r_colour_unrecognised"
            continue
        level = int(at[1]) + 1
        bars = sorted((b for b in facts["bars"] if b["level"] == level), key=lambda b: b["x"])
        if at[2] is not None:  # one bar; without it, the whole group
            bars = bars[int(at[2]) : int(at[2]) + 1]
        if not bars:
            record["reason"] = "r_bar_not_found"
            continue
        other = {"edgecolor": "linewidth", "linewidth": "edgecolor"}.get(edit["prop"])
        owners = {edit["gid"], f"axes_0.barseries_{level - 1}"}
        if other and not all(bar.get("edge_width") for bar in bars):
            if not any((gid, other) in given for gid in owners):
                record["reason"] = "r_edge_not_drawn"
                continue
        record["locators"] = [
            dict(
                category=facts["categories"][bar["category"] - 1],
                group=facts["levels"][level - 1] if facts["levels"] else None,
            )
            for bar in bars
        ]
        if at[2] is None:
            record["affected"] += [f"{edit['gid']}.bar_{i}" for i in range(len(bars))]
        record["writable"] = True
    return records


def _plan_title(record: dict, name: str) -> None:
    """Whether an edit of the figure's title, subtitle or caption can go into the script."""
    prop, value = record["prop"], record["after"]
    if prop == "text" and isinstance(value, str):
        record["writable"] = True
    elif prop == "fontsize" and type(value) in (int, float) and 0 < value < math.inf:
        record["writable"] = True
    elif prop == "color" and isinstance(value, str) and re.fullmatch(r"#[0-9A-Fa-f]{6}", value):
        record["writable"] = True
    else:
        record["reason"] = "r_write_only_title_text_size_colour"
    if record["writable"]:
        record["locators"] = [dict(title=name)]


def _title_call(plot: str, record: dict) -> str:
    title, value = record["locators"][0]["title"], record["after"]
    if record["prop"] == "text":
        if chartmodel.literal_dollars(value):  # show in R what the preview shows
            value = value.replace(r"\$", "$")
        return f"{plot} <- {plot} + ggplot2::labs({title} = {_literal(value)})"
    setting = f"size = {value:.6g}" if record["prop"] == "fontsize" else f'colour = "{value}"'
    return f"{plot} <- {plot} + ggplot2::theme(plot.{title} = ggplot2::element_text({setting}))"


# r_chart.R's stroke(): ggplot2 linewidth -> points
_POINTS_PER_LINEWIDTH = 72.27 / 25.4 * 0.75


def _literal(value) -> str:
    return "NULL" if value is None else json.dumps(value, ensure_ascii=False)


def picture_differs(theirs: list, preview: bytes) -> bool:
    """Whether the preview shows something other than the marks R drew."""
    return bool(_compare(theirs, display(preview.decode("utf-8"))))


def write(document: dict, records: list[dict], out_path: Path) -> None:
    """Copy the script and add one call per record just before its closing ``print``."""
    script = Path(document["source"]["path"])
    lines = script.read_text(encoding="utf-8").split("\n")
    code = [i for i, t in enumerate(lines) if t.strip() and not t.lstrip().startswith("#")]
    printed = _PRINT.match(lines[code[-1]]) if code else None
    _need(printed, "r_last_statement_not_print")
    _need(records, "r_nothing_to_write")
    name = printed[1]
    calls = []
    for record in records:
        if _TITLE.fullmatch(record["object"]):
            calls.append(_title_call(name, record))
            continue
        column = {"facecolor": "fill", "edgecolor": "colour", "linewidth": "linewidth"}
        column = column[record["prop"]]
        value = (  # points back to ggplot2's millimetres
            f"{record['after'] / _POINTS_PER_LINEWIDTH:.6g}"
            if column == "linewidth"
            else f'"{record["after"]}"'
        )
        group = record["locators"][0]["group"]
        where = [(found["category"], found["group"]) for found in record["locators"]]
        if ".bar_" not in record["object"] and group is not None:
            # A whole group also repaints its legend key; its fill lives in the scale.
            if column == "fill":
                calls.append(
                    f"{name} <- tavotto_group({name}, group = {_literal(group)}, fill = {value})"
                )
                continue
            where = [(None, group)]
        calls += [
            f"{name} <- tavotto_bar({name}, category = {_literal(category)}, "
            f"group = {_literal(level)}, {column} = {value})"
            for category, level in where
        ]
    helper = (_R / "r_chart_helpers.R").read_text(encoding="utf-8").rstrip("\n").split("\n")
    text = "\n".join([*lines[: code[-1]], *helper, *calls, *lines[code[-1] :]])
    with tempfile.TemporaryDirectory() as tmp:
        copied = Path(tmp) / script.name
        copied.write_text(text, encoding="utf-8")
        # It must still run next to the original's files and stay expressible.
        home = str(script.parent)
        facts = _run(copied, Path(tmp), home=home)
        source = (Path(tmp) / "source.svg").read_text(encoding="utf-8")
    Path(out_path).write_text(text, encoding="utf-8")
    # 紧接着的核对要打开同一份内容，不必让 R 再跑一次
    _ran.copy = ((_hash(out_path), home), (facts, source))
