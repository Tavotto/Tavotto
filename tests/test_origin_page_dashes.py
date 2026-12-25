"""Origin measures dash lengths on the page grid, not in pen widths."""

from __future__ import annotations

from pathlib import Path

import pytest

from tavotto.engine import originaxisstyle, originchart

FIXTURES = Path(__file__).parent / "fixtures/origin/originlab"


@pytest.mark.parametrize(
    "name, page, prop",
    [
        ("LogLog", "Graph2", "grid_dash_stroke"),
        ("Tripartite", "Graph1", "grid_dash_stroke"),
        ("RadialBub", "Graph1", "grid_dash_stroke"),
        ("MeanRef", "Graph2", "reference_dash_stroke"),
        ("CornerHist", "Graph1", "reference_dash_stroke"),
    ],
)
def test_dashed_grids_and_reference_lines_carry_the_page_pen(name, page, prop):
    _, chart, _, _ = originchart.import_page(
        (FIXTURES / f"{name}.opju").read_bytes(),
        {"tavotto": "t", "matplotlib": "t", "numpy": "t"},
        page=page,
    )
    assert chart["model"]["axes"][0][prop] == originaxisstyle.grid_dash_pen(0.12)
