"""Chart documents clip original data to the panel, without fabricating page intersections."""

from xml.etree import ElementTree as ET

import numpy as np
import pytest

from tavotto.engine import chartmodel, chartprofile, svgchart
from tests.test_chart_native import NS, element, native, setup_chart

_LINE = "axes_0.lines_0"
_POINTS = "axes_0.lines_1"


def _chart(x, y):
    _, model, _, frame = setup_chart()
    model["dataset"]["columns"].update(x=x, y1=y, y2=y)
    model["data_digest"] = chartmodel.digest_of(model["dataset"])
    line, points = model["series"]
    line.update(
        line_cap="butt",
        line_join="round",
        dash_stroke=dict(patterns={"--": [3, 2]}, capstyle="butt"),
    )
    points.update(
        kind="scatter",
        style=dict(marker="o", markersize=4, color="#0000FF", markeredgewidth=0),
        marker_geometry=[
            dict(shape="o", width=1, height=1, offset_y=0, stroke_join="round", stroke_cap="round")
        ],
    )
    chartmodel.validate_model(model)
    return model, frame


def _centres(result):
    root = ET.fromstring(result["fragment"])
    group = root.find(f".//*[@id='{_POINTS}']")
    return [(float(n.get("x")), float(n.get("y"))) for n in group.iter(NS + "use")]


def _vertices(result):
    root = ET.fromstring(result["fragment"])
    path = root.find(f".//*[@id='{_LINE}']/{NS}path")
    assert "clip-path" in path.attrib
    numbers = path.get("d").replace("M", " ").replace("L", " ")
    return np.fromstring(numbers, sep=" ").reshape(-1, 2)


def _prior(model, frame):
    return svgchart.scaffold_fragment(
        model, frame, render_profile=chartprofile.NATIVE_PROFILE, former_looks=["offpage_paths"]
    )


def test_four_sides_and_corners_keep_out_of_page_centres_and_vertices_after_zoom():
    # Alternate sides, then cross the page diagonally between opposite corners.
    x = [-1, 0.5, 2, 0.5, 0.5, -1, 2, -1, 2, 0.25]
    y = [0.5, -1, 0.5, 2, 0.5, -1, 2, 2, -1, 0.75]
    model, frame = _chart(x, y)
    result = native(model, frame)
    expected = [(10 + 80 * a, 90 - 80 * b) for a, b in zip(x, y)]
    assert _centres(result) == expected
    np.testing.assert_allclose(_vertices(result), expected, rtol=0, atol=1e-6)
    # Picking keeps the panel clip, never a synthetic point on the paper edge.
    geometry = element(result, _POINTS)["geometry"]
    assert geometry["clip"] == [0.1, 0.1, 0.8, 0.8]
    assert len(geometry["paths"]) == len(x)
    assert ["offpage_paths"] in result["archive_looks"]
    old = _prior(model, frame)
    assert old["fragment"] != result["fragment"]
    assert old["manifest"] == result["manifest"]
    assert native(model, frame)["fragment"] == result["fragment"]


def test_sorted_rows_survive_viewport_subsampling_for_both_lines_and_markers():
    x = np.linspace(-32, 32, 2503)
    y = 0.5 + np.sin(x) / 3
    result = native(*_chart(x.tolist(), y.tolist()))
    expected = np.column_stack([10 + 80 * x, 90 - 80 * y])
    np.testing.assert_allclose(_centres(result), expected, rtol=0, atol=1e-6)
    np.testing.assert_allclose(_vertices(result), expected, rtol=0, atol=1e-6)


@pytest.mark.parametrize("start", [0.125, -0.05, -0.125])
def test_a_panel_overflow_that_stays_on_the_page_never_changes_the_archive(start):
    model, frame = _chart([start, 0.5, 1 - start], [0.75, 0.25, 0.25])
    current = native(model, frame)
    assert all("offpage_paths" not in entry for entry in current.get("archive_looks", []))
    previous = _prior(model, frame)
    assert current["fragment"] == previous["fragment"]
    assert current["manifest"] == previous["manifest"]
