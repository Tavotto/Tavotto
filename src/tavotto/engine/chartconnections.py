"""Stroke interpolation for worksheet-backed lines. Markers stay on their source rows."""

import numpy as np
from matplotlib.path import Path
from matplotlib.transforms import IdentityTransform, Transform

STEP_STYLES = {
    "step_after": "steps-post",
    "step_before": "steps-pre",
    "step_middle": "steps-mid",
}


class _StrokeTransform(Transform):
    """Change the stroke while markers, picking and dragging keep the data coordinates."""

    input_dims = output_dims = 2

    def __init__(self, stroke):
        super().__init__()
        self._stroke = stroke

    def transform_non_affine(self, xy):
        return xy

    def inverted(self):
        return IdentityTransform()

    def transform_path_non_affine(self, path):
        return self._stroke(path)


def _akima_tangents(x, y):
    """Worksheet Akima tangents with the three-point endpoint convention."""

    steps = np.diff(x)
    slopes = np.diff(y) / steps
    tangents = np.empty_like(y, dtype=float)
    tangents[1] = (y[2] - y[0]) / (x[2] - x[0])
    tangents[-2] = (y[-1] - y[-3]) / (x[-1] - x[-3])
    tangents[0] = 2 * slopes[0] - tangents[1]
    tangents[-1] = 2 * slopes[-1] - tangents[-2]
    left = np.abs(slopes[3:] - slopes[2:-1])
    right = np.abs(slopes[1:-2] - slopes[:-3])
    weight = left + right
    tangents[2:-2] = np.divide(
        left * slopes[1:-2] + right * slopes[2:-1],
        weight,
        out=(slopes[1:-2] + slopes[2:-1]) / 2,
        where=weight > 0,
    )
    return tangents


def akima(ax):
    """Sample in data space before projecting. Markers and hits stay at the source rows."""

    from . import chartmodel, chartprofile

    def interpolate(path):
        x, y = path.vertices.T
        if len(x) < 3:
            return path
        dx, dy = np.diff(x), np.diff(y)
        tangent = _akima_tangents(x, y)
        # In local t=[0,1] the cubic is y0 + c*t + b*t² + a*t³.
        c = tangent[:-1] * dx
        a = c + tangent[1:] * dx - 2 * dy
        b = dy - c - a
        # Linear interpolation error is bounded by max |y''|/(8*N²).
        # Resolve to a tenth of a page pixel before the camera transform.
        curvature = np.maximum(np.abs(2 * b), np.abs(6 * a + 2 * b))
        scale = ax.bbox.height / abs(np.diff(ax.get_ylim())[0])
        if not np.all(np.isfinite(curvature)):
            raise chartmodel.ChartModelError(
                "chart_data_invalid", "Akima coordinates exceed the numeric range"
            )
        count = np.clip(np.ceil(np.sqrt(curvature * scale / 0.8)), 1, 64).astype(int)
        if count.sum() + 1 > chartprofile.MAX_JSON_NODES:
            raise chartmodel.ChartModelError(
                "svg_resource_limit", "Interpolated curve exceeds the point budget"
            )
        rows = np.repeat(np.arange(len(dx)), count)
        starts = np.repeat(np.cumsum(count) - count, count)
        t = (np.arange(len(rows)) - starts) / count[rows]
        points = np.column_stack(
            (x[rows] + t * dx[rows], y[rows] + t * (c[rows] + t * (b[rows] + t * a[rows])))
        )
        return Path(np.vstack((points, path.vertices[-1])))

    return _StrokeTransform(interpolate)


def profile_coordinates(host, positions, owners):
    """Convert each measurement to the host's data space using its own live ordinate."""

    class ProfileCoordinates(Transform):
        input_dims = output_dims = 2

        def __init__(self, inverse=False):
            super().__init__()
            self.inverse = inverse
            self.set_children(
                host.transData, *(owner.transData for owner in owners if owner is not host)
            )

        def transform_non_affine(self, xy):
            result = xy.astype(float, copy=True)
            for position, owner in zip(positions, owners, strict=True):
                if owner is host:
                    continue
                selected = xy[:, 0] == position
                source, dest = (host, owner) if self.inverse else (owner, host)
                page = source.transData.transform(xy[selected])
                result[selected, 1] = dest.transData.inverted().transform(page)[:, 1]
            return result

        def inverted(self):
            return ProfileCoordinates(not self.inverse)

    return ProfileCoordinates()


def _cubic_path(knots, left, right):
    vertices = np.empty((1 + 3 * len(left), 2))
    vertices[0] = knots[0]
    vertices[1::3], vertices[2::3], vertices[3::3] = left, right, knots[1:]
    codes = np.full(len(vertices), Path.CURVE4, dtype=Path.code_type)
    codes[0] = Path.MOVETO
    return Path(vertices, codes)


def _bspline(points, bounds):
    rows = np.flatnonzero(np.isfinite(points).all(axis=1))
    points = points[rows]
    # For long monotone runs the native spline uses one neighbour on either
    # side of the live x range. Trimming the finished stroke changes its ends.
    if len(points) > 50:
        x = points[:, 0]
        dx = np.diff(x)
        if np.all(dx >= 0) or np.all(dx <= 0):
            lo, hi = sorted(bounds)
            visible = np.flatnonzero((x >= lo - 1e-8) & (x <= hi + 1e-8))
            if len(visible):
                keep = slice(max(0, visible[0] - 1), visible[-1] + 2)
                points, rows = points[keep], rows[keep]

    # Repeat the endpoints so the stroke starts and ends at its observations.
    # The interior observations control the curve but do not lie on it.
    if len(points) < 2:
        return Path(points)
    padded = np.vstack((points[:1], points, points[-1:]))
    knots = padded.copy()
    knots[1:-1] += np.diff(padded, n=2, axis=0) / 6
    arm = np.diff(padded, axis=0) / 3
    path = _cubic_path(knots, padded[:-1] + arm, padded[1:] - arm)
    # Missing rows lift the native pen for one of 30 intervals on the
    # preceding span. Keep the same control polygon on both sides of a gap.
    gaps = np.flatnonzero(np.diff(rows) > 1)
    if not len(gaps):
        return path
    start = 3 * np.unique(np.maximum(1, gaps))
    # Right-hand de Casteljau split at 1/30, without sampling the full curve.
    v = path.vertices
    controls = v[start[:, None] + np.arange(4)]
    for i in range(3):
        controls[:, : 3 - i] += np.diff(controls[:, : 4 - i], axis=1) / 30
    v[start + 1], v[start + 2] = controls[:, 1], controls[:, 2]
    # The first control on its own has no stroke.
    skip = 4 if start[0] == 3 else 0
    return Path(
        np.insert(v, start + 1, controls[:, 0], axis=0)[skip:],
        np.insert(path.codes, start + 1, Path.MOVETO)[skip:],
    )


def smooth(connection, ax):
    """Construct cubic strokes after projection without resampling the worksheet."""

    def curve(path):
        points = path.vertices
        if connection == "bspline":
            return _bspline(points, ax.bbox.intervalx)
        if len(points) < 3:
            return path
        # Work in page coordinates. The maximum control arm is half the
        # length of the stroke segment, including after an axis range edit.
        chords = np.diff(points, axis=0)
        prev = np.vstack([chords[:1], chords[:-1]])
        following = np.vstack([chords[1:], chords[-1:]])
        # Repeated observations terminate the tangent on either side.
        prev = np.where(np.any(prev, axis=1)[:, None], prev, chords)
        following = np.where(np.any(following, axis=1)[:, None], following, chords)
        left, right = (prev + chords) / 6, (chords + following) / 6
        limit = np.hypot(*chords.T) / 2

        def shorten(arm):
            length = np.hypot(*arm.T)
            return np.minimum(
                1, np.divide(limit, length, out=np.ones_like(limit), where=length > 0)
            )

        a, b = shorten(left), shorten(right)
        # When a single arm reaches the limit, use its tension at both
        # ends. Independently limited arms each end on the half-chord circle.
        common = np.minimum(a, b)
        left *= np.where(a < 1, a, common)[:, None]
        right *= np.where(b < 1, b, common)[:, None]
        return _cubic_path(points, points[:-1] + left, points[1:] - right)

    return _StrokeTransform(curve)


def delaunay():
    """Connect the XY observations in data coordinates; markers keep their original rows."""
    from matplotlib.tri import Triangulation

    def edges_for_path(path):
        points = path.vertices
        if len(points) < 3:
            return Path(np.empty((0, 2)))
        try:
            edges = Triangulation(*points.T).edges
        except (ValueError, RuntimeError):
            # Duplicate or collinear observations have no triangular faces.
            # Keep every observation in the marker path, even in this case.
            unique = np.unique(points, axis=0)
            if len(unique) < 3 or np.linalg.matrix_rank(unique - unique[0]) < 2:
                return Path(np.empty((0, 2)))
            raise
        vertices = points[edges].reshape(-1, 2)
        codes = np.tile([Path.MOVETO, Path.LINETO], len(edges))
        strokes = Path(vertices, codes)
        strokes.should_simplify = False
        return strokes

    return _StrokeTransform(edges_for_path)


def gap_strokes(bars):
    """Trace the open gap between neighbouring end levels, using their current widths."""

    def connect(path):
        if len(path.vertices) < 2:
            return path
        points = []
        for left, right in zip(bars, bars[1:]):
            points.extend(
                (
                    (left.get_x() + left.get_width(), left.get_y() + left.get_height()),
                    (right.get_x(), right.get_y() + right.get_height()),
                )
            )
        return Path(points, [Path.MOVETO, Path.LINETO] * (len(points) // 2))

    return _StrokeTransform(connect)


def event_strokes(axis, length=None, *, baseline=None, endpoints=None):
    """Draw one independent data-space stroke per observation, retaining its source XY."""

    def segments(path):
        vertices = np.repeat(path.vertices, 2, axis=0)
        dimension = 0 if axis == "x" else 1
        if endpoints is not None:
            vertices[1::2, dimension] = endpoints
        elif baseline is None:
            vertices[::2, dimension] -= length / 2
            vertices[1::2, dimension] += length / 2
        else:
            vertices[1::2, dimension] = baseline
        codes = np.tile(np.array([Path.MOVETO, Path.LINETO], dtype=Path.code_type), len(path))
        strokes = Path(vertices, codes)
        strokes.should_simplify = False
        return strokes

    return _StrokeTransform(segments)


def draw_endpoint_heads(
    line, axis, width, length, *, at_start=False, filled_head=None, scale_above=None
):
    """Draw a physical-size triangle at each endpoint, optionally using the shaft pen."""

    if filled_head is not None:
        line.set_solid_capstyle("round")
        line.set_solid_joinstyle("round")
    draw_line = line.draw
    projected = at_start or axis is None

    def head_paths(points, renderer):
        tip = points[:, 0 if at_start else 1]
        delta = tip - points[:, 1 if at_start else 0]
        if projected:
            distance = np.hypot(delta[:, 0], delta[:, 1])
            unit = np.divide(
                delta, distance[:, None], out=np.zeros_like(delta), where=distance[:, None] != 0
            )
            normal = np.column_stack((-unit[:, 1], unit[:, 0]))
        else:
            dim = 0 if axis == "x" else 1
            unit = np.zeros_like(tip)
            unit[:, dim] = np.where(delta[:, dim] < 0, -1, 1)
            normal = np.zeros_like(tip)
            normal[:, 1 - dim] = 1
        # Read the current pen for both drawing and hit testing after an edit.
        scale = 1 if scale_above is None else max(1, line.get_linewidth() / scale_above)
        back = tip - unit * renderer.points_to_pixels(length * scale)
        side = normal * (renderer.points_to_pixels(width * scale) / 2)
        return Path.make_compound_path_from_polys(np.stack((tip, back + side, back - side), axis=1))

    if projected:
        # A single worksheet row has zero point extent. Hit testing needs the
        # actual projected shaft and head, just as for any other line artist.
        def extent(renderer=None):
            from matplotlib.transforms import Bbox

            # Chart figures carry no Agg canvas, so ask the figure, not its canvas.
            renderer = renderer or line.get_figure()._get_renderer()  # noqa: SLF001
            path = line.get_transform().transform_path(line.get_path())
            heads = head_paths(path.vertices.reshape(-1, 2, 2), renderer)
            return Bbox.union([path.get_extents(), heads.get_extents()]).padded(
                renderer.points_to_pixels(line.get_linewidth()) / 2
            )

        line.get_window_extent = extent

    class ArrowRenderer:
        def __init__(self, renderer):
            self.renderer = renderer

        def __getattr__(self, name):
            return getattr(self.renderer, name)

        def draw_path(self, gc, path, transform, rgbFace=None):
            points = transform.transform(path.vertices).reshape(-1, 2, 2)
            if projected:
                points = points[np.any(points[:, 0] != points[:, 1], axis=1)]
                if not len(points):
                    return
                codes = np.tile([Path.MOVETO, Path.LINETO], len(points))
                self.renderer.draw_path(
                    gc, Path(points.reshape(-1, 2), codes), IdentityTransform(), rgbFace
                )
            else:
                self.renderer.draw_path(gc, path, transform, rgbFace)
            if not (width or length):
                return
            heads = head_paths(points, self.renderer)
            pen = self.renderer.new_gc()
            try:
                pen.copy_properties(gc)
                if filled_head is None:
                    pen.set_linewidth(0)
                elif gc.get_dashes()[1]:
                    # A patterned shaft still ends in a solid triangle.
                    pen.set_dashes(0, None)
                    pen.set_joinstyle("round")
                fill = None if filled_head is False else gc.get_rgb()
                self.renderer.draw_path(pen, heads, IdentityTransform(), fill)
            finally:
                pen.restore()

    def draw(renderer):
        draw_line(ArrowRenderer(renderer))

    line.draw = draw


def _symbol_path(spec, *, outline=True):
    """Outline the component strokes so that marker size scales the whole glyph."""

    directions = {
        "+": [(1, 0), (0, 1)],
        "x": [(1, 1), (1, -1)],
        "asterisk": [(1, 0), (0, 1), (1, 1), (1, -1)],
        "_": [(1, 0)],
        "|": [(0, 1)],
    }
    shapes = []
    # A star with a measured stroke is drawn as eight rays.
    shape = spec["shape"]
    for dx, dy in directions["asterisk" if shape == "*" else shape]:
        # Width/height specify final ink bounds. Diagonal sidewalls project
        # half a pen width onto each normal before the glyph is normalized.
        arm = np.array([dx * spec["width"], dy * spec["height"]]) / 2
        if not outline:
            shapes.append(Path([-arm, arm]))
            continue
        perp = np.array([-arm[1], arm[0]]) * (spec["stroke_width"] / (2 * np.hypot(*arm)))
        corners = [-arm - perp, arm - perp, arm + perp, -arm + perp, -arm - perp]
        shapes.append(Path(corners, closed=True))
    return Path.make_compound_path(*shapes)


def _marked_interior(shape, interior):
    """Keep the outline, face and interior strokes on one resizable marker."""
    from matplotlib.markers import MarkerStyle

    outer = shape.get_path().transformed(shape.get_transform())
    radius = float(np.abs(outer.vertices).max())
    marks = (
        [Path([(-radius, y), (radius, -y)]) for y in (-radius, radius)]
        if interior == "cross"
        else [Path([(-0.016, 0), (0.016, 0)])]
    )
    # MarkerStyle normalizes a custom path to a half-unit radius.
    return MarkerStyle(Path.make_compound_path(outer, *marks)).scaled(2 * radius)


def _outlined(marker):
    """``outline`` 给的轮廓原样当记号：单位是记号大小，拐角尖、线端齐平。"""
    from matplotlib.markers import MarkerStyle

    half = np.array([marker["width"], marker["height"]]) / 2
    offset = np.array([marker.get("offset_x", 0), marker["offset_y"]])
    vertices, codes = [], []
    for points in marker["outline"]:
        closed = points[0] == points[-1]
        vertices += list(np.asarray(points, float) * half + offset)
        codes += [Path.MOVETO] + [Path.LINETO] * (len(points) - 2)
        codes.append(Path.CLOSEPOLY if closed else Path.LINETO)
    path = Path(np.asarray(vertices), codes)
    # MarkerStyle 把自定义路径归到半个单位半径，乘回原来的尺寸
    return MarkerStyle(path, capstyle="butt", joinstyle="miter").scaled(
        2 * float(np.abs(path.vertices).max())
    )


def set_group_shape(line, marker, *, native_stroke=False):
    from matplotlib.markers import MarkerStyle
    from matplotlib.transforms import Affine2D

    if "outline" in marker:
        line.set_marker(_outlined(marker))
        # 属性栏仍按记号名显示，再选这个名字时重新套上轮廓
        line._tavotto_marker_choice = (line.get_marker(), marker["shape"])
        return

    # "*" 只有不带内部样式的描边项是八线星号；带内部样式的是实心星的轮廓
    rays = marker["shape"] == "*" and "interior" not in marker
    custom = "stroke_width" in marker and (not native_stroke or rays)
    shape = MarkerStyle(
        _symbol_path(marker, outline=not native_stroke) if custom else marker["shape"],
        capstyle=marker.get("stroke_cap"),
        joinstyle=marker.get("stroke_join"),
    )
    if native_stroke and marker["shape"] in ("_", "|"):
        # A rotated horizontal path can have a tiny nonzero height. Stretching
        # that residue to the pen width would make every dash slant.
        length = marker["width" if marker["shape"] == "_" else "height"]
        line.set_marker(shape.scaled(length))
        return
    bounds = shape.get_path().get_extents(shape.get_transform())
    adjust = Affine2D().scale(marker["width"] / bounds.width, marker["height"] / bounds.height)
    shape = shape.transformed(adjust.translate(marker.get("offset_x", 0), marker["offset_y"]))
    decorated = marker.get("interior") in ("cross", "dot")
    if decorated:
        shape = _marked_interior(shape, marker["interior"])
    line.set_marker(shape)
    # A cross is two independent strokes, including where they intersect.
    if "stroke_cap" in marker and marker["shape"] in ("+", "x") and 0 < (line.get_alpha() or 1) < 1:
        separate_strokes(line)
    if custom or decorated:
        # The inspector needs both the actual path and the choice that regenerates it.
        line._tavotto_marker_choice = (line.get_marker(), marker["shape"])


def apply_marker_geometry(line, markers, *, column_top=False, keep_pen=False):
    shape = line.get_marker()
    marker = next((m for m in markers if m["shape"] == shape), None)
    if marker is None:
        return
    # Preserve symbolic names on column tops so error stems can resolve the
    # new extents. Open strokes take their pen from the final marker size.
    # With a separate outline pen, switching a circle to + or x must
    # draw the two strokes directly, without outlining a filled polygon.
    pen = column_top or (
        "stroke_width" in marker
        and (shape in ("_", "|", "*") or any("interior" in m for m in markers))
    )
    set_group_shape(line, marker, native_stroke=pen)
    if pen and not keep_pen:
        width = line.get_markersize() * marker.get("stroke_width", 0)
        line.set_markeredgewidth(max(width, marker.get("min_stroke", 0)))


def set_group_marker(line, marker, size):
    set_group_shape(line, marker)
    line.set_markersize(size)
    line.set_markeredgewidth(0)


def group_symbol(line, marker, size, gap):
    set_group_marker(line, marker, size)
    trim_marker_gaps(line, gap)


def trim_marker_gaps(line, gap):
    """Trim each joining chord in page units around its marker."""

    def trim(path):
        points = path.vertices
        chords = np.diff(points, axis=0)
        lengths = np.hypot(*chords.T)
        radius = gap * line.get_markersize() * line.figure.dpi / 72
        keep = lengths > 2 * radius
        ends = chords[keep] * (radius / lengths[keep])[:, None]
        trimmed = np.empty((2 * len(ends), 2))
        trimmed[::2] = points[:-1][keep] + ends
        trimmed[1::2] = points[1:][keep] - ends
        return Path(trimmed, np.tile([Path.MOVETO, Path.LINETO], len(ends)))

    line.set_transform(line.get_transform() + _StrokeTransform(trim))


def _sized(size, entry, scale):
    """示意记号按条目的上限或固定值改过的大小（``size`` 与返回值都是记号直径）。"""
    if "marker_size" in entry:
        return entry["marker_size"] / scale
    return min(size, entry["marker_size_max"] / scale)


def scatter_legend_handler(entry, scale):
    """散点示意的记号大小按条目给的来，不随数据点大小。"""
    from matplotlib.legend_handler import HandlerPathCollection

    class SizedPoints(HandlerPathCollection):
        def create_artists(self, legend, orig_handle, *args):
            result = super().create_artists(legend, orig_handle, *args)
            sizes = result[0].get_sizes()
            result[0].set_sizes([_sized(size**0.5, entry, scale) ** 2 for size in sizes])
            return result

    return SizedPoints()


def marker_legend_handler(gap, *, center_in_box=False, entry=None, scale=1):
    """Draw one symbol at the centre of two independent sample strokes."""
    from matplotlib.legend_handler import HandlerLine2D

    class MarkerSample(HandlerLine2D):
        def create_artists(
            self, legend, orig_handle, xdescent, ydescent, width, height, fontsize, trans
        ):
            result = super().create_artists(
                legend, orig_handle, xdescent, ydescent, width, height, fontsize, trans
            )
            sample = result[0]
            if entry:
                sample.set_markersize(_sized(sample.get_markersize(), entry, scale))
                if gap is False:  # 只改记号大小，线段照默认画法
                    return result
            left = -xdescent
            middle = left + width / 2
            right = left + width
            y = height / 2 - ydescent if center_in_box else sample.get_ydata()[0]
            if gap is None or (radius := sample.get_markersize() * gap) >= width / 2:
                sample.set_data([middle], [y])
                sample.set_markevery([0])
            else:
                nan = float("nan")
                sample.set_data(
                    [left, middle - radius, nan, middle, nan, middle + radius, right],
                    [y, y, nan, y, nan, y, y],
                )
                sample.set_markevery([3])
            return result

    return MarkerSample(numpoints=1)


def apply_grid_strokes(grids):
    from .chartternary import TernaryAxes

    for ax, stroke, unit in grids:
        # 三元图的第三分量在 zaxis 上；三维图的 zaxis 不按页面单位画，不取。
        third = (ax.zaxis,) if isinstance(ax, TernaryAxes) and hasattr(ax, "zaxis") else ()
        for axis in (ax.xaxis, ax.yaxis, *third):
            far = stroke.get("from_far_end")
            for tick in (*axis.get_major_ticks(), *axis.get_minor_ticks()):
                line = tick.gridline
                # A vertical native grid starts at the top of the page.
                if axis is ax.xaxis and ax.name != "polar":
                    line.set_ydata([0, 1] if far else [1, 0])
                elif far and axis is ax.yaxis:
                    line.set_xdata([1, 0])
                apply_dash_stroke(line, stroke, unit=unit)


def _page_dashes(pattern, cells, *, drawing):
    # Viewer truncates each run before accounting for its caps. Flat
    # drawing pens extend the ink, round curve pens trim it above eight units.
    half = (cells + 1) // 2
    trim = -half if drawing else half if cells > 8 else 0
    lengths = []
    for ink, gap in zip(pattern[::2], pattern[1::2], strict=True):
        dash = 1 if trim > 0 and ink < 1 else max(1, int(ink * cells) - trim)
        lengths.extend((dash, max(1, int(gap * cells) + trim)))
    lengths[-1] += 1
    return lengths


def apply_dash_stroke(artist, stroke, *, unit=None, curve=False, drawing=False):
    """Keep named, editable linestyles while drawing their supplied pen-relative dash lengths."""
    from itertools import accumulate, pairwise
    from math import floor

    from matplotlib.patheffects import Normal

    class DashStroke(Normal):
        def draw_path(self, renderer, gc, tpath, affine, rgbFace=None):
            if not gc.get_linewidth() and rgbFace is None:
                return
            pattern = stroke["patterns"].get(artist.get_linestyle())
            if not pattern or not gc.get_dashes()[1]:
                return renderer.draw_path(gc, tpath, affine, rgbFace)
            pen = renderer.new_gc()
            try:
                pen.copy_properties(gc)
                width = gc.get_linewidth()
                if unit:
                    # Segment ends lie on integer page coordinates. The
                    # next cycle starts one unit past the final gap endpoint.
                    # The round curve pen uses single-precision points and
                    # page resolution. A double here flips some half-unit ties.
                    rounded = curve and stroke["capstyle"] == "round"
                    units = (
                        float(np.float32(width) * np.float32(1 / unit)) if rounded else width / unit
                    )
                    cells = max(1, floor(units + 0.5))
                    if rounded or drawing:
                        segments = _page_dashes(pattern, cells, drawing=drawing)
                    else:
                        ends = list(accumulate(v * cells for v in pattern))
                        edges = [0, *(floor(v + 0.5) for v in ends[:-1]), floor(ends[-1]) + 1]
                        segments = [b - a for a, b in pairwise(edges)]
                    lengths = [n * unit for n in segments]
                    pen.set_linewidth(cells * unit)
                else:
                    lengths = [v * width for v in pattern]
                pen.set_dashes(0, lengths)
                pen.set_capstyle(stroke["capstyle"])
                renderer.draw_path(pen, tpath, affine, rgbFace)
            finally:
                pen.restore()

    artist.set_path_effects([DashStroke()])


def separate_strokes(artist):
    """Let translucent subpaths composite independently while keeping one editable line."""
    from itertools import pairwise

    from matplotlib.patheffects import Normal

    effects = artist.get_path_effects() or [Normal()]
    if any(getattr(effect, "_separate_strokes", False) for effect in effects):
        return

    class SeparateStrokes(Normal):
        _separate_strokes = True

        def draw_path(self, renderer, gc, tpath, affine, rgbFace=None):
            # An SVG stroke covers the union of its subpaths once. Each source
            # stroke must paint its own joins and crossings exactly once.
            paths = (tpath,)
            ink = gc.get_rgb()
            unfilled = rgbFace is None or (len(rgbFace) == 4 and rgbFace[3] == 0)
            if unfilled and len(ink) == 4 and 0 < ink[3] < 1:
                clean = tpath.cleaned(remove_nans=True, curves=True)
                cuts = np.flatnonzero((clean.codes == Path.MOVETO) | (clean.codes == Path.STOP))
                if len(cuts) > 2:
                    paths = (Path(clean.vertices[i:j], clean.codes[i:j]) for i, j in pairwise(cuts))
            for path in paths:
                for effect in effects:
                    effect.draw_path(renderer, gc, path, affine, rgbFace)

    artist.set_path_effects([SeparateStrokes()])


def reference_segment(rule, xlim, ylim):
    """Resolve a reference at draw time, including the lead-in for dashed oblique lines."""
    if "x" in rule:
        return (rule["x"],) * 2, ylim
    if "y" in rule:
        return xlim, (rule["y"],) * 2

    def extended(limits):
        low, high = sorted(limits)
        span = high - low
        return low - span, high + span

    left, right = extended(xlim)
    slope, intercept = rule["slope"], rule["intercept"]
    if slope:
        a, b = sorted((y - intercept) / slope for y in extended(ylim))
        left, right = max(left, a), min(right, b)
    if xlim[0] > xlim[1]:
        left, right = right, left
    return (left, right), (slope * left + intercept, slope * right + intercept)
