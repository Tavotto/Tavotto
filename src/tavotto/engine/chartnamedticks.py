"""Additional labelled positions on a numeric axis, alongside its regular major ticks."""

import math
from types import SimpleNamespace

from matplotlib import ticker


class _FixedLabels(ticker.ScalarFormatter):
    """Use the stored strings only while their locator owns the positions."""

    def __init__(self, locator, ticks):
        super().__init__()
        self.locator = locator
        self.labels = {item["value"]: item["label"] for item in ticks}

    def __call__(self, value, pos=None):
        if self.axis.get_major_locator() is self.locator:
            return self.labels[value]
        return super().__call__(value, pos)

    def get_offset(self):
        return "" if self.axis.get_major_locator() is self.locator else super().get_offset()


class _SourceTicks(ticker.Locator):
    """视图还是来源的范围时给来源刻度；范围或刻度方式改过就自动取。"""

    def __init__(self, values, auto, scale, limits):
        self.values, self.auto, self.scale = list(values), auto, scale
        self.limits = sorted(float(v) for v in limits)

    def set_axis(self, axis):
        super().set_axis(axis)
        self.auto.set_axis(axis)

    def unchanged(self) -> bool:
        tolerance = (self.limits[1] - self.limits[0]) * 1e-9
        view = sorted(self.axis.get_view_interval())
        return self.axis.get_scale() == self.scale and all(
            math.isclose(a, b, rel_tol=1e-9, abs_tol=tolerance) for a, b in zip(view, self.limits)
        )

    def __call__(self):
        return self.values if self.unchanged() else self.auto()


class _DecadeTicks(ticker.Locator):
    """对数轴的自动主刻度：跨得下两个十倍程按十倍程取，更窄的按数值均分。"""

    def __init__(self):
        self.decades = ticker.LogLocator(base=10)
        self.values = ticker.MaxNLocator(nbins="auto", steps=[1, 2, 5, 10])

    def set_axis(self, axis):
        super().set_axis(axis)
        self.decades.set_axis(axis)
        self.values.set_axis(axis)

    def __call__(self):
        low, high = sorted(self.axis.get_view_interval())
        if math.floor(math.log10(high)) > math.ceil(math.log10(low)):
            return self.decades()
        return [v for v in self.values.tick_values(low, high) if v > 0]


def _decade(value) -> bool:
    power = math.log10(value)
    return math.isclose(power, round(power), abs_tol=1e-9)


class _SourceLabels(ticker.Formatter):
    """来源刻度写来源文字；自动刻度按数值写，来源写 10 的幂的照样写幂。"""

    def __init__(self, locator, ticks, written=None):
        self.locator = locator
        self.written = written
        self.labels = {item["value"]: item["label"] for item in ticks}
        self.powers = any(label.startswith("10$^{") for label in self.labels.values())
        self.number = ticker.ScalarFormatter(useOffset=False)
        self.decades = True

    def _source(self) -> bool:
        return self.axis.get_major_locator() is self.locator and self.locator.unchanged()

    def set_axis(self, axis):
        super().set_axis(axis)
        self.number.set_axis(axis)

    def set_locs(self, locs):
        super().set_locs(locs)
        self.number.set_locs(locs)
        # 按数值均分取的对数刻度里混有非整幂，整组都按数值写
        self.decades = all(v > 0 and _decade(v) for v in locs)

    def __call__(self, value, pos=None):
        if self._source():
            return self.labels.get(value, "")
        if self.axis.get_scale() != "log":
            return self.written(value, pos) if self.written else self.number(value, pos)
        if self.powers and self.decades and value > 0:
            return f"10$^{{{round(math.log10(value))}}}$"
        return f"{value:g}"

    def get_offset(self):
        if self._source() or self.written or self.axis.get_scale() == "log":
            return ""
        return self.number.get_offset()


class _RescalingDefaults:
    """轴的缺省刻度（``_tavotto_scale_defaults``）：换过刻度方式再换回来源那种时重新装上。"""

    def __init__(self, ticks, scale, limits, written=None):
        if scale == "log":
            auto = _DecadeTicks()
            between = ticker.LogLocator(base=10, subs="auto")
        else:
            auto = ticker.MaxNLocator(nbins="auto", steps=[1, 2, 5, 10])
            between = ticker.AutoMinorLocator()
        self.scale = scale
        self.major = _SourceTicks([item["value"] for item in ticks["major"]], auto, scale, limits)
        self.minor = _SourceTicks(
            ticks["minor"], between if ticks["minor"] else ticker.NullLocator(), scale, limits
        )
        self.labels = _SourceLabels(self.major, ticks["major"], written)

    def __call__(self, axis):
        if axis.get_scale() != self.scale:
            return
        axis.set_major_locator(self.major)
        axis.set_major_formatter(self.labels)
        axis.set_minor_locator(self.minor)
        axis.set_minor_formatter(ticker.NullFormatter())

    def scale_edits(self, edits, gid, dim, axis):
        return edits

    def apply_break(self, axis, geometry):
        pass


def install_fixed(axis, ticks, scale=None, limits=None, written=None):
    """``ticks["auto_when_rescaled"]`` 时须给来源的刻度方式与范围；``written``：自动刻度的写法。"""
    if ticks.get("auto_when_rescaled"):
        defaults = _RescalingDefaults(ticks, scale, limits, written)
        axis._tavotto_scale_defaults = defaults
        defaults(axis)
        return
    major = ticker.FixedLocator([item["value"] for item in ticks["major"]])
    axis.set_major_locator(major)
    axis.set_major_formatter(_FixedLabels(major, ticks["major"]))
    axis.set_minor_locator(ticker.FixedLocator(ticks["minor"]))
    axis.set_minor_formatter(ticker.NullFormatter())


class NamedTicks(ticker.Locator):
    def __init__(self, regular, labels, hidden_bounds=()):
        self.regular = regular
        self.labels = labels
        self.hidden_bounds = hidden_bounds

    def set_axis(self, axis):
        super().set_axis(axis)
        self.regular.set_axis(axis)

    def __call__(self):
        # A tick keeps its inspector index when zooming, even if the regular
        # locator changes or one of its neighbours leaves the visible interval.
        return [*self.labels, *(value for value in self.regular() if value not in self.labels)]

    def _tavotto_regular_positions(self):
        return self.regular()

    def _tavotto_minor_locator(self, visible=True):
        return _RegularSubdivisions(self) if visible else ticker.NullLocator()

    def _tavotto_step_locator(self, step):
        return NamedTicks(ticker.MultipleLocator(step), self.labels, self.hidden_bounds)

    def _tavotto_fixed_locator(self, values):
        return NamedTicks(ticker.FixedLocator(values), self.labels, self.hidden_bounds)

    def _tavotto_label_formatter(self, formatter):
        if isinstance(formatter, NamedTickLabels):
            formatter = formatter.regular
        return NamedTickLabels(formatter, self.labels, self.hidden_bounds)


class _RegularSubdivisions(ticker.AutoMinorLocator):
    """Let Matplotlib subdivide the regular intervals, including when zoomed past a named tick."""

    def __init__(self, major, ndivs=None):
        super().__init__(ndivs)
        self.major = major

    def set_axis(self, axis):
        super().set_axis(
            SimpleNamespace(
                get_majorticklocs=self.major.regular,
                get_view_interval=axis.get_view_interval,
                get_scale=axis.get_scale,
                axis_name=axis.axis_name,
            )
        )


class NamedTickLabels(ticker.Formatter):
    def __init__(self, regular, labels, hidden_bounds=()):
        self.regular = regular
        self.labels = labels
        self.hidden_bounds = hidden_bounds

    def set_axis(self, axis):
        super().set_axis(axis)
        self.regular.set_axis(axis)

    def set_locs(self, locs):
        super().set_locs(locs)
        self.regular.set_locs(locs)

    def get_offset(self):
        return self.regular.get_offset()

    def _hidden(self, value):
        if not self.hidden_bounds:
            return False
        lower, upper = sorted(self.axis.get_view_interval())
        return ("lower" in self.hidden_bounds and value == lower) or (
            "upper" in self.hidden_bounds and value == upper
        )

    def format_ticks(self, values):
        labels = self.regular.format_ticks(values)
        return [
            "" if self._hidden(value) else self.labels.get(value, label)
            for value, label in zip(values, labels, strict=True)
        ]

    def __call__(self, value, pos=None):
        if self._hidden(value):
            return ""
        return self.labels[value] if value in self.labels else self.regular(value, pos)


def install(axis, ticks, hidden_bounds=()):
    labels = {tick["value"]: tick["label"] for tick in ticks}
    locator = NamedTicks(axis.get_major_locator(), labels, hidden_bounds)
    axis.set_major_locator(locator)
    minor = axis.get_minor_locator()
    if isinstance(minor, ticker.AutoMinorLocator):
        axis.set_minor_locator(_RegularSubdivisions(locator, minor.ndivs))
    axis.set_major_formatter(locator._tavotto_label_formatter(axis.get_major_formatter()))
