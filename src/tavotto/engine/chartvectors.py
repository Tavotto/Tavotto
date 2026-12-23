"""Draw worksheet vectors with data-space anchors and fixed-size arrowheads."""

import numpy as np
from matplotlib.collections import PolyCollection
from matplotlib.path import Path
from matplotlib.transforms import Affine2D


class VectorCollection(PolyCollection):
    def __init__(self, ax, xy, columns, scale, style, palette, norm, render_scale):
        spec = scale["vectors"]
        self._tavotto_vector_data = (
            np.asarray(columns[spec["direction"]], dtype=float),
            np.asarray(columns[spec["magnitude"]], dtype=float),
        )
        self.factor = spec["factor"]
        self.head_length = spec["head_length_pt"] / render_scale
        self.page_unit = spec.get("page_unit_pt", 0) / render_scale
        self.half_angle = np.deg2rad(spec["head_angle"] / 2)
        super().__init__(
            [],
            offsets=xy,
            offset_transform=ax.transData,
            transform=Affine2D(),
            array=np.asarray(columns[scale["column"]], dtype=float),
            cmap=palette,
            norm=norm,
            linewidths=style.get("linewidth", 1) / render_scale,
            edgecolors="none",
            alpha=style.get("alpha", 1),
            zorder=2,
        )

    def draw(self, renderer):
        # In this vector representation a unit magnitude spans one vertical
        # data unit at the current zoom. Direction is measured on the page.
        scale_y = abs(self.axes.transData.get_affine().get_matrix()[1, 1])
        direction, magnitude = self._tavotto_vector_data
        radians = np.deg2rad(np.remainder(direction, 360))
        along = np.column_stack((np.cos(radians), np.sin(radians)))
        length = magnitude * scale_y
        unit = renderer.points_to_pixels(self.page_unit)
        if unit:
            # A page-grid endpoint is quantised before applying the vector
            # multiplier. Round the downward page coordinate before subtracting.
            anchors = self.get_offset_transform().transform(self.get_offsets())
            baseline = (self.axes.figure.bbox.ymax - anchors[:, 1]) / unit
            length = (
                np.floor(baseline + 0.5) - np.floor(baseline - length / unit + 0.5 + 1e-10)
            ) * unit
        tip = along * (length * self.factor)[:, None]
        if unit:
            tip = np.rint(tip / unit) * unit
            distance = np.hypot(tip[:, 0], tip[:, 1])[:, None]
            np.divide(tip, distance, out=along, where=distance != 0)
        across = np.column_stack((-along[:, 1], along[:, 0]))
        head = renderer.points_to_pixels(self.head_length)
        base = tip - along * (head * np.cos(self.half_angle))
        wing = across * (head * np.sin(self.half_angle))
        left, right = base + wing, base - wing
        if unit:
            left = np.rint(left / unit) * unit
            right = np.rint(right / unit) * unit
        pen = across * renderer.points_to_pixels(self.get_linewidths()[0] / 2)
        # Two closed subpaths keep the head full size even on a short shaft.
        # Both wind in the same direction, including where the fills overlap.
        vertices = np.stack((-pen, tip - pen, tip + pen, pen, -pen, tip, left, right, tip), axis=1)
        # Keep the worksheet row and its colour value when the arrow has no extent.
        vertices[(tip == 0).all(axis=1)] = 0
        if unit:
            vertices += (np.rint(anchors / unit) * unit - anchors)[:, None, :]
        codes = [
            Path.MOVETO,
            Path.LINETO,
            Path.LINETO,
            Path.LINETO,
            Path.CLOSEPOLY,
            Path.MOVETO,
            Path.LINETO,
            Path.LINETO,
            Path.CLOSEPOLY,
        ]
        self.set_verts_and_codes(vertices, [codes] * len(vertices))
        super().draw(renderer)
