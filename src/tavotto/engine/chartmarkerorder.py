"""Preserve the worksheet paint order across scatter or bar series."""

from __future__ import annotations

import math
from collections import defaultdict
from itertools import groupby
from xml.etree import ElementTree as ET

from matplotlib.colors import to_rgba

from tavotto.rendercore.svgcheck import SVG_NS

from . import pathgeom

_SVG = "{" + SVG_NS + "}"


def _boxes(line, rows):
    """Use the final marker shape and size, including edits, in 72 dpi figure space."""
    if not pathgeom._draws_markers(line) or line.get_alpha() == 0:
        return
    marker = pathgeom._line_marker_style(line)
    transform = marker.get_transform().scale(line.get_markersize())
    outline = to_rgba(line.get_markeredgecolor(), line.get_alpha())
    edge = line.get_markeredgewidth() / 2 if outline[3] else 0
    # Each pen stroke has its own bounds. The empty corners between the two
    # arms of a cross must not cause otherwise disjoint marks to interleave.
    offsets = []
    for points, _ in pathgeom._display_subpaths(marker.get_path(), transform):
        x0, y0 = points.min(axis=0) - edge
        x1, y1 = points.max(axis=0) + edge
        offsets.append((float(x0), float(y0), float(x1), float(y1)))
    clip = line.get_clip_box() if line.get_clip_on() else None
    if clip is not None:
        left_clip, bottom_clip, right_clip, top_clip = clip.extents
    for rank, (x, y) in zip(rows, pathgeom._line_marker_points(line), strict=True):
        x, y = float(x), float(y)
        for x0, y0, x1, y1 in offsets:
            left, bottom, right, top = x + x0, y + y0, x + x1, y + y1
            if clip is not None:
                left, bottom = max(left, left_clip), max(bottom, bottom_clip)
                right, top = min(right, right_clip), min(top, top_clip)
            if left < right and bottom < top:
                yield rank, left, bottom, right, top


def _overpainted(boxes):
    # Query only cells touched by each mark. A row can overtake a different
    # series only if that cell already contains a later rank.
    # Tall thin columns and wide horizontal bars have different aspect ratios.
    width = max((x1 - x0 for _, x0, _, x1, _ in boxes), default=1)
    height = max((y1 - y0 for _, _, y0, _, y1 in boxes), default=1)
    cells = {}
    for box in boxes:
        rank, x0, y0, x1, y1 = box
        for x in range(math.floor(x0 / width), math.floor(x1 / width) + 1):
            for y in range(math.floor(y0 / height), math.floor(y1 / height) + 1):
                latest, items = cells.get((x, y), (-1, []))
                if rank < latest and any(
                    rank < other and x0 < right and left < x1 and y0 < top and bottom < y1
                    for other, left, bottom, right, top in items
                ):
                    return True
                items.append(box)
                cells[x, y] = max(latest, rank), items
    return False


def _pieces(node, line, count):
    """Keep a reusable glyph's clip group, or both paths of a translucent cross."""
    definitions = [child for child in node if child.tag == _SVG + "defs"]
    paint = [child for child in node if child.tag != _SVG + "defs"]
    # A temporary line-style edit adds a connecting path before the symbols.
    # Keep the whole connector once, so write-back can report that edit separately.
    if line.get_linestyle() != "None" and paint and paint[0].tag == _SVG + "path":
        definitions.insert(0, paint.pop(0))
    wrapper = None
    if len(paint) == 1 and paint[0].tag == _SVG + "g":
        wrapper = paint[0]
        paint = list(wrapper)
    width, remainder = divmod(len(paint), count)
    if (
        remainder
        or width not in (1, 2)
        or not all(el.tag == _SVG + ("use" if wrapper is not None else "path") for el in paint)
    ):
        raise ValueError("scatter marker count does not match its worksheet")
    return definitions, wrapper, [paint[i : i + width] for i in range(0, len(paint), width)]


def _weave(parent, lines, members):
    positions = {el.get("id"): i for i, el in enumerate(parent)}
    slots = sorted(positions[line.get_gid()] for line, _ in lines)
    if slots[-1] - slots[0] + 1 != len(slots):
        raise ValueError("scatter markers would cross another artist")
    # A whole series may move without splitting. Keep its own clip and
    # definitions in its subtree in case the scene places it separately.
    blocks = sorted(lines, key=lambda item: item[1])
    if blocks[0][1] and all(a[-1] < b[0] for (_, a), (_, b) in zip(blocks, blocks[1:])):
        gids = [line.get_gid() for line, _ in blocks]
        parent[slots[0] : slots[-1] + 1] = [parent[positions[gid]] for gid in gids]
        for gid in gids:
            members[gid].append(gid)
        return
    definitions, wrappers, ordered, inactive = {}, {}, [], []
    for line, rows in lines:
        gid = line.get_gid()
        node = parent[positions[gid]]
        if not rows or not pathgeom._draws_markers(line):
            # The artist can still have a live (empty) target in the SVG.
            inactive.append(node)
            continue
        definitions[gid], wrappers[gid], pieces = _pieces(node, line, len(rows))
        ordered.extend((rank, gid, paths) for rank, paths in zip(rows, pieces, strict=True))
    # All uses normally share a single clip. Keep it once outside the runs so
    # an alternating worksheet does not require two extra XML nodes per dot.
    common = next(iter(wrappers.values()))
    shared = common is not None and all(
        w is not None and w.attrib == common.attrib for w in wrappers.values()
    )
    batches = []
    for gid, run in groupby(sorted(ordered), key=lambda mark: mark[1]):
        serial = len(members[gid])
        key = f"{gid}.symbols_{serial}" if serial else gid
        members[gid].append(key)
        marks = [path for _, _, paths in run for path in paths]
        if serial and shared and len(marks) == 1:
            marks[0].set("id", key)
            batches.append(marks[0])
            continue
        batch = ET.Element(_SVG + "g", id=key)
        batch.extend(definitions.pop(gid, ()))
        wrapper = wrappers[gid]
        target = batch
        if not shared and wrapper is not None:
            target = ET.SubElement(batch, wrapper.tag, wrapper.attrib)
        target.extend(marks)
        batches.append(batch)
    if shared and common.attrib:
        clipped = ET.Element(common.tag, common.attrib)
        clipped.extend(batches)
        batches = [clipped]
    parent[slots[0] : slots[-1] + 1] = [*batches, *inactive]


def paint(root, orders):
    """Only change SVG paint order when an actual overlap has reversed."""
    layers = defaultdict(list)
    for line, spec in orders:
        if line.axes.get_visible() and line.get_visible():
            layers[spec["group"], line.get_zorder()].append((line, spec["rows"]))
    parents = None
    members = defaultdict(list)
    for lines in layers.values():
        if len(lines) < 2 or not _overpainted(
            [box for line, rows in lines for box in _boxes(line, rows)]
        ):
            continue
        if parents is None:
            parents = {el.get("id"): g for g in root.iter() for el in g if el.get("id")}
        _weave(parents[lines[0][0].get_gid()], lines, members)
    return members


def _bar_boxes(bar, rank):
    # A hollow column paints its sides, not the blank space between them.
    x0, y0, x1, y1 = bar.get_window_extent().extents
    edge = bar.get_linewidth() * bar.figure.dpi / 144 if bar.get_edgecolor()[3] else 0
    if bar.get_facecolor()[3] or bar.get_hatch():
        parts = [(x0, y0, x1, y1)]
    elif edge:
        parts = [(x0, y0, x1, y0), (x0, y1, x1, y1), (x0, y0, x0, y1), (x1, y0, x1, y1)]
    else:
        return
    clip = bar.get_clip_box() if bar.get_clip_on() else None
    for a, b, c, d in parts:
        left, bottom, right, top = a - edge, b - edge, c + edge, d + edge
        if clip is not None:
            left, bottom = max(left, clip.xmin), max(bottom, clip.ymin)
            right, top = min(right, clip.xmax), min(top, clip.ymax)
        if left < right and bottom < top:
            yield rank, left, bottom, right, top


def paint_bars(root, orders):
    """Move complete bar subtrees, retaining their own IDs, styles and clips."""
    layers = defaultdict(list)
    for bars, spec in orders:
        for bar, rank in zip(bars, spec["rows"], strict=True):
            if bar.axes.get_visible() and bar.get_visible():
                layers[spec["group"], bar.get_zorder()].append((bar, rank))
    parents, changed = None, set()
    for group in layers.values():
        if len(group) < 2 or not _overpainted(
            [box for bar, rank in group for box in _bar_boxes(bar, rank)]
        ):
            continue
        if parents is None:
            parents = {el.get("id"): g for g in root.iter() for el in g if el.get("id")}
        ranks = {bar.get_gid(): rank for bar, rank in group}
        parent = parents[group[0][0].get_gid()]
        slots = [i for i, child in enumerate(parent) if child.get("id") in ranks]
        if len(slots) != len(group) or slots[-1] - slots[0] + 1 != len(slots):
            raise ValueError("ordered bars would cross another artist")
        span = slice(slots[0], slots[-1] + 1)
        parent[span] = sorted(parent[span], key=lambda node: ranks[node.get("id")])
        changed.update(ranks)
    return changed
