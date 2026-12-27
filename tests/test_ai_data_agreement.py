# ruff: noqa: F811 - `project` 是从 test_ai_data_propose 导入的 fixture，用例参数同名
"""Bland-Altman（ADR 0178 修订 2026-12-23）：偏倚与界限是表里现成的常数列才画成横线，不替用户算；长得像的表照旧。"""

from __future__ import annotations

from dataclasses import replace

import pytest

from tavotto.engine import ai_data_conventions as C, ai_data_figure as adf, ai_data_recipe as R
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


# ---- 三条线的归属与单位（ADR 0178 修订 2026-12-27）：同一组差值 80–120 mV，偏倚 100、界限 69.01 / 130.99 mV
DIFFS = [80, 90, 100, 110, 120]
LEVELS = (100, 69.00967893034988, 130.99032106965012)


def _table(levels):
    return [(400 + 50 * i, d, *levels) for i, d in enumerate(DIFFS)]


def _scaled(levels, k):
    return tuple(v / k for v in levels)


def _refs(tmp_path, header, levels):
    """`agreement_columns` 给出的线；整张表不当 Bland-Altman = None。"""
    path = tmp_path / "t.csv"
    lines = [header, *([str(v) for v in r] for r in _table(levels))]
    path.write_text("\n".join(",".join(r) for r in lines), "utf-8")
    got = R.agreement_columns(adf.inspect_data_source(path, v2=True))
    return got and got[2]


def _names(diff, ref, mean="Mean"):
    """`diff` / `ref` 里的 `{}` 换成角色词。"""
    roles = ("Bias", "Lower LoA", "Upper LoA")
    return [mean, diff.format("Difference"), *(ref.format(w) for w in roles)]


@pytest.mark.parametrize(
    ("diff", "ref", "k"),
    [
        ("{} A (mV)", "{} A (mV)", 1),
        ("{}_A_mV", "{}_A_mV", 1),
        ("{} (A - B)", "{} A vs B", 1),
        ("{} (mV)", "{}", 1),  # 只有一边写了单位：三个数都能由差值算出来
        ("{}", "{} A (mV)", 1),
        ("{} A (mmHg)", "{} A (mmHg)", 1),  # 单位表里没有的写法：两边一样就行
    ],
)
def test_lines_that_belong_to_the_differences_are_drawn(tmp_path, diff, ref, k):
    header = _names(diff, ref)
    assert _refs(tmp_path, header, _scaled(LEVELS, k)) == tuple(header[2:])


@pytest.mark.parametrize(
    ("diff", "ref", "levels"),
    [
        ("{} A (mV)", "{} A (V)", _scaled(LEVELS, 1000)),
        ("{}_A_mV", "{}_A_V", _scaled(LEVELS, 1000)),
        ("{} A (mV)", "{} A (V)", LEVELS),  # 数值碰巧对得上，写明的单位仍不同
        ("{} (mV)", "{}", _scaled(LEVELS, 1000)),  # 没写单位、数值差 1000 倍
        ("{} (mmHg)", "{} (kPa)", _scaled(LEVELS, 7.5)),
        ("{} A (mV)", "{} B (mV)", (10, 6.9, 13.1)),
        ("{} A (mV)", "{} B (mV)", LEVELS),  # 写明是 B 的，数值相同也不借
        ("{}", "{} B", (10, 6.9, 13.1)),  # 差值没写是谁的
        ("{} (A - B)", "{} (B - A)", (-100, -131, -69)),  # 方向相反
    ],
)
def test_lines_of_another_unit_or_owner_are_not_borrowed(tmp_path, diff, ref, levels):
    assert _refs(tmp_path, _names(diff, ref), levels) == ()


def test_bias_and_limits_in_two_units_are_not_mixed(tmp_path):
    header = ["Mean (mV)", "Difference (mV)", "Bias (V)", "Lower LoA (mV)", "Upper LoA (mV)"]
    assert _refs(tmp_path, header, (0.1, *LEVELS[1:])) == ()


@pytest.mark.parametrize(
    ("name", "owner"),
    [
        ("Lower LoA", ()),
        ("Low-dose lower LoA", ("low", "dose")),
        ("Upper-limit of agreement, high-dose", ("high", "dose")),
        ("Difference low-dose", ("low", "dose")),
    ],
)
def test_only_the_side_of_a_limit_is_not_an_owner(name, owner):
    assert C.agreement_owner(name) == owner


def test_how_the_limits_were_computed_is_not_an_owner(tmp_path):
    header = ["Mean", "Difference", "Bias", "Lower LoA (-1.96 SD)", "Upper 95% LoA"]
    # 数值不是由这几行算出来的（重复测量、只给了部分数据）：名字与单位没有冲突，照画
    assert _refs(tmp_path, header, (95, 40, 150)) == tuple(header[2:])


def test_a_note_after_the_unit_does_not_hide_the_unit(tmp_path):
    header = ["Mean", "Difference (mV)", "Bias (mV)"]
    header += ["Lower LoA (mV) (-1.96 SD)", "Upper LoA (mV) (mean + 1.96 SD)"]
    assert _refs(tmp_path, header, (95, 40, 150)) == tuple(header[2:])
    header[3] = "Lower LoA (V) (-1.96 SD)"
    assert _refs(tmp_path, header, (95, 40, 150)) == ()


@pytest.mark.parametrize(
    "header",
    [
        ["Mean", "Difference A", "Bias", "Lower LoA", "Upper LoA"],  # 界限没写是谁的
        ["Mean", "Difference A", "Bias A", "Lower LoA", "Upper LoA A"],  # 只写了一部分
        ["Mean", "Difference low-dose", "Bias high-dose", "Lower LoA", "Upper LoA"],
    ],
)
def test_an_owner_missing_or_different_is_not_confirmed(tmp_path, header):
    assert _refs(tmp_path, header, (95, 40, 150)) == ()


def test_the_units_row_counts(tmp_path):
    path = tmp_path / "t.csv"
    rows = [NAMES, ["mV", "mV", "V", "V", "V"], *_table(_scaled(LEVELS, 1000))]
    path.write_text("\n".join(",".join(map(str, r)) for r in rows), "utf-8")
    values = adf.inspect_data_source(path, v2=True)
    assert values.col_units.get("Bias") == "V"  # 单位行确实读到了
    assert R.agreement_columns(values) == ("Mean", "Difference", ())


@pytest.mark.parametrize(
    ("mean", "diff", "ok"),
    [
        ("Mean A", "Difference A", True),
        ("Mean", "Difference A", True),
        ("Mean of A and B", "Difference (A - B)", True),
        ("Mean glucose", "Difference (device - reference)", True),
        ("均值（甲与乙）", "差值（甲−乙）", True),
        ("Mean B", "Difference A", False),
        ("Mean C and D", "Difference (A - B)", False),
        ("均值 乙", "差值 甲", False),
    ],
)
def test_mean_and_difference_of_the_same_thing(mean, diff, ok):
    assert C.agreement_axes_match(mean, diff) is ok


@pytest.mark.parametrize(
    ("ref", "levels", "attached"),
    [
        ("{} A (mV)", LEVELS, True),
        ("{} A (V)", _scaled(LEVELS, 1000), False),
        ("{} B (mV)", (10, 6.9, 13.1), False),
    ],
)
def test_the_saved_figure_has_only_its_own_lines(project, ref, levels, attached):
    """真实 propose → commit → worker：点照画，别人的线不进脚本。"""
    _m, client, figs, _s = project
    header = _names("{} A (mV)", ref, "Mean A (mV)")
    out = ask(client, figs, header, _table(levels))
    assert codes(out) == ["scatter"]
    assert out["roles"]["x"] == header[0] and out["roles"]["y"] == [header[1]]
    done = commit(client, out["session"], out["items"][0]["id"]).get_json()
    assert done["data_check"] == "verified", done
    (path,) = (figs / "data" / "tavotto_figures").glob("*_figure*.py")
    script = path.read_text("utf-8")
    assert ("axhline" in script) is attached
    assert ("Bias" in script) is attached


def test_a_mean_of_something_else_is_not_the_horizontal_axis(project):
    _m, client, figs, _s = project
    header = _names("{} A (mV)", "{} A (mV)", "Mean B (mV)")
    out = ask(client, figs, header, _table(LEVELS))
    assert out["roles"]["x"] is None and out["roles"]["y"] == [header[1]]
    # 用户自己点了横轴仍照他的
    picked = ask(client, figs, header, _table(LEVELS), answers={"x": header[0], "y": header[1]})
    assert picked["roles"]["x"] == header[0]
    assert not any((i.get("values") or {}).get("ref_lines") for i in picked["items"])


def test_a_recipe_cannot_attach_the_lines_itself(tmp_path):
    header = _names("{} A (mV)", "{} B (mV)", "Mean A (mV)")
    path = tmp_path / "t.csv"
    path.write_text("\n".join(",".join(map(str, r)) for r in [header, *_table(LEVELS)]), "utf-8")
    values = adf.inspect_data_source(path, v2=True)
    entry = adf.TableEntry(path.name, values.sheet, False, values)
    folder = adf.FolderProfile((entry,), (), False, None)
    out = R.default_candidates(
        folder, table=path.name, sheet=values.sheet, confirmed=R.Confirmed(), values=values
    )
    forged = replace(out.items[0].recipe, ref_lines=tuple(header[2:]))
    problems = R.validate_recipe(folder, forged, confirmed=out.confirmed, values=values)
    assert [(p.code, p.field) for p in problems] == [("roles_invalid", "ref_lines")]
