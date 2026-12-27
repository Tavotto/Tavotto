"""Place worksheet-linked curves on parallel planes of a common pair of axes."""

import math

import numpy as np
from matplotlib import cbook
from matplotlib.artist import Artist
from matplotlib.axes import Axes
from matplotlib.collections import LineCollection, PolyCollection
from matplotlib.lines import Line2D
from matplotlib.patches import PathPatch, Polygon
from matplotlib.path import Path
from matplotlib.text import Text
from matplotlib.transforms import (
    Affine2D,
    Bbox,
    IdentityTransform,
    ScaledTranslation,
    Transform,
    TransformedBbox,
    offset_copy,
)

from . import chartlooks, chartmodel, chartplanetext, pathgeom


def place(artist, ax, projection, level, *, ordinate=None):
    # The visible foreground axes carry the ticks. The metadata selects a
    # plane behind them. Compose in axes fractions so zooming changes only
    # worksheet coordinates, and resizing moves the path and its clip together.
    if level is None:
        # The whole plane lies outside the displayed depth scale. Keep its
        # worksheet and artist properties so bringing it back restores the edit.
        artist.set_clip_box(TransformedBbox(Bbox.from_bounds(0, 0, 0, 0), ax.transAxes))
        return
    if camera := projection.get("camera"):
        from . import chartspatial

        chartspatial.place(artist, ax, camera, level, ordinate=ordinate)
        return
    dx, dy = ((level - 1) * v for v in projection["offset"])
    plane = Affine2D().translate(dx, dy) + ax.transAxes
    artist.set_transform(artist.get_transform() - ax.transAxes + plane)
    artist.set_clip_box(TransformedBbox(Bbox.unit(), plane))
    # Matplotlib preserves insertion order at equal zorder. A nearer fill
    # occludes the preceding stroke, including at a tied worksheet depth.
    artist.set_zorder(2 + 0.4 * level)


def fill_to_floor(ax, xs, ys, *, ordinate=None, **kwargs):
    band = PolyCollection([], **kwargs)
    ax.add_collection(band, autolim=False)
    band.end_sample = (xs[-1], ys[-1]) if len(xs) else None

    def follow_limits(_):
        if not len(xs):
            band.set_verts([])
            return
        bottom = min((ordinate or ax).get_ylim())
        band.set_verts([[(xs[0], bottom), *zip(xs, ys, strict=True), (xs[-1], bottom)]])

    follow_limits(ax)
    (ordinate or ax).callbacks.connect("ylim_changed", follow_limits)
    return band


def mapped_intervals(ax, xs, ys, *, fill, palette, norm, linewidth, alpha):
    """A sample owns the colour until the next observation; the endpoints meet the axis floor."""
    y = np.asarray(ys)
    xy = np.column_stack((xs, y))
    if fill:
        artist = PolyCollection(
            [],
            cmap=palette,
            norm=norm,
            edgecolors="face",
            linewidths=linewidth,
            alpha=alpha,
            closed=True,
        )
        artist.set_array(y[:-1])
    else:
        artist = LineCollection(
            [],
            cmap=palette,
            norm=norm,
            linewidths=linewidth,
            alpha=alpha,
            capstyle="butt",
            joinstyle="round",
        )
        artist.set_array(y)
    ax.add_collection(artist, autolim=False)

    def follow_limits(_):
        floor = min(ax.get_ylim())
        if fill:
            base = np.column_stack((xs, np.full(len(xs), floor)))
            artist.set_verts(np.stack((base[:-1], xy[:-1], xy[1:], base[1:]), axis=1))
        else:
            artist.set_segments(list(chartmodel.floor_outline_segments(xs, ys, floor)))

    follow_limits(ax)
    ax.callbacks.connect("ylim_changed", follow_limits)
    return artist


class GridPlanes(Transform):
    """Route one real Cartesian tick gridline onto its enabled projection planes."""

    input_dims = output_dims = 2

    def __init__(self, dimension, planes, offset):
        super().__init__()
        self.dim = dimension
        self.planes = planes
        self.offset = np.asarray(offset)

    def transform_non_affine(self, values):
        return np.asarray(values) - self.offset

    def transform_path_non_affine(self, path):
        first, last = path.vertices[[0, -1]]
        back = first - self.offset
        segments = []
        if "xy" in self.planes:
            segments.extend((back, last - self.offset))
        if ("xz" if self.dim == "x" else "yz") in self.planes:
            segments.extend((first, back))
        vertices = np.asarray(segments, dtype=float).reshape(-1, 2)
        return Path(vertices, [Path.MOVETO, Path.LINETO] * (len(segments) // 2))


class ProjectedAxes(Axes):
    """Foreground XY axes with their opposite edges on the back plane."""

    def draw(self, renderer):
        if hasattr(self, "depth_projection"):
            self.position_guides()
        return super().draw(renderer)

    def position_guides(self):
        dx, dy = self.depth_projection["offset"]
        back = Affine2D().translate(-dx, -dy) + self.transAxes
        for axis, dim, matrix, side in (
            (self.xaxis, "x", (1, 0, -dx, -dy), "top"),
            (self.yaxis, "y", (-dx, -dy, 0, 1), "right"),
        ):
            # Store the grid transform on each real Tick. Range edits can
            # replace its locator and create fresh ticks before the next draw.
            base = getattr(self, f"get_{dim}axis_transform")("grid") - self.transAxes
            grid = base + Affine2D.from_values(*matrix, 0, 0) + self.transAxes
            if "grid_planes" in self.depth_projection:
                grid = (
                    base
                    + GridPlanes(dim, self.depth_projection["grid_planes"], (dx, dy))
                    + self.transAxes
                )
            for tick in (*axis.get_major_ticks(), *axis.get_minor_ticks()):
                tick.gridline.set_transform(grid)
                tick.gridline.set_clip_on(False)
            spine = self.spines[side]
            spine.set_transform(spine.get_spine_transform() - self.transAxes + back)


class DepthGrid(Artist):
    def __init__(self, ax, spec, pen, scale):
        super().__init__()
        low, high = spec["limits"]
        step = spec["step"]
        planes = spec.get("grid_planes", ("xz", "yz"))
        dx, dy = spec["offset"]
        points = []
        # Origin draws interior Z divisions. The surrounding edges belong to
        # their respective axes and are styled and shown independently.
        for i in range(math.floor(low / step) + 1, math.ceil(high / step)):
            distance = (high - i * step) / (high - low)
            x, y = -dx * distance, -dy * distance
            if "xz" in planes:
                points.extend(((x, y), (x + 1, y), (math.nan, math.nan)))
            if "yz" in planes:
                points.extend(((x, y), (x, y + 1), (math.nan, math.nan)))
        coords = np.asarray(points).reshape(-1, 2)
        self.line = Line2D(
            *coords.T,
            color=pen["color"],
            linewidth=pen["linewidth"] / scale,
            linestyle=pen["linestyle"],
            solid_capstyle="butt",
            transform=ax.transAxes,
        )
        self.line.set_figure(ax.figure)
        self.line.set_clip_on(False)
        self.set_in_layout(False)

    def draw(self, renderer):
        if self.get_visible():
            renderer.open_group("depth_grid", gid=self.get_gid())
            self.line.draw(renderer)
            renderer.close_group("depth_grid")


class DepthFloor(Artist):
    """Fill of the XZ plane, under the grids and every curve."""

    def __init__(self, ax, spec):
        super().__init__()
        x, y = (-v for v in spec["offset"])
        self.patch = Polygon(
            ((x, y), (x + 1, y), (1, 0), (0, 0)),
            facecolor=spec["floor_fill"],
            edgecolor="none",
            transform=ax.transAxes,
        )
        self.patch.set_figure(ax.figure)
        self.patch.set_clip_on(False)
        self.set_in_layout(False)

    def draw(self, renderer):
        if self.get_visible():
            renderer.open_group("depth_floor", gid=self.get_gid())
            self.patch.draw(renderer)
            renderer.close_group("depth_floor")


class DepthWalls(Artist):
    """Borders of the enabled waterfall planes, half as heavy as the depth axis."""

    def __init__(self, ax, spec, scale):
        super().__init__()
        x, y = (-v for v in spec["offset"])
        planes = spec.get("grid_planes", ("xz", "yz"))
        left = ((x, y), (x, y + 1))
        bottom = ((x, y), (x + 1, y))
        corner = ((0, 0), (x, y))
        borders = {
            "xy": (left, bottom, ((x + 1, y), (x + 1, y + 1))),
            "yz": (left, corner),
            "xz": (bottom, corner),
        }
        edge = spec["edges"]["near"]
        points = []
        for start, end in dict.fromkeys(line for p in planes for line in borders[p]):
            points.extend((start, end, (math.nan, math.nan)))
        self.line = Line2D(
            *np.asarray(points).reshape(-1, 2).T,
            color=edge["color"],
            linewidth=edge["linewidth"] / 2 / scale,
            solid_capstyle="butt",
            transform=ax.transAxes,
        )
        self.line.set_figure(ax.figure)
        self.line.set_clip_on(False)
        self.set_in_layout(False)

    def draw(self, renderer):
        if self.get_visible():
            renderer.open_group("depth_walls", gid=self.get_gid())
            self.line.draw(renderer)
            renderer.close_group("depth_walls")


class FloorText(Text):
    """A label lying in the waterfall floor, spanned by the horizontal and the depth axis.

    Tick labels read horizontally with their upright strokes along the depth axis.
    The title reads along the depth axis with its upright strokes horizontal. It stays
    one editable Text; printing and picking use the sheared glyph outlines.
    """

    def lay_on(self, ax, projection, *, centre=None):
        """``centre`` marks a title and places its middle from the anchor, in page fractions."""
        self._floor = ax, projection["offset"], centre
        self.places_from_middle = bool(centre)
        if centre:
            self.set_ha("center")
            self.set_va("center")

    def _outline(self, renderer):
        ax, (dx, dy), centre = self._floor
        here, there = ax.transAxes.transform(((0, 0), (-dx, -dy)))
        run, rise = (there - here) / np.hypot(*(there - here))
        turn = math.radians(self.get_rotation())
        pt = 1 / renderer.points_to_pixels(1)
        upright = Affine2D().rotate(-turn)
        # Columns are the images of the glyph's own right and up unit vectors.
        if centre:
            theta = math.atan2(rise, run)
            floor = Affine2D.from_values(run, rise, -1, 0, 0, 0).rotate(turn - theta)
        else:
            floor = Affine2D.from_values(1, 0, run, rise, 0, 0)
        anchor = self.get_transform().transform(self.get_unitless_position())
        if centre:
            anchor = anchor + np.multiply(centre, self.figure.bbox.size) * (1, -1)
        paths = []
        _, lines, _ = self._get_layout(renderer)
        for text, _, *start in lines:
            # 3.10 stores x and y separately. 3.11 groups the baseline pair.
            x, y = start[0] if len(start) == 1 else start
            glyphs, _ = chartplanetext._line(text, self.get_fontproperties().copy())
            if len(glyphs.vertices):
                x0, y0 = upright.transform((x, y)) * pt
                placed = (
                    Affine2D().translate(x0, y0)
                    + floor
                    + Affine2D().scale(1 / pt).translate(*anchor)
                )
                paths.append(placed.transform_path(glyphs))
        return Path.make_compound_path(*paths)

    def draw(self, renderer):
        if not self.get_visible():
            return
        self._renderer = renderer
        path = self._outline(renderer)
        renderer.open_group("text", gid=self.get_gid())
        if len(path.vertices):
            ink = PathPatch(
                path,
                transform=IdentityTransform(),
                linewidth=0,
                facecolor=self.get_color(),
                alpha=self.get_alpha(),
                path_effects=self.get_path_effects(),
            )
            ink.set_figure(self.figure)
            ink.set_clip_on(False)
            ink.draw(renderer)
        renderer.close_group("text")
        self.stale = False

    def get_window_extent(self, renderer=None, dpi=None):
        if not self.get_visible():
            return Bbox.unit()
        fig = pathgeom.root_figure(self.figure)
        with cbook._setattr_cm(fig, dpi=fig.dpi if dpi is None else dpi):
            renderer = renderer or self._renderer or fig._get_renderer()
            path = self._outline(renderer)
            if len(path.vertices):
                return path.get_extents()
            x, y = self.get_transform().transform(self.get_unitless_position())
            return Bbox.from_bounds(x, y, 0, 0)


class DepthEdges(Artist):
    """Projected axis edges and tick labels, attached to the same live XY frame."""

    def __init__(self, ax, spec, scale):
        super().__init__()
        # Plane borders and an unmarked front corner; older panels replay without them.
        self.marks_planes = chartlooks.applies("waterfall_planes")
        dx, dy = spec["offset"]
        lo, hi = spec["limits"]
        step = spec["step"]
        self.parts = []
        for side, (x, y), sign in (("near", (0, 1), -1), ("far", (1, 0), 1)):
            edge = spec["edges"][side]
            if not edge["visible"]:
                continue
            pen = dict(
                color=edge["color"], linewidth=edge["linewidth"] / scale, solid_capstyle="butt"
            )
            self.parts.append(Line2D([x, x - dx], [y, y - dy], transform=ax.transAxes, **pen))
            # The tick extends horizontally from the projected depth edge.
            arm = sign * edge["length"] / scale
            for tick in range(math.ceil(lo / step), math.floor(hi / step) + 1):
                value = tick * step
                distance = (hi - value) / (hi - lo)
                if distance <= 0 and self.marks_planes:
                    continue  # The front corner belongs to the X axis.
                tx, ty = x - dx * distance, y - dy * distance
                if arm:
                    line = Line2D([0, arm], [0, 0], **pen)
                    # Data remain in points around a live axes-relative anchor.
                    line.set_transform(
                        Affine2D().scale(1 / 72)
                        + ax.figure.dpi_scale_trans
                        + ScaledTranslation(tx, ty, ax.transAxes)
                    )
                    self.parts.append(line)
                if size := edge["label_size"]:
                    label = (FloorText if spec.get("labels_in_plane") else Text)(
                        tx,
                        ty,
                        format(value, ".12g"),
                        fontsize=size / scale,
                        color=edge["label_color"],
                        ha="left" if sign > 0 else "right",
                        va="center",
                    )
                    right, up = arm + sign * 3 / scale, 0
                    if shift := edge.get("label_shift_em"):
                        # 有来源偏移时按平面纵轴数字的规则摆，再叠加偏移。
                        right = sign * 1.75 * edge["length"] / scale + shift[0] * size / scale
                        up = (shift[1] - 0.30) * size / scale
                        label.set_va("baseline")
                    label.set_transform(
                        offset_copy(ax.transAxes, fig=ax.figure, x=right, y=up, units="points")
                    )
                    if spec.get("labels_in_plane"):
                        label.lay_on(ax, spec)
                    self.parts.append(label)
        for part in self.parts:
            part.set_figure(ax.figure)
            part.set_clip_on(False)
        self.set_in_layout(False)

    def draw(self, renderer):
        if self.get_visible():
            renderer.open_group("depth_axis", gid=self.get_gid())
            for part in self.parts:
                part.draw(renderer)
            renderer.close_group("depth_axis")
