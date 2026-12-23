"""组里单独调一个对象的层级、保持某个点不动的缩放（`vectoredit` 的 `order` / `resize`）。"""

from __future__ import annotations

import pytest

from tavotto.engine import vectoredit as ve, vectorplan as vp


def _rect(oid, x=0.0, y=0.0, w=10.0, h=10.0, **kw):
    return {
        "id": oid,
        "type": "shape",
        "shape": "rect",
        "x": x,
        "y": y,
        "w": w,
        "h": h,
        "strokePt": 1,
        "color": "#000000",
        "fill": "#FFFFFF",
        **kw,
    }


def _run(objs, *ops):
    return ve.apply_ops(objs, list(ops), {}, {"w": 180, "h": 120})


def _err(objs, *ops):
    with pytest.raises(ve.EditError) as e:
        _run(objs, *ops)
    return e.value.code, e.value.field


def _get(r, oid):
    return next(o for o in r["objects"] if o["id"] == oid)


# ------------------------------------------------------------------ 层级


#: 画布从下到上：lo、外框 f（组 g）、a、b、c（组 g）、hi
def _scene(frame=False):
    f = {"frameBox": True} if frame else {}
    g = {"groupId": "g"}
    return [
        _rect("lo"),
        _rect("f", **g, **f),
        _rect("a", **g),
        _rect("b", **g),
        _rect("c", **g),
        _rect("hi"),
    ]


@pytest.mark.parametrize(
    ("oid", "to", "want"),
    [
        ("a", "front", "lo f b c a hi"),
        ("a", "forward", "lo f b a c hi"),
        ("c", "backward", "lo f a c b hi"),
        ("c", "back", "lo c f a b hi"),
        ("c", "front", "lo f a b c hi"),
        ("c", "forward", "lo f a b c hi"),
        ("f", "backward", "lo f a b c hi"),
        ("a", {"above": "b"}, "lo f b a c hi"),
        ("c", {"below": "a"}, "lo f c a b hi"),
        ("a", {"above": "hi"}, "lo f b c hi a"),
    ],
)
def test_order_alone_moves_one_object_and_only_that_one(oid, to, want):
    op = {"op": "order", "id": oid, "to": to}
    r = _run(_scene(), op if isinstance(to, dict) else {**op, "alone": True})
    assert r["order"] == want.split()
    moved = want.split() != [o["id"] for o in _scene()]
    assert [c["id"] for c in r["changes"]] == ([oid] if moved else [])
    assert len(r["echo"]) == 1


def test_order_without_alone_still_moves_the_whole_group():
    r = _run(_scene(), {"op": "order", "id": "a", "to": "front"})
    assert r["order"] == "lo hi f a b c".split()


@pytest.mark.parametrize(("to", "start"), [("back", "c"), ("backward", "a")])
def test_order_alone_never_goes_under_the_schematic_frame(to, start):
    r = _run(_scene(frame=True), {"op": "order", "id": start, "to": to, "alone": True})
    assert r["order"].index("f") < r["order"].index(start)


def test_order_alone_skips_members_of_other_groups_in_between():
    objs = [_rect("a", groupId="g"), _rect("x"), _rect("b", groupId="g"), _rect("y")]
    r = _run(objs, {"op": "order", "id": "a", "to": "forward", "alone": True})
    assert r["order"] == ["x", "b", "a", "y"]


def test_order_alone_on_an_ungrouped_object_is_the_plain_order():
    for to in ("front", "back", "forward", "backward"):
        op = {"op": "order", "id": "b", "to": to}
        objs = [_rect(k) for k in "abcd"]
        assert _run(objs, op)["order"] == _run(objs, {**op, "alone": True})["order"]


def test_order_rejects_bad_targets():
    op = {"op": "order", "id": "a"}
    assert _err(_scene(), {**op, "to": {"above": "ghost"}}) == ("unknown_object", "to")
    for to in ({"above": "a"}, {"above": "b", "below": "c"}, {"over": "b"}, {}, ["front"], None):
        assert _err(_scene(), {**op, "to": to}) == ("bad_op", "to")
    assert _err(_scene(), {**op, "to": "front", "alone": 1})[0] == "bad_op"


# ------------------------------------------------------------------ 缩放


def test_resize_keeps_the_center_by_default():
    r = _run([_rect("a", 20, 30, 10, 6)], {"op": "resize", "id": "a", "scale": 2})
    o = _get(r, "a")
    assert [o[k] for k in "xywh"] == [15, 27, 20, 12]
    assert o["strokePt"] == 1
    r = _run([_rect("a", 20, 30, 10, 6)], {"op": "resize", "id": "a", "w": 4})
    assert [_get(r, "a")[k] for k in "xywh"] == [23, 30, 4, 6]


@pytest.mark.parametrize("deg", [0, 30, -90])
@pytest.mark.parametrize("keep", ["center", "s", "nw"])
def test_resize_keeps_the_named_point_even_when_rotated(deg, keep):
    o = _rect("a", 20, 30, 10, 6, rotationDeg=deg)
    r = _run([o], {"op": "resize", "id": "a", "w": 24, "h": 9, "keep": keep})
    assert ve._point_of(_get(r, "a"), keep) == pytest.approx(ve._point_of(o, keep), abs=1e-5)


def test_resize_many_is_one_step_with_one_line():
    objs = [_rect(f"s{n}", n * 12, 10, 4 + n, 4) for n in range(6)]
    r = _run(objs, {"op": "resize", "ids": [o["id"] for o in objs], "scale": 1.5})
    assert {c["op"] for c in r["changes"]} == {0} and len(r["echo"]) == 1
    for o in objs:
        assert ve._point_of(_get(r, o["id"]), "center") == pytest.approx(ve._point_of(o, "center"))


def test_resize_rejects_bad_shapes_and_text():
    a = [_rect("a")]
    op = {"op": "resize", "id": "a"}
    for extra in ({}, {"scale": 2, "w": 3}, {"scale": 2, "x": 1}):
        assert _err(a, {**op, **extra})[0] == "bad_op"
    assert _err(a, {**op, "scale": 2, "keep": "middle"}) == ("bad_op", "keep")
    for v in (0, -1, "2", True):
        assert _err(a, {**op, "scale": v}) == ("bad_value", "scale")
    assert _err(a, {**op, "w": -1}) == ("out_of_range", "w")
    t = {"id": "t", "type": "text", "x": 0, "y": 0, "w": 9, "h": 4, "text": "A", "sizePt": 8}
    assert _err([t], {"op": "resize", "id": "t", "scale": 2}) == ("bad_field", "text")


def _anchored():
    """膜 m、骑在膜顶边上的蛋白 p、指着蛋白的文字 t：都由 `add` 落成，锚点是真的。"""

    def at(name, point, off=(0, 0)):
        return {"anchor": {"item": {"name": name, "point": point}}, "offset_mm": list(off)}

    panel = {"id": "p_1", "type": "panel", "fileId": "a.pdf", "fileKind": "pdf", "name": "a"}
    panel |= {"x": 0, "y": 0, "w": 100, "h": 80, "nativeW": 100, "nativeH": 80, "overrides": []}
    canvas = {"id": "c", "page": {"w": 180, "h": 120}, "objects": [panel]}
    items = [
        {
            "kind": "shape",
            "name": "m",
            "shape": "rect",
            "size_mm": [60, 8],
            "at": {"anchor": {"panel": {"id": "P1", "point": "nw"}}, "offset_mm": [40, 40]},
        },
        {
            "kind": "shape",
            "name": "p",
            "shape": "ellipse",
            "size_mm": [6, 10],
            "attach": "s",
            "at": at("m", "n"),
        },
        {"kind": "text", "name": "t", "text": "P", "attach": "s", "at": at("p", "n", (0, -1))},
    ]
    made = ve.propose_memory(canvas, [{"op": "add", "items": items}], context={"locale": "zh"})
    assert made["ok"], made.get("errors")
    objs = made["objects"]
    shapes = [o["id"] for o in objs if o["type"] == "shape"]
    return objs, shapes[0], shapes[1], next(o["id"] for o in objs if o["type"] == "text")


def test_resized_object_carries_its_label():
    objs, _m, p, t = _anchored()
    r = _run(objs, {"op": "resize", "id": p, "scale": 2})
    was = next(o for o in objs if o["id"] == t)
    assert _get(r, t)["y"] == pytest.approx(was["y"] - 5)
    assert _get(r, t)["x"] == pytest.approx(was["x"])


@pytest.mark.parametrize("resize_first", [False, True])
def test_moving_the_target_and_resizing_what_sits_on_it_in_one_batch(resize_first):
    objs, m, p, t = _anchored()
    ops = [{"op": "move", "id": m, "by_mm": [3, 7]}, {"op": "resize", "id": p, "scale": 2}]
    r = _run(objs, *(ops[::-1] if resize_first else ops))
    by = {o["id"]: o for o in objs}
    cx, cy = ve._point_of(by[p], "center")
    assert ve._point_of(_get(r, p), "center") == pytest.approx((cx + 3, cy + 7))
    assert _get(r, t)["y"] == pytest.approx(by[t]["y"] + 7 - 5)
    # 每条改动都记在真有的那两步名下（桌面按步取消用）
    assert {c["op"] for c in r["changes"]} == {0, 1}


def test_resizing_the_target_then_what_sits_on_it_in_one_batch_matches_two_batches():
    objs, m, p, t = _anchored()
    ops = [
        {"op": "resize", "id": m, "scale": 2, "keep": "nw"},
        {"op": "resize", "id": p, "scale": 2},
    ]
    one, two = _run(objs, *ops), _run(_run(objs, ops[0])["objects"], ops[1])
    for oid in (m, p, t):
        for k in "xywh":
            assert _get(one, oid)[k] == pytest.approx(_get(two, oid)[k]), (oid, k)


def test_model_can_resize_the_whole_selection_and_text_is_skipped():
    t = {"id": "t", "type": "text", "x": 0, "y": 0, "w": 9, "h": 4, "text": "A", "sizePt": 8}
    canvas = {"id": "c", "page": {"w": 180, "h": 120}, "objects": [_rect("a", 50, 50), t]}
    got = vp.validate_ops(
        {"ops": [{"op": "resize", "ids": "selection", "scale": 2}]}, canvas, selection=["a", "t"]
    )
    assert got["ops"] == [{"op": "resize", "ids": ["a"], "scale": 2}] and got["unhandled"] == []
