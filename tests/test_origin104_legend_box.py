"""Origin 2027 (10.4) legends: only the saved pen and brush say whether a box is drawn."""

from pathlib import Path

from support.origin_http import post_origin_copy, read_origin_copy
from test_chart_native_api import _render, project as _native_project

project = _native_project
FIXTURES = Path(__file__).parent / "fixtures/origin/origin104"
BOXED = FIXTURES.parent / "refused/legend-box.opju"


def _import(client, path, page, name):
    return client.post(f"/api/assets/import?name={name}.opju&page={page}", data=path.read_bytes())


def _legend(client, response):
    assert response.status_code == 201, response.get_json()
    file, opened = response.get_json()["id"], response.get_json()["imported_chart"]
    scene = _render(client, opened["chart"], opened["overrides"], file=file)
    legend = next(el for el in scene["manifest"]["elements"] if el["gid"] == "axes_0.legend")
    return file, opened, {f["prop"]: f.get("value") for f in legend["editable"]}


def test_a_new_graph_legend_has_no_box(project):
    client = project[0]
    values = _legend(client, _import(client, FIXTURES / "default-groups.opju", "GL", "plain"))[2]
    assert (values["edgecolor"], values["facecolor"]) == ("none", "none")


def test_a_box_background_is_drawn_and_can_be_removed(project):
    client = project[0]
    file, opened, values = _legend(client, _import(client, BOXED, "LineBox", "box"))
    assert values["frameon"] is True
    assert (values["edgecolor"], values["facecolor"]) == ("#000000", "#ffffff")
    assert values["frame_linewidth"] == 0.5
    edits = {"edgecolor": "none", "facecolor": "none"}
    patches = [
        dict(e)
        for e in opened["overrides"]
        if not (e["gid"] == "axes_0.legend" and e["prop"] in edits)
    ]
    patches += [dict(gid="axes_0.legend", prop=k, value=v) for k, v in edits.items()]
    hot = _render(client, opened["chart"], patches, file=file)
    response = post_origin_copy(
        client, file, opened, chart=opened["chart"], patches=patches, render=hot
    )
    assert response.status_code == 201, response.get_json()
    data = read_origin_copy(response.get_json())
    again = client.post("/api/assets/import?name=box2.opju&page=LineBox", data=data)
    saved = _legend(client, again)[2]
    assert (saved["edgecolor"], saved["facecolor"]) == ("none", "none")


def test_a_shadow_background_is_refused(project):
    response = _import(project[0], BOXED, "LineShadow", "shadow")
    assert response.status_code != 201
    assert "legend shadow" in str(response.get_json()["params"])
