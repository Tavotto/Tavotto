"""2afde40fdd 导入的面板在位置规则修正之后仍能存回。

夹具是那一版导入同一份样例时真实记下的图表与原始样式；画面由当前环境现画，
因此与 matplotlib 版本、字体和操作系统无关。
"""

import json
import lzma
from pathlib import Path

import pytest

from support.origin_http import post_origin_copy
from tavotto import svgscene
from tavotto.engine import chartprofile, originsave
from test_chart_native_api import _render, project as _native_project
from test_origin_tick_pens import _upload

project = _native_project
FIXTURES = Path(__file__).parent / "fixtures" / "origin"


def _archived(client, monkeypatch, name):
    """按那一版的读取结果导入，其余都走产品自己的导入流程。"""
    path = FIXTURES / "archived" / f"{name}-2afde40fdd.json.xz"
    old = json.loads(lzma.decompress(path.read_bytes()))
    read = originsave.origin_render

    def as_then(host, raw, engine, page, **options):
        # 那一版丢掉半磅字号，画面与字号都是整数磅。
        options["native_half_point_text"] = False
        source, chart, now, omissions, _, _ = read(host, raw, engine, page, **options)
        model = {
            **old["chart"]["model"],
            "engine": chart["model"]["engine"],
            "scene_digest": chart["model"]["scene_digest"],
        }
        binding = {**old["chart"]["binding"], "scene_digest": chart["binding"]["scene_digest"]}
        assert (model, binding) != (chart["model"], chart["binding"])
        frame = host.source_frame(source, svgscene.scene_inventory(source))
        # 图例行距是按字体现量的，各版 matplotlib 略有出入，取当前环境量得的值。
        measured = {
            (e["gid"], e["prop"]): e
            for e in now
            if e["prop"] in {"labelspacing", "handletextpad", "borderpad"}
        }
        edits = [measured.get((e["gid"], e["prop"]), e) for e in old["overrides"]]
        profile = chartprofile.NATIVE_PROFILE
        svg, scaffold = host.compose_chart(source, model, binding, frame, profile, edits)
        return source, {"model": model, "binding": binding}, edits, omissions, svg, scaffold

    raw = (FIXTURES / "originlab" / f"{name}.opju").read_bytes()
    with monkeypatch.context() as then:
        then.setattr(originsave, "origin_render", as_then)
        return _upload(client, raw, name, old["page"])


@pytest.mark.parametrize("retitle", [False, True])
@pytest.mark.parametrize("name", ["ColumnLine", "PeriodicTable", "waterfallinset"])
def test_a_panel_imported_before_the_position_fixes_saves(project, monkeypatch, name, retitle):
    client, _ = project
    panel = _archived(client, monkeypatch, name)
    patches = list(panel["patches"])
    if retitle:
        patches.append(dict(gid="axes_0.xlabel", prop="text", value="Renamed"))
    hot = _render(client, panel["chart"], patches, file=panel["id"])
    reply = post_origin_copy(
        client, panel["id"], panel, chart=panel["chart"], patches=patches, render=hot
    )
    assert reply.status_code == 201, reply.json
    assert not reply.json.get("not_saved")
