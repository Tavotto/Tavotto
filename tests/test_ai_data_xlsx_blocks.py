"""XLSX 工作表里不止一块、几列同名（ADR 0247 P1）：整张表读不成时，只有一块是数据就读那一块；写出来的重名列按维护者定的叫法另起名字。

判据的主语：**读出来的那张表**（父进程、拿记下的行号重读、生成的脚本三者是同一张）。夹具全是合成的小表。
"""

from __future__ import annotations

import pytest

from tavotto.engine import ai_data_figure as adf
from tests.test_ai_data_xlsx_layers import N, book, read, same_table_three_ways

BODY = [[k, 10.5 + k, 11.25 + k, 9.75 + k, 12.0 + k] for k in range(1, 7)]
HEAD = [N, "Mouse #", "WT-A", "Mut-A", "WT-B", "Mut-B"]


def with_stats_block():
    """标题两行、空两行、主表 B5:F11、隔两列空列是统计结论（I-M 横向合并、N 是值）。"""
    rows = [["Figure 4C"], ["ratio of mRNA in polysomes"], [], []]
    rows.append([*HEAD, N, N, "Statistics summary"])
    notes = [
        ("Mut-A vs WT-A (Mann Whitney)", N),
        ("P value", 0.93),
        ("P value summary", "ns"),
        ("Significantly different?", "No"),
        ("Mut-B vs WT-B (Mann Whitney)", N),
        ("P value", 0.81),
    ]
    for i, r in enumerate(BODY):
        label, value = notes[i]
        rows.append([N, *r, N, N, label, N, N, N, N, value])
    rows.append([N] * 8 + ["P value summary", N, N, N, N, "ns"])
    merges = [f"I{n}:M{n}" for n in range(6, 13)]
    return rows, merges


def test_only_data_block_is_read_and_the_three_reads_agree(tmp_path, monkeypatch):
    rows, merges = with_stats_block()
    path = book(tmp_path, rows, merges=merges)
    s = read(path)
    assert s.region == "B5:F11"
    assert s.columns == HEAD[1:] and len(s.rows) == len(BODY)
    assert s.header_line == 5 and s.row_numbers[0] == 6
    same_table_three_ways(tmp_path, monkeypatch, path, s)


def test_blocks_title_data_and_notes():
    rows, merges = with_stats_block()
    table = [
        ["" if c is None else str(c) for c in r] for r in rows if any(c is not None for c in r)
    ]
    numbers = [i + 1 for i, r in enumerate(rows) if any(c is not None for c in r)]
    spans = []
    for m in merges:
        a, b = m.split(":")
        spans.append((int(a[1:]), ord(a[0]) - 65, ord(b[0]) - 65))
    blocks = adf.xlsx_blocks(table, numbers, spans)
    assert [(b[0], adf.col_letter(b[1]), b[2], adf.col_letter(b[3]), b[4]) for b in blocks] == [
        (1, "A", 2, "A", False),
        (5, "B", 11, "F", True),
        (5, "I", 12, "N", False),
    ]
    assert adf.xlsx_region(table, numbers, spans) == "B5:F11"


def test_two_data_blocks_are_not_guessed(tmp_path):
    """并排两块都是数据（各自止于不同的行）：不替用户挑，仍报原来的错（以后问用户读哪块）。"""
    rows = [["Figure 6B", N, N, "Figure 6C", N, N]]
    rows.append(["Density difference", N, N, "cell ID", "Old pole", "New pole"])
    for k in range(1, 12):
        rows.append([1.5 * k, N, N, *([k, 0.5 * k, 0.25 * k] if k <= 6 else [N, N, N])])
    path = book(tmp_path, rows)
    with pytest.raises(adf.DataSourceError) as exc:
        read(path)
    assert exc.value.code == "data_header_invalid"


def test_blocks_side_by_side_with_the_same_rows_stay_one_table():
    """空列隔开、同一行起止的几组（`x | a b |（空）| c d`）是一张表，不拆。"""
    table = [["x", "a", "b", "", "c", "d"], *[[str(k), "1", "2", "", "3", "4"] for k in range(4)]]
    blocks = adf.xlsx_blocks(table, list(range(1, 6)))
    assert [(b[0], b[1], b[2], b[3]) for b in blocks] == [(1, 0, 5, 5)]
    assert adf.xlsx_region(table, list(range(1, 6))) is None


def test_stat_columns_take_the_name_of_the_value_on_their_left(tmp_path, monkeypatch):
    """维护者 2026-12-17 Desk c-965b7b8135 定 a：`Mean volume · STD`。分隔列照删。"""
    head = ["Rel. cell cycle", "Mean volume", "STD", N, "Mean density", "STD", N, "Mean mass", "SD"]
    body = [[0.05 * k, 88 + k, 9.5, N, 286 - k, 13.8, N, 25 + k, 3.0] for k in range(8)]
    path = book(tmp_path, [head, *body])
    s = read(path)
    assert s.columns == [
        "Rel. cell cycle",
        "Mean volume",
        "Mean volume · STD",
        "Mean density",
        "Mean density · STD",
        "Mean mass",
        "SD",
    ]
    same_table_three_ways(tmp_path, monkeypatch, path, s)


def test_other_repeated_names_get_the_column_letter(tmp_path, monkeypatch):
    head = ["Dose", "Value", "Value", "n"]
    body = [[k, 1.5 * k, 2.5 * k, 3] for k in range(1, 7)]
    path = book(tmp_path, [head, *body])
    s = read(path)
    assert s.columns == ["Dose", "Value (B)", "Value (C)", "n"]
    same_table_three_ways(tmp_path, monkeypatch, path, s)


def test_repeated_value_and_stat_pairs_are_named_after_each_other(tmp_path, monkeypatch):
    """`mean | sd |（空）| mean | sd`：ADR 0246 时不读（「不猜是谁的」）；维护者 2026-12-17 定 a 之后，统计列跟左边那一列叫。"""
    path = book(
        tmp_path, [["mean", "sd", N, "mean", "sd"], *[[k, 0.1, N, k, 0.2] for k in range(1, 6)]]
    )
    s = read(path)
    assert s.columns == ["mean (A)", "mean (A) · sd", "mean (D)", "mean (D) · sd"]
    same_table_three_ways(tmp_path, monkeypatch, path, s)


def test_group_names_spread_over_data_are_numbered_not_renamed_by_column(tmp_path):
    """组名只有一层、合并在数据上方（每行一组、重复横排）：铺开的几列按组内编号（ADR 0247 P2），不按 P1 的列号另起名字。"""
    rows = [[N, "Sham", N, N, N, "TAC", N, N]]
    rows += [["WT", 117, 105, 107, N, 172, 159, 157], ["KO", 107, 117, 108, N, 167, 171, 153]]
    path = book(tmp_path, rows, merges=("B1:E1", "F1:H1"))
    s = read(path)
    assert s.columns == [
        "col1",
        "Sham · 1",
        "Sham · 2",
        "Sham · 3",
        "TAC · 1",
        "TAC · 2",
        "TAC · 3",
    ]  # E 列整列空：分隔列


def test_region_cells_is_inclusive_and_pads_short_rows():
    nums, cells = adf.region_cells(
        [1, 2, 5, 9], [["a", "b", "c"], ["d"], ["e", "f"], ["g"]], "B2:C5"
    )
    assert nums == [2, 5] and cells == [["", ""], ["f", ""]]


def test_a_few_observations_after_a_blank_row_are_not_dropped(tmp_path):
    """空一行之后还有两条观测：它们自成一块、够不上「数据」，但数不比字少——可能是表的一部分，不丢、不猜（Codex #3096）。"""
    rows = [["x", "y", N, "Summary"]]
    rows += [[k, 2.5 * k, N, f"note {k}"] for k in range(1, 5)]
    rows += [[N, N, N, N], [5, 12.5], [6, 15.0]]
    path = book(tmp_path, rows)
    try:
        s = read(path)
    except adf.DataSourceError:
        return  # 读不成可以；读成了就得一条不少
    assert len(s.rows) == 6 and s.region is None


def test_rereading_with_the_recorded_header_finds_the_same_block(tmp_path, monkeypatch):
    """标题 / 说明在上方（A1、E1、A2、E2）、表在 B4:C10：按记下的表头行重读，仍是同一块、同样的列（Codex #3096）。"""
    rows = [["Figure 1", N, N, N, "see methods"], ["n = 7 mice", N, N, N, "two-tailed"], [N] * 5]
    rows += [[N, "x", "y"], *[[N, k, 1.5 * k] for k in range(1, 7)]]
    path = book(tmp_path, rows)
    s = read(path)
    assert s.region == "B4:C10" and s.columns == ["x", "y"]
    same_table_three_ways(tmp_path, monkeypatch, path, s)
