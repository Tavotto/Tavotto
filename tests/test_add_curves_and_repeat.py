"""`add` 的自由曲线（`curve`）、弯连线（`route: curve`）与批量重复（`repeat`）：从 `propose_memory`（助手与插件共用的入口）走一遍。"""

from __future__ import annotations

import copy
import math

import pytest

from tavotto.engine import (
    labelavoid,
    pathquality,
    scenecurves,
    vectorcheck,
    vectoredit as ve,
    vectorgeom,
)

WAVE = [[0, 4], [15, 0], [30, 4], [45, 8], [60, 4]]
BLOB = [[0, 10], [8, 1], [22, 0], [36, 3], [41, 13], [35, 25], [20, 29], [6, 24]]


def _at(name, point="center", offset=None):
    pos = {"anchor": {"item": {"name": name, "point": point}}}
    return {**pos, **({"offset_mm": list(offset)} if offset else {})}


def _panel_at(offset):
    return {"anchor": {"panel": {"id": "P1", "point": "nw"}}, "offset_mm": list(offset)}


FRAME = {"kind": "frame", "name": "f", "title": "示意", "at_mm": [5, 5], "size_mm": [110, 85]}
MEM = {"kind": "curve", "name": "mem", "points": WAVE, "at": _at("f", "n", (0, 20))}
DOT = {"kind": "shape", "name": "dot", "shape": "ellipse", "size_mm": [2, 2]}


def _canvas(objects=()):
    panel = {"id": "p_1", "type": "panel", "fileId": "a.pdf", "fileKind": "pdf", "name": "a"}
    panel |= {"x": 0, "y": 0, "w": 120, "h": 95, "nativeW": 120, "nativeH": 95, "overrides": []}
    return {"id": "c", "page": {"w": 120, "h": 95}, "objects": [panel, *objects]}


def _try(canvas, *ops):
    return ve.propose_memory(copy.deepcopy(canvas), list(ops), context={"locale": "zh"})


def _run(canvas, *ops):
    r = _try(canvas, *ops)
    assert r["ok"], r.get("errors") or r.get("failed")
    by = {o["id"]: o for o in canvas["objects"]} | {o["id"]: o for o in r["objects"]}
    return r, {**canvas, "objects": list(by.values())}


def _add(*items):
    return {"op": "add", "items": copy.deepcopy(list(items))}


def _named(canvas, word):
    return [o for o in canvas["objects"] if word in str(o.get("name") or "")]


def _center(o):
    return (o["x"] + o["w"] / 2, o["y"] + o["h"] / 2)


# ------------------------------------------------------------------ 自由曲线
def test_open_curve_is_one_smooth_native_path_through_the_points():
    _r, c = _run(_canvas(), _add({**MEM, "at": _panel_at((60, 30)), "role": "membrane"}))
    (o,) = [x for x in c["objects"] if x["type"] == "path"]
    assert o["fill"] is None and not o["subpaths"][0]["closed"]
    assert set(o["styleRefs"]) == {"color", "strokePt"}  # 不闭合的只有线，没有填充
    assert _center(o) == pytest.approx((60, 30), abs=1e-3)
    assert pathquality.check_path(o)["verdict"] == "clean"
    pts = [n["p"] for n in vectorgeom.path_to_mm(o)[0]["nodes"]]
    for x, y in WAVE:  # 每个给出的点都在曲线的锚点里
        assert min(math.hypot(p[0] - 30 - x, p[1] - 26 - y) for p in pts) < 0.3


def test_points_on_a_circle_give_a_native_ellipse_and_square_corners_a_rect():
    circle = [[0, 5], [5, 0], [10, 5], [5, 10]]
    _r, c = _run(
        _canvas(),
        _add(
            {
                "kind": "curve",
                "name": "a",
                "points": circle,
                "closed": True,
                "fill": "#AABBCC",
                "at": _panel_at((20, 20)),
            },
            {
                "kind": "curve",
                "name": "b",
                "points": [[0, 0], [9, 0], [9, 6], [0, 6]],
                "smooth": False,
                "closed": True,
                "at": _panel_at((50, 20)),
            },
        ),
    )
    assert [o.get("shape") for o in c["objects"][1:]] == ["ellipse", "rect"]


def test_corner_points_stay_sharp_and_size_mm_scales():
    pts = [[0, 0], [5, 8, "corner"], [10, 0], [5, 2]]
    item = {"kind": "curve", "name": "a", "points": pts, "closed": True, "size_mm": [30, 12]}
    _r, c = _run(_canvas(), _add({**item, "fill": "#AABBCC", "at": _panel_at((40, 40))}))
    o = c["objects"][-1]
    assert (o["w"], o["h"]) == (30, 12)
    assert [n.get("smooth", False) for n in o["subpaths"][0]["nodes"]].count(False) == 1


def test_a_curve_drawn_back_to_its_start_is_closed_and_fill_implies_closed():
    ring = [*BLOB, BLOB[0]]
    _r, c = _run(
        _canvas(),
        _add(
            {"kind": "curve", "name": "a", "points": ring, "at": _panel_at((30, 30))},
            {
                "kind": "curve",
                "name": "b",
                "points": BLOB,
                "fill": "#AABBCC",
                "at": _panel_at((80, 30)),
            },
        ),
    )
    assert all(o["subpaths"][0]["closed"] for o in c["objects"][1:])


def test_dense_tracing_is_thinned_instead_of_rejected():
    """点给得很密（描摹轮廓）：自动抽稀到好改的锚点数，放在示意图框里也过可编辑性核对。"""
    pts = [[20 * math.cos(t / 60 * math.tau), 12 * math.sin(t / 60 * math.tau)] for t in range(60)]
    item = {"kind": "curve", "name": "cell", "points": pts, "closed": True, "at": _at("f")}
    _r, c = _run(_canvas(), _add(FRAME, item))
    (o,) = _named(c, "cell")
    if o["type"] == "path":
        assert len(o["subpaths"][0]["nodes"]) <= 16
    assert (o["w"], o["h"]) == pytest.approx((40, 24), abs=0.6)


def test_long_waves_keep_an_anchor_at_every_peak():
    wave = [[4 * k, 0 if k % 2 else 5] for k in range(20)]
    _r, c = _run(_canvas(), _add(FRAME, {**MEM, "points": wave, "at": _at("f")}))
    (o,) = _named(c, "mem")
    assert len(o["subpaths"][0]["nodes"]) >= 18


def test_curved_connector_ends_on_its_anchors_and_bends_left_of_travel():
    a = {**DOT, "name": "a", "at": _panel_at((20, 50))}
    b = {**DOT, "name": "b", "at": _panel_at((60, 50))}
    link = {"kind": "connector", "name": "l", "route": "curve", "bend": 0.25}
    link |= {"from": _at("a", "e", (1, 0)), "to": _at("b", "w", (-1, 0))}
    _r, c = _run(_canvas(), _add(a, b, link))
    o = c["objects"][-1]
    nodes = vectorgeom.path_to_mm(o)[0]["nodes"]
    assert nodes[0]["p"] == pytest.approx((22, 50), abs=1e-3)
    assert nodes[-1]["p"] == pytest.approx((58, 50), abs=1e-3)
    assert o["h"] == pytest.approx(9, abs=0.05) and o["y"] < 50 and o["headEnd"] == "triangle"
    # 挪一头：弯线跟着走，还是一条平顺的弯线
    bid = c["objects"][-2]["id"]
    _r, c2 = _run(c, {"op": "move", "id": bid, "by_mm": [10, 20]})
    after = vectorgeom.path_to_mm(next(x for x in c2["objects"] if x["id"] == o["id"]))[0]["nodes"]
    assert after[-1]["p"] == pytest.approx((68, 70), abs=1e-3)
    assert after[0]["p"] == pytest.approx((22, 50), abs=1e-3)


# ------------------------------------------------------------------ 批量重复
def test_grid_is_many_objects_one_group_one_item():
    rep = {"cols": 30, "rows": 10, "gap_mm": 1, "stagger": True}
    r, c = _run(_canvas(), _add(FRAME, {**DOT, "at": _at("f"), "repeat": rep, "role": "accent"}))
    dots = _named(c, "dot")
    assert len(dots) == 300 and len({o["name"] for o in dots}) == 300
    assert len({o["groupId"] for o in dots}) == 1 and len(dots[0]["groupPath"]) == 2
    assert all(o["styleRefs"]["fill"]["ref"] == "roles.accent.fill" for o in dots)
    x0, x1 = min(o["x"] for o in dots), max(o["x"] + 2 for o in dots)
    y0, y1 = min(o["y"] for o in dots), max(o["y"] + 2 for o in dots)
    assert ((x0 + x1) / 2, (y0 + y1) / 2) == pytest.approx((60, 47.5), abs=1e-3)  # 整片居中
    assert (x1 - x0, y1 - y0) == pytest.approx((30 * 3 - 1 + 1.5, 29), abs=1e-3)
    assert sum("× 300" in line for line in r["echo"]) == 1  # 复述只说一条


def test_same_request_gives_the_same_objects():
    rep = {"cols": 6, "rows": 4, "jitter_mm": 0.4}
    op = _add({**DOT, "at": _panel_at((50, 50)), "repeat": rep})
    pick = lambda r: [(o["id"], o["x"], o["y"]) for o in r["objects"]]  # noqa: E731
    assert pick(_try(_canvas(), op)) == pick(_try(_canvas(), op))


def test_along_a_curve_sits_at_the_given_distance_and_turns_with_it():
    rep = {"along": "mem", "count": 25, "side_mm": 3, "turn": True}
    tick = {"kind": "shape", "name": "tick", "shape": "rect", "size_mm": [1, 2], "repeat": rep}
    _r, c = _run(_canvas(), _add(FRAME, MEM, tick))
    (mem,), ticks = _named(c, "mem"), _named(c, "tick")
    line = scenecurves.flatten(vectorgeom.world_subpaths(mem)[0])
    assert len(ticks) == 25
    for o in ticks:
        x, y = _center(o)
        assert min(math.hypot(x - p[0], y - p[1]) for p in line) == pytest.approx(3, abs=0.1)
        near = min(line, key=lambda p: math.hypot(x - p[0], y - p[1]))
        assert y < near[1]  # 从左到右画的线，正数在上面
    turns = [o.get("rotationDeg", 0) for o in ticks]
    assert min(turns) < -5 and max(turns) > 5


@pytest.mark.parametrize("points", [BLOB, BLOB[::-1]])
def test_along_a_closed_curve_positive_side_is_outside(points):
    ring = {"kind": "curve", "name": "ring", "points": points, "closed": True, "at": _at("f")}
    _r, c = _run(
        _canvas(),
        _add(FRAME, ring, {**DOT, "repeat": {"along": "ring", "count": 20, "side_mm": 2}}),
    )
    line = scenecurves.flatten(vectorgeom.world_subpaths(_named(c, "ring")[0])[0])
    dots = _named(c, "dot")
    assert len(dots) == 20 and not any(labelavoid._inside_ring(_center(o), line) for o in dots)


def test_along_a_line_the_user_already_drew():
    _r, c = _run(_canvas(), _add(FRAME, MEM))
    (mem,) = _named(c, "mem")
    r, c2 = _run(c, _add({**DOT, "repeat": {"along": mem["name"], "gap_mm": 1}}))
    dots = _named(c2, "dot")
    assert len(dots) > 10
    # 跟着那条线归进同一个示意图框，自己又是框下面的一组；方案记下它依赖那条线
    assert all(o["groupPath"][0] == mem["groupId"] and len(o["groupPath"]) == 2 for o in dots)
    assert all(mem["id"] in ch["depends_on"] for ch in r["changes"])
    _r, c3 = _run(c2, {"op": "move", "id": mem["id"], "by_mm": [0, 9]})
    for a, b in zip(dots, _named(c3, "dot"), strict=True):
        assert b["y"] - a["y"] == pytest.approx(9, abs=1e-3)


def test_arrow_and_label_can_point_at_the_whole_batch_or_one_member():
    rep = {"cols": 5, "rows": 1, "gap_mm": 2}
    items = [
        FRAME,
        {**DOT, "at": _at("f"), "repeat": rep},
        {
            "kind": "arrow",
            "name": "all",
            "from": _at("dot", "n", (0, -12)),
            "to": _at("dot", "n", (0, -1)),
        },
        {
            "kind": "arrow",
            "name": "one",
            "from": _at("dot 5", "s", (0, 12)),
            "to": _at("dot 5", "s", (0, 1)),
        },
        {"kind": "text", "name": "t", "text": "颗粒", "at": _at("dot", "e")},
    ]
    _r, c = _run(_canvas(), _add(*items))
    dots, (one,), (label,) = _named(c, "dot"), _named(c, "one"), _named(c, "颗粒")
    assert _center(one)[0] == pytest.approx(_center(dots[4])[0], abs=1e-3)
    assert label["x"] > max(o["x"] + o["w"] for o in dots)
    # 整批挪走：两根箭头和标签都跟着
    _r, c2 = _run(c, {"op": "move", "ids": [o["id"] for o in dots], "by_mm": [0, 8]})
    for word in ("all", "one", "颗粒"):
        a, b = _named(c, word)[0], _named(c2, word)[0]
        assert b["y"] - a["y"] == pytest.approx(8, abs=1e-3), word


def test_repeat_inside_a_named_block_and_outside_any_frame():
    rep = {"cols": 3, "rows": 2}
    blocked = {**DOT, "at": _at("f"), "repeat": rep, "frame": "f", "block": "颗粒区"}
    _r, c = _run(_canvas(), _add(FRAME, blocked))
    assert {len(o["groupPath"]) for o in _named(c, "dot")} == {3}
    _r, c = _run(_canvas(), _add({**DOT, "at": _panel_at((50, 50)), "repeat": rep}))
    new = c["objects"][1:]
    assert len(new) == 6 and len({o["groupId"] for o in new}) == 1


@pytest.mark.parametrize(
    ("item", "says"),
    [
        ({**MEM, "points": [[0, 0]]}, "points"),
        ({**MEM, "points": [[0, 0], [5, "x"], [9, 9]]}, "points"),
        ({**MEM, "closed": False, "fill": "#FFFFFF"}, "closed"),
        ({**DOT, "repeat": {"cols": 3}, "at": None}, "position"),
        ({**DOT, "repeat": {"along": "nope"}, "at": _at("f")}, "repeat"),
        ({**DOT, "repeat": {"cols": 100, "rows": 100}, "at": _at("f")}, "2000"),
        ({**DOT, "repeat": {"columns": 3}, "at": _at("f")}, "repeat"),
    ],
)
def test_mistakes_say_what_to_fix(item, says):
    r = _try(_canvas(), _add(FRAME, item))
    (err,) = r["errors"]
    assert not r["ok"] and err["code"] == "bad_item" and err["field"] == item["name"]
    assert says in ve.error_hint(err)


# ------------------------------------------------------------------ 标签与核对认曲线的真实走向
def test_label_fits_inside_an_irregular_cell_and_under_an_arch():
    cell = {"kind": "curve", "name": "cell", "points": BLOB, "closed": True, "role": "organelle"}
    arch = {
        "kind": "curve",
        "name": "arch",
        "points": [[0, 20], [15, 3], [30, 0], [45, 3], [60, 20]],
    }
    r, c = _run(
        _canvas(),
        _add(
            FRAME,
            {**cell, "at": _at("f", "center", (0, 15))},
            {**arch, "at": _at("f", "n", (0, 14))},
            {**DOT, "at": _at("f", "n", (0, 16)), "name": "under"},
            {"kind": "text", "name": "t1", "text": "细胞", "at": _at("cell")},
            {"kind": "text", "name": "t2", "text": "拱下", "at": _at("under", "e")},
        ),
    )
    (blob,), (inside,), (under,) = _named(c, "cell"), _named(c, "细胞"), _named(c, "拱下")
    ring = scenecurves.flatten(vectorgeom.world_subpaths(blob)[0])
    assert labelavoid._inside_ring(_center(inside), ring)
    assert under["x"] < _center(_named(c, "under")[0])[0] + 5  # 没被拱形的外接框赶走


def test_text_across_the_outline_of_a_filled_curve_still_fails():
    cell = {"kind": "curve", "name": "cell", "points": BLOB, "closed": True, "fill": "#CCDDEE"}
    text = {
        "kind": "text",
        "name": "t",
        "text": "压着边",
        "at": _at("cell", "w"),
        "attach": "center",
    }
    r = _try(_canvas(), _add(FRAME, {**cell, "at": _at("f")}, text))
    assert not r["ok"] and {f["check"] for f in r["failed"]} == {"text"}


def test_curved_arrowhead_is_checked_along_the_curve_not_the_chord():
    e = {
        "type": "path",
        "x_mm": 0,
        "y_mm": 0,
        "w_mm": 10,
        "h_mm": 10,
        "stroke_pt": 1,
        "head_end": "triangle",
    }
    e["subpaths"] = [
        {"closed": False, "nodes": [{"p": [0, 0], "out": [1, 0]}, {"p": [1, 1], "in": [1, 0]}]}
    ]
    ((pts, which),) = vectorcheck._path_heads(e)
    assert which == "to" and sum(p[0] for p in pts) / len(pts) == pytest.approx(10, abs=0.05)


@pytest.mark.parametrize(
    "item",
    [
        {**DOT, "at": _at("f"), "repeat": {"cols": 1, "rows": 1}},
        {**DOT, "repeat": {"along": "ring", "count": 1}},
    ],
)
def test_anchor_on_the_batch_name_follows_a_repeat_of_one(item):
    ring = {
        "kind": "shape",
        "name": "ring",
        "shape": "ellipse",
        "size_mm": [20, 20],
        "at": _at("f"),
    }
    arrow = {
        "kind": "arrow",
        "name": "all",
        "from": _at("dot", "n", (0, -12)),
        "to": _at("dot", "n", (0, -1)),
    }
    _r, c = _run(_canvas(), _add(FRAME, ring, item, arrow))
    (dot,), (a,) = _named(c, "dot"), _named(c, "all")
    assert {e["item"]["local_id"] for e in a["anchor"]["anchors"]} == {dot["id"]}
    _r, c2 = _run(c, {"op": "move", "ids": [dot["id"]], "by_mm": [0, 8]})
    assert _named(c2, "all")[0]["y"] - a["y"] == pytest.approx(8, abs=1e-3)


# ------------------------------------------------------------------ 意思清楚的写法照收（真模型 2026-12-23：一处小写法让整张图被丢掉）
def test_two_point_curve_is_a_plain_line_that_follows():
    line = {"kind": "curve", "name": "m", "points": [[0, 0], [30, 0]], "role": "membrane"}
    _r, c = _run(
        _canvas(),
        _add(
            {**DOT, "name": "a", "at": _panel_at((20, 50))},
            {**line, "at": _at("a", "e"), "attach": "w"},
        ),
    )
    a, o = c["objects"][1:]
    assert (o["type"], o["head"], o["x"], o["w"], o["h"]) == ("arrow", "none", 21, 30, 0)
    _r, c2 = _run(c, {"op": "move", "id": a["id"], "by_mm": [3, 7]})
    after = next(x for x in c2["objects"] if x["id"] == o["id"])
    assert (after["x"], after["y"], after["w"]) == pytest.approx((24, 57, 30))


def test_straight_ticks_along_a_curve_turn_with_it():
    rep = {"along": "mem", "count": 9, "side_mm": 2, "turn": True}
    tick = {"kind": "curve", "name": "tick", "points": [[0, 0], [0, 2]], "repeat": rep}
    _r, c = _run(_canvas(), _add(FRAME, MEM, tick))
    ticks = _named(c, "tick")
    assert len(ticks) == 9 and all(math.hypot(o["w"], o["h"]) == pytest.approx(2) for o in ticks)
    assert max(o["w"] for o in ticks) > 0.2  # 有的斜着


def test_one_number_size_and_refs_written_on_the_field():
    dot = {**DOT, "size_mm": 6, "fill": {"ref": "membrane.fill"}, "at": _panel_at((50, 50))}
    _r, c = _run(_canvas(), _add(dot))
    o = c["objects"][-1]
    assert (o["w"], o["h"]) == (6, 6) and o["styleRefs"]["fill"]["ref"] == "roles.membrane.fill"
