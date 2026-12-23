"""Paint worksheet symbols in eye-depth order while keeping their editable line owners."""

from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from itertools import groupby
from xml.etree import ElementTree as ET

import numpy as np

from tavotto.rendercore.svgcheck import SVG_NS, XLINK_NS, parse_svg

SVG = "{" + SVG_NS + "}"
HREF = "{" + XLINK_NS + "}href"


@dataclass
class _Symbols:
    gid: str
    definitions: ET.Element
    passes: list[tuple[dict, dict]]
    points: Iterator
    position: int


def _project(line, frame):
    ax = line.axes
    xy = line.get_xydata()
    if line.get_markevery() is not None:
        xy = xy[line.get_markevery()]
    fractions = (ax.transData - ax.transAxes).transform(xy)
    depth = fractions @ ax.spatial_basis[:2, 2]
    if "clip_volume" in frame.camera:
        from .chartvolumesymbol import VolumeSymbols

        symbols = VolumeSymbols(line, frame)
        xyz = np.column_stack((fractions, np.full(len(fractions), frame.level)))
        kept = symbols.candidates(xyz)
        for point, z in zip(xyz[kept], depth[kept], strict=True):
            shape = symbols.project(point)
            if shape is not None:
                yield z, 0, 0, shape
        return
    display = line.get_transform().transform(xy)
    page = ax.figure.bbox
    unit = 72 / ax.figure.dpi
    x = (display[:, 0] - page.x0) * unit
    y = (page.y1 - display[:, 1]) * unit
    # Emit only source observations. A clipped line segment may cross the page
    # even when both of its observations (and their symbols) are outside it.
    radius = (line.get_markersize() + line.get_markeredgewidth()) / 2
    shown = (
        np.isfinite(depth)
        & (x >= -radius)
        & (x <= page.width * unit + radius)
        & (y >= -radius)
        & (y <= page.height * unit + radius)
    )
    for z, px, py in zip(depth[shown], x[shown], y[shown], strict=True):
        yield z, px, py, None


def _paint_axes(axis, lines, nodes, paired):
    positions = {child: i for i, child in enumerate(axis)}
    batches = defaultdict(list)
    for line, frame in lines:
        gid = line.get_gid()
        group = nodes.get(gid)
        if group not in positions:
            continue
        # Each regular Line2D marker pass has one shared glyph and paint. A
        # two-colour Matplotlib marker has two passes, which must travel together.
        passes = [
            child
            for child in group
            if child.tag == SVG + "g" and len(child) and all(el.tag == SVG + "use" for el in child)
        ]
        if not passes:
            continue
        defs = ET.SubElement(group, SVG + "defs")
        styles = [(dict(p.attrib), dict(p[0].attrib)) for p in passes]
        for p in passes:
            group.remove(p)
        batch = batches[frame.level, line.get_zorder()]
        batch.append(_Symbols(gid, defs, styles, _project(line, frame), positions[group]))

    # Each pass follows the last line on this plane and stays behind the next
    # surface. The definitions remain inside the canonical editable series.
    after = defaultdict(list)
    for items in batches.values():
        output = after[max(item.position for item in items)]
        dots = [
            (z, i, x, y, shape) for i, item in enumerate(items) for z, x, y, shape in item.points
        ]
        dots.sort(key=lambda dot: dot[0])
        serials = defaultdict(int)
        for index, run in groupby(dots, key=lambda dot: dot[1]):
            item = items[index]
            serials[index] += 1
            key = f"{item.gid}.symbols_{serials[index]}"
            resource = ET.SubElement(item.definitions, SVG + "g", id=key + "_glyphs")
            for n, (_, _, x, y, shape) in enumerate(run):
                target = resource
                transform, path = shape if shape is not None else (None, None)
                if path and transform is not None:
                    clip_id = f"{key}_clip_{n}"
                    clip = ET.SubElement(item.definitions, SVG + "clipPath", id=clip_id)
                    ET.SubElement(clip, SVG + "path", d=path)
                    target = ET.SubElement(resource, SVG + "g", {"clip-path": f"url(#{clip_id})"})

                for attrs, paint in item.passes:
                    parent = ET.SubElement(target, SVG + "g", attrs) if attrs else target
                    if path and transform is None:
                        ET.SubElement(
                            parent, SVG + "path", {"d": path, "style": paint.get("style", "")}
                        )
                    else:
                        use = ET.SubElement(
                            parent, SVG + "use", {**paint, "x": f"{x:.6f}", "y": f"{y:.6f}"}
                        )
                        if transform is not None:
                            use.set("transform", transform)
            output.append(ET.Element(SVG + "use", {"id": key, HREF: "#" + resource.get("id")}))
            role = paired["gid_roles"][item.gid]
            paired["roles"][role]["svg_ids"].append(key)
            if "svg_members" in paired:
                paired["svg_members"][item.gid].append(key)
    axis[:] = [part for i, child in enumerate(axis) for part in (child, *after.get(i, ()))]


def paint_markers(paired, axes):
    root = parse_svg(paired["fragment"])
    nodes = {node.get("id"): node for node in root.iter() if node.get("id")}
    role_for = paired["gid_roles"]
    for ax in axes:
        group = nodes.get(ax.get_gid())
        if group is None:
            continue
        lines = [
            (artist, frame)
            for artist, frame in ax.projected_artists
            if artist.get_gid() in role_for and hasattr(artist, "get_markersize")
        ]
        _paint_axes(group, lines, nodes, paired)
    paired["fragment"] = ET.tostring(root, encoding="utf-8")
