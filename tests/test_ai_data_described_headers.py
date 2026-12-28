"""表头上方有实验条件行、`name` / `unit` 标签行、「估计值 (下限, 上限)」写在一格（ADR 0247 修订 2026-12-24）。

判据的主语：**读出来的那张表**（父进程、拿记下的行号重读、生成的脚本三者是同一张），以及一行数据都没有被悄悄丢掉。夹具全是合成的小表。
"""

# ruff: noqa: F811 - `project` 是从 test_ai_data_propose 导入的 fixture，用例参数同名

from __future__ import annotations

import pytest

from tavotto.engine import ai_data_figure as adf, ai_data_layout as layout, ai_data_template as tpl
from tests.test_ai_data_propose import commit, project, propose  # noqa: F401
from tests.test_ai_data_xlsx_layers import N, book, read, runtime, same_table_three_ways

HEAD = ["时间（min)", "峰面积", "Ct/C0", "ln(Ct/C0)"]
DATA = [[t, 2000 - 90 * t, 1 - 0.05 * t, -0.06 * t] for t in (0, 1, 3, 5, 7, 10)]


def lab(conc, *, title="UV降解", tail=0.0136):
    cond = ["V=150mL", "T=20℃", "pH=7", conc, tail]
    return [[title], [], ["2024.3.20"], cond, HEAD, *DATA]


def test_condition_row_is_not_the_header(tmp_path, monkeypatch):
    path = book(tmp_path, lab("Ccl-=0mM"))
    s = read(path)
    assert s.columns == HEAD and len(s.rows) == len(DATA)
    assert s.header_line == 5 and s.row_numbers == list(range(6, 12))
    script_reads_the_same(tmp_path, monkeypatch, path, s)


def script_reads_the_same(tmp_path, monkeypatch, path, s):
    again = read(path, header_row=s.header_line)
    assert (again.columns, again.rows) == (s.columns, s.rows)
    expr = tpl._xlsx_reader_expr(adf.TableEntry("t.xlsx", "Raw", True, s), "DATA", "SHEET")
    names = {"read_xlsx": runtime(tmp_path, monkeypatch).read_xlsx, "DATA": path, "SHEET": "Raw"}
    header, rows = eval(expr, names)  # noqa: S307 - 自己生成的表达式
    assert header == s.columns and rows == [list(r) for r in s.rows]


def test_a_small_note_table_below_is_left_out_by_name(tmp_path):
    """下面只有两个数的小结论表：按现有的选区机制只读数据那一块，范围记在 `region` 上。"""
    path = book(
        tmp_path, [*lab("Ccl-=0mM"), [], [], ["组", "k值"], ["对照", 0.016], ["TBA", 0.011]]
    )
    s = read(path)
    assert s.region is not None and s.columns == HEAD and len(s.rows) == len(DATA)


@pytest.mark.parametrize("second", ["conditions", "same_header", "other_table"])
def test_a_second_table_below_is_never_glued_on(tmp_path, second):
    below = {
        "conditions": lab("Ccl-=2mM"),
        "same_header": [["UV降解"], [c.replace("（", "(") for c in HEAD], *DATA],
        "other_table": [["组", "k值"], ["对照", 0.016], ["TBA", 0.011], ["IPA", 0.009]],
    }[second]
    path = book(tmp_path, [*lab("Ccl-=0mM"), [], [], *below])
    with pytest.raises(adf.DataSourceError) as e:
        read(path)
    assert e.value.code == "data_header_invalid"


def test_the_blocks_are_offered_and_told_apart_by_their_conditions(tmp_path, monkeypatch):
    path = book(tmp_path, [*lab("Ccl-=0mM"), [], [], *lab("Ccl-=2mM", tail=0.0145)])
    blocks = layout.data_blocks(path, "Raw")
    assert [(b["columns"], b["rows"]) for b in blocks] == [(HEAD, 6), (HEAD, 6)]
    assert [b["title"] for b in blocks] == ["2024.3.20 · Ccl-=0mM", "2024.3.20 · Ccl-=2mM"]
    s = read(path, region=blocks[1]["region"])
    assert s.columns == HEAD and len(s.rows) == len(DATA)


@pytest.mark.parametrize(
    "rows",
    [
        # 只有一格像「名称=取值」：不是条件行
        [["报告"], ["n=3", "批次", "备注"], HEAD[:3], [0, 1, 2]],
        # 条件行紧下面就是数：它自己是（奇怪的）列名，照旧
        [["a=1", "b=2", "c=3"], [0, 1, 2], [1, 2, 3]],
        # 条件行上面还有别的内容（两格的说明行）：认不准
        [["操作者", "张"], ["V=1L", "T=20℃"], HEAD[:3], [0, 1, 2]],
    ],
)
def test_without_enough_evidence_nothing_changes(rows):
    table = [["" if c is None else str(c) for c in r] for r in rows]
    assert adf.xlsx_condition_header(table, list(range(1, len(table) + 1))) is None


NAMED = [
    ["variable", "X1", "Y1", "Y1_error", "X2", "Y2"],
    ["name", "Phase", "Visibility", "Visibility_error", "Phase", "Probability"],
    ["unit", "rad", N, N, "rad", "%"],
    *[[N, k, 0.3 + 0.05 * k, 0.01, k, 2 * k] for k in range(1, 7)],
]


def test_name_and_unit_rows(tmp_path, monkeypatch):
    path = book(tmp_path, NAMED)
    s = read(path)
    assert s.columns == ["Phase (B)", "Visibility", "Visibility_error", "Phase (E)", "Probability"]
    assert s.col_units == {"Phase (B)": "rad", "Phase (E)": "rad", "Probability": "%"}
    assert len(s.rows) == 6 and s.row_numbers[0] == 4
    assert read(path, header_row=s.header_line).col_units == s.col_units
    same_table_three_ways(tmp_path, monkeypatch, path, s)


@pytest.mark.parametrize(
    "rows",
    [
        # 标签列下面还有字：它是一列数据
        [["name", "value"], ["unit", "5"], ["kg", "6"], ["g", "7"]],
        # 有数据的列没有名字
        [["name", "Phase", N], ["unit", "rad", N], [N, 1, 2], [N, 2, 3]],
        # 单位行里是数：那是数据
        [["name", "a", "b"], ["unit", "1", "2"], [N, 3, 4], [N, 4, 5]],
    ],
)
def test_label_column_needs_all_the_evidence(rows):
    table = [["" if c is None else str(c) for c in r] for r in rows]
    assert adf.xlsx_name_unit_header(table, list(range(1, len(table) + 1))) is None


EFFECTS = [
    ["Test", "Cohen’s d (95% CI)", "P"],
    ["Reaction time", "0.006 (-0.016, 0.028)", 0.61],
    ["Numeric memory", "-0.080 (-0.106, -0.055)", 0.01],
    ["Trail making", "−0.050 (−0.074, −0.024)", 0.02],
]
SPLIT = ["Test", "Cohen’s d estimate", "Cohen’s d 95% CI low", "Cohen’s d 95% CI high", "P"]


def test_estimate_and_interval_in_one_cell(tmp_path, monkeypatch):
    path = book(tmp_path, EFFECTS)
    s = read(path)
    assert s.columns == SPLIT
    assert [r[1:4] for r in s.rows][2] == ["-0.050", "-0.074", "-0.024"]
    script_reads_the_same(tmp_path, monkeypatch, path, s)


@pytest.mark.parametrize(
    ("header", "cells"),
    [
        # 有一格写法不同（另一种效应量）：整列照旧
        ("Cohen’s d (95% CI)", ["0.1 (0.0, 0.2)", "OR: 0.9 (0.8, 1.0)"]),
        ("Cohen’s d (95% CI)", ["0.1 (0.0, 0.2)", "NA"]),
        # 列名没写是置信区间（可能是范围、标准差）
        ("Median (range)", ["3 (1, 5)", "4 (2, 6)"]),
        ("Social (mean)", ["3 (1, 5)", "4 (2, 6)"]),
        ("95% CI", ["(0.0, 0.2)", "(0.1, 0.3)"]),
    ],
)
def test_interval_column_left_alone(header, cells):
    head = ["Test", header]
    body = [[str(i), c] for i, c in enumerate(cells)]
    assert adf.split_interval_cells(head, body) == (head, body)


def test_chinese_interval_names():
    header, rows = adf.split_interval_cells(
        ["指标", "效应（95%置信区间）"], [["a", "1 (0, 2)"]] * 2
    )
    assert header == ["指标", "效应 估计值", "效应 95% 置信下限", "效应 95% 置信上限"]


def test_split_cells_reach_the_forest_plot_and_the_script(project):
    _m, client, figs, _s = project
    (figs / "data").mkdir(exist_ok=True)
    book(figs / "data", EFFECTS)
    out = propose(client, table="t.xlsx", sheet="Raw", render="lazy", understand=False).get_json()
    assert out["items"][0]["title_code"] == "forest"
    done = commit(client, out["session"], out["items"][0]["id"]).get_json()
    assert done["data_check"] == "verified", done


@pytest.mark.parametrize(
    "other",
    ["OR: 0.9 (0.8, 1.0)", "-0.40 (-0.06, -0.02)"],
)
def test_mixed_scales_and_inconsistent_bounds_do_not_turn_into_a_p_value_fit(project, other):
    _m, client, figs, _s = project
    data = figs / "data"
    data.mkdir(exist_ok=True)
    table = [row + [q] for row, q in zip(EFFECTS, ["P.FDR", 0.61, 0.03, 0.04])]
    table.append(["Other", other, 0.05, 0.06])
    path = book(data, table)
    raw = path.read_bytes()
    args = dict(table="t.xlsx", sheet="Raw", render="lazy", understand=False)
    out = propose(client, **args).get_json()
    assert out["kind"] == "nothing" and out["reasons"] == ["interval_source_conflict"], out
    assert path.read_bytes() == raw and not out.get("items")
    # 明确点名要对照校正前后的 P，才画这一对。
    asked = propose(client, **args, answers={"x": "P", "y": "P.FDR"}).get_json()
    assert asked["kind"] == "candidates" and asked["roles"]["y"] == ["P.FDR"], asked


def test_valid_intervals_with_adjusted_p_still_recommend_forest(project):
    _m, client, figs, _s = project
    (figs / "data").mkdir(exist_ok=True)
    book(figs / "data", [row + [q] for row, q in zip(EFFECTS, ["P adj", 0.61, 0.03, 0.04])])
    out = propose(client, table="t.xlsx", sheet="Raw", render="lazy", understand=False).get_json()
    assert out["items"][0]["title_code"] == "forest"
