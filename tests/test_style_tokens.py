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


def test_glyph_style_lives_in_style_and_a_ref_there_is_resolved_in_place():
    it, refs = st.expand(
        {
            "kind": "glyph",
            "name": "g",
            "glyph": "gpcr",
            "style": {"fill": {"ref": "roles.accent.fill"}, "strokePt": 2},
        },
        EFF,
    )
    assert it["style"] == {"fill": "#DA7452", "strokePt": 2} and set(refs) == {"fill"}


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
    shape = next(o for o in _by_type(project, "shape") if o.get("styleRefs"))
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
    shape = next(o for o in _by_type(project, "shape") if o.get("styleRefs"))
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
    shape = next(o for o in _by_type(project, "shape") if o.get("styleRefs"))
    assert shape["fill"] == "#112233"  # 新对象按画布上改过的值落
    done = _apply(tool, [{"op": "set_tokens", "reset": ["roles.accent.fill"]}])
    assert done["plan"]["style_tokens"] is None  # 全回缺省：画布上去掉字段
    assert "styleTokens" not in la.open_layout(project, "组图").doc["canvases"][0]
    shape = next(o for o in _by_type(project, "shape") if o.get("styleRefs"))
    assert shape["fill"] == "#DA7452"


def test_the_gray_preset_switches_the_whole_figure(tool, project):
    _apply(tool, [{"op": "add", "items": _roles_items()}])
    _apply(tool, [{"op": "set_tokens", "preset": "gray"}])
    shape = next(o for o in _by_type(project, "shape") if o.get("styleRefs"))
    assert (shape["fill"], shape["color"]) == ("#9A9A9A", "#1A1A1A") and shape["strokePt"] == 0.85
    assert la.open_layout(project, "组图").doc["canvases"][0]["styleTokens"] == {"preset": "gray"}


def test_a_literal_changed_behind_our_back_is_kept_and_disconnected_not_overwritten(tool, project):
    """旧版本 App / 别的编辑路径直接改了字面值、不会断开 styleRefs：之后改变量不能把用户手改的值冲掉。"""
    _apply(tool, [{"op": "add", "items": _roles_items()}])
    lay = la.open_layout(project, "组图")

    def hand_edit(c):
        for o in c["objects"]:
            if o.get("styleRefs"):
                if o["type"] == "shape":
                    o["fill"] = "#00FF00"  # 旧版本里用户把填充改成绿色（styleRefs 原封不动）

    la.write_canvas(project, "组图", lay, None, hand_edit)
    done = _apply(
        tool,
        [{"op": "set_tokens", "tokens": {"roles.accent.fill": "#112233", "text.color": "#202020"}}],
    )
    shape = next(
        o
        for o in _by_type(project, "shape")
        if o.get("styleRefs") is not None or o.get("fill") == "#00FF00"
    )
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
    before = copy.deepcopy(next(o for o in _by_type(project, "shape") if o.get("styleRefs")))
    _apply(tool, [{"op": "set_tokens", "tokens": {"roles.organelle.fill": "#112233"}}])
    after = next(o for o in _by_type(project, "shape") if o.get("styleRefs"))
    assert after == before


def test_set_on_a_bound_field_disconnects_and_ref_value_rebinds(tool, project):
    _apply(tool, [{"op": "add", "items": _roles_items()}])
    shape = next(o for o in _by_type(project, "shape") if o.get("styleRefs"))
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
