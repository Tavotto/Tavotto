"""Matplotlib polar axes driven by worksheet angles in degrees and numeric radii."""

import math
from decimal import ROUND_HALF_UP, Decimal, localcontext

from matplotlib.artist import Artist
from matplotlib.patches import Wedge
from matplotlib.projections.polar import PolarAxes, RadialLocator, RadialTick, ThetaTick
from matplotlib.spines import Spine
from matplotlib.ticker import (
    FixedLocator,
    Formatter,
    Locator,
    MaxNLocator,
    MultipleLocator,
)

from .chartmodel import (
    angular_interval,
    calibrated_angles,
    device_font_em,
    radial_grid_interval,
    rounded_polar_interval,
    tick_mark_arms,
    windows_font_metrics,
)


class _RadiusTicks(Locator):
    def __init__(self, intervals):
        self.intervals = intervals

    def __call__(self):
        lo, hi = sorted(self.axis.get_view_interval())
        step = rounded_polar_interval(hi, lo, self.intervals)
        span = Decimal.from_float(hi) - Decimal.from_float(lo)
        # Both ends of the radial axis have labels, including a partial final interval.
        return [lo + float(i * step) for i in range(math.ceil(span / step))] + [hi]


class _RadiusLabels(Formatter):
    def __init__(self, intervals):
        self.intervals = intervals

    def __call__(self, x, pos=None):
        lo, hi = self.axis.get_view_interval()
        step = rounded_polar_interval(hi, lo, self.intervals)
        digits = max(0, -step.normalize().as_tuple().exponent)
        with localcontext() as context:
            context.rounding = ROUND_HALF_UP
            return f"{Decimal.from_float(float(x)):.{digits}f}"


class _IncludeOrigin(RadialLocator):
    def set_axis(self, axis):
        # Older RadialLocator uses _axes to test whether zero is in range.
        # Bind here so replacement locators also follow the live radial axis.
        self._axes = axis.axes
        super().set_axis(axis)

    def __call__(self):
        return self.base()


class _SpokeRings(MultipleLocator):
    def __init__(self, step):
        super().__init__(step)
        self.step = step

    def tick_values(self, vmin, vmax):
        # Keep the stored increment across zooms that show 1–10 intervals.
        # For a wider or narrower view the original axis chooses a decimal step.
        if 1 <= abs(vmax - vmin) / self.step <= 10:
            return super().tick_values(vmin, vmax)
        return _automatic_rings().tick_values(vmin, vmax)


class _WorksheetRings(_IncludeOrigin):
    """A zero increment selects the automatic decimal locator for the live view."""

    def __init__(self, step):
        super().__init__(_SpokeRings(step) if step else _automatic_rings())

    def _tavotto_step_locator(self, step):
        return _WorksheetRings(step)

    def _tavotto_auto_locator(self):
        return _WorksheetRings(0)


def _automatic_rings():
    return MaxNLocator(nbins=10, steps=[1, 2, 5, 10])


class _CalibratedRings(_IncludeOrigin):
    """Concentric arcs lie strictly inside the radius interval; endpoints own the frame."""

    def __init__(self, step, minor_count, count=None):
        super().__init__(Locator())
        self.step, self.minor_count, self.count = step, minor_count, count

    def interval(self):
        hi = float(self.base.axis.get_view_interval()[1])
        return radial_grid_interval(hi, self.step, self.count)

    def _tavotto_regular_positions(self):
        return [0, self.interval()]

    def _tavotto_auto_locator(self):
        return _CalibratedRings(0, self.minor_count, self.count)

    def _tavotto_step_locator(self, step):
        return _CalibratedRings(step, self.minor_count)

    def _tavotto_minor_locator(self, visible=True):
        return _CalibratedMinorRings((self.minor_count or 1) if visible else 0)

    def __call__(self):
        step = self.interval()
        end = self.base.axis.get_view_interval()[1]
        if self.count in (0, 1):
            return []
        return [i * step for i in range(1, math.ceil(end / step)) if i * step < end]


class _CalibratedMinorRings(Locator):
    def __init__(self, divisions):
        self.divisions = divisions
        self._tavotto_subdivisions = bool(divisions)

    def __call__(self):
        major = self.axis.get_major_locator()
        if not self.divisions or not isinstance(major, _CalibratedRings):
            return []
        end = self.axis.get_view_interval()[1]
        if major.count == 0:
            return []
        if major.count == 1:
            return [
                end * fraction
                for j in range(1, self.divisions + 1)
                if (fraction := 1.1 * j / (self.divisions + 1)) < 1
            ]
        step = major.interval()
        return [
            r
            for i in range(math.ceil(end / step))
            for j in range(1, self.divisions + 1)
            if (r := (i + j / (self.divisions + 1)) * step) < end
        ]


class _CategoryRings(Locator):
    """Keep major rings on multiples of the worksheet step, including after zooming."""

    def __init__(self, step, minor=False):
        self.step = step
        self.offset = 0.5 if minor else 0

    def __call__(self):
        lo, hi = sorted(self.axis.get_view_interval())
        # A wide inspector range still has a bounded number of grid paths.
        step = self.step * max(1, math.ceil(((hi - lo) / self.step) / 256))
        first = math.ceil(lo / step - self.offset)
        last = math.floor(hi / step - self.offset)
        return [(i + self.offset) * step for i in range(first, last + 1)]


class _AngularTicks(FixedLocator):
    """Keep the inspector in the calibrated angular units while PolarAxes draws radians."""

    def __init__(self, scale, schedule, values, digits=None):
        self.scale, self.schedule, self.values = scale, schedule, values
        if digits is None:
            digits = max(
                (-Decimal(str(v)).normalize().as_tuple().exponent for v in values), default=0
            )
        self.digits = min(15, max(0, digits))
        super().__init__(calibrated_angles(values, scale))

    @classmethod
    def with_step(cls, scale, schedule, step):
        end = schedule["end"]
        if not math.isfinite(step) or step <= 0:
            raise ValueError("The angular interval must be positive and finite")
        if not 1 <= end / step <= schedule["max_intervals"]:
            step = schedule["automatic_step"]
        last = math.floor(math.nextafter(end / step, math.inf))
        digits = -Decimal(str(step)).normalize().as_tuple().exponent
        return cls(scale, schedule, [i * step for i in range(last + 1)], digits)

    def _tavotto_tick_values(self):
        return self.values

    def _tavotto_fixed_locator(self, values):
        return _AngularTicks(self.scale, self.schedule, values)

    def _tavotto_step_locator(self, step):
        return self.with_step(self.scale, self.schedule, step)

    def _tavotto_minor_locator(self, visible=True):
        count = self.schedule.get("rim", {}).get("minor_count", 0)
        return _AngularMinorTicks((count or 1) if visible else 0)

    def _tavotto_label_formatter(self, formatter):
        regular = formatter.regular if isinstance(formatter, _AngularLabels) else formatter
        return _AngularLabels(regular, self.values, self.digits)


class _AngularMinorTicks(Locator):
    """Subdivide the live major interval in angular units and stop at the rim end."""

    def __init__(self, divisions):
        self.divisions = divisions
        self._tavotto_subdivisions = bool(divisions)

    def __call__(self):
        major = self.axis.get_major_locator()
        if not isinstance(major, _AngularTicks) or not major.values or not self.divisions:
            return []
        values = sorted(set(major.values))
        end = major.schedule["end"]
        # A one-label count places its next (off-scale) major tick at 110% of the span.
        last = values[-1] - values[-2] if len(values) > 1 else end * 1.1
        positions = [
            value + (stop - value) * (i / (self.divisions + 1))
            for value, stop in zip(values, [*values[1:], values[-1] + last], strict=True)
            for i in range(1, self.divisions + 1)
            if 0 <= value + (stop - value) * (i / (self.divisions + 1)) <= end
        ]
        return calibrated_angles(positions, major.scale)


class _ForegroundLabels(Artist):
    """Paint the displayed labels after both polar grids, using their original Text artists."""

    def __init__(self):
        super().__init__()
        self.labels = []

    def draw(self, renderer):
        for label in self.labels:
            label.draw(renderer)


class _RimTick(ThetaTick):
    """Use the actual outer spine pen and the same physical arm length at both levels."""

    def draw(self, renderer):
        spine = self.axes.spines["top"]
        rim = self.axes._rulers or self.axes._angular_ticks["rim"]
        line = self.tick2line
        visible, size = line.get_visible(), line.get_markersize()
        ink = line.get_markeredgecolor()
        foreground = self.axes._foreground_labels
        label_visible = self.label1.get_visible()
        try:
            if foreground is not None and self.get_visible() and label_visible:
                foreground.labels.append(self.label1)
                self.label1.set_visible(False)
            line.set_visible(visible and spine.get_visible())
            # ThetaTick rotates a two-sided marker with one full arm on each side.
            line.set_markersize(size * rim["length_scale"])
            line.set_markeredgecolor(spine.get_edgecolor())
            super().draw(renderer)
        finally:
            self.label1.set_visible(label_visible)
            line.set_visible(visible)
            line.set_markersize(size)
            line.set_markeredgecolor(ink)


class _OverDataTick(RadialTick):
    """Origin paints the radius labels over the plotted data."""

    def draw(self, renderer):
        label = self.label1
        visible = label.get_visible()
        try:
            if self.get_visible() and visible:
                self.axes._foreground_labels.labels.append(label)
                label.set_visible(False)
            super().draw(renderer)
        finally:
            label.set_visible(visible)


class _RulerTick(RadialTick):
    """The first radial edge follows the label angle even on a full circle."""

    def draw(self, renderer):
        line = self.tick1line
        # RadialTick rotates the full-circle marker for a sector boundary.
        # Restore the ordinary left-edge marker on our vertical scale.
        line.set_marker(line.get_marker())
        visible, size = line.get_visible(), line.get_markersize()
        try:
            line.set_visible(visible and self.axes.spines["left"].get_visible())
            line.set_markersize(
                size * self.axes._rulers["length_scale"] * tick_mark_arms(self.get_tickdir())
            )
            super().draw(renderer)
        finally:
            line.set_visible(visible)
            line.set_markersize(size)


def _ruler_label(ax, tick, angle=None):
    from matplotlib.transforms import ScaledTranslation

    angular = angle is not None
    rulers = ax._rulers
    label = tick.label1
    unit = rulers["unit_pt"]
    size = device_font_em(label.get_fontsize(), unit, rulers["length_scale"])
    em = size * unit
    line = tick.tick2line if angular else tick.tick1line
    outside = line.get_visible() and tick.get_tickdir() in ("out", "inout")
    along, away = rulers["x_offset_em" if angular else "y_offset_em"]
    # Labels clear the nominal arm. Only the painted marks use length_scale.
    gap = rulers["outward" if outside else "inward"] * line.get_markersize() + away * em
    ascent, descent, _ = windows_font_metrics(size)
    baseline = (ascent - descent) / 2
    if angular:
        x, y = math.cos(angle), math.sin(angle)
        tx, ty = gap * x + along * em * y, gap * y - along * em * x
        boundary = math.sin(math.pi / 8) - 1e-12
        label.set_ha("center" if abs(x) < boundary else "right" if x < 0 else "left")
        if abs(y) >= boundary:
            baseline = -descent if y > 0 else ascent
        transform = ax.get_xaxis_text1_transform(0)[0]
    else:
        tx, ty = -gap, along * em
        label.set_ha("right")
        transform = ax.get_yaxis_text1_transform(0)[0]
        line.set_transform(transform)
    label.set_va("baseline")
    dy = ty - baseline * unit
    label.set_transform(
        transform + ScaledTranslation(tx / 72, dy / 72, ax.get_figure().dpi_scale_trans)
    )


def _box_label(label, transform, anchor, shift, size_above):
    """Stand a label's box against its anchor on the side the unit vector ``shift`` points to.

    ``size_above`` is the box height over the baseline in points. The anchor is the
    box corner, or the middle of its side where ``shift`` is horizontal or vertical.
    """
    from matplotlib.transforms import ScaledTranslation

    (tx, ty), (x, y) = anchor, shift
    below = _ARIAL_DESCENT_EM * label.get_fontsize()
    label.set_ha("center" if abs(x) < 1e-8 else "left" if x > 0 else "right")
    label.set_va("baseline")
    if y > 1e-8:
        ty += below
    elif y < -1e-8:
        ty -= size_above
    else:
        ty -= (size_above - below) / 2
    dpi = label.get_figure().dpi_scale_trans
    label.set_transform(transform + ScaledTranslation(tx / 72, ty / 72, dpi))


_ARIAL_ASCENT_EM, _ARIAL_DESCENT_EM = 1854 / 2048, 434 / 2048
# Origin's angle labels carry a raised degree mark that tops the digits: its raise
# (0.41 em) plus the ascent of the 0.68 em superscript.
_ANGLE_LABEL_ABOVE_EM = 1.03
# The last radius label steps this far along the axis, clear of the circle.
_RADIUS_END_SHIFT_EM = 0.6


def _angle_label(ax, tick, angle):
    x, y = math.cos(angle), math.sin(angle)
    gap = ax._label_box["angle_gap"]
    # Within an octant of an axis the box centres on its point, not on a corner.
    boundary = math.sin(math.pi / 8)
    _box_label(
        tick.label1,
        ax.get_xaxis_text1_transform(0)[0],
        (gap * x, gap * y),
        (x if abs(x) >= boundary else 0, y if abs(y) >= boundary else 0),
        _ANGLE_LABEL_ABOVE_EM * tick.label1.get_fontsize(),
    )


def _radius_label(ax, tick, radius):
    angle = math.radians(ax.get_rlabel_position())
    x, y = math.cos(angle), math.sin(angle)
    size = tick.label1.get_fontsize()
    gap = ax._label_box["radial_gap"]
    # The labels sit clockwise of the radius axis; the end one also moves outwards.
    # Where that side is exactly left, right, up or down, the box runs along the axis.
    end = _RADIUS_END_SHIFT_EM * size if math.isclose(radius, ax.get_ylim()[1]) else 0
    _box_label(
        tick.label1,
        ax.get_yaxis_text1_transform(0)[0],
        (gap * y + end * x, -gap * x + end * y),
        (y if abs(y) > 1e-6 else x, -x if abs(x) > 1e-6 else y),
        _ARIAL_ASCENT_EM * size,
    )


class _AngularLabels(Formatter):
    def __init__(self, regular, values, digits):
        self.regular, self.values, self.digits = regular, values, digits

    def set_axis(self, axis):
        super().set_axis(axis)
        if self.regular is not None:
            self.regular.set_axis(axis)

    def set_locs(self, locs):
        super().set_locs(locs)
        if self.regular is not None:
            self.regular.set_locs(self.values)

    def __call__(self, angle, pos=None):
        if pos is None or not 0 <= pos < len(self.values):
            return ""
        value = self.values[pos]
        return (
            format(value, f".{self.digits}f") if self.regular is None else self.regular(value, pos)
        )

    def get_offset(self):
        return self.regular.get_offset() if self.regular is not None else ""


def _label_cell(label):
    from matplotlib.path import Path
    from matplotlib.transforms import Affine2D

    from .chartmanifest import font_box

    # A solid tick background covers the font cell, including the leading
    # above numerals. The renderer supplies the live font size in drawing units.
    height_em = sum(font_box(label)) / label.get_fontsize()

    def outline(x, y, width, height, em):
        transform = Affine2D().scale(width, max(height, height_em * em)).translate(x, y)
        return Path.unit_rectangle().transformed(transform)

    return outline


class WorksheetPolarAxes(PolarAxes):
    def set_angular_axis_position(self, value):
        self.angular_axis_position = float(value)
        self._update_inner_axis(self)

    def draw(self, renderer):
        # The live theta locations, in radians, anchor the labels after a tick,
        # font, or viewport edit.
        locations = self.xaxis.get_majorticklocs()
        for tick, loc in zip(self.xaxis.get_major_ticks(len(locations)), locations, strict=True):
            if self._rulers:
                _ruler_label(self, tick, loc)
                continue
            if self._angular_ticks:
                from matplotlib.transforms import ScaledTranslation

                x, y = math.cos(loc), math.sin(loc)
                # The exact octant boundary uses diagonal alignment on both sides.
                boundary = math.sin(math.pi / 8) - 1e-12
                label = tick.label1
                if "label_background" in self._angular_ticks:
                    label.set_bbox(
                        dict(
                            boxstyle=_label_cell(label),
                            facecolor=self._angular_ticks["label_background"],
                            edgecolor="none",
                        )
                        if self.xaxis._tavotto_tick_background_visible
                        else None
                    )
                label.set_ha("center" if abs(x) < boundary else "right" if x < 0 else "left")
                offset = self._angular_ticks["mark_offset"]
                rim = self._angular_ticks.get("rim")
                if rim and rim["major"] is not None and tick.get_tickdir() in ("out", "inout"):
                    offset += rim["outside_label_offset"]
                length = offset * tick.tick1line.get_markersize()
                pad = length - self._angular_ticks["inset_em"] * label.get_fontsize()
                dy = pad * y
                if abs(y) < boundary:
                    # Numerals on the horizontal diameter centre on their ink.
                    _, height, descent = renderer.get_text_width_height_descent(
                        "0", label.get_fontproperties(), False
                    )
                    dy -= (height / 2 - descent) / renderer.points_to_pixels(1.0)
                    label.set_va("baseline")
                else:
                    label.set_va("bottom" if y > 0 else "top")
                shift = ScaledTranslation(pad * x / 72, dy / 72, self.get_figure().dpi_scale_trans)
                label.set_transform(self.get_xaxis_text1_transform(0)[0] + shift)
                continue
            if self._matrix_sectors:
                angle = (math.degrees(loc) + 180) % 360 - 180
                left = abs(angle) > 90
                tick._set_labelrotation(angle + 180 if left else angle)
                tick.label1.set_rotation_mode("anchor")
                tick.label1.set_ha("right" if left else "left")
                tick.label1.set_va("center_baseline")
                # Radial labels clear the rim by 1.75 major tick lengths. ThetaTick
                # already adds the outward tick and a fixed 7 pt for centred text.
                tick.set_pad(0.75 * tick.tick2line.get_markersize() - 7)
                continue
            if self._worksheet_categories:
                # 新读法左半圆转过 180° 正读，并像来源一样按基线居中；旧图照原样画。
                left = self._category_rim and abs((math.degrees(loc) + 180) % 360 - 180) > 90 + 1e-6
                tick._set_labelrotation(math.degrees(loc) + (180 if left else 0))
                tick.label1.set_rotation_mode("anchor")
                tick.label1.set_ha("right" if left else "left")
                tick.label1.set_va("center_baseline" if self._category_rim else "center")
                continue
            if self._label_box:
                _angle_label(self, tick, loc)
                continue
            x, y = math.cos(loc), math.sin(loc)
            tick.label1.set_ha("center" if abs(x) < 1e-8 else "left" if x > 0 else "right")
            tick.label1.set_va("center" if abs(y) < 1e-8 else "bottom" if y > 0 else "top")
        if self._worksheet_categories:
            # The spokes meet the first ring inside the visible interval.
            lo, hi = self.get_ylim()
            rings = [*self.yaxis.get_majorticklocs(), *self.yaxis.get_minorticklocs()]
            first = min((r for r in rings if lo <= r <= hi), default=lo)
            start = (first - lo) / (hi - lo)
            for tick in (*self.xaxis.get_major_ticks(), *self.xaxis.get_minor_ticks()):
                tick.gridline.set_ydata([start, 1])
        if self._radial_arc is not None:
            for tick in (*self.yaxis.get_major_ticks(), *self.yaxis.get_minor_ticks()):
                tick.gridline.set_xdata(self._radial_arc)
        for tick in self.yaxis.get_major_ticks():
            if self._rulers:
                _ruler_label(self, tick)
                continue
            if self._label_box:
                _radius_label(self, tick, tick.get_loc())
                continue
            tick.label1.set_va("top")
            if self._worksheet_spokes:
                tick.label1.set_ha("right")
        if self._foreground_labels is not None:
            self._foreground_labels.labels.clear()
        return super().draw(renderer)


def configure(ax, policy, columns, inner_axis=None):
    from .chartmodel import spoke_angles

    ax._rulers = policy.get("rulers")
    ax._label_box = None
    ax._worksheet_spokes = "spoke_column" in policy
    ax._worksheet_categories = "angular_category" in policy
    ax._matrix_sectors = "sector_column" in policy
    ax._category_rim = "category_rim" in policy
    ax._angular_ticks = policy.get("angular_ticks")
    ax._angular_clip = None
    ax._foreground_labels = None
    ax._radial_arc = None
    if "angle_scale" in policy:
        if not ax._angular_ticks:
            ax.set_axis_off()
            return
        options = ax._angular_ticks
        if "label_background" in options:
            ax.xaxis._tavotto_tick_background_visible = False
        scale = policy["angle_scale"]
        # Rim, grid and data share the displayed angular interval. Keep the
        # sector tied to the live axes transform across viewport edits.
        angles = calibrated_angles([0, options["end"]], scale)
        bounds = sorted(angles)
        ax._angular_clip = Wedge(
            (0.5, 0.5), 0.5, *map(math.degrees, bounds), transform=ax.transWedge + ax.transAxes
        )
        if options.get("count") in (0, 1):
            ticks = _AngularTicks(scale, options, [0.0] if options["count"] else [], digits=0)
        else:
            ticks = _AngularTicks.with_step(scale, options, angular_interval(options))
        ax.xaxis.set_major_locator(ticks)
        ax.xaxis.set_major_formatter(ticks._tavotto_label_formatter(None))
        ax.grid(False)
        if grid := policy.get("radial_grid"):
            # These grid locations are editable even when this scale has no label artists.
            ax.yaxis._tavotto_grid_locator_fields = {"major_mode", "major_step", "minor_visible"}
            major = _CalibratedRings(**grid)
            ax.yaxis.set_major_locator(major)
            ax.yaxis.set_minor_locator(major._tavotto_minor_locator(bool(grid["minor_count"])))
            ax.tick_params(
                axis="y", which="both", left=False, right=False, labelleft=False, labelright=False
            )
            ax._radial_arc = [angle / math.tau for angle in angles]
        else:
            ax.set_yticks([])
        ax.patch.set_visible(False)
        ax.set_frame_on(False)
        ax.tick_params(axis="x", bottom=False, top=False, labelbottom=True, labeltop=False)
        if rim := options.get("rim"):
            ax.xaxis._tick_class = _RimTick
            ax.xaxis.reset_ticks()
            ax.set_frame_on(True)
            ax.spines["polar"].set_visible(False)
            arc = Spine.arc_spine(ax, "top", (0.5, 0.5), 0.5, 0, 360)
            arc.set_transform(ax.transWedge + ax.transAxes)
            arc.set_bounds(*bounds)
            arc.set_linewidth(rim["linewidth"])
            arc.set_visible(rim["visible"])
            ax.spines["top"] = arc
            if "label_background" in options:
                foreground = ax._foreground_labels = _ForegroundLabels()
                foreground.set_zorder(
                    max(ax.xaxis.get_zorder(), ax.yaxis.get_zorder(), arc.get_zorder()) + 0.01
                )
                ax.add_artist(foreground)
            for spine in ax.spines.values():
                spine.set_edgecolor(rim["color"])
            ax.xaxis.set_minor_locator(_AngularMinorTicks(rim["minor_count"]))
            for level in ("major", "minor"):
                direction = rim[level]
                ax.tick_params(
                    axis="x",
                    which=level,
                    bottom=False,
                    top=direction is not None,
                    direction=direction or "in",
                )
        return
    if "bar_inner_ratio" in policy:
        ax.set_xticks([])
        ax.set_yticks([])
        if inner_axis is None:
            ax.set_axis_off()
        else:
            del ax.spines["inner"]  # PolarAxes.draw would move it to the edge of the bars.
            ax.spines["polar"].set_visible(False)
            ax.patch.set_visible(False)
            ring = Spine.circular_spine(ax, (0.5, 0.5), 0)
            ax.spines["bottom"] = ring
            ring.set_zorder(0.5)  # Draw the axis before the worksheet bars.
            ring.set_edgecolor(inner_axis["color"])
            ring.set_visible(inner_axis["visible"])
            ax._tavotto_angular_axis_units = inner_axis["units"]
            ax.angular_axis_position = inner_axis["position"]
            ax.xaxis.set_visible(False)
            ax.yaxis.set_visible(False)

        def follow_bar_range(owner):
            lo, hi = owner.get_ylim()
            hole = policy["bar_inner_ratio"]
            owner.set_rorigin(lo - hole * (hi - lo))
            if inner_axis is not None:
                # The angular edge can pass the centre or extend past the plot.
                # Positive relative values move toward the centre from radial From.
                offset = (
                    -owner.angular_axis_position / 100
                    if owner._tavotto_angular_axis_units == "percent"
                    else (owner.angular_axis_position - lo) / (hi - lo)
                )
                radius = abs((hole + offset) / (1 + hole)) / 2
                if not math.isfinite(radius):
                    raise ValueError("Angular axis exceeds the finite polar projection")
                ring.set_patch_circle((0.5, 0.5), radius)

        if inner_axis is not None:
            ax._update_inner_axis = follow_bar_range
        ax.callbacks.connect("ylim_changed", follow_bar_range)
        follow_bar_range(ax)
        return
    if ax._matrix_sectors:
        names = columns[policy["sector_column"]]
        ax.set_xticks(spoke_angles(len(names), offset=0.5), labels=names)
        ax.set_rorigin(0)
        ax.yaxis.set_major_locator(FixedLocator([]))
        ax.tick_params(axis="x", which="major", color=policy["rim_color"])
        ax.spines["polar"].set_edgecolor(policy["rim_color"])
        ax.grid(False)
        # PolarAxes.draw enables any inner spine again when the lower radius is positive.
        # This unframed matrix hole only needs the wedge clip.
        del ax.spines["inner"]
        return
    if ax._worksheet_categories:
        names = list(dict.fromkeys(columns[policy["angular_category"]]))
        locs = spoke_angles(policy["angular_period"])[: len(names)]
        ax.set_xticks(locs, labels=names[: len(locs)])
        # 有来源外圈时刻度朝里，标签紧贴外圈。
        ax.tick_params(axis="x", pad=0 if ax._category_rim else 2, length=0)
        ax.xaxis.set_minor_locator(
            FixedLocator(
                [(angle - math.pi / policy["angular_period"]) % math.tau for angle in locs]
            )
        )
        step = policy["radial_step"]
        ax.yaxis.set_major_locator(_IncludeOrigin(_CategoryRings(step)))
        ax.yaxis.set_minor_locator(_CategoryRings(step, minor=True))
        ax.spines["inner"].set_visible(False)
        if ax._category_rim:
            # PolarAxes.draw 会按半径下限重新显示内圈，只能让它不上色。
            ax.spines["inner"].set_edgecolor("none")
        ax.tick_params(axis="y", labelleft=False, labelright=False, length=0)

        def follow_range(owner):
            lo, hi = owner.get_ylim()
            owner.set_rorigin(lo - policy["inner_ratio"] * (hi - lo))

        ax.callbacks.connect("ylim_changed", follow_range)
        follow_range(ax)
        return
    if ax._worksheet_spokes:
        labels = columns[policy["spoke_column"]]
        if ax._rulers:
            ax.xaxis._tick_class = _RimTick
            ax.yaxis._tick_class = _RulerTick
            ax.xaxis.reset_ticks()
            ax.yaxis.reset_ticks()
            ax.spines["polar"].set_visible(False)
            rim = Spine.arc_spine(ax, "top", (0.5, 0.5), 0.5, 0, 360)
            rim.set_transform(ax.transWedge + ax.transAxes)
            ax.spines["top"] = rim
            radial = Spine.linear_spine(ax, "left")
            radial.set_transform(ax.get_yaxis_text1_transform(0)[0])
            ax.spines["left"] = radial
            # Both scales are beneath the translucent worksheet regions.
            ax.set_axisbelow(True)
            rim.set_zorder(0.6)
            radial.set_zorder(0.6)
        ax.set_xticks(spoke_angles(len(labels)), labels=labels)
        ax.tick_params(axis="x", pad=2, length=0)
        ax.set_rlabel_position(policy["label_angle_deg"])
        step = policy["radial_step"]
        ax.yaxis.set_major_locator(
            _WorksheetRings(step) if ax._rulers else _IncludeOrigin(_SpokeRings(step))
        )
        return
    if "label_box" in policy:
        ax.yaxis._tick_class = _OverDataTick
        ax.yaxis.reset_ticks()
        foreground = ax._foreground_labels = _ForegroundLabels()
        foreground.set_zorder(4.9)  # Over the data, under a legend.
        ax.add_artist(foreground)
    step = policy["angular_step_deg"]
    ax.xaxis.set_major_locator(
        FixedLocator([math.radians(i * step) for i in range(math.ceil(360 / step))])
    )
    ax.tick_params(axis="x", pad=2, length=0)
    ax.set_rlabel_position(policy["label_angle_deg"])
    ax.yaxis.set_major_locator(_IncludeOrigin(_RadiusTicks(policy["radial_intervals"])))
    ax.yaxis.set_major_formatter(_RadiusLabels(policy["radial_intervals"]))
