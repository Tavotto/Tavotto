"""改图联动（ADR 0219 §五，维护者 2026-12-01 选 A）：改一个系列的颜色 / 标记 / 线型时，按关系层把联动项并进同一组。

* 图例示意（`certain` 且实际绑定 `custom`）、误差线（`certain`、只联动颜色）默认勾；跨子图同名系列（`same_condition`，`inferred`）也列、默认不勾；
* 联动元素此刻的值要与系列此刻的值相同（本来就不一致的不替作者统一）；
* 母改动没生效时联动行不许单独留下；联动行自己没生效不把意见记成 `no_effect`；
* 默认勾选 = `candidate_patches` = 「修改后」那张图；没有联动行的方案与以前逐字节相同。
"""

from __future__ import annotations

import copy

from tavotto.engine import changeplan as cp

RED, BLUE, GREY = "#d62728", "#1f77b4", "#808080"


def field(prop, type_, value, **extra):
    return {"prop": prop, "type": type_, "value": value, **extra}


def series(gid, color=BLUE, marker="o"):
    return {
        "gid": gid,
        "role": "line",
        "label": f"曲线 “{gid}”",
        "bbox": [0.1, 0.2, 0.3, 0.1],
        "editable": [
            field("color", "color", color),
            field("marker", "enum", marker, options=["o", "s", "^"]),
            field("linestyle", "enum", "-", options=["-", "--", ":"]),
            field("visible", "bool", True),
        ],
    }


def legend_entry(gid, binding="custom", color=BLUE):
    return {
        "gid": gid,
        "role": "legend_text",
        "label": "图例项",
        "bbox": [0.6, 0.1, 0.1, 0.05],
        "editable": [
            field("binding", "enum", binding, options=["follow_source", "custom"]),
            field("handle_color", "color", color),
            field("handle_marker", "enum", "o", options=["o", "s", "^"]),
        ],
    }


def errorbar(gid, color=BLUE):
    return {
        "gid": gid,
        "role": "errorbar",
        "label": "误差线",
        "bbox": [0.1, 0.2, 0.3, 0.1],
        "editable": [field("color", "color", color), field("visible", "bool", True)],
    }


def rel(type_, a, b, conf="certain"):
    return {"type": type_, "from": a, "to": b, "confidence": conf}


def fig(elements, relations, status="ok", **extra):
    return {
        "elements": elements,
        "relations": {
            "version": 1,
            "status": status,
            "entities": [],
            "relations": relations,
            "findings": [],
            **extra,
        },
    }


def proposal(*changes, cid="c1"):
    return {
        "groups": [{"comment_id": cid, "changes": [dict(c) for c in changes]}],
        "unhandled": [],
    }


def red(gid="a.l0", prop="color", value=RED):
    return {"gid": gid, "prop": prop, "value": value}


FULL = fig(
    [
        series("a.l0"),
        legend_entry("a.legend.t0"),
        errorbar("a.err0"),
        series("b.l0"),
        legend_entry("a.legend.t1", binding="follow_source"),
    ],
    [
        rel("legend_entry->series", "a.legend.t0", "a.l0"),
        rel("legend_entry->series", "a.legend.t1", "a.l0"),
        rel("errorbar->series", "a.err0", "a.l0"),
        {"type": "same_condition", "from": "b.l0", "to": "a.l0", "confidence": "inferred"},
    ],
)


def _links(p):
    return [
        (c["gid"], c["prop"], c["link"]["via"], c["link"]["certain"])
        for g in p["groups"]
        for c in g["changes"]
        if "link" in c
    ]


# ------------------------------ 列哪些 ------------------------------
def test_color_change_links_custom_legend_errorbar_and_same_name():
    out = cp.link_changes(proposal(red()), FULL)
    assert _links(out) == [
        ("a.legend.t0", "handle_color", "legend", True),
        ("a.err0", "color", "errorbar", True),
        ("b.l0", "color", "same_name", False),
    ]
    # follow_source 的图例项自己会跟，不列
    assert "a.legend.t1" not in {g for g, *_ in _links(out)}
    linked = [c for c in out["groups"][0]["changes"] if "link" in c]
    assert all(
        c["value"] == RED and c["link"] == {**c["link"], "from": "a.l0", "prop": "color"}
        for c in linked
    )


def test_marker_change_links_legend_marker_and_same_name_but_not_errorbar():
    out = cp.link_changes(proposal(red(prop="marker", value="s")), FULL)
    assert _links(out) == [
        ("a.legend.t0", "handle_marker", "legend", True),
        ("b.l0", "marker", "same_name", False),
    ]


def test_inferred_legend_and_errorbar_relations_never_link():
    m = fig(
        [series("a.l0"), legend_entry("a.legend.t0"), errorbar("a.err0")],
        [
            rel("legend_entry->series", "a.legend.t0", "a.l0", conf="inferred"),
            rel("errorbar->series", "a.err0", "a.l0", conf="inferred"),
        ],
    )
    p = proposal(red())
    assert cp.link_changes(p, m) is p


def test_already_inconsistent_elements_are_left_to_the_issue_panel():
    """图例示意本来是灰的、误差线本来是灰的：不替作者统一。"""
    m = copy.deepcopy(FULL)
    for e in m["elements"]:
        if e["gid"] in ("a.legend.t0", "a.err0"):
            for f in e["editable"]:
                if f["prop"] in ("handle_color", "color"):
                    f["value"] = GREY
    assert _links(cp.link_changes(proposal(red()), m)) == [("b.l0", "color", "same_name", False)]


def test_a_row_the_model_already_proposed_is_not_listed_twice():
    out = cp.link_changes(proposal(red(), red("a.err0", "color", "#000000")), FULL)
    assert ("a.err0", "color", "errorbar", True) not in _links(out)


def test_no_usable_relations_means_the_proposal_object_comes_back_untouched():
    p = proposal(red())
    for m in (
        fig(FULL["elements"], FULL["relations"]["relations"], status="unknown"),
        fig(FULL["elements"], FULL["relations"]["relations"], truncated=["relations"]),
        {"elements": FULL["elements"]},
    ):
        assert cp.link_changes(p, m) is p
    # 改的不是颜色 / 标记 / 线型：不联动
    p2 = proposal({"gid": "a.l0", "prop": "linewidth", "value": 3})
    assert cp.link_changes(p2, FULL) is p2


# ------------------------------ 有效改动 ------------------------------
def _set(m, gid, prop, value):
    out = copy.deepcopy(m)
    for e in out["elements"]:
        if e["gid"] == gid:
            for f in e["editable"]:
                if f["prop"] == prop:
                    f["value"] = value
    return out


def _after_all(m):
    a = _set(m, "a.l0", "color", RED)
    a = _set(a, "a.legend.t0", "handle_color", RED)
    a = _set(a, "a.err0", "color", RED)
    return _set(a, "b.l0", "color", RED)


def test_linked_rows_ride_along_with_a_live_parent():
    p = cp.link_changes(proposal(red()), FULL)
    groups, unhandled = cp.effective_changes(FULL, _after_all(FULL), p)
    rows = groups[0]["changes"]
    assert [r["target_gid"] for r in rows] == ["a.l0", "a.legend.t0", "a.err0", "b.l0"]
    assert rows[1]["link"]["via"] == "legend" and "link" not in rows[0]
    assert unhandled == []


def test_a_dead_parent_drops_its_linked_rows_and_a_dead_linked_row_is_not_no_effect():
    p = cp.link_changes(proposal(red()), FULL)
    # 曲线没变（母改动没生效）：联动行不许单独留下
    after = _set(_set(FULL, "a.legend.t0", "handle_color", RED), "a.err0", "color", RED)
    groups, unhandled = cp.effective_changes(FULL, after, p)
    assert groups == []
    assert unhandled == [{"comment_id": "c1", "reason": "no_effect"}]
    # 只有误差线没跟上：母改动照常，这条意见不记 no_effect
    after2 = _set(_after_all(FULL), "a.err0", "color", BLUE)
    groups, unhandled = cp.effective_changes(FULL, after2, p)
    assert [r["target_gid"] for r in groups[0]["changes"]] == ["a.l0", "a.legend.t0", "b.l0"]
    assert unhandled == []


# ------------------------------ 方案与应用 ------------------------------
def _plan(p, before, after):
    groups, unhandled = cp.effective_changes(before, after, p)
    cand, _ = cp.candidate_patches([], p, before)
    groups = cp.attach_patches(groups, cand)
    return cp.build_plan(
        plan_id="x",
        target="fig.py",
        base_fingerprint="f",
        comments=[{"id": "c1", "anchor": {"kind": "overall"}, "text": "改成红色"}],
        groups=groups,
        unhandled=unhandled,
        base_patches=[],
    )


def test_plan_keys_linked_rows_and_leaves_the_name_matched_one_unchecked():
    plan = _plan(cp.link_changes(proposal(red()), FULL), FULL, _after_all(FULL))
    rows = plan["groups"][0]["changes"]
    assert [r.get("key") for r in rows] == [None, "g1.l1", "g1.l2", "g1.l3"]
    assert [bool(r.get("default_off")) for r in rows] == [False, False, False, True]
    assert cp.default_link_keys(plan["groups"]) == {"g1.l1", "g1.l2"}
    assert cp.default_keys(plan["groups"]) == {"g1", "g1.l1", "g1.l2"}
    # 「全部应用」写的是默认勾选：同名系列不在里面
    written = {(e["gid"], e["prop"]) for e in plan["candidate_patches"]}
    assert written == {("a.l0", "color"), ("a.legend.t0", "handle_color"), ("a.err0", "color")}
    everything = cp.apply_groups([], plan["groups"], {"g1", "g1.l1", "g1.l2", "g1.l3"})
    assert ("b.l0", "color") in {(e["gid"], e["prop"]) for e in everything}


def test_a_plan_without_linked_rows_is_byte_identical_to_before():
    m = fig([series("a.l0")], [])
    p = proposal(red())
    assert cp.link_changes(p, m) is p
    plan = _plan(p, m, _set(m, "a.l0", "color", RED))
    assert "key" not in plan["groups"][0]["changes"][0]
    assert plan["candidate_patches"] == cp.apply_groups([], plan["groups"], {"g1"})


def test_realize_draws_the_after_preview_in_the_default_selection():
    """改后值从含全部行的那次渲染核实；「修改后」那张图另按默认勾选出（不含按名字对上的那行）。"""
    p = cp.link_changes(proposal(red()), FULL)
    cand, p = cp.candidate_patches([], p, FULL)
    shots: list[set] = []

    def snapshot(patches):
        shots.append({(e["gid"], e["prop"]) for e in patches})
        return f"png{len(shots)}".encode(), _after_all(FULL)

    groups, unhandled, png = cp.realize(
        p,
        cand,
        base=[],
        start=[],
        before_png=b"before",
        start_png=b"before",
        before_man=FULL,
        start_man=FULL,
        override=lambda patches: {"manifest": _after_all(FULL)},
        snapshot=snapshot,
    )
    assert ("b.l0", "color") in shots[0]  # 核实用的那次含全部行
    assert ("b.l0", "color") not in shots[-1]  # 给人看的那张是默认勾选
    assert png == f"png{len(shots)}".encode()
    assert [r["target_gid"] for r in groups[0]["changes"]][-1] == "b.l0"


def test_marker_names_are_case_sensitive():
    """`X` 与 `x` 是不同的标记（Codex P2）：图例示意本来是 `x`、曲线是 `X`，就是本来不一致，不联动。"""
    m = copy.deepcopy(FULL)
    for e in m["elements"]:
        for f in e["editable"]:
            if e["gid"] == "a.l0" and f["prop"] == "marker":
                f["value"], f["options"] = "X", ["X", "x", "s"]
            if e["gid"] == "a.legend.t0" and f["prop"] == "handle_marker":
                f["value"], f["options"] = "x", ["X", "x", "s"]
            if e["gid"] == "b.l0" and f["prop"] == "marker":
                f["value"], f["options"] = "X", ["X", "x", "s"]
    out = cp.link_changes(proposal(red(prop="marker", value="s")), m)
    assert _links(out) == [("b.l0", "marker", "same_name", False)]


def test_linked_rows_stay_linked_when_carried_into_a_revision():
    """续改时上一版的组带过来，联动行仍带 `link`（Codex P2）：新一版里照样是可取消的子行。"""
    plan = _plan(cp.link_changes(proposal(red()), FULL), FULL, _after_all(FULL))
    carried = cp.carried_groups(plan, {"groups": [], "unhandled": []})
    vias = [c.get("link", {}).get("via") for c in carried[0]["changes"]]
    assert vias == [None, "legend", "errorbar", "same_name"]
    again = _plan({"groups": carried, "unhandled": []}, FULL, _after_all(FULL))
    assert [c.get("key") for c in again["groups"][0]["changes"]] == [
        None,
        "g1.l1",
        "g1.l2",
        "g1.l3",
    ]
    assert again["candidate_patches"] == plan["candidate_patches"]
