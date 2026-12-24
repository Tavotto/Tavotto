"""A four-sided frame whose opposite ticks point the other way.

frame-ticks.opju was drawn in Origin 2027: bottom and left marks point out,
top and right marks point in, and the opposite edges carry no labels.
"""

from pathlib import Path

import pytest

from support.origin_http import import_origin_page, post_origin_copy, read_origin_copy
from tavotto.engine import opju, originaxisstyle, originchart
from test_chart_native_api import _render, project as _native_project

project = _native_project
RAW = (Path(__file__).parent / "fixtures/origin/frame-ticks.opju").read_bytes()
ENGINE = dict(tavotto="t", numpy="n", matplotlib="m")


def _directions(model):
    ax = model["axes"][0]
    near = {key: mark["direction"] for key, mark in ax["tick_marks"].items()}
    return near, ax["secondary_ticks"]


def _expected():
    near = {f"{dim}_{level}": "out" for dim in "xy" for level in ("major", "minor")}
    return near, {dim: dict(major="in", minor="in") for dim in "xy"}


def test_opposite_edges_keep_their_own_tick_direction(project):
    client, _ = project
    asset, page = import_origin_page(client, "frame-ticks.opju", RAW)
    assert _directions(page["chart"]["model"]) == _expected()
    # The split must not cost the bottom labels their clearance from outward marks.
    assert page["chart"]["model"]["axes"][0]["tick_label_pad"]["x"]["anchor"] == "auto"

    edits = [*page["overrides"], dict(gid="axes_0.xticks", prop="length", value=12)]
    hot = _render(client, page["chart"], edits, file=asset)
    result = post_origin_copy(client, asset, page, chart=page["chart"], patches=edits, render=hot)
    assert result.status_code == 201, result.get_json()
    _, cold = import_origin_page(client, "copy.opju", read_origin_copy(result.get_json()))
    assert _directions(cold["chart"]["model"]) == _expected()


def test_edges_that_cannot_be_split_are_refused_instead_of_defaulted(monkeypatch):
    monkeypatch.setattr(originaxisstyle, "numeric_edge", lambda *a, **k: None)
    pages = originchart.ProjectPages(RAW)
    with pytest.raises(opju.OriginFormatError, match="Unsupported Origin tick marks"):
        originchart.import_view(RAW, pages.select("FrameMixed"), ENGINE, fields={}, layout={})
