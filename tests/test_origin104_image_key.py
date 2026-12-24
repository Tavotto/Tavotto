"""The key Origin 2027 (10.4) puts on a new image plot: a colour strip over the matrix's name."""

from pathlib import Path

import pytest

from support.origin_http import post_origin_copy, read_origin_copy
from test_chart_native_api import _render, project as _native_project

project = _native_project
SAMPLE = Path(__file__).parent / "fixtures/origin/origin104/image-key.opju"
TEXT = "axes_0.legend.texts_0"


def _open(client, data, name):
    response = client.post(f"/api/assets/import?name={name}.opju&page=ImageKey", data=data)
    assert response.status_code == 201, response.get_json()
    return response.get_json()["id"], response.get_json()["imported_chart"]


def _scene(client, file, opened, patches):
    scene = _render(client, opened["chart"], patches, file=file)
    elements = {el["gid"]: el for el in scene["manifest"]["elements"]}
    values = {g: {f["prop"]: f.get("value") for f in el["editable"]} for g, el in elements.items()}
    return scene, values


def _save(client, file, opened, edits):
    patches = [
        p
        for p in opened["overrides"]
        if (p["gid"], p["prop"]) not in {(e["gid"], e["prop"]) for e in edits}
    ] + edits
    hot, _ = _scene(client, file, opened, patches)
    return post_origin_copy(
        client, file, opened, chart=opened["chart"], patches=patches, render=hot
    )


def test_new_image_plot_opens_with_its_key(project):
    client, _ = project
    file, opened = _open(client, SAMPLE.read_bytes(), "key")
    _, values = _scene(client, file, opened, opened["overrides"])
    assert values[TEXT]["text"] == "[tvm]MSheet1!1"
    assert values["axes_0.legend"]["frameon"] is False


def test_key_name_and_colour_map_write_back(project):
    client, _ = project
    file, opened = _open(client, SAMPLE.read_bytes(), "key")
    _, values = _scene(client, file, opened, opened["overrides"])
    image = next(g for g, v in values.items() if "cmap" in v)
    edits = [
        dict(gid=TEXT, prop="text", value="Height"),
        dict(gid=image, prop="cmap", value="viridis"),
    ]
    response = _save(client, file, opened, edits)
    assert response.status_code == 201, response.get_json()
    saved_file, saved = _open(client, read_origin_copy(response.get_json()), "saved")
    _, values = _scene(client, saved_file, saved, saved["overrides"])
    assert values[TEXT]["text"] == "Height"


@pytest.mark.parametrize("name", ["Two words", "表面高度分布测量结果"])
def test_names_that_origin_would_wrap_are_refused(project, name):
    """Viewer wraps a spaced or a Chinese name beside the strip, which the preview cannot draw."""
    client, _ = project
    file, opened = _open(client, SAMPLE.read_bytes(), "key")
    response = _save(client, file, opened, [dict(gid=TEXT, prop="text", value=name)])
    assert response.status_code == 409, response.get_json()
