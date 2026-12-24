"""括号里的单位要拦不同单位同轴；写明是百分数的列里夹着没设格式的格子，不许整列缩小 100 倍（ADR 0178 修订 2026-12-24）。"""

from __future__ import annotations

import pytest

from tavotto.engine import ai_data_figure as adf, ai_data_recipe as rec, ai_data_template as tpl
from tests.test_ai_data_profile import C, make_xlsx

STYLES = '<styleSheet><cellXfs><xf numFmtId="0"/><xf numFmtId="9"/></cellXfs></styleSheet>'


def csv(tmp_path, *lines):
    p = tmp_path / "t.csv"
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return adf.inspect_data_source(p, v2=True)


def problems(s, y):
    entry = adf.TableEntry(s.path_name, s.sheet, False, s)
    profile = adf.FolderProfile((entry,), (), False, None)
    r = rec.FigureRecipe(
        s.path_name, "trend", (rec.Layer("line"),), tuple(y), "t", sheet=s.sheet, x=s.columns[0]
    )
    return [p.code for p in rec.validate_recipe(profile, r, confirmed=rec.Confirmed(), values=s)]


@pytest.mark.parametrize(
    "a, b, blocked",
    [
        ("Potential A (V)", "Potential B (mV)", True),
        ("Potential A (V)", "Potential B (V)", False),
        ("Potential A [V]", "Potential_B_mV", True),
        ("Dose A (mg/L)", "Dose B (mg L-1)", False),
        ("Dose A (mg/L)", "Dose B (mg·L⁻¹)", False),
        ("Dose A (mg/L)", "Dose B (mg/kg)", True),
        ("Conc A (µM)", "Conc B (uM)", False),
        ("Temp (K)", "Temp (C)", True),
        ("Length (Å)", "Current (A)", True),
        ("Length A (Å)", "Length B (\u212b)", False),
        # 括号里是组名、统计量：不是单位
        ("Weight (M)", "Weight (F)", False),
        ("Yield (A)", "Yield (B)", False),
        # 同名、括号里各一个字母，但都是单位：不许同轴
        ("Duration (s)", "Duration (h)", True),
        ("Output (V)", "Output (A)", True),
        ("Signal (SD)", "Signal (mean)", False),
    ],
)
def test_units_written_in_brackets_decide_whether_two_columns_share_an_axis(
    tmp_path, a, b, blocked
):
    s = csv(tmp_path, f"time_s,{a},{b}", "0,1,2", "1,2,3", "2,3,5", "3,5,8")
    assert ("dual_axis_unsupported" in problems(s, [a, b])) is blocked


@pytest.mark.parametrize("lead", [0, 2])
def test_letters_added_to_tell_repeated_columns_apart_are_not_units(tmp_path, lead):
    """A、C、F 也是单位的写法（安培、摄氏、法拉），但重名列后面加的是原表列号。前面空几列、中间夹着空列，列号都跟着变。"""
    N = None
    head = ["Shift", "Intensity", "Shift", "Intensity", N, "Shift", "Intensity"]
    rows = [[*[N] * lead, *head]]
    for i in range(6):
        cells = [i, i * 2, i, i * 3, N, i, i * 5]
        rows.append([*[N] * lead, *[c if c is N else C("n", c, 0) for c in cells]])
    s = adf.inspect_data_source(
        make_xlsx(tmp_path / "t.xlsx", {"Sheet1": rows}, styles=STYLES), v2=True
    )
    shifts = [c for c in s.columns if c.startswith("Shift")]
    assert shifts == [f"Shift ({adf.col_letter(lead + k)})" for k in (0, 2, 5)]
    assert {adf.column_unit(c, s) for c in s.columns} == {None}


def book(tmp_path, name, cells, unit=None):
    rows = [["time_s", name]] + ([["s", unit]] if unit else [])
    rows += [[C("n", i, 0), C("n", v, st)] for i, (v, st) in enumerate(cells)]
    return make_xlsx(tmp_path / "t.xlsx", {"Sheet1": rows}, styles=STYLES)


def both(path):
    """Tavotto 读的与生成的脚本读的（同一份运行时）。"""
    s = adf.inspect_data_source(path, v2=True)
    ns: dict = {}
    exec(compile(tpl.runtime_module()[1], "runtime", "exec"), ns)
    _h, rows = ns["read_xlsx"](path, "Sheet1", s.header_row, bool(s.units_row))
    return s, [adf.parse_cell(r[1]) for r in s.rows], [ns["parse_cell"](r[1]) for r in rows]


CELLS = [(0.12, 1), (0.18, 1), (0.29, 1), (0.36, 0), (0.45, 1)]


@pytest.mark.parametrize(
    "name, unit",
    [("Coverage (%)", None), ("coverage_pct", None), ("覆盖百分比", None), ("Coverage", "%")],
)
def test_one_unformatted_cell_does_not_shrink_a_percent_column(tmp_path, name, unit):
    s, ours, script = both(book(tmp_path, name, CELLS, unit))
    assert ours == script
    assert [v for k, v in ours if k == "numeric"] == pytest.approx([12, 18, 29, 45])
    assert ours[3] == ("text", None)
    assert rec.mixed_columns(s, (name,)) == [name] or rec.mixed_columns(s, (name,)) == (name,)
    q = rec.mixed_cells_question(s, [name], (s.columns[0],)).to_dict()["columns"][0]
    # 「取数字部分」取不出：0.36 是 36% 还是 0.36% 要用户说
    assert q["non_numeric"] == 1 and q["preview"][0]["text"] == "0.36"
    assert q["preview"][0]["extract"] is None
    rows, _n, _s = adf.apply_cells(s.columns, s.rows, [(name, "map", {"0.36": 36}, "skip")])
    assert adf.parse_cell(rows[3][1]) == ("numeric", 36.0)


def layered(tmp_path, head):
    rows = head + [[None, C("n", i, 0), C("n", v, st)] for i, (v, st) in enumerate(CELLS)]
    path = make_xlsx(tmp_path / "t.xlsx", {"Sheet1": rows}, styles=STYLES)
    s = adf.inspect_data_source(path, v2=True)
    assert s.header_layers  # 走的确实是分层表头这条路
    ns: dict = {}
    exec(compile(tpl.runtime_module()[1], "runtime", "exec"), ns)
    _h, rows = ns["read_xlsx"](path, "Sheet1", s.header_row, False, s.header_layers)
    j = len(s.columns) - 1
    return [adf.parse_cell(r[j]) for r in s.rows], [ns["parse_cell"](r[j]) for r in rows]


@pytest.mark.parametrize("label", ["name", "variable"])
def test_the_unit_row_of_a_name_unit_header_also_says_percent(tmp_path, label):
    """`name` / `unit` 标签行：列名里没有 %，单位行里才有。只看列名会把 12% 退回 0.12，标题却仍写 (%)（Codex #3484 / #3485 P1）。"""
    head = [["variable", "X", "Y"]] if label == "variable" else []
    ours, script = layered(tmp_path, [*head, ["name", "Time", "Coverage"], ["unit", "s", "%"]])
    assert ours == script
    assert [v for k, v in ours if k == "numeric"] == pytest.approx([12, 18, 29, 45])
    assert ours[3] == ("text", None)


def test_a_name_unit_header_without_percent_still_reads_as_stored(tmp_path):
    ours, script = layered(tmp_path, [["name", "Time", "Coverage"], ["unit", "s", "a.u."]])
    assert ours == script == [("numeric", v) for v, _ in CELLS]


@pytest.mark.parametrize("name", ["Coverage", "95% CI width", "percentile", "百分位"])
def test_a_column_that_does_not_say_percent_still_reads_as_stored(tmp_path, name):
    _s, ours, script = both(book(tmp_path, name, CELLS))
    assert ours == script == [("numeric", v) for v, _ in CELLS]


def test_a_column_with_every_cell_formatted_and_a_plain_zero_is_unchanged(tmp_path):
    _s, ours, script = both(book(tmp_path, "Coverage (%)", [(0.12, 1), (0, 0), (0.29, 1)]))
    assert ours == script
    assert [v for _k, v in ours] == pytest.approx([12, 0, 29])


def first(s, hint=None, **picks):
    entry = adf.TableEntry(s.path_name, s.sheet, False, s)
    profile = adf.FolderProfile((entry,), (), False, None)
    got = rec.default_candidates(
        profile, table=s.path_name, sheet=s.sheet, confirmed=rec.Confirmed(), values=s,
        picks=picks, hint=hint,
    )  # fmt: skip
    return got.items[0].recipe


PAIRED = ("WT time (s),WT angle (°),KO time (s),KO angle (°)", "0,80,0.1,70", "1,75,1.2,64",
          "2,71,2.3,60", "3,70,3.1,57")  # fmt: skip


def test_columns_that_alternate_x_and_y_units_are_drawn_each_on_its_own_x(tmp_path):
    r = first(csv(tmp_path, *PAIRED))
    assert r.stack == ("WT angle (°)", "KO angle (°)")
    assert r.stack_xs == ("WT time (s)", "KO time (s)")


def test_pairs_are_not_assumed_without_units_or_against_the_users_pick(tmp_path):
    bare = csv(tmp_path, "a,b,c,d", *PAIRED[1:])
    assert not first(bare).stack_xs
    s = csv(tmp_path, *PAIRED)
    picked = first(s, x="WT time (s)", y=["WT angle (°)"])
    assert (picked.x, picked.y, picked.stack_xs) == ("WT time (s)", ("WT angle (°)",), ())


def test_the_colour_bar_keeps_the_unit_as_written(tmp_path):
    s = csv(tmp_path, "gene,S1 (a.u.),S2 (a. u.),S3 (mg L-1)", "a,1,2,3", "b,2,3,4", "c,3,4,6")
    assert adf.unit_shown(["S1 (a.u.)", "S2 (a. u.)"], s) == "a.u."
    assert adf.unit_shown(["S3 (mg L-1)"], s) == "mg L-1"
    assert adf.unit_shown(["S1 (a.u.)", "S3 (mg L-1)"], s) == ""


def test_one_bracketed_unit_does_not_stop_splitting_panels_by_range(tmp_path):
    s = csv(tmp_path, "R,CO2 (ppm),Er", "0.1,500,0.2", "0.2,2500,0.4", "0.3,7500,0.9")
    assert rec.panel_columns(s, ["CO2 (ppm)", "Er"]) == (0, 1)


def test_paired_columns_keep_the_quantity_and_unit_on_both_axes():
    assert rec.stack_x_name(["WT · Time (s)", "KO mut · Time (s)"]) == "Time (s)"
    assert rec.stack_x_name(["WT contact angle (°)", "KO contact angle (°)"]) == "contact angle (°)"
    # 相同的只有单位、或什么都不同：不硬凑
    assert rec.stack_x_name(["Time (s)", "Delay (s)"]) == "x"
    assert rec.stack_x_name(["a", "b"]) == "x"


def test_group_letters_after_an_underscore_do_not_prove_pairs(tmp_path):
    s = csv(tmp_path, "before_A,before_B,after_A,after_B", *PAIRED[1:])
    assert not first(s).stack_xs


@pytest.mark.parametrize(
    "cells",
    [
        [(0.12, 1), (0.18, 1), (0.29, 1), (0.36, 0), (0.45, 0)],
        [(0.12, 1), (0.18, 0), (0.29, 0), (0.36, 0), (0.45, 0)],
    ],
)
def test_a_percent_column_with_many_unformatted_cells_is_still_asked_about(tmp_path, cells):
    s = adf.inspect_data_source(book(tmp_path, "Coverage (%)", cells), v2=True)
    entry = adf.TableEntry(s.path_name, s.sheet, False, s)
    profile = adf.FolderProfile((entry,), (), False, None)
    got = rec.default_candidates(
        profile, table=s.path_name, sheet=s.sheet, confirmed=rec.Confirmed(), values=s,
        picks={"x": "time_s", "y": ["Coverage (%)"]},
    )  # fmt: skip
    assert isinstance(got, rec.MixedCells)
    assert got.columns[0]["column"] == "Coverage (%)"
