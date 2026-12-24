"""Origin 2027 (10.4) default plot groups open, match Origin's styles and write back."""

import re
from pathlib import Path

import pytest

from support.origin_http import post_origin_copy, read_origin_copy
from test_chart_native_api import _render, project as _native_project

project = _native_project
SAMPLE = Path(__file__).parent / "fixtures/origin/origin104/default-groups.opju"
# Read off Origin's own PNG export of each page.
INK = ["#515151", "#f14040", "#1a6fdf"]
FACE = ["#fdc897", "#9dd79d", "#c2b2d6"]
EXPECTED = {
    "GLS": dict(color=INK, marker=["s"] * 3),
    "GL": dict(color=INK),
    "GS": dict(color=["#000000"] * 3, marker=["s"] * 3),
    "GC": dict(edgecolor=INK, facecolor=FACE),
}
EDITS = {
    "GLS": [(1, "color", "#00ff00"), (0, "marker", "o")],
    "GL": [(2, "color", "#ff00ff")],
    "GS": [(0, "marker", "^"), (0, "color", "#ff0000")],
    "GC": [(1, "facecolor", "#ff0000"), (2, "edgecolor", "#00ff00")],
}


def _open(client, page, data, name):
    response = client.post(f"/api/assets/import?name={name}.opju&page={page}", data=data)
    assert response.status_code == 201, response.get_json()
    return response.get_json()["id"], response.get_json()["imported_chart"]


def _series(client, file, opened, patches):
    scene = _render(client, opened["chart"], patches, file=file)
    elements = {el["gid"]: el for el in scene["manifest"]["elements"]}
    gids = [g for g in elements if re.fullmatch(r"axes_0\.(lines|barseries)_\d+", g)]
    assert len(gids) == 3
    values = [{f["prop"]: f.get("value") for f in elements[g]["editable"]} for g in gids]
    return scene, gids, values


@pytest.mark.parametrize("page", EXPECTED)
def test_default_group_opens_with_origin_styles_and_writes_back(project, page):
    client, _ = project
    file, opened = _open(client, page, SAMPLE.read_bytes(), page)
    _, gids, values = _series(client, file, opened, opened["overrides"])
    for prop, wanted in EXPECTED[page].items():
        # A follower of the head's symbol has no control of its own.
        got = [v[prop].lower() for v in values if prop in v]
        assert got == wanted[: len(got)] and got
    edits = [dict(gid=gids[i], prop=prop, value=value) for i, prop, value in EDITS[page]]
    patches = [
        p
        for p in opened["overrides"]
        if (p["gid"], p["prop"]) not in {(e["gid"], e["prop"]) for e in edits}
    ] + edits
    hot, _, before = _series(client, file, opened, patches)
    response = post_origin_copy(
        client, file, opened, chart=opened["chart"], patches=patches, render=hot
    )
    assert response.status_code == 201, response.get_json()
    copy = read_origin_copy(response.get_json())
    saved_file, saved = _open(client, page, copy, f"{page}-saved")
    _, _, after = _series(client, saved_file, saved, saved["overrides"])
    for i, prop, value in EDITS[page]:
        assert before[i][prop].lower() == after[i][prop].lower() == value
