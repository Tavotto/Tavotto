"""Read the legend by its key colours and fit the model to its measured rows."""

from __future__ import annotations

import re
from dataclasses import dataclass
from xml.etree import ElementTree as ET

from . import TOLERANCE_PT, _diff, _need
from .svg import (
    _SVG,
    _box,
    _default_fill,
    _default_stroke,
    _edge,
    _fill,
    _inside,
    _items,
    _look,
    _style,
)
from .text import _joined, _plain


def collect(layers, key_size=None) -> list:
    """One entry per (ggplot guide, scale value), retaining samples in layer order."""
    entries = {}
    for layer in layers:
        for key, sample in layer.geometry.keys(layer):
            if key_size and isinstance(sample[1], int):
                # Key order comes from the combined guide. Colour alone would
                # conflate groups distinguished by shape or line type.
                sample = sample[0], (sample[1], key_size["width"], key_size["height"])
            entries.setdefault(key, []).append(sample)
    return list(entries.values())


def _legend_rows(marks: dict, box: dict, facts: dict, entries: list):
    """(title mark or None, rows, key height) as R drew them, rows top to bottom.

    Levels are told apart by key colour and texts by where they sit, so labels may
    repeat, read like the title or be listed in any order.
    """
    cell_w = facts["legend_key"]["width"]
    rows = []
    # Two keys of one colour cannot be told apart, so neither can their labels.
    colors = [samples[0][1] for samples in entries]
    _need(len(set(colors)) == len(colors), "r_legend_colours_repeated")
    for samples in entries:
        series, color = samples[0]
        _need(color in marks["keys"], "r_legend_unrecognised")
        # R grows a key to the height of a taller label; the colour box sits the
        # same distance inside it on every side, so read the height off the drawing.
        x0, y0, x1, y1 = marks["keys"][color]
        cell_h = y1 - y0 + cell_w - (x1 - x0)
        left, top = (x0 + x1 - cell_w) / 2, (y0 + y1 - cell_h) / 2
        rows.append(
            dict(series=series, samples=samples, color=color, key=(x0, y0, x1, y1), x=left, y=top)
        )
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


def paint(svg: str, left: float, guide=None) -> list:
    """Visible boxes in the legend area: (fill, outline, x0, y0, x1, y1).

    Covers key backgrounds, keys and a legend's own box.
    """
    root = ET.fromstring(svg.encode("utf-8"))
    default = _default_stroke(root)
    unsaid = _default_fill(root)
    shared = {}
    for row in guide.rows if guide else ():
        rectangles = [color for _, color in row["samples"] if isinstance(color, str)]
        if len(rectangles) > 1:
            shared[(row["color"], row["key"])] = rectangles
    found, seen, white = [], {}, []
    for _, node in _items(root):
        if node.tag not in (_SVG + "rect", _SVG + "path", _SVG + "polygon"):
            continue
        box = _box(node)
        if not box or box[0] < left:
            continue
        fill, stroke = _fill(node, unsaid), _edge(node, default)
        # Count every sample before white paint is elided. A merged key can
        # represent repeated opaque rectangles only if their outlines agree too.
        if (samples := shared.get((fill, box))) is not None:
            _need(
                samples and samples.pop() == fill and not _look(node, "fill"),
                "r_legend_unrecognised",
            )
            edge = stroke, _look(node, "stroke"), _style(node, "stroke-width")
            if box in seen:
                _need(edge == seen[box], "r_legend_unrecognised")
                continue
            seen[box] = edge
        if (
            guide
            and node.tag == _SVG + "rect"
            and fill == "#FFFFFF"
            and stroke in (None, "NONE")
            and not _look(node, "fill")
        ):
            white.append(box)
        fill = "" if fill in (None, "NONE", "#FFFFFF") else fill
        stroke = "" if stroke in (None, "NONE") else stroke
        fill = fill and fill + _look(node, "fill")
        stroke = stroke and stroke + _look(node, "stroke")
        if fill or stroke:
            found.append((fill, stroke, *box))
    _need(not any(shared.values()), "r_legend_unrecognised")
    if guide:
        # An opaque cell can cover a point in the preceding row. A white
        # legend frame alone must not turn transparent cells into opaque ones.
        guide.white_keys = all(
            isinstance(row["color"], tuple)
            and any(max(abs(a - b) for a, b in zip(row["key"], rect)) < 0.1 for rect in white)
            for row in guide.rows
        )
    return sorted(found)


def left_edge(found: dict) -> float:
    return found["legends"][0]["rect"][0] - 1 if found["legends"] else float("inf")


@dataclass
class Guide:
    box: dict
    keys: dict
    names: dict[str, str]
    title: dict | None
    rows: list[dict]
    cell_height: float
    white_keys: bool = False


def read(facts: dict, marks: dict, entries: list) -> Guide | None:
    """Get series names in scale order and entries in drawing order from the same keys."""
    box = facts["cells"].get("legend")
    if not entries:
        return None
    _need(box and facts["legend_key"], "r_legend_unrecognised")
    title, rows, cell_h = _legend_rows(marks, box, facts, entries)
    names = {}
    for row in rows:
        for series, _ in row["samples"]:
            names[series] = _plain(row["text"]["text"]) if row["text"] else ""
    return Guide(box, marks["keys"], names, title, rows, cell_h)


def build(facts, guide: Guide | None, boxes, put, targets, steps) -> list:
    legends = []
    if guide:
        _need(len(guide.keys) == len(guide.rows), "r_legend_unrecognised")
        legend, names = guide.box, guide.names
        title, rows, cell_h = guide.title, guide.rows, guide.cell_height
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
            for f in boxes
            if f[0]
            and abs(f[4] - f[2] - cell_w) < 0.1
            and abs(f[5] - f[3] - cell_h) < 0.1
            and not any(
                f[0] == color and max(abs(a - b) for a, b in zip(f[2:], box)) < 0.1
                for color, box in samples
            )
        ]
        background = "#FFFFFF" if guide.white_keys else "none"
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
                    color=re.split("[~@]", backing[0][0])[0] if backing else background,
                    rise=0.0,
                    inset=(
                        0.1 * cell_w / size
                        if isinstance(first["color"], tuple)
                        else max(0.0, (cell_w - (x1 - x0)) / 2 / size)
                    ),
                ),
                entries=[
                    dict(
                        index=i,
                        series=r["series"],
                        label=names[r["series"]],
                        **({"sample": "series_style"} if isinstance(r["color"], str) else {}),
                    )
                    for i, r in enumerate(rows)
                ],
            )
        )
        for entry, row in zip(legends[0]["entries"], rows):
            overlay = [sid for sid, key in row["samples"][1:] if isinstance(key, tuple)]
            if overlay:
                entry["overlay"] = overlay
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
    return legends


def calibrate(result: dict, marks: dict, ours) -> None:
    targets = result["targets"]
    if "key" in targets:
        first = marks["keys"].get(targets["key_color"])
        _need(first, "r_render_missing_key")
        entry, moved = result["legends"][0], 0.0
        if "legend_title" in targets:
            want, got = targets["legend_title"], ours(targets["legend_title"])
            moved = (targets["key"][1] - want["y"]) - (first[1] - got["y"])
            entry["title_gap"] += moved / result["legend_size"]
        # ggplot centres a label beside its key; match that by raising the key.
        raised, label = 0.0, targets.get("key_label")
        if label:
            got = ours(label)
            raised = (label["y"] - targets["key"][1]) - (got["y"] - first[1])
            entry["key_background"]["rise"] += raised / result["legend_size"]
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
        fitted = spacing["value"] + drift / (rows - 1) / result["legend_size"]
        spacing["value"] = round(fitted, 2)  # legend_spacing_fields reports hundredths


def verify(found: dict, marks: dict, svg: str, left: float) -> list[dict]:
    keys, wrong = found["source_keys"], []
    theirs, mine = found["source_paint"], paint(svg, left)
    if len(theirs) != len(mine) or any(
        a[:2] != b[:2] or max(abs(x - y) for x, y in zip(a[2:], b[2:])) > TOLERANCE_PT
        for a, b in zip(theirs, mine)
    ):
        wrong.append(_diff("legend_paint"))
    for color, box in keys.items():
        got = marks["keys"].get(color)
        if not got or max(abs(a - b) for a, b in zip(got, box)) > TOLERANCE_PT:
            wrong.append(_diff("legend_key", color=color))
    return wrong
