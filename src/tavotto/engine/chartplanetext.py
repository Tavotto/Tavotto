"""Fixed-decimal tick labels for colour scales."""

from matplotlib.ticker import FormatStrFormatter

from . import chartbars


class FixedScaleLabels(FormatStrFormatter):
    """Printed decimal labels for projected scales and colour scales."""

    def __init__(self, fmt, *, minus="-"):
        super().__init__(fmt)
        self.minus = minus

    def __call__(self, value, pos=None):
        spec = {"mode": "fixed", "digits": int(self.fmt[2:-1])}
        return chartbars.format_row_number(value, spec).replace("-", self.minus)
