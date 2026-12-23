# ruff: noqa: F811 - `project` 是从 test_ai_data_propose 导入的 fixture，用例参数同名
"""Bland-Altman（ADR 0178 修订 2026-12-23）：偏倚与界限是表里现成的常数列才画成横线，不替用户算；长得像的表照旧。"""

from __future__ import annotations

import pytest

from tavotto.engine import ai_data_conventions as C
from tests.test_ai_data_forest import ask, codes
from tests.test_ai_data_propose import commit, project  # noqa: F401

NAMES = ["Mean", "Difference", "Bias", "Lower LoA", "Upper LoA"]


@pytest.mark.parametrize(
    ("nums", "want"),
    [
        (NAMES, tuple(NAMES)),
        (["均值", "差值", "偏倚", "一致性界限下限", "一致性界限上限"],) * 2,
        (["Mean", "Difference"], None),  # 没有界限：不替用户算
        (["Mean", "Difference", "Bias", "Lower CI", "Upper CI"], None),
        (["Mean", "Difference", "Bias", "LoA"], None),
        (["Meander", "Diffusion", "Biased", "Lower LoA", "Upper LoA"], None),
    ],
)
def test_agreement_names(nums, want):
    assert C.agreement_names(nums) == (want and tuple(want))


ROWS = [(16 + i, (-1) ** i * 0.3 * (i % 5), 0.18, -1.48, 1.84) for i in range(12)]


def test_scatter_with_three_verified_lines(project):
    _m, client, figs, _s = project
    out = ask(client, figs, NAMES, ROWS)
    assert codes(out) == ["scatter"]
    assert out["roles"]["x"] == "Mean" and out["roles"]["y"] == ["Difference"]
    done = commit(client, out["session"], out["items"][0]["id"]).get_json()
    assert done["data_check"] == "verified", done
    (path,) = (figs / "data" / "tavotto_figures").glob("*_figure*.py")
    script = path.read_text("utf-8")
    assert "REFS = ['Bias', 'Lower LoA', 'Upper LoA']" in script and "axhline" in script


def test_the_constants_may_be_written_only_once(project):
    _m, client, figs, _s = project
    rows = [ROWS[0], *((*r[:2], "", "", "") for r in ROWS[1:])]
    out = ask(client, figs, NAMES, rows)
    assert codes(out) == ["scatter"]
    done = commit(client, out["session"], out["items"][0]["id"]).get_json()
    assert done["data_check"] == "verified", done


@pytest.mark.parametrize(
    "rows",
    [
        [*ROWS[:-1], (*ROWS[-1][:2], 0.2, -1.48, 1.84)],  # 偏倚不是常数
        [(*r[:2], 0.18, 1.84, -1.48) for r in ROWS],  # 上下界限写反
    ],
)
def test_columns_that_are_not_levels_are_left_alone(project, rows):
    _m, client, figs, _s = project
    out = ask(client, figs, NAMES, rows)
    assert not any((i.get("values") or {}).get("ref_lines") for i in out.get("items") or [])
    assert codes(out) != ["scatter"]


def test_picking_another_column_brings_the_usual_figures_back(project):
    _m, client, figs, _s = project
    out = ask(client, figs, NAMES, ROWS, answers={"y": "Bias"})
    assert out["roles"]["y"] == ["Bias"]


def test_no_horizontal_axis_is_not_overridden(project):
    _m, client, figs, _s = project
    out = ask(client, figs, NAMES, ROWS, answers={"x": "none", "y": "unsure"})
    assert not any((i.get("values") or {}).get("ref_lines") for i in out.get("items") or [])
    assert (out["roles"] or {}).get("x") != "Mean"


@pytest.mark.parametrize("answers", [{"wide": "groups"}, {"x": "none", "y": "Difference"}])
def test_an_explicit_layout_or_no_x_axis_is_not_replaced(project, answers):
    _m, client, figs, _s = project
    out = ask(client, figs, NAMES, ROWS, answers=answers)
    assert out["items"]
    assert not any((i.get("values") or {}).get("ref_lines") for i in out["items"])
    assert out["roles"]["x"] != "Mean"


def test_a_layout_that_does_not_fit_counts_as_not_picked(project):
    _m, client, figs, _s = project
    out = ask(client, figs, NAMES, ROWS, answers={"wide": "xy_pairs"})
    assert codes(out) == ["scatter"] and out["roles"]["x"] == "Mean"
