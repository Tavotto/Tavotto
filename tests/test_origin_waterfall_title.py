"""瀑布图横轴标题：Origin 按另存的小数位置重画，挪动要连它一起写。"""

import struct
from pathlib import Path

from tavotto.engine import originchart
from test_chart_native_api import _render, project as native_project
from test_origin_color_scale import _copy, _import, _save

project = native_project
FIXTURE = Path(__file__).parent / "fixtures/origin/originlab/waterfallinset.opju"
STORED = bytes.fromhex("551974df8c42893f7562f0f700b9f9c0")
ENGINE = {"tavotto": "test", "matplotlib": "test", "numpy": "test"}


def test_title_fraction_is_offered_to_the_writer():
    raw = FIXTURE.read_bytes()
    fields: dict = {}
    originchart.import_page(raw, ENGINE, page="Graph2", fields=fields)
    payload, (x, per_count, base), encoding = fields[("axes_0.xlabel", "title_fraction")]
    assert encoding == "axis_title_fraction"
    assert x == struct.unpack("<d", STORED[:8])[0]
    assert base == 0
    # 9 个计数在 Origin 2027 里读成 x=49.5615（轴范围 10..70）。
    assert round(40 + (x + 9 * per_count) * 60, 2) == 49.56
    assert raw[payload[0] : payload[1]].count(STORED[:4]) == 1


def test_moving_the_title_rewrites_the_stored_position(project):
    client, _ = project
    body = _import(client, FIXTURE.read_bytes(), "Graph2")
    before = _render(client, body["chart"], body["patches"], file=body["id"])
    title = next(e for e in before["manifest"]["elements"] if e["gid"] == "axes_0.xlabel")
    x, y = title["anchor"]
    move = {"gid": "axes_0.xlabel", "prop": "pos_frac", "value": [x + 0.1, y - 0.05]}
    body["patches"] = [*body["patches"], move]

    # 纵向写不进这类标题：先给出能存的位置，保持原来的高度。
    _, refused = _save(client, body)
    assert refused.json["code"] == "origin_copy_title_position", refused.json
    [offered] = refused.json["params"]["patches"]
    assert offered["value"][1] == y
    body["patches"][-1] = offered

    saved = _copy(_save(client, body)[1])
    at = saved.find(STORED[8:]) - 8
    assert at > 0, "纵向的小数不改"
    moved = struct.unpack_from("<d", saved, at)[0]
    assert round(40 + moved * 60, 2) == 49.56


def test_waterfall_titles_without_a_stored_position_get_one():
    # waterfallcolorfill 两个标题的小数都是 0（自动），只写计数 Origin 里不动。
    fields: dict = {}
    raw = (FIXTURE.parent / "waterfallcolorfill.opju").read_bytes()
    originchart.import_page(raw, ENGINE, fields=fields)
    for gid in ("axes_0.xlabel", "axes_0.ylabel"):
        _, (x, per_count, base), _ = fields[(gid, "title_fraction")]
        assert (x, base) == (0.0, 0)
        assert 0 < per_count < 0.05
