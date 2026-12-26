"""从零画的整张图：「谁作用于谁」逐条对照（`engine/drawlinks.py`，ADR 0223 修订 2026-12-24）。模型一律是假的。"""

from __future__ import annotations

import pytest

from tavotto.engine import changeplan as cp, drawlinks, svgdraw

PAGE = {"w": 180, "h": 120}
CANVAS = {"page": PAGE, "objects": []}
#: 左边一个「热源」、右边一个「冷凝段」，相距 60 mm；名字标签放得远也不算数
THINGS = (
    "<g id='热源'><rect x='20' y='40' width='20' height='20' fill='#fdd' stroke='#a00'/><text x='90' y='110' font-size='3'>Heat source</text></g>"
    "<g id='冷凝段'><circle cx='110' cy='50' r='10' fill='#ddf' stroke='#00a'/></g>"
)


def _arrow(x0, x1, n="1", y=50, head=True):
    s = 1 if x1 > x0 else -1
    tri = f"<path d='M{x1 - 4 * s} {y - 1.7}L{x1} {y}L{x1 - 4 * s} {y + 1.7}Z' fill='#c00'/>"
    line = f"<path d='M{x0} {y}H{x1 - 4 * s}' stroke='#c00' stroke-width='1' fill='none'/>"
    return f"<g id='flow{n}{x0}' data-link='{n}'>{line}{tri if head else ''}</g>"


def _svg(listed, *parts):
    return f"<svg viewBox='0 0 180 120'><desc>{listed}</desc>{THINGS}{''.join(parts)}</svg>"


REGION = "<g id='蒸发段'><path d='M20 12V10H50V12' fill='none' stroke='#000'/><text x='25' y='8' font-size='3'>Evaporator</text></g>"
LABELLED = "<g id='反馈'><circle cx='30' cy='80' r='2' fill='#000'/><text x='34' y='51' font-size='4' font-family='Arial'>User feedback</text></g>"


def _one(listed, *parts):
    (link,) = svgdraw.links(_svg(listed, *parts), PAGE)
    return link["problem"]


ONE = "1 | 热源 -> 冷凝段 | 蒸汽带走热量"


def test_a_relation_drawn_as_written_has_nothing_to_say():
    (link,) = svgdraw.links(_svg(ONE, _arrow(42, 98)), PAGE)
    assert link == {
        "n": 1,
        "from": "热源",
        "to": "冷凝段",
        "what": "蒸汽带走热量",
        "problem": None,
    }


@pytest.mark.parametrize(
    ("listed", "arrow", "want"),
    [
        (ONE, _arrow(98, 42), "画反了"),
        (ONE, _arrow(42, 80), "箭头的尖离「冷凝段」还有 20 mm"),
        (ONE, _arrow(60, 98), "箭头的尾离「热源」还有 20 mm"),
        (ONE, _arrow(42, 98, head=False), "没有箭头头"),
        (ONE, _arrow(42, 98, n="7"), "没有对应的箭头"),
        ("1 | 热源 -> 散热器 | 热", _arrow(42, 98), "没有叫「散热器」的东西"),
        ("1 | 热源 → - | 向外散热", _arrow(15, 5), None),
        ("1 | 热源 → - | 向外散热", _arrow(5, 18), "画反了"),
        ("1 | - → 热源 | 外部加热", _arrow(5, 18), None),
        ("1 | - → 热源 | 外部加热", _arrow(15, 5), "画反了"),
        (ONE, _arrow(42, 68) + _arrow(70, 98), None),  # 一条关系分几段画
        (
            ONE,
            "<g data-link='1'><path d='M42 50H60' stroke='#c00' stroke-width='1' fill='none'/>"
            + _arrow(75, 98)[len("<g id='flow175' data-link='1'>") :],
            None,
        ),  # 中间断开让标签
        (
            "1 | 蒸发段 -> 冷凝段 | 蒸汽",
            REGION + _arrow(98, 42),
            "箭头的尖离「冷凝段」",
        ),  # 只是给一段区域起的名字：在哪说不准，不说画反，只说没指到另一头
        ("1 | 反馈 -> 冷凝段 | 更新", LABELLED + _arrow(60, 98), None),  # 从名字旁边出发
    ],
)
def test_each_relation_is_checked_against_where_things_landed(listed, arrow, want):
    got = _one(listed, arrow)
    assert got is None if want is None else want in got


@pytest.mark.parametrize(
    "head",
    [
        "<path d='M94 48.3L98 50L94 51.7Z' fill='none' stroke='#c00' stroke-width='0.4'/>",
        "<polygon points='94,48.3 98,50 94,51.7' fill='none' stroke='#c00' stroke-width='0.4'/>",
        "<path d='M94 48.3L98 50L94 51.7' fill='none' stroke='#c00' stroke-width='0.4'/>",
        "<path d='M94 48.3L98 50M94 51.7L98 50' fill='none' stroke='#c00' stroke-width='0.4'/>",
    ],
)
def test_a_head_the_program_does_not_recognise_is_not_called_missing(head):
    line = "<path d='M42 50H94' stroke='#c00' stroke-width='1' fill='none'/>"
    assert _one(ONE, f"<g data-link='1'>{line}{head}</g>") is None


def test_transforms_reused_parts_and_loose_lists_are_read():
    svg = (
        "<svg viewBox='0 0 360 240'><desc>\n关系：\n 2｜Li_ion => Anode | in; 坏的一行\n2 | 重复 -> 忽略 | x</desc>"
        "<defs><g id='Li_ion'><circle r='4' fill='#fa0'/><circle r='2' fill='#fff'/></g></defs>"
        "<g transform='translate(20 40)'><use href='#Li_ion' x='10' y='10'/>"
        "<rect id='Anode' x='100' y='0' width='20' height='20' fill='#888'/>"
        "<g data-link='2'><path d='M16 10H92' stroke='#000' stroke-width='1' fill='none'/><path d='M92 8.3L96 10L92 11.7Z' fill='#000'/></g></g></svg>"
    )
    (link,) = svgdraw.links(svg, PAGE)
    assert (link["n"], link["from"], link["to"], link["problem"]) == (2, "Li_ion", "Anode", None)


@pytest.mark.parametrize("svg", ["not svg", "<svg><g></svg>", _svg(""), _svg("只是一句说明")])
def test_no_list_means_nothing_to_check(svg):
    assert svgdraw.links(svg, PAGE) == []


def test_the_list_and_marks_do_not_reach_the_canvas():
    plain = f"<svg viewBox='0 0 180 120'>{THINGS}{_arrow(42, 98).replace(chr(32) + 'data-link=' + chr(39) + '1' + chr(39), '')}</svg>"
    assert svgdraw.to_objects(_svg(ONE, _arrow(42, 98)), PAGE) == svgdraw.to_objects(plain, PAGE)


def _review(monkeypatch, svg, edits):
    asked = []

    def fake(system, user, validate, *_a, **_kw):
        asked.append({"system": system, "user": user})
        return validate({"seen": [], "links": [{"n": 1, "ok": False, "why": "x"}], "edits": edits})

    monkeypatch.setattr(cp, "_structured", fake)
    monkeypatch.setattr(cp.drawhost, "licensed", lambda: True)
    first = {"ops": [{"op": "draw_svg", "svg": svg}], "unhandled": [], "drawing": {"svg": svg}}
    return first, cp.revise_drawing(first["drawing"], first, "画热管", CANVAS), asked


def test_the_review_answers_every_relation_and_a_fix_is_kept(monkeypatch):
    bad = _svg(ONE, _arrow(98, 42))
    first, out, asked = _review(monkeypatch, bad, [{"old": _arrow(98, 42), "new": _arrow(42, 98)}])
    assert "1. 热源 → 冷凝段：蒸汽带走热量（程序量到：箭头画反了）" in asked[0]["user"]
    assert '"links"' in asked[0]["system"]
    assert out is not first and drawlinks.problems(svgdraw.links(out["drawing"]["svg"], PAGE)) == []


@pytest.mark.parametrize("new", [_arrow(98, 42), ""])
def test_a_revision_that_breaks_a_relation_is_not_taken(monkeypatch, new):
    first, out, _ = _review(monkeypatch, _svg(ONE, _arrow(42, 98)), [{"old": _arrow(42, 98), "new": new}])  # fmt: skip
    assert out is first


def test_the_review_is_told_to_look_even_when_nothing_was_measured(monkeypatch):
    _first, _out, asked = _review(monkeypatch, _svg(ONE, _arrow(42, 98)), [])
    assert "程序没有量出毛病" in asked[0]["user"] and "方向要自己看" in asked[0]["user"]


@pytest.mark.parametrize(
    ("desc", "body", "issue"),
    [
        ("1 | 热源 -> 冷凝段 | 走", _arrow(42, 98), None),
        ("1 | 冷凝段 -> 热源 | 走", _arrow(42, 98), "reversed"),
        ("1 | 热源 -> 散热器 | 走", _arrow(42, 98), "missing"),
        ("1 | 热源 -> 冷凝段 | 走", "", "missing"),
        ("1 | 热源 -> 冷凝段 | 走", _arrow(42, 60), "far"),
        ("1 | 热源 -> 冷凝段 | 走", _arrow(42, 98, head=False), "headless"),
    ],
)
def test_the_card_gets_a_code_and_where_the_arrow_is(desc, body, issue):
    """界面按码翻译：`drawlinks._judge` 的每种说法都要对得上一个码。"""
    (k,) = svgdraw.shown_links(_svg(desc, body), PAGE)
    assert k["issue"] == issue
    assert bool(k["boxes"]) == bool(body)


@pytest.mark.parametrize(
    ("relation", "direction", "uncertain"),
    [
        ("Bath -> Pore", (34, 44), False),
        ("Pore -> Bath", (34, 44), True),
        ("Bath -> Pore", (44, 34), True),
        ("Pore -> Bath", (44, 34), False),
        # 两个端点都紧贴孔口时没有足够的相反证据。
        ("Bath -> Pore", (46, 52), False),
    ],
)
def test_submerged_target_has_a_separate_direction_review(relation, direction, uncertain):
    # 溶液横跨孔口，两个箭头端点都在溶液框里。只有孔口一侧能判断，不能断言一定反了。
    bath = "<g id='Bath'><rect x='10' y='40' width='80' height='18' fill='#cde'/></g>"
    pore = "<g id='Pore'><rect x='45' y='48' width='10' height='18' fill='#58a'/></g>"
    svg = _svg(f"1 | {relation} | at the interface", bath, pore, _arrow(*direction))
    (check,) = svgdraw.links(svg, PAGE)
    (visible,) = svgdraw.shown_links(svg, PAGE)
    if uncertain:
        assert "重叠" in check["problem"] and "反了" not in check["problem"]
        assert visible["issue"] == "overlap" and visible["boxes"]
    else:
        assert not check["problem"] and not visible["issue"]


def test_separate_shapes_in_one_group_do_not_make_an_overlapping_body():
    batch = (
        "<g id='Batch'><rect x='22' y='48' width='15' height='5'/>"
        "<rect x='40' y='48' width='5' height='5'/></g>"
    )
    pore = "<g id='Pore'><rect x='45' y='48' width='10' height='18' fill='#58a'/></g>"
    assert _one("1 | Pore -> Batch | boundary", batch, pore, _arrow(34, 44)) is None
