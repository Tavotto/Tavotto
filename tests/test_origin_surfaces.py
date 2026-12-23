"""Compare the shared height field and native save to real Origin Viewer drawings."""

from hashlib import sha256
from pathlib import Path

import numpy as np
import pytest

from support.origin_http import post_origin_binding, post_origin_copy, read_origin_copy
from tavotto.engine import chartmodel, chartsurface, originchart
from test_chart_native_api import _render, project as native_project

project = native_project
FIXTURES = Path(__file__).parent / "fixtures" / "origin" / "originlab"
CASES = [
    (
        "3DMap",
        (203, 312),
        "4b25e00f343347e64ac8c64b5ce60e69f7294c23c18ab35e7d0c13e8d9c5cae9",
        [-0.24750772, -0.29868406, -0.92169827],
        6,
        3,
    ),
    (
        "RaisedReliefMap",
        (129, 176),
        "6d09114d5f4289b16697deffee64c15d8fc11ef01efd6e3e46243b1fececb83b",
        [0.005542018, -0.11513966, -0.99333382],
        10,
        7,
    ),
]


def _model(raw, page):
    selected = originchart.select_page(raw, page)
    return originchart.import_view(raw, selected, dict(tavotto="t", matplotlib="m", numpy="n"))[1][
        "model"
    ]


def _vertices(model):
    (axis,) = model["axes"]
    (series,) = model["series"]
    spec = axis["depth_projection"]
    rows = np.array(chartmodel.grid_values(model["dataset"]["grids"][series["grid"]]), dtype=float)
    x0, x1, y0, y1 = series["image_spec"]["extent"]
    x = x0 + (np.arange(rows.shape[1]) + 0.5) * (x1 - x0) / rows.shape[1]
    y = y0 + (np.arange(rows.shape[0]) + 0.5) * (y1 - y0) / rows.shape[0]
    xx, yy = np.meshgrid(x, y)
    limits = np.array([axis["xlim"], axis["ylim"], spec["limits"]])
    normalized = (np.stack((xx, yy, rows), axis=-1) - limits[:, 0]) / (limits[:, 1] - limits[:, 0])
    return normalized @ spec["camera"]["basis"]


@pytest.mark.parametrize(("name", "shape", "digest", "normal", "x_ticks", "y_ticks"), CASES)
def test_native_surface_topology_and_edited_copy(
    project, name, shape, digest, normal, x_ticks, y_ticks
):
    client, _ = project

    def load(raw):
        response = client.post("/api/assets/import?name=Terrain.opju&page=Graph1", data=raw)
        assert response.status_code == 201, response.json
        return response.json["id"], response.json["imported_chart"]

    raw = (FIXTURES / (name + ".opju")).read_bytes()
    asset, panel = load(raw)
    chart = panel["chart"]
    model = chart["model"]
    vertices = _vertices(model)
    assert vertices.shape[:2] == shape
    triangles, normals = chartsurface.mesh(vertices)
    assert sha256(triangles.astype("<u4").tobytes()).hexdigest() == digest
    np.testing.assert_allclose(normals[0], normal, atol=3e-7)
    (series,) = model["series"]
    assert series["height_surface"]["walls"] == ["#78808B", "#3A4048"]
    original = _render(client, chart, panel["overrides"], file=asset)
    for dim, count in enumerate((x_ticks, y_ticks)):
        assert original["svg"].count(f"scale-{dim}-label-") == count
    assert ("cbar_node" in series) == (name == "RaisedReliefMap")

    # The floor is behind the terrain in a top view and in front from below.
    # Check the order of the actual SVG drawing operations.
    def floor_is_behind(render):
        import xml.etree.ElementTree as ET

        elements = list(ET.fromstring(render["svg"]).iter())
        ticks = next(el for el in elements if el.get("id") == "axes_0.artists_0-ticks")
        image = next(el for el in elements if el.tag.endswith("}image"))
        return elements.index(ticks) < elements.index(image)

    assert floor_is_behind(original)
    below = [*panel["overrides"], dict(gid="axes_0", prop="elev", value=-65)]
    assert not floor_is_behind(_render(client, chart, below, file=asset))
    gid = next(e["gid"] for e in original["manifest"]["elements"] if e["role"] == "image")
    edits = [[20, 18, 5500 if name == "3DMap" else 700], [70, 42, None]]
    response = post_origin_binding(client, asset, chart, grid_id=series["grid"], grid_edits=edits)
    assert response.status_code == 200, response.json
    chart = response.json
    patches = [
        *panel["overrides"],
        dict(gid=gid, prop="cmap", value="viridis"),
        dict(gid="axes_0", prop="azim", value=-58),
    ]
    hot = _render(client, chart, patches, file=asset)
    response = post_origin_copy(client, asset, panel, chart=chart, patches=patches, render=hot)
    assert response.status_code == 201, response.json
    saved = read_origin_copy(response.json)
    second, cold = load(saved)
    restored = cold["chart"]["model"]
    assert restored["dataset"] == chart["model"]["dataset"]
    assert restored["axes"][0]["depth_projection"]["camera"]["view"]["azim"] == pytest.approx(-58)
    assert restored["series"][0]["image_spec"]["palette"] == "viridis"
    assert (
        original["svg"]
        != hot["svg"]
        == _render(client, cold["chart"], cold["overrides"], file=second)["svg"]
    )
    if name == "3DMap":
        assert _model(raw, "Image1")["dataset"] == _model(saved, "Image1")["dataset"]


def test_viewer_triangles_when_interior_and_perimeter_samples_are_missing():
    model = _model((FIXTURES / "3DMap.opju").read_bytes(), "Graph1")
    vertices = _vertices(model)
    vertices[95:102, 115:125, 2] = np.nan
    for row, col in ((0, 0), (0, 33), (70, 42)):
        vertices[row, col, 2] = np.nan
    triangles, _ = chartsurface.mesh(vertices)
    assert len(triangles) == 125465
    assert (
        sha256(triangles.astype("<u4").tobytes()).hexdigest()
        == "3cbc72b5bb8e0988d3b18fb448a301d2138097fbf41c09d56435226ed8d0497d"
    )


def test_near_plane_interpolates_crossing_triangle_height_and_light():
    # Columns 0..2 are homogeneous display coordinates. The remaining scalar
    # varies linearly along the two edges that cross the camera's near plane.
    vertices = np.zeros((3, 10))
    vertices[:, :3] = [[0, 0, 0], [2, 0, 2], [0, 2, 2]]
    vertices[:, 7] = [100, 200, 400]
    out, [(triangles, _)] = chartsurface._clip_triangles(
        vertices, [(np.array([[0, 1, 2]]), None)], [1, 10]
    )
    assert len(triangles) == 2
    visible = out[np.unique(triangles)]
    assert sorted(visible[visible[:, 2] == 1, 7]) == [150, 250]
