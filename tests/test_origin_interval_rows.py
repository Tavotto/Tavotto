"""Floating-bar pages mask the grid behind task names and rule their rows like Origin."""

from pathlib import Path

import pytest

from support.origin_http import post_origin_copy, read_origin_copy
from test_chart_native_api import _render, project as _native_project

project = _native_project
FIXTURES = Path(__file__).parent / "fixtures/origin/originlab"


@pytest.mark.parametrize(
    "name,page,gid",
    [("Gantt", "Graph1", "axes_0.barseries_0"), ("gpyramid", "Graph2", "axes_0.barseries_0")],
)
def test_an_edited_interval_page_saves_and_reopens(project, name, page, gid):
    client, _ = project
    url = "/api/assets/import?name={}.opju&page=" + page
    response = client.post(url.format(name), data=(FIXTURES / (name + ".opju")).read_bytes())
    assert response.status_code == 201, response.get_json()
    asset, imported = response.get_json()["id"], response.get_json()["imported_chart"]
    chart = imported["chart"]
    edits = [p for p in imported["overrides"] if (p["gid"], p["prop"]) != (gid, "edgecolor")]
    edits.append(dict(gid=gid, prop="edgecolor", value="#123456"))
    hot = _render(client, chart, edits, file=asset)
    saved = post_origin_copy(client, asset, imported, chart=chart, patches=edits, render=hot)
    assert saved.status_code == 201, saved.get_json()
    cold = client.post(url.format("Edited"), data=read_origin_copy(saved.get_json()))
    assert cold.status_code == 201, cold.get_json()
    again = cold.get_json()
    state = _render(
        client,
        again["imported_chart"]["chart"],
        again["imported_chart"]["overrides"],
        file=again["id"],
    )
    assert state["svg"] == hot["svg"]
