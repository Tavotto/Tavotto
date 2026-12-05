"""示意图框的自动归框：没写 `frame` 的免费条目，锚点全落在框里就归入框（同批传递闭包 / 跨批按画布上的框组）。

只在 `item` 锚点全部落在框、框内条目上时才归；有一个落在别处（子图 / 图内元素 / 数据点 / 框外对象）就保持原样。
"""

from __future__ import annotations

import copy

import pytest

from tavotto.engine import license as engine_license, mechanism, vectoredit as ve
from test_mechanism import (  # noqa: F401
    FRAME,
    _add,
    _anc,
    _canvas,
    _mech_batch,
    _plan,
    _real_ask,
)


@pytest.fixture
def licensed(monkeypatch):
    monkeypatch.setattr(engine_license, "has", lambda feature: feature == mechanism.FEATURE)


@pytest.fixture
def lic(monkeypatch):
    monkeypatch.setattr(engine_license, "has", lambda feature: True)


PANEL_NW = {"anchor": {"panel": {"id": "P1", "point": "nw"}}, "offset_mm": [1, 1]}


def _shape(name, at, **kw):
    return {
        "kind": "shape",
        "name": name,
        "shape": "rect",
        "size_mm": [8, 4],
        "attach": "nw",
        "at": at,
        **kw,
    }


def _text(name, at, text="X", **kw):
    return {"kind": "text", "name": name, "text": text, "attach": "nw", "at": at, **kw}


def _arrow(name, a, b, **kw):
    return {"kind": "arrow", "name": name, "from": a, "to": b, **kw}


def _by_text(res, text):
    return next(o for o in res["objects"] if o.get("text") == text)


def _new_arrow(res):
    ids = {c["id"] for c in res["changed"]}
    return next(o for o in res["objects"] if o.get("type") == "arrow" and o["id"] in ids)


def _group_of(o):
    return o.get("groupId")


def _frame_obj(res):
    return next(o for o in res["objects"] if o.get("frameBox"))


def _echo_has(res, n, title="EGF 信号"):
    return f"{n} 个条目按锚点归入示意图框「{title}」" in res["echo"]


# ---------------------------------------------------------------- 同批
def test_same_batch_chain_joins_the_frame_transitively(licensed):
    items = [
        FRAME,
        _shape("s1", _anc("egf", "nw", (4, 4))),
        _text("t1", _anc("s1", "e", (14, 0)), "T1", attach="w"),
        _arrow("a1", _anc("s1", "e"), _anc("t1", "w", (-1.5, 0))),
    ]
    res = _plan(*items)
    assert res["ok"], res
    gid = _group_of(_frame_obj(res))
    for o in res["objects"]:
        if o.get("id") in {c["id"] for c in res["changed"]} and not o.get("frameBox"):
            assert _group_of(o) == gid, o
            assert isinstance(o.get("name"), str) and o["name"].strip(), o
    assert _echo_has(res, 3), res["echo"]


def test_one_anchor_elsewhere_keeps_the_item_out(licensed):
    items = [
        FRAME,
        _shape("s1", _anc("egf", "nw", (4, 4))),
        _text("t_out", PANEL_NW, "OUT"),
        _arrow("a_mixed", _anc("s1", "e"), {"anchor": {"panel": {"id": "P1", "point": "ne"}}}),
        _text("t_after_out", _anc("t_out", "s"), "AFTER"),
    ]
    res = _plan(*items)
    assert res["ok"], res
    gid = _group_of(_frame_obj(res))
    assert _group_of(_by_text(res, "OUT")) != gid
    assert _by_text(res, "OUT").get("groupId") is None
    assert _by_text(res, "AFTER").get("groupId") is None  # 锚在框外的本批条目上：不归
    arrows = [_new_arrow(res)]
    assert arrows and all(a.get("groupId") is None for a in arrows)
    assert _echo_has(res, 1), res["echo"]  # 只有 s1


def test_arrow_with_one_end_in_and_one_end_out_is_not_joined(licensed):
    items = [
        FRAME,
        _shape("s1", _anc("egf", "nw", (4, 4))),
        _text("t_out", PANEL_NW, "OUT"),
        _arrow("a1", _anc("s1", "e"), _anc("t_out", "w", (-1.5, 0))),
    ]
    res = _plan(*items)
    assert res["ok"], res
    arrow = _new_arrow(res)
    assert arrow.get("groupId") is None


def test_explicit_frame_is_unchanged_and_missing_frame_still_refused(licensed):
    explicit = _text("t1", _anc("egf", "nw", (2, 2)), "T1", frame="egf")
    res = _plan(FRAME, explicit)
    assert res["ok"], res
    t = _by_text(res, "T1")
    assert [t["groupNames"][g] for g in [t["groupId"]]] == ["示意图 · EGF 信号"]
    bad = _plan(FRAME, _text("t2", _anc("egf", "nw"), frame="nope"))
    assert bad["ok"] is False and bad["errors"][0]["code"] == "bad_item"


def test_an_explicit_frame_item_without_anchors_does_not_pull_in_others(licensed):
    # 没有任何位置锚点的条目（绝对位置 / 无锚）不归框
    res = _plan(FRAME, _text("t1", {"anchor": {"panel": {"id": "P1", "point": "ne"}}}, "FREE"))
    assert res["ok"], res
    assert _by_text(res, "FREE").get("groupId") is None
    assert not any("按锚点归入" in line for line in res["echo"])


def test_box_fit_on_members_joins_but_fit_on_outside_does_not(licensed):
    items = [
        FRAME,
        _shape("s1", _anc("egf", "nw", (4, 4))),
        {"kind": "box", "name": "bx_in", "fit": [{"item": {"name": "s1"}}]},
        {
            "kind": "box",
            "name": "bx_out",
            "fit": [{"item": {"name": "s1"}}, {"panel": {"id": "P1"}}],
        },
    ]
    res = _plan(*items)
    assert res["ok"], res
    gid = _group_of(_frame_obj(res))
    boxes = [
        o
        for o in res["objects"]
        if o.get("type") == "shape" and not o.get("frameBox") and o.get("shape") == "rect"
    ]
    inside = [b for b in boxes if _group_of(b) == gid]
    assert len(inside) == 2  # s1 + bx_in
    assert any(b.get("groupId") is None for b in boxes)  # bx_out


def test_glyph_with_explicit_frame_counts_as_a_member(lic):
    items = _mech_batch(
        [
            _text("t_r", _anc("r1", "n", (0, -3)), "RTK", attach="s"),
            _text("t_m", _anc("mem", "e", (2, 0)), "MEM", attach="w"),
        ]
    )
    res = ve.propose_memory(
        _canvas(), [_add(*items)], context={"mechanism_ask": _real_ask(), "locale": "zh"}
    )
    assert res["ok"], res
    gid = _group_of(_frame_obj(res))
    assert _group_of(_by_text(res, "RTK")) == gid
    assert _group_of(_by_text(res, "MEM")) == gid
    assert _by_text(res, "RTK")["name"].strip()
    assert any("2 个条目按锚点归入" in line for line in res["echo"])


def test_prepare_marks_inferred_members(licensed):
    prep = mechanism.prepare(
        [FRAME, _shape("s1", _anc("egf", "nw")), _text("t_out", PANEL_NW)], locale="zh"
    )
    assert set(prep.free_groups) == {"s1"}
    assert prep.auto_members == ["s1"]


# ---------------------------------------------------------------- 跨批
def _with_frame(licensed_items=None):
    first = _plan(FRAME, _shape("s1", _anc("egf", "nw", (4, 4)), frame="egf"))
    assert first["ok"], first
    canvas = _canvas()
    canvas["objects"] = copy.deepcopy(first["objects"])
    return canvas, first


def _second(canvas, *items, **kw):
    return ve.propose_memory(canvas, [_add(*items)], **kw)


def test_cross_batch_items_anchored_in_a_canvas_frame_join_its_group(licensed):
    canvas, first = _with_frame()
    s1 = next(
        o
        for o in first["objects"]
        if o.get("shape") == "rect" and not o.get("frameBox") and o.get("groupId")
    )
    frame = _frame_obj(first)
    res = _second(
        canvas,
        _text("t2", _anc(s1["name"], "e", (14, 0)), "T2", attach="w"),
        _arrow("a2", _anc(s1["name"], "e"), _anc("t2", "w", (-1.5, 0))),
    )
    assert res["ok"], res
    t2 = _by_text(res, "T2")
    assert t2["groupId"] == frame["groupId"]
    assert t2["groupNames"] == frame["groupNames"] or set(t2["groupNames"].values()) == set(
        frame["groupNames"].values()
    )
    assert t2["name"].strip()
    arrow = _new_arrow(res)
    assert arrow["groupId"] == frame["groupId"] and arrow["name"].strip()
    assert any("2 个条目按锚点归入示意图框「EGF 信号」" in line for line in res["echo"]), res[
        "echo"
    ]


def test_cross_batch_one_anchor_outside_the_frame_keeps_it_out(licensed):
    canvas, first = _with_frame()
    s1 = next(
        o
        for o in first["objects"]
        if o.get("shape") == "rect" and not o.get("frameBox") and o.get("groupId")
    )
    res = _second(canvas, _arrow("a2", _anc(s1["name"], "e"), PANEL_NW))
    assert res["ok"], res
    arrow = _new_arrow(res)
    assert arrow.get("groupId") is None
    assert not any("按锚点归入" in line for line in res["echo"])


def test_cross_batch_anchors_in_two_different_frames_do_not_join(licensed):
    canvas, first = _with_frame()
    other = ve.propose_memory(
        canvas,
        [
            _add(
                {**FRAME, "name": "other", "title": "其他", "at_mm": [70, 50], "size_mm": [40, 25]},
                _shape("o1", _anc("other", "nw", (3, 3))),
            )
        ],
    )
    assert other["ok"], other
    canvas["objects"] = copy.deepcopy(other["objects"])
    shapes = [
        o
        for o in canvas["objects"]
        if o.get("shape") == "rect" and not o.get("frameBox") and o.get("groupId")
    ]
    assert len(shapes) == 2
    res = _second(canvas, _arrow("a2", _anc(shapes[0]["name"], "e"), _anc(shapes[1]["name"], "w")))
    assert res["ok"], res
    arrow = _new_arrow(res)
    assert arrow.get("groupId") is None


def test_cross_batch_label_bounds_follow_the_canvas_frame(licensed):
    canvas, first = _with_frame()
    frame = _frame_obj(first)
    s1 = next(
        o
        for o in first["objects"]
        if o.get("shape") == "rect" and not o.get("frameBox") and o.get("groupId")
    )
    res = _second(canvas, _text("t2", _anc(s1["name"], "s", (0, 2)), "T2", place="auto"))
    assert res["ok"], res
    t2 = _by_text(res, "T2")
    assert t2["groupId"] == frame["groupId"]
    assert (
        frame["x"] - 0.01 <= t2["x"] and t2["x"] + t2.get("w", 0) <= frame["x"] + frame["w"] + 0.01
    )
    assert (
        frame["y"] - 0.01 <= t2["y"] and t2["y"] + t2.get("h", 0) <= frame["y"] + frame["h"] + 0.01
    )


@pytest.mark.parametrize("n", [0])
def test_no_frame_no_anchors_is_zero_overhead(licensed, n):
    res = _second(_canvas(), _text("t", PANEL_NW, "PLAIN"))
    assert res["ok"], res
    assert _by_text(res, "PLAIN").get("groupId") is None
    assert not any("按锚点归入" in line for line in res["echo"])


def test_auto_members_take_the_frame_level_tokens_in_both_modes(licensed):
    over = {"values": {"roles.accent.fill": "#112233"}}
    frame = {**FRAME, "tokens": over}
    s1 = _shape("s1", _anc("egf", "nw", (4, 4)), role="accent")
    first = _plan(frame, s1)  # 同批归框：框级变量照样套到没写 frame 的条目上
    assert first["ok"], first
    new = next(
        o
        for o in first["objects"]
        if o["id"] in {c["id"] for c in first["changed"]}
        and o.get("shape") == "rect"
        and not o.get("frameBox")
    )
    assert new["fill"].lower() == "#112233" and new.get("groupId")
    canvas = _canvas()
    canvas["objects"] = copy.deepcopy(first["objects"])
    res = _second(
        canvas, _shape("s2", _anc(new["name"], "e", (6, 0)), role="accent")
    )  # 跨批归框：按画布上那个框的覆盖
    assert res["ok"], res
    ids = {c["id"] for c in res["changed"]}
    s2 = next(o for o in res["objects"] if o["id"] in ids)
    assert s2["fill"].lower() == "#112233" and s2["groupId"] == new["groupId"]


def test_frame_null_opts_out_of_auto_membership_and_is_not_a_stray_frame(licensed):
    out = _text("t_note", _anc("egf", "e", (3, 0)), "NOTE", attach="w", frame=None)
    res = _plan(FRAME, _shape("s1", _anc("egf", "nw", (4, 4))), out)
    assert res["ok"], res
    assert _by_text(res, "NOTE").get("groupId") is None
    assert _echo_has(res, 1), res["echo"]  # 只有 s1
    # 没有框的批里，`frame: null` 不算点名了不存在的框
    bare = _second(_canvas(), _text("t_plain", PANEL_NW, "PLAIN", frame=None))
    assert bare["ok"], bare


def test_geometry_text_anchored_on_the_frame_but_landing_outside_is_not_joined(licensed):
    # 框 (5,5)-(65,45)：锚在 s 边（y=45）再向下 5 mm = 落在框外
    below = _text("t_below", _anc("egf", "s", (0, 5)), "BELOW", attach="n")
    inside = _text("t_in", _anc("egf", "s", (0, -3)), "INSIDE", attach="s")
    res = _plan(FRAME, below, inside)
    assert res["ok"], res
    assert _by_text(res, "BELOW").get("groupId") is None
    assert _by_text(res, "INSIDE").get("groupId") == _frame_obj(res)["groupId"]
    assert _echo_has(res, 1), res["echo"]


def test_geometry_arrow_with_one_end_landing_outside_is_not_joined(licensed):
    arrow = _arrow("a1", _anc("egf", "nw", (4, 4)), _anc("egf", "e", (6, 0)))
    res = _plan(FRAME, arrow)
    assert res["ok"], res
    assert _new_arrow(res).get("groupId") is None
    both = _arrow("a2", _anc("egf", "nw", (4, 4)), _anc("egf", "e", (-6, 0)))
    res = _plan(FRAME, both)
    assert res["ok"], res
    assert _new_arrow(res).get("groupId") == _frame_obj(res)["groupId"]


def test_geometry_tolerance_is_half_a_millimetre(licensed):
    edge = _text("t_edge", _anc("egf", "e", (0.4, 0)), "EDGE", attach="w")
    res = _plan(FRAME, edge)
    assert res["ok"], res
    assert _by_text(res, "EDGE").get("groupId") == _frame_obj(res)["groupId"]


def test_geometry_cross_batch_landing_outside_the_canvas_frame_is_not_joined(licensed):
    canvas, first = _with_frame()
    s1 = next(
        o
        for o in first["objects"]
        if o.get("shape") == "rect" and not o.get("frameBox") and o.get("groupId")
    )
    far = _text("t_far", _anc(s1["name"], "e", (60, 0)), "FAR", attach="w")  # 框右缘约 x=65
    near = _text("t_near", _anc(s1["name"], "e", (10, 0)), "NEAR", attach="w")
    res = _second(canvas, far, near)
    assert res["ok"], res
    assert _by_text(res, "FAR").get("groupId") is None
    assert _by_text(res, "NEAR").get("groupId") == _frame_obj(first)["groupId"]


def test_cross_batch_items_joining_two_different_canvas_frames_pass_the_checks(licensed):
    canvas, _first = _with_frame()
    other = ve.propose_memory(
        canvas,
        [
            _add(
                {**FRAME, "name": "other", "title": "其他", "at_mm": [70, 50], "size_mm": [40, 25]},
                _shape("o1", _anc("other", "nw", (3, 3)), frame="other"),
            )
        ],
    )
    assert other["ok"], other
    canvas["objects"] = copy.deepcopy(other["objects"])
    shapes = [
        o
        for o in canvas["objects"]
        if o.get("shape") == "rect" and not o.get("frameBox") and o.get("groupId")
    ]
    assert len(shapes) == 2
    a, b = shapes
    res = _second(
        canvas,
        _text("t_a", _anc(a["name"], "e", (6, 0)), "TA", attach="w"),
        _text("t_b", _anc(b["name"], "s", (0, 1)), "TB", attach="n"),
    )
    assert res["ok"], res
    assert _by_text(res, "TA")["groupId"] == a["groupId"]
    assert _by_text(res, "TB")["groupId"] == b["groupId"]


def test_free_item_with_explicit_frame_is_a_member_for_transitive_joining(licensed):
    explicit = _shape("s1", _anc("egf", "nw", (4, 4)), frame="egf")
    after = _text("t1", _anc("s1", "e", (4, 0)), "AFTER", attach="w")
    res = _plan(FRAME, explicit, after)
    assert res["ok"], res
    assert _by_text(res, "AFTER").get("groupId") == _frame_obj(res)["groupId"]
    assert _echo_has(res, 1), res["echo"]


def test_cross_batch_label_anchored_on_the_whole_frame_group_is_not_joined(licensed):
    canvas, first = _with_frame()
    frame = _frame_obj(first)
    group = next(iter(frame["groupNames"].values()))
    res = _second(canvas, _text("t_g", _anc(group, "ne"), "GROUP"))
    assert res["ok"], res.get("errors") or res.get("failed")
    assert _by_text(res, "GROUP").get("groupId") is None
