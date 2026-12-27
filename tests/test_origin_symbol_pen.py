"""Origin draws no symbol outline thinner than one unit of its page pen (1/300 inch)."""

from pathlib import Path

import pytest

from tavotto.engine import chartconnections, originchart

FIXTURE = Path(__file__).parent / "fixtures/origin/originlab/MeanRef.opju"
ENGINE = dict(tavotto="test", matplotlib="test", numpy="test")


def _open_symbols(**options):
    result = originchart.import_page(FIXTURE.read_bytes(), ENGINE, page="Graph2", **options)
    model = next(part for part in result if isinstance(part, dict) and "model" in part)["model"]
    return [
        mark
        for series in model["series"]
        for mark in series.get("marker_geometry", ())
        if mark["shape"] == "o"
    ]


def test_small_open_symbols_keep_the_thinnest_native_pen():
    marks = _open_symbols()
    assert marks
    assert [mark["min_stroke"] for mark in marks] == pytest.approx([0.24] * len(marks))
    # The stored thickness is still 8% of the size; only the drawn width has a floor.
    assert {mark["stroke_width"] for mark in marks} == {0.08}


def test_panels_saved_without_the_floor_read_back_as_they_were():
    assert all("min_stroke" not in mark for mark in _open_symbols(native_pen_floor=False))


@pytest.mark.parametrize(("size", "width"), [(1.76, 0.24), (10.0, 0.8)])
def test_the_floor_only_lifts_outlines_that_fall_below_it(size, width):
    from matplotlib.lines import Line2D

    line = Line2D([0], [0], marker="o", markersize=size)
    marks = [
        dict(
            shape="o",
            width=1.0,
            height=1.0,
            offset_y=0,
            stroke_width=0.08,
            interior="open",
            min_stroke=0.24,
        )
    ]
    chartconnections.apply_marker_geometry(line, marks)
    assert line.get_markeredgewidth() == pytest.approx(width)
