"""Project the visible surface of a worksheet symbol through a three-dimensional clip box."""

from functools import lru_cache

import numpy as np


@lru_cache(maxsize=1)
def _sphere():
    # Latitude bands and meridians form the round 3D symbol. Keep one vertex
    # at each pole so clipping adjacent facets cannot leave a seam.
    meridians = 19
    longitude = np.pi / 2 + np.arange(meridians) * (2 * np.pi / meridians)
    vertices = [[0, 0, -1]]
    faces = []
    for lat in np.linspace(-np.pi / 2, np.pi / 2, 17)[1:-1]:
        vertices.extend(
            np.column_stack(
                (
                    np.cos(lat) * np.cos(longitude),
                    np.cos(lat) * np.sin(longitude),
                    np.full(len(longitude), np.sin(lat)),
                )
            )
        )
    top = len(vertices)
    vertices.append([0, 0, 1])
    for i in range(meridians):
        j = (i + 1) % meridians
        faces.append((0, 1 + j, 1 + i))
        for start in range(1, top - meridians, meridians):
            upper = start + meridians
            faces.extend(
                (
                    (start + i, start + j, upper + j),
                    (start + i, upper + j, upper + i),
                )
            )
        faces.append((top - meridians + i, top - meridians + j, top))
    return np.asarray(vertices), np.asarray(faces)


def _boundary(triangles):
    if not len(triangles):
        return []
    edges = np.stack((triangles, np.roll(triangles, -1, axis=1)), axis=-1).reshape(-1, 2)
    _, idx, counts = np.unique(
        np.sort(edges, axis=1), axis=0, return_index=True, return_counts=True
    )
    return edges[idx[counts == 1]]


def _cut_face(points, normal, offset):
    if not len(points):
        return points
    values = points @ normal + offset
    if np.all(values >= 0):
        return points
    out = []
    a, da = points[-1], values[-1]
    for b, db in zip(points, values, strict=True):
        if (da >= 0) != (db >= 0):
            out.append(a + (b - a) * (da / (da - db)))
        if db >= 0:
            out.append(b)
        a, da = b, db
    return np.asarray(out)


class VolumeSymbols:
    def __init__(self, line, frame):
        ax, cam = line.axes, frame.camera
        left, bottom, w, h = ax.bbox.bounds
        pt = 72 / ax.figure.dpi
        u, v = cam["anchor"]
        self.anchor = pt * np.array([left + u * w, ax.figure.bbox.y1 - bottom - v * h])
        self.scale = pt * min(w / cam["extent"][0], h / cam["extent"][1])
        self.size = line.get_markersize()
        self.radius = self.size * cam.get("marker_scale", 1.0) / (2 * self.scale)
        self.lens = cam.get("perspective")
        self.box = frame.bounds
        self.basis = ax.spatial_basis
        # Each column maps a displacement in eye space to an axis fraction.
        self.inverse = np.linalg.inv(self.basis)
        self.reach = self.radius * np.linalg.norm(self.inverse, axis=0)

        right = self.basis[0] / np.linalg.norm(self.basis[0])
        normal = np.cross(right, self.basis[1])
        normal /= np.linalg.norm(normal)
        points, self.faces = _sphere()
        self.points = points @ np.array([right, -normal, np.cross(normal, right)])
        triangles = self.points[self.faces]
        self.normals = np.cross(
            triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0]
        )

    def _page(self, eye):
        xy = eye[..., :2]
        if self.lens:
            f = self.lens["distance"]
            xy = xy * (f / (f - eye[..., 2:3]))
        return self.anchor + xy * [self.scale, -self.scale]

    def _outline(self, center, xyz):
        # Retain only outward-facing facets. Clipping a sphere opens its shell;
        # filling the cross-section would incorrectly paint through that opening.
        if self.lens:
            eye = [0, 0, self.lens["distance"]]
            rays = eye - center - self.radius * self.points[self.faces[:, 0]]
            front = np.sum(self.normals * rays, axis=1) > 0
        else:
            front = self.normals[:, 2] > 0
        faces = self.faces[front]
        normals = np.vstack((self.inverse.T, -self.inverse.T)) * self.radius
        offsets = np.r_[xyz - self.box[:, 0], self.box[:, 1] - xyz]
        if self.lens:
            near, far = self.lens["clip"]
            depth = self.lens["distance"] - center[2]
            normals = np.vstack((normals, [0, 0, -self.radius], [0, 0, self.radius]))
            offsets = np.r_[offsets, depth - near, far - depth]
        distances = (self.points @ normals.T + offsets)[faces]
        inside = np.all(distances >= 0, axis=(1, 2))
        intersect = ~inside & np.all(distances.max(axis=1) >= 0, axis=1)
        edges = set()

        def add(a, b):
            # The same cut vertex can be interpolated from opposite ends of
            # a mesh edge. Match in unit-sphere coordinates, independent of zoom.
            a, b = tuple(a.round(9)), tuple(b.round(9))
            if a != b:
                if (b, a) in edges:
                    edges.remove((b, a))
                else:
                    edges.add((a, b))

        for a, b in _boundary(faces[inside]):
            add(self.points[a], self.points[b])
        for face in faces[intersect]:
            ring = self.points[face]
            for normal, offset in zip(normals, offsets, strict=True):
                ring = _cut_face(ring, normal, offset)
            if len(ring) >= 3:
                for a, b in zip(ring, np.roll(ring, -1, axis=0), strict=True):
                    add(a, b)
        # Shared facet edges have cancelled. Write only the outlines of the
        # remaining pieces, preserving their winding and any holes.
        following = {}
        for a, b in sorted(edges):
            following.setdefault(a, []).append(b)
        commands = []
        while following:
            first = next(iter(following))
            ring = [first]
            cur = first
            while cur in following:
                choices = following[cur]
                dest = choices.pop()
                if not choices:
                    del following[cur]
                cur = dest
                if cur == first:
                    break
                ring.append(cur)
            if cur == first and len(ring) >= 3:
                page = self._page(center + self.radius * np.array(ring))
                commands.extend(
                    ("M" if i == 0 else "L") + f"{x:.5f} {y:.5f}" for i, (x, y) in enumerate(page)
                )
                commands.append("Z")
        return " ".join(commands)

    def candidates(self, xyz):
        return np.all(
            (xyz >= self.box[:, 0] - self.reach) & (xyz <= self.box[:, 1] + self.reach), axis=1
        )

    def project(self, xyz):
        if self.radius <= 0:
            return None
        clearance = np.minimum(xyz - self.box[:, 0], self.box[:, 1] - xyz)
        partial = np.any(clearance < self.reach)
        center = (xyz - 0.5) @ self.basis
        # The existing marker is centred at the origin and sized in page points.
        # Map that glyph to the projected silhouette ellipse. Its major axis
        # follows the offset from the camera's optical axis.
        linear = np.eye(2) * (self.radius * self.scale * 2 / self.size)
        if self.lens:
            f = self.lens["distance"]
            depth = f - center[2]
            near, far = self.lens["clip"]
            if depth + self.radius <= near or depth - self.radius >= far:
                return None
            distance = np.linalg.norm([-center[0], -center[1], depth])
            if distance <= self.radius:
                return None
            partial |= depth - self.radius < near or depth + self.radius > far
            if depth <= self.radius:
                # The silhouette is unbounded at the eye. The near/far planes
                # still leave a finite visible portion of the actual surface.
                path = self._outline(center, xyz)
                return (None, path) if path else None
            denom = (depth - self.radius) * (depth + self.radius)
            offset = center[:2] * [1, -1]
            xy = self.anchor + self.scale * f * depth / denom * offset
            stretch = np.sqrt(1 + (offset @ offset) / denom)
            linear = (linear + linear @ np.outer(offset, offset) / (denom * (1 + stretch))) * (
                f / np.sqrt(denom)
            )
        else:
            xy = self._page(center)
        path = self._outline(center, xyz) if partial else None
        if path == "":
            return None
        transform = "matrix(" + " ".join(f"{v:.8g}" for v in (*linear.T.flat, *xy)) + ")"
        return transform, path
