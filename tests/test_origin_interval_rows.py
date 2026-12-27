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


@pytest.mark.parametrize("values", [(False,), (False, True), (True,)])
def test_the_left_tick_switch_of_a_table_axis_saves_and_reopens(project, values):
    client, _ = project
    url = "/api/assets/import?name={}.opju&page=Graph1"
    response = client.post(url.format("Gantt"), data=(FIXTURES / "Gantt.opju").read_bytes())
    asset, imported = response.get_json()["id"], response.get_json()["imported_chart"]
    chart = imported["chart"]
    for value in values:
        edits = [*imported["overrides"], dict(gid="axes_0", prop="ticks_left", value=value)]
        hot = _render(client, chart, edits, file=asset)
    saved = post_origin_copy(client, asset, imported, chart=chart, patches=edits, render=hot)
    assert saved.status_code == 201, saved.get_json()
    cold = client.post(url.format("Edited"), data=read_origin_copy(saved.get_json())).get_json()
    again = cold["imported_chart"]
    state = _render(client, again["chart"], again["overrides"], file=cold["id"])
    assert state["svg"] == hot["svg"]
    (axes,) = [e for e in state["manifest"]["elements"] if e["gid"] == "axes_0"]
    switch = [p["value"] for p in axes["editable"] if p["prop"] == "ticks_left"]
    assert switch == [values[-1]]
