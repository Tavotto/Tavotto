"""Pages must not show lines or marks that Origin does not draw."""

from __future__ import annotations

from pathlib import Path

from support.origin_http import import_origin_page
from tavotto.engine import originchart
from test_chart_native_api import _render, project as _native_project

project = _native_project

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


def test_unfilled_3d_floor_adds_no_edges_and_bars_keep_their_pen(project):
    client, _ = project
    raw = (FIXTURES / "GL3DFloatBar.opju").read_bytes()
    asset, page = import_origin_page(client, "GL3DFloatBar.opju", raw)
    (series,) = page["chart"]["model"]["series"]
    assert series["style"]["edgecolor"] == "#404040"
    assert series["style"]["linewidth"] == 0.5
    scene = _render(client, page["chart"], page["overrides"], file=asset)
    # Only the box frame may close the front faces; the floor has no fill.
    assert "stroke: #666666" not in scene["svg"]


def test_category_polar_page_draws_only_the_marks_origin_draws():
    _, chart, patches, _ = originchart.import_page(
        (FIXTURES / "RadialBub.opju").read_bytes(),
        {"tavotto": "t", "matplotlib": "t", "numpy": "t"},
        page="Graph1",
    )
    edits = {(p["gid"], p["prop"]): p["value"] for p in patches}
    assert edits["axes_0.legend", "frameon"] is False
    # The layer scale applies to the angular names and their marks.
    assert edits["axes_0.xticks", "fontsize"] == 13.86
    axis = chart["model"]["axes"][0]
    assert axis["polar"]["rim_color"] == "#000000"
    marks = axis["tick_marks"]
    assert (marks["x_major"]["length"], marks["x_minor"]["length"]) == (6.16, 3.08)
    assert marks["x_major"]["direction"] == "in"
