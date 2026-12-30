"""Text and tick geometry in a Cartesian axis plane of the shared renderer."""

from functools import lru_cache, partial

import numpy as np
from matplotlib import cbook
from matplotlib.patches import PathPatch
from matplotlib.path import Path
from matplotlib.text import Text
from matplotlib.textpath import TextToPath
from matplotlib.ticker import FixedLocator, FormatStrFormatter, Formatter, MultipleLocator
from matplotlib.transforms import Affine2D, Bbox, IdentityTransform, Transform

from . import chartbars, chartperspective, pathgeom


def _decimals(value):
    return len(f"{value:.8f}".partition(".")[2].rstrip("0"))


def numeric_spec(step):
    """Format a whole scale consistently, including zero and integer-valued ticks."""
    if not 1e-7 <= step <= 1e7:
        return ".2E"
    return f".{_decimals(step)}f"


class FixedScaleLabels(FormatStrFormatter):
    """Printed decimal labels for projected scales and colour scales."""

    def __init__(self, fmt, *, minus="-", divisor=1.0):
        super().__init__(fmt)
        self.minus = minus
        self.divisor = divisor

    def __call__(self, value, pos=None):
        spec = {"mode": "fixed", "digits": int(self.fmt[2:-1])}
        return chartbars.format_row_number(value / self.divisor, spec).replace("-", self.minus)


class NumericScaleLabels(Formatter):
    """Use the live major locator, including changes made by the common tick inspector."""

    _tavotto_fixed_formatter = FixedScaleLabels
    spec = "g"

    def __init__(self, divisor=1.0):
        self.divisor = divisor
        if divisor != 1:
            # 改成固定小数位后除数照用。
            self._tavotto_fixed_formatter = partial(FixedScaleLabels, divisor=divisor)

    def set_locs(self, locs):
        super().set_locs(locs)
        # 换算单位的外壳给的是只记范围的替身轴，没有定位器。
        locator = getattr(self.axis, "get_major_locator", lambda: None)()
        # Measure a regular locator at zero: subtracting tiny increments at
        # a large axis offset loses the very digits this formatter displays.
        positions = locator.tick_values(0, 0) if isinstance(locator, MultipleLocator) else locs
        intervals = np.diff(np.unique(positions))
        limits = self.axis.get_view_interval()
        step = float(np.median(intervals)) if intervals.size else abs(limits[1] - limits[0])
        step /= abs(self.divisor)
        self.spec = numeric_spec(step)
        if isinstance(locator, FixedLocator) and len(locs) and self.spec.endswith("f"):
            # A manual list can start at 1.25 even when adjacent ticks are one unit apart.
            places = (_decimals(loc / self.divisor) for loc in locs)
            self.spec = f".{max(_decimals(step), *places)}f"

    def __call__(self, value, pos=None):
        return format(value / self.divisor or 0.0, self.spec)


@lru_cache(maxsize=256)
def advance(text, font):
    return TextToPath().get_text_width_height_descent(text, font, False)[0]


@lru_cache(maxsize=256)
def _line(text, font):
    """A literal line at its requested point size, including its advance and bearings."""
    layout = TextToPath()
    vertices, codes = layout.get_text_path(font, text, ismath=False)
    path = Path(np.asarray(vertices).reshape(-1, 2), codes)
    return Affine2D().scale(font.get_size() / layout.FONT_SCALE).transform_path(path), advance(
        text, font
    )


class AxisPlane:
    def __init__(self, ax, camera, dim, sides, centre, screen_normal):
        self.ax, self.camera = ax, camera
        basis = ax.spatial_basis
        other = (
            2 - dim
            if "floor_axes" in camera
            # A fixed second side can take the place of the front face.
            else [i for i in range(3) if i != dim][0 if sides[0] == "front" else 1]
        )
        # Measure nominal printed points on the camera's reference plane.
        w, h = ax.bbox.size / np.asarray(camera["extent"])
        unit = ax.figure.dpi / (72 * min(w, h))
        if perspective := camera.get("perspective"):
            unit *= 1 - 0.5 / perspective["distance"]
        directions = np.diag(unit / np.linalg.norm(basis, axis=1))
        self.screen_frame = unit * np.linalg.inv(basis)[:2]
        self.screen_normal = screen_normal
        self.along = directions[dim]
        self.out = directions[other] * (1 if centre[other] else -1)
        self.mark_out = (
            self.out
            if camera["spatial_ticks"]["marks_in_plane"]
            else screen_normal @ self.screen_frame
        )
        # Horizontal glyphs read towards screen right. On a title the top of
        # the glyph faces screen up. Both must present their front to the eye.
        right = 1 if basis[other, 0] >= 0 else -1
        up = 1 if basis[other, 1] >= 0 else -1
        det = basis[other, 0] * basis[dim, 1] - basis[other, 1] * basis[dim, 0]
        face = 1 if det >= 0 else -1
        self.tick_frame = np.array([right * directions[other], right * face * self.along])
        self.title_frame = np.array([-up * face * self.along, up * directions[other]])

    def project(self, xyz):
        points = chartperspective.scene_positions(self.ax, self.camera, np.asarray(xyz))
        clip = self.camera.get("perspective", {}).get("clip", [-np.inf, np.inf])
        return chartperspective.point_positions(points, clip)

    def outline(self, text, font, anchor, frame, *, align):
        paths = []
        lines = text.split("\n")
        em = font.get_size()
        for i, line in enumerate(lines):
            glyphs, width = _line(line, font.copy())
            if not len(glyphs.vertices):
                continue
            dx = -width * {"left": 0, "center": 0.5, "right": 1}[align]
            # A single uppercase line is centred on the axis tick. Descenders
            # extend below it, as in a line containing mixed case and digits.
            dy = ((len(lines) - 1) * 0.5 - i) * 1.2 * em - 0.36 * em
            local = Affine2D().translate(dx, dy).transform_path(glyphs)
            paths.append(self.project_path(local, anchor, frame))
        return Path.make_compound_path(*paths)

    def project_path(self, local, anchor, frame):
        world = anchor + local.vertices @ frame
        points = chartperspective.scene_positions(self.ax, self.camera, world)
        clip = self.camera.get("perspective", {}).get("clip", [-np.inf, np.inf])
        if np.all((points[:, 2] >= clip[0]) & (points[:, 2] <= clip[1])):
            return Path(points[:, :2] / points[:, 2:3], local.codes)
        else:
            # Clip straight contours rather than connecting curve control
            # points across the camera. This also handles an entire hidden word.
            flat = local.cleaned(curves=False, simplify=False)
            xyz = anchor + flat.vertices[:-1] @ frame
            points = chartperspective.scene_positions(self.ax, self.camera, xyz)
            return chartperspective.projected_path(points, flat.codes[:-1], clip)

    @staticmethod
    def label_gap(length, outward):
        """Distance from the axis edge to the tick label in printed points."""
        return length * (1.7 if outward else 1.1)

    def tick(self, text, font, anchor, length, outward, rotation):
        gap = self.label_gap(length, outward)
        anchor = anchor + self.mark_out * gap
        if rotation:
            angle = np.deg2rad(rotation)
            c, s = np.cos(angle), np.sin(angle)
            turn = np.array([[c, s], [-s, c]])
        if self.camera["spatial_ticks"]["labels_in_plane"]:
            alignment = "left" if np.dot(self.out, self.tick_frame[0]) > 0 else "right"
            frame = turn @ self.tick_frame if rotation else self.tick_frame
            return self.outline(text, font, anchor, frame, align=alignment)
        x, y = self.screen_normal
        if self.camera["spatial_ticks"]["marks_in_plane"]:
            # Screen-facing words touch the side of a slanted physical tick.
            projected = self.mark_out @ self.ax.spatial_basis
            if abs(projected[0]) > 1e-12 * np.linalg.norm(projected):
                x, y = np.sign(projected[0]), 0
        frame = self.screen_frame
        if rotation:
            # Screen-facing words attach at the nearest edge or corner in
            # their own frame. A physical label keeps the same end pinned.
            frame = turn @ frame
            normal = turn @ [x, y]
            # In native tenths a label at 16.0° still uses its edge centre,
            # at 16.1° it uses a corner. The same transition precedes 90°.
            edge = np.sin(np.deg2rad(16)) + 1e-12
            x, y = np.where(np.abs(normal) <= edge, 0, np.sign(normal))
        alignment = "left" if x > 0 else "right" if x < 0 else "center"
        anchor = anchor + frame[1] * y * font.get_size() / 2
        return self.outline(text, font, anchor, frame, align=alignment)


class TitlePosition(Transform):
    """Map the two editable native offsets (in em) through the current camera."""

    input_dims = output_dims = 2

    def __init__(self, title, frame):
        super().__init__()
        self.title, self.frame = title, frame

    def geometry(self):
        plane, origin = self.frame()
        steps = self.title.get_fontsize() * np.array([plane.out, plane.along])
        samples = np.vstack((origin + steps, origin))
        points = chartperspective.scene_positions(plane.ax, plane.camera, samples)
        matrix = np.vstack((points[:2] - points[2], points[2]))
        return plane, origin, steps, matrix

    def _mapping(self):
        plane, _, _, matrix = self.geometry()
        if np.linalg.matrix_rank(matrix) == 3:
            return matrix, False
        # An edge-on title still has a draggable handle. Native writeback can
        # represent only displacements along the surviving projected direction.
        offsets = self.title.spec["offset_em"]
        point = np.array([*offsets, 1.0]) @ matrix
        xy = point[:2] / point[2]
        unit = plane.ax.figure.dpi / 72
        fallback = np.diag([unit, unit, 1.0])
        fallback[2, :2] = xy - np.asarray(offsets) * unit
        return fallback, True

    def transform_non_affine(self, xy):
        matrix, _ = self._mapping()
        points = np.column_stack((xy, np.ones(len(xy)))) @ matrix
        return points[:, :2] / points[:, 2:3]

    def inverted(self):
        return chartperspective.InversePlane(np.linalg.inv(self._mapping()[0]), self)

    def native_offsets(self):
        offsets = self.title.get_position()
        if self._mapping()[1]:
            # Solve the two display equations without dividing through the
            # perspective denominator. Preserve the null component on replay.
            _, _, _, matrix = self.geometry()
            xy = self.transform(offsets)
            system = matrix[:, :2] - matrix[:, 2:3] * xy
            original = np.asarray(self.title.spec["offset_em"])
            residual = -system[2] - original @ system[:2]
            delta = np.linalg.lstsq(system[:2].T, residual, rcond=None)[0]
            if not np.allclose(delta @ system[:2], residual, atol=1e-8, rtol=0):
                return None
            offsets = original + delta
        return list(map(float, offsets))


class PlaneTitle(Text):
    """Keep one editable Text object and use the projected glyphs for print and picking."""

    def _projected_paths(self, renderer, *, background=False):
        coords = self.get_transform()
        plane, origin, steps, matrix = coords.geometry()
        position = self.get_position()
        world = origin + position @ steps
        frame = (
            plane.title_frame if self.spec["orientation"] == "axis_plane" else plane.screen_frame
        )
        pt = 1 / renderer.points_to_pixels(1)
        rotation = self.get_rotation()
        # Matplotlib owns line spacing, alignment and all editable text styles.
        # Project its local layout onto the native plane at the last step.
        _, lines, _ = self._get_layout(renderer)
        paths = []
        for text, _, *origin_xy in lines:
            # 3.10 stores x and y separately. 3.11 groups the baseline pair.
            x, y = origin_xy[0] if len(origin_xy) == 1 else origin_xy
            glyphs, _ = _line(text, self.get_fontproperties().copy())
            if len(glyphs.vertices):
                local = (
                    Affine2D().rotate_deg(rotation).translate(x * pt, y * pt).transform_path(glyphs)
                )
                paths.append(plane.project_path(local, world, frame))
        ink = Path.make_compound_path(*paths)
        face = None
        box = self.get_bbox_patch()
        if background and box is not None and box.get_visible():
            self.update_bbox_position_size(renderer)
            anchor = coords.transform(position)
            transform = box.get_transform() + Affine2D().translate(*-anchor).scale(pt)
            face = plane.project_path(transform.transform_path(box.get_path()), world, frame)
        if np.linalg.matrix_rank(matrix) < 3:
            shift = coords.transform(position) - plane.project([world])[0]
            if np.all(np.isfinite(shift)):
                move = Affine2D().translate(*shift)
                ink = move.transform_path(ink)
                if face is not None:
                    face = move.transform_path(face)
        return ink, face

    def draw(self, renderer):
        if not self.get_visible():
            return
        self._renderer = renderer
        path, face = self._projected_paths(renderer, background=True)
        renderer.open_group("text", gid=self.get_gid())
        try:
            if face is not None:
                box = PathPatch(face)
                box.update_from(self.get_bbox_patch())
                box.set_figure(self.figure)
                box.set_transform(IdentityTransform())
                box.draw(renderer)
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
                ink.draw(renderer)
        finally:
            renderer.close_group("text")
        self.stale = False

    def get_window_extent(self, renderer=None, dpi=None):
        if not self.get_visible():
            return Bbox.unit()
        fig = pathgeom.root_figure(self.figure)
        with cbook._setattr_cm(fig, dpi=fig.dpi if dpi is None else dpi):
            renderer = renderer or self._renderer or fig._get_renderer()
            path, _ = self._projected_paths(renderer)
            if len(path.vertices):
                return path.get_extents()
            x, y = self.get_transform().transform(self.get_position())
            return Bbox.from_bounds(x, y, 0, 0)
