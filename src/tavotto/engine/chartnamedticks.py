"""Additional labelled positions on a numeric axis, alongside its regular major ticks."""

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


def install_fixed(axis, ticks):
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
