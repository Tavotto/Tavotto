"""Read the legend by its key colours and text positions."""

from __future__ import annotations

from xml.etree import ElementTree as ET

from . import _need
from .svg import _SVG, _box, _default_fill, _default_stroke, _defined, _edge, _fill, _inside, _look
from .text import _joined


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
