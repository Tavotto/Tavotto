"""Data-space regions and prediction ellipses derived from worksheet observations."""

import math
from dataclasses import dataclass

from .patchspec import make_patch, with_patch_value


def _unit_circle():
    # Eight cubic arcs keep the geometry compact regardless of the size of the axes.
    result = [(1.0, 0.0)]
    tangent = 4 / 3 * math.tan(math.pi / 16)
    for step in range(1, 9):
        x, y = result[-1]
        angle = step * math.pi / 4
        u, v = (math.cos(angle), math.sin(angle)) if step < 8 else (1.0, 0.0)
        result.extend(
            ((x - tangent * y, y + tangent * x), (u + tangent * v, v - tangent * u), (u, v))
        )
    return (*result, result[0])


_CIRCLE = _unit_circle()
_BOX = ((-1, -1), (1, -1), (1, 1), (-1, 1), (-1, -1))


def _centered_coordinate(points, column):
    # An exact power-of-two rescaling keeps covariance products in range even
    # when the two worksheet columns use very different physical units.
    exponent = math.frexp(max(abs(p[column]) for p in points))[1]
    values = [math.ldexp(p[column], -exponent) for p in points]
    mean = math.fsum(values) / len(values)
    return mean, [v - mean for v in values], exponent


def prediction_paths(series, columns, source):
    """Affine unit circles for bivariate prediction regions, in worksheet group order."""
    from . import chartmodel

    groups = {}
    for level, x, y in zip(
        chartmodel.row_group_levels(source, columns),
        columns[series["x"]],
        columns[series["y"]],
        strict=True,
    ):
        groups.setdefault(level, []).append((x, y))
    for i, points in enumerate(groups.values()):
        n = len(points)
        if n < 3:
            continue
        mx, dx, exponent_x = _centered_coordinate(points, 0)
        my, dy, exponent_y = _centered_coordinate(points, 1)
        sx = math.sqrt(math.fsum(x * x for x in dx) / (n - 1))
        if not sx:
            continue
        # Cholesky factor of the sample covariance. The residual sum of squares
        # avoids cancellation for nearly collinear observations.
        b = math.fsum(x * y for x, y in zip(dx, dy, strict=True)) / (n - 1) / sx
        sy = math.sqrt(
            math.fsum((y - b * x / sx) ** 2 for x, y in zip(dx, dy, strict=True)) / (n - 1)
        )
        if sy <= 8 * math.ulp(max(map(abs, dy))):
            continue
        # Exact bivariate F prediction radius. For F(2,n-2) the quantile
        # simplifies to an exponential, including the finite-sample correction.
        scale = math.sqrt(
            (n + 1)
            * (n - 1)
            / n
            * math.expm1(-2 * math.log1p(-series["region"]["level"]) / (n - 2))
        )
        yield (
            i,
            [
                (
                    math.ldexp(mx + scale * sx * u, exponent_x),
                    math.ldexp(my + scale * (b * u + sy * v), exponent_y),
                )
                for u, v in _CIRCLE
            ],
        )


def density_path(sample, spec):
    """Draw a one-sided Gaussian KDE at the specified category coordinate."""
    import numpy as np

    # Work in power-of-two units so variance and distances do not overflow for
    # finite observations with a large common offset. Linear binning bounds
    # the work by the number of observations plus the fixed plotting grid.
    exponent = math.frexp(max(map(abs, sample)))[1]
    values = np.ldexp(np.asarray(sample, dtype=float), -exponent)
    offset = values.min()
    values -= offset
    baseline = spec["position"]
    sample_span = "sample_bandwidth_sd" in spec
    factor = spec["sample_bandwidth_sd"] if sample_span else 0.9 * len(values) ** -0.2
    bandwidth = values.std(ddof=1) * factor
    if sample_span and values.max() == 0:
        width = -spec["width"] if spec["side"] in ("left", "bottom") else spec["width"]
        segment = [(baseline, sample[0]), (baseline + width, sample[0]), (baseline, sample[0])]
        return [(v, s) for s, v in segment] if spec["side"] in ("top", "bottom") else segment
    if not bandwidth and not sample_span:
        # A constant sample uses a unit bandwidth in observation units.
        exponent, offset = 0, sample[0]
        bandwidth = 1.0
    lo, hi = (
        (0, values.max())
        if sample_span
        else (values.min() - 5 * bandwidth, values.max() + 5 * bandwidth)
    )
    grid, step = np.linspace(lo, hi, 2001 if sample_span else 2049, retstep=True)
    cell = np.clip((values - lo) / step, 0, len(grid) - 1)
    bins = np.minimum(np.floor(cell).astype(int), len(grid) - 2)
    fractions = cell - bins
    counts = np.bincount(bins, weights=1 - fractions, minlength=len(grid))
    counts += np.bincount(bins + 1, weights=fractions, minlength=len(grid))
    # For a very narrow fixed bandwidth the sampled Gaussian reduces to its
    # central bin. At the opposite limit the curve approaches a uniform height.
    with np.errstate(over="ignore", under="ignore"):
        radius = math.ceil(min(len(grid) - 1, 8 * (bandwidth / step)))
        if radius:
            kernel = np.exp(-0.5 * (np.arange(-radius, radius + 1) * step / bandwidth) ** 2)
            heights = np.convolve(counts, kernel, mode="full")[radius : radius + len(grid)]
        else:
            heights = counts
    heights /= heights.max()
    if sample_span:
        levels = np.ldexp(offset + np.r_[grid[0], grid, grid[-1]], exponent)
        widths = spec["width"] * np.r_[0, heights, 0]
    else:
        # The native automatic extent ends when the curve reaches 0.5% of its
        # peak. Keep the valleys between modes even when they fall below that level.
        first, last = np.flatnonzero(heights >= 0.005)[[0, -1]]

        def crossing(i, neighbour):
            fraction = (0.005 - heights[i]) / (heights[neighbour] - heights[i])
            return grid[i] + fraction * (grid[neighbour] - grid[i])

        lower, upper = crossing(first, first - 1), crossing(last, last + 1)
        levels = np.ldexp(
            offset + np.r_[lower, lower, grid[first : last + 1], upper, upper], exponent
        )
        widths = spec["width"] * np.r_[0, 0.005, heights[first : last + 1], 0.005, 0]
    slots = baseline - widths if spec["side"] in ("left", "bottom") else baseline + widths
    xy = (slots, levels) if spec["side"] in ("left", "right") else (levels, slots)
    contour = list(zip(*xy, strict=True))
    return [*contour, contour[0]]


def panel_corners(series, columns, xlim, ylim):
    """Fill in the viewport ends after every change of scale or limits."""
    edges = series["region"]["panel_edges"]

    def pair(dim, limits):
        values = iter(columns[series[dim]])
        return [
            bound if dim + end in edges else next(values)
            for end, bound in zip(("min", "max"), sorted(limits))
        ]

    return pair("x", xlim), pair("y", ylim)


def _span_ring(series, columns, xlim, ylim):
    (x0, x1), (y0, y1) = panel_corners(series, columns, xlim, ylim)
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]


def paths(series, columns, *, source=None, axes=None):
    if series.get("region", {}).get("shape") == "panel_span":
        yield _span_ring(series, columns, axes["xlim"], axes["ylim"])
        return
    if series.get("region", {}).get("shape") == "prediction_ellipses":
        for _, ring in prediction_paths(series, columns, source):
            yield ring
        return
    if (
        "notched_box" in series
        or "quartile_box" in series
        or series.get("region", {}).get("shape") == "radar_polygon"
    ):
        from . import chartmodel

        xs, ys = chartmodel.series_coordinates(series, columns)
        ring = list(zip(xs, ys, strict=True))
        yield [*ring, ring[0]]
        return
    spec = series["region"]
    if spec["shape"] == "half_violin":
        yield density_path(columns[series["y"]], spec)
        return
    if spec["shape"] == "polygon" and series.get("missing_rows") == "break":
        from .chartmodel import closed_paths

        yield from closed_paths(columns[series["x"]], columns[series["y"]])
        return
    if spec["shape"] in ("polygon", "polygon_exterior"):
        ring = list(zip(columns[series["x"]], columns[series["y"]], strict=True))
        yield [*ring, ring[0]]
        return
    unit = _CIRCLE if spec["shape"] == "ellipse" else _BOX
    for x, y, rx, ry in zip(
        columns[series["x"]],
        columns[series["y"]],
        columns[spec["radius_x"]],
        columns[spec["radius_y"]],
        strict=True,
    ):
        yield [(x + abs(rx) * u, y + abs(ry) * v) for u, v in unit]


def add_span(ax, span, render_scale):
    from matplotlib.colors import to_rgba
    from matplotlib.patches import Rectangle

    class Highlight(Rectangle):
        # Matplotlib's colour picker sends RGB. Keep the opacity of the fill
        # independent of the opaque outline on edits and restore.
        def set_facecolor(self, color):
            if isinstance(color, str):
                color = to_rgba(color, span["fill_alpha"])
            super().set_facecolor(color)

    return ax.add_patch(
        Highlight(
            (span["left"], 0),
            span["right"] - span["left"],
            1,
            transform=ax.transAxes,
            clip_on=False,
            zorder=0.9,
            facecolor=span["facecolor"],
            edgecolor=span["edgecolor"],
            linewidth=span["linewidth"] / render_scale,
            visible=span["visible"],
        )
    )


def add_predictions(ax, series, columns, source, lines, render_scale):
    from matplotlib.collections import PolyCollection
    from matplotlib.colors import to_rgba, to_rgba_array
    from matplotlib.path import Path

    from .chartbars import tinted_rgb

    style = series["style"]
    groups = list(prediction_paths(series, columns, source))

    class PredictionRegions(PolyCollection):
        # Group colours are edited on the same scatter artists as the observations.
        # Explicit region colours detach that particular pen or brush.
        linked_edge = False
        linked_face = False

        def get_edgecolor(self):
            if self.linked_edge:
                return to_rgba_array([lines[i].get_color() for i, _ in groups], self.get_alpha())
            return super().get_edgecolor()

        def get_facecolor(self):
            if self.linked_face:
                alpha = style["fill_opacity"]
                if self.get_alpha() is not None:
                    alpha *= self.get_alpha()
                return to_rgba_array(
                    [
                        (
                            *tinted_rgb(to_rgba(lines[i].get_color()), series["region"]["tint"]),
                            alpha,
                        )
                        for i, _ in groups
                    ]
                )
            return super().get_facecolor()

        def set_edgecolor(self, color):
            self.linked_edge = False
            super().set_edgecolor(color)

        def set_facecolor(self, color):
            self.linked_face = False
            if isinstance(color, str) and color.lower() != "none":
                color = to_rgba(color, style["fill_opacity"])
            super().set_facecolor(color)

    artist = PredictionRegions([], linewidth=style["linewidth"] / render_scale)
    artist.linked_edge = artist.linked_face = True
    codes = [Path.MOVETO, *([Path.CURVE4] * 24), Path.CLOSEPOLY]
    artist.set_verts_and_codes([ring for _, ring in groups], [codes] * len(groups))
    ax.add_collection(artist, autolim=False)
    return artist


def collection_linestyle(artist):
    """Recover the edit name from the unscaled Matplotlib pen, including after undo."""
    from matplotlib.lines import _get_dash_pattern

    offset, dashes = artist._us_linestyles[0]
    for name in ("--", "-.", ":"):
        start, sequence = _get_dash_pattern(name)
        if offset == start and tuple(dashes or ()) == tuple(sequence):
            return name
    return "-"


def add(ax, series, columns, render_scale):
    from matplotlib.collections import PolyCollection
    from matplotlib.colors import to_rgba, to_rgba_array
    from matplotlib.path import Path

    shape = series.get("region", {}).get(
        "shape", "notched_box" if "notched_box" in series else "rectangle"
    )

    from .chartbars import tinted_rgb

    class Regions(PolyCollection):
        def get_facecolor(self):
            # A region always has one editable brush. Preserve the native 'none'
            # in its source setting and expose that empty brush as transparent RGBA.
            colors = super().get_facecolor()
            return colors if len(colors) else to_rgba_array([(0, 0, 0, 0)])

        def set_edgecolor(self, color):
            super().set_edgecolor(color)
            if "face_tint" in style and not self._explicit_face and len(self.get_edgecolor()):
                super().set_facecolor(
                    (
                        *tinted_rgb(self.get_edgecolor()[0], style["face_tint"]),
                        style.get("fill_opacity", 1),
                    )
                )

        _explicit_face = False

        # A change of RGB retains the independently stored fill opacity.
        def set_facecolor(self, color):
            if isinstance(color, str):
                self._explicit_face = True
                # Keep the no-brush sentinel distinct from an explicitly transparent ink.
                if color.lower() != "none":
                    color = to_rgba(color, style.get("fill_opacity", 1))
            super().set_facecolor(color)

    style = series.get("style", {})
    if shape == "panel_span":
        # A finite end in one direction may have no finite partner in the
        # other. Update the data limits independently, before following them.
        for dim in "xy":
            if values := columns[series[dim]]:
                ax.update_datalim([(v, v) for v in values], updatex=dim == "x", updatey=dim == "y")

        class PanelSpan(Regions):
            def draw(self, renderer):
                self.set_verts([_span_ring(series, columns, ax.get_xlim(), ax.get_ylim())[:-1]])
                super().draw(renderer)

        cls = PanelSpan
        shapes = [_span_ring(series, columns, ax.get_xlim(), ax.get_ylim())]
    else:
        shapes = list(paths(series, columns))
        cls = Regions
    if shape == "radar_polygon":

        class RadarPolygon(Regions):
            def draw(self, renderer):
                # The source joins the remaining spokes when a radius falls inside
                # the inner limit. Keep the observation in its worksheet column.
                inner = min(ax.get_ylim())
                points = [point for point in shapes[0][:-1] if point[1] >= inner]
                self.set_verts([points] if len(points) >= 2 else [], closed=True)
                super().draw(renderer)

        cls = RadarPolygon
    elif interior := series.get("region", {}).get("interior_lines"):

        class RuledPolygon(Regions):
            """Keep the outline and ordered interior strokes under the same object id."""

            def draw(self, renderer):
                if not self.get_visible():
                    return
                gid = self.get_gid()
                renderer.open_group("region", gid=gid)
                try:
                    self.set_gid(None)
                    super().draw(renderer)
                    self._draw_lines(renderer)
                finally:
                    self.set_gid(gid)
                    renderer.close_group("region")

            def _draw_lines(self, renderer):
                edges = self.get_edgecolor()
                color = interior.get("color", edges[0] if len(edges) else "none")
                width = (
                    interior["linewidth"] / render_scale
                    if "linewidth" in interior
                    else self.get_linewidths()[0]
                )
                if not width or not to_rgba(color)[3]:
                    return
                vertices = self.get_paths()[0].vertices
                transform = self.get_transform()
                gc = renderer.new_gc()
                try:
                    self._set_gc_clip(gc)
                    gc.set_linewidth(width)
                    opacity = interior.get("alpha", self.get_alpha())
                    gc.set_foreground(to_rgba(color, opacity), isRGBA=True)
                    gc.set_capstyle("butt")
                    gc.set_joinstyle("round")
                    if pattern := interior.get("dashes"):
                        gc.set_dashes(0, [length * width for length in pattern])
                    for indices in interior["paths"]:
                        # Closing or simplifying an open retraced line changes its dashes.
                        path = Path(transform.transform_non_affine(vertices[indices]))
                        path.should_simplify = False
                        renderer.draw_path(gc, path, transform.get_affine())
                finally:
                    gc.restore()

        cls = RuledPolygon
    elif shape == "polygon_exterior":

        class ExteriorRegion(Regions):
            def draw(self, renderer):
                if not self.get_visible():
                    return
                # Make the viewport the outer ring. Its stroke lies outside the
                # clip rectangle, leaving the editable pen on the data boundary.
                margin = renderer.points_to_pixels(max(self.get_linewidths())) + 2
                frame = ax.bbox.padded(margin)
                x0, y0, x1, y1 = frame.transformed(ax.transData.inverted()).extents
                outer = [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]
                ring = self.get_paths()[0]
                # Opposite winding cuts the worksheet polygon out of the fill.
                verts = ring.vertices
                area = sum((x - u) * (v + y) for (x, y), (u, v) in zip(verts[:-1], verts[1:]))
                if (area >= 0) == ((x1 - x0) * (y1 - y0) >= 0):
                    outer.reverse()
                viewport = Path(
                    outer, [Path.MOVETO, Path.LINETO, Path.LINETO, Path.LINETO, Path.CLOSEPOLY]
                )
                original = self._paths
                try:
                    self._paths = [Path.make_compound_path(viewport, ring)]
                    super().draw(renderer)
                finally:
                    self._paths = original

        cls = ExteriorRegion
    elif series.get("quartile_box", {}).get("part") == "summary":
        from matplotlib.lines import Line2D
        from matplotlib.transforms import Bbox

        from .chartconnections import apply_dash_stroke

        spec = series["quartile_box"]
        (centre,) = columns[series["x"]]
        values = columns[series["y"]]
        horizontal = spec.get("orientation") == "horizontal"
        # A pen with specified dash lengths also needs its source traversal:
        # the leading wing is the same physical end after scale reversal.
        reverse_slots = reverse_values = False
        if "dash_stroke" in series:
            reverse_slots, reverse_values = ax.xaxis_inverted(), ax.yaxis_inverted()
            if horizontal:
                reverse_slots, reverse_values = reverse_values, reverse_slots
        sign = -1 if reverse_slots else 1
        low, first, middle, last, high = values[::-1] if reverse_values else values
        if reverse_slots or reverse_values:
            # Preserve all original vertices, even when several hinges coincide.
            a, b, c, d = shapes[0][:-1]
            if reverse_slots:
                a, b, c, d = d, c, b, a
            if reverse_values:
                a, b, c, d = b, a, d, c
            shapes = [[a, b, c, d, a]]

        class SummaryBox(Regions):
            """Draw and hit-test all the supplied measurements as one selectable box."""

            def _pieces(self):
                width = self.get_linewidths()[0]
                colors = self.get_edgecolor()
                ink = colors[0] if len(colors) else "none"

                def line(x, y, weight=1, color=ink, **options):
                    if spec.get("orientation") == "horizontal":
                        x, y = y, x
                    stroke = series.get("dash_stroke") if "linestyle" not in options else None
                    artist = Line2D(
                        x,
                        y,
                        color=color,
                        linewidth=width * weight,
                        linestyle=options.pop("linestyle", self._us_linestyles[0]),
                        solid_capstyle="butt",
                        dash_capstyle="butt",
                        **options,
                    )
                    artist.set_figure(self.get_figure())
                    artist.set_transform(self.get_transform())
                    artist.set_clip_on(self.get_clip_on())
                    artist.set_clip_box(self.get_clip_box())
                    artist.set_clip_path(self.get_clip_path())
                    if stroke:
                        apply_dash_stroke(artist, stroke, style_name=self._style_name)
                    return artist

                if dots := spec.get("outliers"):
                    values = columns[dots["column"]]
                    profile = dots.get("marker")
                    points = line(
                        [centre] * len(values),
                        values,
                        color=dots.get("color", ink),
                        alpha=dots.get("alpha"),
                        marker=profile["shape"] if profile else "o",
                        linestyle="none",
                        markersize=dots["markersize"] / render_scale,
                        markeredgewidth=dots["markeredgewidth"] / render_scale,
                    )
                    if profile:
                        _shape_outliers(points, profile)
                    yield points
                if cap := spec.get("cap_width"):
                    cap *= sign
                    for end in (high, low):
                        yield line([centre - cap / 2, centre + cap / 2], [end, end])
                yield line([centre, centre], [last, high])
                yield line([centre, centre], [first, low])
                half = sign * spec["width"] / 2
                yield line(
                    [centre - half, centre + half],
                    [middle, middle],
                    spec.get("median_width_ratio", 2),
                )

            def _style_name(self):
                # Preserve the named, editable pen. The median's width scales its own dashes.
                return collection_linestyle(self)

            def get_datalim(self, transData):
                bounds = super().get_datalim(transData)
                transform = self.get_transform() - transData
                for piece in self._pieces():
                    bounds.update_from_data_xy(
                        transform.transform(piece.get_xydata()), ignore=False
                    )
                return bounds

            def get_window_extent(self, renderer=None):
                transform = self.get_transform()
                body = transform.transform_bbox(super().get_datalim(transform))
                return Bbox.union([body, *(p.get_window_extent(renderer) for p in self._pieces())])

            def contains(self, mouseevent):
                hit, detail = super().contains(mouseevent)
                if hit or not self.get_visible():
                    return hit, detail
                if any(p.contains(mouseevent)[0] for p in self._pieces()):
                    return True, {"ind": [0]}
                return False, detail

            def draw(self, renderer):
                if not self.get_visible():
                    return
                *under, median = self._pieces()
                gid = self.get_gid()
                renderer.open_group("box", gid=gid)
                try:
                    for piece in under:
                        piece.draw(renderer)
                    self.set_gid(None)
                    super().draw(renderer)
                    median.draw(renderer)
                finally:
                    self.set_gid(gid)
                    renderer.close_group("box")

        cls = SummaryBox

    collection = cls(
        [],
        facecolor=None if "face_tint" in style else style.get("facecolor", "#FFFFFF"),
        edgecolor=style.get("edgecolor", "#000000"),
        linewidth=style.get("linewidth", 1) / render_scale,
        alpha=style.get("alpha"),
        label=style.get("label"),
        linestyle=style.get("linestyle", "-"),
    )
    if series.get("quartile_box", {}).get("part") == "summary":
        collection.set_joinstyle("miter")
        collection.summary_box = series["quartile_box"]
        collection.summary_pen = series.get("dash_stroke")
        if stroke := series.get("dash_stroke"):
            apply_dash_stroke(collection, stroke, style_name=collection._style_name)
    collection.region_shape = shape
    if shape == "panel_span":
        collection.set_joinstyle("miter")
    # The split violin closes with the same pen along its straight centre edge.
    segment = Path.CURVE4 if shape == "ellipse" else Path.LINETO
    codes = [[Path.MOVETO, *([segment] * (len(ring) - 2)), Path.CLOSEPOLY] for ring in shapes]
    if shape == "polygon" and series.get("missing_rows") == "break":
        # Use one compound path. Equal winding fills an overlap once even
        # when one ring was sampled in the opposite direction. Every ring
        # still starts with MOVETO and has its own closing stroke.
        for ring in shapes:
            if sum((x - u) * (v + y) for (x, y), (u, v) in zip(ring, ring[1:])) < 0:
                ring.reverse()
        shapes = [[point for ring in shapes for point in ring]]
        codes = [[code for ring in codes for code in ring]]
    collection.set_verts_and_codes(shapes, codes)
    ax.add_collection(collection, autolim=shape not in ("polygon_exterior", "panel_span"))
    return collection


def region_sample(sources, fallback, render_scale):
    """Each channel follows its sources independently, or returns to the original key."""
    from matplotlib.colors import to_rgba

    def shared(name, values):
        first, *rest = values
        return first if all(other == first for other in rest) else fallback[name]

    def colors(artist):
        faces, edges = artist.get_facecolor(), artist.get_edgecolor()
        return (
            tuple(faces[0][:3]) if len(faces) else "none",
            float(faces[0][3]) if len(faces) else 0,
            tuple(edges[0]) if len(edges) else "none",
        )

    fills, opacities, edges = zip(*(colors(s) for s in sources))
    color = shared("facecolor", fills)
    opacity = shared("fill_opacity", opacities)
    return dict(
        facecolor=to_rgba(color, opacity),
        edgecolor=shared("edgecolor", edges),
        linewidth=shared("linewidth", (s.get_linewidths()[0] * render_scale for s in sources))
        / render_scale,
        linestyle=shared("linestyle", (collection_linestyle(s) for s in sources)),
    )


def distribution_key(sources, fallback, direction, render_scale, visible, bounds):
    """Draw the measured box key or polygon key inside one resizable legend cell."""
    from matplotlib.patches import Rectangle
    from matplotlib.path import Path

    box = getattr(sources[0], "summary_box", None)
    pen = getattr(sources[0], "summary_pen", None)
    horizontal = box and (direction or box.get("orientation")) == "horizontal"

    class DistributionKey(Rectangle):
        _tavotto_swatch = True

        def draw(self, renderer):
            if not self.get_visible():
                return
            style = region_sample(sources, fallback, render_scale)
            if not any(visible(s) for s in sources):
                style.update(facecolor="none", edgecolor="none")
            self.set(**style)
            width = self.get_linewidth()
            face = self.get_facecolor()
            edge = self.get_edgecolor()
            transform = self.get_transform()
            renderer.open_group("sample", gid=self.get_gid())
            gc = renderer.new_gc()
            try:
                self._set_gc_clip(gc)
                gc.set_foreground(edge, isRGBA=True)
                gc.set_linewidth(width if edge[3] else 0)
                gc.set_joinstyle("miter")
                gc.set_capstyle("butt")
                pattern = pen and pen["patterns"].get(style["linestyle"])
                if width and pattern:
                    gc.set_capstyle(pen["capstyle"])
                    gc.set_dashes(0, [d * width for d in pattern])
                elif width and self._dash_pattern[1]:
                    gc.set_dashes(*self._dash_pattern)

                def line(a, b):
                    if width and edge[3]:
                        path = Path([a[::-1], b[::-1]] if horizontal else [a, b])
                        renderer.draw_path(gc, path, transform)

                if box:
                    line((0.5, 0.1), (0.5, 0.25))
                    line((0.5, 0.75), (0.5, 0.9))
                    x, y = (0.25, 0.125) if horizontal else (0.125, 0.25)
                else:
                    inset = width * 48 / 72.27
                    x = inset / self.get_width()
                    y = inset / self.get_height()
                # The SVG rectangle's first dash runs right from its upper left.
                path = Path(
                    [(x, 1 - y), (1 - x, 1 - y), (1 - x, y), (x, y), (x, 1 - y)], closed=True
                )
                # Mark the rectangle within this cell. The whiskers precede it.
                gid = self.get_gid()
                renderer.open_group("body", gid=gid + ".body" if gid else None)
                try:
                    renderer.draw_path(gc, path, transform, face if face[3] else None)
                finally:
                    renderer.close_group("body")
                if box:
                    line((0.125, 0.5), (0.875, 0.5))
                    cap = 0.375 * box.get("cap_width", 0) / box["width"]
                    for level in (0.1, 0.9):
                        line((0.5 + cap, level), (0.5 - cap, level))
            finally:
                gc.restore()
                renderer.close_group("sample")

    left, bottom, width, height = bounds
    return DistributionKey(
        (left, bottom), width, height, **region_sample(sources, fallback, render_scale)
    )


def edged_key_handler(color):
    """色块照系列画；系列本身不描边时补上工程给图例的框色。"""
    from matplotlib.legend_handler import HandlerPatch, update_from_first_child

    def update(key, source):
        if hasattr(source, "patches"):
            update_from_first_child(key, source)
        else:
            key.update_from(source)
        if not key.get_edgecolor()[3]:
            key.set_edgecolor(color)

    return HandlerPatch(update_func=update)


def _shape_outliers(line, profile):
    """Keep an offset or elongated mark inside the box's click and selection bounds."""
    from matplotlib.transforms import Bbox

    from .chartconnections import apply_marker_geometry

    apply_marker_geometry(line, [profile], keep_pen=True)
    symbol = line._marker
    shape = symbol.get_path().transformed(symbol.get_transform())
    ink = shape.get_extents().get_points()
    contains = line.contains

    def centres():
        return line.get_transform().transform(line.get_xydata())

    def bounds(renderer=None):
        renderer = renderer or line.get_figure()._get_renderer()
        extent = Bbox.null()
        extent.update_from_data_xy(centres())
        scale = renderer.points_to_pixels(line.get_markersize())
        stroke = renderer.points_to_pixels(line.get_markeredgewidth())
        return Bbox(extent.get_points() + ink * scale).padded(stroke / 2)

    def hit(event):
        found, detail = contains(event)
        if found:
            return found, detail
        renderer = line.get_figure()._get_renderer()
        scale = renderer.points_to_pixels(line.get_markersize())
        indices = shape.contains_points(((event.x, event.y) - centres()) / scale).nonzero()[0]
        return bool(len(indices)), {"ind": indices}

    line.get_window_extent = bounds
    line.contains = hit


def box_legend_handler(part):
    from matplotlib.legend_handler import HandlerBase
    from matplotlib.lines import Line2D
    from matplotlib.patches import Rectangle

    class BoxHandler(HandlerBase):
        def create_artists(
            self, legend, source, xdescent, ydescent, width, height, fontsize, trans
        ):
            mid = width / 2 - xdescent
            half = width / 6
            bottom = height / 2 - ydescent - fontsize / 2
            top = bottom + fontsize
            if part == "body":
                return [
                    Rectangle(
                        (-xdescent, bottom),
                        width,
                        fontsize,
                        facecolor=source.get_facecolor()[0],
                        edgecolor=source.get_edgecolor()[0],
                        linewidth=source.get_linewidth()[0],
                        transform=trans,
                    )
                ]
            if part == "median":
                sample = Line2D([mid - width / 3, mid + width / 3], [(top + bottom) / 2] * 2)
            else:
                nan = math.nan
                sample = Line2D(
                    [mid - half, mid + half, nan, mid, mid, nan, mid - half, mid + half],
                    [bottom, bottom, nan, bottom, top, nan, top, top],
                )
            self.update_prop(sample, source, legend)
            sample.set_transform(trans)
            return [sample]

    return BoxHandler()


def legend_handler(center):
    from matplotlib.legend_handler import HandlerBase
    from matplotlib.lines import Line2D
    from matplotlib.patches import Circle, Rectangle

    class RegionHandler(HandlerBase):
        def create_artists(
            self, legend, source, xdescent, ydescent, width, height, fontsize, trans
        ):
            x, y = width / 2 - xdescent, height / 2 - ydescent
            faces, edges = source.get_facecolor(), source.get_edgecolor()
            properties = dict(
                facecolor=faces[0][:3] if len(faces) and faces[0][3] else "none",
                edgecolor=edges[0] if len(edges) else "none",
                linewidth=source.get_linewidth()[0],
                transform=trans,
            )
            if source.region_shape == "radar_polygon":
                # Rectangle scales dash lengths by its own pen width. The public
                # collection getter has already applied that scale once.
                properties.update(facecolor=faces[0], linestyle=source._us_linestyles[0])
                swatch = Rectangle((-xdescent, -ydescent), width, height, **properties)
            elif source.region_shape == "ellipse":
                swatch = Circle((x, y), height / 2, **properties)
            else:
                side = height / math.sqrt(2)
                swatch = Rectangle((x - side / 2, y - side / 2), side, side, **properties)
            if center is None or not center.get_visible():
                return [swatch]
            marker = Line2D(
                [x],
                [y],
                linestyle="none",
                marker=center.get_marker(),
                markersize=center.get_markersize(),
                markerfacecolor=center.get_markerfacecolor(),
                markeredgecolor=center.get_markeredgecolor(),
                markeredgewidth=center.get_markeredgewidth(),
                alpha=center.get_alpha(),
                transform=trans,
            )
            return [swatch, marker]

    return RegionHandler()


@dataclass
class RangeView:
    selector: object
    original: tuple
    detail: object
    caption: object
    unix_day: int | None
    resize_label: object
    resize_text: str | None


def bind_views(views, spans, configs, axes, ownership):
    bound = []
    for view in views:
        parent, idx, target = view["overview"], view["span"], view["detail"]
        span = configs[parent]["x_spans"][idx]
        label = view.get("resize_label")
        caption = view.get("date_caption")
        bound.append(
            RangeView(
                spans[parent][idx],
                (span["left"], span["right"]),
                axes[target],
                ownership["text:" + caption] if caption else None,
                configs[target]["calendar_ticks"]["x"]["unix_day"] if caption else None,
                ownership["text:" + label["id"]] if label else None,
                label["text"] if label else None,
            )
        )
    return bound


def constrain_range_heights(views, edits, state):
    """A horizontal selector follows the complete height of its current axes."""
    by_gid = {v.selector.get_gid(): v.selector.axes for v in views}
    corrected = []
    for edit in edits:
        gid, prop = edit["gid"], edit["prop"]
        if (
            gid not in by_gid
            or prop not in ("pos_frac", "size_frac")
            or (gid, prop) not in state.applied
        ):
            continue
        frame = by_gid[gid].get_position()
        vertical = 1 - frame.y0 if prop == "pos_frac" else frame.height
        current = state.applied[gid, prop]
        if current == edit["value"] and not math.isclose(
            current[1], vertical, rel_tol=0, abs_tol=1e-12
        ):
            corrected.append(with_patch_value(edit, [current[0], vertical]))
    return corrected


def translated_range_edits(link, axes, edits):
    """Translate an explicit limit edit, keeping the saved endpoints until one is edited."""
    parent, child = (axes[link[k]].get_gid() for k in ("parent", "child"))
    prop = link["dimension"] + "lim"
    for edit in reversed(edits):
        if edit["gid"] in (parent, child) and edit["prop"] == prop:
            bounds = edit["value"]
            if (
                not isinstance(bounds, (list, tuple))
                or len(bounds) != 2
                or not all(type(v) in (float, int) and math.isfinite(v) for v in bounds)
            ):
                return []
            target, delta = (
                (child, link["offset"]) if edit["gid"] == parent else (parent, -link["offset"])
            )
            values = [v + delta for v in bounds]
            if not all(map(math.isfinite, values)) or values[0] == values[1]:
                raise ValueError("Translated axis limits exceed the numeric range")
            return [make_patch(target, prop, values)]
    return []


def shared_x_edits(groups, edits):
    """Replay the last horizontal scale edit on every panel sharing that range."""
    updates = []
    for group in groups:
        gids = [axis.get_gid() for axis in group]
        latest = {}
        for edit in edits:
            if edit["gid"] in gids and edit["prop"] in ("xlim", "invert_x", "xscale"):
                latest[edit["prop"]] = edit
        for edit in latest.values():
            updates.extend({**edit, "gid": gid} for gid in gids if gid != edit["gid"])
    return updates


def follow_range_views(views, state):
    """Propagate a moved rectangle using its actual transform after ordinary shape edits."""
    from .chartcalendar import calendar_day

    updates = []
    for view in views:
        patch, original, detail = view.selector, view.original, view.detail
        gid = patch.get_gid()
        if not any((gid, prop) in state.applied for prop in ("pos_frac", "size_frac")):
            continue
        parent = patch.axes
        box = patch.get_path().get_extents(patch.get_transform())
        left, right = box.transformed(parent.transAxes.inverted()).intervalx
        if all(
            math.isclose(a, b, rel_tol=0, abs_tol=1e-12)
            for a, b in zip((left, right), original, strict=True)
        ):
            continue
        # An explicit edit of a dependent object's own property wins in this revision.
        owner = detail.get_gid()
        if (owner, "xlim") not in state.applied:
            lo, hi = sorted(
                float(v) for v in box.transformed(parent.transData.inverted()).intervalx
            )
            if not math.isfinite(lo) or not math.isfinite(hi) or lo >= hi:
                raise ValueError("Invalid detail view limits")
            limits = (hi, lo) if detail.xaxis_inverted() else (lo, hi)
            detail.set_xlim(*limits)
            updates.append(make_patch(owner, "xlim", [lo, hi]))
        if (
            view.resize_label is not None
            and (view.resize_label.get_gid(), "text") not in state.applied
            and not math.isclose(right - left, original[1] - original[0], rel_tol=0, abs_tol=1e-12)
        ):
            view.resize_label.set_text(view.resize_text)
            updates.append(make_patch(view.resize_label.get_gid(), "text", view.resize_text))
        caption = view.caption
        if caption is not None and (caption.get_gid(), "text") not in state.applied:
            dates = [calendar_day(v, view.unix_day) for v in detail.get_xlim()]
            if any(day is None for day in dates):
                raise ValueError("Date range is outside the supported Gregorian calendar")
            text = " - ".join(f"{d.month:02d}/{d.day:02d}/{d.year:04d}" for d in dates)
            caption.set_text(text)
            updates.append(make_patch(caption.get_gid(), "text", text))
    return updates
