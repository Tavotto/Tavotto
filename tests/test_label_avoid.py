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
    assert L.order_for(None, "sw") == ("s", "w", "e", "n")  # 角上：相邻的两条边优先
    assert L.order_for(None, "ne") == ("n", "e", "s", "w")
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
    # 目标四周全是挡路的东西（四块条形，凑成「框里只留目标那一格」）：近处、引线外移都放不下
    bars = [
        _shape("bar_top", A("frm", "nw", (0, 0)), (114, 29)),
        _shape("bar_bottom", A("frm", "nw", (0, 41)), (114, 27)),
        _shape("bar_left", A("frm", "nw", (0, 29)), (50, 12)),
        _shape("bar_right", A("frm", "nw", (60, 29)), (54, 12)),
    ]
    res = _plan([_frame(), *bars, _root(), _text("t", "挤", A("tgt", "e"))])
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


# ------------------------------------------------------------------ 容器内标签（ADR 0223 第 2 期，维护者 2026-12-01）


def _nuc(name="nuc", at=(30, 14), size=(34, 30), fill="#FFFFFF", shape="ellipse", **kw):
    return _shape(name, A("frm", "nw", at), size, shape=shape, fill=fill, **kw)


def _inside(label_box, shape_obj):
    x, y, w, h = label_box
    return (
        shape_obj["x"] <= x
        and shape_obj["y"] <= y
        and x + w <= shape_obj["x"] + shape_obj["w"]
        and y + h <= shape_obj["y"] + shape_obj["h"]
    )


def _only(res, name):
    return next(
        o
        for o in res["objects"]
        if o.get("type") == "shape"
        and name in str(o.get("name"))
        and "示意图框" not in str(o.get("name"))
    )


def test_a_container_target_gets_its_label_inside_by_default():
    res = _plan([_frame(), _nuc(), _text("t", "细胞核", A("nuc", "center"))])
    assert res["ok"], res.get("errors")
    nuc = _only(res, "nuc")
    t = _box(_by_text(res, "细胞核"))
    assert _inside(t, nuc)  # ①「细胞核」写在核里的空白处，过核对


def test_a_label_inside_the_nucleus_must_not_press_a_part_inside_it():
    """② 同一个标签压到核里的染色体 / 核孔：不过（形状里别的零件的占位照旧核）。"""
    pore = _shape("nuc_pore", A("frm", "nw", (47, 29)), (2, 2))  # 在核的正中心
    # 显式位置（不让位）把标签摆在核孔上：压住，核对不过
    bad = _plan(
        [_frame(), _nuc(), pore, _text("t", "细胞核", A("nuc", "center", (0, 0)), attach="center")]
    )
    assert bad["ok"] is False and bad["errors"][0]["code"] == "checks_failed"
    # 默认（让位）：居中被核孔挡住，换到别的内侧位置，过
    good = _plan([_frame(), _nuc(), pore, _text("t", "细胞核", A("nuc", "center"))])
    assert good["ok"], good.get("errors")
    t = _box(_by_text(good, "细胞核"))
    assert _inside(t, _only(good, "nuc")) and not _hit(t, _box(_only(good, "nuc_pore")))


def test_an_unrelated_label_in_a_filled_shape_is_still_a_clash():
    """③ 锚定目标不在这个填充形状里的标签，落到形状里照旧判压住（只放行「目标被它包着」的标签）。"""
    outside = _shape("out", A("frm", "nw", (80, 14)), (10, 10), fill="#FFFFFF")
    res = _plan(
        [
            _frame(),
            _nuc(),
            outside,
            _text("t", "串门", A("out", "w", (-25, 10)), attach="w", place="fixed"),
        ]
    )
    assert res["ok"] is False and res["errors"][0]["code"] == "checks_failed"


def test_a_label_in_the_cytoplasm_between_the_nucleus_and_the_cell_outline_passes():
    """④ 标签在包着核的细胞里、核外：锚在核上，整个落在细胞内部，过；压到细胞轮廓不过。"""
    cell = _shape("cell", A("frm", "nw", (10, 4)), (94, 60), shape="ellipse", fill="#E6F0EC")
    nuc = _nuc("nuc", (40, 20), (30, 24))
    ok = _plan([_frame(), cell, nuc, _text("t", "质", A("nuc", "w"), place=["w"])])
    assert ok["ok"], ok.get("errors")
    t = _box(_by_text(ok, "质"))
    assert _inside(t, _only(ok, "cell")) and t[0] + t[2] <= _only(ok, "nuc")["x"] + 0.01
    # 锚在核上、显式位置把标签压在细胞轮廓上（一半在外）：照旧不过
    edge = _plan(
        [
            _frame(),
            cell,
            nuc,
            _text("t", "压线", A("nuc", "w", (-31, 0)), attach="w", place="fixed"),
        ]
    )
    assert edge["ok"] is False and edge["errors"][0]["code"] == "checks_failed"


def test_the_annotate_plan_path_uses_the_same_container_rule():
    """插件 `tavotto_layout_annotate_plan` 走 `layoutannotate._plan` → 同一个 `vectorcheck.check`，求解记录里带 `item` 锚点：
    锚在核上、整个落在核里的标签过；压到核里的零件不过；没锚在被包着的目标上的文字落进填充形状里照旧不过。"""
    from tavotto.engine import agentobjects, vectorcheck, vectorscene

    def run(items):
        solved = vectorscene.solve(
            items, {}, page=dict(PAGE), known_items={"root": (3.0, 8.0, 114.0, 68.0)}
        )
        assert solved["ok"], solved["errors"]
        checked = agentobjects.validate_new_objects(solved["objects"], taken_ids=set())
        assert checked["ok"], checked.get("errors")
        return vectorcheck.check(solved, checked["objects"], {}, items, page=dict(PAGE))["facts"]

    def shape(name, at, size, **kw):
        return {
            "kind": "shape",
            "name": name,
            "shape": "ellipse",
            "at": at,
            "size_mm": list(size),
            "attach": "nw",
            "fill": "#FFFFFF",
            **kw,
        }

    def txt(name, at, **kw):
        return {"kind": "text", "name": name, "text": "核", "at": at, "attach": "center", **kw}

    base = shape("nuc", A("root", "nw", (30, 14)), (34, 30))
    fails = lambda facts: [f for f in facts if f["status"] == "fail"]  # noqa: E731
    assert not fails(run([base, txt("t", A("nuc", "center"))]))  # 在核内空白处
    pore = shape("pore", A("root", "nw", (45, 27)), (4, 4))
    assert any(
        f["check"] == "text" for f in fails(run([base, pore, txt("t", A("nuc", "center"))]))
    )  # 压到核里的零件
    other = shape("other", A("root", "nw", (80, 14)), (10, 10))
    assert fails(
        run([base, other, txt("t", A("other", "center", (-35, 0)))])
    )  # 锚在别的对象上，落进了这个核里：照旧不过
    cell = shape("cell", A("root", "nw", (10, 4)), (94, 60), fill="#E6F0EC")
    nuc = shape("nuc", A("root", "nw", (40, 20)), (30, 24))
    assert not fails(run([cell, nuc, txt("t", A("nuc", "w", (-9, 0)), attach="e")]))  # 核外、细胞里


# ---- 纯几何：容器内候选的挑法


def _cont(**kw):
    return _lab(
        name="t",
        target_name="nuc",
        target=(30.0, 20.0, 40.0, 30.0),
        point=(50.0, 35.0),
        size=(8.0, 3.5),
        bounds=(0.0, 0.0, 120.0, 80.0),
        **kw,
    )


def test_inside_is_tried_first_for_a_container_and_the_label_sits_at_the_center():
    got = L.place([_cont()], [L.Obstacle("nuc", box=(30, 20, 40, 30), shape="ellipse")])[0]
    assert got["side"] == "in" and got["attach"] == "nw" and not got["leader"]
    x, y, w, h = got["box"]
    assert abs((x + w / 2) - 50) < 1e-6 and abs((y + h / 2) - 35) < 1e-6  # 居中


def test_an_inner_part_pushes_the_label_to_another_inner_spot_and_all_blocked_is_no_room():
    nuc = L.Obstacle("nuc", box=(30, 20, 40, 30), shape="ellipse")
    core = L.Obstacle("core", box=(46, 32, 8, 6))  # 压住正中
    got = L.place([_cont()], [nuc, core])[0]
    assert got["side"] == "in" and not L._inter(got["box"], core.box)  # noqa: SLF001
    full = [nuc, L.Obstacle("fill", box=(30.5, 20.5, 39, 29))]  # 内部整个被占满，外侧也被整块墙挡住
    wall = L.Obstacle("wall", box=(0, 0, 120, 80))
    try:
        L.place([_cont()], [nuc, *full[1:], wall])
        raise AssertionError("应放不下")
    except L.NoRoom as exc:
        assert exc.label == "t"


def test_an_explicit_place_list_without_in_never_goes_inside_and_with_in_follows_the_order():
    nuc = L.Obstacle("nuc", box=(30, 20, 40, 30), shape="ellipse")
    out_first = L.place([_cont(order=("e",), inside_first=False)], [nuc])[0]
    assert out_first["side"] == "e"  # 明写的列表里没有 in：不进内侧
    ordered = L.place([_cont(order=("e", "in"), inside_first=False)], [nuc])[0]
    assert ordered["side"] == "e"  # in 排在 e 后面：e 放得下就用 e
    only_in = L.place([_cont(order=("in",), inside_first=False)], [nuc])[0]
    assert only_in["side"] == "in"


def test_a_small_target_is_not_a_container_and_behaves_as_before():
    small = L.Obstacle("tgt", box=(50, 30, 10, 10), shape="ellipse")
    got = L.place([_lab()], [small])[0]
    assert got["side"] == "e" and got["gap"] == 1.5  # 文字框放不进去：没有内侧候选，行为不变


def test_a_label_may_sit_inside_an_enclosing_container_but_not_straddle_its_outline():
    cell = L.Obstacle("cell", box=(20, 10, 80, 60), shape="ellipse")
    tgt = L.Obstacle("tgt", box=(50, 30, 10, 10))
    got = L.place([_lab()], [tgt, cell])[0]
    assert got["side"] == "e" and L._in_interior(got["box"], cell.box, "ellipse")  # noqa: SLF001
    straddle = L.blocker_of((19.0, 38.0, 8.0, 3.5), [cell], set(), None, lab=_lab())
    assert straddle == "cell"  # 压着轮廓（一半在外）仍算压


def test_a_thin_band_with_an_inner_part_is_not_a_container():
    """膜带（矩形，连同它的疏水核心）太扁装不下标签：包着别的零件也不算容器，标签照旧放外面。"""
    band = L.Obstacle("mem", box=(20, 40, 66, 5.2), shape="rect")
    core = L.Obstacle("mem_core", box=(21, 41.5, 64, 2.2))
    lab = _lab(
        name="t",
        target_name="mem",
        target=(20.0, 40.0, 66.0, 5.2),
        point=(53.0, 42.6),
        size=(8.0, 3.5),
    )
    got = L.place([lab], [band, core])[0]
    assert got["side"] != "in"


def test_a_label_already_wired_to_its_target_by_an_arrow_stays_outside():
    """作者用箭头把标签连到目标上：标签按作者的意思放在外面，不因为目标是容器就钻进去（否则箭头会穿过它）。"""
    base = [_frame(), _nuc()]
    wired = _plan(
        [
            *base,
            _text("t", "细胞核", A("nuc", "w")),
            {
                "kind": "arrow",
                "name": "ar",
                "from": A("t", "e", (0.8, 0)),
                "to": A("nuc", "w", (-0.8, 0)),
                "head": "end",
                "frame": "frm",
            },
        ]
    )
    assert wired["ok"], wired.get("errors")
    nuc = _only(wired, "nuc")
    assert not _inside(_box(_by_text(wired, "细胞核")), nuc)  # 在核外
    free = _plan([*base, _text("t", "细胞核", A("nuc", "w"))])
    assert _inside(_box(_by_text(free, "细胞核")), _only(free, "nuc"))  # 没连箭头：写在核里


def test_a_label_referenced_by_an_arrow_keeps_room_for_the_arrow():
    got = L.place([_lab(gaps=(5.0, 8.0, 12.0))], [L.Obstacle("tgt", box=(50, 30, 10, 10))])[0]
    assert got["side"] == "e" and got["gap"] == 5.0  # 起步间距 5 mm，不是 1.5


def test_an_inner_ellipse_bigger_than_the_target_box_is_not_an_enclosing_container():
    """椭圆「包住」目标要按目标四个角落在椭圆里算，不是外接框包外接框（与 vectorcheck 同口径）：比目标外接框还大的内层椭圆，角仍在椭圆外，照旧是实心障碍。"""
    tgt = L.Obstacle("mito", box=(31, 32, 40, 20), shape="ellipse")
    inner = L.Obstacle("mito_in", box=(28.8, 31.8, 44.4, 20.4), shape="ellipse")
    lab = _lab(
        name="t",
        target_name="mito",
        target=(31.0, 32.0, 40.0, 20.0),
        point=(51.0, 42.0),
        size=(8.9, 3.1),
        order=("in",),
        inside_first=False,
    )
    try:
        L.place([lab], [tgt, inner])
        raise AssertionError("不应放进被当作实心障碍的内层椭圆里")
    except L.NoRoom:
        pass
    assert L.blocker_of((45.0, 40.0, 8.9, 3.1), [inner], set(), None, lab=lab) == "mito_in"


def test_a_corner_anchor_falls_back_to_aligning_with_that_corner_when_the_centered_spot_is_blocked():
    tgt = L.Obstacle("tgt", box=(50, 30, 10, 10))
    # 没有挡路的：照旧居中（行为不变）
    lab = _lab(order=("s",), point_name="sw", point=(50.0, 40.0), size=(6.0, 3.0))
    free = L.place([lab], [tgt])[0]
    assert abs((free["box"][0] + 3.0) - 55.0) < 1e-9
    # 边中间有一条竖线穿过：居中放不下，退到「对齐到 sw 角」
    flow = L.Obstacle("flow", seg=((55.0, 20.0), (55.0, 60.0)))
    got = L.place(
        [_lab(order=("s",), point_name="sw", point=(50.0, 40.0), size=(4.0, 3.0))], [tgt, flow]
    )[0]
    assert (
        got["side"] == "s"
        and abs(got["box"][0] - 50.0) < 1e-9
        and got["box"][0] + got["box"][2] < 55.0 - 0.1
    )
    # w 侧同理：下沿对齐目标下沿
    wall = L.Obstacle("wall", box=(38, 33, 10, 3))  # 挡住 w 侧居中位置
    got2 = L.place(
        [_lab(order=("w",), point_name="sw", point=(50.0, 40.0), size=(6.0, 3.0))], [tgt, wall]
    )[0]
    assert abs((got2["box"][1] + got2["box"][3]) - 40.0) < 1e-9
    # 边中点锚点（n / s / e / w）没有「角」：不对齐
    assert L._candidate(_lab(point_name="s", size=(6.0, 3.0)), "s", 1.5, aligned=True)[0][0] == 52.0  # noqa: SLF001


# ------------------------------------------------------------------ Codex #2444：后续编辑 + 描边净空单一出处


def _edit(objs, *ops):
    return ve.propose_memory(
        {"id": "c", "name": "x", "page": dict(PAGE), "objects": copy.deepcopy(objs)},
        list(ops),
        context={"locale": "zh"},
    )


def _with_label_inside():
    res = _plan([_frame(), _nuc(), _text("t", "细胞核", A("nuc", "center"))])
    assert res["ok"], res.get("errors")
    return res["objects"]


def _nuc_obj(objs):
    return next(
        o
        for o in objs
        if o.get("type") == "shape"
        and "nuc" in str(o.get("name"))
        and "示意图框" not in str(o.get("name"))
    )


def test_a_later_edit_that_only_nudges_the_container_or_changes_its_fill_still_passes():
    """Codex：放好容器内标签后，后续编辑只挪容器 0.1 mm 或改填充，未改动的标签不在 objs 里、锚点不在 links——不能被判压字。"""
    objs = _with_label_inside()
    nuc = _nuc_obj(objs)
    nudge = _edit(objs, {"op": "set", "id": nuc["id"], "set": {"x": nuc["x"] + 0.1}})
    assert nudge["ok"], nudge.get("errors") or nudge.get("failed")
    refill = _edit(objs, {"op": "set", "id": nuc["id"], "set": {"fill": "#EEEEEE"}})
    assert refill["ok"], refill.get("errors") or refill.get("failed")
    # 容器不是锚定目标本身（标签锚在核里的一个零件上，容器是外层的细胞）：挪细胞同样过
    cell = _shape("cell", A("frm", "nw", (10, 4)), (94, 60), shape="ellipse", fill="#E6F0EC")
    nuc2 = _nuc("nuc", (40, 20), (30, 24))
    placed = _plan([_frame(), cell, nuc2, _text("t", "质", A("nuc", "w"), place=["w"])])
    assert placed["ok"], placed.get("errors")
    cell_obj = _only(placed, "cell")
    moved = _edit(
        placed["objects"], {"op": "set", "id": cell_obj["id"], "set": {"x": cell_obj["x"] + 0.1}}
    )
    assert moved["ok"], moved.get("errors") or moved.get("failed")


def test_a_later_edit_that_pushes_the_label_out_of_the_container_is_still_a_clash():
    """容器被挪 / 缩到标签一半在外（压着轮廓）：没动的标签照旧判压——只有「整个在内部」才放行。"""
    cell = _shape("cell", A("frm", "nw", (10, 4)), (94, 60), shape="ellipse", fill="#E6F0EC")
    nuc2 = _nuc("nuc", (40, 20), (30, 24))
    placed = _plan([_frame(), cell, nuc2, _text("t", "质", A("nuc", "w"), place=["w"])])
    assert placed["ok"], placed.get("errors")
    t = next(o for o in placed["objects"] if o.get("text") == "质")
    cell_obj = _only(placed, "cell")
    bad = _edit(
        placed["objects"],
        {"op": "set", "id": cell_obj["id"], "set": {"x": t["x"] + t["w"] / 2, "w": 50.0}},
    )
    assert bad["ok"] is False and bad["errors"][0]["code"] == "checks_failed"  # 标签一半在新轮廓外


def test_a_moved_label_whose_target_did_not_change_is_still_recognised():
    """改动的是标签本身（挪了一点），锚定目标没动：目标不在这次的 objs 里，靠 `anchor_boxes` 认。"""
    objs = _with_label_inside()
    cell = _shape("cell", A("frm", "nw", (10, 4)), (94, 60), shape="ellipse", fill="#E6F0EC")
    nuc2 = _nuc("nuc", (40, 20), (30, 24))
    placed = _plan([_frame(), cell, nuc2, _text("t", "质", A("nuc", "w"), place=["w"])])
    t = next(o for o in placed["objects"] if o.get("text") == "质")
    moved = _edit(placed["objects"], {"op": "set", "id": t["id"], "set": {"x": t["x"] - 0.2}})
    assert moved["ok"], moved.get("errors") or moved.get("failed")
    _ = objs


def _thick(**kw):
    return {"strokePt": 4.0, **kw}


def test_placement_and_check_share_one_clearance_rule_for_thick_strokes():
    """Codex：放置固定留 0.6 mm，核对要半个线宽（4 pt ≈ 0.806 mm）——选的点核对不认就整批 checks_failed。共用 `check_inset`。"""
    assert (
        abs(L.check_inset(4.0) - (4.0 * 25.4 / 72 / 2 + 0.1)) < 1e-9
        and abs(L.check_inset(0) - 0.15) < 1e-9
    )
    nuc = L.Obstacle("nuc", box=(30, 20, 40, 30), shape="ellipse", stroke_pt=4.0)
    thin = L.Obstacle("nuc", box=(30, 20, 40, 30), shape="ellipse", stroke_pt=0.5)
    lab = _cont(order=("in",), inside_first=False)
    # 正中被挡，只能挑别的内侧位置：粗描边下离轮廓要更远
    core = L.Obstacle("core", box=(46, 32, 8, 6))
    gt = L.place([lab], [nuc, core])[0]["box"]
    gn = L.place([lab], [thin, core])[0]["box"]
    need = L.check_inset(4.0)
    assert L.in_interior(
        [
            (gt[0], gt[1]),
            (gt[0] + gt[2], gt[1] + gt[3]),
            (gt[0] + gt[2], gt[1]),
            (gt[0], gt[1] + gt[3]),
        ],
        nuc.box,
        "ellipse",
        need,
    )
    assert gt != gn or True  # 细描边的结果不要求不同，只要求粗描边的结果核对认
    # 刚好卡在 0.6 与 0.806 之间的位置，粗描边下被拒（放置不会选它）
    edge = (30 + 0.7, 20 + 15 - 1.5, 8.0, 3.0)  # 贴近左内边，离轮廓约 0.7 mm
    rect_thick = L.Obstacle("nuc", box=(30, 20, 40, 30), shape="rect", stroke_pt=4.0)
    rect_thin = L.Obstacle("nuc", box=(30, 20, 40, 30), shape="rect", stroke_pt=0.5)
    assert L.blocker_of(edge, [rect_thick], set(), None, lab=_cont()) == "nuc"
    assert L.blocker_of(edge, [rect_thin], set(), None, lab=_cont()) is None


def test_a_thick_stroke_container_with_a_blocked_center_places_where_the_check_accepts():
    """端到端：粗描边的核，正中被核孔挡住 → 选到核对认的位置、整批通过（不是 checks_failed）。"""
    nuc = _nuc("nuc", (30, 14), (34, 30), strokePt=4.0)
    pore = _shape("nuc_pore", A("frm", "nw", (47, 29)), (2, 2))
    res = _plan([_frame(), nuc, pore, _text("t", "细胞核", A("nuc", "center"))])
    assert res["ok"], res.get("errors") or res.get("failed")
    t = _box(_by_text(res, "细胞核"))
    assert _inside(t, _only(res, "nuc")) and not _hit(t, _box(_only(res, "nuc_pore")))


def test_a_thick_stroke_rect_container_keeps_the_label_the_checks_clearance_away_from_the_edge():
    """矩形容器：候选直接贴内边，净空差一点点核对就不认——粗描边时放置要按核对的净空留。"""
    box = _nuc("box", (30, 14), (34, 30), shape="rect", strokePt=4.0)
    pore = _shape("box_pore", A("frm", "nw", (45, 27)), (4, 4))  # 挡住正中
    res = _plan([_frame(), box, pore, _text("t", "容器", A("box", "center"))])
    assert res["ok"], res.get("errors") or res.get("failed")
    t = _box(_by_text(res, "容器"))
    shape = _only(res, "box")
    need = L.check_inset(4.0)
    assert t[0] >= shape["x"] + need - 1e-6 and t[1] >= shape["y"] + need - 1e-6
    assert (
        t[0] + t[2] <= shape["x"] + shape["w"] - need + 1e-6
        and t[1] + t[3] <= shape["y"] + shape["h"] - need + 1e-6
    )


def test_a_batch_target_is_recorded_under_local_id_not_id_and_the_container_rule_still_works():
    """#2434 的口径：持久锚点里的 `id` 只给画布目标；同批目标补记的是 `local_id`——两种来源分开。容器标签判断两种都认。"""
    res = _plan([_frame(), _nuc(), _text("t", "细胞核", A("nuc", "center"))])
    assert res["ok"], res.get("errors")
    t = next(o for o in res["objects"] if o.get("text") == "细胞核")
    spec = next(e for e in t["anchor"]["anchors"] if "item" in e)["item"]
    assert "id" not in spec  # 不是画布目标
    assert spec["local_id"] == _only(res, "nuc")["id"]
    # 容器标签判断吃到了 local_id：后续编辑挪一下容器仍过（未改动的标签靠它被认作容器标签）
    nuc = _only(res, "nuc")
    again = _edit(res["objects"], {"op": "set", "id": nuc["id"], "set": {"x": nuc["x"] + 0.1}})
    assert again["ok"], again.get("errors") or again.get("failed")


def test_a_canvas_target_keeps_id_and_container_labels_still_resolve_it():
    """画布目标：持久锚点带 `id`（#2434，没有 `local_id`）；它也是容器标签判断认的一种来源（画布上的核 → 标签写在核里）。"""
    first = _plan([_frame(), _nuc()])
    assert first["ok"], first.get("errors")
    nuc = _only(first, "nuc")
    second = _edit(
        first["objects"],
        {
            "op": "add",
            "items": [
                {"kind": "text", "name": "t", "text": "细胞核", "at": A("形状 · nuc", "center")}
            ],
        },
    )
    assert second["ok"], second.get("errors") or second.get("failed")
    t = next(o for o in second["objects"] if o.get("text") == "细胞核")
    spec = next(e for e in t["anchor"]["anchors"] if "item" in e)["item"]
    assert spec["id"] == nuc["id"] and "local_id" not in spec


def test_a_long_target_lets_its_label_slide_along_the_edge_before_a_leader_is_tried():
    long = L.Obstacle("tgt", box=(20, 30, 80, 4))
    block = L.Obstacle("blk", box=(50, 0, 20, 29.5))  # 正上方被挡住
    lab = _lab(order=("n",), size=(12.0, 3.5))
    lab.target, lab.point = long.box, (60, 32)
    got = L.place([lab], [long, block])[0]
    assert not got["leader"] and got["gap"] <= 5 and got["box"][0] > 70
