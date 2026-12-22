"""Data-space baselines for spectra sharing a vertical axis."""

import math


def group_starts(values):
    return [i for i, value in enumerate(values) if not i or value != values[i - 1]]


def levels(bounds, spec):
    """Each group's leading trace sets its origin. All traces contribute to the gap."""
    gap = spec["gap_fraction"] * max(high - low for low, high in bounds)
    starts = set(spec["group_starts"])
    representative = 0
    level = 0.0
    offsets = []
    for i, (low, _) in enumerate(bounds):
        if i and i in starts:
            level += bounds[representative][1] - low + gap
            representative = i
        if not math.isfinite(level):
            raise ValueError("Stacked spectrum exceeds the coordinate range")
        offsets.append(level)
    return offsets


def worksheet_levels(columns, traces, spec, xlim):
    """Origin auto-stacks the observations inside the active X range."""
    start, end = sorted(xlim)
    bounds = []
    for trace in traces:
        xs, ys = columns[trace["x"]], columns[trace["y"]]
        visible = [y for x, y in zip(xs, ys, strict=True) if start <= x <= end]
        # A fully clipped trace still owns its place in the stack.
        values = visible or ys
        bounds.append((min(values), max(values)))
    return levels(bounds, spec)
