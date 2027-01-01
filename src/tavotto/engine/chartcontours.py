"""Filled linear contours on editable worksheet XYZ observations."""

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

    def __init__(self, x, y, z, cuts, palette, norm, alpha, *, filled, line):
        self._cuts, self._filled, self._line = list(cuts), filled, line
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
        return [*bands, *getattr(self, "_isolines", ())]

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
