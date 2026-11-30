"""ADR 0223 第 2 期先决 ②：锚定标签的让位——锚点管「跟着走」，这里管「不压叠」。

默认参与：文字锚在对象上、没写 `offset_mm` / `attach`；`place: "fixed"` 关掉；`place: [方向…]` 指定优先序；显式位置原样；放不下点名失败、整批不落地。"""

from __future__ import annotations

import copy

from tavotto.engine import labelavoid as L, vectoredit as ve

PAGE = {"w": 120, "h": 80}


def A(name, point, off=None):
    a = {"anchor": {"item": {"name": name, "point": point}}}
    if off is not None:
        a["offset_mm"] = list(off)
    return a


def _frame():
    return {"kind": "frame", "name": "frm", "title": "图", "at_mm": [3, 8], "size_mm": [114, 68]}


def _shape(name, at, size, **kw):
    kw.setdefault("attach", "nw")  # 位置 = 左上角（框内相对毫米），不是中心
    return {
        "kind": "shape",
        "name": name,
        "shape": "rect",
        "at": at,
        "size_mm": list(size),
        "frame": "frm",
        **kw,
    }


def _text(name, s, at, **kw):
    return {"kind": "text", "name": name, "text": s, "at": at, "frame": "frm", **kw}


def _plan(items):
    res = ve.propose_memory(
        {"id": "c", "name": "x", "page": dict(PAGE), "objects": []},
        [{"op": "add", "items": items}],
        context={"locale": "zh"},
    )
    return res


def _by_text(res, s):
    return next(o for o in res["objects"] if o.get("text") == s)


def _box(o):
    return (o["x"], o["y"], o["w"], o["h"])


def _hit(a, b):
    return not (
        a[0] + a[2] <= b[0] + 0.1
        or b[0] + b[2] <= a[0] + 0.1
        or a[1] + a[3] <= b[1] + 0.1
        or b[1] + b[3] <= a[1] + 0.1
    )


def _root(name="tgt", at=(50, 30), size=(10, 10)):
    return _shape(name, A("frm", "nw", at), size)


# ------------------------------------------------------------------ 纯几何


def test_participation_rules():
    item = {"kind": "text", "text": "x", "at": A("a", "e")}
    assert L.participates(item)  # 锚在对象上、没写显式位置：默认参与
    assert not L.participates({**item, "at": A("a", "e", (2, 0))})  # 写了 offset
    assert not L.participates({**item, "attach": "w"})  # 写了 attach
    assert not L.participates({**item, "place": "fixed"})  # 显式关掉
    assert L.participates(
        {**item, "at": A("a", "e", (2, 0)), "place": ["n"]}
    )  # 明写 place 要引擎定
    assert not L.participates(
        {"kind": "text", "text": "x", "at": {"anchor": {"panel": {"id": "P1", "point": "nw"}}}}
    )
    assert not L.participates({"kind": "arrow"})
    assert (
        L.valid_place(["e", "n"])
        and L.valid_place("auto")
        and not L.valid_place(["x"])
        and not L.valid_place([])
    )


def test_order_prefers_the_anchored_side_then_the_default():
    assert L.order_for(None, "n") == ("n", "e", "s", "w")
    assert L.order_for("auto", "center") == ("e", "n", "s", "w")
    assert L.order_for(["w", "s"], "e") == ("w", "s")  # 明写的列表原样，没列到的方向不试


def _lab(**kw):
    base = dict(
        name="t",
        size=(6.0, 3.0),
        target=(50.0, 30.0, 10.0, 10.0),
        target_name="tgt",
        point=(60.0, 35.0),
        order=("e", "n", "s", "w"),
        bounds=(0.0, 0.0, 120.0, 80.0),
    )
    base.update(kw)
    return L.Label(**base)


def test_place_takes_the_first_free_side_and_gap():
    got = L.place([_lab()], [L.Obstacle("tgt", box=(50, 30, 10, 10))])[0]
    assert got["side"] == "e" and got["gap"] == 1.5 and got["attach"] == "w" and not got["leader"]
    assert got["offset_mm"] == [1.5, 0.0]  # 相对锚点 e（60, 35）


def test_place_moves_to_the_next_side_when_one_is_blocked_and_reports_the_order():
    obs = [L.Obstacle("tgt", box=(50, 30, 10, 10)), L.Obstacle("east", box=(61, 28, 20, 14))]
    got = L.place([_lab()], obs)[0]
    assert got["side"] == "n"
    got2 = L.place([_lab(order=("e", "s"))], obs)[0]
    assert got2["side"] == "s"  # 只试明写的方向


def test_a_placed_label_becomes_an_obstacle_for_the_next_one():
    a, b = _lab(name="a"), _lab(name="b")
    got = L.place([a, b], [L.Obstacle("tgt", box=(50, 30, 10, 10))])
    assert got[0]["side"] == "e" and got[1]["side"] != "e"  # 同一个目标的两个标签不叠


def test_leader_outward_when_the_close_positions_are_all_blocked():
    obs = [L.Obstacle("tgt", box=(50, 30, 10, 10))]
    # 一块挡住 e 方向近处位置的东西（压在文字框下半，不挡中线，所以引线能过去）
    block = L.Obstacle("blk", box=(61, 36.0, 6, 2))
    got = L.place([_lab(order=("e",), size=(6.0, 3.5))], obs + [block])[0]
    assert got["leader"] and got["gap"] >= 8 and got["side"] == "e"


def test_a_leader_may_leave_a_container_that_wraps_the_target():
    shell = L.Obstacle("cell", box=(30, 20, 50, 40))  # 目标整个在它里面
    got = L.place(
        [_lab(order=("w",), bounds=(0.0, 0.0, 120.0, 80.0))],
        [L.Obstacle("tgt", box=(50, 30, 10, 10)), shell],
    )[0]
    assert (
        got["leader"] and got["box"][0] + got["box"][2] <= 30 + 0.2
    )  # 文字框在容器外面，引线穿出容器


def test_no_room_names_the_first_blocker_and_the_frame_edge():
    obs = [L.Obstacle("tgt", box=(50, 30, 10, 10)), L.Obstacle("wall", box=(0, 0, 120, 80))]
    try:
        L.place([_lab()], obs)
        raise AssertionError("应放不下")
    except L.NoRoom as exc:
        assert exc.label == "t" and exc.blocker == "wall"
    try:
        L.place([_lab(bounds=(49.0, 29.0, 12.0, 12.0))], [L.Obstacle("tgt", box=(50, 30, 10, 10))])
        raise AssertionError("应放不下")
    except L.NoRoom as exc:
        assert exc.blocker == "框外"


def test_an_arrow_that_references_the_label_is_not_an_obstacle_for_it_but_is_for_others():
    arrow = L.Obstacle("ar", seg=((61.0, 35.0), (70.0, 35.0)), refs=frozenset({"t"}))
    own = L.place([_lab(skip={"t"})], [L.Obstacle("tgt", box=(50, 30, 10, 10)), arrow])[0]
    assert own["side"] == "e"  # 自己的箭头挨着无妨
    other = L.place([_lab(name="u")], [L.Obstacle("tgt", box=(50, 30, 10, 10)), arrow])[0]
    assert other["side"] != "e"  # 别人的箭头挡路


# ------------------------------------------------------------------ 经 `add` 落地


def test_an_unplaced_anchored_label_is_moved_off_a_neighbour_and_never_overlaps():
    items = [
        _frame(),
        _root(),
        _shape("neighbour", A("frm", "nw", (62, 28)), (20, 14)),  # 紧贴目标右边：默认的 e 位置被占
        _text("t", "标签", A("tgt", "e")),
    ]
    res = _plan(items)
    assert res["ok"], res.get("errors")
    t = _by_text(res, "标签")
    assert not any(
        _hit(_box(t), _box(o))
        for o in res["objects"]
        if o.get("type") == "shape" and not o.get("name", "").startswith("示意图框")
    )


def test_perturbation_a_bigger_target_pushes_the_label_out_instead_of_overlapping():
    for w in (10, 14, 18):  # 目标变宽后，右边那个邻居离它更近
        items = [
            _frame(),
            _root(size=(w, 10)),
            _shape("nb", A("frm", "nw", (66, 28)), (14, 14)),
            _text("t", "标签", A("tgt", "e")),
        ]
        res = _plan(items)
        assert res["ok"], (w, res.get("errors"))
        t = _by_text(res, "标签")
        assert not any(
            _hit(_box(t), _box(o))
            for o in res["objects"]
            if o.get("type") == "shape" and "示意图框" not in str(o.get("name"))
        )


def test_fixed_and_explicit_positions_are_left_alone():
    base = [_frame(), _root()]
    fixed = _plan([*base, _text("t", "固定", A("tgt", "e"), place="fixed")])
    free = _plan([*base, _text("t", "自动", A("tgt", "e"))])
    tgt = next(o for o in fixed["objects"] if o.get("type") == "shape" and abs(o["w"] - 10) < 1e-6)
    assert (
        abs(_by_text(fixed, "固定")["x"] - (tgt["x"] + tgt["w"])) < 1e-6
    )  # fixed：贴边零间距，原样
    assert _by_text(free, "自动")["x"] > _by_text(fixed, "固定")["x"]  # 自动：让出了间距
    explicit = _plan([*base, _text("t", "显式", A("tgt", "e", (0.5, 0)))])
    assert (
        abs(_by_text(explicit, "显式")["x"] - (tgt["x"] + tgt["w"] + 0.5)) < 1e-6
    )  # 写了 offset：不动


def test_place_list_sets_the_priority_order():
    res = _plan([_frame(), _root(), _text("t", "上", A("tgt", "e"), place=["n", "e"])])
    assert res["ok"], res.get("errors")
    t = _by_text(res, "上")
    tgt = next(o for o in res["objects"] if o.get("type") == "shape" and abs(o["w"] - 10) < 1e-6)
    assert t["y"] + t["h"] <= tgt["y"] + 0.01  # 放在目标上方


def test_a_leader_line_is_added_when_only_an_outward_position_fits():
    block = _shape(
        "blk", A("frm", "nw", (61, 36.2)), (6, 2)
    )  # 压在 e 方向近处文字框的下半，不挡中线
    res = _plan([_frame(), _root(), block, _text("t", "远", A("tgt", "e"), place=["e"])])
    assert res["ok"], res.get("errors")
    assert any(o.get("type") == "arrow" and o.get("head") == "none" for o in res["objects"])  # 引线


def test_no_room_fails_by_name_and_nothing_lands():
    wall = [_shape("wall", A("frm", "nw", (0, 0)), (114, 68))]
    res = _plan([_frame(), *wall, _root(), _text("t", "挤", A("tgt", "e"))])
    assert res["ok"] is False and res["errors"][0]["code"] == "label_no_room"
    assert res["errors"][0]["field"].startswith("t>")
    assert not any(o.get("text") == "挤" for o in res.get("objects") or [])


def test_place_on_a_non_item_anchor_or_with_a_bad_value_is_bad_item():
    bad_value = _plan([_frame(), _root(), _text("t", "x", A("tgt", "e"), place=["up"])])
    assert bad_value["ok"] is False and bad_value["errors"][0]["code"] == "bad_item"
    panel = _text("t", "x", {"anchor": {"panel": {"id": "P1", "point": "nw"}}}, place="auto")
    assert _plan([_frame(), panel])["ok"] is False


def test_an_arrow_anchored_on_a_moved_label_follows_it_and_the_checks_still_pass():
    items = [
        _frame(),
        _root(),
        _shape("nb", A("frm", "nw", (61.5, 29)), (14, 12)),
        _text("t", "标签", A("tgt", "e")),
        {
            "kind": "arrow",
            "name": "ar",
            "from": A("t", "s", (0, 0.8)),
            "to": A("tgt", "n", (0, -0.8)),
            "head": "end",
            "frame": "frm",
        },
    ]
    res = _plan(items)
    assert res["ok"], res.get("errors")
    t = _by_text(res, "标签")
    ar = next(o for o in res["objects"] if o.get("type") == "arrow")
    sx = ar["x"] + ar["start"]["rx"] * ar["w"]
    assert (
        abs(sx - (t["x"] + t["w"] / 2)) < 1e-6
    )  # 箭头起点仍在标签下边的中点（标签挪到哪，箭头跟到哪）


# ------------------------------------------------------------------ Codex #2435


def _plan_on(objects, items):
    return ve.propose_memory(
        {"id": "c", "name": "x", "page": dict(PAGE), "objects": copy.deepcopy(objects)},
        [{"op": "add", "items": items}],
        context={"locale": "zh"},
    )


def _arrow_obj(oid, x, y, w, h, deg=0.0):
    o = {"id": oid, "type": "arrow", "name": oid, "x": x, "y": y, "w": w, "h": h, "start": {"rx": 0.0, "ry": 0.0}, "end": {"rx": 1.0, "ry": 1.0}, "strokePt": 0.75, "color": "#000000", "head": "end"}  # fmt: skip
    if deg:
        o["rotationDeg"] = deg
    return o


def _seg_hits_box(p, q, b, n=400):
    for k in range(n + 1):
        t = k / n
        x, y = p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t
        if b[0] <= x <= b[0] + b[2] and b[1] <= y <= b[1] + b[3]:
            return True
    return False


def test_a_rotated_existing_arrow_is_an_obstacle_at_its_visible_position():
    """画布已有箭头带 rotationDeg：障碍线段要用渲染几何（端点绕中心旋转后），否则标签会横穿看得见的箭头。"""
    # 竖直箭头（w=0, h=12）立在目标右边很远处；转 90° 后变成横在目标右侧的水平线（x 69..81, y 43），正好挡住 e 方向的近处位置
    cx, cy = 75.0, 43.0
    rot = _arrow_obj("a_rot", cx, cy - 6, 0.0, 12.0, deg=90.0)
    unrot = _arrow_obj("a_flat", cx, cy - 6, 0.0, 12.0)
    items = [_frame(), _root(), _text("t", "标签", A("tgt", "e"))]
    res_rot = _plan_on([rot], items)
    res_flat = _plan_on([unrot], items)
    assert res_rot["ok"] and res_flat["ok"], (res_rot.get("errors"), res_flat.get("errors"))
    t_rot, t_flat = _box(_by_text(res_rot, "标签")), _box(_by_text(res_flat, "标签"))
    seg = ((cx - 6, cy), (cx + 6, cy))  # 旋转后看得见的那条线
    assert not _seg_hits_box(seg[0], seg[1], t_rot)  # 标签没有横穿它
    assert (
        _seg_hits_box(seg[0], seg[1], t_flat) is False or t_flat[0] < 69
    )  # 对照：没转的箭头不挡这个位置，标签仍贴在 e 边


def test_a_label_anchored_on_another_moving_label_follows_the_final_position_of_its_target():
    items = [
        _frame(),
        _root(),
        _shape("nb", A("frm", "nw", (61.5, 29)), (14, 12)),  # 挡住目标右边：t1 要让到别处
        _text("t1", "第一", A("tgt", "e")),
        _text("t2", "第二", A("t1", "e")),  # 锚在另一个会移动的标签上
    ]
    res = _plan(items)
    assert res["ok"], res.get("errors")
    t1, t2 = _box(_by_text(res, "第一")), _box(_by_text(res, "第二"))
    assert not _hit(t1, t2)  # 不挤进彼此的位置
    shapes = [
        _box(o)
        for o in res["objects"]
        if o.get("type") == "shape" and "示意图框" not in str(o.get("name"))
    ]
    assert not any(_hit(t2, b) for b in shapes)
    dx = max(t1[0] - (t2[0] + t2[2]), t2[0] - (t1[0] + t1[2]), 0)
    dy = max(t1[1] - (t2[1] + t2[3]), t2[1] - (t1[1] + t1[3]), 0)
    # 目标标签挪走后，依赖它的标签贴着目标的**最终**框放（第一档间距 1.5 mm），不是贴着它出发时的位置
    assert abs((dx**2 + dy**2) ** 0.5 - 1.5) < 0.05
