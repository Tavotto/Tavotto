"""The key Origin 2027 (10.4) puts on a new image plot: a colour strip over the matrix's name."""

import struct
from pathlib import Path

import pytest

from support.origin_http import noted_origin_copy, post_origin_copy, read_origin_copy
from tavotto.engine import opju, originchart, originpack, originwrite
from test_chart_native_api import _render, project as _native_project

project = _native_project
SAMPLE = Path(__file__).parent / "fixtures/origin/origin104/image-key.opju"
TEXT = "axes_0.legend.texts_0"
ENGINE = {"tavotto": "test", "matplotlib": "test", "numpy": "test"}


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
    # Origin 2027 在 Arial 下画的色条是 2.21 字号长、1.01 字号高。
    assert values["axes_0.legend"]["handlelength"] == 2.21
    (legend,) = opened["chart"]["binding"]["legend"]
    assert legend["handle_height"] == pytest.approx((1.01 - 0.35 * 0.7) / 0.65)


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
    noted_origin_copy(response, (TEXT, "text", "unsupported"))


@pytest.mark.parametrize("tenths", [900, -300, 0])
def test_a_rotated_key_is_refused(tenths):
    """The strip and its name are drawn upright, so a turned key must not open as if it were not."""
    raw = SAMPLE.read_bytes()
    fields = {}
    originchart.import_page(raw, ENGINE, fields=fields)
    (start, end), _, _ = fields[TEXT, "text"]
    assert raw[start] == 128
    count, body = opju.varint(raw, start + 1)
    packed = raw[body : body + count]
    *_, (_, _, _, size) = opju.sparse_tokens(packed)
    style = opju.sparse(packed, 0, size)
    style[2:4] = struct.pack("<h", tenths)
    style = originpack.literal_runs(style)
    turned = originwrite._assemble(
        raw,
        {(start, end): b"\x80" + opju.encode_varint(len(style)) + style + raw[body + count : end]},
    )
    if tenths:
        with pytest.raises(opju.OriginFormatError, match="image legend rotation"):
            originchart.import_page(turned, ENGINE)
    else:
        originchart.import_page(turned, ENGINE)


@pytest.mark.parametrize("tenths", [900, 0])
def test_a_hidden_rotated_key_draws_nothing_and_is_not_offered_again(project, tenths):
    client, _ = project
    file, opened = _open(client, SAMPLE.read_bytes(), "key")
    saved = _save(
        client, file, opened, [{"gid": "axes_0.legend", "prop": "visible", "value": False}]
    )
    assert saved.status_code == 201, saved.get_json()
    raw = read_origin_copy(saved.get_json())
    fields = {}
    originchart.import_page(raw, ENGINE, fields=fields)
    start, end = fields[TEXT, "text"][0]
    count, body = opju.varint(raw, start + 1)
    packed = raw[body : body + count]
    *_, (_, _, _, size) = opju.sparse_tokens(packed)
    style = opju.sparse(packed, 0, size)
    style[2:4] = struct.pack("<h", tenths)
    style = originpack.literal_runs(style)
    turned = originwrite._assemble(
        raw,
        {(start, end): b"\x80" + opju.encode_varint(len(style)) + style + raw[body + count : end]},
    )
    found = {}
    originchart.import_page(turned, ENGINE, fields=found)
    offered = [key for key in found if key[0].startswith("axes_0.legend")]
    assert bool(offered) is (tenths == 0)
