"""Paint chart fills in the SVG produced by the shared renderer."""

from xml.etree import ElementTree as ET

from tavotto.rendercore.svgcheck import parse_svg, strip_matplotlib_doctype

_SVG = "{http://www.w3.org/2000/svg}"


def bar_swatches(ownership, ids):
    if not ids:
        return
    roles = {id(ownership["series:" + sid]): sid for sid in ids}
    for role, legend in ownership.items():
        if not role.startswith("legend:"):
            continue
        entries = legend._mm_entries
        for j in entries.shown():
            sid = roles.get(id(entries.sources[j]))
            if sid is not None and entries.effective_binding(j) == "follow_source":
                handle = entries.handle_of(j)
                if handle is not None:
                    yield sid, handle, f"tv-gradient-swatch-{role[7:]}-{j}"


def _paint(paths, name):
    for path in paths:
        style = dict(v.strip().split(":", 1) for v in path.get("style", "").split(";") if v.strip())
        if style.get("fill", "").strip() != "none":
            style["fill"] = f"url(#{name})"
            path.set("style", "; ".join(k + ": " + v.strip() for k, v in style.items()))


def _bar_brush(defs, nodes, name, colors, targets):
    # Every rectangle samples the same horizontal domain, but the entire
    # colour ramp spans the height of each bar. The legend spans both axes.
    from matplotlib.colors import to_hex

    swatches = {}
    for i, (patch, offset, fraction) in enumerate(targets):
        group = nodes.get(patch.get_gid())
        if group is None or not patch.get_visible():
            continue
        first = to_hex(patch.get_facecolor())
        base = swatches.get(first)
        if base is None:
            base = f"{name}-stops-{i}"
            swatches[first] = base
            palette = ET.SubElement(defs, _SVG + "linearGradient", id=base)
            for j, color in enumerate(colors):
                ET.SubElement(
                    palette,
                    _SVG + "stop",
                    {"offset": str(j / (len(colors) - 1)), "stop-color": color if j else first},
                )
        brush = f"{name}-{i}"
        # In the bar's unit box the ramp is (fraction*x + y - offset)/2.
        # Express that projection as SVG endpoints for non-square bars.
        dy = 2 / (1 + fraction * fraction)
        ET.SubElement(
            defs,
            _SVG + "linearGradient",
            {
                "id": brush,
                "{http://www.w3.org/1999/xlink}href": "#" + base,
                "x1": "0",
                "x2": str(fraction * dy),
                "y1": str(offset),
                "y2": str(offset + dy),
            },
        )
        _paint(group.iter(_SVG + "path"), brush)


def _straight_hatch(tile, shape, size, spacing, pen, ink):
    # A row of dashes across the full breadth of the rectangle paints parallel
    # strips. Each strip is continuous, even when rasterized at a fractional zoom.
    # The grid uses two such rows and the same single opacity on the parent path.
    if pen == 0:
        return
    w, h = size
    stroke = {"fill": "none", "stroke": ink, "stroke-linecap": "butt"}
    if pen < spacing:
        stroke["stroke-dasharray"] = f"{pen} {spacing - pen}"
    if shape in ("-", "+"):
        ET.SubElement(
            tile, _SVG + "path", stroke, d=f"M {w / 2} 0 L {w / 2} {h}", **{"stroke-width": str(w)}
        )
    if shape in ("|", "+"):
        ET.SubElement(
            tile, _SVG + "path", stroke, d=f"M 0 {h / 2} L {w} {h / 2}", **{"stroke-width": str(h)}
        )


def _anchored_hatch(defs, nodes, name, patch, pitches):
    """Anchor a line-pattern tile at the inside corner of this live rectangle."""
    from matplotlib.colors import to_hex

    group = nodes.get(patch.get_gid())
    pattern = patch.get_hatch()
    spacing = (
        pitches.get(pattern)
        if isinstance(pitches, dict)
        else (pitches if pattern in ("/", "\\") else None)
    )
    if group is None or not patch.get_visible() or spacing is None:
        return
    width = (
        patch.get_hatch_linewidth()
        if hasattr(patch, "get_hatch_linewidth")
        else getattr(patch, "_tavotto_hatch_linewidth", patch.get_linewidth())
    )
    bounds = patch.get_window_extent()
    points_per_pixel = 72 / patch.figure.dpi
    shape = pattern[0]
    straight = shape in ("-", "|", "+")
    # Place straight strips inside a single tile covering this entire patch.
    # A one-pitch margin preserves their native phase on both painted edges.
    inset = -spacing if straight else width / 2
    left = bounds.xmin * points_per_pixel + inset
    top = patch.figure.get_figheight() * 72 - bounds.ymax * points_per_pixel + inset
    tile_w = (bounds.xmax - bounds.xmin) * points_per_pixel + 2 * spacing if straight else spacing
    tile_h = (bounds.ymax - bounds.ymin) * points_per_pixel + 2 * spacing if straight else spacing
    tile = ET.SubElement(
        defs,
        _SVG + "pattern",
        id=name,
        patternUnits="userSpaceOnUse",
        x=str(left),
        y=str(top),
        width=str(tile_w),
        height=str(tile_h),
    )
    # The parent path carries the patch opacity. An opaque background in each
    # tile preserves its face colour when the line is composited on top.
    ET.SubElement(
        tile,
        _SVG + "rect",
        width=str(tile_w),
        height=str(tile_h),
        fill=to_hex(patch.get_facecolor()),
    )
    ink = (
        patch.get_hatchcolor()
        if hasattr(patch, "get_hatchcolor")
        else getattr(patch, "_tavotto_hatchcolor", "edge")
    )
    if isinstance(ink, str) and ink == "edge":
        ink = patch.get_edgecolor()
    if straight:
        _straight_hatch(tile, shape, (tile_w, tile_h), spacing, width, to_hex(ink))
        _paint(group.iter(_SVG + "path"), name)
        return
    # Continue both ends past the tile boundary. Clipping in the tile keeps the
    # diagonal stroke continuous at all four corners of adjacent tiles.
    segments = []
    for offset in (-spacing, 0, spacing):
        if shape in ("/", "x"):
            segments.append((0, spacing + offset, spacing, offset))
        if shape in ("\\", "x"):
            segments.append((0, offset, spacing, spacing + offset))
    for x1, y1, x2, y2 in segments:
        ET.SubElement(
            tile,
            _SVG + "path",
            d=f"M {x1} {y1} L {x2} {y2}",
            fill="none",
            stroke=to_hex(ink),
            **{"stroke-width": str(width), "stroke-linecap": "square"},
        )
    _paint(group.iter(_SVG + "path"), name)


def paint_fills(fragment, series, ownership):
    bands = [s for s in series if "band_gradient" in s]
    bars = {s["id"]: s["bar_gradient"] for s in series if "bar_gradient" in s}
    hatches = {
        s["id"]: s["style"]["hatch_spacing_pt"]
        for s in series
        if "hatch_spacing_pt" in s.get("style", {})
    }
    if not bands and not bars and not hatches:
        return fragment
    root = parse_svg(strip_matplotlib_doctype(fragment))
    nodes = {node.get("id"): node for node in root.iter() if "id" in node.attrib}
    defs = root.find(_SVG + "defs")
    if defs is None:
        defs = ET.SubElement(root, _SVG + "defs")
    for sid, spacing in hatches.items():
        for index, patch in enumerate(ownership["series:" + sid].patches):
            _anchored_hatch(defs, nodes, f"tv-hatch-{sid}-{index}", patch, spacing)
    for band in bands:
        (artist,) = ownership["series:" + band["id"]]
        group = nodes.get(artist.get_gid())
        if group is None or not artist.get_visible():
            continue
        # Opacity, clipping and the stroke stay on the path captured from the
        # live artist. Only its fill paint changes. Matplotlib emits either a
        # direct path or a referenced path for a collection.
        painted = group.findall(".//" + _SVG + "use") or group.findall(".//" + _SVG + "path")
        colors = artist.get_facecolor()
        if not len(colors):
            continue
        gradient = band["band_gradient"]
        name = "tv-band-gradient-" + band["id"]
        vector = dict(zip(("x1", "y1", "x2", "y2"), map(str, gradient["vector"]), strict=True))
        paint = ET.SubElement(defs, _SVG + "linearGradient", id=name, **vector)
        first = tuple(v * 255 for v in colors[0][:3])
        last = bytes.fromhex(gradient["end_color"][1:])
        blend = gradient["blend"]
        for i, weight in enumerate(blend):
            rgb = bytes(round(a + (b - a) * weight) for a, b in zip(first, last, strict=True))
            ET.SubElement(
                paint,
                _SVG + "stop",
                {"offset": str(i / (len(blend) - 1)), "stop-color": "#" + rgb.hex()},
            )
        _paint(painted, name)
    handles = {}
    for sid, handle, _ in bar_swatches(ownership, bars):
        handles.setdefault(sid, []).append((handle, 0, 1))
    for sid, palette in bars.items():
        patches = ownership["series:" + sid].patches
        boxes = [p.get_window_extent() for p in patches]
        left = min(b.xmin for b in boxes)
        right = max(b.xmax for b in boxes)
        span = right - left
        targets = [
            (p, (left - b.xmin) / span, b.width / span)
            for p, b in zip(patches, boxes, strict=True)
            if b.width and span
        ]
        _bar_brush(defs, nodes, "tv-bar-gradient-" + sid, palette, targets + handles.get(sid, []))
    return ET.tostring(root, encoding="utf-8")
