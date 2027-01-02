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


def paths(series, columns, *, source=None):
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
    shapes = list(paths(series, columns))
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
    # 只有按两列半径画的椭圆 / 矩形区域有 Origin 导出图对照过图例发线。
    collection.hairline_key = "radius_x" in series.get("region", {})
    # The split violin closes with the same pen along its straight centre edge.
    segment = Path.CURVE4 if shape == "ellipse" else Path.LINETO
    codes = [[Path.MOVETO, *([segment] * (len(ring) - 2)), Path.CLOSEPOLY] for ring in shapes]
    collection.set_verts_and_codes(shapes, codes)
    ax.add_collection(collection, autolim=shape != "polygon_exterior")
    return collection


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


def curve_edged_key_handler(curve):
    """面积色块照 Origin 那样带上它轮廓曲线的笔。画到图例时现读曲线，跟着之后的改动走。"""
    from matplotlib.legend_handler import HandlerPolyCollection

    class OutlinedArea(HandlerPolyCollection):
        def _update_prop(self, key, source):
            super()._update_prop(key, source)
            if curve.get_visible() and curve.get_linestyle() != "None":
                key.set_edgecolor(curve.get_color())
                key.set_linewidth(curve.get_linewidth())

    return OutlinedArea()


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


def legend_handler(center, *, edge_cap=None):
    """``edge_cap``：图例色块描边的上限（点）。

    Origin 2027 的图例符号用发线描边，与图内区域的框线宽无关。
    """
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
                linewidth=source.get_linewidth()[0]
                if edge_cap is None or not source.hairline_key
                else min(source.get_linewidth()[0], edge_cap),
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


def _converted(link):
    """两根轴的数值不同（平移、乘系数或取倒数），刻度类型各管各的。"""
    return bool(link["offset"] or link.get("factor", 1) != 1 or link.get("inverse"))


def _linked_limits(link, limits):
    """父轴范围换算成子轴范围，都从小到大。"""
    factor = link.get("factor", 1)
    if link.get("inverse"):
        if limits[0] <= 0 <= limits[1]:
            raise ValueError("Linked axis limits exceed the numeric range")
        return sorted(factor / v for v in limits)
    return sorted(factor * v + link["offset"] for v in limits)


def _link_groups(links, scales=True):
    """按父轴和方向归组，逐个属性给出 (父键, 方向, 属性, {子键: 联动})。"""
    groups = {}
    for link in links:
        groups.setdefault((link["parent"], link["dimension"]), []).append(link)
    for (parent, dim), members in groups.items():
        # 翻转排在范围前面：范围的端点顺序要按翻转定下来之后的方向写。
        for prop in ("invert_" + dim, dim + "lim", *((dim + "scale",) if scales else ())):
            followers = {
                m["child"]: m
                for m in members
                if not (_converted(m) and prop == dim + "scale")
                and (m["reverse"] or prop != "invert_" + dim)
            }
            if followers:
                yield parent, dim, prop, followers


def linked_covers(links, axes, translated, shared, *, scales=True):
    """改一根联动轴时，同组哪些旧覆盖随之作废：(改的 gid, 属性, [让位的 gid])。

    前端与各写入口原位替换覆盖项，列表位置不代表先后；留下竞争项会让旧值盖掉新值。
    只被带着走的轴不在改的一方：它后改的值与父层的值并存。
    """
    found = []
    if links:
        for parent, _, prop, followers in _link_groups(links, scales):
            host = axes[parent].get_gid()
            followed = {axes[key].get_gid(): m for key, m in followers.items()}
            for writer in [host, *(g for g, m in followed.items() if m["reciprocal"])]:
                found.append((writer, prop, [g for g in (host, *followed) if g != writer]))
    if translated:
        link, by_key = translated
        pair = [by_key[link[k]].get_gid() for k in ("parent", "child")]
        prop = link["dimension"] + "lim"
        found.extend((writer, prop, [g for g in pair if g != writer]) for writer in pair)
    for group in shared or ():
        gids = [axis.get_gid() for axis in group]
        for prop in ("xlim", "invert_x", "xscale"):
            found.extend((writer, prop, [g for g in gids if g != writer]) for writer in gids)
    return found


def axis_link_edits(links, axes, edits, *, scales=True):
    """联动的轴跟着最后一次显式修改走：范围总跟，反向按联动表，不带偏移时刻度类型也跟。

    写入口按 `linked_covers` 清掉竞争项，新文档里改的一方至多留一条；旧存档仍按列表顺序取。
    """
    bases = {a.get_gid(): a for a in axes.values()}
    updates = []

    def base(gid, dim):
        return bool(getattr(bases[gid], dim + "axis_inverted")())

    def asked(gid, dim):
        for edit in reversed([*edits, *updates]):
            if edit["gid"] == gid and edit["prop"] == "invert_" + dim:
                return bool(edit["value"])
        return None

    for parent, dim, prop, members in _link_groups(links, scales):
        host = axes[parent].get_gid()
        followers = {axes[key].get_gid(): m for key, m in members.items()}
        drivers = {host} | {gid for gid, m in followers.items() if m["reciprocal"]}
        last = next((e for e in reversed(edits) if e["prop"] == prop and e["gid"] in drivers), None)
        if last is None:
            continue
        value = last["value"]
        source = followers.get(last["gid"])
        turned = None
        if prop == dim + "lim":
            if (
                not isinstance(value, (list, tuple))
                or len(value) != 2
                or not all(type(v) in (float, int) and math.isfinite(v) for v in value)
            ):
                continue
            # 端点顺序也表达方向。只改范围时各层原有的方向都不变；改的这一层
            # 把方向翻了，直链的另一层才跟着翻。
            origin = last["gid"]
            pointing = asked(origin, dim)
            if pointing is None:
                pointing = value[0] > value[1] or base(origin, dim)
            if pointing != base(origin, dim):
                turned = pointing
            value = sorted(value)
            if source:
                value = [v - source["offset"] for v in value]
        for gid in (host, *followers):
            if gid == last["gid"]:
                continue
            m = followers.get(gid)
            if prop == dim + "lim":
                moved = _linked_limits(m, value) if m else list(value)
                if not all(map(math.isfinite, moved)) or moved[0] == moved[1]:
                    raise ValueError("Linked axis limits exceed the numeric range")
                inverted = asked(gid, dim)
                if inverted is None:
                    straight = (source or m)["reverse"]
                    inverted = turned if straight and turned is not None else base(gid, dim)
                if inverted:
                    moved.reverse()
            else:
                moved = value
            # 只能被带着走的轴自己后改的值照留。
            if m and not m["reciprocal"]:
                later = [e for e in edits[edits.index(last) + 1 :] if e["prop"] == prop]
                if any(e["gid"] == gid for e in later):
                    continue
            updates.append(make_patch(gid, prop, moved))
    return updates


def frame_link_edits(links, frames, edits):
    """子层按原有的相对位置和比例随父层走；自己挪过的子层照它自己的位置。"""
    placed = {e["gid"]: e["value"] for e in edits if e["prop"] == "position"}
    updates = []
    for parent, child in links:
        moved = placed.get(parent)
        if moved is None or child in placed:
            continue
        left, bottom, width, height = frames[parent]
        x, y, w, h = frames[child]
        across, up = moved[2] / width, moved[3] / height
        updates.append(
            make_patch(
                child,
                "position",
                [
                    moved[0] + (x - left) * across,
                    moved[1] + (y - bottom) * up,
                    w * across,
                    h * up,
                ],
            )
        )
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
