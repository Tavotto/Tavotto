"""Project straight worksheet paths and clip them to the camera's viewing volume."""

import numpy as np
from matplotlib.path import Path
from matplotlib.transforms import Transform


def homogeneous(ax, camera, xyz):
    eye = (np.asarray(xyz) - 0.5) @ ax.spatial_basis
    left, bottom, w, h = ax.bbox.bounds
    u, v = camera["anchor"]
    width, height = camera["extent"]
    focal = camera["perspective"]["distance"]
    depth = focal - eye[:, 2]
    xy = eye[:, :2] * (focal * min(w / width, h / height))
    xy += depth[:, None] * [left + w * u, bottom + h * v]
    return np.column_stack((xy, depth))


def scene_positions(ax, camera, xyz):
    """Homogeneous display positions for either Cartesian camera projection."""
    if "perspective" in camera:
        return homogeneous(ax, camera, xyz)
    left, bottom, w, h = ax.bbox.bounds
    scale = min(w / camera["extent"][0], h / camera["extent"][1])
    xy = (xyz - 0.5) @ ax.spatial_basis[:, :2] * scale
    xy += np.array([left, bottom]) + np.array([w, h]) * camera["anchor"]
    return np.column_stack((xy, np.ones(len(xyz))))


def _divide(h):
    return h[:, :2] / h[:, 2:3]


def point_positions(h, clip):
    projected = np.full((len(h), 2), np.nan)
    visible = (clip[0] <= h[:, 2]) & (h[:, 2] <= clip[1])
    projected[visible] = _divide(h[visible])
    return projected


def volume_bounds(camera):
    box = np.asarray(camera["clip_volume"])
    if margin := camera.get("clip_margin"):
        # A scene-space distance normal to a face corresponds to a
        # different fraction on each sheared or non-uniformly scaled axis.
        extent = margin * np.linalg.norm(np.linalg.inv(camera["basis"]), axis=0)
        box = box + np.column_stack((-extent, extent))
    return box


def _clip_ring(points, dim, limit, sign):
    if not len(points):
        return points
    out = []
    last = points[-1]
    inside = sign * (last[dim] - limit) >= 0
    for p in points:
        keep = sign * (p[dim] - limit) >= 0
        if keep != inside:
            out.append(last + (p - last) * ((limit - last[dim]) / (p[dim] - last[dim])))
        if keep:
            out.append(p)
        inside, last = keep, p
    return out


def clip_path(points, codes, intervals):
    """Clip straight segments and closed faces before the display projection."""
    if all(np.all((points[:, dim] >= lo) & (points[:, dim] <= hi)) for dim, lo, hi in intervals):
        return points, codes
    starts = np.flatnonzero(np.asarray(codes) == Path.MOVETO) if codes is not None else [0]
    vertices, commands = [], []
    for start, end in zip(starts, [*starts[1:], len(points)], strict=True):
        piece = points[start:end]
        if codes is not None and codes[end - 1] == Path.CLOSEPOLY:
            ring = piece[:-1]
            for dim, low, high in intervals:
                ring = _clip_ring(ring, dim, low, 1)
                ring = _clip_ring(ring, dim, high, -1)
            if len(ring) >= 3:
                vertices.extend([*ring, ring[0]])
                commands.extend([Path.MOVETO, *([Path.LINETO] * (len(ring) - 1)), Path.CLOSEPOLY])
            continue
        new_piece = True
        for a, b in zip(piece[:-1], piece[1:], strict=True):
            if not np.all(np.isfinite([a, b])):
                new_piece = True
                continue
            t0, t1 = 0, 1
            for dim, low, high in intervals:
                delta = b[dim] - a[dim]
                if delta == 0:
                    if not low <= a[dim] <= high:
                        t1 = -1
                        break
                else:
                    enter, leave = sorted(((low - a[dim]) / delta, (high - a[dim]) / delta))
                    t0, t1 = max(t0, enter), min(t1, leave)
            if t0 > t1:
                new_piece = True
                continue
            first = a if t0 == 0 else a + (b - a) * t0
            last = b if t1 == 1 else a + (b - a) * t1
            if new_piece or not np.array_equal(vertices[-1], first):
                vertices.append(first)
                commands.append(Path.MOVETO)
            new_piece = False
            vertices.append(last)
            commands.append(Path.LINETO)
    if not vertices:
        return points[:0], None
    return np.asarray(vertices), commands


def projected_path(h, codes, clip):
    points, codes = clip_path(h, codes, [(2, *clip)])
    return Path(_divide(points), codes)


class InversePlane(Transform):
    input_dims = output_dims = 2

    def __init__(self, inverse, plane):
        super().__init__()
        self.inverse, self.plane = inverse, plane

    def transform_non_affine(self, xy):
        return _divide(np.column_stack((xy, np.ones(len(xy)))) @ self.inverse)

    def inverted(self):
        return self.plane
