"""工程没指定字体、负号写法时，按 Origin 自己的默认排版。"""

import re
from pathlib import Path
from xml.etree import ElementTree as ET

import numpy as np
import pytest

from tavotto.engine import (
    chartmanifest,
    chartmodel,
    chartprofile,
    originchart,
    originreplay,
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


def _assert_along_the_normal(fragment):
    root = ET.fromstring(fragment)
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
    _assert_along_the_normal(_draw(chart, source, edits)["fragment"])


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


@pytest.mark.parametrize("name", ["VarHist", "XPSArea"])
def test_the_vertical_title_follows_the_saved_attachment_despite_extra_flag_bits(name):
    raw = (Path(__file__).parent / f"fixtures/origin/originlab/{name}.opju").read_bytes()
    _, chart, _, _ = originchart.import_page(
        raw, dict(tavotto="t", matplotlib="m", numpy="n"), page="Graph1"
    )
    assert "left_ylabel_layout" in chart["model"]["axes"][0]


def test_the_horizontal_title_takes_its_saved_offset():
    raw = (Path(__file__).parent / "fixtures/origin/originlab/VarHist.opju").read_bytes()
    _, chart, _, _ = originchart.import_page(
        raw, dict(tavotto="t", matplotlib="m", numpy="n"), page="Graph1"
    )
    assert all(chart["model"]["axes"][0]["xlabel_tick_clearance"]["offset_pt"])


def test_tick_labels_take_the_saved_offset():
    """页面单独挪过刻度数字：按字号的百分数偏移；旧归档没有这一项，照旧重画。"""
    raw = (FIXTURES / "RngLabelsHisto.opju").read_bytes()
    source, chart, edits, _ = originchart.import_page(raw, ENGINE)
    axis = chart["model"]["axes"][0]
    assert axis["tick_label_shift"] == {"x": [-0.45, 0.5]}
    chartmodel.validate_model(chart["model"])

    def first_label(drawn):
        fragment = _draw(drawn, source, edits)["fragment"].decode()
        found = re.search(
            r'x="([0-9.]+)" y="([0-9.]+)" transform="rotate\(-60 [^>]*>16-18<', fragment
        )
        return float(found[1]), float(found[2])

    moved = first_label(chart)
    plain = [
        {k: v for k, v in a.items() if k != "tick_label_shift"} for a in chart["model"]["axes"]
    ]
    old = originreplay.drawn_like(chart, {**chart["model"], "axes": plain})
    assert "tick_label_shift" not in old["model"]["axes"][0]
    still = first_label(old)
    # 字号 14 pt：左移 45%、上移 50%（画面坐标向下为正）。
    assert moved[0] - still[0] == pytest.approx(-0.45 * 14, abs=0.05)
    assert moved[1] - still[1] == pytest.approx(-0.5 * 14, abs=0.05)


def test_the_saved_offset_applies_to_rows_without_tick_marks():
    """分组热图没有刻度线，不走按臂长摆放的规则，偏移照样生效。"""
    source, chart, edits, _ = originchart.import_page(
        (FIXTURES / "HeatmapGroup.opju").read_bytes(), ENGINE
    )
    assert chart["model"]["axes"][0]["tick_label_shift"]["y"] == [0.75, -0.1]

    def row_label(drawn):
        fragment = _draw(drawn, source, edits)["fragment"].decode()
        return float(re.search(r'x="([0-9.]+)" y="[0-9.]+"[^>]*>ss_1<', fragment)[1])

    plain = [
        {k: v for k, v in a.items() if k != "tick_label_shift"} for a in chart["model"]["axes"]
    ]
    old = originreplay.drawn_like(chart, {**chart["model"], "axes": plain})
    # 字号 18 pt，右移 75%。
    assert row_label(chart) - row_label(old) == pytest.approx(0.75 * 18, abs=0.05)


def test_a_rotated_axis_with_a_saved_pad_keeps_text_on_the_edge_normal():
    """工程另存的横轴间距带屏幕竖直的摆法；转过的轴仍沿边的法线让出距离。"""
    source, chart, edits, _ = originchart.import_page(
        (FIXTURES.parent / "iris.opju").read_bytes(), ENGINE
    )
    axis = chart["model"]["axes"][0]
    assert axis["tick_label_pad"]["x"]["anchor"]
    axis["rotation"] = -45
    chartmodel.validate_model(chart["model"])
    _assert_along_the_normal(_draw(chart, source, edits)["fragment"])


def test_rotated_axes_keep_tick_marks_on_the_edge_normal():
    source, chart, edits, _ = originchart.import_page(
        (FIXTURES.parent / "iris.opju").read_bytes(), ENGINE
    )
    axis = chart["model"]["axes"][0]
    assert axis["tick_geometry"]["length_scale"] != 1
    axis["rotation"] = -45
    root = ET.fromstring(_draw(chart, source, edits)["fragment"])
    uses = [
        e.get("{http://www.w3.org/1999/xlink}href")[1:]
        for g in root.iter()
        if g.get("id") == "axes_0.xaxis"
        for e in g.iter()
        if e.tag.endswith("use")
    ]
    assert uses
    for marker in set(uses):
        path = next(e for e in root.iter() if e.get("id") == marker).get("d")
        x, y = map(float, re.findall(r"L (\S+) (\S+)", path)[0])
        # SVG 的 y 向下，朝外的刻度指向左下。
        assert x < -1 and y > 1 and abs(x + y) < 0.01, path


@pytest.mark.parametrize("layers", [1, 2])
def test_the_identity_line_is_drawn_once_above_rotated_layers(layers):
    """边缘直方图那层后画：主图对角线挪到它上面画，只画一次，半透明时颜色不叠深。"""
    source, chart, edits, _ = originchart.import_page(
        (FIXTURES.parent / "iris.opju").read_bytes(), ENGINE
    )
    axes = chart["model"]["axes"]
    axes[0]["identity_line"] = dict(color="#123456", linewidth=2.0, linestyle="-")
    for n in range(layers):
        axes.append(dict(axes[0], id=f"marginal{n}", rotation=-45))
        del axes[-1]["identity_line"]
        axes[-1].pop("series_order", None)
    gid = _draw(chart, source, edits)["facts"]["identity_line_gid"]
    alpha = dict(gid=gid, prop="alpha", value=0.5)
    fragment = _draw(chart, source, [*edits, alpha])["fragment"].decode()
    assert fragment.count("stroke: #123456") == 1
    assert fragment.count(f'id="{gid}"') == 1
    assert re.search(r"stroke: #123456; stroke-opacity: 0.5[;\"]", fragment)
    assert fragment.index("stroke: #123456") > fragment.index(f'id="axes_{layers}"')

    lowered = dict(gid=gid, prop="zorder", value=0.5)
    fragment = _draw(chart, source, [*edits, lowered])["fragment"].decode()
    assert fragment.count("stroke: #123456") == 1
    assert fragment.index("stroke: #123456") < fragment.index(f'id="axes_{layers}"')

    hidden = dict(gid=gid, prop="visible", value=False)
    fragment = _draw(chart, source, [*edits, hidden])["fragment"].decode()
    assert "stroke: #123456" not in fragment


def _label_boxes(fig, axis):
    fig.canvas.draw()
    return np.array(
        [
            label.get_window_extent().bounds
            for tick in axis.get_major_ticks()
            for label in (tick.label1, tick.label2)
            if label.get_visible() and label.get_text()
        ]
    )


@pytest.mark.parametrize("anchor", ["shift", "source"])
@pytest.mark.parametrize("case", ["plain", "rotated", "multiline", "secondary"])
def test_applying_the_saved_offset_again_changes_nothing(anchor, case):
    """同一根轴处理两三次，位置不变；改字号后按新字号算。"""
    from matplotlib.figure import Figure

    def build(size):
        fig = Figure(figsize=(4, 3), dpi=72)
        ax = fig.add_subplot()
        ax.set_xticks([0, 0.5, 1])
        if case == "multiline":
            ax.set_xticklabels(["a\nb", "c\nd", "e\nf"])
        if case == "secondary":
            ax = ax.secondary_xaxis("top")
            ax.set_xticks([0, 0.5, 1])
        ax.tick_params(axis="x", labelsize=size, rotation=45 if case == "rotated" else 0)
        ax.xaxis.set_label_text("title")
        return fig, ax.xaxis

    def apply(axis):
        if anchor == "shift":
            chartmanifest._shift_tick_labels(axis, [0.5, -0.5])
        else:
            policy = dict(outward=1.75, inward=1.125, shift_em=[0.5, -0.5])
            chartmanifest._anchor_source_ticks(axis, policy)

    fig, axis = build(10)
    apply(axis)
    once, padding = _label_boxes(fig, axis), axis.labelpad
    for _ in range(2):
        apply(axis)
        assert _label_boxes(fig, axis) == pytest.approx(once)
        assert axis.labelpad == pytest.approx(padding)

    axis.axes.tick_params(axis="x", labelsize=20)
    apply(axis)
    fresh_fig, fresh = build(20)
    apply(fresh)
    assert _label_boxes(fig, axis) == pytest.approx(_label_boxes(fresh_fig, fresh))
    assert axis.labelpad == pytest.approx(fresh.labelpad)
