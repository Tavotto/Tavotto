"""Origin 2027 (10.4) default heatmap and image open with Origin's borders and titles."""

from pathlib import Path

import pytest

from support.origin_http import post_origin_copy, read_origin_copy
from test_chart_native_api import _render, project as _native_project

project = _native_project
SAMPLE = Path(__file__).parent / "fixtures/origin/origin104/default-matrix.opju"


def _open(client, page, data, name):
    response = client.post(f"/api/assets/import?name={name}.opju&page={page}", data=data)
    assert response.status_code == 201, response.get_json()
    return response.get_json()["id"], response.get_json()["imported_chart"]


def _scene(client, file, opened, patches):
    scene = _render(client, opened["chart"], patches, file=file)
    elements = {el["gid"]: el for el in scene["manifest"]["elements"]}
    values = {g: {f["prop"]: f.get("value") for f in el["editable"]} for g, el in elements.items()}
    gid = next(g for g, v in values.items() if "cmap" in v)
    return scene, gid, values


@pytest.mark.parametrize("page", ["Heatmap", "CellBox", "Image"])
def test_default_matrix_page_opens_as_origin_draws_it(project, page):
    client, _ = project
    file, opened = _open(client, page, SAMPLE.read_bytes(), page)
    _, gid, values = _scene(client, file, opened, opened["overrides"])
    assert values["axes_0.xlabel"]["text"] == "X Axis Title"
    assert values["axes_0.ylabel"]["text"] == "Y Axis Title"
    if page == "Heatmap":
        assert values[gid]["edgecolor"] == "none"
    if page == "CellBox":
        assert values[gid]["edgecolor"] == "#000000"


def test_heatmap_borders_and_palette_write_back(project):
    client, _ = project
    file, opened = _open(client, "CellBox", SAMPLE.read_bytes(), "CellBox")
    _, gid, _ = _scene(client, file, opened, opened["overrides"])
    edits = [
        dict(gid=gid, prop="cmap", value="viridis"),
        dict(gid=gid, prop="edgecolor", value="#ff0000"),
    ]
    patches = [
        p
        for p in opened["overrides"]
        if (p["gid"], p["prop"]) not in {(e["gid"], e["prop"]) for e in edits}
    ] + edits
    hot, _, _ = _scene(client, file, opened, patches)
    response = post_origin_copy(
        client, file, opened, chart=opened["chart"], patches=patches, render=hot
    )
    assert response.status_code == 201, response.get_json()
    saved_file, saved = _open(client, "CellBox", read_origin_copy(response.get_json()), "saved")
    _, saved_gid, values = _scene(client, saved_file, saved, saved["overrides"])
    assert values[saved_gid]["edgecolor"] == "#ff0000"
