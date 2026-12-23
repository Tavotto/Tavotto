"""ADR 0223 第 2 期先决 ①：一批的上限放宽 + `item` 锚点可指向画布上已落地的命名对象（对象显示名 / 组名，不要求同批声明）。

解析规则：同批优先，再查画布上已有对象；找不到 `unknown_ref`，名字重了 `ambiguous_ref`；旋转对象取旋转后外接框。"""

from __future__ import annotations

import copy

import pytest

from tavotto.engine import vectoredit as ve, vectorgeom, vectorplan, vectorscene

PAGE = {"w": 120, "h": 80}


def _canvas(objects=None):
    return {
        "id": "c_1",
        "name": "图 1",
        "page": dict(PAGE),
        "objects": copy.deepcopy(objects or []),
    }


def _add(*items):
    return {"op": "add", "items": list(items)}


def A(name, point, off=(0, 0)):
    return {"anchor": {"item": {"name": name, "point": point}}, "offset_mm": list(off)}


def _frame(title="图"):
    return {"kind": "frame", "name": "frm", "title": title, "at_mm": [3, 8], "size_mm": [114, 68]}


def _shape(name, at, size=(8, 8), frame="frm", **kw):
    it = {"kind": "shape", "name": name, "shape": "ellipse", "at": at, "size_mm": list(size), **kw}
    if frame:
        it["frame"] = frame
    return it


def _text(name, s, at, attach="w", frame=None):
    it = {"kind": "text", "name": name, "text": s, "at": at, "attach": attach}
    if frame:  # 只有同批里有示意图框时才能写（框是本批的）；跨批引用画布对象的标签不进框
        it["frame"] = frame
    return it


def _first_scene(extra=()):
    """先落一批：示意图框 + 一个形状 `a`（显示名「形状 · a」）；返回画布对象。"""
    res = ve.propose_memory(
        _canvas(),
        [_add(_frame(), _shape("a", A("frm", "nw", (20, 20))), *extra)],
        context={"locale": "zh"},
    )
    assert res["ok"], res.get("errors")
    return res["objects"]


def _obj(objs, name):
    return next(o for o in objs if o.get("name") == name)


def _plan(objs, *ops):
    return ve.propose_memory(_canvas(objs), list(ops), context={"locale": "zh"})


# ------------------------------------------------------------------ 解析规则


def test_an_item_anchor_can_point_at_an_object_already_on_the_canvas_by_display_name():
    objs = _first_scene()
    a = _obj(objs, "形状 · a")
    res = _plan(objs, _add(_text("t", "标签", A("形状 · a", "e", (2, 0)))))
    assert res["ok"], res.get("errors")
    t = next(o for o in res["objects"] if o.get("text") == "标签")
    assert abs(t["x"] - (a["x"] + a["w"] + 2)) < 1e-6  # 贴在目标右边 2 mm（attach w）


def test_a_group_name_anchors_to_the_union_box_of_its_members():
    objs = _first_scene()
    group = next(iter(_obj(objs, "形状 · a")["groupNames"].values()))  # 示意图 · 图
    gid = _obj(objs, "形状 · a")["groupId"]
    boxes = [o for o in objs if o.get("groupId") == gid]
    x0 = min(o["x"] for o in boxes)
    y0 = min(o["y"] for o in boxes)
    res = _plan(objs, _add(_text("t", "组", A(group, "nw", (0, -2)), "sw")))
    assert res["ok"], res.get("errors")
    t = next(o for o in res["objects"] if o.get("text") == "组")
    assert (
        abs(t["x"] - x0) < 1e-6 and abs(t["y"] + t["h"] - (y0 - 2)) < 1e-6
    )  # 贴在组并集框的左上角上方 2 mm


def test_the_same_batch_wins_over_a_canvas_object_with_the_same_name():
    objs = _first_scene()
    res = _plan(
        objs,
        _add(
            _frame("二"),
            _shape(
                "形状 · a", A("frm", "nw", (80, 40)), (4, 4)
            ),  # 本批条目名恰好等于画布对象的显示名
            _text("t", "同名", A("形状 · a", "e", (1, 0))),
        ),
    )
    assert res["ok"], res.get("errors")
    new_shape = next(
        o for o in res["objects"] if o.get("type") == "shape" and abs(o["w"] - 4) < 1e-6
    )
    t = next(o for o in res["objects"] if o.get("text") == "同名")
    assert (
        abs(t["x"] - (new_shape["x"] + new_shape["w"] + 1)) < 1e-6
    )  # 贴的是本批那个，不是画布上的


def test_a_name_that_exists_nowhere_is_unknown_ref_and_nothing_lands():
    objs = _first_scene()
    res = _plan(objs, _add(_text("t", "x", A("不存在的名字", "e"))))
    assert res["ok"] is False and res["errors"][0]["code"] == "unknown_ref"
    assert not any(o.get("text") == "x" for o in res.get("objects") or [])


def test_a_name_shared_by_two_canvas_objects_is_ambiguous_ref_not_a_guess():
    objs = _first_scene()
    dup = copy.deepcopy(_obj(objs, "形状 · a"))
    dup["id"] = "s_dup00001"
    res = _plan([*objs, dup], _add(_text("t", "x", A("形状 · a", "e"))))
    assert res["ok"] is False and res["errors"][0]["code"] == "ambiguous_ref"


def test_a_rotated_object_anchors_to_its_rotated_extent():
    objs = _first_scene()
    a = _obj(objs, "形状 · a")
    a["w"], a["h"], a["rotationDeg"] = 20.0, 4.0, 90.0
    x, y, w, h = vectorgeom.rotated_box(a)
    assert abs(w - 4.0) < 1e-6 and abs(h - 20.0) < 1e-6  # 旋转 90° 后宽高互换
    res = _plan(objs, _add(_text("t", "转", A("形状 · a", "e", (0, 0)))))
    t = next(o for o in res["objects"] if o.get("text") == "转")
    assert abs(t["x"] - (x + w)) < 1e-6


def test_a_later_op_in_the_same_patch_can_anchor_to_an_object_the_earlier_op_landed():
    res = ve.propose_memory(
        _canvas(),
        [
            _add(_frame(), _shape("a", A("frm", "nw", (20, 20)))),
            _add(_text("t", "后一步", A("形状 · a", "e", (2, 0)))),
        ],
        context={"locale": "zh"},
    )
    assert res["ok"], res.get("errors")


def test_the_persisted_anchor_records_the_stable_id_not_only_the_display_name():
    objs = _first_scene()
    a = _obj(objs, "形状 · a")
    res = _plan(objs, _add(_text("t", "锚", A("形状 · a", "e", (2, 0)))))
    t = next(o for o in res["objects"] if o.get("text") == "锚")
    spec = next(e for e in t["anchor"]["anchors"] if "item" in e)["item"]
    assert spec["id"] == a["id"] and spec["name"] == "形状 · a"


# ------------------------------------------------------------------ 名字表本身（纯函数）


def test_canvas_name_table_marks_duplicates_and_unions_groups():
    objs = [
        {
            "id": "1",
            "name": "甲",
            "x": 0,
            "y": 0,
            "w": 2,
            "h": 2,
            "groupId": "g1",
            "groupNames": {"g1": "组"},
        },
        {
            "id": "2",
            "name": "乙",
            "x": 5,
            "y": 5,
            "w": 2,
            "h": 2,
            "groupId": "g1",
            "groupNames": {"g1": "组"},
        },
        {"id": "3", "name": "甲", "x": 9, "y": 9, "w": 1, "h": 1},
    ]
    t = vectorgeom.canvas_name_table(objs)
    assert t["甲"] == vectorscene.AMBIGUOUS
    assert t["乙"] == (5.0, 5.0, 2.0, 2.0)
    assert t["组"] == (0.0, 0.0, 7.0, 7.0)
    clash = vectorgeom.canvas_name_table(
        [*objs, {"id": "4", "name": "组", "x": 0, "y": 0, "w": 1, "h": 1}]
    )
    assert clash["组"] == vectorscene.AMBIGUOUS  # 对象显示名与组名重名也不猜
    assert vectorgeom.canvas_name_ids(objs)["乙"] == {"id": "2"}


# ------------------------------------------------------------------ 上限


def _many(n):
    return [
        _shape(f"s{i}", A("frm", "nw", (4 + (i % 20) * 5, 4 + (i // 20) * 6)), (3, 3))
        for i in range(n)
    ]


def test_a_batch_with_a_frame_may_have_80_items_and_81_is_rejected_by_name():
    ok = ve.propose_memory(_canvas(), [_add(_frame(), *_many(79))], context={"locale": "zh"})
    assert "at most" not in str(ok.get("errors")), ok.get("errors")
    with pytest.raises(ve.EditError) as over:
        ve.apply_ops([], [_add(_frame(), *_many(80))], page={"w": 180, "h": 120})
    assert over.value.field == "items: at most 80 per add"
    # 模型写的补丁走 `validate_ops`，同样受限；只有桌面内存路径上程序拼好的整张图（`drawplan`）放宽
    got = vectorplan.validate_ops({"ops": [_add(_frame(), *_many(80))]}, _canvas())
    assert got["ops"] == [] and "at most 80" in got["unhandled"][0]["field"]
    whole = ve.propose_memory(_canvas(), [_add(_frame(), *_many(80))], context={"locale": "zh"})
    assert "at most" not in str(whole.get("errors"))


def test_an_item_with_a_frame_field_counts_as_a_frame_batch_but_plain_annotations_stay_at_12():
    plain = [
        {
            "kind": "shape",
            "name": f"p{i}",
            "shape": "ellipse",
            "at": {"anchor": {"panel": {"id": "P1", "point": "nw"}}, "offset_mm": [i, 0]},
            "size_mm": [2, 2],
        }
        for i in range(13)
    ]
    res = ve.propose_memory(_canvas(), [_add(*plain)], context={"locale": "zh"})
    assert res["errors"][0]["field"] == "items: at most 12 per add"


# ------------------------------------------------------------------ 读出（scene）


def test_the_scene_readout_lists_referable_names_and_marks_ambiguous_ones():
    objs = _first_scene()
    dup = copy.deepcopy(_obj(objs, "形状 · a"))
    dup["id"] = "s_dup00001"
    scene = ve.scene_objects(_canvas([*objs, dup]), {}, {})
    rows = [r for r in scene["vector_objects"] if r.get("name") == "形状 · a"]
    assert rows and all(r["referable"] is False for r in rows)
    ok = ve.scene_objects(_canvas(objs), {}, {})
    row = next(r for r in ok["vector_objects"] if r.get("name") == "形状 · a")
    assert row["referable"] is True
    assert any(g["name"].startswith("示意图") and g["referable"] for g in ok["groups"])
    built = vectorscene.build_scene({}, page=dict(PAGE), objects=objs)
    ann = next(a for a in built["annotations"] if a.get("name") == "形状 · a")
    assert ann["referable"] is True and ann["group"].startswith("示意图")
    assert any(g["name"].startswith("示意图") for g in built["groups"])


# ------------------------------------------------------------------ 验收：第 1 期被迫删减的细版（核孔、珠串）现在写得下，也可以分两批写


def _nucleus_items(pores=8):
    out = [_shape("nuc", A("frm", "nw", (30, 34)), (34, 32))]
    for i in range(pores):
        import math

        ang = 2 * math.pi * i / pores
        out.append(
            _shape(
                f"nuc_pore{i + 1}",
                A("nuc", "center", (17 * math.cos(ang), 16 * math.sin(ang))),
                (1.4, 1.4),
            )
        )
    return out


def _beads(prefix, first_at, n):
    out = [_shape(f"{prefix}1", first_at, (3.2, 3.2), attach="w")]
    out += [
        _shape(f"{prefix}{i}", A(f"{prefix}{i - 1}", "center", (3.8, 0)), (3.2, 3.2))
        for i in range(2, n + 1)
    ]
    return out


def test_a_fine_native_answer_over_the_old_24_item_cap_passes_the_checks():
    items = [
        _frame("核质分工"),
        *_nucleus_items(8),
        *_beads("mr", A("nuc", "e", (4, 0)), 14),
        _text("t_nuc", "细胞核", A("nuc", "s", (0, 2)), "n", frame="frm"),
        _text("t_mr", "mRNA", A("mr7", "s", (0, 3)), "n", frame="frm"),
    ]
    assert len(items) > 24
    res = ve.propose_memory(_canvas(), [_add(*items)], context={"locale": "zh"})
    assert res["ok"], res.get("errors")
    assert len([o for o in res["objects"] if o.get("type") == "shape"]) >= 24


def test_the_same_drawing_can_be_split_across_two_batches_by_anchoring_on_landed_names():
    first = [_frame("核质分工"), *_nucleus_items(8)]
    res1 = ve.propose_memory(_canvas(), [_add(*first)], context={"locale": "zh"})
    assert res1["ok"], res1.get("errors")
    second = [
        _shape("mr1", A("形状 · nuc", "e", (4, 0)), (3.2, 3.2), frame=None, attach="w"),
        *[
            _shape(f"mr{i}", A(f"mr{i - 1}", "center", (3.8, 0)), (3.2, 3.2), frame=None)
            for i in range(2, 12)
        ],
        _text("t_nuc", "细胞核", A("形状 · nuc", "s", (0, 2)), "n"),
    ]
    res2 = ve.propose_memory(_canvas(res1["objects"]), [_add(*second)], context={"locale": "zh"})
    assert res2["ok"], res2.get("errors")


# ------------------------------------------------------------------ Codex #2434：方案基线依赖 + 标注规划路径同一套解析


def _dep(res, text):
    t = next(o for o in res["objects"] if o.get("text") == text)
    ch = next(c for c in res["changes"] if c["id"] == t["id"])
    return set(ch.get("depends_on") or [])


def test_the_plan_depends_on_the_canvas_objects_it_was_anchored_to():
    """出方案后目标被挪 / 被删，前端按基线核对把方案作废——所以被引用的画布对象 id 要进 `depends_on`。"""
    objs = _first_scene()
    a = _obj(objs, "形状 · a")
    res = _plan(objs, _add(_text("t", "依赖", A("形状 · a", "e", (2, 0)))))
    assert res["ok"], res.get("errors")
    assert _dep(res, "依赖") == {a["id"]}
    # 同批锚点不产生依赖
    local = _plan(
        objs,
        _add(
            _frame("二"),
            _shape("b", A("frm", "nw", (50, 20))),
            _text("t", "本批", A("b", "e", (1, 0)), frame="frm"),
        ),
    )
    assert local["ok"], local.get("errors")
    assert _dep(local, "本批") == set()


def test_a_group_anchor_depends_on_every_member_of_the_group():
    objs = _first_scene()
    gid = _obj(objs, "形状 · a")["groupId"]
    members = {o["id"] for o in objs if o.get("groupId") == gid}
    group = next(iter(_obj(objs, "形状 · a")["groupNames"].values()))
    res = _plan(objs, _add(_text("t", "组依赖", A(group, "nw", (0, -2)), "sw")))
    assert res["ok"], res.get("errors")
    assert _dep(res, "组依赖") == members and len(members) >= 2


def test_the_dependency_is_transitive_through_a_batch_item():
    objs = _first_scene()
    a = _obj(objs, "形状 · a")
    res = _plan(
        objs,
        _add(
            _shape("hop", A("形状 · a", "e", (4, 0)), (3, 3), frame=None),
            _text("t", "传递", A("hop", "e", (1, 0))),  # 锚在本批的 hop 上，hop 锚在画布对象 a 上
        ),
    )
    assert res["ok"], res.get("errors")
    assert _dep(res, "传递") == {a["id"]}


def test_the_annotate_plan_path_resolves_canvas_names_like_the_vector_edit_add():
    """插件 `tavotto_layout_annotate_plan` 走 `layoutannotate._plan`：文档说可以引用画布名字，这条路径也得认。"""
    from types import SimpleNamespace

    from tavotto.engine import layoutannotate as la

    objs = _first_scene()
    a = _obj(objs, "形状 · a")
    canvas = _canvas(objs)
    lay = SimpleNamespace(doc={"canvases": [canvas]})
    items = [_text("t", "规划", A("形状 · a", "e", (2, 0)))]
    res = la._plan(lay, canvas, items, lambda *_a, **_k: {}, None, None)  # noqa: SLF001
    assert res["ok"], res.get("errors")
    t = next(o for o in res["objects"] if o.get("text") == "规划")
    assert abs(t["x"] - (a["x"] + a["w"] + 2)) < 1e-6
    spec = next(e for e in t["anchor"]["anchors"] if "item" in e)["item"]
    assert spec["id"] == a["id"]
    bad = la._plan(
        lay, canvas, [_text("t", "x", A("没有这个", "e"))], lambda *_a, **_k: {}, None, None
    )  # noqa: SLF001
    assert bad["ok"] is False and bad["errors"][0]["code"] == "unknown_ref"


# ------------------------------------------------------------------ Codex #2434 复核：依赖按解析时实际指向的目标算，不凭名字集合推断


def _scene_with_target():
    res = ve.propose_memory(
        _canvas(),
        [_add(_frame(), _shape("tgt", A("frm", "nw", (20, 20))))],
        context={"locale": "zh"},
    )
    assert res["ok"], res.get("errors")
    return res["objects"]


def _dep_of(res, name_text):
    t = next(o for o in res["objects"] if o.get("text") == name_text or o.get("name") == name_text)
    ch = next(c for c in res["changes"] if c["id"] == t["id"])
    return set(ch.get("depends_on") or [])


def test_a_later_batch_item_with_the_same_name_does_not_hide_the_canvas_dependency():
    """Codex 的复现：画布有 `target`；本批先声明 `a` 锚在它上，后声明同名条目 `target`（再锚在 `a` 上）。
    `solve` 按声明顺序解析——`a` 实际指向的是**画布对象**，所以 `a` 依赖它；后声明的 `target` 经 `a` 传递依赖它。"""
    objs = _scene_with_target()
    canvas_target = _obj(objs, "形状 · tgt")
    res = _plan(
        objs,
        _add(
            _text(
                "a", "先声明", A("形状 · tgt", "e", (2, 0))
            ),  # 此刻本批里还没有 `形状 · tgt`：解析到画布对象
            _shape(
                "形状 · tgt", A("a", "e", (3, 0)), (3, 3), frame=None
            ),  # 同名，后声明，锚在 a 上
        ),
    )
    assert res["ok"], res.get("errors")
    assert _dep_of(res, "先声明") == {canvas_target["id"]}
    later = next(
        o
        for o in res["objects"]
        if o.get("type") == "shape" and o["id"] not in {x["id"] for x in objs}
    )
    assert {canvas_target["id"]} == set(
        next(c for c in res["changes"] if c["id"] == later["id"]).get("depends_on") or []
    )
    # 持久锚点的稳定 id 也按实际解析来：a 的锚点指向画布对象，要带 id
    a = next(o for o in res["objects"] if o.get("text") == "先声明")
    assert (
        next(e for e in a["anchor"]["anchors"] if "item" in e)["item"]["id"] == canvas_target["id"]
    )


def test_a_batch_item_declared_first_wins_and_creates_no_canvas_dependency():
    objs = _scene_with_target()
    res = _plan(
        objs,
        _add(
            _frame("二"),
            _shape(
                "形状 · tgt", A("frm", "nw", (60, 20)), (4, 4)
            ),  # 同批先声明（与画布显示名同名）
            _text("a", "后锚", A("形状 · tgt", "e", (1, 0)), frame="frm"),  # 解析到同批的那个
        ),
    )
    assert res["ok"], res.get("errors")
    assert _dep_of(res, "后锚") == set()  # 只依赖同批，没有画布依赖
    a = next(o for o in res["objects"] if o.get("text") == "后锚")
    assert not any("id" in e.get("item", {}) for e in a["anchor"]["anchors"])


def test_label_avoidance_resolve_still_sees_canvas_anchors_and_keeps_the_dependency():
    """#2434 × #2435 合并：标签让位会再解一次几何——重解也要认画布上的命名对象（否则锚在画布对象上的条目 unknown_ref），
    依赖 / 持久锚点的稳定 id 要按重解结果补上。"""
    objs = _first_scene()
    a = _obj(objs, "形状 · a")
    res = _plan(
        objs,
        _add(
            _shape("b", A("形状 · a", "e", (6, 0)), frame=None),
            {
                "kind": "text",
                "name": "lb",
                "text": "让位标签",
                "at": {"anchor": {"item": {"name": "b", "point": "e"}}},
            },
        ),
    )
    assert res["ok"], res.get("errors")
    assert _dep(res, "让位标签") == {a["id"]}  # 经 b 传递依赖画布对象 a
    t = next(o for o in res["objects"] if o.get("text") == "让位标签")
    shapes = [c for c in res["changes"] if c["id"] != t["id"]]
    assert len(shapes) == 1 and set(shapes[0].get("depends_on") or []) == {
        a["id"]
    }  # 新形状 b 直接依赖 a
