"""修改方案的批量改动与元素表瘦身（ADR 0206 修订 2026-12-15）。

真机：付费用户说「所有的字体都改为 7pt 大小」，方案一处都没改成——元素表被字符上限截到 17 / 179 个元素、几乎全是子图 (a)，
模型只能改表里的 gid，「全部」落空。修法：模型写 `bulk` 规则，**引擎在完整 manifest 上确定性展开**；元素表瘦身 + 按子图轮流取；
再给模型一份全图摘要，让它知道表外还有什么。

判据的主语：

* 「展开了多少」量的是 `validate_proposal` 返回的组里**逐元素改动的 (gid, prop) 集合**，对着手搭 manifest 里「满足条件的元素」数；
* 「表里有没有这个子图」量的是 `element_table` 返回行的 gid 归属（`interference.owner_axes`，色条并入宿主）；
* 「摘要没有图内文字」量的是摘要序列化后**不含**manifest 里埋的哨兵文字；
* 「覆盖率」量的是改后 manifest 里该元素该属性的值，不是提议里的值。
"""

from __future__ import annotations

import json

import pytest

from tavotto.engine import changeplan as cp


def field(prop, type_, value, **extra):
    return {"prop": prop, "type": type_, "value": value, **extra}


SECRET = "SECRET-LABEL-7731"
FAMILIES = [f"Font Family {i} With A Longer Name" for i in range(12)]


def text_el(gid, role, size=8.0, *, visible=True, text=SECRET, fmax=200):
    return {
        "gid": gid,
        "role": role,
        "label": f"{role} “{text}”",
        "bbox": [0.1, 0.1, 0.1, 0.05],
        "editable": [
            field("text", "text", text),
            field("fontsize", "number", size, min=1, max=fmax),
            field("color", "color", "#000000"),
            field("fontfamily", "enum", "serif", options=FAMILIES),
            field("rotation", "number", 0.0),
            field("visible", "bool", visible),
            field("stroke_width", "number", 0.0),
        ],
    }


def axes_el(gid, label, follow=None):
    out = {
        "gid": gid,
        "role": "axes",
        "label": label,
        "bbox": [0.0, 0.0, 0.3, 0.4],
        "editable": [
            field("xlim", "pair", [0, 1]),
            field("visible", "bool", True),
            field("grid_x", "bool", False),
            field("facecolor", "color", "#ffffff"),
        ],
    }
    if follow:
        out["follow_gids"] = follow
    return out


def grid_manifest(n_axes=6, per_axes=14, *, size_of=lambda a, i: 8.0 if i % 2 else 5.6):
    """n 个子图 × 每个子图 per_axes 个文字类元素（标题 / 轴标签 / 文字 / 刻度）+ 一个色条轴，外加一个图级元素。"""
    els = [
        {
            "gid": "figure",
            "role": "figure",
            "label": "整张图",
            "editable": [field("facecolor", "color", "#ffffff")],
        }
    ]
    for a in range(n_axes):
        els.append(
            axes_el(f"axes_{a}", f"子图 {a + 1}", follow=[f"axes_{n_axes + a}"] if a < 2 else None)
        )
        for i in range(per_axes):
            role = ("title", "axis_label", "text", "ticks")[i % 4]
            els.append(text_el(f"axes_{a}.t{i}", role, size_of(a, i)))
        els.append(
            {
                "gid": f"axes_{a}.xticklabel_0",
                "role": "ticklabel",
                "label": "tick",
                "editable": [field("text", "text", "0")],
            }
        )
    for a in range(2):  # 色条轴：跟着宿主子图走
        els.append(axes_el(f"axes_{n_axes + a}", "色条轴"))
        els.append(
            {
                "gid": f"axes_{n_axes + a}.colorbar",
                "role": "colorbar",
                "label": "色条",
                "editable": [
                    field("tick_fontsize", "number", 6.0, min=1, max=200),
                    field("label", "text", SECRET),
                ],
            }
        )
    return {"elements": els}


def owner(gid, man):
    return cp._axes_key(gid, cp._axes_hosts(man))


def bulk(prop="fontsize", value=7, roles="all", axes=None, cid="a1"):
    select = {"roles": roles}
    if axes is not None:
        select["axes"] = axes
    return {"comment_id": cid, "select": select, "prop": prop, "value": value}


def propose(rules, man, groups=(), **kw):
    obj = {"groups": list(groups), "bulk": rules, "unhandled": [], "intent": "edit"}
    kw.setdefault("comment_ids", {"a1"})
    kw.setdefault("advice", True)
    kw.setdefault("max_per_group", cp.MAX_ASSISTANT_CHANGES_PER_GROUP)
    return cp.validate_proposal(obj, man, **kw)


def changed(out, cid="a1"):
    return {
        (c["gid"], c["prop"]): c["value"]
        for g in out["groups"]
        if g["comment_id"] == cid
        for c in g["changes"]
    }


# --------------------------------------------------------------------------- 元素表：按子图均摊 + 瘦身
def test_every_subplot_gets_table_rows_instead_of_the_first_one_filling_the_budget():
    man = grid_manifest()
    table = cp.element_table(man)
    per_axes = {}
    for row in table:
        per_axes.setdefault(owner(row["gid"], man), []).append(row["gid"])
    assert {f"axes_{a}" for a in range(6)} <= set(per_axes), per_axes
    # 均摊：最多的子图不会比最少的多出一圈以上
    sizes = [len(per_axes[f"axes_{a}"]) for a in range(6)]
    assert max(sizes) - min(sizes) <= 1, sizes
    assert len(cp._dumps(table)) <= cp.MAX_TABLE_CHARS


def test_ticklabels_still_come_after_the_rest_even_when_interleaved():
    man = grid_manifest()
    gids = [r["gid"] for r in cp.element_table(man, max_chars=10**6)]
    roles = {e["gid"]: e["role"] for e in man["elements"]}
    first_tick = min(i for i, g in enumerate(gids) if roles[g] == "ticklabel")
    assert all(roles[g] == "ticklabel" for g in gids[first_tick:])


def test_non_focus_rows_are_slim_and_focus_rows_keep_every_prop():
    man = grid_manifest(n_axes=2, per_axes=4)
    focus = "axes_1.t1"
    table = {r["gid"]: r for r in cp.element_table(man, focus_gids=[focus])}
    full = {p["prop"] for p in table[focus]["props"]}
    slim = {p["prop"] for p in table["axes_0.t1"]["props"]}
    assert {"rotation", "stroke_width"} <= full  # 意见锚到的：全部属性
    assert (
        slim <= set(cp._TEXT_SLIM) and {"text", "fontsize", "color"} <= slim
    )  # 其余：只有常用属性
    assert "rotation" not in slim and "stroke_width" not in slim
    # 少给的属性名没有消失：摘要的 more_props 里仍然列着（模型知道它们存在）
    summary = {r["role"]: r for r in cp.figure_summary(man)["roles"]}
    assert {"rotation", "stroke_width"} <= set(summary["title"]["more_props"])


def test_long_enum_options_are_written_once_then_referenced():
    man = grid_manifest(n_axes=1, per_axes=4)
    table = cp.element_table(man)
    rows = [
        next(p for p in r["props"] if p["prop"] == "fontfamily")
        for r in table
        if r["role"] != "axes" and any(p["prop"] == "fontfamily" for p in r["props"])
    ]
    assert rows[0]["options"] == FAMILIES
    assert all("options" not in r and r["options_same_as"] for r in rows[1:])
    first_gid = next(
        t["gid"] for t in table if any(p.get("options") == FAMILIES for p in t["props"])
    )
    assert {r["options_same_as"] for r in rows[1:]} == {first_gid}


# --------------------------------------------------------------------------- 摘要：有界、不含图内文字、数得出表外的元素
def test_summary_counts_every_visible_element_and_carries_no_text():
    man = grid_manifest()
    man["elements"].append(text_el("axes_0.hidden", "title", visible=False))
    summary = cp.figure_summary(man)
    blob = json.dumps(summary, ensure_ascii=False)
    assert SECRET not in blob  # 文字类属性（text / label）与元素 label 结构上进不了摘要
    roles = {r["role"]: r for r in summary["roles"]}
    visible = [e for e in man["elements"] if e["role"] == "title" and e["gid"] != "axes_0.hidden"]
    assert roles["title"]["count"] == len(visible)  # 隐藏的不数
    assert [a["gid"] for a in summary["axes"]][:6] == [f"axes_{a}" for a in range(6)]
    assert all(set(a) <= {"gid", "label", "bbox"} for a in summary["axes"])
    assert len(blob) <= cp.MAX_SUMMARY_CHARS
    sizes = dict((v, n) for v, n in roles["title"]["values"]["fontsize"])
    assert sum(sizes.values()) == len(visible)


def test_summary_is_bounded_when_the_figure_is_huge():
    man = grid_manifest(n_axes=6, per_axes=200, size_of=lambda a, i: 4 + (a * 200 + i) % 40)
    summary = cp.figure_summary(man)
    assert len(cp._dumps(summary)) <= cp.MAX_SUMMARY_CHARS
    values = next(r for r in summary["roles"] if r["role"] == "title")["values"]["fontsize"]
    assert len(values) <= cp.MAX_SUMMARY_VALUES + 1  # 多出的并成一行「其余」
    tiny = cp.figure_summary(man, max_chars=800)
    assert len(cp._dumps(tiny)) <= 800


def test_every_fontsize_element_is_in_the_table_or_selected_by_bulk_with_the_summary_listing_its_role():
    """目标（任务书）：带 fontsize 的元素要么进表、要么被摘要覆盖且能被 bulk 选中。"""
    man = grid_manifest()
    in_table = {r["gid"] for r in cp.element_table(man)}
    summary_roles = {r["role"] for r in cp.figure_summary(man)["roles"]}
    targets = {e["gid"] for e, _p in cp.bulk_targets(man, cp.clean_bulk([bulk()])[0])}
    for e in man["elements"]:
        if any(f["prop"] in ("fontsize", "tick_fontsize") for f in e["editable"]):
            assert e["gid"] in in_table or (e["role"] in summary_roles and e["gid"] in targets), e[
                "gid"
            ]
    assert len(in_table) < len(targets)  # 确实有表外的元素，bulk 才是必要的


# --------------------------------------------------------------------------- bulk 展开
def test_bulk_expands_on_the_full_manifest_beyond_the_table_and_beyond_sixty():
    man = grid_manifest()
    out = propose([bulk()], man)
    got = changed(out)
    want = {
        (e["gid"], "fontsize")
        for e in man["elements"]
        if any(f["prop"] == "fontsize" for f in e["editable"])
        and dict((f["prop"], f["value"]) for f in e["editable"])["fontsize"] != 7
    }
    want |= {
        ("axes_6.colorbar", "tick_fontsize"),
        ("axes_7.colorbar", "tick_fontsize"),
    }  # 色条刻度字号并入「字号」
    assert set(got) == want and all(v == 7 for v in got.values())
    assert len(got) > cp.MAX_CHANGES  # 不被 MAX_CHANGES=60 卡住
    assert out["unhandled"] == []
    assert out["bulk"] == [bulk()]
    table_gids = {r["gid"] for r in cp.element_table(man)}
    assert any(g not in table_gids for g, _p in got)  # 展开靠的是完整 manifest，不是被截断的表


def test_bulk_skips_hidden_elements_and_those_already_at_the_target():
    man = grid_manifest(n_axes=1, per_axes=4, size_of=lambda a, i: 7.0 if i == 0 else 8.0)
    man["elements"].append(text_el("axes_0.hid", "text", 8.0, visible=False))
    got = changed(propose([bulk()], man))
    assert ("axes_0.hid", "fontsize") not in got
    assert (
        "axes_0.t0",
        "fontsize",
    ) not in got  # 本来就是 7：不展开（否则 effective_changes 记 no_effect）
    assert ("axes_0.t1", "fontsize") in got


def test_bulk_checks_each_expanded_value_against_that_elements_own_limits():
    man = grid_manifest(n_axes=1, per_axes=4)
    man["elements"][2] = text_el("axes_0.t0", "title", 8.0, fmax=6)  # 上限 6：7 不合它的范围
    out = propose([bulk()], man)
    got = changed(out)
    assert ("axes_0.t0", "fontsize") not in got and ("axes_0.t1", "fontsize") in got
    assert out["unhandled"] == []  # 一个元素不合格不拖累整条意见；覆盖率如实报


def test_an_explicit_change_wins_over_bulk_on_the_same_element_and_prop():
    man = grid_manifest(n_axes=1, per_axes=4)
    explicit = {
        "comment_id": "a1",
        "changes": [{"gid": "axes_0.t1", "prop": "fontsize", "value": 12}],
    }
    out = propose([bulk()], man, groups=[explicit])
    got = changed(out)
    assert got[("axes_0.t1", "fontsize")] == 12
    assert got[("axes_0.t2", "fontsize")] == 7
    assert out["unhandled"] == []  # 让位是静默的，不记 conflict


def test_bulk_can_be_limited_to_a_subplot_and_includes_its_colorbar():
    man = grid_manifest()
    got = changed(propose([bulk(axes=["axes_0"])], man))
    assert got and all(owner(g, man) == "axes_0" for g, _p in got)
    assert ("axes_6.colorbar", "tick_fontsize") in got  # 宿主 axes_0 的色条
    assert ("axes_7.colorbar", "tick_fontsize") not in got


def test_bulk_roles_limit_the_kind_of_element():
    man = grid_manifest(n_axes=1, per_axes=8)
    got = changed(propose([bulk(roles=["title"])], man))
    roles = {e["gid"]: e["role"] for e in man["elements"]}
    assert got and {roles[g] for g, _p in got} == {"title"}


def test_bulk_never_changes_text_content_or_hides_whole_axes():
    man = grid_manifest(n_axes=1, per_axes=4)
    assert propose([bulk(prop="text", value="x")], man)["groups"] == []
    out = propose([bulk(prop="visible", value=False, roles=["axes"])], man)
    assert out["groups"] == []


@pytest.mark.parametrize(
    "rule",
    [
        {"comment_id": "a1", "prop": "fontsize", "value": 7},  # 没有 select
        {"comment_id": "a1", "select": {}, "prop": "fontsize", "value": 7},
        {"comment_id": "a1", "select": {"roles": []}, "prop": "fontsize", "value": 7},
        {"comment_id": "a1", "select": {"roles": "title"}, "prop": "fontsize", "value": 7},
        {"comment_id": "a1", "select": {"roles": 3}, "prop": "fontsize", "value": 7},
        {
            "comment_id": "a1",
            "select": {"roles": ["title"], "axes": []},
            "prop": "fontsize",
            "value": 7,
        },
        {
            "comment_id": "a1",
            "select": {"roles": ["title"], "axes": "axes_0"},
            "prop": "fontsize",
            "value": 7,
        },
        {"comment_id": "a1", "select": "all", "prop": "fontsize", "value": 7},
        {"comment_id": "a1", "select": {"roles": "all"}, "prop": "fontsize"},  # 没有 value
    ],
)
def test_a_malformed_select_is_dropped_and_never_read_as_all(rule):
    man = grid_manifest(n_axes=1, per_axes=4)
    assert cp.clean_bulk([rule]) == []
    out = propose([rule], man)
    assert out["groups"] == [] and "bulk" not in out


def test_bulk_for_an_unknown_comment_or_a_prop_nobody_has_is_refused():
    man = grid_manifest(n_axes=1, per_axes=4)
    assert propose([bulk(cid="zz")], man)["groups"] == []
    out = propose([bulk(prop="no_such_prop")], man)
    assert (
        out["groups"] == [] and {"comment_id": "a1", "reason": "not_editable"} in out["unhandled"]
    )


def test_bulk_everything_already_at_the_target_is_no_change_needed():
    man = grid_manifest(n_axes=1, per_axes=4, size_of=lambda a, i: 7.0)
    out = propose([bulk(roles=["title", "axis_label", "text", "ticks"])], man)
    assert out["groups"] == []
    assert {"comment_id": "a1", "reason": "no_change_needed"} in out["unhandled"]


def test_bulk_total_is_bounded_and_says_so():
    man = grid_manifest(n_axes=6, per_axes=80, size_of=lambda a, i: 8.0)
    out = propose([bulk()], man)
    assert len(changed(out)) == cp.MAX_BULK_CHANGES
    assert {"comment_id": "a1", "reason": "over_limit"} in out["unhandled"]


def test_bulk_goes_through_the_same_guards_as_a_single_change():
    man = grid_manifest(n_axes=1, per_axes=4)
    man["elements"][0]["editable"].append(field("size_mm", "pair", [100.0, 80.0]))
    out = propose([bulk(prop="size_mm", value=[50, 40])], man, instruction="把字号改小一点")
    assert out["groups"] == []  # 用户没提尺寸：size_locked 对批量照样拦
    assert {"comment_id": "a1", "reason": "size_locked"} in out["unhandled"]


def test_a_bulk_comment_that_also_needs_a_script_gives_no_half_plan():
    man = grid_manifest(n_axes=1, per_axes=4)
    obj = {
        "groups": [],
        "bulk": [bulk()],
        "unhandled": [{"comment_id": "a1", "reason": "needs_script"}],
        "intent": "edit",
    }
    out = cp.validate_proposal(obj, man, comment_ids={"a1"}, advice=True)
    assert out["groups"] == [] and "bulk" not in out


def test_a_question_never_carries_bulk():
    man = grid_manifest(n_axes=1, per_axes=4)
    obj = {"bulk": [bulk()], "intent": "question", "reply": "1. 字号偏大"}
    out = cp.validate_proposal(obj, man, comment_ids={"a1"}, advice=True)
    assert out["groups"] == [] and "bulk" not in out


def test_bulk_alone_without_a_groups_key_is_a_valid_proposal():
    man = grid_manifest(n_axes=1, per_axes=4)
    obj = {"bulk": [bulk()], "unhandled": [], "intent": "edit"}
    assert changed(cp.validate_proposal(obj, man, comment_ids={"a1"}, advice=True))
    with pytest.raises(ValueError):
        cp.validate_proposal({"unhandled": []}, man, comment_ids={"a1"}, advice=True)


def test_review_source_accepts_bulk_too():
    man = grid_manifest(n_axes=1, per_axes=4)
    obj = {"groups": [], "bulk": [bulk(cid="c1")], "unhandled": []}
    out = cp.validate_proposal(obj, man, comment_ids={"c1"})
    assert out["groups"][0]["comment_id"] == "c1" and len(out["groups"][0]["changes"]) > 3


# --------------------------------------------------------------------------- 覆盖率
def after_manifest(before, values):
    out = json.loads(json.dumps(before))
    for e in out["elements"]:
        for f in e["editable"]:
            if (e["gid"], f["prop"]) in values:
                f["value"] = values[(e["gid"], f["prop"])]
    return out


def test_coverage_reports_every_rule_with_matched_and_reached_from_the_real_manifests():
    man = grid_manifest(n_axes=1, per_axes=4)
    out = propose([bulk()], man)
    got = changed(out)
    after = after_manifest(man, got)
    (full_row,) = cp.bulk_coverage(man, after, out["bulk"])
    assert full_row["reached"] == full_row["matched"] > 0
    # 一个元素渲染后没生效：覆盖率靠改后的真实值，不是提议里的值
    miss = next(iter(got))
    after = after_manifest(man, {**got, miss: 8.0})
    (row,) = cp.bulk_coverage(man, after, out["bulk"])
    assert (row["comment_id"], row["prop"], row["value"]) == ("a1", "fontsize", 7)
    assert row["reached"] == row["matched"] - 1
    # 一个因范围不合没改的元素：matched 里有它、reached 里没有
    man2 = json.loads(json.dumps(man))
    man2["elements"][2] = text_el("axes_0.t0", "title", 8.0, fmax=6)
    out2 = propose([bulk()], man2)
    (row2,) = cp.bulk_coverage(man2, after_manifest(man2, changed(out2)), out2["bulk"])
    assert row2["reached"] == row2["matched"] - 1
    # 没达到的分布按规则自己的选择范围记（role / 子图 → 个数）；全达到的不带
    assert row2["gaps"] == {"roles": {"title": 1}, "axes": {"axes_0": 1}}
    assert "gaps" not in full_row


def test_coverage_gaps_stay_inside_the_rule_selection():
    """只要求改第一个子图（`select.axes`）：第二个子图没改的元素不进分布（Codex P2：前端曾按全图另判）。"""
    man = grid_manifest(n_axes=2, per_axes=4)
    rule = bulk(roles=["title"], axes=["axes_0"])
    out = propose([rule], man)
    after = after_manifest(man, {})  # 一处都没改到
    (row,) = cp.bulk_coverage(man, after, out["bulk"])
    assert row["reached"] < row["matched"]
    assert set(row["gaps"]["axes"]) == {"axes_0"} and set(row["gaps"]["roles"]) == {"title"}
    assert sum(row["gaps"]["roles"].values()) == row["matched"] - row["reached"]


def test_the_plan_carries_coverage_for_bulk_rules_and_nothing_without_bulk():
    man = grid_manifest(n_axes=1, per_axes=4)
    comments = [{"id": "a1", "anchor": {"kind": "overall"}, "text": "所有字号改 7"}]
    out = propose([bulk()], man)
    got = changed(out)

    def plan_for(after_values):
        after = after_manifest(man, after_values)
        groups, unhandled = cp.effective_changes(man, after, out)
        cand, _p = cp.candidate_patches([], out, man)
        groups = cp.attach_patches(groups, cand)
        return cp.build_plan(
            plan_id="a" * 24,
            target="Kin.pdf",
            base_fingerprint="f",
            comments=comments,
            groups=groups,
            unhandled=unhandled,
            source="assistant",
        )

    full = plan_for(got)
    (full_row,) = full["coverage"]  # 全达到也带：前端据此说「全部已改」
    assert full_row["reached"] == full_row["matched"] and len(full["groups"][0]["changes"]) == len(
        got
    )
    assert all("coverage" not in g for g in full["groups"])
    miss = next(iter(got))
    short = plan_for({**got, miss: 8.0})
    (row,) = short["coverage"]
    assert set(row) == {"comment_id", "prop", "value", "matched", "reached", "gaps"}
    assert row["matched"] - row["reached"] == 1


def test_the_bulk_rules_survive_the_pipeline_that_rebuilds_the_proposal():
    man = grid_manifest(n_axes=1, per_axes=4)
    out = propose([bulk()], man)
    cand, p2 = cp.candidate_patches([], out, man)
    assert p2["bulk"] == out["bulk"]
    assert cp._with_carried(out, lambda p: [])["bulk"] == out["bulk"]
    assert cp.link_changes(out, man)["bulk"] == out["bulk"]
    assert cp.require_log_lower_limits(out, man)["bulk"] == out["bulk"]


def test_a_plan_without_bulk_is_unchanged():
    man = grid_manifest(n_axes=1, per_axes=4)
    plain = cp.validate_proposal(
        {
            "groups": [
                {
                    "comment_id": "a1",
                    "changes": [{"gid": "axes_0.t0", "prop": "fontsize", "value": 9}],
                }
            ],
            "unhandled": [],
        },
        man,
        comment_ids={"a1"},
    )
    assert "bulk" not in plain


# --------------------------------------------------------------------------- 提示词
def test_prompt_has_the_summary_block_outside_the_trimmed_element_list_and_both_prompts_teach_bulk():
    man = grid_manifest()
    table = cp.element_table(man)
    summary = cp.figure_summary(man)
    comments = [{"id": "a1", "anchor": {"kind": "overall"}, "text": "所有的字体都改为7pt大小"}]
    system, user = cp.build_review_prompt(comments, table, "assistant", summary=summary)
    assert "<figure_summary>" in user and "</figure_summary>" in user
    assert len(system) + len(user) <= cp.MODEL_MAX_INPUT_CHARS  # 没触发从表尾砍元素
    assert all(f'"gid":"{r["gid"]}"' in user for r in table)  # 表一行没少
    assert SECRET not in user.split("<figure_summary>")[1].split("</figure_summary>")[0]
    review_system, _ = cp.build_review_prompt(comments, table, "review", summary=summary)
    for text in (system, review_system):
        assert "`bulk`" in text and "<figure_summary>" in text and "options_same_as" in text
    assert "<figure_summary>" not in cp.build_review_prompt(comments, table)[1]


def test_the_input_is_no_bigger_than_before_the_change():
    """隐私口径：发给模型的内容只少不多——元素表 + 摘要合计不超过改前的表上限 30,000。"""
    assert cp.MAX_TABLE_CHARS + cp.MAX_SUMMARY_CHARS <= 30_000
    man = grid_manifest(n_axes=6, per_axes=200)
    assert len(cp._dumps(cp.element_table(man))) + len(cp._dumps(cp.figure_summary(man))) <= 30_000


# --------------------------------------------------------------------------- 引出 warning 的批量改动：二分的试渲染预算够不够
@pytest.mark.parametrize("bad_count", [1, 2])
def test_a_few_bad_changes_inside_a_big_bulk_group_are_shed_within_the_trial_budget(bad_count):
    man = grid_manifest(n_axes=6, per_axes=60, size_of=lambda a, i: 8.0)
    out = propose([bulk()], man)
    (group,) = out["groups"]
    assert len(group["changes"]) > 250
    bad = {c["gid"] for c in group["changes"][:: len(group["changes"]) // bad_count][:bad_count]}
    calls = {"n": 0}

    def override(patches):
        calls["n"] += 1
        hit = any(p["gid"] in bad and p["value"] == 7 for p in patches)
        return {"warnings": ["应用失败（模拟）"] if hit else [], "manifest": man}

    proposal, cand, shed = cp.shed_warning_changes(out, [], man, set(), override)
    assert shed == ["a1"]
    left = {c["gid"] for g in proposal["groups"] for c in g["changes"]}
    assert not (bad & left) and len(left) == len(group["changes"]) - bad_count
    assert len(cand) == len(left)
    assert calls["n"] <= cp.warning_trial_budget(out) + 2  # 收尾再核一次的那几次渲染不在二分预算里
    assert cp.warning_trial_budget(out) > cp.MAX_WARNING_TRIALS  # 大组给的预算比基础值多
    small = {"groups": [{"comment_id": "a1", "changes": group["changes"][:12]}], "unhandled": []}
    assert cp.warning_trial_budget(small) == cp.MAX_WARNING_TRIALS  # 逐条给的小组不变


def _twin_manifest():
    """真 worker 对「子图 1 + twinx 右轴 + 子图 2 带色条」产出的随行关系（`follow_gids`）：孪生轴**双向**、色条**单向**。"""

    def lab(gid):
        return text_el(gid, "axis_label", 9.0)

    return {
        "elements": [
            axes_el("axes_0", "子图 1", follow=["axes_2"]),
            lab("axes_0.ylabel"),
            axes_el("axes_1", "子图 2", follow=["axes_3"]),
            lab("axes_1.ylabel"),
            axes_el("axes_2", "子图 1（右轴）", follow=["axes_0"]),
            lab("axes_2.ylabel"),
            axes_el("axes_3", "色条轴"),
            lab("axes_3.ylabel"),
        ]
    }


def _selected(man, axes):
    rule = cp.clean_bulk([bulk(roles=["axis_label"], axes=axes)])[0]
    return {e["gid"] for e, _p in cp.bulk_targets(man, rule)}


def test_twin_axes_follow_is_bidirectional_not_ownership():
    """孪生轴随行是双向的：不能把它当宿主归属反转——选 axes_0 时 axes_0 自己的元素一定在内，孪生轴一并纳入，色条仍并入宿主。"""
    man = _twin_manifest()
    assert cp._axes_hosts(man) == {"axes_3": "axes_1"}  # 只有色条并入宿主
    assert _selected(man, ["axes_0"]) == {"axes_0.ylabel", "axes_2.ylabel"}
    assert _selected(man, ["axes_2"]) == {"axes_0.ylabel", "axes_2.ylabel"}  # 选孪生轴也带上主轴
    assert _selected(man, ["axes_1"]) == {"axes_1.ylabel", "axes_3.ylabel"}  # 色条并入宿主
    assert _selected(man, ["axes_0", "axes_1"]) == {
        "axes_0.ylabel",
        "axes_1.ylabel",
        "axes_2.ylabel",
        "axes_3.ylabel",
    }


def test_a_followup_about_the_result_gets_the_check_line_and_a_rule_to_answer_from_it():
    man = grid_manifest(n_axes=1, per_axes=4)
    check = "核对（已应用）：fontsize → 7：共 62 处，已达到 11 处"
    turn = {"user": "所有的字体都改为7pt大小", "assistant": check}
    comments = [{"id": "a1", "anchor": {"kind": "overall"}, "text": "你确定改成 7pt 了吗"}]
    system, user = cp.build_review_prompt(
        comments, cp.element_table(man), "assistant", previous_turn=turn
    )
    block = user.split("\n<previous_turn>\n")[1].split("\n</previous_turn>")[0]
    assert check in block  # 只有属性名与数字，进上一轮的数据块
    assert "核对（已应用）" in system and "question" in system.split("核对（已应用）")[1][:400]
    assert "还没有应用" in system  # 没应用 / 撤销过的方案不当成图上的实际结果
    assert (
        "核对（已应用）" not in cp.build_review_prompt(comments, cp.element_table(man), "review")[0]
    )
