"""Paint chart fills in the SVG produced by the shared renderer."""

import re
from xml.etree import ElementTree as ET

from tavotto.rendercore.svgcheck import parse_svg, strip_matplotlib_doctype

from . import chartlooks

_SVG = "{http://www.w3.org/2000/svg}"


def bar_swatches(ownership, ids):
    if not ids:
        return
    sources = {sid: ownership["series:" + sid] for sid in ids}
    # Bars are a container; a line series is listed with its one artist.
    roles = {id(v[0] if isinstance(v, list) else v): sid for sid, v in sources.items()}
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
    # Every rectangle samples the same horizontal domain, so a short bar shows
    # only the start of the ramp. The legend sample spans the whole ramp.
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
        if chartlooks.applies("bar_ramp"):
            # In the bar's unit box the ramp is fraction*x - offset.
            ends = dict(x1=offset / fraction, x2=(offset + 1) / fraction, y1=0, y2=0)
        else:
            # Panels saved earlier ran the ramp up each bar as well: it is
            # (fraction*x + y - offset)/2, projected onto SVG endpoints.
            dy = 2 / (1 + fraction * fraction)
            ends = dict(x1=0, x2=fraction * dy, y1=offset, y2=offset + dy)
        ET.SubElement(
            defs,
            _SVG + "linearGradient",
            {
                "id": brush,
                "{http://www.w3.org/1999/xlink}href": "#" + base,
                **{key: str(value) for key, value in ends.items()},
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


def _anchored_hatch(defs, group, name, patch, pitches):
    """Anchor a line-pattern tile at the inside corner of this live rectangle."""
    from matplotlib.colors import to_hex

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
    # 线头停在单元角上时，Chrome 在拼接处会露出缺口；旧面板仍按原样画。
    whole = chartlooks.applies("whole_hatch_strokes")
    reach = spacing if whole else 0
    low, high = -reach, spacing + reach
    segments = []
    for offset in (-spacing, 0, spacing):
        if shape in ("/", "x"):
            segments.append((low, spacing + offset + reach, high, offset - reach))
        if shape in ("\\", "x"):
            segments.append((low, offset - reach, high, spacing + offset + reach))
    for x1, y1, x2, y2 in segments:
        ET.SubElement(
            tile,
            _SVG + "path",
            d=f"M {x1} {y1} L {x2} {y2}",
            fill="none",
            stroke=to_hex(ink),
            **{"stroke-width": str(width), "stroke-linecap": "butt" if whole else "square"},
        )
    _paint(group.iter(_SVG + "path"), name)


def _key_hatches(root, defs, ownership, hatches):
    """Give each colour-key swatch the pitch and corner anchor its columns use."""
    keys = [
        handle
        for name, legend in ownership.items()
        if name.startswith("legend:")
        for handle in legend.legend_handles
        if getattr(handle, "get_hatch", lambda: None)()
    ]
    if not keys or not chartlooks.applies("key_hatch_pitch"):
        return
    paths = [node for node in root.iter(_SVG + "path") if "url(#" in node.get("style", "")]
    for index, handle in enumerate(keys):
        pattern = handle.get_hatch()
        pitches = next(
            (
                spacing
                for sid, spacing in hatches.items()
                if any(p.get_hatch() == pattern for p in ownership["series:" + sid].patches)
            ),
            None,
        )
        if pitches is None:
            continue
        node = _node_at(paths, handle)
        if node is not None:
            _anchored_hatch(defs, node, f"tv-hatch-key-{index}", handle, pitches)


def _node_at(paths, patch):
    """A swatch has no id of its own; find its path by where it is painted."""
    box = patch.get_window_extent()
    scale = 72 / patch.figure.dpi
    height = patch.figure.get_figheight() * 72
    want = (
        box.xmin * scale,
        height - box.ymax * scale,
        box.xmax * scale,
        height - box.ymin * scale,
    )
    for node in paths:
        values = [float(v) for v in re.findall(r"-?[0-9]+(?:\.[0-9]+)?", node.get("d", ""))]
        if len(values) < 8:
            continue
        xs, ys = values[::2], values[1::2]
        got = (min(xs), min(ys), max(xs), max(ys))
        if all(abs(a - b) < 0.05 for a, b in zip(got, want, strict=True)):
            return node
    return None


def _texture_stops(rgb):
    """Keep the same rounded 8-bit colour at every native texture stop."""
    import numpy as np

    ink = np.rint(rgb * 255)
    keep = {0, len(ink) - 1}
    pending = [(0, len(ink) - 1)]
    while pending:
        a, b = pending.pop()
        if b - a < 2:
            continue
        chord = np.linspace(ink[a], ink[b], b - a + 1)
        delta = np.max(np.abs(ink[a : b + 1] - chord), axis=1)
        i = int(np.argmax(delta))
        if delta[i] >= 0.5:
            keep.add(a + i)
            pending.extend(((a, a + i), (a + i, b)))
    return [(i / (len(ink) - 1), "#" + bytes(ink[i].astype(np.uint8)).hex()) for i in sorted(keep)]


def _volume_brush(defs, nodes, sid, patches, colors):
    """Faces with the same material and lighting share one SVG stop table."""
    import numpy as np
    from matplotlib.colors import to_rgb

    tables = {}
    rgb = np.array([to_rgb(c) for c in colors])
    for patch in patches:
        rgb[0] = patch.get_facecolor()[:3]
        for gid, endpoints, shade, alpha in patch.svg_height_fills or ():
            group = nodes[gid]
            if alpha != 1:
                group.set("opacity", str(alpha))
            # A neutral diffuse light darkens every channel equally. One
            # shared texture plus a black veil preserves the exact product,
            # including alpha, without a 256-stop table per curved face.
            neutral = shade[0] == shade[1] == shade[2] and 0 <= shade[0] < 1
            tint = (1.0, 1.0, 1.0) if neutral else shade
            key = (tuple(rgb[0]), tint)
            if key not in tables:
                name = f"tv-height-stops-{sid}-{len(tables)}"
                tables[key] = name
                table = ET.SubElement(defs, _SVG + "linearGradient", id=name)
                for offset, ink in _texture_stops(np.minimum(1, rgb * np.array(tint))):
                    ET.SubElement(
                        table,
                        _SVG + "stop",
                        {"offset": str(offset), "stop-color": ink},
                    )
            brush = gid + "-paint"
            attrs = {
                k: str(float(v)) for k, v in zip(("x1", "y1", "x2", "y2"), endpoints, strict=True)
            }
            ET.SubElement(
                defs,
                _SVG + "linearGradient",
                {
                    "id": brush,
                    "{http://www.w3.org/1999/xlink}href": "#" + tables[key],
                    **attrs,
                },
            )
            paths = list(group.iter(_SVG + "path"))
            _paint(paths, brush)
            if neutral:
                for path in paths:
                    attrs = {k: v for k, v in path.attrib.items() if k not in ("style", "id")}
                    ET.SubElement(
                        group,
                        path.tag,
                        {**attrs, "fill": "#000000", "fill-opacity": str(1 - shade[0])},
                    )


def sphere_ids(series):
    return [s["id"] for s in series if s.get("style", {}).get("marker_shading") == "sphere"]


# Discs from the dark rim to the highlight: radius and shift toward the upper left
# in symbol radii, then how far the series colour moves toward black (0) or white (1).
# The shared renderer paints no radial gradient, so the shading is flat layers.
_SPHERE_LAYERS = (
    (1.0, 0.0, 0, 0.42),
    (0.88, 0.08, 0, 0.3),
    (0.8, 0.12, 0, 0.14),
    (0.7, 0.15, 0, 0.0),
    (0.57, 0.2, 1, 0.14),
    (0.45, 0.25, 1, 0.32),
    (0.34, 0.29, 1, 0.52),
    (0.23, 0.32, 1, 0.74),
    (0.13, 0.35, 1, 0.94),
)
# Its key is the flat colour with only the highlight, and a fifth larger.
_SPHERE_KEY_LAYERS = (
    (1.0, 0.0, 1, 0.0),
    (0.5, 0.23, 1, 0.14),
    (0.4, 0.23, 1, 0.45),
    (0.28, 0.23, 1, 0.75),
    (0.17, 0.23, 1, 0.98),
)
_SPHERE_KEY_SCALE = 1.2


def _disc(x, y, r):
    """A circle as four cubic curves, which every output draws alike."""
    k = r * 0.5522847498
    return (
        f"M {x + r} {y} C {x + r} {y + k} {x + k} {y + r} {x} {y + r} "
        f"C {x - k} {y + r} {x - r} {y + k} {x - r} {y} "
        f"C {x - r} {y - k} {x - k} {y - r} {x} {y - r} "
        f"C {x + k} {y - r} {x + r} {y - k} {x + r} {y} z"
    )


def _refill(node, colour):
    style = dict(v.strip().split(":", 1) for v in node.get("style", "").split(";") if v.strip())
    style["fill"] = colour
    node.set("style", "; ".join(k + ": " + v.strip() for k, v in style.items()))


def _shade_spheres(defs, nodes, series, ownership):
    """Light each round symbol from the upper left, keeping its editable colour."""
    import copy

    from matplotlib.colors import to_rgb

    spheres = sphere_ids(series)
    swatches = {}
    for sid, handle, _ in bar_swatches(ownership, spheres):
        swatches.setdefault(sid, []).append(handle)
    for sid in spheres:
        for n, artist in enumerate([ownership["series:" + sid][0], *swatches.get(sid, ())]):
            key = n > 0
            group = nodes.get(artist.get_gid())
            colour = artist.get_markerfacecolor()
            # A user's other shape or a see-through symbol keeps its flat fill.
            if (
                group is None
                or artist.get_marker() != "o"
                or str(colour) == "none"
                or artist.get_alpha() not in (None, 1)
            ):
                continue
            base = to_rgb(colour)
            radius = artist.get_markersize() / 2 * (_SPHERE_KEY_SCALE if key else 1)
            layers = []
            shading = _SPHERE_KEY_LAYERS if key else _SPHERE_LAYERS
            for n, (size, shift, toward, weight) in enumerate(shading):
                rgb = bytes(round(255 * (c + (toward - c) * weight)) for c in base)
                name = f"tv-sphere-{artist.get_gid()}-{n}"
                offset = -shift * radius
                d = _disc(offset, offset, size * radius)
                ET.SubElement(defs, _SVG + "path", id=name, d=d)
                layers.append((name, "#" + rgb.hex()))
            # Each layer is one more pass over the same observations, so the
            # depth ordering of 3D symbols moves whole spheres.
            passes = [
                (i, node)
                for i, node in enumerate(group)
                if node.tag == _SVG + "g" and len(node) and all(c.tag == _SVG + "use" for c in node)
            ]
            for index, node in reversed(passes):
                for name, fill in reversed(layers):
                    layer = copy.deepcopy(node)
                    layer.attrib.pop("id", None)
                    for use in layer:
                        use.set("{http://www.w3.org/1999/xlink}href", "#" + name)
                        _refill(use, fill)
                    group.insert(index + 1, layer)
                # The layers replace the flat symbol.
                group.remove(node)


def paint_fills(fragment, series, ownership):
    bands = [s for s in series if "band_gradient" in s]
    bars = {s["id"]: s["bar_gradient"] for s in series if "bar_gradient" in s}
    hatches = {
        s["id"]: s["style"]["hatch_spacing_pt"]
        for s in series
        if "hatch_spacing_pt" in s.get("style", {})
    }
    volumes = {
        s["id"]: s["bar_volume"]["height_colors"]
        for s in series
        if "height_colors" in s.get("bar_volume", {})
    }
    if not (bands or bars or hatches or volumes or sphere_ids(series)):
        return fragment
    root = parse_svg(strip_matplotlib_doctype(fragment))
    nodes = {node.get("id"): node for node in root.iter() if "id" in node.attrib}
    defs = root.find(_SVG + "defs")
    if defs is None:
        defs = ET.SubElement(root, _SVG + "defs")
    for sid, colors in volumes.items():
        _volume_brush(defs, nodes, sid, ownership["series:" + sid].patches, colors)
    for sid, spacing in hatches.items():
        for index, patch in enumerate(ownership["series:" + sid].patches):
            group = nodes.get(patch.get_gid())
            _anchored_hatch(defs, group, f"tv-hatch-{sid}-{index}", patch, spacing)
    if hatches:
        _key_hatches(root, defs, ownership, hatches)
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
    _shade_spheres(defs, nodes, series, ownership)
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
