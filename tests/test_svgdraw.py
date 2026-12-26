"""整张示意图：模型写 SVG → 画布对象（`engine/svgdraw.py`，ADR 0223 修订 2026-12-23）。模型一律是假的。"""

from __future__ import annotations

import random
import re
import time

import pytest

from tavotto.engine import changeplan as cp, svgdraw, vectorplan as vp

PAGE = {"w": 180, "h": 120}
CANVAS = {"page": PAGE, "objects": []}
PUMP = (
    "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 180 120' font-family='Arial, sans-serif'>"
    "<rect width='180' height='120' fill='#fff'/>"
    "<defs><circle id='bead' r='2' fill='#ccc' stroke='#333' stroke-width='0.2'/></defs>"
    "<g id='Left step'><g id='Pump_body'><rect x='20' y='30' width='40' height='30' rx='3' fill='#dde' stroke='#234' stroke-width='0.4'/>"
    "<text x='40' y='46' font-size='3' text-anchor='middle'>Pump</text></g>"
    "<g id='Pump_body'><use href='#bead' x='80' y='50'/><use href='#bead' x='84' y='50'/></g></g>"
    "<line x1='100' y1='50' x2='140' y2='50' stroke='#c00' stroke-width='0.6' stroke-dasharray='2 1'/>"
    "</svg>"
)


@pytest.fixture(autouse=True)
def _pro(monkeypatch):
    """从零画整张图是 Pro 功能；没有授权的情形在 `test_mcp_layout_draw` 里看护。"""
    monkeypatch.setattr(cp.drawhost, "licensed", lambda: True)


def _op(svg):
    return {"op": "draw_svg", "svg": svg}


def _land(svg, canvas=CANVAS):
    got = vp.plan(canvas, [_op(svg)])
    assert got["ok"], got["errors"]
    return got["objects"]


def test_everything_lands_where_it_was_drawn_as_editable_named_objects():
    objs = _land(PUMP)
    assert [o["type"] for o in objs] == ["shape", "text", "shape", "shape", "arrow"]  # 整页白底不留
    body, label, bead, _b, line = objs
    assert (body["x"], body["y"], body["w"], body["h"]) == pytest.approx((20, 30, 40, 30), abs=1e-3)
    assert label["x"] + label["w"] / 2 == pytest.approx(40, abs=0.01)
    assert label["sizePt"] * svgdraw.PT == pytest.approx(3, abs=1e-3)
    assert (bead["x"], bead["y"], bead["w"]) == pytest.approx((78, 48, 4), abs=1e-3)
    assert (line["x"], line["w"]) == pytest.approx((100, 40), abs=1e-3)
    assert line["head"] == "none"
    names = list(body["groupNames"].values())
    assert names == ["Left step", "Pump body"]
    assert list(bead["groupNames"].values()) == ["Left step", "Pump body 2"]  # 重名的是两个组


def test_the_same_drawing_gets_the_same_ids_every_time():
    assert _land(PUMP) == _land(PUMP)


def test_text_box_is_wide_enough_to_stay_on_one_line():
    from tavotto.rendercore import facade

    svg = "<svg viewBox='0 0 180 120'><text x='90' y='50' font-size='3.4' font-weight='700' text-anchor='{}' font-family='Arial'>WWMM CO<tspan font-size='2.2' dy='0.8'>2</tspan></text></svg>"
    for anchor in ("start", "middle", "end"):
        (o,) = _land(svg.format(anchor))
        wide = facade.text_width("WWMM CO", o["sizePt"], True, False, "sans-serif") * svgdraw.PT
        assert o["w"] > wide
        at = {"start": o["x"], "middle": o["x"] + o["w"] / 2, "end": o["x"] + o["w"]}[anchor]
        assert at == pytest.approx(90, abs=0.01)


@pytest.mark.parametrize(
    "body",
    [
        "<text x='9' y='9' font-size='3'>A &amp; B &nbsp; C & D &alpha;</text>",
        "<g id='a b'><path d='M0 0H9' stroke='red'/></g><g id='a b'><path d='M0 5H9' stroke='red'/></g>",
        "<filter id='f'><feGaussianBlur stdDeviation='2'/></filter><rect filter='url(#f)' x='9' y='9' width='9' height='9'/>",
        "<style>.a{fill:red}</style><rect class='a' x='9' y='9' width='9' height='9'/>",
        "<path d='M9 9H50' stroke='#000' stroke-width='0.01' stroke-dasharray='1 1 1 1 1 1 1 1 1 1 1 1 1 1'/>",
        "<script>alert(1)</script><rect onclick='x()' x='9' y='9' width='9' height='9'/>",
    ],
)
def test_common_slips_do_not_cost_the_drawing(body):
    assert _land(f"说明文字 <svg viewBox='0 0 180 120'>{body}</svg> 结尾")


def test_no_line_of_text_is_lost_on_the_way_to_the_canvas():
    got = _land(
        "<svg viewBox='0 0 180 120'>"
        "<text x='9' y='20' font-size='2.5'>CO<tspan dy='0.5' font-size='2.3'>2</tspan><tspan dy='-0.5'>（二氧化碳）</tspan></text>"
        "<text x='9' y='30' font-size='3'>升<tspan dy='-3'>高很多的话</tspan></text></svg>"
    )
    assert [o["name"] for o in got] == ["CO2（二氧化碳）", "升高很多的话"]


def test_a_bigger_viewbox_is_scaled_into_the_page_and_a_small_one_keeps_its_place():
    (o,) = _land(
        "<svg viewBox='0 0 1800 1200'><rect x='900' y='600' width='90' height='60' fill='#123456'/></svg>"
    )
    assert (o["x"], o["y"], o["w"]) == pytest.approx((90, 60, 9), abs=1e-3)
    (o,) = _land(
        "<svg viewBox='40 30 60 50'><rect x='50' y='40' width='9' height='6' fill='#123456'/></svg>"
    )
    assert (o["x"], o["y"], o["w"]) == pytest.approx((50, 40, 9), abs=1e-3)


def test_only_the_desktop_assistant_can_draw_a_whole_figure():
    from tavotto.engine import vectoredit as ve

    got = ve._plan(CANVAS, [_op(PUMP)], ve.unmeasured_panel, None)  # noqa: SLF001
    assert got["errors"] == [{"code": "bad_op", "index": 0}]


def test_words_on_a_colour_block_do_not_reject_the_drawing():
    got = vp.plan(CANVAS, [_op(PUMP)])
    assert got["ok"] and not [c for c in got["checks"] if c["status"] == "fail"]


def test_findings_name_what_is_certainly_wrong():
    svg = (
        "<svg viewBox='0 0 180 120' font-family='Arial'><text x='20' y='20' font-size='3'>alpha one</text>"
        "<text x='22' y='20.5' font-size='3'>beta two</text><text x='172' y='60' font-size='3'>outside the page</text>"
        "<text x='60' y='80' font-size='3'>struck out</text><line x1='50' y1='79' x2='90' y2='79' stroke='#000'/></svg>"
    )
    said = "\n".join(svgdraw.findings(_land(svg), PAGE))
    assert "「alpha one」与「beta two」重叠" in said
    assert "「outside the page」超出页面" in said
    assert "有线从「struck out」上穿过" in said
    assert svgdraw.findings(_land(PUMP), PAGE) == []


def test_a_line_under_a_labelled_disc_does_not_cross_the_label():
    line = "<line x1='20' y1='50' x2='80' y2='50' stroke='#000'/>"
    disc = "<circle cx='50' cy='50' r='4' fill='#fff' stroke='#000'/>"
    text = "<text x='50' y='51' font-size='3' text-anchor='middle' font-family='Arial'>ion</text>"
    said = lambda *parts: svgdraw.findings(  # noqa: E731
        _land(f"<svg viewBox='0 0 180 120'>{''.join(parts)}</svg>"), PAGE
    )
    assert said(line, disc, text) == []
    assert said(line, text) == said(disc, text, line) == ["有线从「ion」上穿过"]


@pytest.mark.parametrize(
    ("line", "text", "hit"),
    [
        ("<path d='M20 40C40 60 60 60 90 40' fill='none' stroke='#000'/>", "x='50' y='55.5'", True),  # 弯箭头、曲线
        ("<path d='M20 40L55 70V20' fill='none' stroke='#000'/>", "x='50' y='50'", True),  # 折线
        ("<rect x='20' y='20' width='32' height='60' fill='#eef' stroke='#000'/>", "x='50' y='50'", True),  # 骑在边上
        ("<rect x='20' y='20' width='90' height='60' fill='#eef' stroke='#000'/>", "x='50' y='50'", False),  # 整个在框里
        ("<circle cx='57' cy='49' r='8' fill='#fff' stroke='#000'/>", "x='50' y='50'", False),  # 小圆擦过字的四角
        ("<circle cx='57' cy='49' r='4' fill='#fff' stroke='#000'/>", "x='50' y='50'", True),  # 字比圆宽
        ("<path d='M20 40L55 70V20' fill='none' stroke='#000' opacity='.2'/>", "x='50' y='50'", False),  # 淡的底纹
        ("<line x1='20' y1='50' x2='90' y2='50' stroke='#000'/>", "x='50' y='51' transform='rotate(-90 50 51)'", True),
        ("<line x1='56' y1='20' x2='56' y2='90' stroke='#000'/>", "x='50' y='51' transform='rotate(-90 50 51)'", False),  # 竖排的字旁边
    ],
)  # fmt: skip
def test_any_visible_line_over_a_word_is_named(line, text, hit):
    svg = f"<svg viewBox='0 0 180 120'>{line}<text {text} font-size='3' font-family='Arial'>notch here</text></svg>"
    got = svgdraw.findings(_land(svg), PAGE)
    assert got == (["有线从「notch here」上穿过"] if hit else [])


def test_edits_apply_only_when_the_place_is_certain():
    svg = "<g><a/><b/><b/></g>"
    edits = [
        {"old": "<a/>", "new": "<c/>"},
        {"old": "<b/>", "new": "X"},
        {"old": "nope", "new": "X"},
        None,
        {"old": "", "new": "X"},
    ]
    assert svgdraw.apply_edits(svg, edits) == "<g><c/><b/><b/></g>"


# ------------------------------------------------------------------ 流程
def _model(monkeypatch, *answers):
    asked = []

    def fake(system, user, validate, selection, **kw):
        asked.append({"system": system, "user": user, **kw})
        a = answers[len(asked) - 1]
        if isinstance(a, Exception):
            raise a
        return validate(a)

    monkeypatch.setattr(cp, "_structured", fake)
    return asked


def test_a_whole_figure_takes_one_call(monkeypatch):
    asked = _model(monkeypatch, {"ops": [_op(PUMP)], "unhandled": []})
    out = cp.ask_vector_edits("画一张泵的示意图", CANVAS)
    assert out["drawing"]["svg"] == PUMP and len(asked) == 1
    assert "<whole_figure>" in asked[0]["user"] and "viewBox='0 0 180 120'" in asked[0]["user"]


def test_asking_from_the_draw_entry_leaves_no_doubt(monkeypatch):
    asked = _model(monkeypatch, {"ops": [_op(PUMP)]}, {"ops": [_op(PUMP)]})
    cp.ask_vector_edits("泵", CANVAS, draw=True)
    cp.ask_vector_edits("泵", CANVAS)
    assert [svgdraw.SURE in a["user"] for a in asked] == [True, False]


def test_early_access_is_one_switch(monkeypatch):
    monkeypatch.undo()  # 本文件的 autouse 放行了授权，这里要看真判据
    from tavotto.engine import drawhost

    monkeypatch.setattr(drawhost.engine_license, "has", lambda key: False)
    assert (drawhost.access(), drawhost.licensed()) == ("early_access", False)
    monkeypatch.setattr(drawhost, "EARLY_ACCESS", False)
    assert (drawhost.access(), drawhost.licensed()) == ("open", True)


def test_svg_given_at_the_top_level_is_taken_too(monkeypatch):
    _model(monkeypatch, {"svg": PUMP})
    assert cp.ask_vector_edits("画一张泵的示意图", CANVAS)["ops"] == [_op(PUMP)]


def test_broken_markup_is_mended_not_redrawn(monkeypatch):
    broken = PUMP.replace("</text>", "</txt>")
    asked = _model(
        monkeypatch,
        {"ops": [_op(broken)], "unhandled": []},
        {"edits": [{"old": "Pump</txt>", "new": "Pump</text>"}]},
    )
    out = cp.ask_vector_edits("画一张泵的示意图", CANVAS)
    assert out["ops"] == [_op(PUMP)] and len(asked) == 2
    assert "mismatched tag" in asked[1]["user"]


def test_an_unfinished_answer_is_asked_again_shorter(monkeypatch):
    asked = _model(
        monkeypatch, cp.PlanFailure("change_plan_too_large", "output"), {"ops": [_op(PUMP)]}
    )
    assert cp.ask_vector_edits("画一张泵的示意图", CANVAS)["drawing"]
    assert svgdraw.SHORTER in asked[1]["user"]


@pytest.mark.parametrize("second_ok", [True, False])
def test_a_figure_pieced_together_from_items_is_asked_for_as_svg(monkeypatch, second_ok):
    items = [
        {"kind": "shape", "shape": "ellipse", "name": f"n{i}", "at_mm": [i, 9], "size_mm": [1, 1]}
        for i in range(90)
    ]
    first = {"ops": [{"op": "add", "items": items}], "unhandled": []}
    # 换写法那次断了：回到原来的「写错了再问一次」
    second = {"ops": [_op(PUMP)]} if second_ok else cp.PlanFailure("change_plan_model_failed", "x")
    asked = _model(monkeypatch, first, second, first)
    out = cp.ask_vector_edits("画一张泵的示意图", CANVAS)
    assert svgdraw.AS_SVG in asked[1]["user"]
    assert ("drawing" in out) is second_ok
    assert "只回一条 `draw_svg`" in asked[0]["system"]


def _first():
    return {"ops": [_op(PUMP)], "unhandled": [], "drawing": {"svg": PUMP}}


def test_review_changes_only_the_places_it_names(monkeypatch):
    first = _first()
    asked = _model(monkeypatch, {"seen": ["x"], "edits": [{"old": ">Pump<", "new": ">Pump A<"}]})
    out = cp.revise_drawing(first["drawing"], first, "画泵", CANVAS, images=["png"])
    assert out["drawing"]["svg"] == PUMP.replace(">Pump<", ">Pump A<")
    assert asked[0]["images"] == ["png"]


@pytest.mark.parametrize(
    "edits",
    [
        [],
        [{"old": "</svg>", "new": ""}],  # 改坏了
        [{"old": "x='40' y='46'", "new": "x='178' y='46'"}],  # 字跑出页面：毛病更多
    ],
)
def test_review_keeps_the_first_version_when_it_does_not_help(monkeypatch, edits):
    first = _first()
    _model(monkeypatch, {"edits": edits})
    assert cp.revise_drawing(first["drawing"], first, "画泵", CANVAS) is first


def test_the_prompt_teaches_no_field_and_no_fixed_look():
    text = svgdraw.offer_block(PAGE) + svgdraw.revise_system(PAGE)
    for word in ("细胞", "受体", "药物", "蛋白", "晶体", "电池", "轨道", "粉色", "圆角外框"):
        assert word not in text
    assert "风格由你按题目选" in text


_OLD_DROP = re.compile(rf"<({svgdraw._DROP})\b[^>]*?(?:/>|>.*?</\1\s*>)", re.S)
_PIECES = (
    "<filter",
    "<animate",
    "<animateTransform",
    "</filter>",
    "</animate >",
    "</animateTransform>",
    "<!--",
    "-->",
    ">",
    "/>",
    "/",
    " x='1'",
    "<g>",
    "a",
)


def test_linear_scans_match_the_regexes_they_replaced():
    rng = random.Random(3366)
    for _ in range(3000):
        text = "".join(rng.choice(_PIECES) for _ in range(rng.randrange(14)))
        assert svgdraw._drop_comments(text) == re.sub(r"<!--.*?-->", "", text, flags=re.S), text
        assert svgdraw._drop_elements(text) == _OLD_DROP.sub("", text), text


@pytest.mark.parametrize(
    "repeated", ["<!--", '\tid="a', "<filter>", "<filter ", " width='", '<style a="']
)
def test_unclosed_markup_repeated_many_times_stays_fast(repeated):
    body = repeated * 40_000
    svg = f"<svg viewBox='0 0 10 10' {body}></svg>" if "width" in repeated else None
    svg = svg or f"<svg viewBox='0 0 10 10'>{body}</svg>"
    start = time.process_time()  # CPU 时间：合并组的调度停顿不算进来（L-090）
    svgdraw.tidy(svg, None)
    assert time.process_time() - start < 2.0
