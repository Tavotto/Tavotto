"""Draw a component grid with the ordinary Matplotlib tick locators on a ternary page."""

import numpy as np
from matplotlib import ticker
from matplotlib.axes import Axes
from matplotlib.axis import XAxis, XTick, YAxis, YTick
from matplotlib.markers import MarkerStyle
from matplotlib.transforms import ScaledTranslation, Transform

from . import chartbars, chartmodel
from .chartlogticks import BoundedLinearIntervals


class _ComponentGrid(Transform):
    input_dims = output_dims = 2
    has_inverse = False

    def __init__(self, x_vertex, component, *, interior=True):
        super().__init__()
        self.left = x_vertex == "left"
        self.component = component
        self.interior = interior

    @staticmethod
    def _at_vertex(fraction):
        # Repeated thirds from a locator can land one ULP inside a vertex.
        tolerance = 8 * np.finfo(float).eps
        return (fraction <= tolerance) | (fraction >= 1 - tolerance)

    def transform_non_affine(self, values):
        # On a constant-A line, B runs from zero to the remaining fraction.
        # Both end vertices already belong to the triangle's own outline.
        if self.component == "y":
            across, b = values.T
            positions = np.column_stack((b / 2 + across * (1 - b), b))
            if self.interior:
                positions[self._at_vertex(b)] = np.nan
            return positions
        a, across = values.T
        b = across * (1 - a)
        horizontal = a + b / 2
        from_right = self.left if self.component == "x" else not self.left
        positions = np.column_stack((1 - horizontal if from_right else horizontal, b))
        if self.interior:
            positions[self._at_vertex(a)] = np.nan
        return positions


class ComponentLabels(ticker.Formatter):
    def __init__(self, digits=None):
        self.digits = digits

    def __call__(self, value, pos=None):
        digits = self.digits
        if digits is None:
            step = getattr(self.axis.get_major_locator(), "step", None)
            interval = value if step is None else step
            digits = chartbars.interval_digits(interval)
        return chartbars.format_row_number(value, {"mode": "fixed", "digits": digits})


class ComponentLocator(BoundedLinearIntervals):
    def _tavotto_step_locator(self, step):
        return ComponentLocator(step, self.maximum, self.minor_count)

    def _tavotto_label_formatter(self, formatter):
        if isinstance(formatter, ticker.FormatStrFormatter):
            for digits in range(4):
                if formatter.fmt == f"%.{digits}f":
                    return ComponentLabels(digits)
        return formatter


class _SlopeTick(YTick):
    def update_position(self, loc):
        super().update_position(loc)
        transform = self.axes.get_yaxis_transform("tick1")
        dpi = self.figure.dpi_scale_trans
        direction = self.get_tickdir()
        arm = self.tick1line.get_markersize() / chartmodel.tick_mark_arms(direction)
        for side, tick, label in (
            (-1, self.tick1line, self.label1),
            (1, self.tick2line, self.label2),
        ):
            outside = tick.get_visible() and direction in ("out", "inout")
            dx, dy = chartmodel.component_tick_label_offset(
                side, arm, outside, label.get_size(), base=False
            )
            label.set_verticalalignment("baseline")
            label.set_transform(transform + ScaledTranslation(dx / 72, -dy / 72, dpi))


class _BaseTick(XTick):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.gridline.set_transform(self.axes.base_grid_transform)
        self.tick1line.set_transform(self.axes.base_edge_transform)

    def _apply_tickdir(self, direction):
        super()._apply_tickdir(direction)
        marker = MarkerStyle(self.tick1line.get_marker())
        self.tick1line.set_marker(marker.rotated(deg=self.axes.base_side * 30))

    def update_position(self, loc):
        super().update_position(loc)
        direction = self.get_tickdir()
        arm = self.tick1line.get_markersize() / chartmodel.tick_mark_arms(direction)
        outside = self.tick1line.get_visible() and direction in ("out", "inout")
        dx, dy = chartmodel.component_tick_label_offset(
            self.axes.base_side, arm, outside, self.label1.get_size(), base=True
        )
        dpi = self.figure.dpi_scale_trans
        self.label1.set_verticalalignment("baseline")
        self.label1.set_transform(
            self.axes.base_edge_transform + ScaledTranslation(dx / 72, -dy / 72, dpi)
        )


class _BottomAxis(XAxis):
    _tick_class = _BaseTick


class _UpperTick(XTick):
    """The third component starts at the apex and increases towards the base."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.gridline.set_transform(self.axes.upper_grid_transform)
        self.tick1line.set_transform(self.axes.upper_edge_transform)
        self.tick1line.set_ydata([1])
        self.label1.set_y(1)

    def update_position(self, loc):
        super().update_position(loc)
        direction = self.get_tickdir()
        arm = self.tick1line.get_markersize() / chartmodel.tick_mark_arms(direction)
        outside = self.tick1line.get_visible() and direction in ("out", "inout")
        gap = arm * (1.75 if outside else 1.125)
        side = self.axes.base_side
        dx = side * gap / 2
        dy = gap * np.sqrt(3) / 2 + self.label1.get_size() * 0.23
        dpi = self.figure.dpi_scale_trans
        self.label1.set_horizontalalignment("right" if side < 0 else "left")
        self.label1.set_verticalalignment("baseline")
        self.label1.set_transform(
            self.axes.upper_edge_transform + ScaledTranslation(dx / 72, dy / 72, dpi)
        )


class _BaseAxis(XAxis):
    _tick_class = _BaseTick

    def _get_shared_axis(self):
        # Setting fixed labels must not rescale a frame axis, even when the
        # locator includes an off-page label on either end.
        return []

    def get_view_interval(self):
        return (0.0, 1.0)


class _UpperAxis(_BaseAxis):
    _tick_class = _UpperTick


class _SlopeAxis(YAxis):
    _tick_class = _SlopeTick


class TernaryAxes(Axes):
    def __init__(self, *args, x_vertex, base_ticks=False, cyclic=False, **kwargs):
        self.base_side = -1 if x_vertex == "left" else 1
        self._base_ticks = base_ticks
        self.cyclic = cyclic
        self._tavotto_tick_pens = {}
        if cyclic:
            self.base_side *= -1
        component = "x" if cyclic else "z"
        self._base_grid = _ComponentGrid(x_vertex, component)
        self._base_edge = _ComponentGrid(x_vertex, component, interior=False)
        self._upper_edge = _ComponentGrid(x_vertex, "z", interior=False)
        self._upper_grid = _ComponentGrid(x_vertex, "z")
        self._component_grid = _ComponentGrid(x_vertex, "x")
        self._ordinate_grid = _ComponentGrid(x_vertex, "y")
        self._ordinate_edge = _ComponentGrid(x_vertex, "y", interior=False)
        super().__init__(*args, **kwargs)
        self.yaxis.set_major_formatter(ComponentLabels())
        if self._base_ticks:
            self.zaxis.set_major_formatter(ComponentLabels())
        for spine in self.spines.values():
            spine.set_visible(False)
        if cyclic:
            self.xaxis.set_major_formatter(ComponentLabels())
        else:
            self.tick_params(
                axis="x", which="both", bottom=False, top=False, labelbottom=False, labeltop=False
            )
            self.xaxis._tavotto_grid_locator_fields = {"major_mode", "major_step", "minor_visible"}

    def _init_axis(self):
        self.xaxis = (_BottomAxis if self.cyclic else XAxis)(self, clear=False)
        self.yaxis = _SlopeAxis(self, clear=False)
        if self._base_ticks:
            self.zaxis = (_UpperAxis if self.cyclic else _BaseAxis)(self)
            self.zaxis.set_label_coords(0.5, 0)
        for side in ("bottom", "top"):
            self.spines[side].register_axis(self.xaxis)
        for side in ("left", "right"):
            self.spines[side].register_axis(self.yaxis)

    def _set_lim_and_transforms(self):
        super()._set_lim_and_transforms()
        self._xaxis_transform = self._component_grid + self.transAxes
        self._yaxis_transform = self._ordinate_grid + self.transAxes
        self._slope_transform = self._ordinate_edge + self.transAxes
        self.upper_grid_transform = self._upper_grid + self.transAxes
        self.upper_edge_transform = self._upper_edge + self.transAxes
        self.base_grid_transform = self._base_grid + self.transAxes
        self.base_edge_transform = self._base_edge + self.transAxes

    def get_yaxis_transform(self, which="grid"):
        return self._yaxis_transform if which == "grid" else self._slope_transform

    def get_children(self):
        artists = super().get_children()
        if self._base_ticks:
            artists.append(self.zaxis)
        return artists

    def get_zticklabels(self, minor=False, which=None):
        return self.zaxis.get_ticklabels(minor=minor, which=which)

    def set_zticks(self, ticks, labels=None, **kwargs):
        return self.zaxis.set_ticks(ticks, labels, **kwargs)

    def tick_params(self, axis="both", **kwargs):
        if axis == "z":
            self.zaxis.set_tick_params(**kwargs)
        else:
            super().tick_params(axis=axis, **kwargs)
