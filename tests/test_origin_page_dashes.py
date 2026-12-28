"""Origin measures dash lengths on the page grid, not in pen widths."""

from __future__ import annotations

import collections
import re
from pathlib import Path

import pytest

from support.origin_http import post_origin_copy, read_origin_copy
from support.originbins import manual_bins
from tavotto.engine import originaxisstyle, originchart
from test_chart_native_api import _render, project as _native_project

project = _native_project

FIXTURES = Path(__file__).parent / "fixtures/origin/originlab"


def _bytes(name):
    # The stored automatic bins of CornerHist are not supported; use manual ones.
    return manual_bins(name) if name == "CornerHist" else (FIXTURES / f"{name}.opju").read_bytes()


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
        _bytes(name),
        {"tavotto": "t", "matplotlib": "t", "numpy": "t"},
        page=page,
    )
    pen = originaxisstyle.mean_line_dash_pen if name == "MeanRef" else originaxisstyle.grid_dash_pen
    assert chart["model"]["axes"][0][prop] == pen(0.12)


@pytest.mark.parametrize(
    "name, page, size",
    [
        ("LogLog", "Graph2", 21),
        ("Tripartite", "Graph1", 21),
        ("MeanRef", "Graph2", 21.12),
        ("CornerHist", "Graph1", 21),
    ],
)
def test_a_saved_copy_reopens_with_the_dashes_that_were_drawn(project, name, page, size):
    client, _ = project
    response = client.post(
        f"/api/assets/import?name={name}.opju&page={page}",
        data=_bytes(name),
    )
    assert response.status_code == 201, response.get_json()
    asset, imported = response.get_json()["id"], response.get_json()["imported_chart"]
    chart = imported["chart"]
    gid = "axes_0.xticks"
    edits = [p for p in imported["overrides"] if (p["gid"], p["prop"]) != (gid, "fontsize")]
    edits.append(dict(gid=gid, prop="fontsize", value=size))
    hot = _render(client, chart, edits, file=asset)
    assert "stroke-dasharray" in hot["svg"]
    saved = post_origin_copy(client, asset, imported, chart=chart, patches=edits, render=hot)
    assert saved.status_code == 201, saved.get_json()
    again = client.post(
        f"/api/assets/import?name=again.opju&page={page}",
        data=read_origin_copy(saved.get_json()),
    ).get_json()
    cold = _render(
        client,
        again["imported_chart"]["chart"],
        again["imported_chart"]["overrides"],
        file=again["id"],
    )
    assert hot["svg"] == cold["svg"]


def test_all_three_ternary_grids_share_the_page_dashes(project):
    # 原生 Origin 600 dpi 导出里三个方向的次网格同为划 17、空 15 个页面单位。
    client, _ = project
    response = client.post(
        "/api/assets/import?name=Ternary0at1node.opju&page=Graph1",
        data=_bytes("Ternary0at1node"),
    )
    assert response.status_code == 201, response.get_json()
    imported = response.get_json()["imported_chart"]
    svg = _render(client, imported["chart"], imported["overrides"], file=response.get_json()["id"])[
        "svg"
    ]
    dashes = re.findall(r"stroke-dasharray: ([0-9][^;\"]*)", svg)
    assert collections.Counter(dashes) == {"2.04,1.8": 12}


def test_projected_pages_keep_opening_without_a_planar_grid_pen():
    # A waterfall draws its own depth grid and rejects a planar pen.
    _, chart, _, _ = originchart.import_page(
        (FIXTURES / "waterfallcolorfill.opju").read_bytes(),
        {"tavotto": "t", "matplotlib": "t", "numpy": "t"},
        page="Graph1",
    )
    assert "grid_dash_stroke" not in chart["model"]["axes"][0]
