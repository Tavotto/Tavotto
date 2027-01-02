"""Filled linear contours on editable worksheet XYZ observations."""

from contextlib import contextmanager

import numpy as np
from matplotlib import _tri
from matplotlib.collections import PolyCollection
from matplotlib.colors import to_rgba
from matplotlib.path import Path
from matplotlib.tri import Triangulation


def triangulate(x, y):
    """Choose the falling diagonal for exact rectangular Delaunay ties."""
    mesh = Triangulation(x, y)
    triangles = mesh.triangles.copy()
    # Work from the original mesh for every pair. Each rectangular triangle
    # has a single hypotenuse, so selected pairs cannot overlap.
    for edge in range(3):
        neighbors = mesh.neighbors[:, edge]
        rows = np.flatnonzero(neighbors > np.arange(len(triangles)))
        other = neighbors[rows]
        left, right, third = mesh.triangles[rows][:, [edge, (edge + 1) % 3, (edge + 2) % 3]].T
        fourth = mesh.triangles[other].sum(axis=1) - left - right
        lo = np.where(mesh.x[left] < mesh.x[right], left, right)
        hi = np.where(lo == left, right, left)
        ul = np.where(mesh.x[third] == mesh.x[lo], third, fourth)
        lr = np.where(ul == third, fourth, third)
        flip = (
            (mesh.x[lo] < mesh.x[hi])
            & (mesh.y[lo] < mesh.y[hi])
            & (mesh.x[ul] == mesh.x[lo])
            & (mesh.y[ul] == mesh.y[hi])
            & (mesh.x[lr] == mesh.x[hi])
            & (mesh.y[lr] == mesh.y[lo])
        )
        triangles[rows[flip]] = np.column_stack((lo[flip], lr[flip], ul[flip]))
        triangles[other[flip]] = np.column_stack((lr[flip], hi[flip], ul[flip]))
    return Triangulation(mesh.x, mesh.y, triangles)


def _interval_path(generator, low, high):
    vertices, codes = generator.create_filled_contour(low, high)
    # A rectangular grid already delivers one compound path, including
    # holes. Its empty chunk has no vertices.
    rings = [Path(v, c) for v, c in zip(vertices, codes, strict=True) if v is not None and len(v)]
    return rings[0] if len(rings) == 1 else Path.make_compound_path(*rings)


def project(points, spot, angle=None):
    """Where a text centred on ``spot`` meets a polyline: distance, arc length, direction.

    A text turned by ``angle`` degrees meets the line straight above or below its centre; the
    nearest point is ambiguous inside a tight bend, and only used when nothing lies there.
    Direction is 1 where the line runs the way the text reads, else -1.
    """
    steps = np.diff(points, axis=0)
    lengths = np.hypot(*steps.T)
    arcs = np.concatenate(([0.0], np.cumsum(lengths)))
    away = np.asarray(spot) - points[:-1]
    reading = np.array([1.0, 0.0])
    if angle is not None:
        reading = np.array([np.cos(np.radians(angle)), np.sin(np.radians(angle))])
        along = steps @ reading
        ahead = away @ reading
        with np.errstate(divide="ignore", invalid="ignore"):
            share = ahead / along
        crossed = np.flatnonzero((along != 0) & (share >= 0) & (share <= 1))
        if len(crossed):
            gaps = np.hypot(*(away[crossed] - share[crossed, None] * steps[crossed]).T)
            best = int(np.argmin(gaps))
            k = crossed[best]
            way = 1 if along[k] > 0 else -1
            return float(gaps[best]), float(arcs[k] + share[k] * lengths[k]), way
    share = np.clip(
        np.einsum("ij,ij->i", away, steps) / np.where(lengths > 0, lengths, 1) ** 2, 0, 1
    )
    gaps = np.hypot(*(away - share[:, None] * steps).T)
    k = int(np.argmin(gaps))
    way = 1 if steps[k] @ reading >= 0 else -1
    return float(gaps[k]), float(arcs[k] + share[k] * lengths[k]), way


def _without(points, holes):
    """The pieces of a polyline left outside ``(from, to)`` stretches of its arc length."""
    arc = np.concatenate(([0.0], np.cumsum(np.hypot(*np.diff(points, axis=0).T))))
    total = arc[-1]
    if np.array_equal(points[0], points[-1]):  # a hole may run over the joint of a closed line
        holes = [(a + k * total, b + k * total) for a, b in holes for k in (-1, 0, 1)]
    edges, reach = [], 0.0
    for a, b in sorted(holes):
        if b <= 0 or a >= total:
            continue
        if a > reach:
            edges.append((reach, a))
        reach = max(reach, b)
    if reach < total:
        edges.append((reach, total))
    pieces = []
    for a, b in edges:
        inner = points[(arc > a) & (arc < b)]
        ends = [[np.interp(v, arc, points[:, k]) for k in (0, 1)] for v in (a, b)]
        pieces.append(np.vstack((ends[0], inner, ends[1])))
    if len(pieces) > 1 and edges[0][0] == 0 and edges[-1][1] == total:
        if np.array_equal(points[0], points[-1]):  # keep the line whole across its joint
            pieces[0] = np.vstack((pieces.pop(), pieces[0][1:]))
    return pieces


class FilledContours(PolyCollection):
    """One scalar-mapped compound path per occupied height interval."""

    def __init__(self, x, y, z, levels, palette, norm, alpha):
        super().__init__(
            [], cmap=palette, norm=norm, edgecolors="none", antialiaseds=False, alpha=alpha
        )
        heights = np.asarray(z, dtype=float)
        if heights.ndim == 2:
            from contourpy import contour_generator

            self._tavotto_contour_grid = heights
            self._generator = contour_generator(x, y, heights, fill_type="ChunkCombinedCode")
        else:
            mesh = triangulate(x, y)
            self._tavotto_contour_samples = mesh, heights
            self._generator = _tri.TriContourGenerator(mesh.get_cpp_triangulation(), heights)
        self._tavotto_set_levels(levels)

    def _tavotto_set_levels(self, levels):
        """Re-cut the same worksheet samples when colour boundaries move."""
        # The last colour includes the upper boundary, including a flat plateau.
        bounds = [-np.inf, *levels[:-1], np.nextafter(levels[-1], np.inf), np.inf]
        if hasattr(self, "_tavotto_contour_grid"):
            # Rectangular generators include the upper endpoint. The chart
            # palette assigns an exact interior boundary to the next colour.
            bounds[1:-1] = np.nextafter(bounds[1:-1], -np.inf)
        self._intervals = []
        self._paths = []
        self._overlapping_paths = None
        scalars = []
        for i, (low, high) in enumerate(zip(bounds, bounds[1:])):
            path = _interval_path(self._generator, low, high)
            if len(path.vertices):
                self._paths.append(path)
                self._intervals.append((low, bounds[min(i + 2, len(bounds) - 1)]))
                if i == 0:
                    value = np.nextafter(levels[0], -np.inf)
                elif i == len(levels):
                    value = np.nextafter(levels[-1], np.inf)
                else:
                    value = levels[i - 1] / 2 + levels[i] / 2
                scalars.append(value)
        self.set_array(np.asarray(scalars))

    def get_paths(self):
        # PDF viewers independently antialias adjacent polygons against white.
        # For opaque fills, extend the lower colour under its next neighbour.
        # Translucent palettes and inspector opacity edits need disjoint areas.
        if (
            self.get_array() is None
            or self.get_alpha() is not None
            and not np.all(np.asarray(self.get_alpha()) == 1)
            or not np.all(self.to_rgba(self.get_array())[:, 3] == 1)
        ):
            return self._paths
        if self._overlapping_paths is None:
            self._overlapping_paths = [
                _interval_path(self._generator, low, high) for low, high in self._intervals
            ]
        return self._overlapping_paths


class CutContours(FilledContours):
    """Contours cut at their own heights, coloured by a separate (usually continuous) scale.

    Bands come first, then the isolines, as one collection: one artist, one identity.
    """

    def __init__(
        self,
        x,
        y,
        z,
        cuts,
        palette,
        norm,
        alpha,
        *,
        filled,
        line,
        labels=None,
        render_scale=1,
    ):
        self._cuts, self._filled, self._line = list(cuts), filled, line
        self._labels, self._render_scale = labels, render_scale
        self._painting = None
        super().__init__(x, y, z, cuts, palette, norm, alpha)
        from contourpy import contour_generator

        self._isolines, self._heights = [], []
        if line:
            generator = contour_generator(x, y, self._tavotto_contour_grid, line_type="Separate")
            for height in self._cuts:
                for points in generator.lines(height):
                    if np.ptp(points, axis=0).max() == 0:
                        continue  # the cut only touches a single peak or pit
                    self._isolines.append(Path(points))
                    self._heights.append(height)
        bands = self._band_heights if filled else []
        self.set_array(np.asarray([*bands, *self._heights], dtype=float))
        self.set_linewidth([0] * len(bands) + [line["width"] if line else 0] * len(self._heights))
        if line and "linestyle" in line:
            dash = line.get("dash_stroke")
            style = (0, dash["patterns"][line["linestyle"]]) if dash else line["linestyle"]
            if dash:
                self.set_capstyle(dash["capstyle"])
            self.set_linestyle(["-"] * len(bands) + [style] * len(self._heights))
        self.set_antialiased([False] * len(bands) + [True] * len(self._heights))

    def _tavotto_set_levels(self, levels):
        """The cuts stay where they are; moving the colour limits only recolours them."""
        if self._cuts is not levels and hasattr(self, "_band_heights"):
            return
        # A value exactly on a cut belongs to the band above it.
        bounds = [*np.nextafter(np.asarray(self._cuts, dtype=float), -np.inf), np.inf, np.inf]
        self._paths, self._intervals, self._band_heights = [], [], []
        self._overlapping_paths = None
        for k, height in enumerate(self._cuts if self._filled else ()):
            path = _interval_path(self._generator, bounds[k], bounds[k + 1])
            if len(path.vertices):
                self._paths.append(path)
                self._intervals.append((bounds[k], bounds[k + 2]))
                self._band_heights.append(height)

    def get_paths(self):
        bands = super().get_paths() if self._paths else []
        lines = getattr(self, "_isolines", ())
        if getattr(self, "_labels", None) and self.axes is not None:
            lines = self._opened(lines)
        nothing = Path(np.empty((0, 2)))
        part, box = self._painting or (None, None)
        if part == "bands":
            lines = [nothing] * len(lines)
        elif part == "lines":
            bands = [nothing] * len(bands)
            lines = [self._cut_to(box, line) or nothing for line in lines]
        return [*bands, *lines]

    @contextmanager
    def painting(self, part, box=None):
        """Draw only the bands, or only the lines cut to ``box`` (display coordinates)."""
        self._painting = part, box
        try:
            yield
        finally:
            self._painting = None

    def _cut_to(self, box, line):
        from .charttrim import clip_polyline

        transform = self.axes.transData
        runs = [
            run
            for piece in line.to_polygons(closed_only=False)
            for run in clip_polyline(transform.transform(piece), box)
        ]
        back = [Path(transform.inverted().transform(run)) for run in runs]
        return Path.make_compound_path(*back) if back else None

    def _opened(self, lines):
        """Break each line under its labels, measured on the page as it stands now."""
        transform = self.axes.transData
        points = 72 / self.axes.figure.dpi
        page = [transform.transform(line.vertices) * points for line in lines]
        holes = {}
        for level, x, y, angle, *gaps in self._labels["at"]:
            spot = transform.transform((x, y)) * points
            found = [
                (*project(page[k], spot, angle), k)
                for k, height in enumerate(self._heights)
                if height == self._cuts[level]
            ]
            if found and any(gaps):
                _, at, way, k = min(found)
                low, high = (gap / self._render_scale for gap in gaps[::way])
                holes.setdefault(k, []).append((at - low, at + high))
        opened = list(lines)
        for k, cuts in holes.items():
            # One compound path per line keeps colours and identities aligned.
            pieces = _without(page[k], cuts)
            back = [Path(transform.inverted().transform(p / points)) for p in pieces]
            opened[k] = Path.make_compound_path(*back) if back else Path(np.empty((0, 2)))
        return opened

    def add_labels(self, ax):
        """Numbers written on the lines, painted right above this collection."""
        if not self._labels:
            return
        from matplotlib.artist import Artist
        from matplotlib.text import Text

        from .bridgeboot import load_render_modules

        owner, labels, texts = self, self._labels, []
        for level, x, y, angle, *_ in labels["at"]:
            text = Text(
                x,
                y,
                labels["texts"][level],
                fontsize=labels["fontsize"] / self._render_scale,
                fontweight="bold" if labels.get("bold") else "normal",
                rotation=angle,
                rotation_mode="anchor",
                horizontalalignment="center",
                verticalalignment="center",
                parse_math=False,
                usetex=False,
            )
            text.set_figure(ax.figure)
            text.set_transform(ax.transData)
            text.set_clip_box(ax.bbox)
            text.set_clip_on(True)
            if not text.get_text().isascii():
                load_render_modules().overrides.ensure_text_fallback(text)
            texts.append((text, self._cuts[level]))

        class ContourLabels(Artist):
            def draw(self, renderer):
                if not self.get_visible() or not owner.get_visible():
                    return
                for text, height in texts:
                    text.set_color(labels.get("color") or owner._line_color(height))
                    text.set_alpha(owner.get_alpha())
                    text.draw(renderer)
                self.stale = False

        overlay = ContourLabels()
        overlay.set_zorder(self.get_zorder() + 0.001)
        ax.add_artist(overlay)

    def line_width(self):
        return float(self.get_linewidth()[-1]) if self._heights else self._line["width"]

    def _line_color(self, height):
        return (self._line or {}).get("color") or self.to_rgba(height)

    def update_scalarmappable(self):
        if self.get_array() is None:
            return
        colors = self.to_rgba(self.get_array(), self.get_alpha())
        bands = len(self._paths)
        clear = np.zeros_like(colors)
        lines = colors[bands:]
        if self._line and "color" in self._line:
            lines = np.tile(to_rgba(self._line["color"], self.get_alpha()), (len(lines), 1))
        self._facecolors = np.concatenate((colors[:bands], clear[bands:]))
        self._edgecolors = np.concatenate((clear[:bands], lines))


def legend_rings(contours):
    """A legend handle of three nested ellipses, and its handler.

    The rings show the kind of plot, not its cuts: outermost to innermost they take the
    first, middle and last colour of the map, and the pen of the lines.
    """
    from matplotlib.legend_handler import HandlerBase
    from matplotlib.patches import Ellipse, Patch

    class Ring(Ellipse):
        def __init__(self, *args, position, **kwargs):
            super().__init__(*args, **kwargs)
            self.position = position
            self.follow()

        def follow(self):
            """Take today's colour map and pen."""
            palette = contours.get_cmap()
            color = palette(int(self.position * (palette.N - 1)))
            line = contours._line
            self.set_facecolor(color if contours._filled else "none")
            self.set_edgecolor(line.get("color") or color if line else "none")
            self.set_linewidth(contours.line_width() if line else 0)
            if line and "linestyle" in line:
                dash = line.get("dash_stroke")
                self.set_linestyle(
                    (0, dash["patterns"][line["linestyle"]]) if dash else line["linestyle"]
                )
                if dash:
                    self.set_capstyle(dash["capstyle"])
            self.set_alpha(contours.get_alpha())

        def draw(self, renderer):
            self.follow()
            super().draw(renderer)

    class Rings(HandlerBase):
        def create_artists(self, legend, orig, left, drop, width, height, fontsize, trans):
            centre = (width / 2 - left, height / 2 - drop)
            rings = []
            for share, position in ((1, 0), (2 / 3, 0.5), (1 / 3, 1)):
                ring = Ring(
                    centre, width * share, height * share, position=position, transform=trans
                )
                ring._tavotto_ring_share = share
                rings.append(ring)
            return rings

    return Patch(), Rings()
