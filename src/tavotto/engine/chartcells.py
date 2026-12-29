"""Scalar cells on rectangular and polar axes, including grouped worksheet blocks."""

from functools import cache
from itertools import groupby

from . import chartlooks


def decimal_label(value, places):
    """Fixed decimal precision with trailing fractional zeros suppressed."""
    text = f"{value:.{places}f}"
    return text.rstrip("0").rstrip(".") if places else text


def report_label(number, *, archived=False):
    """Decimal places apply to the mantissa for small and large values."""
    if archived:
        # Bundles with no number format used five significant digits only
        # when general formatting selected an exponent.
        compact = format(number, ".5g")
        return compact if "e" in compact else decimal_label(number, 5)
    if number and not 1e-3 <= abs(number) < 1e7:
        mantissa, exponent = f"{number:.5E}".split("E")
        return mantissa.rstrip("0").rstrip(".") + "E" + str(int(exponent))
    return decimal_label(number, 5)


def _breaks(labels):
    result = []
    for group, (_, members) in enumerate(groupby(labels)):
        result.extend(group for _ in members)
    return result


def intervals(breaks, start, stop, gap):
    """Cell edges in row/column order, including a half gap at each outer edge."""
    span = abs(stop - start)
    cell = (span - (1 + breaks[-1]) * gap) / len(breaks)
    if cell <= 0:
        raise ValueError("Group gaps exceed the available cell extent")
    direction = 1 if stop > start else -1
    return [
        tuple(start + direction * (gap * (0.5 + group) + edge * cell) for edge in (i, i + 1))
        for i, group in enumerate(breaks)
    ]


def visible_indices(rows, cols, triangle):
    """Worksheet addresses in the collection's painted path order."""
    if not triangle:
        return range(rows * cols)
    return tuple(
        r * cols + c
        for r in range(rows)
        for c in (range(r + 1) if triangle == "lower" else range(r, cols))
    )


def draw_sectors(ax, values, extent, cmap, norm, style, render_scale):
    """Paint the scalar grid as annular sectors on the live polar data transform."""
    import numpy as np
    from matplotlib.collections import PolyCollection

    rows, cols = values.shape
    angles = np.linspace(np.pi / 2, -3 * np.pi / 2, cols + 1)
    radii = np.linspace(*extent[2:], rows + 1)
    vertices = [
        [(a, lo), (a, hi), (b, hi), (b, lo), (a, lo)]
        for lo, hi in zip(radii[:-1], radii[1:], strict=True)
        for a, b in zip(angles[:-1], angles[1:], strict=True)
    ]
    cells = PolyCollection(
        vertices,
        array=values.ravel(),
        cmap=cmap,
        norm=norm,
        edgecolors="none",
        linewidths=0,
        **style,
    )
    for path in cells.get_paths():
        # PolarTransform turns constant-radius segments into true circular arcs.
        path._interpolation_steps = 2
    # 扇形格之间同样会透出浅缝。斜边与弧边关抗锯齿会起锯齿，只盖同色细线。
    seal_on_draw(cells, SEAL_PT / render_scale, look="strip_seams", hard_edges=False)
    ax.add_collection(cells, autolim=False)
    return cells


#: Final width of the hairline that closes the seam between touching cells.
SEAL_PT = 0.25


def opaque(artist):
    """按此刻要画的填充色判断，用户改过透明度也算数。"""
    artist.update_scalarmappable()
    colours = artist.get_facecolor().reshape(-1, 4)
    return len(colours) > 0 and bool((colours[:, 3] == 1).all())


def seal_on_draw(artist, width, *, look, hard_edges):
    """贴着画的色块在落笔那一刻补缝，属性与存回里仍是工程原来的笔。

    建图时的线宽或线色被改过，就照用户的画。半透明时不比补缝线粗的描边不画：
    相邻色块叠了细线会印出深色条纹；更粗的是工程自己的描边，原样画。
    ``hard_edges`` 让 SVG 查看器别对色块抗锯齿，PDF 没有这个开关。
    """
    draw = artist.draw
    built = list(artist.get_linewidth()), str(artist._original_edgecolor)

    def sealed(renderer):
        if not chartlooks.applies(look):
            return draw(renderer)
        if hard_edges:
            artist.touching = True
        pen = artist._linewidths, artist._original_edgecolor, artist._edgecolors
        if (list(pen[0]), str(pen[1])) == built:
            # 没有线色时线宽不起作用（色条色段记着 1.0），当作没有描边。
            stated = [0] if str(pen[1]) == "none" else pen[0]
            if opaque(artist):
                artist._linewidths = [max(w, width) for w in stated]
                artist._original_edgecolor = artist._edgecolors = "face"
            else:
                artist._linewidths = [w if w > width else 0 for w in stated]
        try:
            return draw(renderer)
        finally:
            artist._linewidths, artist._original_edgecolor, artist._edgecolors = pen

    artist.draw = sealed


def seal_scale(cbar, render_scale):
    """色条的相邻色段也是贴着画的小格，与格子图同样补缝。

    改色表、改级数时 matplotlib 会重建色段，所以挂在重建处，不是只改一次。
    """
    build = cbar._add_solids

    def seal():
        if cbar.solids is not None:
            seal_on_draw(cbar.solids, SEAL_PT / render_scale, look="scale_seams", hard_edges=True)

    def add(*args, **kwargs):
        build(*args, **kwargs)
        seal()

    cbar._add_solids = add
    seal()
    _seal_ends(cbar, SEAL_PT / render_scale)


def _seal_ends(cbar, width):
    """两端超出色阶范围的色块与首末色段也是贴着画的，不补就在端点刻度处露一条浅线。

    matplotlib 在改刻度范围的回调里重建它们，所以挂在色条轴落笔处，逐个补上。
    """
    draw = cbar.ax.draw

    def sealed(renderer):
        for index, patch in enumerate(cbar._extend_patches):
            if not hasattr(patch, "touching"):
                # 尖头的斜边压着色条边框时看不出锯齿；没有边框就只盖细线。
                outlined = cbar.outline.get_visible() and cbar.outline.get_linewidth() >= 0.5
                place = cbar.ax.figure.axes.index(cbar.ax)
                name = f"tavotto.colorbar.end_{place}_{index}"
                _seal_patch(patch, name, width, hard_edges=cbar.extendrect or outlined)
        mesh = cbar.solids
        if mesh is None or not chartlooks.applies("scale_end_seams"):
            return draw(renderer)
        # 查看器给裁剪框的边抗锯齿，首末色段会透出白底；色段本就在轴内时不裁。
        corners, view = mesh.get_coordinates().reshape(-1, 2), cbar.ax.viewLim
        inside = (corners.min(0) >= view.min - 1e-9 * abs(view.size)).all() and (
            corners.max(0) <= view.max + 1e-9 * abs(view.size)
        ).all()
        clipped = mesh.get_clip_on()
        mesh.set_clip_on(clipped and not inside)
        try:
            return draw(renderer)
        finally:
            mesh.set_clip_on(clipped)

    cbar.ax.draw = sealed


def _seal_patch(patch, name, width, *, hard_edges):
    draw = patch.draw
    patch.touching = False

    def sealed(renderer):
        if not chartlooks.applies("scale_end_seams"):
            return draw(renderer)
        patch.touching = hard_edges
        # 名字只在补缝时起：旧画法的图里色块仍按 matplotlib 的序号编。
        patch.set_gid(name)
        pen = patch._linewidth, patch._edgecolor
        if patch.get_facecolor()[3] == 1:
            patch._linewidth, patch._edgecolor = width, patch.get_facecolor()
        try:
            return draw(renderer)
        finally:
            patch._linewidth, patch._edgecolor = pen

    patch.draw = sealed


def draw(
    ax, values, extent, groups, cmap, norm, style, *, columns=None, cell_gaps=None, render_scale=1
):
    import numpy as np
    from matplotlib.collections import PathCollection, PolyCollection
    from matplotlib.path import Path
    from matplotlib.ticker import FuncFormatter, Locator

    x0, x1, y0, y1 = extent
    if cell_gaps is None:
        xbreaks, ybreaks = (
            _breaks(columns[v] if isinstance(v, str) else v) for v in (groups["x"], groups["y"])
        )
        fraction = groups["gap_fraction"]
    else:
        xbreaks, ybreaks = range(len(values[0])), range(len(values))
        fraction = cell_gaps[0]
    gap_x = abs(x1 - x0) * fraction / (1 + xbreaks[-1])
    xs = intervals(xbreaks, x0, x1, gap_x)
    cols = len(xs)
    triangle = groups.get("triangle")
    indices = visible_indices(len(values), cols, triangle)

    def y_gap():
        if cell_gaps is not None:
            return abs(y1 - y0) * cell_gaps[1] / len(values)
        # Convert the X gap to display length, then to the current Y coordinates.
        return gap_x * ax.bbox.width / ax.bbox.height * abs(ax.viewLim.height / ax.viewLim.width)

    class GroupCenters(Locator):
        def __init__(self, horizontal):
            self.horizontal = horizontal

        def __call__(self):
            pairs = xs if self.horizontal else intervals(ybreaks, y0, y1, y_gap())
            return np.array(sorted((a + b) / 2 for a, b in pairs))

    class GroupedCells(PolyCollection):
        # The transform can change during zoom, a layout edit, or export at a
        # different aspect ratio. Hit testing and drawing must use the same paths.
        last_gap = None
        painting = False
        #: Cells meet with no gap and no border; the SVG then asks for hard edges.
        touching = False
        sealing = False

        #: Origin strokes each cell side on its own with flat ends, so a corner
        #: no neighbouring cell covers keeps a square notch.
        separate_sides = "edge_segments" in groups
        filling = False

        def draw(self, renderer):
            self.painting = True
            # Collection.draw reads the stored widths, not the getter.
            widths = self._linewidths
            self.touching = self.borderless() and chartlooks.applies("cell_seams")
            # Decided once, from the pen as stated, before the hairline replaces it.
            self.sealing = self.sealed()
            if self.sealing:
                self._linewidths = [SEAL_PT / render_scale]
            try:
                if not self.separate_sides:
                    super().draw(renderer)
                    return
                # Fills and sides are one object in the SVG, under this id.
                gid = PolyCollection.get_gid(self)
                renderer.open_group("cells", gid)
                try:
                    self.filling = True
                    try:
                        super().draw(renderer)
                    finally:
                        self.filling = False
                    self._draw_sides(renderer)
                finally:
                    renderer.close_group("cells")
            finally:
                self.sealing = False
                self._linewidths = widths
                self.painting = False

        def borderless(self):
            if gap_x or (cell_gaps and cell_gaps[1]) or y_gap():
                return False
            return not (
                np.any(super().get_linewidth()) and np.any(super().get_edgecolor()[..., 3:])
            )

        def sealed(self):
            """Opaque unbordered cells that touch: each needs a hairline of its own colour.

            A map with a missing cell, or whose edge colour or width was chosen,
            is drawn exactly as it says.

            Viewers antialias neighbouring paths separately, which leaves a pale seam.
            SVG viewers are told not to antialias them; PDF has no such switch, so
            the hairline covers the seam. Translucent cells keep none, their
            overlap would print darker.
            """
            if not self.painting or not self.touching:
                return False
            if self._original_edgecolor is not None or np.any(super().get_linewidth()):
                return False
            return opaque(self)

        def _draw_sides(self, renderer):
            colors, widths = self.get_edgecolor(), self.get_linewidth()
            if not self.get_visible() or not len(colors) or not np.any(widths):
                return
            # The unscaled dash specs; get_linestyle() is already scaled by width.
            styles = self._us_linestyles
            # One compound path per pen: stroked once, a translucent pen does not
            # darken where two sides overlap, within a cell or between neighbours.
            pens = {}
            for i, path in enumerate(self.get_paths()):
                color = tuple(colors[i % len(colors)])
                width = widths[i % len(widths)]
                if color[3] == 0 or not width:
                    continue
                offset, dashes = styles[i % len(styles)]
                key = color, width, (offset, None if dashes is None else tuple(dashes))
                corners = path.vertices[:4]
                for k in range(4):
                    pens.setdefault(key, []).extend((corners[k], corners[(k + 1) % 4]))
            if not pens:
                return
            sides = PathCollection(
                [
                    Path(points, [Path.MOVETO, Path.LINETO] * (len(points) // 2))
                    for points in pens.values()
                ],
                facecolors="none",
                edgecolors=[key[0] for key in pens],
                linewidths=[key[1] for key in pens],
                linestyles=[key[2] for key in pens],
                capstyle="butt",
                transform=self.get_transform(),
                zorder=self.get_zorder(),
            )
            sides.set_figure(self.figure)
            sides.axes = self.axes
            sides.set_clip_box(self.get_clip_box())
            path = self.get_clip_path()
            if path is not None:
                sides.set_clip_path(path)
            sides.set_clip_on(self.get_clip_on())
            sides.draw(renderer)

        def get_gid(self):
            # While the two passes are drawn, draw() holds the group that carries
            # the id; repeating it on the fill group would duplicate it in SVG.
            return None if self.painting and self.separate_sides else super().get_gid()

        def get_edgecolor(self):
            if self.sealing:
                return self.get_facecolor()
            if self.filling:
                return np.empty((0, 4))
            edges = super().get_edgecolor()
            if self.painting and len(edges):
                # A transparent palette slot omits the tile, including its pen.
                # Keep its cell address and bounds for editing and text labels.
                skip = self.to_rgba(self.get_array())[:, 3] == 0
                if skip.any():
                    edges = edges[np.arange(len(skip)) % len(edges)].copy()
                    edges[skip, 3] = 0
            return edges

        def get_paths(self):
            gap = y_gap()
            if gap != self.last_gap:
                ys = intervals(ybreaks, y0, y1, gap)
                vertices = []
                for index in indices:
                    r, c = divmod(index, cols)
                    left, right = xs[c]
                    first, last = ys[r]
                    vertices.append([(left, first), (left, last), (right, last), (right, first)])
                self.set_verts(vertices)
                self.last_gap = gap
            return super().get_paths()

    scalars = np.ravel(values)
    if triangle:
        scalars = scalars[list(indices)]
    cells = GroupedCells([], array=scalars, cmap=cmap, norm=norm, **style)
    cells.cell_indices = indices
    ax.add_collection(cells, autolim=False)
    if cell_gaps is not None:
        return cells
    ax.xaxis.set_major_locator(GroupCenters(True))
    ax.yaxis.set_major_locator(GroupCenters(False))
    # Locators return cell centres in increasing data coordinates, also when
    # the native extent runs from high to low. Keep names on their cells.
    for dim, key in groups.get("label_columns", {}).items():
        horizontal = dim == "x"
        axis = ax.xaxis if horizontal else ax.yaxis
        names = columns[key]
        if (x0 > x1 and horizontal) or (y0 > y1 and not horizontal):
            names = names[::-1]
        axis.set_major_formatter(
            FuncFormatter(
                lambda value, pos, names=names: (
                    names[pos] if pos is not None and 0 <= pos < len(names) else ""
                )
            )
        )
    return cells


def label_grid(ax, image, grid, decimals=None, fontsize=None):
    """Paint the label grid against the same cell geometry and colour map as the values."""
    from matplotlib.artist import Artist
    from matplotlib.collections import PolyCollection
    from matplotlib.text import Text
    from matplotlib.transforms import Bbox

    class CellLabels(Artist):
        def draw(self, renderer):
            if not self.get_visible() or not image.get_visible():
                return
            rows, cols = len(grid["values"]), len(grid["values"][0])
            grouped = isinstance(image, PolyCollection)
            if grouped:
                paths = image.get_paths()
            else:
                left, right, bottom, top = image.get_extent()
                if image.origin == "upper":
                    bottom, top = top, bottom
                dx, dy = (right - left) / cols, (top - bottom) / rows

            @cache
            def cell_text(ascii_only):
                # The figure fallback pass cannot see labels created during draw.
                # Keep the extra families off the SVG's ordinary ASCII cells.
                text = Text(
                    horizontalalignment="center",
                    verticalalignment="center",
                    fontfamily="Arial",
                    parse_math=False,
                    usetex=False,
                )
                text.set_figure(ax.figure)
                text.set_transform(ax.transData)
                text.set_clip_box(ax.bbox)
                text.set_clip_on(True)
                text.set_alpha(image.get_alpha())
                if not ascii_only:
                    from .bridgeboot import load_render_modules

                    load_render_modules().overrides.ensure_text_fallback(text)
                return text

            indices = image.cell_indices if grouped else range(rows * cols)
            for slot, index in enumerate(indices):
                r, c = divmod(index, cols)
                value = grid["values"][r][c]
                if decimals is None:
                    label = grid["labels"][r][c]
                else:
                    label = decimal_label(value, decimals) if value is not None else ""
                if not label:
                    continue
                bounds = (
                    paths[slot].get_extents()
                    if grouped
                    else Bbox.from_bounds(left + c * dx, bottom + r * dy, dx, dy)
                )
                (x, y), (x1, y1) = bounds.get_points()
                display = ax.transData.transform_bbox(bounds)
                size = min(abs(display.width), abs(display.height)) / renderer.points_to_pixels(1)
                red, green, blue, _ = (
                    image.to_rgba(value) if value is not None else image.get_cmap().get_bad()
                )
                text = cell_text(label.isascii())
                text.set_color(
                    "black" if 0.299 * red + 0.587 * green + 0.114 * blue >= 0.5 else "white"
                )
                # A stored label size wins; other label grids have none to read.
                text.set_fontsize(size * 0.36 if fontsize is None else fontsize)
                text.set_position(((x + x1) / 2, (y + y1) / 2))
                text.set_text(label)
                text.draw(renderer)
            self.stale = False

    overlay = CellLabels()
    overlay.set_zorder(image.get_zorder() + 0.001)
    ax.add_artist(overlay)


def square_color_values(series, columns):
    values = columns[series["square_cells"]["scale"]["column"]]
    return [float(v) if v != "" else float("nan") for v in values] + [float("nan")] * (
        len(columns[series["x"]]) - len(values)
    )


def draw_squares(ax, series, columns, mapping, render_scale):
    """Draw worksheet rows at X/Y, with square widths measured along the live X axis."""
    import math

    import numpy as np
    from matplotlib.collections import PathCollection
    from matplotlib.markers import MarkerStyle
    from matplotlib.transforms import Affine2D, IdentityTransform, ScaledTranslation

    from .chartsectors import contrast_color

    spec = series["square_cells"]
    label = spec["label"]
    palette, norm = mapping
    unit = spec["unit_pt"] / render_scale
    edgewidth = spec["edgewidth"] / render_scale
    xs, ys = columns[series["x"]], columns[series["y"]]
    rows = []
    marker = MarkerStyle("s")
    dx, dy = (v / render_scale for v in label["offset_pt"])
    right_edge = Affine2D()
    label_transform = (
        ax.transData + right_edge + ScaledTranslation(dx / 72, dy / 72, ax.figure.dpi_scale_trans)
    )

    class Squares(PathCollection):
        fixed_area = None

        def _tavotto_set_bound_area(self, value):
            # Undo supplies the original array. Resume following the X axis.
            self.fixed_area = float(value) if isinstance(value, (int, float)) else None

        def draw(self, renderer):
            left, right = ax.get_xlim()
            points_wide = ax.get_window_extent().width / renderer.points_to_pixels(1)
            diameter = spec["width_x"] * points_wide / abs(right - left)
            side = unit * math.floor(diameter / unit + 0.5)
            if self.fixed_area is None:
                self.set_sizes([max(0, side - edgewidth) ** 2])
            else:
                self.set_sizes([self.fixed_area])
                side = math.sqrt(self.fixed_area) + edgewidth
            if label["anchor"] == "right":
                right_edge.clear().translate(renderer.points_to_pixels(side / 2), 0)
            super().draw(renderer)

    points = Squares(
        [marker.get_path().transformed(marker.get_transform())],
        offsets=np.column_stack((xs, ys)),
        offset_transform=ax.transData,
        linewidths=edgewidth,
        edgecolors=spec["edgecolor"],
        facecolors=None if spec["fill"] == "scale" else "none",
        cmap=palette,
        norm=norm,
        alpha=series.get("style", {}).get("alpha", 1),
        zorder=2,
    )
    points.set_transform(IdentityTransform())
    values = []
    if palette is not None:
        values = np.ma.masked_invalid(square_color_values(series, columns))
        if spec["fill"] == "scale":
            points.set_array(values)
        points._tavotto_missing_color = spec["scale"]["missing_color"]
    ax.add_collection(points, autolim=False)
    for row, (x, y, value) in enumerate(zip(xs, ys, columns[label["column"]])):
        if value == "":
            continue
        artist = ax.text(
            x,
            y,
            value if isinstance(value, str) else format(value, ".15g"),
            transform=label_transform,
            ha="left" if label["anchor"] == "right" else "center",
            va="baseline",
            fontsize=label["fontsize"] / render_scale,
            family=label["fontfamily"],
            weight=label["fontweight"],
            color="black" if label["color"] == "contrast" else label["color"],
            parse_math=False,
            zorder=2.1,
        )
        rows.append((artist, row))
    if label["color"] == "contrast":

        def recolor(changed):
            inks = changed.to_rgba(values)
            for artist, row in rows:
                artist.set_color(contrast_color(inks[row]))

        recolor(points)
        points.callbacks.connect("changed", recolor)
    return points, [artist for artist, _ in rows]
