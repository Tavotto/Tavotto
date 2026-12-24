"""引线跟随（ADR 0208 §六）：黄金样本 + 从 `propose_memory`（助手与插件共用的求解入口）走一遍。"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from tavotto.engine import anchorfollow, vectoredit as ve, vectorgeom, vectorplan

VEC = json.loads(
    (Path(__file__).parent / "golden" / "anchor_follow_vectors.json").read_text(encoding="utf-8")
)


@pytest.mark.parametrize("c", VEC["cases"], ids=lambda c: c["name"])
def test_golden(c):
    got = anchorfollow.follow(
        c["before"],
        c["after"],
        own=c.get("own", ()),
        fixed=c.get("fixed", ()),
        restore=c.get("restore", ()),
    )
    assert got == c["expect"]


def _at(target, point, off=(0, 0)):
    return {"anchor": {"item": {"name": target, "point": point}}, "offset_mm": list(off)}


ITEMS = [
    {
        "kind": "shape",
        "name": "shell",
        "shape": "ellipse",
        "at": {"anchor": {"panel": {"id": "P1", "point": "nw"}}, "offset_mm": [30, 30]},
        "size_mm": [14, 14],
    },
    {
        "kind": "text",
        "name": "lab",
        "text": "Coating",
        "attach": "w",
        "at": {"anchor": {"panel": {"id": "P1", "point": "nw"}}, "offset_mm": [60, 30]},
    },
    {"kind": "arrow", "name": "lead", "from": _at("lab", "w", (-1, 0)), "to": _at("shell", "e")},
]


def _canvas(objects=()):
    panel = {"id": "p_1", "type": "panel", "fileId": "a.pdf", "fileKind": "pdf", "name": "a"}
    panel |= {"x": 0, "y": 0, "w": 100, "h": 80, "nativeW": 100, "nativeH": 80, "overrides": []}
    return {"id": "c", "page": {"w": 120, "h": 100}, "objects": [panel, *objects]}


def _run(canvas, ops):
    r = ve.propose_memory(copy.deepcopy(canvas), ops, context={"locale": "zh"})
    assert r["ok"], r.get("errors")
    by = {o["id"]: o for o in canvas["objects"]} | {o["id"]: o for o in r["objects"]}
    return r, {**canvas, "objects": list(by.values())}


@pytest.fixture
def drawn():
    _r, canvas = _run(_canvas(), [{"op": "add", "items": ITEMS}])
    ids = {
        k: next(o["id"] for o in canvas["objects"] if o["type"] == t)
        for k, t in (("shell", "shape"), ("lab", "text"), ("lead", "arrow"))
    }
    return canvas, ids


def _get(canvas, oid):
    return next(o for o in canvas["objects"] if o["id"] == oid)


def _tip_gap(canvas, ids):
    """箭头尖端到颗粒右边中点的距离（mm）。"""
    x, y, w, h = vectorgeom.rotated_box(_get(canvas, ids["shell"]))
    tip = ve._point_of(_get(canvas, ids["lead"]), "to")
    return max(abs(tip[0] - (x + w)), abs(tip[1] - (y + h / 2)))


@pytest.mark.parametrize(
    "op",
    [
        {"op": "move", "by_mm": [5, 3]},
        {"op": "set", "set": {"w": 18, "h": 18}},
        {"op": "rotate", "deg": 30},
    ],
    ids=["move", "resize", "rotate"],
)
def test_lead_stays_on_its_target(drawn, op):
    canvas, ids = drawn
    r, after = _run(canvas, [{**op, "id": ids["shell"]}])
    assert _tip_gap(after, ids) < 1e-3
    assert ids["lead"] in {o["id"] for o in r["objects"]}
    # 另一端没动
    assert ve._point_of(_get(after, ids["lead"]), "from") == pytest.approx(
        ve._point_of(_get(canvas, ids["lead"]), "from"), abs=1e-4
    )


def test_change_is_filed_under_the_step_that_moved_the_target(drawn):
    canvas, ids = drawn
    other = {**_get(canvas, ids["shell"]), "id": "s_other000", "x": 5, "y": 5}
    other.pop("anchor")
    canvas["objects"].append(other)
    r, _ = _run(
        canvas,
        [
            {"op": "set", "id": ids["lab"], "set": {"color": "#ff0000"}},
            {"op": "move", "id": ids["shell"], "by_mm": [5, 0]},
            {"op": "move", "id": "s_other000", "by_mm": [1, 0]},
        ],
    )
    assert {c["op"] for c in r["changes"] if c["id"] == ids["lead"]} == {1}
    assert all("op" in c for c in r["changes"])


def test_explicitly_placed_lead_is_left_where_the_caller_put_it(drawn):
    """同一批里把目标和箭头各挪一次：箭头整根平移，不再跟第二次。"""
    canvas, ids = drawn
    ops = [{"op": "move", "id": ids[k], "by_mm": [0, 5]} for k in ("shell", "lead")]
    _r, after = _run(canvas, ops)
    was, now = _get(canvas, ids["lead"]), _get(after, ids["lead"])
    assert now["y"] == pytest.approx(was["y"] + 5)
    assert (now["w"], now["h"]) == (was["w"], was["h"])


def test_target_moved_after_add_in_the_same_batch(drawn):
    canvas, ids = drawn
    _get(canvas, ids["shell"])["name"] = "壳"
    second = {
        "kind": "arrow",
        "name": "new",
        "from": _at("壳", "s", (0, 12)),
        "to": _at("壳", "s"),
    }
    r, after = _run(
        canvas,
        [
            {"op": "add", "items": [second]},
            {"op": "move", "id": ids["shell"], "by_mm": [4, 0]},
        ],
    )
    new = next(o for o in r["objects"] if o["type"] == "arrow" and o["id"] != ids["lead"])
    x, _y, w, _h = vectorgeom.rotated_box(_get(after, ids["shell"]))
    assert ve._point_of(new, "to")[0] == pytest.approx(x + w / 2, abs=1e-3)


def test_prompt_states_the_engine_limits():
    text = vectorplan.system_prompt("zh")
    assert f"最多 {ve.MAX_ADD_ITEMS} 条" in text
    assert f"最多 {ve.MAX_MECH_ADD_ITEMS} 条" in text
    assert "24 条" not in text


def test_persisted_anchor_keeps_the_attach_point():
    """缩放子图要靠它反推标签原来指着哪。"""
    at = {"anchor": {"panel": {"id": "P1", "point": "nw"}}, "offset_mm": [60, 30]}
    _r, canvas = _run(
        _canvas(), [{"op": "add", "items": [{"kind": "text", "name": "t", "text": "x", "at": at}]}]
    )
    (label,) = [o for o in canvas["objects"] if o["type"] == "text"]
    assert label["anchor"]["anchors"][0]["attach"] == "w"


def _membrane():
    """膜 + 居中的膜芯 + 穿膜的杆（锚在膜的左上角，但画在膜中间）+ 膜上方的标签。"""
    items = [
        {
            "kind": "shape",
            "name": "mem",
            "shape": "rect",
            "at": {"anchor": {"panel": {"id": "P1", "point": "nw"}}, "offset_mm": [40, 40]},
            "size_mm": [60, 6],
        },
        {
            "kind": "shape",
            "name": "core",
            "shape": "rect",
            "at": _at("mem", "center"),
            "attach": "center",
            "size_mm": [58, 2],
        },
        {
            "kind": "shape",
            "name": "rod",
            "shape": "rect",
            "at": _at("mem", "nw", (10, 3)),
            "attach": "center",
            "size_mm": [2, 12],
        },
        {
            "kind": "text",
            "name": "tag",
            "text": "Rod",
            "attach": "s",
            "at": _at("rod", "n", (0, -1)),
        },
    ]
    _r, canvas = _run(_canvas(), [{"op": "add", "items": items}])
    shapes = [o["id"] for o in canvas["objects"] if o["type"] == "shape"]
    ids = dict(zip(("mem", "core", "rod"), shapes, strict=True))
    ids["tag"] = next(o["id"] for o in canvas["objects"] if o["type"] == "text")
    return canvas, ids


def _mid(canvas, oid):
    o = _get(canvas, oid)
    return round(o["y"] + o["h"] / 2, 4)


def test_thickening_a_membrane_keeps_what_sits_in_it_centred():
    canvas, ids = _membrane()
    m, tag = _get(canvas, ids["mem"]), _get(canvas, ids["tag"])
    # 上下对称加厚，膜芯同一批里只改高度：都仍居中，杆没动，杆上的标签也没动
    ops = [
        {"op": "set", "id": ids["mem"], "set": {"y": m["y"] - 2, "h": m["h"] + 4}},
        {"op": "set", "id": ids["core"], "set": {"h": 4}},
    ]
    _r, after = _run(canvas, ops)
    assert _mid(after, ids["core"]) == _mid(after, ids["rod"]) == _mid(after, ids["mem"])
    assert _get(after, ids["core"])["h"] == 4
    assert _get(after, ids["rod"]) == _get(canvas, ids["rod"])
    assert _get(after, ids["tag"]) == tag


def test_a_label_resized_in_the_same_batch_still_follows():
    canvas, ids = _membrane()
    rod, tag = _get(canvas, ids["rod"]), _get(canvas, ids["tag"])
    ops = [
        {"op": "set", "id": ids["rod"], "set": {"w": 3}},
        {"op": "move", "id": ids["mem"], "by_mm": [0, 7]},
    ]
    _r, after = _run(canvas, ops)
    assert _get(after, ids["rod"])["y"] == pytest.approx(rod["y"] + 7)
    assert _get(after, ids["rod"])["w"] == 3
    assert _get(after, ids["tag"])["y"] == pytest.approx(tag["y"] + 7)
