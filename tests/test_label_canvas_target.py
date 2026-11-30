"""ADR 0223 第 2 期：目标是画布上已有对象的标签也参与让位（跨批标签；#2434 的画布名字 + #2435 的让位）。

规则：同批规则照搬——标签不压自己的目标、默认贴着目标放（1.5 mm 一档），挪开挡路的画布对象；显式位置不动；放不下点名失败；依赖与持久锚点仍指画布对象。"""

from __future__ import annotations

import copy

from tavotto.engine import vectoredit as ve

PAGE = {"w": 120, "h": 80}


def A(name, point, off=None):
    a = {"anchor": {"item": {"name": name, "point": point}}}
    if off is not None:
        a["offset_mm"] = list(off)
    return a


def _frame():
    return {"kind": "frame", "name": "frm", "title": "图", "at_mm": [3, 8], "size_mm": [114, 68]}


def _shape(name, at, size, frame="frm", **kw):
    it = {
        "kind": "shape",
        "name": name,
        "shape": "rect",
        "at": at,
        "size_mm": list(size),
        "attach": "nw",
        **kw,
    }
    if frame:
        it["frame"] = frame
    return it


def _text(name, s, at, **kw):
    return {"kind": "text", "name": name, "text": s, "at": at, **kw}


def _first(*extra):
    """先落一批：示意图框 + 目标 `tgt`（画布上显示名「形状 · tgt」）+ 若干别的对象；返回画布对象。"""
    items = [_frame(), _shape("tgt", A("frm", "nw", (50, 30)), (10, 10)), *extra]
    res = ve.propose_memory(
        {"id": "c", "name": "x", "page": dict(PAGE), "objects": []},
        [{"op": "add", "items": items}],
        context={"locale": "zh"},
    )
    assert res["ok"], res.get("errors") or res.get("failed")
    return res["objects"]


def _plan(objs, items):
    return ve.propose_memory(
        {"id": "c", "name": "x", "page": dict(PAGE), "objects": copy.deepcopy(objs)},
        [{"op": "add", "items": items}],
        context={"locale": "zh"},
    )


def _obj(objs, display):
    return next(o for o in objs if o.get("name") == display)


def _box(o):
    return (o["x"], o["y"], o["w"], o["h"])


def _hit(a, b):
    return not (
        a[0] + a[2] <= b[0] + 0.1
        or b[0] + b[2] <= a[0] + 0.1
        or a[1] + a[3] <= b[1] + 0.1
        or b[1] + b[3] <= a[1] + 0.1
    )


def _label(res, s):
    return next(o for o in res["objects"] if o.get("text") == s)


def _deps(res, s):
    t = _label(res, s)
    return set(next(c for c in res["changes"] if c["id"] == t["id"]).get("depends_on") or [])


def _gap(a, b):
    dx = max(a[0] - (b[0] + b[2]), b[0] - (a[0] + a[2]), 0)
    dy = max(a[1] - (b[1] + b[3]), b[1] - (a[1] + a[3]), 0)
    return (dx * dx + dy * dy) ** 0.5


def test_a_cross_batch_label_sits_next_to_its_canvas_target_without_touching_it():
    objs = _first()
    tgt = _obj(objs, "形状 · tgt")
    res = _plan(objs, [_text("t", "标签", A("形状 · tgt", "e"))])
    assert res["ok"], res.get("errors") or res.get("failed")
    t = _box(_label(res, "标签"))
    assert not _hit(t, _box(tgt))  # 不压自己的目标
    assert abs(_gap(t, _box(tgt)) - 1.5) < 0.05  # 同时贴着放：第一档间距 1.5 mm
    assert _deps(res, "标签") == {tgt["id"]}  # 依赖仍指画布对象
    spec = next(e for e in _label(res, "标签")["anchor"]["anchors"] if "item" in e)["item"]
    assert spec["id"] == tgt["id"]  # 持久锚点带画布对象的稳定 id


def test_a_canvas_neighbour_in_the_way_moves_the_label_to_another_side():
    objs = _first(_shape("nb", A("frm", "nw", (61, 28)), (14, 14)))  # 紧贴目标右边
    tgt = _obj(objs, "形状 · tgt")
    nb = _obj(objs, "形状 · nb")
    res = _plan(objs, [_text("t", "标签", A("形状 · tgt", "e"))])
    assert res["ok"], res.get("errors") or res.get("failed")
    t = _box(_label(res, "标签"))
    assert not _hit(t, _box(nb)) and not _hit(t, _box(tgt))
    assert _deps(res, "标签") == {tgt["id"]}


def test_explicit_positions_stay_exactly_where_they_were_written():
    objs = _first()
    tgt = _obj(objs, "形状 · tgt")
    explicit = _plan(objs, [_text("t", "显式", A("形状 · tgt", "e", (0.5, 0)), attach="w")])
    assert abs(_label(explicit, "显式")["x"] - (tgt["x"] + tgt["w"] + 0.5)) < 1e-6
    fixed = _plan(objs, [_text("t", "固定", A("形状 · tgt", "e"), place="fixed")])
    assert abs(_label(fixed, "固定")["x"] - (tgt["x"] + tgt["w"])) < 1e-6  # 贴边零间距，原样
    auto = _plan(objs, [_text("t", "自动", A("形状 · tgt", "e"))])
    assert _label(auto, "自动")["x"] > _label(fixed, "固定")["x"]  # 对照：没写位置的让出了间距


def test_a_canvas_target_boxed_in_on_all_sides_fails_by_name_and_nothing_lands():
    bars = [
        _shape("bar_top", A("frm", "nw", (0, 0)), (114, 29)),
        _shape("bar_bottom", A("frm", "nw", (0, 41)), (114, 27)),
        _shape("bar_left", A("frm", "nw", (0, 29)), (50, 12)),
        _shape("bar_right", A("frm", "nw", (60, 29)), (54, 12)),
    ]
    objs = _first(*bars)
    res = _plan(objs, [_text("t", "挤", A("形状 · tgt", "e"))])
    assert res["ok"] is False and res["errors"][0]["code"] == "label_no_room"
    assert res["errors"][0]["field"].startswith("t>")
    assert not any(o.get("text") == "挤" for o in res.get("objects") or [])


def test_a_group_name_target_puts_the_label_outside_the_group():
    objs = _first(_shape("other", A("frm", "nw", (20, 15)), (8, 8)))
    gid = _obj(objs, "形状 · tgt")["groupId"]
    group = next(iter(_obj(objs, "形状 · tgt")["groupNames"].values()))
    members = [_box(o) for o in objs if o.get("groupId") == gid]
    x0, y0 = min(b[0] for b in members), min(b[1] for b in members)
    x1, y1 = max(b[0] + b[2] for b in members), max(b[1] + b[3] for b in members)
    res = _plan(objs, [_text("t", "组名", A(group, "ne"))])
    assert res["ok"], res.get("errors") or res.get("failed")
    t = _box(_label(res, "组名"))
    assert not _hit(
        t, (x0, y0, x1 - x0, y1 - y0)
    )  # 标签整个落在组的并集框外面（组里的成员 + 外框都在框里）
    assert _deps(res, "组名") == {o["id"] for o in objs if o.get("groupId") == gid}


def test_a_rotated_canvas_target_is_measured_by_its_rotated_extent():
    objs = _first()
    tgt = _obj(objs, "形状 · tgt")
    tgt["w"], tgt["h"], tgt["rotationDeg"] = 20.0, 4.0, 90.0  # 横条转 90° 变成竖条
    cx, cy = tgt["x"] + 10, tgt["y"] + 2
    res = _plan(objs, [_text("t", "转", A("形状 · tgt", "e"))])
    assert res["ok"], res.get("errors") or res.get("failed")
    t = _box(_label(res, "转"))
    assert (
        abs(t[0] - (cx + 2) - 1.5) < 0.05
    )  # 贴在旋转后外接框（宽 4、高 20）的右边 1.5 mm，不是未旋转框（宽 20）的右边


def test_a_label_anchored_on_a_canvas_target_label_follows_that_labels_final_position():
    objs = _first(_shape("nb", A("frm", "nw", (61, 28)), (14, 14)))
    res = _plan(
        objs, [_text("t1", "第一", A("形状 · tgt", "e")), _text("t2", "第二", A("t1", "e"))]
    )
    assert res["ok"], res.get("errors") or res.get("failed")
    t1, t2 = _box(_label(res, "第一")), _box(_label(res, "第二"))
    assert not _hit(t1, t2) and abs(_gap(t1, t2) - 1.5) < 0.05  # 贴着第一个标签的最终框
    assert _deps(res, "第二") == _deps(res, "第一")  # 传递依赖仍指画布对象


def test_a_later_batch_item_with_the_same_name_does_not_make_the_label_use_the_wrong_box():
    # 画布上目标右边紧贴着一个邻居：标签必须按**画布目标**的框让到别处；若误用了本批那个后声明的同名形状（在别处），偏移会算错、标签压到邻居
    objs = _first(_shape("nb", A("frm", "nw", (61, 28)), (14, 14)))
    tgt = _obj(objs, "形状 · tgt")
    nb = _obj(objs, "形状 · nb")
    res = _plan(
        objs,
        [
            _text(
                "t", "先锚", A("形状 · tgt", "e")
            ),  # 此刻本批里还没有「形状 · tgt」：解析到画布对象
            _shape("形状 · tgt", A("t", "e", (4, 0)), (3, 3), frame=None),
        ],
    )
    assert res["ok"], res.get("errors") or res.get("failed")
    t = _box(_label(res, "先锚"))
    assert not _hit(t, _box(tgt)) and not _hit(t, _box(nb))
    assert _deps(res, "先锚") == {tgt["id"]}


def test_the_leader_for_a_canvas_target_resolves_on_the_canvas_and_records_the_dependency():
    block = _shape(
        "blk", A("frm", "nw", (61, 36.2)), (6, 2)
    )  # 压在 e 方向近处文字框的下半，不挡中线
    objs = _first(block)
    tgt = _obj(objs, "形状 · tgt")
    res = _plan(objs, [_text("t", "远", A("形状 · tgt", "e"), place=["e"])])
    assert res["ok"], res.get("errors") or res.get("failed")
    lead = next(
        o
        for o in res["objects"]
        if o.get("type") == "arrow" and o["id"] not in {x["id"] for x in objs}
    )
    assert lead.get("head") == "none"
    ch = next(c for c in res["changes"] if c["id"] == lead["id"])
    assert tgt["id"] in set(ch.get("depends_on") or [])  # 引线也依赖画布目标
    assert not _hit(_box(_label(res, "远")), _box(_obj(objs, "形状 · blk")))
