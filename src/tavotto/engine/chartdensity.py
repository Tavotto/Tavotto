"""Relative point density on a unit simplex, independent of the page aspect ratio."""

import math

import numpy as np


def _exact(data):
    # Distances are in bandwidth units. The common normalizing factor cancels
    # when the fourth roots are stretched to the colour scale's end levels.
    x, y = data
    result = np.empty(len(x))
    rows = max(1, 262144 // len(x))
    for start in range(0, len(x), rows):
        span = slice(start, start + rows)
        distance = (x[span, None] - x) ** 2 + (y[span, None] - y) ** 2
        result[span] = np.exp(-0.5 * distance).sum(axis=1)
    return result


def _binned(data):
    # Deposit and sample with the same bilinear weights. A separable Gaussian
    # on this small lattice avoids a quadratic allocation for large worksheets.
    side = 151
    step = np.ptp(data, axis=1) / (side - 1)
    step[step == 0] = 1
    grid = np.clip((data - data.min(axis=1)[:, None]) / step[:, None], 0, side - 1)
    base = np.minimum(grid.astype(np.intp), side - 2)
    dx, dy = grid - base
    x, y = base

    def corners():
        for i, wx in enumerate((1 - dx, dx)):
            for j, wy in enumerate((1 - dy, dy)):
                yield (x + i, y + j), wx * wy

    counts = np.zeros((side, side))
    for index, weight in corners():
        np.add.at(counts, index, weight)
    deltas = np.subtract.outer(np.arange(side), np.arange(side))
    kx, ky = (np.exp(-0.5 * (deltas * width) ** 2) for width in step)
    counts = kx @ counts @ ky.T
    return sum(counts[index] * weight for index, weight in corners())


def simplex_kde(xs, ys, levels):
    return at_levels(relative_density(xs, ys), levels)


def at_levels(relative, levels):
    return (1 - relative) * levels[0] + relative * levels[-1]


def relative_density(xs, ys):
    """Estimate concentration independently of the displayed colour range.

    The two coordinates are the normalized ternary projection, including
    only rows with positive total. Estimate in an equilateral triangle using
    the Gaussian rule of thumb. No synthetic density column is persisted.
    """
    count = len(xs)
    if count < 2:
        return np.zeros(count, dtype=float)
    data = np.array([xs, ys], dtype=float)
    data[1] *= math.sqrt(3) / 2
    width = data.std(axis=1, ddof=1) / (2 * count ** (1 / 6))
    # A collapsed dimension contributes a constant kernel factor.
    width[width < np.finfo(float).eps] = 1
    data = (data - data.min(axis=1)[:, None]) / width[:, None]
    values = (_exact(data) if count < 20000 else _binned(data)) ** 0.25
    span = np.ptp(values)
    if span <= 1e-12 * values.max():
        return np.zeros(count, dtype=float)
    return (values - values.min()) / span
