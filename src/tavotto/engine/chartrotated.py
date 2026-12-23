"""Cartesian axes whose data frame rotates to fit its physical page rectangle."""

import math

from matplotlib.axes import Axes
from matplotlib.axis import XAxis, XTick, YAxis, YTick
from matplotlib.markers import MarkerStyle
from matplotlib.patches import Polygon
from matplotlib.transforms import Affine2D, Affine2DBase, ScaledTranslation


class _FittedRotation(Affine2DBase):
    def __init__(self, bounds, angle):
        super().__init__()
        self.bounds = bounds
        self.angle = angle
        self.set_children(bounds)

    def get_matrix(self):
        if self._invalid:
            x, y, w, h = self.bounds.bounds
            c, s = abs(math.cos(self.angle)), abs(math.sin(self.angle))
            fit = min(w / (w * c + h * s), h / (w * s + h * c))
            cx, cy = x + w / 2, y + h / 2
            self._mtx = (
                Affine2D()
                .translate(-cx, -cy)
                .scale(fit)
                .rotate(self.angle)
                .translate(cx, cy)
                .get_matrix()
            )
            self._inverted = None
            self._invalid = 0
        return self._mtx


class _RotatedTick:
    def _apply_tickdir(self, tickdir):
        super()._apply_tickdir(tickdir)
        for line in (self.tick1line, self.tick2line):
            line.set_marker(MarkerStyle(line.get_marker()).rotated(rad=self.axes.frame_rotation))


class _FrameXTick(_RotatedTick, XTick):
    pass


class _FrameYTick(_RotatedTick, YTick):
    pass


class _FrameXAxis(XAxis):
    _tick_class = _FrameXTick


class _FrameYAxis(YAxis):
    _tick_class = _FrameYTick


class RotatedAxes(Axes):
    def __init__(self, *args, frame_rotation, **kwargs):
        self.frame_rotation = math.radians(frame_rotation)
        super().__init__(*args, **kwargs)

    def _init_axis(self):
        self.xaxis = _FrameXAxis(self, clear=False)
        self.yaxis = _FrameYAxis(self, clear=False)
        for side in ("bottom", "top"):
            self.spines[side].register_axis(self.xaxis)
        for side in ("left", "right"):
            self.spines[side].register_axis(self.yaxis)

    def _set_lim_and_transforms(self):
        super()._set_lim_and_transforms()
        rotation = _FittedRotation(self.bbox, self.frame_rotation)
        self.transData += rotation
        self.transAxes += rotation
        self._xaxis_transform += rotation
        self._yaxis_transform += rotation

    def _edge_text(self, transform, dx, dy, pad):
        # The glyphs stay upright. Apply the padding along the normal of the edge.
        x, y = Affine2D().rotate(self.frame_rotation).transform((dx, dy))
        shift = ScaledTranslation(x * pad / 72, y * pad / 72, self.figure.dpi_scale_trans)
        horizontal = "center" if abs(x) < 1e-8 else ("left" if x > 0 else "right")
        vertical = "center" if abs(y) < 1e-8 else ("bottom" if y > 0 else "top")
        return transform + shift, vertical, horizontal

    def get_xaxis_text1_transform(self, pad_points):
        return self._edge_text(self.get_xaxis_transform("tick1"), 0, -1, pad_points)

    def get_xaxis_text2_transform(self, pad_points):
        return self._edge_text(self.get_xaxis_transform("tick2"), 0, 1, pad_points)

    def get_yaxis_text1_transform(self, pad_points):
        return self._edge_text(self.get_yaxis_transform("tick1"), -1, 0, pad_points)

    def get_yaxis_text2_transform(self, pad_points):
        return self._edge_text(self.get_yaxis_transform("tick2"), 1, 0, pad_points)

    def _gen_axes_patch(self):
        return Polygon([(0, 0), (1, 0), (1, 1), (0, 1)], closed=True)
