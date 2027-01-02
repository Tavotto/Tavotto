"""Draw geom_text labels at their built data positions, with R's baseline offsets."""

from __future__ import annotations

import math
import re

from tavotto.engine.manifest_fields import signed_rotation

from . import _literal, _need, axes, text

OBJECT = text.TITLE
ID = re.compile(r"l([1-9]\d*)_label([1-9]\d*)")


def objects(item):
    # A label owns a figure text, never a synthetic series.
    return "texts", "texts", 0


def read(item):
    return {r["row"]: r for r in item["data"]}


def data_records(layer):
    return ()


def split(layers, marks):
    """Claim panel labels before matching titles, ticks and guides by their cells."""
    rows = [(layer, row) for layer in layers if layer.kind == "labels" for row in layer.rows]
    if not rows:
        return [], marks, None
    # A clipped glyph can be visible even when its anchor lies above the
    # panel. In a ggplot gtable the panel precedes axes, titles and guides.
    count = sum("hidden" not in row for _, row in rows)
    drawn, remaining = marks["texts"][:count], marks["texts"][count:]
    _need(len(drawn) == count, code="r_label_layout")
    claimed, metrics = [], []
    marks_in_order = iter(drawn)
    for layer, row in rows:
        if hidden := row.get("hidden"):
            claimed.append((layer, row, hidden))
            continue
        mark = next(marks_in_order)
        face = ("", "bold", "italic", "bolditalic")[row.get("face", 1) - 1]
        _need(mark.get("face", "") == face, "r_styled_text")
        _need(
            mark["text"] == row["text"].strip()
            and mark["color"] == row["color"]
            and abs(mark["size"] - row["size"]) <= 0.05
            and mark["width"] is not None,
            code="r_label_layout",
        )
        claimed.append((layer, row, mark))
        metrics.append((mark, (row["ascent"], row["descent"])))
    metrics.extend((mark, None) for mark in remaining)
    return claimed, dict(marks, texts=remaining), metrics


def build(claimed, panel, texts, put, *, clip):
    """Append labels after page titles so their existing figure text IDs stay stable."""
    for layer, row, mark in claimed:
        key = f"l{layer.index}_label{row['row']}"
        gid = f"fig.texts_{len(texts)}"
        if "hidden" in row:
            put(gid, visible=False)
            x, y = mark["x"], mark["y"]
        else:
            x = mark["x"] - axes.position(layer.axes, panel, "x", row["x"])
            y = axes.position(layer.axes, panel, "y", row["y"]) - mark["y"]
        texts.append(
            dict(
                id=key,
                node=key,
                data_anchor=dict(axes="panel", x=row["x"], y=row["y"]),
                rotation_mode="anchor",
                **({"clip_to_axes": True} if clip else {}),
                x=x,
                y=y,
                text=text._plain(row["text"]),
                fontsize=row["size"],
                color=row["color"],
            )
        )
        if mark["align"] != "left":
            put(gid, ha=mark["align"])
        if mark["angle"]:
            put(gid, rotation=signed_rotation(mark["angle"]))
        if row.get("face"):
            put(gid, **text.face_style(row["face"]))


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
    visibility = prop == "visible" and isinstance(value, bool)
    if not (
        layer
        and layer.kind == "labels"
        and row in layer.data
        and (
            position
            or turn
            or (visibility and layer.data[row].get("annotation"))
            or text.writable(prop, value)
        )
        and (prop != "text" or (value.strip() and not re.search(r"[\r\n]", value)))
    ):
        record["reason"] = "r_label_write_unsupported"
        return
    anchor = {"center": 0.5, "right": 1}.get(before.get("ha"), 0)
    target = dict(row=row, anchor=anchor, unit=layer.scale["unit"])
    if turn or visibility:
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
    elif prop in ("rotation", "visible"):
        if prop == "visible":
            field, literal = prop, "TRUE" if value else "FALSE"
        else:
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
