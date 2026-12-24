"""全局样式变量（ADR 0223 §五 第 3 期 3a）：角色 token、写入时解析 + 记引用、改变量重写引用它的对象（含「被手改过就不冲掉」的护栏）。

纯函数在 `engine/styletokens`；写入 / 改变量走真排版文件 + 插件 `call_tool`（无子图，不起 Chrome），与 `test_layout_render.py` 同一套夹具。"""

from __future__ import annotations

import copy

import pytest

import test_layout_render as _lr
from tavotto.engine import (
    drawingsession as ds,
    layoutannotate as la,
    styletokens as st,
    vectoredit as ve,
)

project = _lr.project  # 夹具复用（同一份最小排版、同一个插件 call_tool）
tool = _lr.tool

EFF = st.effective(None)


# ------------------------------------------------------------------ 纯函数：表、校验、展开


def test_the_default_table_is_palette_c_on_a_white_canvas_with_neutral_greys():
    assert EFF["canvas"] == "#FFFFFF"
    assert (
        EFF["roles.membrane_protein.fill"] == "#91B5CF"
        and EFF["roles.membrane_protein.line"] == "#004D84"
    )
    assert EFF["stroke.thin"] == 0.6 and EFF["stroke.bold"] == 1.5
    # 中性色无色偏（R == G == B）：不要暖色
    for k in ("text.color", "text.muted", "arrow.line", "container.line", "canvas"):
        c = EFF[k].lstrip("#")
        assert c[0:2] == c[2:4] == c[4:6], k


def test_the_gray_preset_only_overrides_what_differs_and_the_canvas_values_sit_on_top():
    gray = st.effective({"preset": "gray"})
    assert (
        gray["roles.membrane_protein.fill"] == "#CFCFCF" and gray["stroke.normal"] == 0.85
    )  # 线宽沿用缺省
    mix = st.effective({"preset": "gray", "values": {"roles.accent.fill": "#112233"}})
    assert mix["roles.accent.fill"] == "#112233" and mix["roles.soluble.fill"] == "#F2F2F2"


def test_bad_canvas_values_are_ignored_never_fatal():
    raw = {
        "preset": "neon",
        "values": {"roles.accent.fill": "red", "nope": 1, "stroke.bold": 99, "stroke.thin": 1.0},
    }
    assert st.clean_overrides(raw) == {"values": {"stroke.thin": 1.0}}
    assert st.effective("not a dict") == EFF and st.effective(None) == EFF


def test_check_value_names_the_path_and_kind():
    st.check_value("roles.accent.fill", "#AABBCC")
    st.check_value("stroke.normal", 1)
    st.check_value("text.family", "serif")
    for path, v in (
        ("roles.accent.fill", "#abc"),
        ("stroke.normal", True),
        ("text.family", "comic"),
        ("fill.alpha", 2),
    ):
        with pytest.raises(st.TokenError) as e:
            st.check_value(path, v)
        assert e.value.code == "bad_value" and e.value.field == path
    with pytest.raises(st.TokenError) as e:
        st.check_value("roles.nope.fill", "#AABBCC")
    assert e.value.code == "unknown_token"


def test_role_expands_to_fill_line_and_stroke_and_literals_beat_it():
    it, refs = st.expand(
        {"kind": "shape", "name": "a", "role": "membrane_protein", "color": "#000000"}, EFF
    )
    assert (
        "role" not in it
        and it["fill"] == "#91B5CF"
        and it["strokePt"] == 0.85
        and it["color"] == "#000000"
    )
    assert set(refs) == {"fill", "strokePt"}  # 直接写的 color 压过 role，不记引用
    assert refs["fill"] == {"ref": "roles.membrane_protein.fill", "v": "#91B5CF"}
    txt, trefs = st.expand({"kind": "text", "name": "t", "text": "x", "role": "text.muted"}, EFF)
    assert txt["color"] == "#5E5E5E" and set(trefs) == {"color"}
    arr, arefs = st.expand({"kind": "arrow", "name": "w", "role": "arrow"}, EFF)
    assert (
        arr["color"] == "#2B2B2B" and arr["strokePt"] == 1.5 and set(arefs) == {"color", "strokePt"}
    )


def test_a_literal_next_to_a_ref_in_style_moves_to_the_top_level():
    it, refs = st.expand(
        {
            "kind": "shape",
            "name": "g",
            "style": {"fill": {"ref": "roles.accent.fill"}, "strokePt": 2},
        },
        EFF,
    )
    assert "style" not in it and it["fill"] == "#DA7452" and it["strokePt"] == 2
    assert set(refs) == {"fill"}


def test_bad_roles_refs_and_double_writes_are_named():
    cases = [
        ({"kind": "shape", "role": "nope"}, "unknown_role"),
        ({"kind": "shape", "style": {"fill": {"ref": "roles.nope.fill"}}}, "unknown_token"),
        (
            {"kind": "shape", "style": {"fill": {"ref": "stroke.normal"}}},
            "bad_ref",
        ),  # 颜色字段引用了线宽变量
        ({"kind": "shape", "style": {"strokePt": {"ref": "canvas"}}}, "bad_ref"),
        ({"kind": "shape", "style": {"zIndex": {"ref": "canvas"}}}, "bad_ref"),
        (
            {"kind": "shape", "fill": "#000000", "style": {"fill": {"ref": "canvas"}}},
            "bad_ref",
        ),  # 字面值与引用同写
        ({"kind": "text", "role": "membrane_protein2"}, "unknown_role"),
    ]
    for item, code in cases:
        with pytest.raises(st.TokenError) as e:
            st.expand(item, EFF)
        assert e.value.code == code, item
    same, none = st.expand({"kind": "frame", "name": "f"}, EFF)  # 框 / 图 …不展开，原样回
    assert same == {"kind": "frame", "name": "f"} and none == {}


def _obj(oid, **kw):
    return {"id": oid, "type": "shape", **kw}


def test_changing_a_token_rewrites_only_untouched_literals_and_disconnects_hand_edits():
    new = st.effective({"values": {"roles.accent.fill": "#112233"}})
    a = _obj("a", fill="#DA7452", styleRefs={"fill": {"ref": "roles.accent.fill", "v": "#DA7452"}})
    b = _obj(
        "b", fill="#FFFFFF", styleRefs={"fill": {"ref": "roles.accent.fill", "v": "#DA7452"}}
    )  # 被手改过
    c = _obj(
        "c", fill="#DA7452", styleRefs={"fill": {"ref": "roles.soluble.fill", "v": "#FFEBF4"}}
    )  # 引用别的 token（没变）
    d = _obj("d", fill="#DA7452")  # 没有引用
    rep = st.apply_token_change([a, b, c, d], EFF, new)
    assert a["fill"] == "#112233" and a["styleRefs"]["fill"] == {
        "ref": "roles.accent.fill",
        "v": "#112233",
    }
    assert b["fill"] == "#FFFFFF" and "styleRefs" not in b  # 保留手改的值并断开
    assert c["fill"] == "#DA7452" and "styleRefs" in c and d["fill"] == "#DA7452"
    assert rep["rewritten"] == 1 and rep["kept"] == [{"id": "b", "field": "fill"}]
    assert rep["changes"] == [{"id": "a", "field": "fill", "before": "#DA7452", "after": "#112233"}]


# ------------------------------------------------------------------ 写入 / 改变量（真排版文件 + 插件工具）


def _roles_items(title="丙", at=(5, 45)):
    """一个示意图框 + 一个 accent 角色的形状 + 一个 text 角色的文字（形状 / 文字都不写颜色）。"""
    f, s, t = _lr._items(title, at)
    for k in ("fill", "color"):
        s.pop(k)
    s["role"] = "accent"
    t["role"] = "text"
    return [f, s, t]


def _plan(tool, ops):
    ds.reset()  # 这里验的是样式变量，不是绘图会话额度（6 轮 / 2 次写入）：每次调用前清账本
    scene = tool("tavotto_layout_scene")["structuredContent"]
    return tool("tavotto_layout_edit_plan", ops=ops, base_revision=scene["base_revision"]), scene[
        "base_revision"
    ]


def _apply(tool, ops):
    plan, rev = _plan(tool, ops)
    ds.reset()
    sc = plan["structuredContent"]
    assert sc["ok"], sc.get("errors") or sc.get("failed")
    return tool(
        "tavotto_layout_edit_apply", ops=ops, base_revision=rev, echo_digest=sc["echo_digest"]
    )["structuredContent"]


def _doc_objects(project):
    return {
        o["name"] if o.get("name") else o["id"]: o
        for o in la.open_layout(project, "组图").doc["canvases"][0]["objects"]
    }


def _accent_shape(project):
    """accent 角色的形状（外框线也是带引用的形状——它只引用线色 / 线宽，没有 fill 引用）。"""
    return next(o for o in _by_type(project, "shape") if "fill" in (o.get("styleRefs") or {}))


def _by_type(project, type_):
    return [
        o
        for o in la.open_layout(project, "组图").doc["canvases"][0]["objects"]
        if o.get("type") == type_
    ]


def test_add_with_a_role_writes_literals_plus_style_refs_and_nothing_for_old_style_objects(
    tool, project
):
    done = _apply(tool, [{"op": "add", "items": _roles_items()}])
    assert done["written"]
    shape = _accent_shape(project)
    assert shape["fill"] == "#DA7452" and shape["color"] == "#752415" and shape["strokePt"] == 0.85
    assert shape["styleRefs"] == {
        "fill": {"ref": "roles.accent.fill", "v": "#DA7452"},
        "color": {"ref": "roles.accent.line", "v": "#752415"},
        "strokePt": {"ref": "roles.accent.stroke", "v": 0.85},
    }
    text = next(o for o in _by_type(project, "text") if o.get("styleRefs"))
    assert text["color"] == "#1F1F1F" and set(text["styleRefs"]) == {"color"}
    # 已有的 / 没写 role 的对象一个字都没变（旧文档语义）
    others = [o for o in _by_type(project, "shape") if not o.get("styleRefs")]
    assert others and all("styleRefs" not in o for o in others)
    doc = la.open_layout(project, "组图").doc["canvases"][0]
    assert "styleTokens" not in doc  # 没改过变量：画布上不多任何字段


def test_set_tokens_rewrites_every_referencing_object_in_one_write_and_one_undo_restores_it_all(
    tool, project
):
    _apply(tool, [{"op": "add", "items": _roles_items()}])
    before = la.open_layout(project, "组图").revision
    done = _apply(
        tool,
        [{"op": "set_tokens", "tokens": {"roles.accent.fill": "#112233", "text.color": "#202020"}}],
    )
    assert done["written"] and done["plan"]["style_tokens"] == {
        "values": {"roles.accent.fill": "#112233", "text.color": "#202020"}
    }
    lay = la.open_layout(project, "组图")
    assert lay.doc["canvases"][0]["styleTokens"] == {
        "values": {"roles.accent.fill": "#112233", "text.color": "#202020"}
    }
    shape = _accent_shape(project)
    text = next(o for o in _by_type(project, "text") if o.get("styleRefs"))
    assert (
        shape["fill"] == "#112233" and shape["color"] == "#752415"
    )  # 只有引用了变了的变量的字段变
    assert shape["styleRefs"]["fill"]["v"] == "#112233" and text["color"] == "#202020"
    echo = " ".join(done["plan"]["echo"])
    assert "roles.accent.fill" in echo and "跟着变" in echo
    # 一次修改 = 一次写入、一个 undo_token：撤一次回到改变量之前（连画布上的 styleTokens 一起）
    la.undo(project, "组图", done["undo_token"])
    assert la.open_layout(project, "组图").revision == before
    assert "styleTokens" not in la.open_layout(project, "组图").doc["canvases"][0]


def test_tokens_set_earlier_apply_to_later_adds_and_reset_goes_back_to_the_default(tool, project):
    _apply(tool, [{"op": "set_tokens", "tokens": {"roles.accent.fill": "#112233"}}])
    _apply(tool, [{"op": "add", "items": _roles_items()}])
    shape = _accent_shape(project)
    assert shape["fill"] == "#112233"  # 新对象按画布上改过的值落
    done = _apply(tool, [{"op": "set_tokens", "reset": ["roles.accent.fill"]}])
    assert done["plan"]["style_tokens"] is None  # 全回缺省：画布上去掉字段
    assert "styleTokens" not in la.open_layout(project, "组图").doc["canvases"][0]
    shape = _accent_shape(project)
    assert shape["fill"] == "#DA7452"


def test_the_gray_preset_switches_the_whole_figure(tool, project):
    _apply(tool, [{"op": "add", "items": _roles_items()}])
    _apply(tool, [{"op": "set_tokens", "preset": "gray"}])
    shape = _accent_shape(project)
    assert (shape["fill"], shape["color"]) == ("#9A9A9A", "#1A1A1A") and shape["strokePt"] == 0.85
    assert la.open_layout(project, "组图").doc["canvases"][0]["styleTokens"] == {"preset": "gray"}


def test_a_literal_changed_behind_our_back_is_kept_and_disconnected_not_overwritten(tool, project):
    """旧版本 App / 别的编辑路径直接改了字面值、不会断开 styleRefs：之后改变量不能把用户手改的值冲掉。"""
    _apply(tool, [{"op": "add", "items": _roles_items()}])
    lay = la.open_layout(project, "组图")

    def hand_edit(c):
        for o in c["objects"]:
            if "fill" in (o.get("styleRefs") or {}):
                if o["type"] == "shape":
                    o["fill"] = "#00FF00"  # 旧版本里用户把填充改成绿色（styleRefs 原封不动）

    la.write_canvas(project, "组图", lay, None, hand_edit)
    done = _apply(
        tool,
        [{"op": "set_tokens", "tokens": {"roles.accent.fill": "#112233", "text.color": "#202020"}}],
    )
    shape = next(o for o in _by_type(project, "shape") if o.get("fill") == "#00FF00")
    assert shape["fill"] == "#00FF00"  # 手改的值还在
    assert "fill" not in shape.get("styleRefs", {})  # 这个字段断开了
    assert set(shape.get("styleRefs", {})) == {"color", "strokePt"}  # 没被手改的字段仍跟着变量走
    text = next(o for o in _by_type(project, "text") if o.get("styleRefs"))
    assert text["color"] == "#202020"  # 没被手改的对象照常变
    assert done["plan"]["tokens_kept"] == [{"id": shape["id"], "field": "fill"}]
    assert "1 处因为被手动改过而保留" in " ".join(done["plan"]["echo"])


def test_unchanged_tokens_do_not_touch_hand_edited_objects(tool, project):
    """护栏只对「变量真的变了」的引用生效：改别的变量，手改过的对象连引用记录都原样不动。"""
    _apply(tool, [{"op": "add", "items": _roles_items()}])
    lay = la.open_layout(project, "组图")
    la.write_canvas(
        project,
        "组图",
        lay,
        None,
        lambda c: [
            o.update(fill="#00FF00")
            for o in c["objects"]
            if o.get("styleRefs") and o["type"] == "shape"
        ],
    )
    before = copy.deepcopy(_accent_shape(project))
    _apply(tool, [{"op": "set_tokens", "tokens": {"roles.organelle.fill": "#112233"}}])
    after = _accent_shape(project)
    assert after == before


def test_set_on_a_bound_field_disconnects_and_ref_value_rebinds(tool, project):
    _apply(tool, [{"op": "add", "items": _roles_items()}])
    shape = _accent_shape(project)
    _apply(tool, [{"op": "set", "id": shape["id"], "set": {"fill": "#00FF00"}}])
    shape = next(o for o in _by_type(project, "shape") if o["id"] == shape["id"])
    assert (
        shape["fill"] == "#00FF00"
        and "fill" not in shape["styleRefs"]
        and "color" in shape["styleRefs"]
    )
    done = _apply(
        tool, [{"op": "set", "id": shape["id"], "set": {"fill": {"ref": "roles.soluble.fill"}}}]
    )
    shape = next(o for o in _by_type(project, "shape") if o["id"] == shape["id"])
    assert shape["fill"] == "#FFEBF4" and shape["styleRefs"]["fill"] == {
        "ref": "roles.soluble.fill",
        "v": "#FFEBF4",
    }
    assert "roles.soluble.fill" in " ".join(done["plan"]["echo"])
    # 引用只能挂在对得上的字段上
    plan, _ = _plan(
        tool, [{"op": "set", "id": shape["id"], "set": {"strokePt": {"ref": "canvas"}}}]
    )
    assert plan["structuredContent"]["errors"][0]["code"] == "bad_ref"


def test_errors_are_structured_and_name_the_offender(tool, project):
    def err(ops):
        plan, _ = _plan(tool, ops)
        e = plan["structuredContent"]["errors"][0]
        return e["code"], e.get("field")

    items = _roles_items()
    items[1]["role"] = "nope"
    assert err([{"op": "add", "items": items}]) == ("unknown_role", "nope")
    items = _roles_items()
    items[1]["style"] = {"fill": {"ref": "roles.nope.fill"}}
    assert err([{"op": "add", "items": items}]) == ("unknown_token", "roles.nope.fill")
    assert err([{"op": "set_tokens", "tokens": {"roles.accent.fill": "red"}}])[0] == "bad_value"
    assert (
        err([{"op": "set_tokens", "tokens": {"roles.nope.fill": "#111111"}}])[0] == "unknown_token"
    )
    assert err([{"op": "set_tokens", "preset": "neon"}])[0] == "bad_value"
    assert err([{"op": "set_tokens"}])[0] == "bad_op"
    assert err([{"op": "set_tokens", "reset": ["nope"]}])[0] == "unknown_token"


def test_the_desktop_memory_path_never_takes_set_tokens_but_resolves_roles(tool, project):
    canvas = la.open_layout(project, "组图").doc["canvases"][0]
    out = ve.propose_memory(
        canvas, [{"op": "set_tokens", "tokens": {"roles.accent.fill": "#112233"}}]
    )
    assert (
        not out["ok"]
        and out["errors"][0]["code"] == "bad_op"
        and out["errors"][0]["field"] == "set_tokens"
    )
    ok = ve.propose_memory(canvas, [{"op": "add", "items": _roles_items()}])
    assert ok["ok"]
    assert any(o.get("styleRefs") for o in ok["objects"])  # 角色照常解析（改图助手也能写引用）


def test_agent_additions_reports_the_changed_tokens_so_the_desktop_can_merge_them(tool, project):
    base = la.open_layout(project, "组图").revision
    _apply(tool, [{"op": "set_tokens", "tokens": {"roles.accent.fill": "#112233"}}])
    got = la.agent_additions(project, "组图", base)
    assert got is not None
    diff = got["canvases"][0]
    assert diff["style_tokens"] == {
        "before": None,
        "after": {"values": {"roles.accent.fill": "#112233"}},
    }
    assert (
        not diff["added"] and not diff["changed"]
    )  # 没有对象引用它：只有变量本身变了，也算一次可并的改动


def test_references_do_not_leak_from_one_add_to_a_later_add_with_the_same_item_name(tool, project):
    """Codex P1：`refmap` 曾跨 add 残留——第二个 add 里同名条目写了字面值 fill，却继承了第一个的 role 引用。"""
    second_item = {
        "kind": "shape",
        "name": "red",  # 与第一个 add 里的形状同名
        "shape": "rect",
        "at": {"anchor": {"item": {"name": "示意图框 · 丙", "point": "nw"}}, "offset_mm": [2, 20]},
        "size_mm": [4, 4],
        "attach": "nw",
        "fill": "#00FF00",
        "color": "#000000",
    }
    ops = [{"op": "add", "items": _roles_items()}, {"op": "add", "items": [second_item]}]
    plan, _ = _plan(tool, ops)
    sc = plan["structuredContent"]
    assert sc["ok"], sc.get("errors") or sc.get("failed")
    first, second = [
        o for o in sc["changed"] if o["type"] == "shape" and o.get("name") != "示意图框 · 丙"
    ][:2]
    assert first["styleRefs"]["fill"]["ref"] == "roles.accent.fill"
    assert second["fill"] == "#00FF00" and "fill" not in (second.get("styleRefs") or {})
    # 改变量不能动第二个（它的 fill 是字面值）
    again = ve.apply_ops(
        [first, second], [{"op": "set_tokens", "tokens": {"roles.accent.fill": "#112233"}}]
    )
    by_id = {o["id"]: o for o in again["objects"]}
    assert by_id[second["id"]]["fill"] == "#00FF00" and by_id[first["id"]]["fill"] == "#112233"


# ------------------------------------------------------------------ 3b：示意图框 / 容器角色、框级覆盖

FRAME = "示意图框 · 丙"


def _frame_outline(project):
    return next(o for o in _by_type(project, "shape") if o.get("name") == FRAME)


def test_a_frame_outline_is_a_container_bound_to_the_tokens_and_its_fill_stays_unpainted(
    tool, project
):
    _apply(tool, [{"op": "add", "items": _roles_items()}])
    box = _frame_outline(project)
    assert (box["color"], box["strokePt"]) == ("#8C8C8C", 0.75) and box.get(
        "fill"
    ) is None  # 不涂底：外观与以前一致（色去暖）
    assert box["styleRefs"] == {
        "color": {"ref": "container.line", "v": "#8C8C8C"},
        "strokePt": {"ref": "container.stroke", "v": 0.75},
    }
    _apply(
        tool,
        [{"op": "set_tokens", "tokens": {"container.line": "#445566", "container.stroke": 1.0}}],
    )
    box = _frame_outline(project)
    assert (box["color"], box["strokePt"]) == ("#445566", 1.0)


def test_frame_literals_beat_the_container_role_and_a_fill_ref_is_taken(tool, project):
    items = _roles_items()
    items[0]["color"] = "#123456"  # 直接写的线色压过缺省角色
    items[0]["style"] = {"fill": {"ref": "container.fill"}}  # 要涂底就明说
    _apply(tool, [{"op": "add", "items": items}])
    box = _frame_outline(project)
    assert box["color"] == "#123456" and box["fill"] == "#FFFFFF"
    assert set(box["styleRefs"]) == {"strokePt", "fill"}  # 线色是字面值，不记引用


def test_container_role_on_shapes_and_the_frame_only_takes_container(tool, project):
    items = _roles_items()
    items[1]["role"] = "container"
    _apply(tool, [{"op": "add", "items": items}])
    red = next(
        o
        for o in _by_type(project, "shape")
        if o.get("name") == "形状 · red" and o["fill"] == "#FFFFFF"
    )
    assert (red["fill"], red["color"], red["strokePt"]) == ("#FFFFFF", "#8C8C8C", 0.75)
    bad = _roles_items()
    bad[0]["role"] = "membrane"
    plan, _ = _plan(tool, [{"op": "add", "items": bad}])
    assert plan["structuredContent"]["errors"][0]["code"] == "unknown_role"
    bad = _roles_items()
    bad[2]["role"] = "container"  # 文字没有 container
    plan, _ = _plan(tool, [{"op": "add", "items": bad}])
    assert plan["structuredContent"]["errors"][0]["code"] == "unknown_role"


def _scoped_items(frame_tokens):
    items = _roles_items("丁", (60, 5))
    items[0]["tokens"] = frame_tokens
    return items


def test_a_frame_can_carry_its_own_tokens_that_win_inside_it_only(tool, project):
    """这一幅按另一套样式：框里的 accent 形状用框级值；框外（同一画布）的仍按画布级。"""
    outside = {
        "kind": "shape",
        "name": "out",
        "shape": "rect",
        "at": {"anchor": {"item": {"name": "frm", "point": "e"}}, "offset_mm": [3, 0]},
        "size_mm": [4, 4],
        "attach": "w",
        "role": "accent",
    }
    items = [*_scoped_items({"values": {"roles.accent.fill": "#112233"}}), outside]
    _apply(tool, [{"op": "add", "items": items}])
    box = next(o for o in _by_type(project, "shape") if o.get("name") == "示意图框 · 丁")
    assert box["styleTokens"] == {"values": {"roles.accent.fill": "#112233"}}
    inside = next(o for o in _by_type(project, "shape") if o.get("fill") == "#112233")
    out = next(
        o for o in _by_type(project, "shape") if o.get("fill") == "#DA7452"
    )  # 框外的那个：画布级的值
    assert inside["styleRefs"]["fill"]["v"] == "#112233" and out["fill"] == "#DA7452"
    assert "styleTokens" not in la.open_layout(project, "组图").doc["canvases"][0]  # 画布级没动


def test_set_tokens_with_a_frame_rewrites_only_that_frames_objects_and_reset_restores(
    tool, project
):
    _apply(tool, [{"op": "add", "items": _roles_items()}])
    done = _apply(
        tool,
        [{"op": "set_tokens", "frame": FRAME, "tokens": {"roles.accent.fill": "#112233"}}],
    )
    assert done["plan"].get("style_tokens_changed") is None  # 框级改动落在外框线对象上，不是画布级
    assert "示意图框「" in " ".join(done["plan"]["echo"]) and "跟着变" in " ".join(
        done["plan"]["echo"]
    )
    assert _frame_outline(project)["styleTokens"] == {"values": {"roles.accent.fill": "#112233"}}
    assert _accent_shape(project)["fill"] == "#112233"
    assert "styleTokens" not in la.open_layout(project, "组图").doc["canvases"][0]
    # 画布级再改同一个变量：框里已经有自己的值，框里的对象不跟
    _apply(tool, [{"op": "set_tokens", "tokens": {"roles.accent.fill": "#ABCDEF"}}])
    assert _accent_shape(project)["fill"] == "#112233"
    # 框级 reset：回到画布级的值，对象跟着回去
    _apply(tool, [{"op": "set_tokens", "frame": FRAME, "reset": ["roles.accent.fill"]}])
    assert "styleTokens" not in _frame_outline(project)
    assert _accent_shape(project)["fill"] == "#ABCDEF"


def test_a_canvas_level_change_still_reaches_objects_outside_every_frame_and_inside_without_an_override(
    tool, project
):
    _apply(tool, [{"op": "add", "items": _roles_items()}])
    _apply(tool, [{"op": "set_tokens", "tokens": {"roles.accent.fill": "#112233"}}])
    assert _accent_shape(project)["fill"] == "#112233"  # 框里没有覆盖：跟画布级
    _apply(tool, [{"op": "set_tokens", "frame": FRAME, "preset": "gray"}])
    assert (
        _accent_shape(project)["fill"] == "#112233"
    )  # 框级灰阶预设：画布级自定义的值仍垫在下面（只有框里没盖掉的才变）
    assert _accent_shape(project)["color"] == "#1A1A1A"  # 预设改变的变量（accent.line）框里跟着灰阶


def test_frame_scope_errors_name_the_offender(tool, project):
    _apply(tool, [{"op": "add", "items": _roles_items()}])

    def err(ops):
        plan, _ = _plan(tool, ops)
        e = plan["structuredContent"]["errors"][0]
        return e["code"], e.get("field")

    assert (
        err([{"op": "set_tokens", "frame": "不存在的框", "tokens": {"canvas": "#FFFFFF"}}])[0]
        == "unknown_object"
    )
    assert err([{"op": "set_tokens", "frame": "", "tokens": {"canvas": "#FFFFFF"}}])[0] == "bad_op"
    bad = _roles_items("丁", (60, 5))
    bad[0]["tokens"] = {"values": {"roles.accent.fill": "red"}}
    assert err([{"op": "add", "items": bad}]) == ("bad_value", "roles.accent.fill")
    bad[0]["tokens"] = {"preset": "neon"}
    assert err([{"op": "add", "items": bad}]) == ("bad_value", "preset")
    bad[0]["tokens"] = {"colour": {}}
    assert err([{"op": "add", "items": bad}]) == ("bad_value", "tokens")


def test_agent_additions_carries_a_frame_level_change_as_a_plain_object_change(tool, project):
    _apply(tool, [{"op": "add", "items": _roles_items()}])
    base = la.open_layout(project, "组图").revision
    _apply(tool, [{"op": "set_tokens", "frame": FRAME, "tokens": {"roles.accent.fill": "#112233"}}])
    diff = la.agent_additions(project, "组图", base)["canvases"][0]
    changed = {c["after"]["name"]: c["after"] for c in diff["changed"]}
    assert changed[FRAME]["styleTokens"] == {"values": {"roles.accent.fill": "#112233"}}
    assert changed["形状 · red"]["fill"] == "#112233" and "style_tokens" not in diff


# ------------------------------------------------------------------ Codex #2520：框的身份 / 归属 / 显式 color 预设 / set 按框解析


def _o(oid, **kw):
    return {"id": oid, "type": "shape", "shape": "rect", "x": 0, "y": 0, "w": 5, "h": 5, **kw}


def _accent(v="#DA7452"):
    return {"fill": {"ref": "roles.accent.fill", "v": v}}


def _two_grouped_frames():
    """两个示意图框被编组进同一个外层组：成员路径是 [outer, frameA] / [outer, frameB]（P1：不能把两个框都归到最外层）。"""
    return [
        _o(
            "boxA", name="示意图框 · A", frameBox=True, groupId="gA", groupPath=["outer", "gA"], x=0
        ),
        _o("inA", fill="#DA7452", groupId="gA", groupPath=["outer", "gA"], styleRefs=_accent()),
        _o(
            "boxB",
            name="示意图框 · B",
            frameBox=True,
            groupId="gB",
            groupPath=["outer", "gB"],
            x=60,
        ),
        _o("inB", fill="#DA7452", groupId="gB", groupPath=["outer", "gB"], styleRefs=_accent()),
        _o("loose", fill="#DA7452", styleRefs=_accent()),
    ]


def _fills(res):
    return {o["id"]: o.get("fill") for o in res["objects"]}


def test_set_tokens_on_one_of_two_grouped_frames_does_not_touch_the_other():
    res = ve.apply_ops(
        _two_grouped_frames(),
        [{"op": "set_tokens", "frame": "示意图框 · A", "tokens": {"roles.accent.fill": "#112233"}}],
    )
    assert _fills(res)["inA"] == "#112233"
    assert _fills(res)["inB"] == "#DA7452" and _fills(res)["loose"] == "#DA7452"  # B 与框外都不动
    # 反过来：改 B，A 不动
    res = ve.apply_ops(
        _two_grouped_frames(),
        [{"op": "set_tokens", "frame": "示意图框 · B", "tokens": {"roles.accent.fill": "#445566"}}],
    )
    assert _fills(res)["inB"] == "#445566" and _fills(res)["inA"] == "#DA7452"
    # 画布级改动：两个框各自有覆盖时，框里的对象都不跟
    objs = _two_grouped_frames()
    objs[0]["styleTokens"] = {"values": {"roles.accent.fill": "#112233"}}
    objs[1]["fill"] = "#112233"
    objs[1]["styleRefs"] = _accent("#112233")
    res = ve.apply_ops(objs, [{"op": "set_tokens", "tokens": {"roles.accent.fill": "#ABCDEF"}}])
    assert (
        _fills(res)["inA"] == "#112233"
        and _fills(res)["inB"] == "#ABCDEF"
        and _fills(res)["loose"] == "#ABCDEF"
    )


def test_a_frame_level_color_preset_is_kept_and_wins_over_a_gray_canvas():
    canvas = {
        "id": "c",
        "name": "x",
        "page": {"w": 120, "h": 80},
        "objects": [],
        "guides": [],
        "styleTokens": {"preset": "gray"},
    }
    items = _roles_items()
    items[0]["tokens"] = {"preset": "color"}  # 这一幅显式要缺省配色
    outside = {
        "kind": "shape", "name": "out", "shape": "rect", "role": "accent", "size_mm": [4, 4], "attach": "nw",
        "at": {"anchor": {"item": {"name": "frm", "point": "e"}}, "offset_mm": [3, 0]},
    }  # fmt: skip
    out = ve.propose_memory(canvas, [{"op": "add", "items": [*items, outside]}])
    assert out["ok"], out.get("errors") or out.get("failed")
    box = next(o for o in out["changed"] if o.get("frameBox"))
    assert box["styleTokens"] == {"preset": "color"}  # 显式 color 没被当缺省剥掉
    fills = sorted(o["fill"] for o in out["changed"] if o.get("styleRefs", {}).get("fill"))
    assert fills == ["#9A9A9A", "#DA7452"]  # 框外跟画布灰阶，框里是缺省配色
    # set_tokens 对框：color 显式保留、inherit 回到跟画布走；画布级不许 inherit
    objs = out["changed"]
    kept = ve.apply_ops(
        copy.deepcopy(objs),
        [{"op": "set_tokens", "frame": box["name"], "preset": "color"}],
        tokens=canvas["styleTokens"],
    )
    assert next(o for o in kept["objects"] if o.get("frameBox"))["styleTokens"] == {
        "preset": "color"
    }
    gone = ve.apply_ops(
        copy.deepcopy(objs),
        [{"op": "set_tokens", "frame": box["name"], "preset": "inherit"}],
        tokens=canvas["styleTokens"],
    )
    assert "styleTokens" not in next(o for o in gone["objects"] if o.get("frameBox"))
    assert sorted(o["fill"] for o in gone["objects"] if o.get("styleRefs", {}).get("fill")) == [
        "#9A9A9A",
        "#9A9A9A",
    ]
    with pytest.raises(ve.EditError) as e:
        ve.apply_ops(
            copy.deepcopy(objs),
            [{"op": "set_tokens", "preset": "inherit"}],
            tokens=canvas["styleTokens"],
        )
    assert e.value.code == "bad_value"
    assert st.effective({"preset": "gray"}, {"preset": "color"})["roles.accent.line"] == "#752415"
    assert st.effective({"preset": "gray"}, {})["roles.accent.line"] == "#1A1A1A"


def test_set_ref_inside_a_frame_resolves_against_the_frames_own_tokens():
    objs = _two_grouped_frames()
    objs[0]["styleTokens"] = {"values": {"roles.soluble.fill": "#123456"}}
    objs[1]["fill"] = "#00FF00"  # inA 的填充是字面值，现在挂回 soluble
    res = ve.apply_ops(
        copy.deepcopy(objs),
        [{"op": "set", "id": "inA", "set": {"fill": {"ref": "roles.soluble.fill"}}}],
    )
    a = next(o for o in res["objects"] if o["id"] == "inA")
    assert a["fill"] == "#123456" and a["styleRefs"]["fill"] == {
        "ref": "roles.soluble.fill",
        "v": "#123456",
    }  # 框里的值
    b = ve.apply_ops(
        copy.deepcopy(objs),
        [{"op": "set", "id": "inB", "set": {"fill": {"ref": "roles.soluble.fill"}}}],
    )
    assert (
        next(o for o in b["objects"] if o["id"] == "inB")["fill"] == "#FFEBF4"
    )  # 另一个框没有覆盖：画布级


def test_a_renamed_frame_is_still_a_frame_by_its_persisted_identity():
    objs = _two_grouped_frames()
    objs[0]["name"] = "Cell A"  # 用户改名：显示名不再以「示意图框」开头
    objs[0]["styleTokens"] = {"values": {"roles.accent.fill": "#112233"}}
    objs[1]["fill"] = "#112233"
    objs[1]["styleRefs"] = _accent("#112233")
    # 画布级改动不冲掉框覆盖
    res = ve.apply_ops(
        copy.deepcopy(objs), [{"op": "set_tokens", "tokens": {"roles.accent.fill": "#ABCDEF"}}]
    )
    assert _fills(res)["inA"] == "#112233"
    # 按 id / 新名字都能指到它（有 frameBox 标记 / 有框级覆盖）
    for ref in ("boxA", "Cell A"):
        res = ve.apply_ops(
            copy.deepcopy(objs),
            [{"op": "set_tokens", "frame": ref, "tokens": {"roles.accent.fill": "#445566"}}],
        )
        assert _fills(res)["inA"] == "#445566", ref
    # 没有框级覆盖、只有标记的框改名后也认得
    plain = _two_grouped_frames()
    plain[2]["name"] = "Cell B"
    res = ve.apply_ops(
        plain, [{"op": "set_tokens", "frame": "boxB", "tokens": {"roles.accent.fill": "#778899"}}]
    )
    assert _fills(res)["inB"] == "#778899" and _fills(res)["inA"] == "#DA7452"


def test_new_frames_carry_the_persisted_frame_identity(tool, project):
    _apply(tool, [{"op": "add", "items": _roles_items()}])
    assert _frame_outline(project).get("frameBox") is True


def test_neutral_colour_names_mean_the_same_as_the_stored_roles():
    for name, role in st.SWATCHES.items():
        for kind in ("shape", "text", "arrow"):
            assert st.role_refs(name, kind) == st.role_refs(role, kind)
