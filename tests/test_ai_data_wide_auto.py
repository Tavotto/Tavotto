"""「读懂数据」判数据排布、两边都同意才自动套用（维护者 2026-12-13 裁决，ADR 0178 修订）。

判据的主语：模型的 `layout` 判断 → 建议里的 `answers.wide`（前端照常自动套用）。只有模型说了**且**形状判据 `wide_options` 也认才给；
模型乱写的取值只丢这一项、不拖垮列角色回答；模型没说就与从前逐字相同。
"""

from __future__ import annotations

import pytest

from tavotto.engine import ai_data_figure as adf, ai_data_propose as P, ai_data_roles as R

XY = "strain_1,stress_MPa_1,strain_2,stress_MPa_2\n" + "".join(
    f"{i / 100},{i * 3 + 1},{i / 90},{i * 4 - 1}\n" for i in range(10)
)
XY_PAIRS = [["strain_1", "stress_MPa_1"], ["strain_2", "stress_MPa_2"]]
BLOCKED = (
    "before_A,before_B,after_A,after_B\nnm,nm,nm,nm\n"
    "0.44,0.62,0.39,0.56\n0.51,0.47,0.36,0.42\n0.40,0.58,0.33,0.45\n"
    "0.49,0.54,0.38,0.49\n0.45,0.50,0.34,0.44\n"
)
GROUPS = "Vehicle,Low dose,High dose\n" + "".join(
    f"{10 + i % 3},{12 + i % 2},{15 + i % 4}\n" for i in range(8)
)
LONG = "time,value\n" + "".join(f"{i},{i * 2}\n" for i in range(10))
TWO = "method_A,method_B\n" + "".join(f"{10 + i % 3},{11 + i % 4}\n" for i in range(8))
TEXT = "sample,value\n" + "".join(f"S{i},{i * 2}\n" for i in range(10))


def _derive(tmp_path, text, shape_extra):
    p = tmp_path / "t.csv"
    p.write_text(text, encoding="utf-8")
    entry = adf.profile_folder(tmp_path).tables[0]
    values = adf.inspect_data_source(p, v2=True)
    cols = [{"name": c, "role": "measure"} for c in values.columns]
    shape = R.validate_roles_shape({"columns": cols, "picks": {}, "cells": [], **shape_extra})
    return R.derive(entry, values, R.Judgement(shape), None)


@pytest.mark.parametrize(("text", "layout"), [(XY, "xy_pairs"), (GROUPS, "groups")])
def test_model_and_shape_agree_so_the_layout_is_suggested(tmp_path, text, layout):
    extra = {"xy_pairs": XY_PAIRS} if layout == "xy_pairs" else {}
    u = _derive(tmp_path, text, {"layout": layout, **extra})
    assert u.wide == layout
    assert u.to_payload("t.csv")["answers"] == {"wide": layout}  # 排布定了列角色，不另带列选择
    assert not u.empty


@pytest.mark.parametrize(
    ("text", "layout"),
    [(GROUPS, "xy_pairs"), (TEXT, "xy_pairs"), (TEXT, "groups"), (LONG, "groups"), (TWO, "groups")],
    ids=["odd-columns", "text-pairs", "text-groups", "ordered-column", "two-columns"],
)
def test_shape_disagrees_so_nothing_is_applied(tmp_path, text, layout):
    extra = {"xy_pairs": [["sample", "value"], ["sample", "value"]]} if layout == "xy_pairs" else {}
    u = _derive(tmp_path, text, {"layout": layout, **extra})
    assert u.wide is None
    assert "wide" not in u.to_payload("t.csv")["answers"]


def test_a_column_subset_keeps_the_picks_instead_of_the_layout(tmp_path):
    """Codex #2845 P1：「只比 Vehicle 和 Low dose」——模型给了排布也给了部分列，排布会把整张表画进去，所以不采纳，照旧给列选择。"""
    u = _derive(
        tmp_path, GROUPS, {"layout": "groups", "picks": {"y": ["Vehicle", "Low dose"], "x": "none"}}
    )
    assert u.wide is None
    assert u.to_payload("t.csv")["answers"].get("y") == ["Vehicle", "Low dose"]


def test_without_a_layout_the_answer_is_unchanged(tmp_path):
    with_none = _derive(tmp_path, XY, {})
    assert with_none.wide is None and "wide" not in with_none.to_payload("t.csv")["answers"]


def test_a_bad_layout_value_drops_only_that_item():
    shape = R.validate_roles_shape(
        {"columns": [{"name": "a", "role": "measure"}], "picks": {}, "cells": [], "layout": "bogus"}
    )
    assert "layout" not in shape and shape["columns"] == [{"name": "a", "role": "measure"}]


def test_the_prompt_describes_both_layouts():
    p = R.system_prompt()
    assert "`layout`" in p and '"groups"' in p and '"xy_pairs"' in p


@pytest.mark.parametrize(
    "extra",
    [
        {},
        {"xy_pairs": [["before_A", "after_A"], ["before_B", "after_B"]]},
        {"xy_pairs": [["before_A", "before_B"]]},
        {"xy_pairs": [["before_B", "before_A"], ["after_A", "after_B"]]},
        {"xy_pairs": [["before_A", "before_B"], ["before_A", "before_B"]]},
        {"xy_pairs": "before_A,before_B,after_A,after_B"},
    ],
    ids=["layout-only", "nonadjacent", "partial", "reversed-axis", "duplicate", "malformed"],
)
def test_auto_xy_pairing_does_not_infer_column_identities(tmp_path, monkeypatch, extra):
    u = _derive(tmp_path, BLOCKED, {"layout": "xy_pairs", **extra})
    assert u.roles
    answers = u.to_payload("t.csv")["answers"]
    assert "wide" not in answers
    monkeypatch.setattr(P, "CANDIDATE_ROOT", tmp_path / "candidates")
    out = P.propose(
        tmp_path,
        project="regression",
        folder=None,
        table="t.csv",
        render="lazy",
        understand=False,
        answers=answers,
    )
    assert out["kind"] == "candidates"
    assert "xy_pairs" in out["roles"]["wide_options"]  # 提供手动排布，不要禁用
    assert "pairs" not in out["roles"]


def test_agreed_xy_pairs_reach_the_proposed_recipe(tmp_path, monkeypatch):
    u = _derive(tmp_path, XY, {"layout": "xy_pairs", "xy_pairs": XY_PAIRS})
    monkeypatch.setattr(P, "CANDIDATE_ROOT", tmp_path / "candidates")
    out = P.propose(
        tmp_path,
        project="control",
        folder=None,
        table="t.csv",
        render="lazy",
        understand=False,
        answers=u.to_payload("t.csv")["answers"],
    )
    assert out["kind"] == "candidates"
    assert out["roles"]["pairs"] == XY_PAIRS
    recipes = [i.recipe for i in P._SESSIONS[out["session"]].items.values()]
    assert recipes
    for recipe in recipes:
        assert list(zip(recipe.stack_xs, recipe.stack)) == [tuple(pair) for pair in XY_PAIRS]


def _derive_roles(tmp_path, text, roles, shape_extra):
    p = tmp_path / "t.csv"
    p.write_text(text, encoding="utf-8")
    entry = adf.profile_folder(tmp_path).tables[0]
    values = adf.inspect_data_source(p, v2=True)
    cols = [{"name": c, "role": roles.get(c, "measure")} for c in values.columns]
    shape = R.validate_roles_shape({"columns": cols, "cells": [], **shape_extra})
    return R.derive(entry, values, R.Judgement(shape), None)


XY_X = {"strain_1": "ordered_x", "strain_2": "ordered_x"}
XY_Y = ["stress_MPa_1", "stress_MPa_2"]


@pytest.mark.parametrize(
    ("roles", "picks"),
    [
        (XY_X, {}),
        (XY_X, {"x": "strain_1", "y": XY_Y}),
        ({}, {"x": "none", "y": XY_Y}),
        ({}, {"y": XY_Y}),
    ],
    ids=["x-roles", "x-and-y-picks", "no-x-all-y", "all-y"],
)
def test_picks_consistent_with_the_pairs_still_apply_the_layout(tmp_path, roles, picks):
    """真机评测 LC-09（2026-12-14）：模型把 strain 列标成横轴、或点名全部应力列，按角色推出的选择只是配对的自然结果——照样套用。"""
    u = _derive_roles(
        tmp_path, XY, roles, {"picks": picks, "layout": "xy_pairs", "xy_pairs": XY_PAIRS}
    )
    assert u.wide == "xy_pairs"
    assert u.to_payload("t.csv")["answers"] == {"wide": "xy_pairs"}


@pytest.mark.parametrize(
    "picks",
    [
        {"y": ["stress_MPa_1"]},
        {"x": "stress_MPa_1"},
        {"y": ["strain_2", "stress_MPa_2"]},
        {"group": "strain_1"},
    ],
    ids=["one-pair-only", "x-is-a-y-column", "y-includes-an-x-column", "group"],
)
def test_picks_that_disagree_with_the_pairs_keep_the_picks(tmp_path, picks):
    u = _derive_roles(
        tmp_path, XY, {}, {"picks": picks, "layout": "xy_pairs", "xy_pairs": XY_PAIRS}
    )
    assert u.wide is None


@pytest.mark.parametrize(
    "roles",
    [
        {**XY_X, "stress_MPa_2": "error"},
        {**XY_X, "stress_MPa_2": "other"},
        {"strain_1": "ordered_x", "strain_2": "ordered_x", "stress_MPa_1": "ordered_x"},
        {"strain_1": "note"},
    ],
    ids=["y-is-error", "y-is-other", "y-is-ordered-x", "x-is-note"],
)
def test_roles_that_disagree_with_the_pairs_keep_the_picks(tmp_path, roles):
    """Codex #2926 P1：模型把某对的纵轴列标成误差 / 其它，套用排布会把它当测量值画回去——不套用。"""
    u = _derive_roles(
        tmp_path, XY, roles, {"picks": {}, "layout": "xy_pairs", "xy_pairs": XY_PAIRS}
    )
    assert u.wide is None
