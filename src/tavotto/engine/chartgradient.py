"""Paint chart fills in the SVG produced by the shared renderer."""

from xml.etree import ElementTree as ET

from tavotto.rendercore.svgcheck import parse_svg, strip_matplotlib_doctype

_SVG = "{http://www.w3.org/2000/svg}"


def _paint(paths, name):
    for path in paths:
        style = dict(v.strip().split(":", 1) for v in path.get("style", "").split(";") if v.strip())
        if style.get("fill", "").strip() != "none":
            style["fill"] = f"url(#{name})"
            path.set("style", "; ".join(k + ": " + v.strip() for k, v in style.items()))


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
    hatches = {
        s["id"]: s["style"]["hatch_spacing_pt"]
        for s in series
        if "hatch_spacing_pt" in s.get("style", {})
    }
    if not hatches:
        return fragment
    root = parse_svg(strip_matplotlib_doctype(fragment))
    nodes = {node.get("id"): node for node in root.iter() if "id" in node.attrib}
    defs = root.find(_SVG + "defs")
    if defs is None:
        defs = ET.SubElement(root, _SVG + "defs")
    for sid, spacing in hatches.items():
        for index, patch in enumerate(ownership["series:" + sid].patches):
            _anchored_hatch(defs, nodes, f"tv-hatch-{sid}-{index}", patch, spacing)
    return ET.tostring(root, encoding="utf-8")
