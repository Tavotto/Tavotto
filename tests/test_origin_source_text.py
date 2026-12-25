"""工程没指定字体、负号写法时，按 Origin 自己的默认排版。"""

import re
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from tavotto.engine import (
    chartmanifest,
    chartmodel,
    chartprofile,
    originchart,
    originwrite,
    svgchart,
)

FIXTURES = Path(__file__).parent / "fixtures" / "origin" / "originlab"
ENGINE = dict(tavotto="test", matplotlib="test", numpy="test")


def _draw(chart, source, edits):
    view = list(map(float, ET.fromstring(source).get("viewBox").split()))
    return svgchart.scaffold_fragment(
        chart["model"],
        dict(view_box=view, w_pt=view[2], h_pt=view[3]),
        patches=edits,
        legend=chart["binding"].get("legend", []),
        render_profile=chartprofile.NATIVE_PROFILE,
    )


@pytest.mark.parametrize(
    ("sample", "long_minus"),
    [("Climate.opju", False), ("LogLog.opju", False), ("EnergyDiagram.opju", True)],
)
def test_imported_text_uses_the_application_font(sample, long_minus):
    source, chart, edits, _ = originchart.import_page((FIXTURES / sample).read_bytes(), ENGINE)
    assert chart["model"]["default_fontfamily"] == "Arial"
    assert chart["model"]["long_minus"] is long_minus
    chartmodel.validate_model(chart["model"])
    fragment = _draw(chart, source, edits)["fragment"].decode()
    # 工程写了字体的照旧；没写的从 Arial 起，DejaVu 只做缺字回退。
    chains = re.findall(r"font(?:-family)?: (?:[^;\"]*?px )?('[^;\"]+)", fragment)
    assert chains and not any(chain.startswith("'DejaVu") for chain in chains), set(chains)
    # EnergyDiagram 整页都写了 Times New Roman。
    assert long_minus or any(chain.startswith("'Arial'") for chain in chains)
    if not long_minus:
        assert "−" not in fragment


def test_saved_charts_without_the_fields_keep_their_drawing():
    source, chart, edits, _ = originchart.import_page(
        (FIXTURES / "Climate.opju").read_bytes(), ENGINE
    )
    model = dict(chart["model"])
    del model["default_fontfamily"], model["long_minus"]
    fragment = _draw({**chart, "model": model}, source, edits)["fragment"].decode()
    assert "−" in fragment


def test_tick_labels_clear_the_axis_by_the_tick_arm():
    """iris 的纵轴：轴线在 x=138.24，刻度臂长 8，朝外，数字右缘离轴线 1.75 臂长；字号 24。"""
    raw = (FIXTURES.parent / "iris.opju").read_bytes()
    source, chart, edits, _ = originchart.import_page(raw, ENGINE)
    assert chart["model"]["tick_label_arms"] == {"outward": 1.75, "inward": 1.125}
    fragment = _draw(chart, source, edits)["fragment"].decode()
    where = re.search(
        r'text-anchor: end; fill: [^"]*" x="([0-9.]+)" y="([0-9.]+)"[^>]*>1<', fragment
    )
    assert float(where[1]) == pytest.approx(138.24 - 14.0, abs=0.5)
    # 旧归档没有这一项，仍按绘图库的默认间距。
    del chart["model"]["tick_label_arms"]
    old = _draw(chart, source, edits)["fragment"].decode()
    where = re.search(r'text-anchor: end; fill: [^"]*" x="([0-9.]+)" y="([0-9.]+)"[^>]*>1<', old)
    assert float(where[1]) == pytest.approx(126.38, abs=0.5)


def test_rotated_axes_keep_text_along_the_edge_normal():
    """转了 -45° 的坐标轴：刻度文字沿边的外法线（左下）离开轴线，右端对齐。

    拿普通直角坐标的样例把模型转过去，不依赖能否打开某个带旋转图层的原件。
    """
    source, chart, edits, _ = originchart.import_page(
        (FIXTURES.parent / "iris.opju").read_bytes(), ENGINE
    )
    assert chart["model"]["tick_label_arms"] and chart["model"]["axes"][0]["tick_marks"]
    chart["model"]["axes"][0]["rotation"] = -45
    # iris 横轴另存了一份刻度间距，与本条要看的臂长摆法无关。
    del chart["model"]["axes"][0]["tick_label_pad"]
    chartmodel.validate_model(chart["model"])
    root = ET.fromstring(_draw(chart, source, edits)["fragment"])
    axis = next(g for g in root.iter() if g.get("id") == "axes_0.xaxis")
    seen = 0
    for tick in axis:
        mark = next((e for e in tick.iter() if e.tag.endswith("use")), None)
        text = next((e for e in tick.iter() if e.tag.endswith("text")), None)
        if mark is None or text is None:
            continue
        seen += 1
        assert "text-anchor: end" in text.get("style"), text.text
        assert float(text.get("x")) < float(mark.get("x")) - 5, text.text
        assert float(text.get("y")) > float(mark.get("y")) + 5, text.text
    assert seen >= 5


@pytest.mark.parametrize(
    "sample", ["CircularRadar.opju", "PolarHeatmap.opju", "Ternary0at1node.opju"]
)
def test_polar_and_ternary_axes_keep_their_own_label_layout(sample, monkeypatch):
    """极坐标、三元沿各自的边摆字，刻度臂长那套屏幕横竖的摆法不套给它们。

    现有三页的文字由子类在绘制时重摆，画面看不出差别，所以直接看哪些轴被交给了这套摆法。
    """
    anchored = []
    monkeypatch.setattr(
        chartmanifest, "_anchor_source_ticks", lambda axis, clearance: anchored.append(axis)
    )
    source, chart, edits, _ = originchart.import_page((FIXTURES / sample).read_bytes(), ENGINE)
    assert chart["model"]["tick_label_arms"]
    _draw(chart, source, edits)
    assert anchored == []


@pytest.mark.parametrize("sample", ["Climate.opju", "EnergyDiagram.opju"])
def test_saving_an_untouched_page_writes_nothing(sample):
    """刻度臂长、默认字体、长减号只用于画图：没改过就写回，原工程一个字节也不动。"""
    raw = (FIXTURES / sample).read_bytes()
    fields: dict = {}
    _, chart, edits, _ = originchart.import_page(raw, ENGINE, fields=fields, layout={})
    plan = originwrite.plan_records(raw, fields, chart, edits, edits)
    assert plan.apply(raw) == raw
