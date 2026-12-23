"""Data-space regions and prediction ellipses derived from worksheet observations."""

import math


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


def paths(series, columns, *, source=None):
    if series.get("region", {}).get("shape") == "prediction_ellipses":
        for _, ring in prediction_paths(series, columns, source):
            yield ring
        return
    spec = series["region"]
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


def add(ax, series, columns, render_scale):
    from matplotlib.collections import PolyCollection
    from matplotlib.colors import to_rgba, to_rgba_array
    from matplotlib.path import Path

    shape = series.get("region", {}).get("shape", "rectangle")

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
    shapes = list(paths(series, columns))
    if shape == "polygon_exterior":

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
    else:
        cls = Regions

    collection = cls(
        [],
        facecolor=None if "face_tint" in style else style.get("facecolor", "#FFFFFF"),
        edgecolor=style.get("edgecolor", "#000000"),
        linewidth=style.get("linewidth", 1) / render_scale,
        alpha=style.get("alpha"),
        label=style.get("label"),
        linestyle=style.get("linestyle", "-"),
    )
    collection.region_shape = shape
    segment = Path.CURVE4 if shape == "ellipse" else Path.LINETO
    codes = [[Path.MOVETO, *([segment] * (len(ring) - 2)), Path.CLOSEPOLY] for ring in shapes]
    collection.set_verts_and_codes(shapes, codes)
    ax.add_collection(collection, autolim=shape != "polygon_exterior")
    return collection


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
            if source.region_shape == "ellipse":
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
