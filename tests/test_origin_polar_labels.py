"""分类极坐标页：角度标签正读、字号随层缩放、外圈带刻度、不画内圈。"""

import re
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

pytest.importorskip("matplotlib")

from tavotto.engine import chartprofile, originchart, svgchart

SOURCE = Path(__file__).parent / "fixtures/origin/originlab/RadialBub.opju"
ENGINE = dict(tavotto="test", matplotlib="test", numpy="test")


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
