"""Pages must not show lines or marks that Origin does not draw."""

from __future__ import annotations

from pathlib import Path

from tavotto.engine import originchart

FIXTURES = Path(__file__).parent / "fixtures/origin/originlab"


def test_heatmap_side_switches_do_not_raise_undrawn_minor_marks():
    _, chart, patches, _ = originchart.import_page(
        (FIXTURES / "triHeatmap.opju").read_bytes(),
        {"tavotto": "t", "matplotlib": "t", "numpy": "t"},
        page="Graph1",
    )
    marks = chart["model"]["axes"][0]["tick_marks"]
    assert marks["y_major"]["near"] and not marks["y_minor"]["near"]
    # One switch would turn both levels on.
    assert not [p for p in patches if p["prop"] == "ticks_left"]
