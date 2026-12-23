"""Draw an editable matrix height field in the shared spatial camera."""

import numpy as np
from matplotlib.colors import to_rgba
from matplotlib.image import AxesImage
from matplotlib.transforms import Bbox, IdentityTransform

from . import chartperspective


def _unit(vectors):
    lengths = np.linalg.norm(vectors, axis=-1, keepdims=True)
    return np.divide(vectors, lengths, out=np.zeros_like(vectors), where=lengths > 0)


def mesh(vertices):
    """Triangulate grid cells in row order and angle-weight their vertex normals."""
    height, width = vertices.shape[:2]
    a = (np.arange(height - 1)[:, None] * width + np.arange(width - 1)).ravel()
    b, c, d = a + 1, a + width, a + width + 1
    # Native mesh positions are single precision before normal generation.
    flat = vertices.reshape(-1, 3).astype(np.float32).astype(float)
    za, zb, zc, zd = (flat[i, 2] for i in (a, b, c, d))
    # A nearly planar cell retains its first diagonal. Otherwise join the
    # closer elevations; the threshold is expressed in scene coordinates.
    flip = (np.abs(za + zd - zb - zc) > 0.001) & (np.abs(za - zd) > np.abs(zb - zc))
    finite = np.isfinite(flat).all(axis=1)
    flip |= ~finite[a] | ~finite[d]
    indices = np.where(
        flip[:, None], np.stack((b, c, a, c, b, d), axis=1), np.stack((d, c, a, b, d, a), axis=1)
    ).reshape(-1, 3)
    indices = indices[finite[indices].all(axis=1)]
    p = flat[indices]
    normals = _unit(np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]))
    summed = np.zeros_like(flat)
    for corner in range(3):
        p0 = p[:, corner]
        e1, e2 = (_unit(p[:, (corner + i) % 3] - p0) for i in (1, 2))
        angle = np.arccos(np.clip(np.einsum("ij,ij->i", e1, e2), -1, 1))
        np.add.at(summed, indices[:, corner], normals * angle[:, None])
    return indices, _unit(summed)


def _paint(target, depth, points, vdepth, tex, light, bounds, norm, cmap, tint, fill=None):
    """Sample triangle interiors at pixel centres with a shared depth buffer."""
    height, width = depth.shape
    lo = np.maximum(np.ceil(points.min(axis=1) - 0.5), 0)
    hi = np.minimum(np.floor(points.max(axis=1) - 0.5), [width - 1, height - 1])
    active = np.flatnonzero((hi >= lo).all(axis=1))
    # Bound the working arrays even when the view magnifies a single triangle.
    for start in range(0, len(active), 256):
        ids = active[start : start + 256]
        p = points[ids]
        x0, y0 = lo[ids].astype(int).T
        x1, y1 = hi[ids].astype(int).T
        widths = x1 - x0 + 1
        counts = widths * (y1 - y0 + 1)
        ends = np.cumsum(counts)
        for begin in range(0, ends[-1], 65536):
            sample = np.arange(begin, min(begin + 65536, ends[-1]))
            tri = np.searchsorted(ends, sample, side="right")
            offset = sample - (ends - counts)[tri]
            x = x0[tri] + offset % widths[tri]
            y = y0[tri] + offset // widths[tri]
            e1, e2 = p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]
            det = e1[:, 0] * e2[:, 1] - e1[:, 1] * e2[:, 0]
            dx, dy = x + 0.5 - p[tri, 0, 0], y + 0.5 - p[tri, 0, 1]
            with np.errstate(divide="ignore", invalid="ignore"):
                u = (dx * e2[tri, 1] - dy * e2[tri, 0]) / det[tri]
                v = (dy * e1[tri, 0] - dx * e1[tri, 1]) / det[tri]
            weights = np.stack((1 - u - v, u, v), axis=1)
            keep = (weights >= -1e-9).all(axis=1)
            tri, weights, x, y = tri[keep], weights[keep], x[keep], y[keep]
            if not len(tri):
                continue
            corners = ids[tri]
            # Per-vertex reciprocal homogeneous W corrects texture and light
            # interpolation after perspective division.
            weights *= vdepth[corners, :, 1]
            weights /= weights.sum(axis=1, keepdims=True)
            eye = np.sum(weights * vdepth[corners, :, 0], axis=1)
            if bounds is not None:
                xyz = np.einsum("ij,ijk->ik", weights, bounds[0][corners])
                eye[~((xyz >= bounds[1][:, 0]) & (xyz <= bounds[1][:, 1])).all(axis=1)] = -np.inf
            if fill is None:
                color = cmap(norm(np.sum(weights * tex[corners], axis=1)))
                intensity = np.sum(weights * light[corners], axis=1)
                color[:, :3] *= intensity[:, None] * tint
                eye[color[:, 3] == 0] = -np.inf
            np.maximum.at(depth, (y, x), eye)
            visible = np.isfinite(eye) & (eye == depth[y, x])
            if fill is None:
                rgba = np.rint(np.clip(color[visible], 0, 1) * 255).astype(np.uint8)
            else:
                rgba = fill
            target[y[visible], x[visible]] = rgba


def _walls(xyz, shape, paints):
    """Duplicate only the perimeter vertices at the Z-axis floor."""
    index = np.arange(len(xyz)).reshape(shape)
    vertices = [xyz]
    groups = []
    count = len(xyz)
    for color, edges in zip(
        paints, ((index[0], index[-1]), (index[:, 0], index[:, -1])), strict=True
    ):
        if color == "none":
            continue
        for edge in edges:
            feet = xyz[edge].copy()
            feet[:, 2] = 0
            vertices.append(feet)
            base = np.arange(count, count + len(edge))
            count += len(edge)
            a, b, c, d = edge[:-1], edge[1:], base[:-1], base[1:]
            triangles = np.column_stack((a, b, c, c, b, d)).reshape(-1, 3)
            groups.append((triangles, np.rint(np.array(to_rgba(color)) * 255).astype(np.uint8)))
    return np.concatenate(vertices), groups


def _clip_triangles(attributes, groups, clip):
    """Clip crossing triangles in homogeneous space, interpolating every vertex attribute."""
    near, far = clip
    depths = attributes[:, 2]
    pieces, clipped = [attributes], []
    count = len(attributes)
    for ids, paint in groups:
        z = depths[ids]
        finite = np.isfinite(z).all(axis=1) & np.isfinite(attributes[ids, 5]).all(axis=1)
        inside = ((z >= near) & (z <= far)).all(axis=1)
        crossing = finite & ~inside & (z.max(axis=1) >= near) & (z.min(axis=1) <= far)
        added = []
        for triangle in ids[crossing]:
            polygon = chartperspective._clip_ring(attributes[triangle], 2, near, 1)
            polygon = chartperspective._clip_ring(polygon, 2, far, -1)
            if len(polygon) < 3:
                continue
            pieces.append(np.asarray(polygon))
            added.extend((count, count + i, count + i + 1) for i in range(1, len(polygon) - 1))
            count += len(polygon)
        triangles = ids[finite & inside]
        if added:
            triangles = np.concatenate([triangles, added])
        clipped.append((triangles, paint))
    return (attributes if len(pieces) == 1 else np.concatenate(pieces)), clipped


class HeightSurface(AxesImage):
    def __init__(self, ax, rows, extent, palette, norm, style, surface):
        super().__init__(
            ax,
            cmap=palette,
            norm=norm,
            extent=extent,
            interpolation="nearest",
            origin="lower",
            alpha=style.get("alpha", 1),
        )
        self.set_data(np.ma.masked_invalid(np.asarray(rows, dtype=float)))
        self.walls = surface.get("walls")
        self._ink_extent = None
        self.set_clip_on(False)

    def get_window_extent(self, renderer=None):
        # The inspector asks after drawing. A flat image's XY extent would
        # select a different rectangle after an orbit, especially for a tall peak.
        if self._ink_extent is None or self.stale:
            self.make_image(renderer)
        return self._ink_extent

    def make_image(self, renderer, magnification=1.0, unsampled=False):
        self._ink_extent = Bbox.null()
        ax = self.axes
        projection = ax.depth_projection
        camera = projection["camera"]
        values = self.get_array().filled(np.nan)
        ny, nx = values.shape
        x0, x1, y0, y1 = self.get_extent()
        x = x0 + (np.arange(nx) + 0.5) * (x1 - x0) / nx
        y = y0 + (np.arange(ny) + 0.5) * (y1 - y0) / ny
        if self.origin == "upper":
            y = y[::-1]
        px, py = np.meshgrid(x, y)
        xy = (ax.transData - ax.transAxes).transform(np.column_stack((px.ravel(), py.ravel())))
        low, high = projection["limits"]
        xyz = np.column_stack((xy, (values.ravel() - low) / (high - low)))
        world = xyz @ np.asarray(camera["basis"])
        tris, normals = mesh(world.reshape(ny, nx, 3))
        walls = []
        if self.walls:
            xyz, walls = _walls(xyz, values.shape, self.walls)
        eye = (xyz - 0.5) @ ax.spatial_basis
        projected = chartperspective.scene_positions(ax, camera, xyz)
        light = camera.get("light")
        tint = np.array(light["rgb"]) if light else np.ones(3)
        front = back = np.ones(len(xyz))
        if light:
            rotation = np.linalg.solve(np.asarray(camera["basis"]), ax.spatial_basis)
            direction = (normals @ rotation) @ np.asarray(light["direction"])
            front, back = np.zeros(len(xyz)), np.zeros(len(xyz))
            front[: len(direction)] = np.clip(direction, 0, 1)
            back[: len(direction)] = np.clip(-direction, 0, 1)
        elevation = np.zeros(len(xyz))
        elevation[: values.size] = values.ravel()
        attributes = np.column_stack((projected, xyz, eye[:, 2], elevation, front, back))
        attributes, groups = _clip_triangles(
            attributes,
            [(tris, None), *walls],
            camera.get("perspective", {}).get("clip", [-np.inf, np.inf]),
        )
        if not any(len(ids) for ids, _ in groups):
            return None, 0, 0, IdentityTransform()
        projected, xyz = attributes[:, :3], attributes[:, 3:6]
        used = np.unique(np.concatenate([ids.ravel() for ids, _ in groups]))
        display = np.zeros((len(projected), 2))
        display[used] = projected[used, :2] / projected[used, 2, None] * magnification
        limit = np.ceil(np.array([ax.figure.bbox.width, ax.figure.bbox.height]) * magnification)
        left, bottom = np.clip(np.floor(display[used].min(axis=0)), 0, limit).astype(int)
        right, top = np.clip(np.ceil(display[used].max(axis=0)), 0, limit).astype(int)
        if right <= left or top <= bottom:
            return None, 0, 0, IdentityTransform()
        target = np.zeros((top - bottom, right - left, 4), dtype=np.uint8)
        depth = np.full(target.shape[:2], -np.inf)
        for ids, fill in groups:
            if not len(ids):
                continue
            triangle_xy = display[ids] - [left, bottom]
            brightness = tex = None
            if fill is None:
                tex = attributes[ids, 7]
                a, b = triangle_xy[:, 1] - triangle_xy[:, 0], triangle_xy[:, 2] - triangle_xy[:, 0]
                facing = a[:, 0] * b[:, 1] >= a[:, 1] * b[:, 0]
                brightness = np.where(facing[:, None], attributes[ids, 8], attributes[ids, 9])
            bounds = (
                (xyz[ids], chartperspective.volume_bounds(camera))
                if "clip_volume" in camera
                else None
            )
            _paint(
                target,
                depth,
                triangle_xy,
                np.stack((attributes[ids, 6], 1 / projected[ids, 2]), axis=-1),
                tex,
                brightness,
                bounds,
                self.norm,
                self.get_cmap(),
                tint,
                fill,
            )
        ink = target[:, :, 3]
        ys = np.flatnonzero(ink.any(axis=1))
        xs = np.flatnonzero(ink.any(axis=0))
        if len(xs):
            self._ink_extent = Bbox.from_extents(
                (left + xs[0]) / magnification,
                (bottom + ys[0]) / magnification,
                (left + xs[-1] + 1) / magnification,
                (bottom + ys[-1] + 1) / magnification,
            )
        return target, left / magnification, bottom / magnification, IdentityTransform()
