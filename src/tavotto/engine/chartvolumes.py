"""Worksheet-bound solid columns for a Cartesian spatial axes."""

import math
from bisect import bisect_right

import numpy as np
from matplotlib.colors import to_rgb
from matplotlib.container import BarContainer
from matplotlib.patches import Rectangle
from matplotlib.path import Path
from matplotlib.transforms import IdentityTransform

from . import chartbars, chartlooks, chartmodel, chartperspective


class VolumeBar(Rectangle):
    """One selectable rectangle owns all visible faces of a floating interval."""

    def __init__(
        self,
        ax,
        x,
        y,
        z,
        height,
        steps,
        spec,
        fraction,
        group_offset,
        *,
        tallest,
        from_floor,
        row_plane=False,
        **style,
    ):
        self.shape = spec.get("shape", "box")
        self.tallest = tallest
        self.from_floor = from_floor
        self.row_plane = row_plane
        self.depth_width = spec.get("depth_width")
        self.cell_grid = spec.get("cell_grid")
        self.order = [0, 2, 1] if row_plane else [0, 1, 2]
        self.host = ax
        self.xcentre, self.ycentre = x, y
        self.steps = steps
        self.fraction = fraction
        self.group_offset = group_offset
        self.depth_scale = (
            ax.depth_projection["secondary_z"] if "depth_axis" in spec else ax.depth_projection
        )
        self.height_colors = spec.get("height_colors")
        self.svg_height_fills = None
        self.shading = spec.get("face_shading", ((1, 1),) * 3)
        self.seam = spec.get("face_inset", 0)
        camera = ax.depth_projection["camera"]
        self.bounds = (
            list(enumerate(chartperspective.volume_bounds(camera)[self.order]))
            if "clip_volume" in camera
            else []
        )
        self.lengths = np.linalg.norm(ax.depth_projection["camera"]["basis"], axis=1)[self.order]
        super().__init__((x, z), self.fraction, height, transform=IdentityTransform(), **style)

    def worksheet_interval(self):
        return self.xcentre, self.ycentre, self.get_y(), self.get_y() + self.get_height()

    def _pitch(self):
        if self.cell_grid or self.row_plane and self.depth_width is not None:
            return self.steps[0]
        return chartbars.footprint_pitch(
            self.steps,
            self.host.get_xlim(),
            self.depth_scale["limits"] if self.row_plane else self.host.get_ylim(),
            self.lengths,
        )

    def get_width(self):
        return self.fraction * self._pitch()

    def get_x(self):
        return self.xcentre - self.get_width() / 2

    def set_x(self, value):
        self.xcentre = value + self.get_width() / 2
        self.stale = True

    def set_width(self, value):
        pitch = self._pitch()
        if not pitch and value:
            raise ValueError("Positive column width requires distinct worksheet positions")
        self.xcentre = self.get_x() + value / 2
        if pitch:
            self.fraction = value / pitch
        self.stale = True

    def _bounds(self):
        ax = self.host
        limits = np.array([ax.get_xlim(), ax.get_ylim(), self.depth_scale["limits"]])[self.order]
        spans = limits[:, 1] - limits[:, 0]
        centre = (
            np.array([self.xcentre, self.ycentre, self.get_y() + self.get_height() / 2])
            - limits[:, 0]
        ) / spans
        side = self.lengths[0] * self.get_width() / abs(spans[0])
        centre[1] += self.group_offset * side / self.lengths[1]
        # The scene leaves a small seam between touching cuboids. At coincident
        # endpoints the signed Z extent still produces a selectable cap.
        dz = self.get_height() / spans[2]
        depth = (
            side if self.depth_width is None else self.depth_width / abs(spans[1]) * self.lengths[1]
        )
        if self.cell_grid:
            depth = (
                self.cell_grid.get("depth_fraction", 1)
                * self.steps[1]
                / abs(spans[1])
                * self.lengths[1]
            )
        sizes = (
            np.abs(np.array([side, depth, abs(dz) * self.lengths[2]]) - self.seam) / self.lengths
        )
        return centre, sizes / 2

    def _project(self, xyz):
        return chartperspective.scene_positions(
            self.host, self.host.depth_projection["camera"], xyz[:, self.order]
        )

    def top_position(self):
        ax = self.host
        centre, _ = self._bounds()
        low, high = self.host.get_ylim() if self.row_plane else self.depth_scale["limits"]
        centre[2] = (self.get_y() + self.get_height() - low) / (high - low)
        clip = ax.depth_projection["camera"].get("perspective", {}).get("clip", (-np.inf, np.inf))
        return chartperspective.point_positions(self._project(centre[None, :]), clip)[0]

    def _box_faces(self):
        ax = self.host
        centre, half = self._bounds()
        lens = ax.depth_projection["camera"].get("perspective")
        basis = ax.spatial_basis[self.order]
        if lens:
            eye = 0.5 + np.linalg.solve(basis.T, [0, 0, lens["distance"]])
        else:
            eye = centre + np.linalg.solve(basis.T, [0, 0, 1])
        faces = []
        for dim in range(3):
            side = np.sign(eye[dim] - centre[dim])
            if not side or lens and abs(eye[dim] - centre[dim]) <= half[dim]:
                continue
            corners = np.tile(centre, (5, 1))
            corners[:, dim] += side * half[dim]
            for axis, signs in zip(
                ((dim + 1) % 3, (dim + 2) % 3),
                ((-1, 1, 1, -1, -1), (-1, -1, 1, 1, -1)),
                strict=True,
            ):
                corners[:, axis] += np.array(signs) * half[axis]
            codes = [Path.MOVETO, Path.LINETO, Path.LINETO, Path.LINETO, Path.CLOSEPOLY]
            if self.bounds:
                corners, codes = chartperspective.clip_path(
                    corners, codes, [(i, *interval) for i, interval in self.bounds]
                )
            path = chartperspective.projected_path(
                self._project(corners),
                codes,
                lens["clip"] if lens else (-np.inf, np.inf),
            )
            if len(path.vertices):
                upper = side > 0
                if dim == 2 and self.get_height() < 0:
                    upper = not upper
                shade = self.shading[dim][int(upper)]
                light = ax.depth_projection["camera"].get("light")
                if light:
                    normal = np.cross(basis[(dim + 1) % 3], basis[(dim + 2) % 3])
                    polarity = np.sign(np.dot(normal, basis[dim])) * side
                    diffuse = max(
                        0, np.dot(normal, light["direction"]) * polarity / np.linalg.norm(normal)
                    )
                    shade = shade + diffuse * np.asarray(light["rgb"])
                faces.append((path, shade))
        return faces

    def get_transform(self):
        return IdentityTransform()

    def draw_order(self, *, rear_xy=None):
        ax = self.host
        centre, half = self._bounds()
        # Nonoverlapping columns share a ground plane. Their heights must not
        # swap which footprint is nearer when one interval becomes taller.
        ground = (centre[:2] - 0.5) @ ax.spatial_basis[self.order[:2]]
        lens = ax.depth_projection["camera"].get("perspective")
        depth = (
            ground[2] if not lens else ground[2] - np.dot(ground, ground) / (2 * lens["distance"])
        )
        order = 2 + math.atan(depth) / math.pi
        # A bar beyond the opaque rear XY face is still a full editable solid.
        # Paint it before the floor so only the projected overlap is covered.
        if not self.row_plane and (
            (rear_xy == 0 and centre[2] + half[2] <= 0)
            or (rear_xy == 1 and centre[2] - half[2] >= 1)
        ):
            order -= 2
        return order

    _tavotto_bar_shapes = chartmodel.VOLUME_SHAPES

    def get_bar_shape(self):
        return self.shape

    def set_bar_shape(self, value):
        if value not in self._tavotto_bar_shapes:
            raise ValueError("Unknown spatial column shape")
        self.shape = value
        self.stale = True

    def rings(self):
        centre, half = self._bounds()
        low, high = self.host.get_ylim() if self.row_plane else self.depth_scale["limits"]
        span = high - low
        height = self.get_height()
        direction = math.copysign(1, height / span)
        if self.seam:
            # A collapsed interval keeps one cap at single-precision separation.
            extent = abs(height / span) * self.lengths[2] - self.seam
            half[2] = max(extent, 2**-23) / (2 * self.lengths[2])
        if self.shape == "box" or self.shape.endswith("pyramid"):
            perimeter = np.array([[1, 1], [-1, 1], [-1, -1], [1, -1]])
        else:
            # Round sections have a face centred on each cardinal direction.
            angles = (np.arange(64) + 0.5) * (math.tau / 64)
            perimeter = np.column_stack((np.cos(angles), np.sin(angles)))
        ratio = float(self.shape in ("box", "cylinder"))
        if self.shape not in ("box", "cylinder"):
            if self.shape.startswith("partial_"):
                reference = self.tallest
            else:
                # Grounded columns meet their nominal apex beyond the inset.
                reference = abs(height) if self.from_floor else 0
            if reference:
                ratio = max(0, 1 - 2 * half[2] * abs(span) / reference)
        radius = perimeter * half[:2]
        floor = np.column_stack(
            (centre[:2] + radius, np.full(len(radius), centre[2] - direction * half[2]))
        )
        roof = np.column_stack(
            (centre[:2] + radius * ratio, np.full(len(radius), centre[2] + direction * half[2]))
        )
        return floor, roof, direction

    def _page_path(self, points, *, closed):
        points = np.asarray(points)
        if closed:
            points = np.vstack((points, points[0]))
        codes = [Path.MOVETO] + [Path.LINETO] * (len(points) - 1)
        if closed:
            codes[-1] = Path.CLOSEPOLY
        if self.bounds:
            points, codes = chartperspective.clip_path(
                points, codes, [(i, *bounds) for i, bounds in self.bounds]
            )
        clip = (
            self.host.depth_projection["camera"]
            .get("perspective", {})
            .get("clip", (-np.inf, np.inf))
        )
        return chartperspective.projected_path(self._project(points), codes, clip)

    def _surfaces(self, *, stroke=False):
        floor, roof, direction = self.rings()
        ax = self.host
        camera = ax.depth_projection["camera"]
        basis = ax.spatial_basis[self.order]
        lens = camera.get("perspective")
        eye = np.linalg.solve(basis.T, [0, 0, lens["distance"] if lens else 1])
        if lens:
            eye += 0.5
        next_floor, next_roof = np.roll(floor, -1, axis=0), np.roll(roof, -1, axis=0)
        normals = np.cross(next_floor - floor, roof - floor) * direction
        visible = np.einsum("ij,ij->i", normals, eye - floor) > 0 if lens else normals @ eye > 0
        sections = [
            (ring, np.array([0, 0, side]))
            for ring, side in ((floor, -direction), (roof, direction))
            if (eye[2] - ring[0, 2] if lens else eye[2]) * side > 0 and np.any(ring[1] != ring[0])
        ]
        for i in np.flatnonzero(visible):
            normal = normals[i]
            if not self.shape.endswith("pyramid"):
                # Round columns use radial shading normals, including at a
                # cone's tip. Visibility still depends on the sloping face.
                normal = np.array([normal[0], normal[1], 0])
            sections.append(([floor[i], next_floor[i], next_roof[i], roof[i]], normal))
        if not stroke:
            return sections, []
        # Smooth round forms have only rim strokes. Pyramids also have corner edges.
        edges = []
        for ring, side in ((floor, -direction), (roof, direction)):
            cap_visible = (eye[2] - ring[0, 2] if lens else eye[2]) * side > 0
            for i in range(len(ring)) if cap_visible else np.flatnonzero(visible):
                j = (i + 1) % len(ring)
                if np.any(ring[i] != ring[j]):
                    edges.append((ring[i], ring[j]))
        if self.shape == "box" or self.shape.endswith("pyramid"):
            edges.extend((floor[i], roof[i]) for i in np.flatnonzero(visible | np.roll(visible, 1)))
        return sections, edges

    def _shade(self, normal):
        # The stored axial face intensities determine the ambient and diffuse light.
        unit = normal / self.lengths
        unit = unit / np.linalg.norm(unit)
        ambient = min(value for pair in self.shading for value in pair)
        shade = ambient + sum(
            abs(n) * (pair[int(n > 0)] - ambient)
            for n, pair in zip(unit, self.shading, strict=True)
        )
        light = self.host.depth_projection["camera"].get("light")
        if light:
            eye_normal = np.linalg.solve(self.host.spatial_basis[self.order], normal)
            shade += max(
                0, np.dot(eye_normal, light["direction"]) / np.linalg.norm(eye_normal)
            ) * np.asarray(light["rgb"])
        return shade

    def faces(self):
        if self.shape == "box":
            return self._box_faces()
        sections, _ = self._surfaces()
        return [
            (self._page_path(ring, closed=True), self._shade(normal)) for ring, normal in sections
        ]

    def get_path(self):
        if self.shape == "box":
            return Path.make_compound_path(*(path for path, _ in self._box_faces()))
        sections, _ = self._surfaces()
        return Path.make_compound_path(
            *(self._page_path(ring, closed=True) for ring, _ in sections)
        )

    def _height_coordinate(self, z):
        # A full ramp spans the tallest worksheet interval. All columns start
        # the texture at their painted foot, after the physical face inset.
        if not self.tallest:
            return np.zeros_like(z)
        low, high = self.depth_scale["limits"]
        direction = math.copysign(1, self.get_height() / (high - low))
        foot = (self.get_y() - low) / (high - low) + direction * self.seam / (2 * self.lengths[2])
        return (z - foot) * direction * abs(high - low) / self.tallest

    def _svg_height_face(self, renderer, gc, ring, shade, palette, alpha, depth=0, cover=None):
        """Fit SVG's affine colour coordinate to a perspective-projected face.

        ``cover`` 是这一片实际铺到的上沿：拼接的两片各自抗锯齿会透出底下的颜色，
        所以下面那片一直铺到整面顶部，再由上面那片盖住。
        """
        bottom, top = ring[:2], ring[[3, 2]]
        middle = (bottom + top) / 2
        h = self._project(np.vstack((bottom, middle, top)))
        near, far = (
            self.host.depth_projection["camera"]
            .get("perspective", {})
            .get("clip", (-np.inf, np.inf))
        )
        if np.any((h[:, 2] < near) | (h[:, 2] > far)):
            return False
        points = h[:, :2] / h[:, 2, None]
        start, end = points[:2].mean(0), points[4:].mean(0)
        tangent = points[3] - points[2]
        normal = np.array([-tangent[1], tangent[0]])
        span = np.dot(normal, end - start)
        low, high = self._height_coordinate(ring[[0, 3], 2])
        if abs(span) < 1e-10:
            return False
        gradient = normal * ((high - low) / span)
        expected = np.repeat([low, (low + high) / 2, high], 2)
        if np.max(np.abs((points - start) @ gradient + low - expected)) > 1 / 1024:
            if depth >= 6:
                return False
            under = None
            if alpha == 1 and chartlooks.applies("volume_seams"):
                under = top if cover is None else cover
            for a, b, above in ((bottom, middle, under), (middle, top, cover)):
                part = np.vstack((a, b[::-1]))
                if not self._svg_height_face(
                    renderer, gc, part, shade, palette, alpha, depth + 1, above
                ):
                    self._height_face(renderer, gc, part, shade, palette, alpha, vector=False)
            return True
        painted = ring if cover is None else np.vstack((ring[:2], cover[::-1]))
        path = self._page_path(painted, closed=True)
        if not len(path.vertices):
            return True
        box = path.get_extents()
        if not box.width or not box.height:
            return True
        # Express the *covector* in the polygon's SVG unit box. Transforming
        # the two physical endpoints directly would skew non-square faces.
        start = np.array([(start[0] - box.x0) / box.width, (box.y1 - start[1]) / box.height])
        gradient *= [box.width, -box.height]
        step = gradient / np.dot(gradient, gradient)
        endpoints = np.array([start - low * step, start + (1 - low) * step])
        gid = f"{self.get_gid()}-height-{len(self.svg_height_fills)}"
        self.svg_height_fills.append(
            (gid, endpoints.ravel(), tuple(np.broadcast_to(shade, (3,))), alpha)
        )
        renderer.open_group("g", gid)
        try:
            renderer.draw_path(gc, path, IdentityTransform(), (*palette[0], 1))
        finally:
            renderer.close_group("g")
        return True

    def _height_face(self, renderer, gc, ring, shade, palette, alpha, *, vector=True):
        """Sample the shared Z axis before projection, including perspective foreshortening."""
        ring = np.asarray(ring)
        z0, z1 = self._height_coordinate(ring[[0, -1], 2])
        if (
            vector
            and self.svg_height_fills is not None
            and z0 != z1
            and self._svg_height_face(renderer, gc, ring, shade, palette, alpha)
        ):
            return
        levels = np.linspace(0, 1, len(palette))
        samples_z = np.union1d(levels, np.linspace(0, 1, 256)) if len(levels) < 256 else levels
        interior = samples_z[(samples_z > min(z0, z1)) & (samples_z < max(z0, z1))]
        if z1 < z0:
            interior = interior[::-1]
        stops = np.r_[z0, interior, z1]
        samples = (stops[:-1] + stops[1:]) / 2
        inks = np.stack([np.interp(samples, levels, channel) for channel in palette.T], axis=1)
        inks = np.minimum(1, inks * shade)
        if len(stops) == 2:
            renderer.draw_path(
                gc, self._page_path(ring, closed=True), IdentityTransform(), (*inks[0], alpha)
            )
            return
        # Side faces have a bottom edge and its matching top edge. Slice in
        # world space so orbiting the camera cannot move a colour to another height.
        t = ((stops - z0) / (z1 - z0))[:, None, None]
        edges = ring[:2] + t * (ring[[3, 2]] - ring[:2])
        projected = self._project(edges.reshape(-1, 3)).reshape(len(edges), 2, 3)
        clip = (
            self.host.depth_projection["camera"]
            .get("perspective", {})
            .get("clip", (-np.inf, np.inf))
        )
        simple = not self.bounds and np.all(
            (projected[:, :, 2] >= clip[0]) & (projected[:, :, 2] <= clip[1])
        )
        if simple:
            points = projected[:, :, :2] / projected[:, :, 2, None]
        for i, color in enumerate(inks):
            # Opaque abutting SVG polygons otherwise show antialiased hairlines.
            end = -1 if alpha == 1 else i + 1
            if simple:
                verts = np.vstack((points[i], points[end, ::-1], points[i, 0]))
                path = Path(verts, closed=True)
            else:
                path = self._page_path(np.vstack((edges[i], edges[end, ::-1])), closed=True)
            renderer.draw_path(gc, path, IdentityTransform(), (*color, alpha))

    def draw(self, renderer):
        if not self.get_visible():
            return
        if self.shape == "box" and not self.height_colors:
            rgb = self.get_facecolor()
            self._draw_paths_with_artist_properties(
                renderer,
                [
                    (
                        path,
                        IdentityTransform(),
                        (*np.minimum(1, np.multiply(rgb[:3], shade)), rgb[3]),
                    )
                    for path, shade in self._box_faces()
                ],
            )
            return
        svg = self.svg_height_fills is not None and hasattr(renderer, "writer")
        if svg:
            self.svg_height_fills.clear()
        stroke = self.get_edgecolor()[3] and self.get_linewidth()
        sections, edges = self._surfaces(stroke=stroke)
        rgb = self.get_facecolor()
        transform = IdentityTransform()
        renderer.open_group("patch", self.get_gid())
        gc = renderer.new_gc()
        try:
            self._set_gc_clip(gc)
            gc.set_linewidth(0)
            gc.set_antialiased(False)
            faces = [(self._page_path(ring, closed=True), normal) for ring, normal in sections]
            silhouette = Path.make_compound_path(*(path for path, _ in faces))
            if rgb[3] == 1:
                # Vector viewers antialias each face separately. Cover the
                # interior once so subpixel seams cannot reveal the paper.
                renderer.draw_path(gc, silhouette, transform, rgb)
            if self.height_colors:
                palette = np.asarray(
                    [rgb[:3], *(to_rgb(color) for color in self.height_colors[1:])]
                )
                for ring, normal in sections:
                    self._height_face(
                        renderer, gc, ring, self._shade(normal), palette, rgb[3], vector=svg
                    )
            else:
                for path, normal in faces:
                    paint = (*np.minimum(1, np.multiply(rgb[:3], self._shade(normal))), rgb[3])
                    renderer.draw_path(gc, path, transform, paint)
            if self.get_hatch():
                gc.set_hatch(self.get_hatch())
                gc.set_hatch_color(
                    self.get_hatchcolor() if hasattr(self, "get_hatchcolor") else self._hatch_color
                )
                if hasattr(self, "get_hatch_linewidth"):
                    gc.set_hatch_linewidth(self.get_hatch_linewidth())
                renderer.draw_path(gc, silhouette, transform)
                gc.set_hatch(None)
            if stroke:
                gc.set_foreground(self.get_edgecolor(), isRGBA=True)
                gc.set_linewidth(self.get_linewidth())
                gc.set_antialiased(self.get_antialiased())
                outline = Path.make_compound_path(
                    *(self._page_path(e, closed=False) for e in edges)
                )
                renderer.draw_path(gc, outline, transform)
        finally:
            gc.restore()
            renderer.close_group("patch")
        self.stale = False


def add(
    ax,
    xs,
    ys,
    starts,
    heights,
    spec,
    label,
    style,
    fraction,
    group_offset,
    *,
    from_floor,
    plane_step=None,
):
    row_plane = plane_step is not None
    if row_plane:
        steps = (
            (chartbars.minimum_row_step(xs), 0)
            if "depth_width" in spec
            else chartbars.indexed_plane_spacings(xs, plane_step)
        )
    else:
        steps = chartbars.xy_spacings(xs, ys)
    bars = []
    tallest = max(map(abs, heights), default=0)
    for x, y, z, height in zip(xs, ys, starts, heights, strict=True):
        if grid := spec.get("cell_grid"):
            scale = grid["scale"]
            value = z + height
            if value < scale["levels"][0]:
                color = scale.get("under", scale["colors"][0])
            elif value > scale["levels"][-1]:
                color = scale.get("over", scale["colors"][-1])
            else:
                index = min(bisect_right(scale["levels"], value) - 1, len(scale["colors"]) - 1)
                color = scale["colors"][index]
            style["facecolor"] = color
        bar = VolumeBar(
            ax,
            x,
            y,
            z,
            height,
            steps,
            spec,
            fraction,
            group_offset,
            tallest=tallest,
            from_floor=from_floor,
            row_plane=row_plane,
            **style,
        )
        bar.auto_order = bar.draw_order()
        bar.set_zorder(bar.auto_order)
        ax.add_patch(bar)
        bar.set_clip_on(False)
        bars.append(bar)
    return ax.add_container(
        BarContainer(bars, datavalues=heights, orientation="vertical", label=label)
    )
