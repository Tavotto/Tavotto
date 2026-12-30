"""Match trained discrete guides to layers, then verify every key against R."""

from __future__ import annotations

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
    _items,
    _look,
    _style,
    landmarks,
)
from .text import _plain


def _groups(layers):
    entries = {}
    for layer in layers:
        for key, sample in layer.geometry.keys(layer):
            entries.setdefault(key, []).append(sample)
    return entries


def collect(layers) -> list:
    """One entry per (guide, scale value), retaining samples in layer order."""
    return list(_groups(layers).values())


def _gid(i):
    return f"fig.legend_{i - 1}" if i else "axes_0.legend"


def split(svg: str, guides: list, *, source=False):
    """Partition data and guides by draw provenance, even when they overlap.

    R records each guide's span in the drawing stream. The scaffold already
    owns a group per Legend. Keep definitions for marker references. The final
    paint, order and text comparisons always see the original complete SVG.
    """
    if not guides:
        return svg, []
    root = ET.fromstring(svg.encode())
    if source:
        tags = {_SVG + t for t in ("path", "circle", "rect", "line", "polyline", "polygon", "text")}
        nodes = [n for n in root.iter() if n.tag in tags]
        groups = [nodes[slice(*guide["span"])] for guide in guides]
    else:
        groups = [root.findall(f".//*[@id='{_gid(i)}']") for i in range(len(guides))]
    parents = {child: parent for parent in root.iter() for child in parent}
    pieces = []
    for group in groups:
        piece = ET.Element(_SVG + "svg")
        if source:
            piece.set("class", "svglite")
        else:
            piece.extend(root.iter(_SVG + "defs"))
        for node in group:
            parents[node].remove(node)
            piece.append(node)
        pieces.append(ET.tostring(piece, "unicode"))
    return ET.tostring(root, "unicode"), pieces


def paint(svg: str, shared=None) -> list:
    """Visible rectangles, including overlaid swatches and their outlines."""
    root = ET.fromstring(svg.encode())
    default, unsaid = _default_stroke(root), _default_fill(root)
    shared = shared or {}
    found, seen = [], {}
    for _, node in _items(root):
        if node.tag not in (_SVG + "rect", _SVG + "path", _SVG + "polygon"):
            continue
        box = _box(node)
        if not box:
            continue
        fill, stroke = _fill(node, unsaid), _edge(node, default)
        # A merged key can represent repeated opaque rectangles only if
        # every sample and outline agrees, including white ones.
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
        fill = "" if fill in (None, "NONE", "#FFFFFF") else fill
        stroke = "" if stroke in (None, "NONE") else stroke
        fill = fill and fill + _look(node, "fill")
        stroke = stroke and stroke + _look(node, "stroke")
        if fill or stroke:
            found.append((fill, stroke, *box))
    _need(not any(shared.values()), "r_legend_unrecognised")
    return sorted(found)


def left_edge(found: dict) -> float:
    return found["legends"][0]["rect"][0] - 1 if found["legends"] else float("inf")


@dataclass
class Guide:
    binding: dict
    marks: dict
    paint: list


def read(facts, layers, pieces, marks, put, steps):
    groups, names, guides = _groups(layers), {}, []
    bars = {s.id for layer in layers if layer.kind == "bars" for s in layer.series}
    samples_by_guide = {
        key: style
        for layer in layers
        if hasattr(layer.geometry, "sample_styles")
        for key, style in layer.geometry.sample_styles(layer)
    }
    for index, (info, svg) in enumerate(zip(facts["guides"], pieces, strict=True)):
        grid = {k: v for k, v in info["grid"].items() if v is not None}
        levels = info["levels"]
        rows = [groups.get((info["mapping"], level)) for level in levels]
        _need(rows and all(rows), "r_legend_subset")
        _need(len(info["labels"]) in (0, len(rows)), "r_legend_unrecognised")
        width, height = max(grid["widths"]), max(grid["heights"])
        colors = [
            s[0][1] if isinstance(s[0][1], str) else (i, width, height) for i, s in enumerate(rows)
        ]
        _need(len(set(colors)) == len(colors), "r_legend_colours_repeated")
        keys = landmarks(svg, -float("inf"), set(colors))
        _need(len(keys["keys"]) == len(rows), "r_legend_unrecognised")
        marks["key_edges"].update(keys["key_edges"])
        entries, shared = [], {}
        labels = info["labels"] or [""] * len(rows)
        for i, (samples, text, color) in enumerate(zip(rows, labels, colors, strict=True)):
            label = _plain(text)
            for sid, _ in samples:
                names.setdefault(sid, label)
            entry = dict(index=i, series=samples[0][0], label=label)
            if style := samples_by_guide.get((entry["series"], info["mapping"])):
                entry["sample_style"] = style
            if isinstance(color, str):
                if entry["series"] in bars:
                    entry["sample"] = "series_style"
                swatches = [c for _, c in samples if isinstance(c, str)]
                if len(swatches) > 1:
                    shared[color, keys["keys"][color]] = swatches
            overlay = [sid for sid, key in samples[1:] if isinstance(key, int)]
            if overlay:
                entry["overlay"] = overlay
            entries.append(entry)
        title = info.get("title")
        style = info.get("label_font") or facts["text"]["legend"] or facts["text"]["tick_x"]
        size = style["size"] if style else 10.0
        if any("\n" in name for name in labels):
            steps.append(style.get("step", 1.08))
        _need(
            all(0 <= v <= 1 for v in grid.get("title", {}).get("align", ())), "r_legend_title_align"
        )
        _need(
            all(0 <= v <= 1 for k in ("align", "position", "justify") for v in grid[k]),
            "r_legend_position",
        )
        inset = 0
        if isinstance(colors[0], str):
            x0, _, x1, _ = keys["keys"][colors[0]]
            inset = max(0, (info.get("key_width", grid["widths"][0]) - x1 + x0) / 2 / size)
        _need(inset <= 1, "r_legend_key_size")
        _need(min(*grid["gap"], grid["spacing"]) >= 0, "r_legend_spacing")
        binding = dict(
            id=f"key{index}" if index else "main",
            node=f"legend{index}" if index else "legend",
            axes="panel",
            rect=info["rect"],
            anchor="upper left",
            plot_align={"top": 0, "bottom": 1}.get(info["side"], 1 - grid["position"][1]),
            grid_layout=grid,
            entries=entries,
            key_background=dict(color=info["backing"], inset=inset, rise=0),
        )
        changes = dict(frameon=False, fontsize=size)
        if info["frame"] == "#FFFFFF":
            changes.update(
                frameon=True,
                framealpha=1.0,
                facecolor="#FFFFFF",
                edgecolor="none",
                frame_linewidth=0.0,
                frame_rounded=False,
            )
        if title:
            heading = info.get("title_font") or facts["text"]["legend_title"]
            changes.update(title=_plain(title), title_fontsize=heading["size"])
            if "\n" in title:
                steps.append(heading.get("step", 1.08))
        put(_gid(index), **changes)
        if style and style["color"] != "#000000":
            for i in range(len(labels)):
                put(f"{_gid(index)}.texts_{i}", color=style["color"])
        guides.append(Guide(binding, keys, paint(svg, shared)))
    return guides, names


def verify(found, pieces):
    wrong = []
    for keys, theirs, svg in zip(found["source_keys"], found["source_paint"], pieces, strict=True):
        mine = paint(svg)
        if len(theirs) != len(mine) or any(
            a[:2] != b[:2] or max(abs(x - y) for x, y in zip(a[2:], b[2:])) > TOLERANCE_PT
            for a, b in zip(theirs, mine)
        ):
            wrong.append(_diff("legend_paint"))
        marks = landmarks(svg, -float("inf"), set(keys))
        for color, box in keys.items():
            got = marks["keys"].get(color)
            if not got or max(abs(a - b) for a, b in zip(got, box)) > TOLERANCE_PT:
                wrong.append(_diff("legend_key", color=color))
    return wrong
