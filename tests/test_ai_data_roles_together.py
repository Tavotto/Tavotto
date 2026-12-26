"""「读懂数据」的回答整套采用还是整套不采用（ADR 0178 修订 2026-12-25）：模型说全了「没有横轴、按哪列分组、比较哪一列」就一起采纳；
规则凭表头或取值定下的专用图（热图、场图、生存曲线、现成误差列）不被逐列的笼统判断换掉。"""

from __future__ import annotations

import pytest

from tavotto.engine import ai_data_figure as adf, ai_data_recipe as recipe, ai_data_roles as R


def _read(tmp_path, header, rows):
    p = tmp_path / "t.csv"
    p.write_text("\n".join(",".join(map(str, r)) for r in [header, *rows]) + "\n", encoding="utf-8")
    return adf.profile_folder(tmp_path).tables[0], adf.inspect_data_source(p, v2=True)


def _answers(entry, values, roles, picks, fixed=None, hint=None):
    cols = [{"name": c, "role": r} for c, r in roles.items()]
    shape = R.validate_roles_shape({"columns": cols, "picks": picks, "cells": []})
    return R.derive(entry, values, R.Judgement(shape), hint, fixed=fixed).picks


#: 问卷 / 实验记录：文字分组 + 几个数值列；规则会拿 `Age` 当横轴
HEADER = ["Age", "Arm", "Score"]
ROWS = [
    (20 + (i * 7) % 31, arm, round(5 + k + (i * 13 % 10) / 7, 2))
    for k, arm in enumerate(("placebo", "drug"))
    for i in range(12)
]
PICKS = {"x": "none", "y": ["Score"], "group": "Arm"}


def test_a_complete_group_comparison_is_adopted_together(tmp_path):
    entry, values = _read(tmp_path, HEADER, ROWS)
    got = _answers(entry, values, {"Age": "measure", "Arm": "group", "Score": "measure"}, PICKS)
    assert got == {"x": "none", "y": "Score", "group": "Arm"}
    roles = recipe.resolve_roles(entry, None, got)
    assert roles.x_ord is None and roles.cats == ("Arm",) and tuple(roles.ys) == ("Score",)


def test_an_axis_the_model_calls_ordered_is_kept(tmp_path):
    """模型自己把规则选的横轴判成有序量，又说没有横轴：自相矛盾，不整套采用。"""
    entry, values = _read(tmp_path, HEADER, ROWS)
    got = _answers(entry, values, {"Age": "ordered_x", "Arm": "group", "Score": "measure"}, PICKS)
    assert got.get("x") != "none"


@pytest.mark.parametrize(
    "picks",
    [
        {"x": "none", "y": ["Score"], "group": "none"},  # 没说按什么分组
        {"x": "unsure", "y": ["Score"], "group": "Arm"},  # 没说没有横轴
    ],
)
def test_an_incomplete_answer_does_not_remove_the_axis(tmp_path, picks):
    entry, values = _read(tmp_path, HEADER, ROWS)
    roles = {"Age": "measure", "Arm": "group", "Score": "measure"}
    assert _answers(entry, values, roles, picks).get("x") != "none"


def test_a_choice_the_user_made_is_never_replaced(tmp_path):
    entry, values = _read(tmp_path, HEADER, ROWS)
    roles = {"Age": "measure", "Arm": "group", "Score": "measure"}
    got = _answers(entry, values, roles, PICKS, fixed={"x": "Age"})
    assert "x" not in got


def test_a_column_named_in_the_request_wins(tmp_path):
    """用户说看 Weight，模型选了 Score：不许整套换成 Score。"""
    rows = [(a, g, sc, round(60 + (i * 11 % 17) / 3, 2)) for i, (a, g, sc) in enumerate(ROWS)]
    entry, values = _read(tmp_path, [*HEADER, "Weight"], rows)
    roles = {"Age": "measure", "Arm": "group", "Score": "measure", "Weight": "measure"}
    assert _answers(entry, values, roles, PICKS)["y"] == "Score"
    got = _answers(entry, values, roles, PICKS, hint="看 Weight 的差别")
    assert got.get("y") != "Score"


def test_no_axis_and_nothing_else_is_not_an_answer(tmp_path):
    rows = [(round(3 + i * 0.7 % 4, 2), round(9 - i * 1.3 % 5, 2)) for i in range(15)]
    entry, values = _read(tmp_path, ["Height (m)", "Yield (kg)"], rows)
    roles = {"Height (m)": "measure", "Yield (kg)": "measure"}
    assert _answers(entry, values, roles, {"x": "none", "y": [], "group": "none"}) == {}


CURVES = ["Time [min]", *[f"{n} (mAU)" for n in ("cA3", "WT+cA3", "R112A", "T13A", "H15A")]]


@pytest.mark.parametrize("odd_role", ["measure", "note"])
def test_curves_of_one_quantity_are_not_cut_to_the_three_the_model_may_name(tmp_path, odd_role):
    """模型最多点 3 列；其余几条它也判成测量值 = 没有不画的理由。判成别的角色 = 有理由，照旧采纳。"""
    rows = [[i * 0.5, *[round(3 + k + (i * 7 % 11) / 5, 3) for k in range(5)]] for i in range(30)]
    entry, values = _read(tmp_path, CURVES, rows)
    roles = dict(zip(CURVES, ("time", "measure", "measure", "measure", "measure", odd_role)))
    got = _answers(entry, values, roles, {"x": CURVES[0], "y": CURVES[1:4], "group": "none"})
    assert ("y" not in got) == (odd_role == "measure")


FIELD = (
    ["X coordinate (mm)", "Y coordinate (mm)", "Displacement (nm)"],
    [(i, j, round((i - 4) * (j - 3) * 0.11, 3)) for i in range(9) for j in range(8)],
)
ERRORS = (
    ["Stage", "Width mean", "Width sd"],
    [(f"0-{n}", 20 + i * 1.7, 2 + i * 0.1) for i, n in enumerate(("I", "II", "III", "IV", "V"))],
)
DEATHS = (
    ["Days elapsed", "WT", "KO"],
    # 死亡时间不等距：处处等距的 0 / 1 记录和设备逐日状态分不开（`event_table_sure`）
    [(3 + i * 4 + i % 3, 1 if i % 2 else "", "" if i % 2 else 1) for i in range(24)],
)


@pytest.mark.parametrize(
    ("table", "roles", "picks"),
    [
        (
            FIELD,
            ("ordered_x", "ordered_x", "measure"),
            {"x": "unsure", "y": ["Displacement (nm)"], "group": "none"},
        ),
        (
            ERRORS,
            ("group", "measure", "error"),
            {"x": "none", "y": ["Width mean"], "group": "Stage"},
        ),
        (
            DEATHS,
            ("time", "measure", "measure"),
            {"x": "Days elapsed", "y": ["WT", "KO"], "group": "none"},
        ),
    ],
)
def test_figures_settled_by_the_table_are_kept(tmp_path, table, roles, picks):
    entry, values = _read(tmp_path, *table)
    assert recipe.named_figure(entry, values, None, {})
    assert _answers(entry, values, dict(zip(table[0], roles)), picks) == {}
