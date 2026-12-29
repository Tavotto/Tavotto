"""Read SVG primitives and reject features outside the R adapter's picture checks."""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from xml.etree import ElementTree as ET

from . import TOLERANCE_PT, _diff, _need

_SVG = "{http://www.w3.org/2000/svg}"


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


@dataclass(frozen=True)
class Primitive:
    """Points in page coordinates, plus the style the geometry needs to check."""

    kind: str
    points: tuple
    style: tuple
    owner: str | None = None

    def matches(self, other: Primitive) -> bool:
        return (
            self.kind == other.kind
            and self.style == other.style
            and len(self.points) == len(other.points)
            and all(abs(a - b) <= TOLERANCE_PT for a, b in zip(self.points, other.points))
        )


def rectangle(node, fill, stroke) -> Primitive | None:
    if node.tag not in (_SVG + "rect", _SVG + "path") or not (box := _box(node)):
        return None
    if node.tag == _SVG + "path":
        coordinates = _numbers(node.get("d", ""))
        x0, y0, x1, y1 = box
        corners = {(x0, y0), (x0, y1), (x1, y0), (x1, y1)}
        if set(zip(coordinates[::2], coordinates[1::2])) != corners:
            return None
    edge = _edge(node, stroke)
    return Primitive("rect", box, (_fill(node, fill), None if edge == "NONE" else edge))


def primitives(
    source: str, left: float, panel: dict, background, readers, gids, frame
) -> list[Primitive]:
    """The ordered data shapes, before clipping or occlusion. Skip the page,
    panel background and frame, not a data rectangle that fills the panel."""
    root = ET.fromstring(source.encode("utf-8"))
    hidden, area = _defined(root), _corners(panel)
    fill, stroke = _default_fill(root), _default_stroke(root)
    paper = (background or "none").upper()
    page = _numbers(root.get("viewBox", ""))
    groups = {*gids, "axes_0.background"}
    parents = {
        n: g.get("id") for g in root.iter(_SVG + "g") if g.get("id") in groups for n in g.iter()
    }
    result = []
    for node in root.iter():
        if node in hidden:
            continue
        found = [shape for read in readers if (shape := read(node, fill, stroke)) is not None]
        # Account for layout rectangles even for geometries without a rectangle reader.
        shape = found[0] if found else rectangle(node, fill, stroke)
        if shape is None:
            continue
        owner = parents.get(node)
        if shape.kind == "rect" and owner not in gids:
            box, (color, edge) = shape.points, shape.style
            if box[0] >= left:
                continue
            if page and max(abs(x - y) for x, y in zip(box, page)) <= TOLERANCE_PT:
                page = None
                continue
            if max(abs(x - y) for x, y in zip(box, area)) <= TOLERANCE_PT:
                if paper and (owner == "axes_0.background" or (background and color == paper)):
                    paper = None
                    continue
                if color == "NONE" and edge and frame:
                    frame = False
                    continue
        _need(found, "r_picture_mismatch", differences=[_diff("unclaimed_marks")])
        _need(len(found) == 1, "r_picture_mismatch", differences=[_diff("duplicate_mark")])
        result.append(replace(shape, owner=owner) if gids else shape)
    return result


def landmarks(svg: str, legend_left: float, fills) -> dict:
    """Where the texts and legend keys of one drawing sit (top-left origin, pt)."""
    root = ET.fromstring(svg.encode("utf-8"))
    texts, keys, edges = [], {}, {}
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
    texts = [m for m in texts if m["text"]]  # a blank line is written but draws nothing
    return dict(texts=texts, keys=keys, key_edges=edges)


def _corners(panel: dict) -> tuple:
    return panel["x0"], panel["y0"], panel["x1"], panel["y1"]


def _inside(mark, box):
    return box and box["x0"] <= mark["x"] <= box["x1"] and box["y0"] <= mark["y"] <= box["y1"]
