"""分类极坐标页：角度标签正读、字号随层缩放、外圈带刻度、不画内圈。"""

import re
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

pytest.importorskip("matplotlib")

from support.origin_http import post_origin_copy
from tavotto.engine import chartprofile, originchart, svgchart
from test_chart_native_api import _render
from test_chart_native_api import project as _native_project

SOURCE = Path(__file__).parent / "fixtures/origin/originlab/RadialBub.opju"
ENGINE = dict(tavotto="test", matplotlib="test", numpy="test")
project = _native_project


def test_radial_bubble_labels_follow_the_layer():
    source, chart, patches, _ = originchart.import_page(SOURCE.read_bytes(), ENGINE)
    # 层缩放系数 0.77 乘在刻度文字的名义字号 18 pt 上。
    assert chart["model"]["axes"][0]["polar"]["layer_scale"] == 0.77
    sizes = [p["value"] for p in patches if p["gid"] == "axes_0.xticks" and p["prop"] == "fontsize"]
    assert sizes == [13.86]

    view = list(map(float, ET.fromstring(source).get("viewBox").split()))
    fragment = svgchart.scaffold_fragment(
        chart["model"],
        dict(view_box=view, w_pt=view[2], h_pt=view[3]),
        patches=patches,
        legend=chart["binding"].get("legend", []),
        render_profile=chartprofile.NATIVE_PROFILE,
    )["fragment"]
    root = ET.fromstring(fragment)
    ns = "{http://www.w3.org/2000/svg}"
    angles = {}
    for node in root.iter(ns + "text"):
        if node.text in {f"g{i}" for i in range(1, 11)}:
            turn = re.search(r"rotate\((-?[\d.]+)", node.get("transform", ""))
            angles[node.text] = float(turn[1]) if turn else 0.0
    assert len(angles) == 10
    # SVG 的角度在 (-180, 180] 里，绝对值超过 90 就是倒着写的字。
    assert all(abs((a + 180) % 360 - 180) <= 90.001 for a in angles.values()), angles
    # 内圈的路径还在（matplotlib 总会输出），但不许描边。
    inner = root.find(".//*[@id='axes_0.spine_inner']")
    if inner is not None:
        assert all("stroke:" not in p.get("style", "") for p in inner.iter(ns + "path"))


def test_radial_bubble_rim_carries_inward_ticks_at_every_angle():
    _, chart, _, _ = originchart.import_page(SOURCE.read_bytes(), ENGINE)
    # 来源笔宽 0.5 pt、刻度长 8 pt，都按层缩放系数 0.77 画；主次刻度都朝里。
    assert chart["model"]["axes"][0]["polar"]["category_rim"] == dict(
        visible=True, color="#000000", linewidth=0.385, length=6.16, major="in", minor="in"
    )


def test_earlier_radial_bubble_import_keeps_its_text_size():
    reread = originchart.import_page(SOURCE.read_bytes(), ENGINE, native_polar_scale=False)
    assert "layer_scale" not in reread[1]["model"]["axes"][0]["polar"]
    sizes = [
        p["value"] for p in reread[2] if p["gid"] == "axes_0.xticks" and p["prop"] == "fontsize"
    ]
    assert sizes == [18]


def test_an_older_radial_bubble_panel_keeps_its_drawing_and_saves(project, monkeypatch):
    client, root = project
    read = originchart.import_view

    def archived(*args, **kwargs):
        return read(*args, **(kwargs | {"native_polar_scale": False}))

    with monkeypatch.context() as old:
        old.setattr(originchart, "import_view", archived)
        opened = client.post("/api/assets/import?name=old.opju", data=SOURCE.read_bytes())
    assert opened.status_code == 201, opened.get_json()
    opened = opened.get_json()
    panel = opened["imported_chart"]
    artwork = next(root.rglob(Path(opened["id"]).name)).read_bytes()
    # 旧图照原样画：图例引线两段，没有外圈字段；重新导入这张图仍可编辑。
    model = panel["chart"]["model"]
    assert "category_rim" not in model["axes"][0]["polar"]
    assert all(
        "stepped_leader" not in s.get("point_scale", {}).get("size_key", {})
        for s in model["series"]
    )
    again = client.post("/api/assets/import?name=old.svg", data=artwork).get_json()
    assert again["imported_chart"]["chart"] == panel["chart"]

    edits = [*panel["overrides"], dict(gid="axes_0.xticks", prop="fontsize", value=14)]
    hot = _render(client, panel["chart"], edits, file=opened["id"])
    saved = post_origin_copy(
        client, opened["id"], panel, chart=panel["chart"], patches=edits, render=hot
    )
    assert saved.status_code == 201, saved.get_json()


def test_a_fresh_radial_bubble_import_saves_a_storable_tick_size(project):
    client, _ = project
    opened = client.post("/api/assets/import?name=new.opju", data=SOURCE.read_bytes()).get_json()
    panel = opened["imported_chart"]
    # 来源按整数磅存字号：名义 20 磅按层缩放画成 15.4 磅。
    edits = [*panel["overrides"], dict(gid="axes_0.xticks", prop="fontsize", value=15.4)]
    hot = _render(client, panel["chart"], edits, file=opened["id"])
    saved = post_origin_copy(
        client, opened["id"], panel, chart=panel["chart"], patches=edits, render=hot
    )
    assert saved.status_code == 201, saved.get_json()
