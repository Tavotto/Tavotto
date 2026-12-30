"""Update isolated worksheet and colour scale edits in an authored graph thumbnail using shared scene geometry."""

from io import BytesIO
from math import ceil, floor
from xml.etree import ElementTree

from PIL import Image, ImageChops, ImageDraw, ImageFilter

from .. import svgasset
from . import chartcells, opju


def _cell_boxes(before, after, scaffold, manifest):
    if (
        len(before["series"]) != 1
        or before["series"] != after["series"]
        or before.get("texts")
        or before["axes"] != after["axes"]
    ):
        return None
    series = before["series"][0]
    spec = series.get("image_spec", {})
    groups = spec.get("cell_groups")
    grid = series.get("grid")
    old, new = before["dataset"], after["dataset"]
    if (
        not groups
        or not spec.get("colorbar_rect")
        or old["columns"] != new["columns"]
        or set(old.get("grids", {})) != {grid}
        or set(new.get("grids", {})) != {grid}
    ):
        return None
    old, new = old["grids"][grid], new["grids"][grid]
    if old.keys() != new.keys() or old == new:
        return None
    rows, cols = len(old["values"]), len(old["values"][0])
    if any(
        len(table) != rows or any(len(row) != cols for row in table)
        for grid_data in (old, new)
        for table in grid_data.values()
    ):
        return None
    gid = scaffold["roles"]["series:" + series["id"]]["primary_gid"]

    def geometry(m):
        return next((e.get("geometry") for e in m["elements"] if e["gid"] == gid), None)

    geom = geometry(scaffold["manifest"])
    if (
        not geom
        or geom["kind"] != "multi_path"
        or not geom.get("clip")
        or geom != geometry(manifest)
    ):
        return None
    indices = chartcells.visible_indices(rows, cols, groups.get("triangle"))
    paths = geom["paths"]
    if len(indices) != len(paths):
        return None  # A simplified hit path may represent several worksheet cells.
    x, y, w, h = geom["clip"]
    boxes = []
    for address, path in zip(indices, paths, strict=True):
        r, c = divmod(address, cols)
        if all(old[key][r][c] == new[key][r][c] for key in old):
            continue
        points = path["points"]
        if not path["closed"] or len(points) != 4:
            return None
        xs, ys = zip(*points, strict=True)
        left, top, right, bottom = min(xs), min(ys), max(xs), max(ys)
        if (
            set(map(tuple, points)) != {(a, b) for a in (left, right) for b in (top, bottom)}
            or not (0 <= left < right <= 1 and 0 <= top < bottom <= 1)
            or left < x - 0.00002
            or top < y - 0.00002
            or right > x + w + 0.00002
            or bottom > y + h + 0.00002
        ):
            return None
        boxes.append((left, top, right, bottom))
    return boxes


def _dominant_fill(image, area):
    patch = image.crop(area)
    colors = patch.getcolors(256)
    if colors:
        count, color = max(colors)
        if count > patch.width * patch.height / 2:
            return color
    return None


def _read_native(native):
    try:
        original = Image.open(BytesIO(native), formats=["PNG"])
        if original.mode == "RGB" and max(original.size) <= opju.MAX_PREVIEW_DIMENSION:
            original.load()
            return original
    except (ValueError, OSError):
        return None
    return None


def update_cells(native, before, after, scaffold, manifest, render_pair):
    """Return a patched RGB PNG, the original for hidden edits, or None if unproven."""
    boxes = _cell_boxes(before, after, scaffold, manifest)
    if boxes is None:
        return None
    original = _read_native(native)
    if original is None:
        return None
    width, height = original.size
    old, new = (Image.open(BytesIO(data)) for data in render_pair())
    if (
        old.size != new.size
        or old.width != width
        or abs(old.height - height) > 1
        or any(im.mode != "RGB" for im in (old, new))
    ):
        return None
    # The native and PDF rasters can round the physical page height differently.
    old, new = (im.resize(original.size, Image.Resampling.BOX) for im in (old, new))
    difference = ImageChops.difference(old, new)
    if not difference.getbbox():
        return native
    mask = Image.new("L", original.size)
    halo = mask.copy()
    brush, boundary = ImageDraw.Draw(mask), ImageDraw.Draw(halo)
    for left, top, right, bottom in boxes:
        # Include only pixel centres inside the addressed cell. Check antialiasing
        # separately so it cannot overwrite the native frame or an adjacent cell.
        x0, y0 = ceil(left * width - 0.5), ceil(top * height - 0.5)
        x1, y1 = ceil(right * width - 0.5) - 1, ceil(bottom * height - 0.5) - 1
        if x0 > x1 or y0 > y1:
            return None
        # The page directory proves ownership, but an old cached preview can depict
        # a different layout. Match the authored cell's majority ink before painting.
        area = x0, y0, x1 + 1, y1 + 1
        color = _dominant_fill(old, area)
        if color is None or _dominant_fill(original, area) != color:
            return None
        brush.rectangle((x0, y0, x1, y1), fill=255)
        boundary.rectangle(
            (
                floor(left * width) - 1,
                floor(top * height) - 1,
                ceil(right * width) + 1,
                ceil(bottom * height) + 1,
            ),
            fill=255,
        )
    if Image.composite(Image.new("RGB", original.size), difference, halo).getbbox():
        return None
    # A scale may be placed inside the plot. Protect its complete measured axes,
    # including the title and ticks whose native styling is only partially known.
    scale_role = scaffold["roles"].get("axes:colorbar_" + before["series"][0]["id"])
    if not scale_role:
        return None
    for element in manifest["elements"]:
        if element["gid"].split(".", 1)[0] == scale_role["primary_gid"] and (
            bbox := element.get("bbox")
        ):
            x, y, w, h = bbox
            area = (
                max(0, floor(x * width) - 1),
                max(0, floor(y * height) - 1),
                min(width, ceil((x + w) * width) + 1),
                min(height, ceil((y + h) * height) + 1),
            )
            if area[0] < area[2] and area[1] < area[3] and mask.crop(area).getbbox():
                return None
    result = Image.composite(new, original, mask)
    return _encode(result)


def _encode(result):
    stream = BytesIO()
    result.save(stream, format="PNG")
    return stream.getvalue()


def _without_axes(svg, gid):
    root = svgasset.parse_svg(svg, unicode_ids=True)
    axes = [node for node in root.iter() if node.get("id") == gid]
    if len(axes) != 1:
        return None
    axes[0].set("display", "none")
    return ElementTree.tostring(root, encoding="utf-8")


def _unsealed(svg):
    """缩略图要仿 Origin 的像素：去掉色段的补缝细线，它会改变色条边上一级灰度。"""
    root = ElementTree.fromstring(svg)
    for group in root.iter():
        name = group.get("id", "")
        if name.endswith(".colorbar.solids") or name.startswith("tavotto.colorbar.end_"):
            for path in group.iter():
                if style := path.get("style"):
                    kept = (d for d in style.split(";") if not d.strip().startswith("stroke"))
                    path.set("style", ";".join(kept))
    return ElementTree.tostring(root, encoding="utf-8")


def _different(first, second):
    # A weighted greyscale conversion would lose changes in a single channel.
    r, g, b = ImageChops.difference(first, second).split()
    return ImageChops.lighter(r, ImageChops.lighter(g, b)).point(lambda v: 255 if v else 0)


def _paint_scale(native, original, old, new, background):
    changes = _different(old, new)
    if not changes.getbbox():
        return native
    # Origin and RenderCore round strokes and text to neighbouring pixels.
    # Cover that fringe, never the entire bounding rectangle of a scale.
    fringe = ImageFilter.MaxFilter(3)
    region = changes.filter(fringe)
    paper = Image.new("RGB", original.size, "white")
    scale = _different(old, background)
    ink = _different(original, paper)
    if (
        not scale.getbbox()
        or ImageChops.darker(region, _different(background, paper)).getbbox()
        or ImageChops.subtract(scale, ink.filter(fringe)).getbbox()
        or ImageChops.subtract(ImageChops.darker(region, ink), scale.filter(fringe)).getbbox()
    ):
        return None

    # The directory proves page ownership but a cached PNG can show an older
    # palette or layout. Require intersecting local ranges in every RGB channel.
    def excess(a, b):
        return ImageChops.subtract(a.filter(ImageFilter.MinFilter(3)), b.filter(fringe))

    mismatch = ImageChops.lighter(excess(old, original), excess(original, old))
    check = ImageChops.lighter(scale, region)
    if Image.composite(mismatch, Image.new("RGB", original.size), check).getbbox():
        return None

    # A coloured annotation crossing a black label can pass independent RGB
    # ranges. Reject unexplained chroma stronger than the pixel's grey component
    # (allowing for subpixel text antialiasing in the cached preview).
    def chroma(image):
        r, g, b = image.split()
        low = ImageChops.darker(r, ImageChops.darker(g, b))
        high = ImageChops.lighter(r, ImageChops.lighter(g, b))
        return ImageChops.subtract(high, low), low

    colour, grey = chroma(original)
    expected, _ = chroma(old)
    foreign = ImageChops.subtract(colour, ImageChops.add(grey, expected.filter(fringe)))
    if ImageChops.darker(region, foreign).getbbox():
        return None
    result = Image.composite(new, original, region)
    return _encode(result) if ImageChops.difference(result, original).getbbox() else native


def update_scale(native, roles, changed, before, after, render):
    """Refresh one identified colour scale only if the rest of the scene stays fixed."""
    axes = {role["primary_gid"] for key, role in roles.items() if key.startswith("axes:colorbar_")}
    targets = {gid.partition(".")[0] for gid in changed}
    if len(targets) != 1 or not targets <= axes:
        return None
    gid = targets.pop()
    original = _read_native(native)
    if original is None:
        return None
    before, after = _unsealed(before), _unsealed(after)
    _, size = svgasset.inspect_bytes(before)
    frame = size["w_pt"], size["h_pt"]
    _, edited = svgasset.inspect_bytes(after)
    if frame != (edited["w_pt"], edited["h_pt"]):
        return None
    # Supersample fine strokes within the same decoded-image size budget.
    limit = opju.MAX_PREVIEW_DIMENSION
    factor = min(4, limit // original.width, int(limit * frame[0] / frame[1] / original.width))
    width = original.width * factor
    if not factor or abs(width * frame[1] / frame[0] - original.height * factor) > factor + 1:
        return None
    bare = [_without_axes(svg, gid) for svg in (before, after)]
    if None in bare:
        return None

    def raster(svg):
        return Image.open(BytesIO(render(svg, frame, width)))

    background, updated = map(raster, bare)
    if (
        background.mode != "RGB"
        or updated.mode != "RGB"
        or background.size != updated.size
        or background.width != width
        or abs(background.height - original.height * factor) > factor + 1
        or ImageChops.difference(background, updated).getbbox()
    ):
        return None
    old, new = map(raster, (before, after))
    if any(im.size != background.size or im.mode != "RGB" for im in (old, new)):
        return None
    return _paint_scale(
        native,
        original,
        *(im.resize(original.size, Image.Resampling.BOX) for im in (old, new, background)),
    )
