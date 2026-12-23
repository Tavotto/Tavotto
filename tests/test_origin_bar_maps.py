"""A worksheet row sets one map location and the consecutive Y columns form its stack."""

from pathlib import Path

import numpy as np
import pytest

from tavotto.engine import chartbars, opju, originbarmap, originchart
from test_chart_native_api import project as _native_project

project = _native_project
FIXTURES = Path(__file__).parent / "fixtures/origin/originlab"
COLORS = ["#f14040", "#1a6fdf", "#37ad6b"]


def _geometry(rects, data, normalized, *, xlim=(-125, -65), ylim=(26, 46)):
    xs, ys, *values = (np.array(data["Book1_" + k]) for k in "ABCDE")
    totals = np.sum(values, axis=0)
    left, top, width, height = 138.24, 68.4, 526.08, 424.32
    cx = left + (xs - xlim[0]) * width / (xlim[1] - xlim[0])
    cy = top + (ylim[1] - ys) * height / (ylim[1] - ylim[0])
    heights = np.array(values) * 0.15 * height / (totals if normalized else totals.max())
    bottom = cy + heights.sum(0) / 2
    for rect, h in zip(rects, heights, strict=True):
        assert rect == pytest.approx(
            np.column_stack([cx - 0.01 * width, bottom - h, cx + 0.01 * width, bottom]), abs=2e-6
        )
        bottom -= h


def test_empty_plot_list_requires_its_own_native_terminator():
    raw = (FIXTURES / "PStackedBarMap.opju").read_bytes()
    (_, _, (start,), end), *_ = originchart.select_page(raw, "Graph2")
    assert opju.empty_cartesian_plots(raw, start, end)
    first_axis = opju.AXIS_FORMAT.search(raw, start, end).start()
    damaged = bytearray(raw)
    damaged[first_axis - 8] = 1
    assert not opju.empty_cartesian_plots(damaged, start, end)
    with pytest.raises(opju.OriginFormatError, match="No supported plots"):
        originchart.import_view(bytes(damaged), originchart.select_page(raw, "Graph2"), {})
    (_, _, (start,), end), *_ = originchart.select_page(raw, "Graph1")
    assert not opju.empty_cartesian_plots(raw, start, end)


def test_stack_scaling_zeros_and_widely_separated_observations():
    data = {"a": [0, 1e-300, 1e308], "b": [0, 2e-300, 1e308]}
    result = chartbars.anchored_segments(data, ["a", "b"], 0.3, True)
    assert result["a"][1] == pytest.approx([0, 0.1, 0.15])
    assert result["b"][1] == pytest.approx([0, 0.2, 0.15])
    result = chartbars.anchored_segments(data, ["a", "b"], 0.3, False)
    assert result["a"][1] == pytest.approx([0, 0, 0.15])
    assert result["b"][1] == pytest.approx([0, 0, 0.15])


def test_unresolved_native_column_in_middle_of_bound_range():
    raw = (FIXTURES / "StackedBarMap.opju").read_bytes()
    (_, _, (layer,), stop), ids, records, _ = originchart.select_page(raw, "Graph1")
    record, _, end = next(opju.plot_headers(raw, layer, stop))
    del records["Book1_D"]
    with pytest.raises(opju.OriginFormatError, match="Incomplete bar map component range"):
        originbarmap.read(raw, record, end, stop, ids, records)
