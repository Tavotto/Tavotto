"""Major marks, label cadence and minor subdivisions on a base-ten chart axis."""

import math
from copy import copy

import numpy as np
from matplotlib import ticker
from matplotlib.scale import LogScale, SymmetricalLogTransform

from tavotto.engine import chartmodel

from .patchspec import make_patch, with_patch_value


def _automatic_ticks(lo, hi, maximum):
    target = min(9, maximum)
    for bins in (target, target - 1):
        ticks = ticker.MaxNLocator(nbins=bins, steps=[1, 2, 5, 10]).tick_values(lo, hi)
        if np.count_nonzero((ticks >= lo) & (ticks <= hi)) <= target:
            break
    return ticks


class BoundedLinearIntervals(ticker.MultipleLocator):
    """Retain the specified step while the visible span fits the interval budget."""

    def __init__(self, step, maximum, minor_count):
        super().__init__(step)
        self.step = step
        self.maximum = maximum
        self.minor_count = minor_count

    def _tavotto_step_locator(self, step):
        return BoundedLinearIntervals(step, self.maximum, self.minor_count)

    def _tavotto_minor_locator(self, visible=True):
        if not visible:
            return ticker.NullLocator()
        return ticker.AutoMinorLocator((self.minor_count or 1) + 1)

    def _tavotto_major_interval(self):
        # A wide view may have selected a different major interval.
        ticks = self()
        return float(abs(ticks[1] - ticks[0])) if len(ticks) >= 2 else self.step

    def _tavotto_subdivision_step(self):
        return chartmodel.subdivision_step(self._tavotto_major_interval(), self.minor_count)

    def tick_values(self, vmin, vmax):
        lo, hi = sorted((float(vmin), float(vmax)))
        if (hi - lo) / self.step > self.maximum:
            return _automatic_ticks(lo, hi, self.maximum)
        return super().tick_values(lo, hi)


class _LogWithLinearRegion(LogScale):
    """Keep the log command and its positive limits while changing the transform."""

    def __init__(self, axis, threshold, span):
        super().__init__(axis)
        # Matplotlib divides linscale by (1 - base**-1). Origin stores
        # the final displayed span in decades, including that factor.
        self._transform = SymmetricalLogTransform(10, threshold, span * 0.9)


class LogIntervals(ticker.LogLocator):
    def __init__(self, policy):
        # All decades representable by an IEEE double fit in this budget.
        super().__init__(base=10, numticks=640)
        self.policy = policy
        self.threshold = policy.get("linear_region", (0,))[0]

    def additive(self, lo, hi):
        lo = max(self.threshold, lo)
        return lo > 0 and math.log10(hi) - math.log10(lo) <= self.policy["linear_decades"] + 1e-12

    def tick_values(self, vmin, vmax):
        lo, hi = sorted((float(vmin), float(vmax)))
        if lo != hi and self.additive(lo, hi):
            step = self.policy["increment"]
            maximum = self.policy["max_ticks"]
            # Check the size before allocating any MultipleLocator array.
            if step > 0 and (hi - lo) / step < maximum + 1:
                ticks = ticker.MultipleLocator(step).tick_values(lo, hi)
                count = np.count_nonzero((ticks >= lo * (1 - 1e-12)) & (ticks <= hi * (1 + 1e-12)))
                if 0 < count <= maximum:
                    return ticks
            return _automatic_ticks(lo, hi, maximum)
        decades = self.all_decades(lo, hi)
        if self.axis is not None and isinstance(self.axis.get_minor_locator(), DecadeRemainders):
            return decades[self.label_mask(decades, lo, hi)]
        return decades

    def all_decades(self, lo, hi):
        with np.errstate(over="ignore", under="ignore"):
            ticks = super().tick_values(lo, hi)
        ticks = ticks[(ticks > 0) & np.isfinite(ticks)]
        if self.threshold:
            ticks = np.r_[0.0, ticks[ticks >= self.threshold * (1 - 1e-12)]]
        return ticks

    def label_interval(self, lo, hi):
        if self.additive(lo, hi):
            return 0, 1
        lo = max(self.threshold, lo)
        if self.policy.get("label_from") == "upper":
            anchor = math.ceil(math.log10(hi) - 1e-12)
            decades = anchor - math.ceil(math.log10(lo) - 1e-12) + 1
        else:
            anchor = math.floor(math.log10(lo) + 1e-12)
            decades = math.floor(math.log10(hi) + 1e-12) - anchor + 1
        stride = max(
            1, int(self.policy["increment"]), math.ceil(decades / self.policy["max_ticks"])
        )
        return anchor, stride

    def label_mask(self, values, lo, hi):
        anchor, stride = self.label_interval(lo, hi)
        if stride == 1:
            return np.ones(len(values), dtype=bool)
        return np.array(
            [v <= 0 or (round(math.log10(v)) - anchor) % stride == 0 for v in values], dtype=bool
        )

    def _tavotto_minor_locator(self, visible=True):
        if not visible:
            return DecadeRemainders(self)
        count = self.policy.get("minor_count") or chartmodel.DEFAULT_LOG_MINOR_COUNT
        subs = self.policy.get("decade_subs") or list(
            range(2, chartmodel.DEFAULT_LOG_MINOR_COUNT + 2)
        )
        return MinorIntervals(self, count, subs)

    def _tavotto_label_formatter(self, formatter):
        if isinstance(formatter, IntervalLabels) and formatter.locator is self:
            return formatter
        return IntervalLabels(self, formatter)


class DividedLabels(ticker.Formatter):
    """Format tick values in display units, keeping locators and limits in data units."""

    def __init__(self, divisor, formatter):
        self.divisor = divisor
        if isinstance(formatter, ticker.FormatStrFormatter) and formatter.fmt.endswith("f"):
            from .chartplanetext import FixedScaleLabels

            self.delegate = FixedScaleLabels(formatter.fmt)
        else:
            self.delegate = copy(formatter)
        # ScalarFormatter also consults its axis for precision and offsets.
        # Keep the original formatter on the real axis for undo.
        self.delegate.set_axis(None)
        self.delegate.create_dummy_axis()

    def set_locs(self, locs):
        super().set_locs(locs)
        self.delegate.axis.set_view_interval(*(self.axis.get_view_interval() / self.divisor))
        self.delegate.set_locs(np.asarray(locs) / self.divisor)

    def __call__(self, value, pos=None):
        return self.delegate(value / self.divisor, pos)

    def get_offset(self):
        return self.delegate.get_offset()


class IntervalLabels(ticker.Formatter):
    """Keep format selection independent from which drawn marks carry labels."""

    def __init__(self, locator, delegate):
        self.locator = locator
        self.delegate = delegate

    def set_axis(self, axis):
        super().set_axis(axis)
        self.delegate.set_axis(axis)

    def set_locs(self, locs):
        super().set_locs(locs)
        self.delegate.set_locs(locs)

    def get_offset(self):
        return self.delegate.get_offset()

    def format_ticks(self, values):
        labels = self.delegate.format_ticks(values)
        if self.axis.get_major_locator() is not self.locator:
            return labels
        keep = self.locator.label_mask(values, *sorted(self.axis.get_view_interval()))
        return [label if show else "" for label, show in zip(labels, keep, strict=True)]

    def __call__(self, value, pos=None):
        if self.axis.get_major_locator() is self.locator:
            if not self.locator.label_mask([value], *sorted(self.axis.get_view_interval()))[0]:
                return ""
        return self.delegate(value, pos)


class DecadeRemainders(ticker.Locator):
    """With subdivisions off, intervening decades carry the secondary tick pen."""

    _tavotto_subdivisions = False

    def __init__(self, major):
        self.major = major

    def __call__(self):
        lo, hi = sorted(self.axis.get_view_interval())
        if self.major.additive(lo, hi):
            return np.array([])
        values = self.major.all_decades(lo, hi)
        return values[~self.major.label_mask(values, lo, hi)]


class MinorIntervals(ticker.Locator):
    def __init__(self, major, count, subs):
        self.major = major
        self.count = count
        self.subs = subs

    def __call__(self):
        lo, hi = sorted(self.axis.get_view_interval())
        if self.major.additive(lo, hi):
            marks = self.major.tick_values(lo, hi)
            if len(marks) < 2:
                return np.array([])
            step = (marks[1] - marks[0]) / (self.count + 1)
            if step <= 0:
                return np.array([])
            return ticker.MultipleLocator(step).tick_values(lo, hi)
        # Explicit subs retain the minor grid even across many decades.
        with np.errstate(over="ignore", under="ignore"):
            ticks = ticker.LogLocator(base=10, subs=self.subs, numticks=640).tick_values(lo, hi)
        ticks = ticks[(ticks > 0) & np.isfinite(ticks)]
        if threshold := self.major.threshold:
            linear = np.linspace(0, threshold, self.count + 2)[1:-1]
            return np.r_[linear, ticks[ticks > threshold]]
        return ticks


class SubdivisionLabels(ticker.Formatter):
    """Use the live numeric format on selected multiples within each decade."""

    def __init__(self, major):
        self.major = major
        self.subs = major.policy["label_subs"]

    def __call__(self, value, pos=None):
        if (
            value <= 0
            or not math.isfinite(value)
            or not isinstance(self.axis.get_minor_locator(), MinorIntervals)
            or self.major.additive(*sorted(self.axis.get_view_interval()))
        ):
            return ""
        multiple = 10 ** (math.log10(value) % 1)
        if not any(math.isclose(multiple, sub, rel_tol=1e-12) for sub in self.subs):
            return ""
        formatter = self.axis.get_major_formatter()
        if isinstance(formatter, IntervalLabels):
            formatter = formatter.delegate
        return formatter(value, pos)


def numeric_interval(span, step, maximum, minimum=0):
    """Keep a stored linear increment until the view exceeds its interval budget.

    Wider ranges select a 1, 2 or 5 multiple. Keep the authored interval in
    the model so narrowing the view can recover it, even after a native save.
    """
    if not math.isfinite(span) or span <= 0 or step <= 0:
        raise ValueError("Invalid numeric tick range")
    if minimum * (1 + 1e-12) < span / step <= maximum * (1 + 1e-12):
        return step
    return _automatic_interval(span)


def _automatic_interval(span):
    unit = 10.0 ** math.floor(math.log10(span))
    for bound, scale in ((2.1, 0.2), (4.5, 0.5), (9, 1)):
        if span < unit * bound:
            return unit * scale
    return 2 * unit


def _break_ticks(axis, lo, a, b, hi):
    """Keep the displayed step until a retained interval needs automatic spacing."""
    major, minor = axis.get_majorticklocs(), axis.get_minorticklocs()
    step = major[1] - major[0] if len(major) >= 2 else 0
    # A short interval switches that piece and all following ones to
    # automatic spacing. Earlier ticks stay on the authored grid.
    minimum = 0.9 * step
    if min(a - lo, hi - b) < minimum and isinstance(
        axis.get_major_locator(), ticker.MultipleLocator
    ):
        reset_first = a - lo < minimum
        ranges = ((lo, a), (b, hi)) if reset_first else ((b, hi),)

        def marks(values, divisions):
            pieces = [] if reset_first else [values[values < a]]
            for start, stop in ranges:
                delta = _automatic_interval(stop - start) / divisions
                ticks = ticker.MultipleLocator(delta).tick_values(start, stop)
                pieces.append(ticks[(ticks >= start) & (ticks <= stop)])
            return np.concatenate(pieces)

        if len(minor) and isinstance(axis.get_minor_locator(), ticker.MultipleLocator):
            ticks = axis.get_minor_locator().tick_values(lo, hi)
            if len(ticks) > 1 and ticks[1] > ticks[0]:
                minor = marks(minor, 1 + chartmodel.subdivision_count(step, ticks[1] - ticks[0]))
        major = marks(major, 1)
        # Each automatic interval has its own label precision. An explicit
        # format or a shared scientific offset still belongs to the whole axis.
        labels = axis.get_major_formatter()
        if isinstance(labels, ticker.ScalarFormatter):
            low, high = copy(labels), copy(labels)
            low.set_locs(major[(major >= lo) & (major < a)])
            high.set_locs(major[(major > b) & (major <= hi)])
            if not (low.get_offset() or high.get_offset()):
                axis.set_major_formatter(lambda v, pos: (low if v < a else high)(v, pos))
    for values, install in ((major, axis.set_major_locator), (minor, axis.set_minor_locator)):
        install(ticker.FixedLocator(values[(values < a) | (values > b)]))


def _apply_linear_break(axis, limits, length_scale):
    """Project only the retained intervals. The worksheet stays in data units."""
    from matplotlib.path import Path
    from matplotlib.patheffects import Normal
    from matplotlib.scale import FuncScale
    from matplotlib.transforms import IdentityTransform

    lo, hi = sorted(map(float, axis.get_view_interval()))
    a, b = limits["low"], limits["high"]
    if not lo < a < b < hi or axis.get_scale() != "linear":
        return
    # Automatic breaks reserve about 1.74% of the axis at either orientation.
    # On both sides, equal distances represent equal data increments.
    gap = 0.0174
    slope = (1 - gap) / ((a - lo) + (hi - b))
    first = (a - lo) * slope
    last = 1 - (hi - b) * slope

    def project(v):
        return np.where(v <= a, (v - lo) * slope, np.where(v >= b, 1 + (v - hi) * slope, np.nan))

    def inverse(v):
        # A display round trip can move either endpoint a few ulps into the gap.
        tol = 8 * math.ulp(1.0)
        data = np.where(
            v <= first, lo + v / slope, np.where(v >= last, hi + (v - 1) / slope, np.nan)
        )
        return np.where(abs(v - first) <= tol, a, np.where(abs(v - last) <= tol, b, data))

    class BrokenScale(FuncScale):
        name = "linear"

        def set_default_locators_and_formatters(self, axis):
            pass  # Keep the locators and formatters installed by the tick editor.

    _break_ticks(axis, lo, a, b, hi)
    dim = axis.axis_name
    getattr(axis.axes, "set_" + dim + "scale")(BrokenScale(axis, (project, inverse)))
    # Data-bound text uses the same gap expressed in data units for dragging.
    axis.get_transform()._tavotto_linear_break = dict(low=a, high=b, gap=gap / slope)

    class BrokenSpine(Normal):
        def __init__(self, edge):
            super().__init__()
            self.arm = limits.get(edge + "_arm_pt")

        def draw_path(self, renderer, gc, tpath, affine, rgbFace=None):
            along = int(dim == "y")
            start, end = sorted(
                affine.transform(tpath.vertices),
                key=lambda p: p[along],
                reverse=axis.get_inverted(),
            )
            step = end - start
            near, far = start + first * step, start + last * step
            arm = self.arm
            if arm is None:
                tick = axis.get_major_ticks(1)[0]
                arm = tick.tick1line.get_markersize() / chartmodel.tick_mark_arms(
                    tick.get_tickdir()
                )
            slash = (far - near) / 2
            slash[1 - along] = renderer.points_to_pixels(arm * length_scale)
            path = Path(
                [start, near, far, end, near - slash, near + slash, far - slash, far + slash],
                [Path.MOVETO, Path.LINETO] * 4,
            )
            renderer.draw_path(gc, path, IdentityTransform())

    sides = ("bottom", "top") if dim == "x" else ("left", "right")
    for side, edge in zip(sides, ("near", "far"), strict=True):
        axis.axes.spines[side].set_path_effects([BrokenSpine(edge)])


class NumericScaleDefaults:
    """Use the declared intervals for each scale without replacing user tick edits."""

    def __init__(self, policy, formatter):
        self.policy = policy
        self.formatter = formatter

    def __call__(self, axis):
        log = axis.get_scale() == "log"
        if log and self.formatter:
            axis.set_major_formatter(self.formatter)
        if units := getattr(axis, "_tavotto_label_units", None):
            axis.set_major_formatter(units(axis.get_major_formatter()))
        if log:
            install(axis, self.policy)

    def apply_break(self, axis, geometry):
        if limits := self.policy.get("linear_break"):
            _apply_linear_break(axis, limits, geometry.get("length_scale", 1))

    def linear_fields(self):
        return chartmodel.linear_interval_fields(
            self.policy["increment"], self.policy["minor_count"]
        )

    def _bound_intervals(self, edits, ticks, limits):
        # Only the last edit of a property is effective. Earlier edits can be
        # defaults derived from the stored scale and must remain untouched.
        slots = {e["prop"]: i for i, e in enumerate(edits) if e["gid"] == ticks}
        major, mode = slots.get("major_step"), slots.get("major_mode")
        if major is None or mode is None or edits[mode]["value"] != "step":
            return
        step = edits[major]["value"]
        if step == 0:
            return  # The tick model resolves a zero step from its baseline.
        displayed = numeric_interval(
            abs(float(limits[1]) - float(limits[0])),
            step,
            self.policy["max_ticks"],
            self.policy.get("min_intervals", 0),
        )
        if displayed == step:
            return
        edits[major] = with_patch_value(edits[major], displayed)
        if (minor := slots.get("minor_step")) is not None:
            value = displayed * (edits[minor]["value"] / step)
            edits[minor] = with_patch_value(edits[minor], value)

    def scale_edits(self, edits, gid, dim, axis, *, followed=None):
        """``followed`` is the range this axis takes from the one it is linked to."""
        source = axis.get_scale()
        requested = {e["prop"]: e["value"] for e in edits if e["gid"] == gid}
        target = requested.get(dim + "scale", source)
        ticks = f"{gid}.{dim}ticks"
        if target == "linear":
            if source != target:
                # Explicit intervals win over the defaults from the stored scale.
                edits = [
                    *(make_patch(ticks, k, v) for k, v in self.linear_fields().items()),
                    *edits,
                ]
            limits = requested.get(dim + "lim", axis.get_view_interval())
            # 空的换算轴没有自己的曲线，间隔要按跟随之后的范围选；有曲线的联动层沿用原来的画法。
            if followed is not None and "min_intervals" in self.policy:
                limits = followed
            self._bound_intervals(edits, ticks, limits)
            return edits
        if target == source or target != "log":
            return edits
        fields = self.linear_fields()
        # Imported linear steps are expressed in data units. Carrying their
        # mode into log space bypasses the decade locator. The increment
        # itself still controls the cadence, including any simultaneous edit.
        active = {e["prop"]: e["value"] for e in edits if e["gid"] == ticks}
        step = active.get("major_step", fields["major_step"])
        minor = active.get("minor_step")
        visible = active.get("minor_visible", fields["minor_visible"])
        if type(step) in (int, float) and math.isfinite(step) and step > 0:
            self.policy = {**self.policy, "increment": step}
            count = self.policy["minor_count"]
            if (
                visible
                and type(minor) in (int, float)
                and math.isfinite(minor)
                and minor > 0
                and "label_subs" not in self.policy
                and self.policy["decade_subs"] == chartmodel.decade_subdivisions(count)
            ):
                count = chartmodel.subdivision_count(step, minor)
                self.policy.update(
                    minor_count=count, decade_subs=chartmodel.decade_subdivisions(count)
                )
        for i, edit in enumerate(edits):
            if edit["gid"] != ticks:
                continue
            if edit["prop"] in ("major_step", "minor_step"):
                # The stored increment is now in the policy. Report the
                # locator's effective spacing, just as a fresh log axis does.
                edits[i] = with_patch_value(edit, 0.0)
            if edit["prop"] in ("major_mode", "minor_mode") and edit["value"] == "step":
                edits[i] = with_patch_value(edit, "auto")
        return edits


def install(axis, policy):
    if region := policy.get("linear_region"):
        formatter = axis.get_major_formatter()
        getattr(axis.axes, "set_" + axis.axis_name + "scale")(_LogWithLinearRegion(axis, *region))
        axis.set_major_formatter(formatter)
    major = LogIntervals(policy)
    axis.set_major_locator(major)
    axis.set_major_formatter(major._tavotto_label_formatter(axis.get_major_formatter()))
    if "minor_count" in policy:
        axis.set_minor_locator(major._tavotto_minor_locator(bool(policy["minor_count"])))
        axis.set_minor_formatter(
            SubdivisionLabels(major)
            if "label_subs" in policy
            else ticker.FuncFormatter(lambda value, pos: "")
        )
