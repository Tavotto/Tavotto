"""Match trained discrete guides to layers, then verify every key against R."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from xml.etree import ElementTree as ET

from tavotto.engine import chartfields, chartmodel

from . import TOLERANCE_PT, Refusal, _diff, _need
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


def owns(guides, gid):
    return any(
        gid == parent or gid.startswith(parent + ".") for parent in map(_gid, range(len(guides)))
    )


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


def _defaults(root):
    if root.get("class") == "svglite":
        return "#000000", "NONE"
    return _default_stroke(root), _default_fill(root)


def paint(svg: str, shared=None) -> list:
    """Visible rectangles, including overlaid swatches and their outlines."""
    root = ET.fromstring(svg.encode())
    default, unsaid = _defaults(root)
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


def _swatches(svg, names, index, positions=None):
    """The R drawing stream and the native key artists identify swatches by slot.

    A group can be painted the same colour as its neighbour, its background,
    or both. Check the expected colour only after resolving the identity.
    """
    root = ET.fromstring(svg.encode())
    default, unsaid = _defaults(root)
    keys, edges = {}, {}
    for index_in_grid, identity in enumerate(names):
        sid, color, *position = identity
        i, n = position or (index_in_grid, 0)
        if positions is None:
            name = f"grid_legend_{index}.sample_{i}" + (f"_{n}" if n else "")
            body = root.find(f".//*[@id='{name}']//*[@id='{name}.body']")
            if body is None:
                node = root.find(f".//*[@id='{name}']//{_SVG}path")
            else:
                node = body.find(_SVG + "path")
        else:
            at = positions[i]
            if isinstance(at, list):
                at = at[n] if n < len(at) else None
            elif n:
                at = None
            node = root[at] if at is not None and 0 <= at < len(root) else None
        if node is None or _fill(node, unsaid) != color.upper() or not (box := _box(node)):
            continue
        keys[identity] = box
        stroke = _edge(node, default)
        width = float(_style(node, "stroke-width") or 0.75)
        edges[sid] = (stroke, width) if stroke not in (None, "NONE") else None
    return dict(keys=keys, key_edges=edges)


def _ink(style):
    paint = {}
    if style["color"] != "#000000":
        paint["color"] = style["color"]
    if style.get("face") in (2, 4):
        paint["weight"] = "bold"
    if style.get("face") in (3, 4):
        paint["style"] = "italic"
    return paint


def read(facts, layers, pieces, marks, put, steps):
    groups, names, guides = _groups(layers), {}, []
    regions = {
        sid: spec
        for layer in layers
        if hasattr(layer.geometry, "region_samples")
        for sid, spec in layer.geometry.region_samples(layer)
    }
    bars = {s.id for layer in layers if layer.kind == "bars" for s in layer.series}
    bands = {s.id for layer in layers if layer.kind == "bands" for s in layer.series}
    edges = {
        sid
        for layer in layers
        if hasattr(layer.geometry, "key_edges")
        for sid in layer.geometry.key_edges(layer)
    }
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
        swatches = [[(sid, c) for sid, c in row if isinstance(c, str)] for row in rows]
        rectangles = any(swatches)
        mixed = any(sid in bands for row in swatches for sid, _ in row)
        extra = []
        if rectangles:
            _need(all(swatches), "r_legend_unrecognised")
            _need(len(info["swatches"]) == len(rows), "r_legend_unrecognised")
            slots = [s[0] for s in swatches]
            if mixed:
                for positions, claimed in zip(info["swatches"], swatches, strict=True):
                    count = (
                        len(positions)
                        if isinstance(positions, list)
                        else int(positions is not None)
                    )
                    _need(count == len(claimed), "r_legend_unrecognised")
                extra = [
                    (sid, color, i, n)
                    for i, row in enumerate(swatches)
                    for n, (sid, color) in enumerate(row)
                    if n
                ]
            keys = _swatches(svg, slots + extra, index, info["swatches"])
            keys["composite"] = mixed
        else:
            slots = [(i, width, height) for i in range(len(rows))]
            keys = landmarks(svg, -float("inf"), set(slots))
        _need(len(keys["keys"]) == len(rows) + len(extra), "r_legend_unrecognised")
        marks["key_edges"].update(keys["key_edges"])
        entries, shared = [], {}
        labels = info["labels"] or [""] * len(rows)
        for i, (samples, text, slot) in enumerate(zip(rows, labels, slots, strict=True)):
            label = _plain(text)
            for sid, _ in samples:
                names.setdefault(sid, label)
            entry = dict(index=i, series=samples[0][0], label=label)
            if region := regions.get(entry["series"]):
                entry.update(region)
                for sid in region["members"]:
                    names.setdefault(sid, label)
            # A merged bar + band + pen key can supply its own band colour.
            owner = entry["series"]
            if owner in bars and len(samples) == 3 and samples[1][0] in bands:
                owner = samples[1][0]
            if style := samples_by_guide.get((owner, info["mapping"])):
                entry["sample_style"] = style
            if rectangles:
                if entry["series"] in bars or any(sid in edges for sid, _ in samples):
                    entry["sample"] = "series_style"
                if not mixed and len(swatches[i]) > 1:
                    shared[slot[1].upper(), keys["keys"][slot]] = [
                        c.upper() for _, c in swatches[i]
                    ]
                    for sid, color in samples[1:]:
                        if isinstance(color, str):
                            marks["key_edges"][sid] = keys["key_edges"][slot[0]]
            overlay = [sid for sid, key in samples[1:] if mixed or isinstance(key, int)]
            if overlay:
                entry["overlay"] = overlay
            entries.append(entry)
        title = info.get("title")
        style = info.get("label_font") or facts["text"]["legend"] or facts["text"]["tick_x"]
        size = style["size"] if style else 10.0
        if any("\n" in name for name in labels):
            steps.append(style.get("step", 1.08))
        _need(
            all(0 <= v <= 1 for v in grid.get("title", {}).get("align", ())),
            "r_legend_title_align",
        )
        _need(
            all(0 <= v <= 1 for k in ("align", "position", "justify") for v in grid[k])
            and all(0 <= v <= 1 for v in grid.get("label", {}).get("align", ())),
            "r_legend_position",
        )
        inset = 0
        if rectangles:
            x0, _, x1, _ = keys["keys"][slots[0]]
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
        if edge := info.get("backing_edge"):
            binding["key_background"]["edge"] = edge
        changes = dict(frameon=False, fontsize=size)
        if info["frame"] != "none" or info["edge"] != "none":
            changes.update(
                frameon=True,
                framealpha=1.0,
                facecolor=info["frame"],
                edgecolor=info["edge"],
                frame_linewidth=info["width"] or 0.0,
                frame_rounded=False,
            )
        if title:
            heading = info.get("title_font") or facts["text"]["legend_title"]
            changes.update(title=_plain(title), title_fontsize=heading["size"])
            if "\n" in title:
                steps.append(heading.get("step", 1.08))
        put(_gid(index), **changes)
        if title:
            put(f"{_gid(index)}.title", **_ink(heading))
        if style and (properties := _ink(style)):
            for i in range(len(labels)):
                put(f"{_gid(index)}.texts_{i}", **properties)
        guides.append(Guide(binding, keys, paint(svg, shared)))
    return guides, names


def bindings(guides, axis, sections):
    """Report unsupported key combinations at import, before rendering a draft."""
    if not guides:
        return []
    try:
        return chartmodel.validate_legend_spec(
            [g.binding for g in guides], dict(axes=[axis], **sections)
        )
    except chartmodel.ChartModelError as error:
        # Keep the full cause in-process. Log only checker text and known
        # model fields, never quoted object names or unknown input strings.
        reason, sep, names = error.detail.partition(": unknown keys ")
        reason = reason.partition("'")[0].partition('"')[0].rstrip()
        if sep:
            fields = {
                field
                for name, keys in vars(chartfields).items()
                if name.endswith("_KEYS")
                for field in keys
                if repr(field) in names
            }
            reason += sep + str(sorted(fields))
        logging.getLogger(__name__).debug("Legend validation failed: %s: %s", error.code, reason)
        raise Refusal("r_legend_unrecognised") from error


def verify(found, pieces):
    wrong = []
    for index, (keys, theirs, svg) in enumerate(
        zip(found["source_keys"], found["source_paint"], pieces, strict=True)
    ):
        mine = paint(svg)
        if len(theirs) != len(mine) or any(
            a[:2] != b[:2] or max(abs(x - y) for x, y in zip(a[2:], b[2:])) > TOLERANCE_PT
            for a, b in zip(theirs, mine)
        ):
            wrong.append(_diff("legend_paint"))
        if keys and isinstance(next(iter(keys))[0], str):
            marks = _swatches(svg, keys, index)
        else:
            marks = landmarks(svg, -float("inf"), set(keys))
        for color, box in keys.items():
            got = marks["keys"].get(color)
            if not got or max(abs(a - b) for a, b in zip(got, box)) > TOLERANCE_PT:
                wrong.append(_diff("legend_key", color=color))
    return wrong
