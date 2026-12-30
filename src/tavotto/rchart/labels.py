"""Draw geom_text labels at their built data positions, with R's baseline offsets."""

from __future__ import annotations

import math
import re

from tavotto.engine.manifest_fields import signed_rotation

from . import _literal, _need, axes, text
from .svg import _inside

OBJECT = text.TITLE
ID = re.compile(r"l([1-9]\d*)_label([1-9]\d*)")


def objects(item):
    # A label owns a figure text, never a synthetic series.
    return "texts", "texts", 0


def read(item):
    return {r["row"]: r for r in item["data"]}


def data_records(layer):
    return ()


def _check_clip(row, mark, panel):
    # Unlike a ggplot panel, figure texts have no clip. Check the entire label
    # on both sides of its SVG baseline, including any descending glyphs.
    angle = math.radians(mark["angle"])
    c, s = math.cos(angle), math.sin(angle)
    width = mark["width"]
    _need(width is not None, code="r_label_layout")
    left = -width * {"center": 0.5, "right": 1}.get(mark["align"], 0)
    for u in (left, left + width):
        for v in (-row["ascent"], row["descent"]):
            point = dict(x=mark["x"] + c * u + s * v, y=mark["y"] - s * u + c * v)
            _need(_inside(point, panel), code="r_label_clipped")


def split(layers, facts, marks):
    """Claim panel labels before matching titles, ticks and guides by their cells."""
    rows = [(layer, row) for layer in layers if layer.kind == "labels" for row in layer.rows]
    if not rows:
        return [], marks
    panel = facts["cells"]["panel"]
    if facts["clip"]:
        drawn, remaining = [], []
        for mark in marks["texts"]:
            (drawn if _inside(mark, panel) else remaining).append(mark)
    else:
        # With clipping disabled labels may lie outside the panel. In a ggplot
        # gtable the panel is drawn before its axes, titles and guides.
        drawn, remaining = marks["texts"][: len(rows)], marks["texts"][len(rows) :]
    _need(len(drawn) == len(rows), "r_label_clipped" if facts["clip"] else "r_label_layout")
    claimed = []
    for (layer, row), mark in zip(rows, drawn):
        _need(
            mark["text"] == row["text"].strip()
            and mark["color"] == row["color"]
            and abs(mark["size"] - row["size"]) <= 0.05,
            "r_label_layout",
        )
        if facts["clip"]:
            _check_clip(row, mark, panel)
        claimed.append((layer, row, mark))
    return claimed, dict(marks, texts=remaining)


def build(claimed, panel, texts, put):
    """Append labels after page titles so their existing figure text IDs stay stable."""
    for layer, row, mark in claimed:
        key = f"l{layer.index}_label{row['row']}"
        gid = f"fig.texts_{len(texts)}"
        texts.append(
            dict(
                id=key,
                node=key,
                data_anchor=dict(axes="panel", x=row["x"], y=row["y"]),
                rotation_mode="anchor",
                x=mark["x"] - axes.position(layer.axes, panel, "x", row["x"]),
                y=axes.position(layer.axes, panel, "y", row["y"]) - mark["y"],
                text=text._plain(row["text"]),
                fontsize=row["size"],
                color=row["color"],
            )
        )
        if mark["align"] != "left":
            put(gid, ha=mark["align"])
        if mark["angle"]:
            put(gid, rotation=signed_rotation(mark["angle"]))


def plan(layers, record, at, before, item):
    index, row = int(at[1]), int(at[2])
    layer = layers[index - 1] if index <= len(layers) else None
    record.update(layer=index, geometry="labels")
    prop, value = record["prop"], record["after"]
    position = (
        prop == "pos_data"
        and isinstance(value, list)
        and len(value) == 2
        and all(type(v) in (int, float) and math.isfinite(v) for v in value)
    )
    turn = (
        prop == "rotation"
        and item.get("rotation_mode") == "anchor"
        and type(value) in (int, float)
        and -180 <= value <= 180
    )
    if not (
        layer
        and layer.kind == "labels"
        and row in layer.data
        and (position or turn or text.writable(prop, value))
        and (prop != "text" or (value.strip() and not re.search(r"[\r\n]", value)))
    ):
        record["reason"] = "r_label_write_unsupported"
        return
    anchor = {"center": 0.5, "right": 1}.get(before.get("ha"), 0)
    target = dict(row=row, anchor=anchor, unit=layer.scale["unit"])
    if turn:
        target["offset"] = [item["x"], item["y"]]
    record["locators"] = [target]
    record["writable"] = True


def helper():
    return "r_layer_labels.R"


def calls(name, record, at):
    target = record["locators"][0]
    prop, value = record["prop"], record["after"]
    extra = ""
    if prop == "pos_data":
        field = "position"
        literal = f"c({_literal(value[0])}, {_literal(value[1])})"
    elif prop == "rotation":
        field, literal = "angle", _literal(value)
        dx, dy = target["offset"]
        extra = f", c({_literal(dx)}, {_literal(dy)})"
    else:
        field = {"color": "colour", "text": "label", "fontsize": "size"}[prop]
        literal = _literal(text.shown(value) if field == "label" else value)
    return [
        f"{name} <- tavotto_label({name}, {record['layer']}L, {target['row']}L, "
        f'"{field}", {literal}, {target["unit"]}, {target["anchor"]}{extra})'
    ]
