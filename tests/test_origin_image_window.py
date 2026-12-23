"""Image-window edits target the float plane, independently of a converted matrix book."""

import base64
import io
import struct
from pathlib import Path
from xml.etree import ElementTree as ET

import numpy as np
import pytest
from PIL import Image

from support.origin_http import post_origin_binding, post_origin_copy, read_origin_copy
from tavotto.engine import chartmodel, opju, originchart, originimage, originwrite
from test_chart_native_api import _render, project as native_project

project = native_project
SOURCE = Path(__file__).parent / "fixtures" / "origin" / "originlab" / "3DMap.opju"


def _matrix_record(raw):
    rec = originchart.select_page(raw, "Image1")[2]["MBook1"]
    # The independently converted matrix has a plain little-endian float32
    # block with seven bytes preceding its samples. It is an oracle only for
    # this unedited fixture; it must not become the image window's data owner.
    return raw[rec.start : rec.end]


def _pixels(svg):
    root = ET.fromstring(svg)
    (image,) = root.findall(".//{*}image")
    payload = image.get("{http://www.w3.org/1999/xlink}href").split(",", 1)[1]
    with Image.open(io.BytesIO(base64.b64decode(payload))) as bitmap:
        return np.array(bitmap.convert("RGBA"))


def test_image_window_pixels_and_display_range_survive_native_save(project):
    client, _ = project

    def load(raw):
        res = client.post("/api/assets/import?name=Terrain.opju&page=Image1", data=raw)
        assert res.status_code == 201, res.json
        return res.json["id"], res.json["imported_chart"]

    raw = SOURCE.read_bytes()
    matrix_record = _matrix_record(raw)
    wanted = (
        np.frombuffer(matrix_record, dtype="<f4", count=63336, offset=7).reshape(203, 312).copy()
    )
    fid, panel = load(raw)
    chart = panel["chart"]
    original = chart["model"]
    assert original["axes"][0]["rect"] == pytest.approx([0, 0, 824.16, 536.28])
    (series,) = original["series"]
    assert series["raster_extent"] == pytest.approx(
        [86.8974363656485, 87.1572637228862, 28.2648413793103, 28.4338913793103]
    )
    assert panel["omissions"] == ["raster_display"]
    grid = original["dataset"]["grids"]["grid1"]
    assert grid["encoding"] == "float32le"
    np.testing.assert_array_equal(chartmodel.grid_values(grid), wanted)
    (low, high) = wanted.min(), wanted.max()
    assert (series["style"]["vmin"], series["style"]["vmax"]) == (low, high)
    before = _render(client, chart, panel["overrides"], file=fid)
    pixels = _pixels(before["svg"])
    assert pixels.shape == (203, 312, 4) and np.all(pixels[:, :, 3] == 255)
    assert (
        np.max(
            np.abs(
                pixels[:, :, :3] - (255 * (wanted.astype(float) - low) / (high - low))[:, :, None]
            )
        )
        < 2
    )
    gid = next(e["gid"] for e in before["manifest"]["elements"] if e["role"] == "image")
    for edits, low, high in [
        ([[0, 0, 4175.5], [202, 311, 5723.25], [12, 70, None]], 4300, 5850),
        ([[12, 70, 5111.25]], 4500, 5300),
    ]:
        res = post_origin_binding(client, fid, chart, grid_id="grid1", grid_edits=edits)
        assert res.status_code == 200, res.json
        chart = res.json
        patches = panel["overrides"] + [
            dict(gid=gid, prop=k, value=v) for k, v in (("vmin", low), ("vmax", high))
        ]
        hot = _render(client, chart, patches, file=fid)
        for row, col, value in edits:
            wanted[row, col] = np.nan if value is None else value
        pixels = _pixels(hot["svg"])
        finite = np.isfinite(wanted)
        reference = 255 * np.clip((wanted.astype(float) - low) / (high - low), 0, 1)
        assert np.max(np.abs(pixels[finite, :3] - reference[finite, None])) < 2
        np.testing.assert_array_equal(pixels[:, :, 3], finite * 255)
        res = post_origin_copy(client, fid, panel, chart=chart, patches=patches, render=hot)
        assert res.status_code == 201, res.json
        saved = read_origin_copy(res.json)
        assert _matrix_record(saved) == matrix_record
        fid, panel = load(saved)
        chart = panel["chart"]
        reopened = np.array(
            chartmodel.grid_values(chart["model"]["dataset"]["grids"]["grid1"]), dtype=float
        )
        np.testing.assert_array_equal(reopened, wanted)
        assert _render(client, chart, panel["overrides"], file=fid)["svg"] == hot["svg"]


@pytest.mark.parametrize(
    "slot,fmt,value,error",
    [
        (172, "I", 0, "pixel format"),
        (176, "I", 2**30, "pixel format"),
        (180, "I", 3, "pixel format"),
        (200, "I", 0, "pixel format"),
        (-8, "d", 0.1, "no-data marker"),
        (20, "d", 6100, "display range"),
    ],
)
def test_unsupported_media_format_never_falls_back_to_the_sibling_matrix(slot, fmt, value, error):
    raw = SOURCE.read_bytes()
    (graph, _, _, _) = originchart.select_page(raw, "Image1")
    plane, *_ = originimage.read(raw, graph[2][0], graph[3])
    a, z = plane.span
    data = opju.lz4_object(raw, a, z, limit=1 << 20)
    struct.pack_into("<" + fmt, data, slot, value)
    packed = opju.lz4_literal_prefix(len(data)) + data
    mutated = originwrite._assemble(
        raw,
        {
            (a, z): b"\x81"
            + opju.encode_varint(len(data))
            + opju.encode_varint(len(packed))
            + packed
        },
    )
    with pytest.raises(opju.OriginFormatError, match=error):
        originchart.import_page(mutated, {}, page="Image1")


def test_finite_elevation_cannot_be_written_as_native_missing_data():
    raw = SOURCE.read_bytes()
    graph = originchart.select_page(raw, "Image1")[0]
    plane, grid, _ = originimage.read(raw, graph[2][0], graph[3])
    rows = chartmodel.grid_values(grid)
    rows[0][0] = plane.missing
    changes = {}
    with pytest.raises(opju.OriginFormatError, match="native no-data marker"):
        plane.update(raw, changes, rows=rows)
    assert changes == {}
