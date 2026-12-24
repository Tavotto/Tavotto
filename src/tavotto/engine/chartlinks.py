"""Render worksheet-keyed, weighted links between circular markers."""

import numpy as np
from matplotlib.collections import LineCollection


def _arc(a, b, bend, marker_radius):
    """A circular arc of given sagitta/chord ratio, clipped at both marker rims."""
    chord = b - a
    length = np.linalg.norm(chord)
    if not length:
        return np.stack((a, b))
    along = chord / length
    normal = np.array([along[1], -along[0]]) * np.sign(bend)
    h = abs(bend)
    radius = length * (1 + 4 * h * h) / (8 * h)
    half_angle = 2 * np.arctan(2 * h)
    trim = min(half_angle, 2 * np.arcsin(min(marker_radius / (2 * radius), 1)))
    angles = np.linspace(trim - half_angle, half_angle - trim, 65)[:, None]
    return (
        (a + b) / 2
        + radius * np.sin(angles) * along
        + (length * h - 2 * radius * np.sin(angles / 2) ** 2) * normal
    )


def _self_loop(center, marker_radius, layer_width, rank):
    """Clip both halves of a teardrop to the node in physical display coordinates."""
    # Native loops grow in layer units, independent of zoom and of the Y axis.
    # Large markers shift the whole loop outward before clipping at the rim.
    length = layer_width * (0.10 + 0.04 * rank)
    shift = max(0, marker_radius - 0.02 * layer_width)
    t = np.linspace(0, 1, 65)
    x = shift + length * (1.8 * (1 - t) ** 2 * t + (3 - 2 * t) * t**2)
    y = length * 0.6 * t * (1 - t)

    def clipped(x, y):
        distance = np.hypot(x, y)
        first = np.searchsorted(distance, marker_radius, side="right")
        start = [np.interp(marker_radius, distance, v) for v in (x, y)]
        return np.vstack((start, np.column_stack((x[first:], y[first:]))))

    upper = clipped(x, y)
    # The returning cubic ends at the node center even when large markers
    # displace the other three control points of that half.
    lower = clipped(x - shift * (1 - t) ** 3, -y)
    return center + np.vstack((upper, lower[-2::-1]))


class LinkedStrokes(LineCollection):
    def __init__(self, xy, columns, scale, style, palette, norm, render_scale, ownership):
        links = scale["links"]
        indices = {name: i for i, name in enumerate(columns[links["node_keys"]])}
        weights = np.asarray(columns[scale["column"]], dtype=float)
        groups = {}
        for row, (source, target) in enumerate(
            zip(columns[links["source"]], columns[links["target"]], strict=True)
        ):
            a, b = indices[source], indices[target]
            groups.setdefault((min(a, b), max(a, b)), []).append((row, a, b))
        rows, pairs, bends = [], [], []
        self.loop_ranks = {}
        for group in groups.values():
            for i, (row, a, b) in enumerate(group):
                if weights[row] == 0:
                    continue
                step = 1 - 2 * i / (len(group) - 1) if len(group) > 1 else 0
                if a == b:
                    self.loop_ranks[len(rows)] = i
                    step = 0
                pairs.append((a, b))
                rows.append(row)
                bends.append(links["curvature"] * step * (1 if a < b else -1))
        self.bends = np.asarray(bends)
        self.draw_rows = slice(None)
        self.endpoints = xy[np.asarray(pairs, dtype=int).reshape(-1, 2)]
        self.strength = weights[rows]
        self.unit = links["page_unit_pt"] / render_scale
        self.markers = "series:" + links["markers"]
        self.ownership = ownership
        magnitude = abs(weights)
        span = np.ptp(magnitude)
        position = (
            (abs(self.strength) - min(magnitude)) / span if span else np.zeros_like(self.strength)
        )
        lo, hi = links["transparency_percent"]
        transparency = np.floor(lo + (hi - lo) * position)
        self.opacity = ((100 - transparency) * 255 // 100) / 255
        super().__init__(
            self.endpoints,
            cmap=palette,
            norm=norm,
            linewidths=style.get("linewidth", 1.5) / render_scale,
            alpha=style.get("alpha", 1),
            capstyle="round",
            zorder=1.9,
        )
        self.set_array(self.strength)

    def get_edgecolor(self):
        colors = super().get_edgecolor()
        if self.get_array() is None or len(colors) != len(self.opacity):
            return colors
        colors = colors.copy()
        colors[:, 3] *= self.opacity
        return colors[self.draw_rows]

    def draw(self, renderer):
        if not self.get_visible() or not len(self.strength):
            return
        (marker,) = self.ownership[self.markers]
        transform = self.axes.transData
        ends = transform.transform(self.endpoints.reshape(-1, 2)).reshape(-1, 2, 2)
        delta = ends[:, 1] - ends[:, 0]
        distances = np.linalg.norm(delta, axis=1)
        radius = renderer.points_to_pixels(
            (marker.get_markersize() + marker.get_markeredgewidth()) / 2
        )
        unit = renderer.points_to_pixels(self.unit)
        # Distinct node symbols that touch or overlap have no exposed link,
        # including when multiple observations would otherwise bend apart.
        centers = np.rint(ends / unit)
        visible = np.linalg.norm(centers[:, 1] - centers[:, 0], axis=1) > np.rint(2 * radius / unit)
        if self.loop_ranks:
            visible[list(self.loop_ranks)] = True
        if not np.any(visible):
            self.set_segments([])
            return
        shifts = (
            delta
            * np.divide(
                np.minimum(distances / 2, radius),
                distances,
                out=np.zeros_like(distances),
                where=distances > 0,
            )[:, None]
        )
        clipped = ends.copy()
        clipped[:, 0] += shifts
        clipped[:, 1] -= shifts
        inverse = transform.inverted()
        segments = list(
            inverse.transform((np.rint(clipped / unit) * unit).reshape(-1, 2)).reshape(-1, 2, 2)
        )
        for i in np.flatnonzero(self.bends):
            arc = _arc(*ends[i], self.bends[i], radius)
            segments[i] = inverse.transform(np.rint(arc / unit) * unit)
        for i, rank in self.loop_ranks.items():
            loop = _self_loop(ends[i, 0], radius, self.axes.bbox.width, rank)
            segments[i] = inverse.transform(np.rint(loop / unit) * unit)
        self.set_segments([segments[i] for i in np.flatnonzero(visible)])
        widths = self.get_linewidths().copy()
        self.draw_rows = visible
        try:
            strength = abs(self.strength[visible])
            self.set_linewidth(
                np.maximum(1, np.rint(strength * (widths[0] / self.unit))) * self.unit
                if widths[0]
                else np.zeros_like(strength)
            )
            super().draw(renderer)
        finally:
            self.draw_rows = slice(None)
            self.set_linewidth(widths)
