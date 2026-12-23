"""Origin HTTP tests for grouped lines, linked observations, scatter points and fitted regions."""

from __future__ import annotations

import math

import pytest

from test_chart_native_api import (
    project as _native_project,
)

project = _native_project


@pytest.mark.parametrize(
    ("lo", "start", "stop", "step", "expected"),
    [
        (-5, 4, 50, 10, [0, 60, 70, 80, 90, 100]),
        (0, 10, 50, 11, [0, 55, 66, 77, 88, 99]),
        (0, 40, 95, 10, [0, 10, 20, 30, 96, 97, 98, 99, 100]),
        (0, 35, 96, 5, [0, 5, 10, 15, 20, 25, 30, 96.5, 97, 97.5, 98, 98.5, 99, 99.5, 100]),
    ],
)
def test_break_keeps_the_original_grid_until_a_short_interval(lo, start, stop, step, expected):
    from matplotlib import ticker
    from matplotlib.figure import Figure

    from tavotto.engine import chartlogticks

    ax = Figure().subplots()
    ax.set_ylim(lo, 100)
    ax.yaxis.set_major_locator(ticker.MultipleLocator(step))
    ax.yaxis.set_minor_locator(ticker.MultipleLocator(step / 2))
    chartlogticks._apply_linear_break(ax.yaxis, dict(low=start, high=stop), 1)
    assert [v for v in ax.get_yticks() if lo <= v <= 100] == expected
    if stop == 96:
        labels = ax.yaxis.get_major_formatter().format_ticks(expected)
        assert (labels[1], labels[-1]) == ("5", "100.0")
    if stop == 95:
        assert [v for v in ax.get_yticks(minor=True) if lo <= v <= 100] == [
            5,
            15,
            25,
            35,
            95.5,
            96.5,
            97.5,
            98.5,
            99.5,
        ]


def test_inverted_break_subdivides_the_retained_ranges_and_projects_the_text_anchor():
    from matplotlib import ticker
    from matplotlib.figure import Figure

    from tavotto.engine import chartlogticks

    fig = Figure()
    ax = fig.subplots()
    ax.set_xlim(100, 0)
    ax.xaxis.set_major_locator(ticker.MultipleLocator(20))
    ax.xaxis.set_minor_locator(ticker.MultipleLocator(10))
    chartlogticks._apply_linear_break(ax.xaxis, dict(low=10, high=50), 1)
    assert list(ax.get_xticks()) == [0, 2, 4, 6, 8, 60, 70, 80, 90, 100]
    assert list(ax.get_xticks(minor=True)) == [1, 3, 5, 7, 9, 55, 65, 75, 85, 95]
    note = ax.text(70, 0.5, "A")
    scale = ax.xaxis.get_transform()._tavotto_linear_break
    assert (scale["low"], scale["high"]) == (10, 50)
    x0, x1 = ax.bbox.xmin, ax.bbox.xmax
    x = note.get_transform().transform(note.get_position())[0]
    assert (x - x0) / (x1 - x0) == pytest.approx(30 / (60 + scale["gap"]))
    for endpoint in (10, 50):
        shown = ax.transData.transform((endpoint, 0.5))
        assert ax.transData.inverted().transform(shown)[0] == pytest.approx(endpoint)
    start, stop = (ax.transData.transform((v, 0.5))[0] for v in (10, 50))
    assert math.isnan(ax.transData.inverted().transform(((start + stop) / 2, 0))[0])


def test_prediction_ellipse_singular_groups_keep_subsequent_palette_slots():
    from tavotto.engine import chartregions

    series = dict(x="x", y="y", region=dict(level=0.95))
    source = dict(row_groups=dict(column="group"))
    # One observation, a perfectly collinear group, then a full-rank sample.
    cols = dict(group=[1, 2, 2, 2, 3, 3, 3], x=[0, 1, 2, 3, 0, 2, 0], y=[0, 3, 6, 9, 0, 0, 3])
    ((index, path),) = chartregions.prediction_paths(series, cols, source)
    assert index == 2 and path[0] == path[-1]


@pytest.mark.parametrize("units", [(1e200, 1e-200), (1e-200, 1e200)])
def test_prediction_ellipse_is_invariant_to_worksheet_units(units):
    from tavotto.engine import chartregions

    series = dict(x="x", y="y", region=dict(level=0.95))
    source = dict(row_groups=dict(column="group"))

    def contour(sx, sy):
        cols = dict(x=[0, sx, 0, sx], y=[0, 0, sy, sy], group=[1] * 4)
        ((_, ring),) = chartregions.prediction_paths(series, cols, source)
        return [v for x, y in ring for v in (x / sx, y / sy)]

    assert contour(*units) == pytest.approx(contour(1, 1))
