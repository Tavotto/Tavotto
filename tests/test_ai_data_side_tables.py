"""一张工作表里的几块：断开的一段接回上面那张表、并排的几张表让用户挑（ADR 0247 修订 2026-12-24）。

判据的主语是读出来的范围、行数与列名：接错 / 混进别的数比读不成更糟，所以每条都带反例。"""

from __future__ import annotations

import pytest

from tavotto.engine import ai_data_figure as adf, ai_data_layout as layout, ai_data_overview as ov

openpyxl = pytest.importorskip("openpyxl")


def book(tmp_path, cells, merges=()):
    """`cells`：`{左上角: 几行}`。"""
    wb = openpyxl.Workbook()
    ws = wb.active
    for at, rows in cells.items():
        a = ws[at]
        for i, row in enumerate(rows):
            for j, v in enumerate(row):
                if v is not None:
                    ws.cell(a.row + i, a.column + j, v)
    for m in merges:
        ws.merge_cells(m)
    p = tmp_path / "t.xlsx"
    wb.save(p)
    return p


def read(p, **k):
    return adf.inspect_data_source(p, None, v2=True, **k)


def blocks(p):
    return [(b["region"], b["title"], b["rows"]) for b in layout.data_blocks(p)]


def xy(n, k=1.0, start=0):
    return [[start + i, round((i * 7 % 5) * k + 0.5, 2)] for i in range(n)]


OTHER = {"F1": [["dose", "resp"], *xy(9)]}  # 旁边另一张表：整张读不成，才会分块


# ------------------------------------------------------------------ 断开的一段
def test_rows_after_one_blank_line_belong_to_the_table_above(tmp_path):
    p = book(tmp_path, {"A1": [["age", "temp"], *xy(8)], "A11": xy(6, start=50), **OTHER})
    assert blocks(p) == [("A1:B16", None, 14), ("F1:G10", None, 9)]


@pytest.mark.parametrize(
    "tail",
    [
        [[3.5, 1.2], [0.4, 0.3], [0.1, 0.1], [8, 8]],  # 没标名的均值 / SD / SEM / n
        [["2019-12-04", 1.5], *[[f"2019-12-0{i}", 2.5 + i] for i in range(5, 9)]],  # 类型对不上
    ],
)
def test_summary_rows_and_another_kind_of_rows_are_never_joined(tmp_path, tail):
    p = book(tmp_path, {"A1": [["age", "temp"], *xy(8)], "A11": tail, **OTHER})
    assert ("A1:B9", None, 8) in blocks(p)


@pytest.mark.parametrize(
    ("at", "tail"),
    [
        ("A20", xy(6, start=50)),  # 隔得远：真实工作簿里是另一份没写名字的数据
        (
            "A11",
            [[17, None], [17, None], [16, None], [16, None], [15, None], [14, None]],
        ),  # 只占一列
    ],
)
def test_far_or_partial_rows_below_are_not_the_same_table(tmp_path, at, tail):
    p = book(tmp_path, {"A1": [["age", "temp"], *xy(8)], at: tail, **OTHER})
    assert ("A1:B9", None, 8) in blocks(p)


def test_rows_without_names_are_not_offered_with_numbers_as_names(tmp_path):
    tail = [["2019-12-04", 1.5], *[[f"2019-12-0{i}", 2.5 + i] for i in range(5, 9)]]
    p = book(tmp_path, {"A1": [["age", "temp"], *xy(8)], "A11": tail, **OTHER})
    assert [r for r, _t, _n in blocks(p)] == ["A1:B9", "F1:G10"]


def test_a_title_between_two_pieces_keeps_them_apart(tmp_path):
    p = book(
        tmp_path,
        {"A1": [["age", "temp"], *xy(8)], "A11": [["Site B"]], "A13": xy(6, start=50), **OTHER},
    )
    assert ("A1:B9", None, 8) in blocks(p)


def test_a_table_with_its_own_names_is_its_own_block(tmp_path):
    p = book(tmp_path, {"A1": [["age", "temp"], *xy(8)], "A11": [["age", "salt"], *xy(7)], **OTHER})
    assert ("A11:B18", None, 7) in blocks(p)


@pytest.mark.parametrize("names", [("site", 2019, 2020), (0, 0.1, 10), ("t", 0.5, 2.5)])
def test_doses_and_years_written_as_names_are_names(tmp_path, names):
    rows = [[i, i + 1.5, i * 2 % 5] for i in range(6)]
    p = book(tmp_path, {"A1": [list(names), *rows], **OTHER})
    assert blocks(p)[0][0] == "A1:C7"


@pytest.mark.parametrize(
    "names", [("sample", 0.5, 2.5), ("drug", 0.5, 2.5), (None, 0.5, 2.5), ("ctrl", 1, 10)]
)
def test_a_second_table_with_numbers_among_its_names_is_not_joined(tmp_path, names):
    top = ["sample", 0.5, 2.5] if names[0] != "ctrl" else ["sample", 1, 10]
    rows = [[f"s{i}", i + 1.5, i * 2 % 5 + 0.5] for i in range(8)]
    more = [[f"t{i}", i + 2.5, i * 3 % 5 + 0.5] for i in range(6)]
    p = book(tmp_path, {"A1": [top, *rows], "A11": [list(names), *more], "F1": OTHER["F1"]})
    assert ("A1:C9", None, 8) in blocks(p)
    assert all(r != "A1:C17" for r, _t, _n in blocks(p))


def test_rows_repeating_a_category_still_belong_to_the_table_above(tmp_path):
    rows = [["wt" if i % 2 else "ko", i + 1.5] for i in range(8)]
    p = book(tmp_path, {"A1": [["group", "value"], *rows], "A11": rows[:6], **OTHER})
    assert ("A1:B16", None, 14) in blocks(p)


# ------------------------------------------------------------------ 列名离数据一行、各列长短不一
def ragged(ns):
    return [
        [(j * 13 + i * 29) % 97 + 0.5 if i < n else None for j, n in enumerate(ns)]
        for i in range(max(ns))
    ]


def test_names_one_blank_line_above_uneven_samples(tmp_path):
    p = book(
        tmp_path,
        {
            "A1": [["wt", None, "mut"], ["ctrl", None, "ctrl", "drugA", "drugB"]],
            "A4": [[r[0], None, *r[1:]] for r in ragged([12, 9, 14, 11])],
        },
    )
    s = read(p)
    assert list(s.columns) == ["wt · ctrl", "mut · ctrl", "mut · drugA", "mut · drugB"]
    assert s.row_count == 14 if s.row_count is not None else len(s.rows) == 14


# ------------------------------------------------------------------ 表下面的说明
def test_fit_parameters_below_a_layered_table_are_not_observations(tmp_path):
    rows = [["Stage", "start", "time", "end", "time"], [None, "µm long", None, "µm long", None]]
    rows += [[f"s{i}", i, i * 2.5, i + 1, i * 2.5 + 2] for i in range(1, 9)]
    note = [["best fit", "by eye"], ["Y0", 0.32], ["a", 0.66], ["x", "time"], ["y", "length"]]
    p = book(tmp_path, {"A1": rows, "A14": note}, ["A1:A2", "C1:C2", "E1:E2"])
    s = read(p)
    assert (s.region, len(s.rows)) == ("A1:E10", 8)
    # 提交时拿记下的行号重读，读到的是同一块
    again = read(p, header_row=s.header_line)
    assert (again.region, again.columns, again.rows) == (s.region, s.columns, s.rows)


# ------------------------------------------------------------------ 并排的几张表
def side(names2=("Time (h)", "Speed"), x2=None, top=None):
    a = [["Time (h)", "Depth", "Depth"], *[[i, i * 1.5 % 4, i * 2.5 % 7] for i in range(9)]]
    xs = x2 or list(range(9))
    b = [[names2[0], names2[1], names2[1]], *[[x, x * 3.5 % 5, x * 1.1 % 3] for x in xs]]
    if top:
        a, b = [[top[0], "A1", "A2"], *a], [[top[1], "A1", "A2"], *b]
    return {"A1": a, "E1": b}


def test_side_by_side_tables_each_with_its_own_axis_are_offered(tmp_path):
    p = book(tmp_path, side(top=("wt", "wt")))
    assert read(p).region is None  # 整张读得成
    assert blocks(p) == [("A1:C11", "Depth", 9), ("E1:G11", "Speed", 9)]
    got = ov.overview(tmp_path, "t.xlsx")
    assert got["status"] == "ok" and [b["region"] for b in got["blocks"]] == ["A1:C11", "E1:G11"]
    # 只读一块：两层列名都认，下一层不当成一行数据
    s = read(p, region="E1:G11")
    assert list(s.columns) == ["wt · Time (h)", "A1 · Speed", "A2 · Speed"] and len(s.rows) == 9
    assert read(p, region="E1:G11", header_row=s.header_line).columns == s.columns


def test_a_figure_label_in_its_own_column_belongs_to_neither_table(tmp_path):
    a = [["TON", None], ["pH", "wt"], *[[i, i * 1.5 % 4] for i in range(9)]]
    b = [["TON", None], ["pH", "mut"], *[[i, i * 3.5 % 5] for i in range(9)]]
    p = book(tmp_path, {"A1": [["Fig.4d"]], "B1": a, "E1": b})
    assert [r for r, _t, _n in blocks(p)] == ["B1:C11", "E1:F11"]


@pytest.mark.parametrize(
    "cells",
    [
        side(("Dose", "Speed")),  # 横轴名字不同：说不准，照旧
        side(x2=[3, 1, 8, 2, 7, 0, 5, 4, 6]),  # 第二段开头那列没有顺序
        {  # 一张表里的几组均值
            "A1": [["mean", "sd"], *[[i * 1.5, 0.2] for i in range(1, 9)]],
            "D1": [["mean", "sd"], *[[i * 2.5, 0.3] for i in range(1, 9)]],
        },
    ],
)
def test_without_that_evidence_the_sheet_is_read_as_before(tmp_path, cells):
    p = book(tmp_path, cells)
    assert layout.data_blocks(p) == []


def test_a_units_row_in_a_block_is_still_units(tmp_path):
    p = book(tmp_path, {"A1": [["time", "signal"], ["min", "mV"], *xy(8)], **OTHER})
    s = read(p, region="A1:B10")
    assert list(s.columns) == ["time", "signal"] and len(s.rows) == 8 and s.units_row


@pytest.mark.parametrize("mark", ["<0.1", "ND"])
def test_a_first_observation_without_a_number_is_not_a_second_header(tmp_path, mark):
    rows = [["sample", "value", "other"], ["Control", mark, mark]]
    rows += [["B", 3, 1], ["C", 4, 2], ["D", 5, 3]]
    p = book(tmp_path, {"A1": rows, **OTHER})
    s = read(p, region="A1:C5")
    assert list(s.columns) == ["sample", "value", "other"] and len(s.rows) == 4


def test_names_with_units_under_a_row_of_conditions_are_a_second_header(tmp_path):
    rows = [["V=150mL", "T=20℃"], ["时间（min)", "峰面积"], *xy(8)]
    p = book(tmp_path, {"A1": rows, **OTHER})
    s = read(p, region="A1:B10")
    assert list(s.columns) == ["V=150mL · 时间（min)", "T=20℃ · 峰面积"] and len(s.rows) == 8
