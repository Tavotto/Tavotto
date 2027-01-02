"""Read SVG primitives and reject features outside the R adapter's picture checks."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, replace
from itertools import cycle
from xml.etree import ElementTree as ET

from . import TOLERANCE_PT, _diff, _need

_SVG = "{http://www.w3.org/2000/svg}"
_COORDINATE = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")


def _numbers(text):
    return [float(v) for v in _COORDINATE.findall(text)]


def _style(node, name):
    found = re.search(rf"(?<![\w-]){name}: *(#[0-9a-fA-F]{{6}}|none|[\d.]+)", node.get("style", ""))
    return found and found[1].upper()


def _fill(node, default):
    """The colour a shape is filled with: SVG fills with black unless told otherwise."""
    if _opacity(node, "fill") == 0:
        return "NONE"
    found = _style(node, "fill") or node.get("fill")
    return default if found is None else found.upper()


def _empty_rect(node):
    # A zero-sized SVG rectangle paints nothing, including its stroke.
    # A closed path through the same corners can still stroke a whole side.
    return node.tag == _SVG + "rect" and any(
        float(node.get(dim, "0").rstrip("pt%")) == 0 for dim in ("width", "height")
    )


def _edge(node, default):
    """The colour of a shape's outline; a line of no width is no outline."""
    width = _style(node, "stroke-width")
    if (
        _empty_rect(node)
        or (width is not None and float(width) == 0)
        or _opacity(node, "stroke") == 0
    ):
        return "NONE"
    return _style(node, "stroke") or default


def _opacity(node, part):
    return float(_style(node, "opacity") or 1) * float(_style(node, f"{part}-opacity") or 1)


def _look(node, part: str) -> str:
    """What a colour alone does not say about one side of a shape or about a text:
    whether its line is broken and how opaque it is; empty for solid and opaque."""
    mark = ""
    if part == "stroke" and (_word(node, "stroke-dasharray") or "none") != "none":
        mark += "~broken"
    opacity = _opacity(node, part)
    return mark if opacity > 0.999 else f"{mark}@{opacity:.2f}"


def _word(node, name):
    found = re.search(rf"(?<![\w-]){name}: *([^;]+)", node.get("style", ""))
    return found and found[1].strip().lower()


def _default_fill(root):
    """svglite's style sheet fills nothing; plain SVG fills black."""
    return "NONE" if any(n.get("class") == "svglite" for n in root) else "#000000"


def _box(node):
    """Only four corners in perimeter order are a rectangle, never an open path."""
    if node.tag == _SVG + "rect":
        x0, y0 = float(node.get("x", "0")), float(node.get("y", "0"))
        w, h = node.get("width", "0"), node.get("height", "0")
        if w.endswith("%") or h.endswith("%"):
            return None
        return x0, y0, x0 + float(w.rstrip("pt")), y0 + float(h.rstrip("pt"))
    return closed_box(_vertices(node), singleton=node.tag == _SVG + "polygon")


def closed_box(values, *, singleton=False):
    # grid emits an isolated ribbon sample as a two-vertex closed polygon.
    if not (len(values) == 4 or singleton and len(values) == 2) or any(
        x != a and y != b for (x, y), (a, b) in zip(values, values[1:] + values[:1])
    ):
        return None
    x, y = zip(*values)
    if len(set(values)) != len(set(x)) * len(set(y)):
        return None
    return min(x), min(y), max(x), max(y)


def _vertices(node):
    if node.tag == _SVG + "polygon":
        points = _numbers(node.get("points", ""))
    elif node.tag == _SVG + "path" and node.get("d", "").rstrip().endswith(("z", "Z")):
        if "C" in node.get("d"):
            return []
        points = _numbers(node.get("d"))
    else:
        return []
    pairs = list(zip(points[::2], points[1::2]))
    # fill_between wraps the two sampled boundaries with their lower
    # endpoints. Remove only these redundant vertices, after checking the
    # two runs have exactly the same abscissae in reverse order.
    if node.tag == _SVG + "path" and len(pairs) >= 6:
        mid = len(pairs) // 2
        # A path with no brush may also repeat the closing vertex.
        upper, lower = pairs[1:mid], pairs[mid + 1 : 2 * mid]
        if (
            pairs[0] == lower[-1]
            and pairs[mid] == lower[0]
            and pairs[-1] == pairs[0]
            and all(a[0] == b[0] for a, b in zip(upper, reversed(lower)))
        ):
            return upper + lower
    # An explicitly sampled end is still a vertex when the two heights
    # round to the same SVG coordinate. Preserve it on both boundaries.
    if (
        node.tag == _SVG + "polygon"
        and len(pairs) % 2 == 0
        and all(a[0] == b[0] for a, b in zip(pairs, reversed(pairs)))
    ):
        return pairs
    if pairs and pairs[0] == pairs[-1] and (len(pairs) != 4 or len(set(pairs)) > 2):
        return pairs[:-1]
    return pairs


def _default_stroke(root):
    """svglite strokes whatever does not say otherwise in black, from its style sheet."""
    return "#000000" if any(n.get("class") == "svglite" for n in root) else None


def _defined(root) -> set:
    """Nodes that only define shapes or clip areas and are not drawn themselves."""
    hidden = (_SVG + "defs", _SVG + "clipPath")
    return {n for d in root.iter() if d.tag in hidden for n in d.iter()}


def _items(root, *, include_empty=False):
    """Original node (for clipping and ownership), then the shape in page points.

    The SVG renderer reuses marker paths with <use> and writes all the runs of a
    broken line as a single path. svglite writes each occurrence and run separately.
    """
    hidden = _defined(root)
    paths = {p.get("id"): p for p in hidden if p.tag == _SVG + "path" and p.get("id")}
    for node in root.iter():
        if node in hidden or (not include_empty and _empty_rect(node)):
            continue
        if node.tag == _SVG + "use":
            ref = node.get("{http://www.w3.org/1999/xlink}href") or node.get("href", "")
            path = paths.get(ref[1:])
            if path is None:
                yield node, node
                continue
            shifts = (float(node.get("x", 0)), float(node.get("y", 0)))
            delta = cycle(shifts)
            d = _COORDINATE.sub(lambda m: " " + str(float(m[0]) + next(delta)), path.get("d", ""))
            style = path.get("style", "") + ";" + node.get("style", "")
        elif node.tag == _SVG + "path":
            d, style = node.get("d", ""), node.get("style", "")
        else:
            yield node, node
            continue
        for run in re.findall(r"M[^M]+", d):
            if len(_numbers(run)) > 2:  # a move alone leaves no ink
                yield node, ET.Element(_SVG + "path", d=run, style=style)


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
    "circle": {"cx", "cy", "r", "style"},
    "line": {"x1", "y1", "x2", "y2", "style"},
    "polygon": {"points", "style"},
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
    "circle": {"fill": rf"{_HEX}|none", **_SHAPE_STYLE},
    "polygon": {"fill": rf"{_HEX}|none", **_SHAPE_STYLE},
    "line": {"fill": "none", **_SHAPE_STYLE},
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


def _unread(
    svg: str,
    *,
    data_shapes=(),
    translucent=False,
    legend_spans=(),
    text_spans=(),
    dashed_boxes=(),
    dashed_slots=(),
):
    """The first thing in R's drawing that is neither read nor compared, as
    (reason code, what it is); None when there is none."""
    root = ET.fromstring(svg.encode("utf-8"))
    areas = {node.get("id") for node in root.iter(_SVG + "clipPath")}
    boxes = list(dashed_boxes)
    faced = (*legend_spans, *text_spans)
    at = 0
    for node in root.iter():
        tag = node.tag.removeprefix(_SVG)
        if tag not in _ATTRIBUTES:
            return _REFUSED_ELEMENTS.get(tag, "r_shape_unrecognised"), tag
        if tag in ("circle", "line", "polygon") and tag not in data_shapes:
            return "r_shape_unrecognised", tag
        for name, value in node.attrib.items():
            if name not in _ATTRIBUTES[tag]:
                return "r_style_unrecognised", f"{tag}.{name}"
            used = re.fullmatch(r"url\(#(.+)\)", value) if name == "clip-path" else None
            if name == "clip-path" and not (used and used[1] in areas):
                return "r_style_unrecognised", f"{tag}.{name}={value}"
            if name == "transform" and not re.fullmatch(_TURNED_TEXT, value):
                return "r_transform", value
        if tag == "polyline" and tag not in data_shapes:
            ends = _numbers(node.get("points", ""))
            if len(ends) != 4 or min(abs(ends[0] - ends[2]), abs(ends[1] - ends[3])) > 1e-3:
                return "r_shape_unrecognised", "polyline that is not level or upright"
        if tag in _STYLE:
            # The device counts shapes and texts, including clip rectangles.
            styled = tag == "text" and any(start <= at < end for start, end in faced)
            box = tag == "rect" and at in dashed_slots
            if tag == "polygon" and boxes and _word(node, "stroke-dasharray"):
                candidate = rectangle(node, "NONE", "#000000")
                if candidate and not any(start <= at < end for start, end in legend_spans):
                    for i, expected in enumerate(boxes):
                        if candidate.matches(expected):
                            boxes.pop(i)
                            box = True
                            break
            if found := _unread_style(node, tag, tag in data_shapes, translucent, styled, box):
                return found
            at += 1
    return None


def _unread_style(node, tag, data, translucent, styled=False, box=False):
    pairs = dict(
        (part.split(":", 1)[0].strip(), part.split(":", 1)[1].strip())
        for part in node.get("style", "").split(";")
        if part.strip()
    )
    # svglite strokes in black what does not say otherwise; how an absent stroke looks is moot
    stroked = tag != "text" and pairs.get("stroke") != "none"
    for name, value in pairs.items():
        if styled and (
            (name == "font-weight" and value in ("bold", "700"))
            or (name == "font-style" and value == "italic")
        ):
            continue
        if not stroked and name.startswith("stroke-"):
            continue
        if value.lower() == "none" and name == "stroke-dasharray":
            continue
        if name == "stroke-dasharray" and (box or data and tag in ("line", "polyline")):
            if re.fullmatch(rf"{_NUMBER}(,\s*{_NUMBER})+", value):
                continue
        if data and tag == "polyline" and name == "stroke-linejoin" and value == "bevel":
            continue
        if (data or (tag == "rect" and translucent)) and name in ("stroke-opacity", "fill-opacity"):
            if re.fullmatch(_NUMBER, value) and 0 <= float(value) <= 1:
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
    styles = re.findall(r"bold|italic|oblique|[1-9]00", " ".join(face))
    return dict(
        text="".join(node.itertext()).strip(),
        x=float(x),
        y=float(y),
        family=family[1] if family else None,
        size=float(size[1]) if size else None,
        color=(fill[1].upper() if fill else "#000000") + _look(node, "fill"),
        face="".join(sorted("bold" if s == "700" else s for s in styles if s != "400")),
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
    dashed: bool = False

    def matches(self, other: Primitive) -> bool:
        return (
            self.kind == other.kind
            and self.style == other.style
            and self.dashed == other.dashed
            and point_distance(
                self.points, other.points, ring=self.kind == "polygon" and not self.dashed
            )
            <= TOLERANCE_PT
        )


def rectangle(node, fill, stroke) -> Primitive | None:
    if not (box := _box(node)):
        return None
    return Primitive("rect", box, _colors(node, fill, stroke))


def _colors(node, fill, stroke):
    edge = _edge(node, stroke)
    return _fill(node, fill), None if edge == "NONE" else edge


def polyline(node, fill, stroke) -> Primitive | None:
    if node.tag == _SVG + "line":
        values = [float(node.get(k, 0)) for k in ("x1", "y1", "x2", "y2")]
    elif node.tag == _SVG + "polyline":
        values = _numbers(node.get("points", ""))
    elif node.tag == _SVG + "path" and re.fullmatch(r"M[\s\d.,+\-eEL]+", node.get("d", "")):
        values = _numbers(node.get("d"))
    else:
        return None
    if len(values) >= 4 and not len(values) % 2:
        return Primitive("line", tuple(values), (_edge(node, stroke),))
    return None


def circle(node, fill, stroke) -> Primitive | None:
    if node.tag == _SVG + "circle":
        values = tuple(float(node.get(k, 0)) for k in ("cx", "cy", "r"))
    elif node.tag == _SVG + "path" and node.get("d", "").count("C") == 8:
        # Matplotlib's unit circle consists of eight cubic arcs. Check both
        # handles of every arc, not just the four extrema of the path.
        points = _numbers(node.get("d"))
        if len(points) != 50:
            return None
        x, y = points[0], (points[1] + points[25]) / 2
        radius = points[1] - y
        for i in range(8):
            a, b = i * math.pi / 4, (i + 1) * math.pi / 4
            u, v, s, t = math.sin(a), math.cos(a), math.sin(b), math.cos(b)
            h = 0.2652031
            controls = (u + h * v, v - h * u, s - h * t, t + h * s, s, t)
            for j, expected in enumerate(controls):
                if abs(points[2 + 6 * i + j] - (x, y)[j % 2] - radius * expected) > 1e-4:
                    return None
        values = x, y, radius
    else:
        return None
    return Primitive("circle", values, _colors(node, fill, stroke))


def point_distance(before, after, *, ring):
    """Max coordinate deviation, with equivalent traversals of a solid closed ring.

    Device rounding can change which of several adjacent vertices is leftmost.
    Keep the original vertex order for dashes, whose phase starts at vertex zero.
    """
    if len(before) != len(after):
        return math.inf
    if not ring:
        return max((abs(a - b) for a, b in zip(before, after)), default=0.0)
    best = math.inf
    for start in range(0, len(after), 2):
        first = max(abs(before[0] - after[start]), abs(before[1] - after[start + 1]))
        if first > TOLERANCE_PT or first >= best:
            continue
        for direction in (1, -1):
            off = first
            for i in range(2, len(before), 2):
                j = (start + direction * i) % len(after)
                off = max(off, abs(before[i] - after[j]), abs(before[i + 1] - after[j + 1]))
                if off > TOLERANCE_PT or off >= best:
                    break
            else:
                best = off
                if best == 0:
                    return best
    return best


def polygon_points(pairs):
    return tuple(v for pair in pairs for v in pair)


def dashed_rectangle(node, fill, stroke):
    """A broken outline is one closed path, with a phase tied to its first vertex."""
    if not _word(node, "stroke-dasharray") or not (box := _box(node)):
        return None
    if node.tag == _SVG + "rect":
        a, b, c, d = box
        points = (a, b, c, b, c, d, a, d)
    else:
        points = polygon_points(_vertices(node))
    return Primitive("polygon", points, _colors(node, fill, stroke), dashed=True)


def polygon(node, fill, stroke) -> Primitive | None:
    pairs = _vertices(node)
    if len(pairs) < 3 or _box(node):
        return None
    colors = _colors(node, fill, stroke)
    dashed = bool(colors[1] and _numbers(_word(node, "stroke-dasharray") or ""))
    return Primitive("polygon", polygon_points(pairs), colors, dashed=dashed)


def primitives(
    source: str,
    left: float,
    panel: dict,
    background,
    readers,
    gids,
    frame,
    scaffold=(),
    symbol_gids=(),
) -> list[Primitive]:
    """The ordered data shapes, before clipping or occlusion. Skip the page,
    panel background and frame, not a data rectangle that fills the panel."""
    root = ET.fromstring(source.encode("utf-8"))
    area = _corners(panel)
    fill, stroke = _default_fill(root), _default_stroke(root)
    paper = (background or "none").upper()
    page = _numbers(root.get("viewBox", ""))
    groups = {*gids, "axes_0.background"}

    def owner_of(group):
        gid = group.get("id", "")
        if gid in groups:
            return gid
        if symbol_gids and (run := re.fullmatch(r"(.+)\.symbols_[1-9][0-9]*", gid)):
            if run[1] in symbol_gids:
                return run[1]
        return None

    parents = {n: owner for g in root.iter(_SVG + "g") if (owner := owner_of(g)) for n in g.iter()}
    if symbol_gids:
        parents.update((n, owner) for n in root.iter(_SVG + "use") if (owner := owner_of(n)))
    result = []
    layout = list(scaffold)
    for original, node in _items(root, include_empty=True):
        found = [shape for read in readers if (shape := read(node, fill, stroke)) is not None]
        # Account for layout rectangles even for geometries without a rectangle reader.
        shape = found[0] if found else rectangle(node, fill, stroke)
        if shape is None:
            continue
        owner = parents.get(original)
        if shape.kind != "rect" and owner not in gids:
            if (
                gids
                or min(shape.points[::2] if shape.kind != "circle" else shape.points[:1]) >= left
            ):
                continue
            if shape.kind == "line" and len(shape.points) == 4:
                # A data line can cover a grid line exactly. Only the first
                # stroke corresponding to each actual grid or tick is layout.
                match = next((s for s in layout if s.matches(shape)), None)
                if match:
                    layout.remove(match)
                    continue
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


def _sample_boxes(root, left, samples):
    """The centre of a legend cell is shared by all its sample artists, even
    when the theme leaves the cell transparent. Keep their full paint for display().
    """
    _, width, height = samples[0]
    centers = []
    fill, edge = _default_fill(root), _default_stroke(root)
    for _, node in _items(root):
        if box := _box(node):
            x0, y0, x1, y1 = box
            if x1 - x0 > width + TOLERANCE_PT or y1 - y0 > height + TOLERANCE_PT:
                continue
            x, y = (x0 + x1) / 2, (y0 + y1) / 2
        elif dot := circle(node, fill, edge):
            x, y = dot.points[:2]
        elif shape := polyline(node, fill, edge) or polygon(node, fill, edge):
            if min(shape.points[::2]) < left:
                continue
            count = len(shape.points) // 2
            x, y = (sum(shape.points[k::2]) / count for k in (0, 1))
        else:
            continue
        if x >= left and not any(max(abs(x - u), abs(y - v)) < 0.05 for u, v in centers):
            centers.append((x, y))
    if len(centers) != len(samples):
        return {}
    # Both devices paint samples in guide order. It may run down columns
    # or across rows. Equal baselines can also differ after SVG rounding.
    return {
        key: (x - width / 2, y - height / 2, x + width / 2, y + height / 2)
        for key, (x, y) in zip(samples, centers, strict=True)
    }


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
    if samples := sorted(k for k in fills if isinstance(k, tuple)):
        keys.update(_sample_boxes(root, legend_left, samples))
    return dict(texts=texts, keys=keys, key_edges=edges)


def _corners(panel: dict) -> tuple:
    return panel["x0"], panel["y0"], panel["x1"], panel["y1"]


def _inside(mark, box):
    return box and box["x0"] <= mark["x"] <= box["x1"] and box["y0"] <= mark["y"] <= box["y1"]
