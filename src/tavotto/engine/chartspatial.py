"""Projected worksheet planes for the shared chart renderer."""

import math
from contextlib import contextmanager
from functools import cached_property

import numpy as np
from matplotlib.artist import Artist
from matplotlib.axes import Axes
from matplotlib.axis import YAxis
from matplotlib.collections import LineCollection
from matplotlib.lines import Line2D
from matplotlib.patches import PathPatch, Polygon
from matplotlib.path import Path
from matplotlib.text import Annotation, Text
from matplotlib.ticker import MultipleLocator, NullLocator
from matplotlib.transforms import Affine2D, Affine2DBase, IdentityTransform, Transform, offset_copy

from . import chartlooks, chartmodel, chartperspective, chartplanetext
from .chartlogticks import DividedLabels


def series_colors(configs, model):
    """The palette restarts when the worksheet subgroup changes between two curves."""
    result = {}
    previous = {}
    ranks = {}
    for series in model["series"]:
        axis = series["axes"]
        depth = configs[axis].get("depth_projection", {})
        if series["kind"] != "line" or "camera" not in depth:
            continue
        camera = depth["camera"]
        if "group_source" not in camera:
            continue
        column = series["y"]
        group = model["column_metadata"][column].get(camera["group_source"], "")
        rank = ranks[axis] + 1 if axis in previous and previous[axis] == group else 0
        result[axis, column] = camera["palette"][rank % len(camera["palette"])]
        ranks[axis] = rank
        previous[axis] = group
    return result


class _DepthIntervals(MultipleLocator):
    """Zero-anchored numeric positions in the visible depth interval."""

    def __init__(self, step, *, minor=False):
        super().__init__(step)
        self.step = step
        self.minor = minor

    def _tavotto_step_locator(self, step):
        return _DepthIntervals(step)

    def _tavotto_minor_step_locator(self, step):
        return _DepthIntervals(step, minor=True)

    def __call__(self):
        low, high = self.axis.get_view_interval()
        start, end = low / self.step, high / self.step
        # Same interval and subdivision bounds as the stored chart. Check
        # before allocating coordinates, including during uncommitted edits.
        limit = chartmodel.MAX_DEPTH_INTERVALS
        if self.minor:
            limit *= chartmodel.MAX_MINOR_DIVISIONS
        if not all(map(math.isfinite, (start, end))) or (high - low) / self.step > limit:
            raise ValueError("Depth interval exceeds the tick budget")
        return np.array(
            [k * self.step for k in range(math.ceil(start - 1e-12), math.floor(end + 1e-12) + 1)]
        )


class _DepthAxis(YAxis):
    """A projected TickSet has its own view, independent of the Cartesian Y axis."""

    _tavotto_tick_dimension = "z"

    def __init__(self, axes, scale, defaults):
        self.depth_scale = scale
        super().__init__(axes)
        self._tavotto_tick_defaults = defaults
        major = _DepthIntervals(defaults["major_step"])
        self.set_major_locator(major)
        self.set_minor_locator(
            major._tavotto_minor_step_locator(defaults["minor_step"])
            if defaults["minor_visible"]
            else NullLocator()
        )

    def get_view_interval(self):
        return tuple(self.depth_scale["limits"])

    def get_minorticklocs(self):
        # Avoid Axis's dense (minor count x major count) overlap matrix.
        minor = self.get_minor_locator()()
        major = self.get_majorticklocs()
        if not len(minor) or not len(major):
            return minor
        idx = np.searchsorted(major, minor)
        low, high = self.get_view_interval()
        return minor[
            (np.abs(minor - major[idx.clip(max=len(major) - 1)]) > (high - low) * 1e-12)
            & (np.abs(minor - major[(idx - 1).clip(min=0)]) > (high - low) * 1e-12)
        ]


def _depth_axis(ax, scale):
    if scale is ax.depth_projection.get("secondary_z"):
        return getattr(ax, "z2axis", None)
    return getattr(ax, "zaxis", None)


def _depth_values(ax, scale):
    if isinstance(axis := _depth_axis(ax, scale), _DepthAxis):
        return axis.get_majorticklocs()
    low, high = scale["limits"]
    step = scale["step"]
    return [k * step for k in range(math.ceil(low / step), math.floor(high / step) + 1)]


def _depth_ticks(ax, scale):
    low, high = scale["limits"]
    return [(value, (value - low) / (high - low)) for value in _depth_values(ax, scale)]


def _front_label_offset(label, dim, side, front):
    """正面坐标轴文字的偏移（磅）：纵轴数字基线在刻度下 0.30 字高，横轴数字按字格顶对齐。"""
    from .chartmanifest import font_box

    size = label.get_fontsize()
    gap = front["clearance"]
    if dim == "y":
        return (gap if side else -gap), -0.30 * size
    ascent, descent = font_box(label)
    return 0, -(gap - (descent - (size - ascent)) + ascent)


class SpatialAxes(Axes):
    """Use the standard view_init interface for worksheet-bound spatial planes."""

    def set_camera(self, camera, render_scale=1):
        self.projected_artists = []
        self.plane_guides = []
        self.base_guide = None
        self.front_rules = None
        self.volume_bars = []
        if "z" in chartmodel.spatial_tick_dimensions(camera):
            # A TickSet owns the depth font just like X and Y. Its positions and
            # glyphs are projected by the guide, never drawn again on the host.
            defaults = chartmodel.depth_tick_defaults(self.depth_projection)
            if defaults:
                self.zaxis = _DepthAxis(self, self.depth_projection, defaults)
                if other := chartmodel.depth_tick_defaults(self.depth_projection, secondary=True):
                    self.z2axis = _DepthAxis(self, self.depth_projection["secondary_z"], other)
                    self.z2axis.set_major_formatter(chartplanetext.NumericScaleLabels())
                    self._tavotto_extra_tick_axes = (("z2", "Z2"),)
            else:
                self.zaxis = YAxis(self)
                self.zaxis.set_major_locator(NullLocator())
                self.zaxis.set_minor_locator(NullLocator())
            if "format" in chartmodel.spatial_tick_properties(self.depth_projection, "z"):
                self.zaxis.set_major_formatter(chartplanetext.NumericScaleLabels())
            self.zaxis._tavotto_font_source = self.yaxis
        # Each visible scale has one ruling. Older panels painted it at
        # one page point and carry no explicit axis pen overrides.
        self._tavotto_tick_pens = {}
        for dim in chartmodel.spatial_tick_dimensions(camera):
            axis = getattr(self, dim + "axis")
            axis._tavotto_projected_line = Line2D([], [], color="black", linewidth=1 / render_scale)
            self._tavotto_tick_pens[dim] = axis._tavotto_projected_line
        if (divisor := camera.get("depth_divisor")) and "z" in chartmodel.spatial_tick_dimensions(
            camera
        ):
            self.zaxis.set_major_formatter(chartplanetext.NumericScaleLabels(divisor))
        self._tavotto_view_angles = "view" in camera
        if self._tavotto_view_angles:
            self.world_basis = np.asarray(camera["basis"])
            self.view_init(**camera["view"])
        else:
            self.spatial_basis = np.asarray(camera["basis"])

    def get_zticklabels(self, minor=False, which=None):
        # The guide owns the only printed labels. Querying the proxy Axis
        # here would materialize a second, flat Text for every mark.
        return []

    get_z2ticklabels = get_zticklabels

    def tick_params(self, axis="both", **kwargs):
        if axis in ("z", "z2"):
            getattr(self, axis + "axis").set_tick_params(**kwargs)
        else:
            super().tick_params(axis=axis, **kwargs)

    def scale_axis(self, dim):
        return (self.xaxis, self.yaxis, getattr(self, "zaxis", self.yaxis))[dim]

    def get_children(self):
        children = super().get_children()
        bars = getattr(self, "volume_bars", ())
        rear_xy = None
        if bars:
            camera = self.depth_projection["camera"]
            if camera.get("floor_plane") == "xy" and camera["floor"] != "none":
                rear_xy = _rear_xy_level(self, camera)
        for bar in bars:
            current = bar.draw_order(rear_xy=rear_xy)
            bar.zorder += current - bar.auto_order
            bar.auto_order = current
        # The surfaces paint between data series, but remain parts of one guide
        # in the inspector. Existing documents can hide or reorder that guide.
        for owner, face, frame in getattr(self, "plane_guides", ()):
            if owner.get_visible():
                face.zorder = frame.draw_order() + (owner.get_zorder() - 1)
                children.append(face)
        rules = self.front_rules
        if rules is not None and rules.owner.get_visible() and any(b.cell_grid for b in bars):
            # 高过全部柱体（它们在 2～2.5 之间），随导线整体的层次一起挪。
            rules.zorder = 3 + (rules.owner.get_zorder() - 1)
            children.append(rules)
        return children

    def view_init(self, elev, azim, roll):
        self.elev, self.azim, self.roll = elev, azim, roll
        # A full-turn representation of the same roll can differ by one or
        # two ulps after subtracting the camera's upright angle. Project paths
        # and their hit targets with the same angle on either side of a save.
        e, a, r = np.radians((elev, azim, round(roll, 12)))
        right = np.array([-np.sin(a), np.cos(a), 0])
        up = np.array([-np.sin(e) * np.cos(a), -np.sin(e) * np.sin(a), np.cos(e)])
        eye = [np.cos(e) * np.cos(a), np.cos(e) * np.sin(a), np.sin(e)]
        rotation = [np.cos(r) * right - np.sin(r) * up, np.sin(r) * right + np.cos(r) * up, eye]
        self.spatial_basis = self.world_basis @ np.transpose(rotation)
        if self.base_guide is not None:
            self.base_guide.order_on_base()
        for artist, plane in self.projected_artists:
            plane.invalidate()
            artist.set_zorder(plane.draw_order())
        for _, _, frame in self.plane_guides:
            frame.invalidate()
        self.stale = True


class _WorksheetPlane:
    def __init__(self, ax, camera, level, *, surface=False):
        super().__init__()
        self.axes, self.camera, self.level, self.surface = ax, camera, level, surface
        self.behind = False
        self.set_children(ax.bbox)

    @cached_property
    def bounds(self):
        return chartperspective.volume_bounds(self.camera)

    def draw_order(self):
        basis = getattr(self.axes, "spatial_basis", self.camera["basis"])
        # The depth vector can contain a shear in X and Y. Which parallel
        # plane faces the eye depends only on the component normal to the plane.
        normal = np.cross(basis[0], basis[1])
        spacing = np.dot(normal, basis[2])
        offset = self.level - 0.5
        if "perspective" in self.camera and spacing:
            # Parallel planes on the same side of the eye are encountered in
            # order of their perpendicular distance. Across the eye their
            # forward projections are disjoint.
            eye = self.camera["perspective"]["distance"] * normal[2]
            if abs(eye) >= abs(offset * spacing):
                rank = offset * np.sign(eye) * np.sign(spacing)
            else:
                eye_level = eye / spacing
                rank = abs(eye_level) - abs(eye_level - offset)
        else:
            rank = offset * np.sign(normal[2] * spacing)
        order = 2 + rank * 0.4
        if self.behind or self.surface:
            order = math.nextafter(order, -math.inf)
        return math.nextafter(order, -math.inf) if self.surface else order


class _PerspectivePlane(_WorksheetPlane, Transform):
    """Project one worksheet plane. Data edits and the axes view share the same transform."""

    input_dims = output_dims = 2

    def _positions(self, xy):
        return chartperspective.homogeneous(
            self.axes, self.camera, np.column_stack((xy, np.full(len(xy), self.level)))
        )

    def transform_non_affine(self, xy):
        return chartperspective.point_positions(
            self._positions(xy), self.camera["perspective"]["clip"]
        )

    def transform_path_non_affine(self, path):
        return chartperspective.projected_path(
            self._positions(path.vertices), path.codes, self.camera["perspective"]["clip"]
        )

    def inverted(self):
        # Screen-to-worksheet coordinates use the inverse of the plane homography.
        h = self._positions([[0, 0], [1, 0], [0, 1]])
        return chartperspective.InversePlane(
            np.linalg.inv(np.array([h[1] - h[0], h[2] - h[0], h[0]])), self
        )


def _plane(ax, camera, level, *, surface=False):
    cls = _PerspectivePlane if "perspective" in camera else PlaneTransform
    return cls(ax, camera, level, surface=surface)


class PlaneTransform(_WorksheetPlane, Affine2DBase):
    """Map axis fractions on one depth plane into current display coordinates."""

    def get_matrix(self):
        if self._invalid:
            camera = self.camera
            left, bottom, w, h = self.axes.bbox.bounds
            width, height = camera["extent"]
            scale = min(w / width, h / height)
            x, y, z = (
                np.asarray(getattr(self.axes, "spatial_basis", camera["basis"]))[:, :2] * scale
            )
            u, v = camera["anchor"]
            shift = [left + u * w, bottom + v * h] - (x + y) / 2 + (self.level - 0.5) * z
            self._mtx = np.array([[x[0], y[0], shift[0]], [x[1], y[1], shift[1]], [0, 0, 1]])
            self._inverted = None
            self._invalid = 0
        return self._mtx


class _BarPlane(Transform):
    """Project the bar's two data coordinates into its declared Cartesian plane."""

    input_dims = output_dims = 2

    def __init__(self, ax, projection, plane, bar):
        super().__init__()
        self.axes, self.projection, self.plane, self.bar = ax, projection, plane, bar
        self.set_children(ax.transData)

    @cached_property
    def bounds(self):
        return chartperspective.volume_bounds(self.projection["camera"])

    def _world(self, xy):
        x, value = np.asarray(xy, dtype=float).T
        fixed = np.full(len(x), self.plane["position"])
        y, z = (value, fixed) if self.plane["axes"] == "xy" else (fixed, value)
        bounds = np.array([self.axes.get_xlim(), self.axes.get_ylim(), self.projection["limits"]])
        return (np.column_stack((x, y, z)) - bounds[:, 0]) / (bounds[:, 1] - bounds[:, 0])

    def _homogeneous(self, xyz):
        return chartperspective.scene_positions(self.axes, self.projection["camera"], xyz)

    def transform_non_affine(self, xy):
        h = self._homogeneous(self._world(xy))
        clip = self.projection["camera"].get("perspective", {}).get("clip", [-np.inf, np.inf])
        return chartperspective.point_positions(h, clip)

    def transform_path_non_affine(self, path):
        camera = self.projection["camera"]
        xyz, codes = self._world(path.vertices), path.codes
        if "clip_volume" in camera:
            xyz, codes = chartperspective.clip_path(
                xyz, codes, [(i, *v) for i, v in enumerate(self.bounds)]
            )
        h = self._homogeneous(xyz)
        if "perspective" in camera:
            return chartperspective.projected_path(h, codes, camera["perspective"]["clip"])
        return Path(h[:, :2], codes)

    def inverted(self):
        h = self._homogeneous(self._world([[0, 0], [1, 0], [0, 1]]))
        return chartperspective.InversePlane(np.linalg.inv([h[1] - h[0], h[2] - h[0], h[0]]), self)

    def draw_order(self):
        bar = self.bar
        centre = [[bar.get_x() + bar.get_width() / 2, bar.get_y() + bar.get_height() / 2]]
        eye = (self._world(centre)[0] - 0.5) @ self.axes.spatial_basis[:, 2]
        return 2 + math.atan(eye) / math.pi


def place_bar(bar, ax, projection, plane):
    transform = _BarPlane(ax, projection, plane, bar)
    # Rectangle adds its own unit-square transform before this data transform.
    bar.set_transform(transform)
    bar.set_clip_on(False)
    bar.set_zorder(transform.draw_order())
    ax.projected_artists.append((bar, transform))


class _DataVolume(Transform):
    """Clip the stroke or fill in worksheet coordinates. Keep its source observations intact."""

    input_dims = output_dims = 2

    def __init__(self, frame):
        super().__init__()
        self.frame = frame
        self.set_children(frame)

    def transform_non_affine(self, xy):
        return self.frame.transform(xy)

    def transform_path_non_affine(self, path):
        x, y, z = self.frame.bounds
        if not z[0] <= self.frame.level <= z[1]:
            return Path(np.empty((0, 2)))
        points, codes = chartperspective.clip_path(path.vertices, path.codes, [(0, *x), (1, *y)])
        return self.frame.transform_path(Path(points, codes))

    def inverted(self):
        return self.frame.inverted()


def place(artist, ax, camera, level, *, ordinate=None):
    plane = _plane(ax, camera, level)
    plane.behind = ordinate is not None
    projection = _DataVolume(plane) if "clip_volume" in camera else plane
    # The artist belongs to the shared camera for occlusion. Each ordinate
    # normalizes its own worksheet units before that camera projects the curve.
    transform = artist.get_transform()
    if ordinate is not None:
        transform = transform - ax.transData + ordinate.transData
    artist.set_transform(transform - ax.transAxes + projection)
    artist.set_clip_on(False)
    artist.set_zorder(plane.draw_order())
    if isinstance(ax, SpatialAxes):
        ax.projected_artists.append((artist, plane))


class _BandEndLabel(Annotation):
    """An upright annotation on the middle of the final vertical edge of a floor fill."""

    white_cell = False

    def __init__(self, band, frame, group, item, scale, line=None):
        self.band, self.frame = band, frame
        self.ink_line = line  # set when the project leaves the colour automatic
        self.nominal = group["fontsize"] / scale
        super().__init__(
            item["text"],
            xy=(0, 0),
            xycoords=band.get_transform(),
            xytext=group["offset_em"],
            textcoords=self._placement,
            va="center",
            ha="left",
            color=group["color"] if line is None else line.get_color(),
            visible=item["visible"],
            fontsize=self.nominal,
            weight="bold" if group["bold"] else "normal",
            parse_math=False,
            bbox=dict(
                facecolor="white",
                edgecolor="none",
                boxstyle="square,pad=0",
                visible=group["white_out"],
            ),
        )

    def set_fontsize(self, value):
        super().set_fontsize(value)
        self.nominal = super().get_fontsize()

    def draw(self, renderer):
        # Only the ink grows to the font cell; the hit box stays on the letters.
        patch = self.get_bbox_patch()
        if not self.white_cell or patch is None:
            return super().draw(renderer)
        former = patch.get_boxstyle()
        patch.set_boxstyle(_font_cell)
        try:
            super().draw(renderer)
        finally:
            patch.set_boxstyle(former)

    def get_fontsize(self):
        # The inspector always edits nominal points, independently of the camera.
        return self.nominal

    def get_window_extent(self, renderer=None):
        from matplotlib.transforms import Bbox

        # A clipped annotation normally returns a unit square at the page
        # origin. It must not intercept a click there.
        if not self._check_xy(renderer):
            return Bbox.null()
        return super().get_window_extent(renderer)

    def _check_xy(self, renderer=None):
        if self.band.end_sample is None:
            return False
        x, y = self.band.end_sample
        self.xy = (x, (y + min(self.axes.get_ylim())) / 2)
        camera = self.frame.camera
        fractions = (self.axes.transData - self.axes.transAxes).transform(self.xy)
        xyz = np.array([*fractions, self.frame.level])
        if not np.isfinite(xyz).all():
            return False
        if "clip_volume" in camera:
            bounds = self.frame.bounds
            if np.any(xyz < bounds[:, 0]) or np.any(xyz > bounds[:, 1]):
                return False
        self.magnification = camera.get("marker_scale", 1.0)
        basis = self.axes.spatial_basis
        tangents = basis[:2] / np.linalg.norm(basis[:2], axis=1)[:, None]
        self.directions = tangents[:, :2]
        if perspective := camera.get("perspective"):
            eye = (xyz - 0.5) @ basis
            depth = perspective["distance"] - eye[2]
            near, far = perspective["clip"]
            if not near <= depth <= far:
                return False
            self.magnification *= perspective["distance"] / depth
            self.directions = self.directions + tangents[:, 2:3] * eye[:2] / depth
        return True

    def _placement(self, renderer):
        point = self.band.get_transform().transform(self.xy)
        em = self.nominal * self.magnification
        # Offsets use the projected line cell. The measured glyph em is smaller.
        super().set_fontsize(em * 0.90)
        # The glyphs stay upright. Their centre clears the end along the
        # projected X direction. Offset percentages follow both local axes,
        # including foreshortening when looking down the curtain.
        unit = renderer.points_to_pixels(em)
        width = self._get_layout(renderer)[0].width
        horizontal, vertical = self.directions
        clearance = abs(horizontal) @ [width, unit] / 2
        origin = point + horizontal * clearance - [width / 2, 0]
        return Affine2D.from_values(*(horizontal * unit), *(vertical * unit), *origin)


def _font_cell(x0, y0, width, height, mutation_size):
    """The text's layout box, raised from the letters to the font's ascent."""
    return Path.unit_rectangle().transformed(
        Affine2D().scale(width, height + 0.1 * mutation_size).translate(x0, y0)
    )


def add_band_labels(ax, group, ownership, scale):
    frames = dict(ax.projected_artists)
    artists = []
    for item in group["items"]:
        band = ownership["series:" + item["series_end"]][0]
        line = ownership["series:" + item["ink_series"]][0] if "ink_series" in item else None
        label = _BandEndLabel(band, frames[band], group, item, scale, line)
        label.band_series = item["series_end"]
        label.set_transform(IdentityTransform())
        # Clip the anchor to the data volume, never the lettering to the
        # rectangular host axes. Far-plane names can run into the page margin.
        label.set_clip_on(False)
        ax.add_artist(label)
        artists.append(label)
    if artists and chartlooks.applies("band_whiteout"):
        # As Origin paints them: each name whites out its whole font cell, up to
        # the ascent, and nearer bands print after the farther ones they cover.
        for label in artists:
            label.white_cell = True
            label.set_zorder(label.get_zorder() + label.band.get_zorder() / 1000)
    return artists


def add_guides(ax, projection, scale, gid):
    guides = SpatialGuides(ax, projection, scale)
    guides.set_gid(gid)
    guides.set_zorder(1)
    if projection["camera"].get("base_xy_axes"):
        ax.base_guide = guides
        guides.order_on_base()
    ax.add_artist(guides)
    ax.front_rules = _FrontRules(guides)
    ax.front_rules.set_figure(ax.figure)
    ax.front_rules.axes = ax
    low, high = projection["limits"]
    for index, plane in enumerate(projection["camera"]["planes"]):
        level = plane["fraction"] if "fraction" in plane else (plane["value"] - low) / (high - low)
        if 0 <= level <= 1:
            frame = _plane(ax, projection["camera"], level, surface=True)
            face = SpatialGuides(ax, projection, scale, plane=(frame, plane["color"]))
            face.set_gid(f"{gid}-plane-{index}")
            face.set_figure(ax.figure)
            face.axes = ax
            ax.plane_guides.append((guides, face, frame))
    return guides


def _axis_screen_normal(tangent, outward):
    """Pick the horizontal or vertical screen direction outside a projected axis."""
    perpendicular = np.array([-tangent[1], tangent[0]])
    side = 1 - int(np.argmax(np.abs(tangent[:2])))
    direction = np.zeros(2)
    direction[side] = np.sign(perpendicular[side] * np.dot(perpendicular, outward[:2]))
    return direction


def _face_position(basis, dim, side):
    """Resolve a camera-facing or rear face along one world coordinate."""
    if side not in ("front", "back"):
        return side
    normal = np.cross(basis[(dim + 1) % 3], basis[(dim + 2) % 3])
    front = normal[2] * np.dot(normal, basis[dim]) >= 0
    return int(front if side == "front" else not front)


def _rear_xy_level(ax, camera):
    """The XY face farther from the eye, in normalized Z coordinates."""
    return int(_plane(ax, camera, 1).draw_order() < _plane(ax, camera, 0).draw_order())


def _rear_grid(basis, levels):
    """Each interior tick spans the two rear faces perpendicular to the other axes."""
    corner = [_face_position(basis, dim, "back") for dim in range(3)]
    for dim, fractions in enumerate(levels):
        for fraction in fractions:
            if 0 < fraction < 1:
                start = corner.copy()
                start[dim] = fraction
                for moving in ((dim + 1) % 3, (dim + 2) % 3):
                    end = start.copy()
                    end[moving] = 1 - end[moving]
                    yield (start, end)


def _projected_dashes(ax, camera, segment, path, width, pattern):
    """Convert a world-space pattern to one screen-space dash list for a straight line."""
    from matplotlib import rcParams

    if not width or len(path) != 2:
        return "solid"
    space = np.asarray(segment) @ ax.spatial_basis
    scale = min(ax.bbox.width / camera["extent"][0], ax.bbox.height / camera["extent"][1])
    px = width * ax.figure.dpi / 72
    length = float(np.linalg.norm(space[1] - space[0])) * scale
    projected = float(np.linalg.norm(path[1] - path[0]))
    if not length or not projected:
        return "solid"
    # Collections apply the stroke width a second time when scale_dashes is on.
    unit = px if rcParams["lines.scale_dashes"] else ax.figure.dpi / 72
    fractions = np.asarray(pattern) * (px / length)
    cycle = float(fractions.sum())
    if not math.isfinite(cycle) or cycle <= 0 or fractions[0] >= 1:
        return "solid"
    if "perspective" in camera:
        start, end = chartperspective.homogeneous(ax, camera, segment)[:, 2]
        near, far = camera["perspective"]["clip"]
        # A straight edge remains straight, but a position t along it projects
        # to t*w1/((1-t)*w0+t*w1). Vary the lengths within each cycle accordingly.
        # Keep a compact repeating pattern for subpixel cycles and clipped edges.
        if (
            near <= start <= far
            and near <= end <= far
            and not math.isclose(start, end)
            and cycle >= len(pattern) / 4096
        ):
            stops = np.cumsum(np.tile(fractions, math.ceil(1 / cycle)))
            stops = stops[stops < 1]
            distances = stops * end / (start + stops * (end - start))
            fractions = np.diff(np.r_[0, distances, 1])
            if len(fractions) % 2:
                fractions = np.append(fractions, cycle)
    return (0, (fractions * (projected / unit)).tolist())


def _projected_grid(placement, basis, levels, floor):
    """Interior major ticks only. The opposing faces exchange places on orbit."""
    faces = placement["faces"]
    xs, ys, zs = ([f for f in axis if 0 < f < 1] for axis in levels)
    primary, depth = [], []
    if "floor" in faces:
        primary.extend(((x, floor, 0), (x, floor, 1)) for x in xs)
        if placement["depth"]:
            depth.extend(((0, floor, z), (1, floor, z)) for z in zs)
    for name, view in (("side", "back"), ("opposite", "front")):
        if name in faces:
            side = _face_position(basis, 0, view)
            primary.extend(((side, y, 0), (side, y, 1)) for y in ys)
            if placement["depth"]:
                depth.extend(((side, 0, z), (side, 1, z)) for z in zs)
    return primary, depth


def _waterfall_floor(basis):
    """The back XZ face and the outward screen direction of its X-axis ticks."""
    x, y, depth = basis
    normal = np.cross(x, depth)
    level = int(normal[2] * np.dot(normal, y) < 0)
    return level, _axis_screen_normal(x, -depth)


class SpatialGuides(Artist):
    """Draw plane guides from the same transform used for the plotted data."""

    def __init__(self, ax, projection, render_scale, *, plane=None):
        super().__init__()
        self.ax = ax
        self.spec = projection
        self.plane = plane
        self.scale = render_scale
        self.auto_order = 1
        self.front = []
        self.set_in_layout(False)

    def order_on_base(self):
        # The terrain image paints at zero. Its XY rulers lie at z=0 in
        # data space, behind the relief when seen from above. Keep any
        # user offset while moving the rulers around the image on orbit.
        order = -1 if _rear_xy_level(self.ax, self.spec["camera"]) == 0 else 1
        self.set_zorder(self.get_zorder() + order - self.auto_order)
        self.auto_order = order

    def draw(self, renderer):
        if not self.get_visible():
            return
        self.front = []
        ax, spec = self.ax, self.spec
        camera = spec["camera"]

        def coords(z):
            return _plane(ax, camera, z)

        def draw_part(artist):
            artist.set_figure(ax.figure)
            artist.set_clip_on(False)
            artist.draw(renderer)

        def project(vertices, *, closed=False):
            if "perspective" in camera:
                points = chartperspective.homogeneous(ax, camera, vertices)
                codes = None
                if closed:
                    points = np.vstack((points, points[0]))
                    codes = [Path.MOVETO, *([Path.LINETO] * (len(vertices) - 1)), Path.CLOSEPOLY]
                return chartperspective.projected_path(
                    points, codes, camera["perspective"]["clip"]
                ).vertices
            return np.array([coords(z).transform((x, y)) for x, y, z in vertices])

        def gridline(start, end, *, solid=False):
            points = project([start, end])
            if len(points):
                draw_part(
                    Line2D(
                        *points.T,
                        color="#808080" if solid else "#ADADAD",
                        linewidth=0.4 / self.scale,
                        linestyle="-" if solid else "--",
                        transform=IdentityTransform(),
                    )
                )

        def face(vertices, color, edge="#666666", width=0.55):
            points = project(vertices, closed=True)
            if len(points):
                draw_part(
                    Polygon(
                        points,
                        closed=True,
                        facecolor=color,
                        edgecolor=edge,
                        linewidth=width / self.scale,
                        transform=IdentityTransform(),
                    )
                )

        def ticks(dim, ordinate=ax, *, minor=False):
            axis = getattr(ordinate, dim + "axis")
            lo, hi = getattr(ordinate, "get_" + dim + "lim")()
            return [
                (v, (v - lo) / (hi - lo))
                for v in (axis.get_minorticklocs() if minor else axis.get_majorticklocs())
                if min(lo, hi) <= v <= max(lo, hi)
            ]

        def caption(pos, text, dx, dy, ha, va, *, font=None):
            if not np.all(np.isfinite(pos)):
                return
            label = Text(
                *pos,
                text=text,
                fontproperties=font,
                fontsize=font.get_size() if font else 10 / self.scale,
                horizontalalignment=ha,
                verticalalignment=va,
            )
            label.set_transform(
                offset_copy(
                    IdentityTransform(),
                    fig=ax.figure,
                    x=dx / self.scale,
                    y=dy / self.scale,
                    units="points",
                )
            )
            draw_part(label)

        placement = getattr(ax, "grid_projection", None)
        shared = getattr(ax, "shared_major_grid", False)
        pen = (
            ax.xaxis.get_major_ticks(1)[0].gridline
            if shared
            else getattr(ax, "spatial_z_grid", None)
        )

        def draw_grid(segments, *, depth=False):
            color = pen.get_color()
            if depth and not getattr(ax, "grid_color_edited", False):
                color = placement.get("depth_color", color)
            stroke = placement.get("dash_stroke") if placement else None
            styles = [pen.get_linestyle()]
            if stroke and (pattern := stroke["patterns"].get(pen.get_linestyle())):
                segments = list(segments)
                if self.plane is not None:
                    segments = [(b, a) for a, b in segments]
                paths = [project(segment) for segment in segments]
                styles = [
                    _projected_dashes(ax, camera, line, path, pen.get_linewidth(), pattern)
                    for line, path in zip(segments, paths, strict=True)
                ]
            else:
                paths = [project(segment) for segment in segments]
            if not paths:
                return
            lines = LineCollection(
                paths,
                colors=[color],
                linewidths=[pen.get_linewidth()],
                linestyles=styles,
                alpha=pen.get_alpha(),
                transform=IdentityTransform(),
                capstyle=stroke["capstyle"] if stroke else "butt",
            )
            lines.set_gid(self.get_gid() + ("-depth-grid" if depth else "-major-grid"))
            draw_part(lines)

        renderer.open_group("spatial_axes", gid=self.get_gid())
        try:
            if self.plane is not None:
                frame, color = self.plane
                z = frame.level
                grid_only = color == "none"
                if not grid_only:
                    face([(0, 0, z), (1, 0, z), (1, 1, z), (0, 1, z)], color)
                if placement:
                    if pen.get_visible():
                        draw_grid(
                            [
                                *(((x, 0, z), (x, 1, z)) for _, x in ticks("x") if 0 < x < 1),
                                *(((0, y, z), (1, y, z)) for _, y in ticks("y") if 0 < y < 1),
                            ]
                        )
                    return
                # Legacy panels without an explicit grid keep their original drawing.
                for _, x in ticks("x"):
                    if not grid_only or 0 < x < 1:
                        gridline((x, 0, z), (x, 1, z), solid=grid_only)
                for _, y in ticks("y"):
                    if not grid_only or 0 < y < 1:
                        gridline((0, y, z), (1, y, z), solid=grid_only)
                return
            if camera.get("base_xy_axes"):
                self._box_axes(camera, project, draw_part, ticks, caption)
                return
            back = _rear_xy_level(ax, camera)
            front = 1 - back
            near, far = coords(front), coords(back)
            right = getattr(ax, "spatial_ordinate", None)
            floor, x_direction = (
                _waterfall_floor(ax.spatial_basis) if right or placement else (0, None)
            )
            if faces := camera.get("back_planes"):
                self._draw_back_planes(faces, project, draw_part, ticks)
                self._box_axes(camera, project, draw_part, ticks, caption)
                return
            if camera.get("floor_plane") == "xy":
                face([(0, 0, back), (1, 0, back), (1, 1, back), (0, 1, back)], camera["floor"])
            elif camera["floor"] != "none" or not chartlooks.applies("bare_floor"):
                # The floor under two ordinates is a bare fill: its grid stops
                # short of the ends of the scale and no outline closes them.
                if right:
                    unedged = chartlooks.applies("bare_floor")
                else:
                    # 坐标轴边线由来源指定时，底面自身不描边，框线只有那几条轴线。
                    # 有侧墙或背景面的盒子，Origin 照画底面与墙的交线。
                    unedged = (
                        camera["floor"] != "none"
                        and "axis_edges" in camera
                        and not (camera.get("side_wall") or camera.get("planes"))
                        and chartlooks.applies("unedged_floor")
                    )
                face(
                    [(0, floor, front), (1, floor, front), (1, floor, back), (0, floor, back)],
                    camera["floor"],
                    **({"edge": "none"} if unedged else {}),
                )
            elif camera.get("floor_axes", {}).get("frame"):
                # An enabled plane keeps its border with no fill, in the same
                # pen as the other frame edges.
                face(
                    [(0, floor, front), (1, floor, front), (1, floor, back), (0, floor, back)],
                    "none",
                    edge="black",
                    width=0.5,
                )
            if camera.get("side_wall"):
                # The unfilled wall behind the ordinate still shows its border.
                x = _face_position(ax.spatial_basis, 0, "back")
                face([(x, 0, front), (x, 0, back), (x, 1, back), (x, 1, front)], "none")
            if pen is not None and pen.get_visible():
                dimensions = getattr(ax, "spatial_grid_dimensions", "xyz") if shared else "z"
                levels = [[f for _, f in ticks(dim)] if dim in dimensions else [] for dim in "xy"]
                levels.append([f for _, f in _depth_ticks(ax, spec)])
                if placement:
                    segments, depth = _projected_grid(placement, ax.spatial_basis, levels, floor)
                    draw_grid(depth, depth=True)
                elif "z_grid_faces" in camera:
                    rear = [_face_position(ax.spatial_basis, i, "back") for i in range(2)]
                    segments = []
                    for plane in camera["z_grid_faces"]:
                        moving = "xy".index(plane[0])
                        for height in levels[2]:
                            if not 0 < height < 1:
                                continue
                            line = np.tile([*rear, height], (2, 1))
                            line[:, moving] = [0, 1]
                            segments.append(line)
                elif floor_axes := camera.get("floor_axes"):
                    segments = []
                    if "x" in floor_axes["grid"]:
                        segments.extend(((x, 0, 0), (x, 0, 1)) for x in levels[0])
                    if "z" in floor_axes["grid"]:
                        segments.extend(((0, 0, z), (1, 0, z)) for z in levels[2])
                else:
                    segments = _rear_grid(ax.spatial_basis, levels)
                draw_grid(segments)
            if "axis_edges" in camera or "floor_axes" in camera:
                self._box_axes(camera, project, draw_part, ticks, caption)
                return
            if right:
                first = coords(0)

                def edge(points, linewidth):
                    if len(points) and np.all(np.isfinite(points)):
                        draw_part(
                            Line2D(
                                *np.asarray(points).T,
                                color="black",
                                linewidth=linewidth / self.scale,
                                transform=IdentityTransform(),
                            )
                        )

                if not placement:
                    for side in (0, 1):
                        for _, y in ticks("y"):
                            if 0 < y < 1:
                                gridline((side, y, front), (side, y, back), solid=True)
                    for _, x in ticks("x"):
                        gridline((x, floor, front), (x, floor, back), solid=True)
                # 来源存了正面刻度长度时按它画：刻度与文字间距同普通直角坐标轴。
                front_ticks = camera.get("front_ticks")
                for dim, owner, side in (("x", ax, 0), ("y", ax, 0), ("y", right, 1)):
                    axis = getattr(owner, dim + "axis")
                    # 这些数字按数值直接写；换算单位的轴在这里照除。
                    units = getattr(axis, "_tavotto_label_units", None)
                    divisor = units.args[0] if units else 1
                    direction = x_direction if dim == "x" else np.array([1 if side else -1, 0])
                    ends = [(0, floor), (1, floor)] if dim == "x" else [(side, 0), (side, 1)]
                    edge(project([(*point, 0) for point in ends]), 1.25)
                    for minor in (True, False):
                        tick = (axis.get_minor_ticks(1) if minor else axis.get_major_ticks(1))[0]
                        length = tick.tick1line.get_markersize() if minor else 6 / self.scale
                        if front_ticks and not minor:
                            length = front_ticks["length"] / self.scale
                        for v, level in ticks(dim, owner, minor=minor):
                            pos = first.transform((level, floor) if dim == "x" else (side, level))
                            end = pos + direction * length * ax.figure.dpi / 72
                            edge([pos, end], 1.25)
                            if not minor:
                                label = tick.label2 if side else tick.label1
                                ha = ("right", "center", "left")[int(direction[0]) + 1]
                                va = ("top", "center", "bottom")[int(direction[1]) + 1]
                                dx, dy = direction * (length * self.scale + 3)
                                if front_ticks:
                                    dx, dy = _front_label_offset(label, dim, side, front_ticks)
                                    va = "baseline"
                                caption(
                                    pos,
                                    f"{v / divisor:g}",
                                    dx,
                                    dy,
                                    ha,
                                    va,
                                    font=label.get_fontproperties(),
                                )
            else:
                for v, x in ticks("x"):
                    caption(near.transform((x, 0)), f"{v:g}", 0, -3, "center", "top")
                for v, y in ticks("y"):
                    caption(far.transform((1, y)), f"{v:g}", 3, 0, "left", "center")
            if not camera.get("depth_labels", True):
                return
            for z, fraction in _depth_ticks(ax, spec):
                caption(
                    coords(fraction).transform((1, 0)),
                    f"{z:g}",
                    0,
                    -4,
                    "center",
                    "top",
                )
        finally:
            renderer.close_group("spatial_axes")

    def _draw_back_planes(self, faces, project, draw_part, ticks):
        """Paint each selected rear face and its two independently styled grid directions."""
        ax, spec = self.ax, self.spec
        rear = [_face_position(ax.spatial_basis, dim, "back") for dim in range(3)]
        for name, color in faces.items():
            a, b = ("xyz".index(c) for c in name)
            vertices = np.tile(rear, (4, 1))
            vertices[:, a], vertices[:, b] = [0, 1, 1, 0], [0, 0, 1, 1]
            draw_part(
                Polygon(
                    project(vertices, closed=True),
                    closed=True,
                    facecolor=color,
                    edgecolor="black",
                    linewidth=1 / self.scale,
                    transform=IdentityTransform(),
                )
            )
            for dim, other in ((a, b), (b, a)):
                if dim == 2:
                    pen = getattr(ax, "spatial_z_grid", None)
                    levels = (level for _, level in _depth_ticks(ax, spec))
                else:
                    pen = (ax.xaxis, ax.yaxis)[dim].get_major_ticks(1)[0].gridline
                    levels = (level for _, level in ticks("xy"[dim]))
                if pen is None or not pen.get_visible():
                    continue
                segments = []
                for level in levels:
                    if 0 < level < 1:
                        line = np.tile(rear, (2, 1)).astype(float)
                        line[:, dim], line[:, other] = level, [0, 1]
                        segments.append(project(line))
                draw_part(
                    LineCollection(
                        segments,
                        colors=[pen.get_color()],
                        linewidths=[pen.get_linewidth()],
                        linestyles=[pen.get_linestyle()],
                        transform=IdentityTransform(),
                    )
                )

    def _box_axes(self, camera, project, draw_part, ticks, caption):
        ax = self.ax
        basis = ax.spatial_basis
        rear = [_face_position(basis, dim, "back") for dim in range(3)]
        frame, axes, marks = [], [], []
        axis_pens, mark_pens = [], []
        # 矩阵直方图的零高格子铺满底面，把前沿两条轴线盖掉一半；Origin 里轴线在上。
        covered = any(bar.cell_grid for bar in ax.volume_bars)

        def add_mark(segment, tick):
            marks.append(segment)
            line = tick.tick1line
            mark_pens.append((line.get_markeredgecolor(), line.get_markeredgewidth()))

        floor = camera.get("floor_axes")
        if camera.get("base_xy_axes"):
            scales = [(dim, ["front", 0], self.spec) for dim in (0, 1)]
        elif floor:
            scales = [
                (dim, [0, side] if dim == 0 else [side, 0], self.spec)
                for dim in (0, 2)
                for side, components in enumerate(floor["xyz"[dim]])
                if components != "none"
            ]
        else:
            scales = [(dim, sides, self.spec) for dim, sides in enumerate(camera["axis_edges"])]
        if secondary := self.spec.get("secondary_z"):
            scales.append((2, secondary["sides"], secondary))
        projected_boxes = {}
        for scale_index, (dim, sides, scale) in enumerate(scales):
            others = [i for i in range(3) if i != dim]
            active = [_face_position(basis, i, s) for i, s in zip(others, sides, strict=True)]
            if camera.get("base_xy_axes") and abs(basis[1 - dim, 2]) < 1e-12:
                active[0] = 0
            components = floor["xyz"[dim]][sides[1 if dim == 0 else 0]] if floor else "both"
            axis = ax.scale_axis(dim)
            ruling = getattr(
                getattr(ax, "xyz"[dim] + "axis", None), "_tavotto_projected_line", None
            )
            faces = camera.get("spatial_ticks", {}).get("edges")
            if faces:
                components, opposite = faces[dim]
                edges = [active]
                if opposite == "line":
                    edges.append([active[0], 1 - active[1]])
            elif "back_planes" in camera:
                # The depth scale is hidden. X and Y draw over the panel perimeter.
                edges = [active] if dim < 2 else []
            elif floor or camera.get("base_xy_axes"):
                edges = [active] if components != "labels" else []
            elif scale is self.spec and "z_grid_faces" not in camera:
                edges = [[0, 0], [0, 1], [1, 0], [1, 1]]
            else:
                edges = [active]
            for side in edges:
                if (
                    not faces
                    and side != active
                    and all(value != rear[i] for i, value in zip(others, side, strict=True))
                ):
                    continue
                edge = np.insert(np.array([side, side], float), dim, [0.0, 1.0], axis=1)
                line = project(edge)
                if len(line):
                    if side == active or faces:
                        pen = (
                            (ruling.get_color(), ruling.get_linewidth())
                            if ruling is not None
                            else ("black", 1 / self.scale)
                        )
                        # 只提前沿的底边：它在全部柱体之前，画到上面不会穿过任何一根。
                        if (
                            covered
                            and dim < 2
                            and side[1] == 0 == rear[2]
                            and side[0] != rear[1 - dim]
                            and chartlooks.applies("front_rules")
                        ):
                            self.front.append((line, pen))
                        else:
                            axes.append(line)
                            axis_pens.append(pen)
                    else:
                        frame.append(line)
            if faces and components == "line":
                continue
            midpoint = np.insert(np.array(active, float), dim, 0.5)
            outward = _axis_screen_normal(basis[dim], (midpoint - 0.5) @ basis)
            tick = axis.get_major_ticks(1)[0]
            if dim == 2:
                if "back_planes" in camera and not camera.get("depth_labels", True):
                    continue
                tickset = _depth_ticks(ax, scale)
            else:
                tickset = ticks("xy"[dim])
            if style := camera.get("spatial_ticks"):
                plane = chartplanetext.AxisPlane(ax, camera, dim, sides, midpoint, outward)
                length, inward, outward_mark = _plane_tick_style(axis, style, self.scale)
                font = tick.label1.get_fontproperties()
                # The host Axis supplies locators but does not paint Cartesian
                # labels. Keep the actual projected glyph boxes for the common
                # tick inspector and its canvas hit targets, including after rotation.
                # Both depth edges use the same pen and type. Their labels
                # belong to the TickSet that owns the positions on that edge.
                owner = _depth_axis(ax, scale) if isinstance(axis, _DepthAxis) else axis
                boxes = projected_boxes.setdefault(owner, [])
                locators = isinstance(owner, _DepthAxis) or (
                    dim < 2 and "minor" in style and style["labels"] == "auto_numeric"
                )
                props = chartmodel.spatial_tick_properties(self.spec, "xyz"[dim])
                if not tick.tick1line.get_visible():
                    props.difference_update(("direction", "length", "width", "mark_color"))
                if not axis.get_minor_ticks(1)[0].tick1line.get_visible():
                    props.difference_update(("minor_length", "minor_width", "minor_mark_color"))
                owner._tavotto_projected_tick_boxes = (
                    self,
                    boxes,
                    locators,
                    props if owner is axis else set(),
                )
                figure_coords = ax.figure.transFigure.inverted()
                for fraction, start, stop in _minor_arms(camera, dim, axis, ticks, scale):
                    centre = midpoint.copy()
                    centre[dim] = fraction
                    segment = project(
                        [centre - plane.mark_out * start, centre + plane.mark_out * stop]
                    )
                    if components != "labels" and len(segment):
                        add_mark(segment, axis.get_minor_ticks(1)[0])
                labels = _scale_labels(ax, camera, dim, [v for v, _ in tickset], scale)
                for index, ((_, level), label) in enumerate(zip(tickset, labels, strict=True)):
                    midpoint[dim] = level
                    segment = project(
                        [
                            midpoint - plane.mark_out * length * inward,
                            midpoint + plane.mark_out * length * outward_mark,
                        ]
                    )
                    if (
                        components != "labels"
                        and length
                        and (inward or outward_mark)
                        and len(segment)
                    ):
                        add_mark(segment, tick)
                    if components == "line":
                        continue
                    path = plane.tick(
                        label, font, midpoint, length, outward_mark, tick.label1.get_rotation()
                    )
                    if len(path.vertices):
                        bb = path.get_extents().transformed(figure_coords)
                        if bb.width > 0 and bb.height > 0 and np.isfinite(bb.extents).all():
                            boxes.append(bb)
                    ink = PathPatch(
                        path,
                        transform=IdentityTransform(),
                        linewidth=0,
                        facecolor=tick.label1.get_color(),
                    )
                    ink.set_gid(f"{self.get_gid()}-scale-{scale_index}-label-{index}")
                    draw_part(ink)
                continue
            for value, level in tickset:
                midpoint[dim] = level
                pixel = project([midpoint])
                if not len(pixel):
                    continue
                pos = pixel[0]
                length = tick.tick1line.get_markersize()
                end = pos + outward * length * ax.figure.dpi / 72
                marks.append([pos, end])
                mark_pens.append(("black", 1 / self.scale))
                dx, dy = outward * (length * self.scale + 3)
                text = f"{value:g}"
                if dim < 2 and "secondary_z" in self.spec:
                    text = axis.get_major_formatter()(value) or text
                caption(
                    pos,
                    text,
                    dx,
                    dy,
                    ("right", "center", "left")[int(outward[0]) + 1],
                    ("top", "center", "bottom")[int(outward[1]) + 1],
                    font=tick.label1.get_fontproperties(),
                )
        box_ink = "black" if frame and chartlooks.applies("box_ink") else "#808080"
        for suffix, lines, pens in (
            # 页面上六条框棱是半磅黑线（按墨量量得五页一致），不是网格的灰
            ("box", frame, [(box_ink, 0.5 / self.scale)]),
            ("axes", axes, axis_pens),
            ("ticks", marks, mark_pens),
        ):
            if not lines:
                continue
            colors, widths = zip(*pens, strict=True)
            collection = LineCollection(
                lines,
                colors=colors,
                linewidths=widths,
                capstyle="round" if suffix != "box" else "butt",
                transform=IdentityTransform(),
            )
            collection.set_gid(self.get_gid() + "-" + suffix)
            draw_part(collection)


class _FrontRules(Artist):
    """前沿轴线的第二层：导线整体画在数据之下，这两条要压在底面格子上。"""

    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.set_in_layout(False)

    def draw(self, renderer):
        if not self.get_visible() or not self.owner.front:
            return
        lines, pens = zip(*self.owner.front, strict=True)
        colors, widths = zip(*pens, strict=True)
        collection = LineCollection(
            lines,
            colors=colors,
            linewidths=widths,
            capstyle="round",
            transform=IdentityTransform(),
        )
        collection.set_figure(self.figure)
        collection.set_clip_on(False)
        collection.set_gid(self.owner.get_gid() + "-front")
        collection.draw(renderer)


class _ScreenTitle(Text):
    """A screen-facing title whose glyphs follow the camera like all other 3D lettering.

    Origin prints it at its point size times the perspective magnification, which
    already sets the gap and the offsets. The stored size stays the edited one.
    """

    nominal_size = None

    @contextmanager
    def _printed(self):
        coords = self.get_transform()
        factor = coords.magnification()
        if factor == 1 or not chartlooks.applies("title_perspective"):
            yield
            return
        font = self.get_fontproperties()
        self.nominal_size = font.get_size()
        font.set_size(self.nominal_size * factor)
        try:
            yield
        finally:
            font.set_size(self.nominal_size)
            self.nominal_size = None

    def draw(self, renderer):
        with self._printed():
            super().draw(renderer)

    def get_window_extent(self, renderer=None, dpi=None):
        with self._printed():
            return super().get_window_extent(renderer, dpi)


class _TitlePosition(Affine2DBase):
    """Place ordinary Text at the world midpoint of its own projected axis edge."""

    def __init__(self, ax, camera, title, spec, scale):
        super().__init__()
        self.ax, self.camera, self.title, self.spec, self.scale = ax, camera, title, spec, scale
        self.set_children(ax.bbox)

    def magnification(self):
        """How much the camera enlarges lettering at this title's axis."""
        return self._frame(sizing=True)

    def _frame(self, *, sizing=False):
        spec = self.spec
        axis = "xyz".index(spec["axis"])
        basis = self.ax.spatial_basis
        transverse = [i for i in range(3) if i != axis]
        sides = [
            _face_position(basis, i, side)
            for i, side in zip(transverse, spec["sides"], strict=True)
        ]
        centre = np.insert(np.asarray(sides, dtype=float), axis, 0.5)
        # The lower X title and its drag frame belong to the same rotating
        # edge as the X ticks and the shaded worksheet floor.
        follows_floor = (
            axis == 0 and spec["sides"] == [0, 0] and hasattr(self.ax, "spatial_ordinate")
        )
        if follows_floor:
            centre[1], normal = _waterfall_floor(basis)
        mid = _plane(self.ax, self.camera, centre[2]).transform(centre[:2])
        eye = (centre - 0.5) @ basis
        tangent = basis[axis] / np.linalg.norm(basis[axis])
        # Origin chooses the side from the viewing rotation before applying perspective.
        if not follows_floor:
            normal = _axis_screen_normal(tangent, eye)
        magnification = 1.0
        along_axis = tangent[:2]
        if perspective := self.camera.get("perspective"):
            distance = perspective["distance"]
            depth = distance - eye[2]
            if perspective["clip"][0] <= depth <= perspective["clip"][1]:
                magnification = (distance - 0.5) / depth
                along_axis = tangent[:2] + eye[:2] * tangent[2] / depth
        if sizing:
            return magnification
        gap = spec["tick_gap"] / self.scale
        edges = self.camera.get("spatial_ticks", {}).get("edges")
        # Use the stored spacing until the worksheet's scale is installed.
        if (
            edges
            and edges[axis][0] == "both"
            and isinstance(
                self.ax.xaxis.get_major_formatter(),
                (
                    chartplanetext.NumericScaleLabels,
                    chartplanetext.FixedScaleLabels,
                    DividedLabels,
                ),
            )
        ):
            gap = _tick_clearance(self.ax, self.camera, spec, centre, self.scale)
        elif size := spec.get("tick_fontsize"):
            if axis == 2:
                scale = self.ax.depth_projection
                if (secondary := scale.get("secondary_z")) and secondary["sides"] == spec["sides"]:
                    scale = secondary
                ticks = _depth_values(self.ax, scale)
            else:
                dim = spec["axis"]
                owner = self.ax
                if dim == "y" and spec["sides"] == [1, 0]:
                    owner = getattr(self.ax, "spatial_ordinate", owner)
                lo, hi = sorted(getattr(owner, "get_" + dim + "lim")())
                ticks = [
                    v for v in getattr(owner, dim + "axis").get_majorticklocs() if lo <= v <= hi
                ]
            # Approximate printed numeric tick widths in em. The axis-format omission
            # remains until native tick formatting and font metrics are both available.
            units = None
            if axis != 2:
                units = getattr(getattr(owner, dim + "axis"), "_tavotto_label_units", None)
            divisor = units.args[0] if units else 1
            widest = max((len(f"{v / divisor:g}") for v in ticks), default=0)
            gap += widest * 0.556 * size / self.scale
        em = getattr(self.title, "nominal_size", None) or self.title.get_fontsize()
        scale = magnification * self.ax.figure.dpi / 72
        origin = mid + normal * (gap + em / 2) * scale
        basis = np.column_stack((normal, along_axis)) * (em * scale)
        return origin, basis

    def get_matrix(self):
        origin, basis = self._frame()
        matrix = np.eye(3)
        if np.linalg.matrix_rank(basis) == 2:
            matrix[:2, :2] = basis
            matrix[:2, 2] = origin
        else:
            # Seen end-on, one native direction can disappear. Keep the imported
            # anchor and the common editor's two screen directions available.
            screen_unit = self.ax.figure.dpi / 72
            matrix[:2, :2] *= screen_unit
            matrix[:2, 2] = origin + (basis - matrix[:2, :2]) @ self.spec["offset_em"]
        return matrix

    def inverted(self):
        # The font, limits and view may all have changed since the previous drag.
        return Affine2D(self.get_matrix()).inverted()

    def native_offsets(self):
        position = self.title.get_position()
        origin, basis = self._frame()
        if np.linalg.matrix_rank(basis) < 2:
            original = np.asarray(self.spec["offset_em"])
            delta = self.transform(position) - (origin + basis @ original)
            solution = np.linalg.lstsq(basis, delta, rcond=None)[0]
            if not np.allclose(basis @ solution, delta, rtol=0, atol=1e-8):
                return None
            position = original + solution
        return [float(v) for v in position]


def _minor_arms(camera, dim, axis, ticks, depth):
    minor = camera["spatial_ticks"].get("minor", {})
    if dim < 2 and (minor or "back_planes" in camera):
        levels = (fraction for _, fraction in ticks("xy"[dim], minor=True))
    elif dim == 2 and isinstance(axis, _DepthAxis):
        positions = _depth_axis(axis.axes, depth)
        low, high = positions.get_view_interval()
        levels = ((v - low) / (high - low) for v in positions.get_minorticklocs())
    elif dim == 2 and minor.get("depth_count"):
        # Header-bound depth scales keep their own native subdivision counts.
        low, high = depth["limits"]
        step = depth["step"]
        divisions = minor["depth_count"] + 1
        levels = (
            (k * step - low + step * (i / divisions)) / (high - low)
            for k in range(math.floor(low / step), math.ceil(high / step))
            for i in range(1, divisions)
        )
    else:
        return
    arm, inside, outside = _tick_arms(axis.get_minor_ticks(1)[0])
    if arm and (inside or outside):
        for fraction in levels:
            if -1e-12 <= fraction <= 1 + 1e-12:
                yield min(1, max(0, fraction)), arm * inside, arm * outside


def _tick_arms(tick):
    direction = tick.get_tickdir()
    length = tick.tick1line.get_markersize() / chartmodel.tick_mark_arms(direction)
    if not tick.tick1line.get_visible():
        return length, False, False
    return length, direction in ("in", "inout"), direction in ("out", "inout")


def _plane_tick_style(axis, style, scale):
    length, inside, outside = _tick_arms(axis.get_major_ticks(1)[0])
    if not length and not (style["inward"] or style["outward"]):
        return style["length"] / scale, False, False
    return length, inside, outside


def _scale_labels(ax, camera, dim, values, depth):
    formatter = ax.scale_axis(dim).get_major_formatter()
    if dim == 2 and isinstance(formatter, chartplanetext.NumericScaleLabels):
        if isinstance(owner := _depth_axis(ax, depth), _DepthAxis):
            formatter = owner.get_major_formatter()
    if isinstance(formatter, DividedLabels):  # 换算单位的外壳，只套在平面两轴上
        return formatter.format_ticks(values)
    if isinstance(formatter, (chartplanetext.NumericScaleLabels, chartplanetext.FixedScaleLabels)):
        if (
            dim < 2
            or isinstance(ax.scale_axis(dim), _DepthAxis)
            or isinstance(formatter, chartplanetext.FixedScaleLabels)
        ):
            return formatter.format_ticks(values)
        # Two depth edges can share a TickSet but have different native
        # intervals. Automatic precision follows each edge's actual step.
        spec = chartplanetext.numeric_spec(depth["step"])
        return [format(value or 0.0, spec) for value in values]
    return [_spatial_tick_text(ax, camera, dim, v) for v in values]


def _spatial_tick_text(ax, camera, dim, value):
    floor = camera.get("floor_axes", {})
    if dim == 2 and "headers" in floor:
        row = round(value)
        if not math.isclose(row, value, rel_tol=0, abs_tol=math.ulp(value)) or not 1 <= row <= len(
            floor["headers"]
        ):
            return ""
        entry = floor["headers"][row - 1]
        return ax.spatial_metadata.get(entry["column"], {}).get("label") or entry["fallback"]
    source = floor.get("x_labels", camera["spatial_ticks"]["labels"])
    if source == "degrees_minutes":
        degrees, minutes = divmod(math.floor(abs(value) * 60 + 0.5), 60)
        return f"{'-' if value < 0 else ''}{degrees}°{minutes:02d}′"
    if dim < 2 and source == "worksheet":
        formatter = (ax.xaxis, ax.yaxis)[dim].get_major_formatter()
        text = formatter(value)
        if text or floor or (dim == 0 and "back_planes" in camera):
            return text
        # A category axis has no label past its last category.
        if getattr(formatter, "_tavotto_categories", False) and chartlooks.applies(
            "blank_category_ends"
        ):
            return text
        return f"{value:g}"
    return f"{value:g}"


def _tick_clearance(ax, camera, spec, centre, render_scale):
    """Use the live tick arms and formatted glyph widths for the title offset."""
    dim = "xyz".index(spec["axis"])
    sides = spec["sides"]
    style = camera["spatial_ticks"]
    axis = ax.scale_axis(dim)
    tick_font = axis.get_major_ticks(1)[0].label1.get_fontproperties().copy()
    scale = ax.depth_projection
    if dim == 2:
        if (secondary := scale.get("secondary_z")) and sides == secondary["sides"]:
            scale = secondary
        ticks = _depth_values(ax, scale)
    else:
        low, high = sorted(getattr(ax, "get_" + spec["axis"] + "lim")())
        ticks = [v for v in axis.get_majorticklocs() if low <= v <= high]
    labels = _scale_labels(ax, camera, dim, ticks, scale)
    if (floor := camera.get("floor_axes")) and floor["xyz"[dim]][int(centre[2 - dim])] in (
        "none",
        "line",
    ):
        labels = []
    widest = max((chartplanetext.advance(text, tick_font) for text in labels), default=0)
    length, _, outward = _plane_tick_style(axis, style, render_scale)
    return (
        chartplanetext.AxisPlane.label_gap(length, outward) + length / 2 + 2 / render_scale + widest
    )


def _plane_title_frame(ax, camera, spec, title, render_scale):
    dim = "xyz".index(spec["axis"])
    sides = spec["sides"]
    other = [i for i in range(3) if i != dim]
    active = [_face_position(ax.spatial_basis, i, s) for i, s in zip(other, sides, strict=True)]
    centre = np.insert(np.array(active, float), dim, 0.5)
    screen_normal = _axis_screen_normal(ax.spatial_basis[dim], (centre - 0.5) @ ax.spatial_basis)
    plane = chartplanetext.AxisPlane(ax, camera, dim, sides, centre, screen_normal)
    clearance = _tick_clearance(ax, camera, spec, centre, render_scale) + title.get_fontsize() / 2
    return plane, centre + clearance * plane.mark_out


def add_titles(ax, camera, titles, metadata, scale):
    artists = []
    for spec in titles:
        caption = chartmodel.caption_part(spec.get("worksheet_label", spec["text"]), metadata)
        if "column" in spec:
            caption = metadata.get(spec["column"], {}).get(spec["header"], "") or caption
            if spec["header"] == "comment" and caption:
                caption = caption.splitlines()[0]
        if "orientation" in spec:
            title = chartplanetext.PlaneTitle(
                *spec["offset_em"],
                caption,
                ha="center",
                va="center",
                rotation=spec["rotation"],
                fontsize=spec["fontsize"] / scale,
                visible=spec["visible"],
                parse_math=False,
            )
            title.spec = spec
            ax.add_artist(title)
            title.set_clip_on(False)
            title.set_transform(
                chartplanetext.TitlePosition(
                    title,
                    lambda item=spec, artist=title: _plane_title_frame(
                        ax, camera, item, artist, scale
                    ),
                )
            )
            artists.append(title)
            continue
        title = ax.text(
            *spec["offset_em"],
            caption,
            ha="center",
            va="center",
            rotation=spec["rotation"],
            fontsize=spec["fontsize"] / scale,
            visible=spec["visible"],
            parse_math=False,
        )
        title.set_transform(_TitlePosition(ax, camera, title, spec, scale))
        if "perspective" in camera:
            title.__class__ = _ScreenTitle
        artists.append(title)
    return artists
