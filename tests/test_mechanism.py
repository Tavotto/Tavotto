"""示意图框（ADR 0220）：免费、命名分组、可编辑性核对；撤掉的预制图元一律点名拒绝。"""

from __future__ import annotations

import copy
from pathlib import Path

import pytest

from tavotto.engine import (
    agentobjects,
    layoutarrangeapply,
    license as engine_license,
    mechanism,
    mechcheck,
    mechgroup,
    vectoredit as ve,
    vectorplan as vp,
)
from test_layoutannotate import _doc
from test_vectoredit import MINE


def _canvas():
    return copy.deepcopy(_doc(MINE)["canvases"][0])


FRAME = {"kind": "frame", "name": "egf", "title": "EGF 信号", "at_mm": [5, 5], "size_mm": [60, 40]}


def _add(*items):
    return {"op": "add", "items": list(items)}


def _plan(*items, **kw):
    return ve.propose_memory(_canvas(), [_add(*items)], **kw)


def test_free_items_never_ask_for_a_licence(monkeypatch):
    def boom(feature):
        raise AssertionError("免费条目不该判权益")

    monkeypatch.setattr(engine_license, "has", boom)
    free = {"kind": "box", "name": "frame", "fit": [{"panel": {"id": "P1"}}]}
    res = ve.propose_memory(_canvas(), [_add(free)])
    assert res["ok"], res


def test_frame_alone_is_free_and_never_asks_for_a_licence(monkeypatch):
    """示意图框免费：进命名分组与核对，不碰授权。"""

    def boom(feature):
        raise AssertionError("frame 不该判权益")

    monkeypatch.setattr(engine_license, "has", boom)
    res = _plan(FRAME)
    assert res["ok"], res
    (box,) = res["changed"]
    assert box["name"] == "示意图框 · EGF 信号" and list(box["groupNames"].values()) == [
        "示意图 · EGF 信号"
    ]


def test_frame_is_a_named_group_with_a_box_and_no_new_object_type():
    res = _plan(FRAME)
    assert res["ok"], res
    (box,) = [o for o in res["changed"] if o["id"] != "x"]
    assert box["type"] == "shape" and box["shape"] == "rect"
    assert box["name"] == "示意图框 · EGF 信号"
    assert box["groupNames"] == {box["groupId"]: "示意图 · EGF 信号"}
    assert (box["x"], box["y"], box["w"], box["h"]) == (5, 5, 60, 40)
    assert any("示意图框" in e for e in res["echo"])


def test_frame_locale_is_baked_in_at_creation():
    res = ve.propose_memory(_canvas(), [_add(FRAME)], context={"locale": "en-US"})
    (box,) = res["changed"]
    assert box["name"] == "Schematic frame · EGF 信号"
    assert list(box["groupNames"].values()) == ["Schematic · EGF 信号"]


def test_free_items_join_the_frame_and_block():
    free = {
        "kind": "text",
        "name": "tag",
        "text": "EGF",
        "frame": "egf",
        "block": "胞外",
        "at": {"anchor": {"panel": {"id": "P1", "point": "nw"}}, "offset_mm": [2, -3]},
    }
    second = {
        **free,
        "name": "tag2",
        "text": "EGFR",
        "at": {"anchor": {"panel": {"id": "P1", "point": "ne"}}, "offset_mm": [2, -3]},
    }
    res = _plan(FRAME, free, second)
    assert res["ok"], res
    tag = next(o for o in res["changed"] if o["type"] == "text")
    assert len(tag["groupPath"]) == 2
    assert [tag["groupNames"][g] for g in tag["groupPath"]] == ["示意图 · EGF 信号", "胞外"]


def test_a_free_item_naming_a_missing_frame_is_refused():
    free = {
        "kind": "text",
        "name": "tag",
        "text": "EGF",
        "frame": "nope",
        "at": {"anchor": {"panel": {"id": "P1", "point": "nw"}}},
    }
    res = _plan(free)
    assert res["ok"] is False and res["errors"][0]["code"] == "bad_item"


def _path(oid, subs, **kw):
    return {
        "id": oid,
        "type": "path",
        "x": 0,
        "y": 0,
        "w": 20,
        "h": 10,
        "strokePt": 1,
        "color": "#000000",
        "fill": None,
        "name": oid + "x",
        "subpaths": subs,
        **kw,
    }


def _line(a, b, closed=False):
    return {"closed": closed, "nodes": [{"p": a}, {"p": b}]}


RECT = {"closed": True, "nodes": [{"p": [0, 0]}, {"p": [1, 0]}, {"p": [1, 1]}, {"p": [0, 1]}]}


RING_OUT = {
    "closed": True,
    "nodes": [{"p": [0, 0]}, {"p": [1, 0]}, {"p": [1, 1]}, {"p": [0, 1.2]}, {"p": [-0.1, 0.5]}],
}


RING_IN = {"closed": True, "nodes": [{"p": [0.3, 0.3]}, {"p": [0.7, 0.3]}, {"p": [0.5, 0.7]}]}


FAR_A = {"closed": True, "nodes": [{"p": [0, 0]}, {"p": [0.2, 0]}, {"p": [0.1, 0.3]}]}


FAR_B = {"closed": True, "nodes": [{"p": [0.7, 0.6]}, {"p": [0.95, 0.6]}, {"p": [0.85, 0.95]}]}


def _failed(objs, **kw):
    return {
        (f["check"], f["detail"].get("reason") or tuple(f["detail"]))
        for f in mechcheck.check(objs, require_names=False, **kw)["failed"]
    }


def test_one_object_rule():
    assert components_of([RING_OUT, RING_IN]) == 1  # 带洞（嵌套）放行
    assert components_of([FAR_A, FAR_B]) == 2  # 两个分开的形状并成一条 = 两个东西
    crossing = [_line([0, 0], [1, 1]), _line([0, 1], [1, 0])]
    assert components_of(crossing) == 1
    assert ("one_object", ("components",)) in _failed([_path("p", [FAR_A, FAR_B])])
    assert not _failed([_path("p", [RING_OUT, RING_IN])])


def components_of(subs):
    return mechcheck.components(_path("p", subs))


def test_native_shapes_must_not_be_drawn_as_paths():
    assert mechcheck._fits_native(_path("p", [RECT])) == "rect"  # noqa: SLF001
    assert mechcheck._fits_native(_path("p", [_line([0, 0.5], [1, 0.5])])) == "line"  # noqa: SLF001
    k = 0.5522847498
    ell = {
        "closed": True,
        "nodes": [
            {"p": [0.5, 0], "in": [0.5 - k / 2, 0], "out": [0.5 + k / 2, 0]},
            {"p": [1, 0.5], "in": [1, 0.5 - k / 2], "out": [1, 0.5 + k / 2]},
            {"p": [0.5, 1], "in": [0.5 + k / 2, 1], "out": [0.5 - k / 2, 1]},
            {"p": [0, 0.5], "in": [0, 0.5 + k / 2], "out": [0, 0.5 - k / 2]},
        ],
    }
    assert mechcheck._fits_native(_path("p", [ell])) == "ellipse"  # noqa: SLF001
    assert mechcheck._fits_native(_path("p", [RING_OUT])) is None  # noqa: SLF001
    assert ("native_shape", ("use",)) in _failed([_path("p", [RECT])])


def test_group_tree_and_naming_rules():
    def o(oid, name, path=(), gnames=None):
        d = {"id": oid, "type": "text", "name": name, "x": 0, "y": 0, "w": 1, "h": 1}
        if path:
            d["groupId"] = path[-1]
            if len(path) > 1:
                d["groupPath"] = list(path)
            d["groupNames"] = gnames or {g: f"组名{g}" for g in path}
        return d

    ok = [o("a", "甲", ["g1", "g2"]), o("b", "乙", ["g1", "g2"])]
    assert mechcheck.check(ok)["failed"] == []
    two_tops = [
        o("a", "甲", ["g1"]),
        o("b", "乙", ["g1"]),
        o("c", "丙", ["g9"]),
        o("d", "丁", ["g9"]),
    ]
    assert {"multiple_top_groups"} <= {
        f["detail"].get("reason") for f in mechcheck.check(two_tops)["failed"]
    }
    single = [o("a", "甲", ["g1", "g2"]), o("b", "乙", ["g1"])]
    assert "single_member_group" in {
        f["detail"].get("reason") for f in mechcheck.check(single)["failed"]
    }
    assert mechcheck.check([o("a", "甲", ["g1"])])["failed"] == []  # 顶层框先只有框线：放行
    deep = [
        o("a", "甲", ["g1", "g2", "g3", "g4", "g5"]),
        o("b", "乙", ["g1", "g2", "g3", "g4", "g5"]),
    ]
    assert "too_deep" in {f["detail"].get("reason") for f in mechcheck.check(deep)["failed"]}
    reasons = lambda objs: {f["detail"].get("reason") for f in mechcheck.check(objs)["failed"]}  # noqa: E731
    assert "unnamed" in reasons([{**o("a", "x"), "name": ""}])
    assert "generic_name" in reasons([o("a", "路径 3"), o("b", "Group 2")])
    assert "duplicate" in reasons([o("a", "甲"), o("b", "甲")])
    assert "unnamed_group" in reasons(
        [o("a", "甲", ["g1"], {"g1": " "}), o("b", "乙", ["g1"], {"g1": " "})]
    )


def test_desktop_assistant_keeps_a_frame():
    out = vp.validate_ops({"ops": [_add(FRAME)], "unhandled": []}, _canvas())
    assert len(out["ops"]) == 1 and out["unhandled"] == []


def test_minted_objects_pass_the_agent_object_validator_without_a_glyph_field():
    """`glyph` 是字段表保留字段：Agent 自己写会被拒，只有引擎在校验之后写。"""
    bad = agentobjects.validate_new_objects([{**_path("p", [RING_OUT]), "glyph": {"kind": "x"}}])
    assert not bad["ok"] and bad["errors"][0]["code"] == "reserved_field"


def test_the_plugin_tool_layer_translates_pro_required_without_judging_licences():
    """工具层只转话：引擎回 `pro_required`，MCP 层不判权益（`license.has` 只在登记的模块里，`test_license_callsites` 看护）。"""
    from tavotto_mcp import server

    out = server._pro_required(layoutarrangeapply.pro_required_result())  # noqa: SLF001
    assert out["structuredContent"]["code"] == "pro_required"
    assert out["structuredContent"]["learn_more"]["url"].startswith("https://www.tavotto.com/")
    assert (
        out["structuredContent"]["learn_more"]["url"] in out["content"][0]["text"]
    )  # 转给 Agent 的话里带链接
    assert "isError" not in out
    assert server._pro_required({"ok": True}) is None  # noqa: SLF001


def test_premium_page_url_matches_brand_ts():
    """`engine/brand.py` 与 `web/src/lib/brand.ts`：官网域名与高级版介绍页是同一个地址（严格同源对）。"""
    import re

    from tavotto.engine import brand

    ts = (Path(__file__).resolve().parent.parent / "web/src/lib/brand.ts").read_text(
        encoding="utf-8"
    )
    (site,) = re.findall(r"^export const WEBSITE_URL = '([^']+)'$", ts, re.M)
    zh, en = re.findall(r"locale === 'zh-CN' \? '(/zh/premium/)' : '(/premium/)'", ts)[0]
    assert brand.WEBSITE_URL == site
    assert (
        brand.premium_page_url("zh-CN") == site + zh
        and brand.premium_page_url("en-US") == site + en
    )
    assert brand.premium_page_url("zh") == site + zh and brand.premium_page_url(None) == site + en


def test_an_unrelated_free_annotation_next_to_a_frame_keeps_the_0208_rules():
    """可编辑性核对只作用于机理图成员：框外的普通标注（没有显示名）不被 naming 判掉。"""
    oval = {
        "kind": "shape",
        "name": "oval",
        "shape": "ellipse",
        "at": {"anchor": {"panel": {"id": "P1", "point": "ne"}}, "offset_mm": [2, 2]},
        "size_mm": [6, 4],
    }
    alone = _plan(oval)
    assert alone["ok"], alone
    res = _plan(FRAME, oval)
    assert res["ok"], res
    assert len(res["changed"]) == 2  # 框线 + 椭圆
    # 框里的免费条目仍归核对管（有名字、进了框）
    inside = {**oval, "name": "oval2", "frame": "egf"}
    res2 = _plan(FRAME, inside, {**inside, "name": "oval3"})
    assert res2["ok"], res2


def _seg(a, b):
    return {"closed": False, "nodes": [{"p": a}, {"p": b}]}


def test_t_junctions_connect_in_both_directions():
    """20×10 mm：横线 y=0.5 与竖线 x=0.3 的上半段，竖线的下端点落在横线上——谁碰谁都算连通。"""
    horiz = _seg([0, 0.5], [1, 0.5])
    stem_up = _seg([0.3, 0.5], [0.3, 0])  # 起点在横线上
    stem_down = _seg([0.3, 0], [0.3, 0.5])  # 终点在横线上（反向）
    assert components_of([horiz, stem_up]) == 1
    assert components_of([horiz, stem_down]) == 1
    assert components_of([stem_up, horiz]) == 1 and components_of([stem_down, horiz]) == 1


def test_t_junction_on_a_curved_segment_and_near_misses():
    bow = {
        "closed": False,
        "nodes": [{"p": [0, 0.5], "out": [0.3, 0.0]}, {"p": [1, 0.5], "in": [0.7, 0.0]}],
    }
    # 曲线中点附近落一根竖线的端点：拍平后的折线上（容差内）算连通
    pts = mechcheck._flatten(_path("p", [bow])["subpaths"][0], 20, 10)  # noqa: SLF001
    x, y = pts[len(pts) // 2]
    stem = _seg([x / 20, y / 10], [x / 20, 1])
    assert components_of([bow, stem]) == 1
    # 端点贴近但没接触（0.5 mm，远大于 0.01 mm 容差）→ 不连通；两个方向都一样
    horiz = _seg([0, 0.5], [1, 0.5])
    near_up = _seg([0.3, 0.45], [0.3, 0])  # 20×10 mm 下离横线 0.5 mm
    near_down = _seg([0.3, 0], [0.3, 0.45])
    assert components_of([horiz, near_up]) == 2
    assert components_of([horiz, near_down]) == 2
    # 容差内（< 0.01 mm）的贴合算接上
    assert components_of([horiz, _seg([0.3, 0.5004], [0.3, 0])]) == 1


def test_ellipse_check_looks_at_the_handles_not_just_the_anchors():
    """Codex #2384 P2：四个中点锚点 + 手柄不对（短手柄的圆角菱形 / 手柄贴锚点的正菱形）不是椭圆，不该被 native_shape 拦。"""
    k = 0.5522847498

    def quad(f):
        return {
            "closed": True,
            "nodes": [
                {"p": [0.5, 0], "in": [0.5 - f / 2, 0], "out": [0.5 + f / 2, 0]},
                {"p": [1, 0.5], "in": [1, 0.5 - f / 2], "out": [1, 0.5 + f / 2]},
                {"p": [0.5, 1], "in": [0.5 + f / 2, 1], "out": [0.5 - f / 2, 1]},
                {"p": [0, 0.5], "in": [0, 0.5 + f / 2], "out": [0, 0.5 - f / 2]},
            ],
        }

    assert mechcheck._fits_native(_path("p", [quad(k)])) == "ellipse"  # noqa: SLF001
    assert mechcheck._fits_native(_path("p", [quad(0.15)])) is None  # noqa: SLF001
    assert mechcheck._fits_native(_path("p", [quad(0.0)])) is None  # noqa: SLF001


def _anc(name, point, off=(0, 0)):
    return {"anchor": {"item": {"name": name, "point": point}}, "offset_mm": list(off)}


# ---------------------------------------------------------------- 撤掉的图元
RETIRED = (
    {"kind": "glyph", "name": "mem", "glyph": "membrane", "at_mm": [10, 20]},
    {"kind": "graph", "name": "g", "nodes": [], "edges": []},
)


def test_retired_kinds_are_refused_by_name_with_what_to_use_instead(monkeypatch):
    """不静默丢、不问授权、不调组件：点名条目，并说清改用什么；整批不落地。"""

    def boom(feature):
        raise AssertionError("撤掉的条目不该判权益")

    monkeypatch.setattr(engine_license, "has", boom)
    for item in RETIRED:
        for batch in ((item,), (FRAME, item)):
            res = _plan(*batch)
            assert res["ok"] is False and not res.get("changed")
            err = res["errors"][0]
            assert err["code"] == "bad_item"
            assert item["name"] in err["field"] and mechanism.RETIRED_HINT in err["field"]


def test_the_assistant_drops_only_the_retired_step_and_keeps_the_rest():
    out = vp.validate_ops({"ops": [_add(FRAME), _add(RETIRED[0])], "unhandled": []}, _canvas())
    assert out["ops"] == [_add(FRAME)] and out["unhandled"][0]["code"] == "bad_item"


def test_prompts_do_not_offer_retired_kinds():
    text = ve.OPS_DOC + vp.system_prompt("zh-CN")
    for word in (
        "glyph",
        "membrane:",
        "receptor_rtk",
        "embed",
        "recipe",
        "mechanism_catalog",
        "高级版",
    ):
        assert word not in text, word


def test_an_old_document_with_a_glyph_object_is_still_editable_and_keeps_the_field():
    """旧文档里的图元 = 带 `glyph` 字段的普通路径：能移动、能改色，字段原样留着。"""
    meta = {"kind": "membrane", "version": 1, "params": {"length_mm": 40}, "hash": "0" * 16}
    old = {**_path("old", [RING_OUT], x=30, y=60), "name": "双层膜 · 质膜", "glyph": meta}
    canvas = _canvas()
    canvas["objects"].append(copy.deepcopy(old))
    res = ve.propose_memory(
        canvas,
        [
            {"op": "move", "id": "old", "by_mm": [3, 0]},
            {"op": "set", "id": "old", "set": {"fill": "#336699"}},
        ],
    )
    assert res["ok"], res
    new = next(o for o in res["objects"] if o["id"] == "old")
    assert new["x"] == old["x"] + 3 and new["fill"] == "#336699" and new["glyph"] == meta


def test_names_are_role_plus_identity_and_unique_within_a_batch():
    assert mechgroup.name_for("frame", "EGF", "zh-CN") == "示意图 · EGF"
    assert mechgroup.name_for("frame", None, "en") == "Schematic"
    assert mechgroup.name_for("made_up", "x", "zh") == "made_up · x"  # 词表缺了退回 role 本身
    n = mechgroup.Names()
    assert [n.unique("A"), n.unique("A"), n.unique("A")] == ["A", "A 2", "A 3"]
    assert mechgroup.locale_of("zh-CN") == "zh" and mechgroup.locale_of("fr") == "en"


def test_path_quality_is_wired_to_the_free_path_checker():
    clean = mechcheck.check([_path("p", [RING_OUT])], require_names=False)
    assert not [f for f in clean["failed"] if f["check"] == "path_quality"] and not clean["unknown"]
    dup = {"closed": True, "nodes": [*RING_OUT["nodes"], dict(RING_OUT["nodes"][0])]}
    bad = mechcheck.check([_path("q", [dup])], require_names=False)
    pq = [f for f in bad["failed"] if f["check"] == "path_quality"]
    assert pq and pq[0]["item"] == "q"
    assert pq[0]["detail"]["issues"] and "simplify" in pq[0]["detail"]["next"]


def test_add_size_caps_are_12_for_annotations_and_80_with_a_frame():
    def text(i, at, **kw):
        return {"kind": "text", "name": f"t{i}", "text": "x", "at": at, **kw}

    at_panel = {"anchor": {"panel": {"id": "P1", "point": "nw"}}}
    res = _plan(*[text(i, {**at_panel, "offset_mm": [i, 0]}) for i in range(13)])
    assert res["errors"][0]["field"] == "items: at most 12 per add"
    inside = [
        text(i, _anc("egf", "nw", (1 + 3 * i, 1)), attach="nw", frame="egf") for i in range(80)
    ]
    assert "at most" not in str(_plan(FRAME, *inside[:79]).get("errors"))
    with pytest.raises(ve.EditError) as over:
        ve.apply_ops([], [_add(FRAME, *inside)], page={"w": 180, "h": 120})
    assert over.value.field == "items: at most 80 per add"


def test_frame_names_may_not_end_with_the_host_suffix():
    res = _plan({**FRAME, "name": "f__box"})
    assert res["errors"][0]["code"] == "bad_item" and "__box" in res["errors"][0]["field"]


def test_old_plugins_asking_for_the_catalog_get_a_plain_answer():
    out = mechanism.catalog_view("membrane", search="EGFR")
    assert out["ok"] is False and out["code"] == "retired" and "shape" in out["message"]


def test_the_example_in_the_plugin_reference_really_plans():
    """给 Agent 抄的那段 JSON 必须真能出方案（条目写法、锚点、分组、可编辑性核对都过）。"""
    import json
    import re

    md = (
        Path(__file__).resolve().parents[1]
        / "codex-plugin/skills/tavotto-figure/references/mechanism-diagram.md"
    ).read_text(encoding="utf-8")
    (ops,) = [json.loads(b) for b in re.findall(r"```json\n(.*?)```", md, re.S)]
    res = ve.propose_memory(_canvas(), ops)
    assert res["ok"], res
    assert len(res["changed"]) == len(ops[0]["items"])
    assert not {k for it in ops[0]["items"] for k in it} & {"glyph", "embed", "recipe"}
