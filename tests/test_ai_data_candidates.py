"""读不成的表：候选表头读法（ADR 0247 修订 2026-12-25），以及「每列是一组」的几种硬证据。"""

from __future__ import annotations

import pytest

from tavotto.engine import (
    ai_data_candidates as C,
    ai_data_conventions as conventions,
    ai_data_figure as adf,
    ai_data_recipe as R,
)

openpyxl = pytest.importorskip("openpyxl")


def book(tmp_path, rows, merges=()):
    wb = openpyxl.Workbook()
    ws = wb.active
    for row in rows:
        ws.append(row)
    for m in merges:
        ws.merge_cells(m)
    path = tmp_path / "t.xlsx"
    wb.save(path)
    return path


AXONS = [
    ["Figure 5D", None, None],
    [None, None, None],
    [None, "axons (%)", None],
    [None, "WT", "KO"],
    ["n = 1", 88.2, 54.1],
    ["n = 2", 86.4, 51.4],
    ["n = 3", 84.7, 61.0],
    ["n = 4", 80.8, 43.7],
]


def test_unnamed_label_column_is_read_and_reread(tmp_path):
    path = book(tmp_path, AXONS, ["B3:C3"])
    s = adf.inspect_data_source(path, None, v2=True)
    assert s.columns == ["col1", "axons (%) · WT", "axons (%) · KO"]
    assert [r[0] for r in s.rows] == ["n = 1", "n = 2", "n = 3", "n = 4"]
    again = adf.inspect_data_source(path, None, v2=True, header_row=s.header_line)
    assert (again.columns, again.rows) == (s.columns, s.rows)


def test_rows_that_only_count_samples_compare_the_columns(tmp_path):
    s = adf.inspect_data_source(book(tmp_path, AXONS, ["B3:C3"]), None, v2=True)
    assert R.named_groups(s) == ("axons (%) · WT", "axons (%) · KO")


def rows_of(text):
    return [line.split("|") for line in text.strip("\n").split("\n")]


def read(text, spans=None):
    return C.best(C.candidates(rows_of(text), spans or {}, adf._numlike, " · "))


def test_group_names_carry_to_the_right_without_merges():
    got = read("||Whole||Norm|\n||Mean|S.D|Mean|S.D\na|x|1.5|0.1|2.5|0.2\nb|y|3.5|0.3|4.5|0.4")
    assert got.names == ("col1", "col2", "Whole · Mean", "Whole · S.D", "Norm · Mean", "Norm · S.D")


@pytest.mark.parametrize(
    "text",
    [
        "|WT|KO\n|0.185|0.02\nn = 1|x|y\nn = 2|x|y",  # 一列数都没有
        "|WT|\na|1.5|2.5\nb|3.5|4.5",  # 没有名字的数值列
        "|WT|KO\na|1.5|2.5\n|3.5|4.5",  # 标签列有一行空着
        "|WT|WT\na|1.5|2.5\nb|3.5|4.5",  # 重名
        "|WT|KO|note\na|1.5|2.5|\nb|3.5|4.5|",  # 有名字没有数据的列不丢
    ],
)
def test_uncertain_tables_stay_unread(text):
    assert read(text) is None


def test_no_number_is_ever_left_in_or_above_the_header():
    """任何一种候选读法都不许把观测吞进表头，或落在表头上面。"""
    text = "|WT|KO\na|0.185|0.02\nb|2.45|0.45\nc|5.4|0.1\nd|5.8|0.4"
    found = C.candidates(rows_of(text), {}, adf._numlike, " · ")
    assert found and all((r.start, r.depth) == (0, 1) for r in found)


@pytest.mark.parametrize(
    ("cells", "ok"),
    [
        (["n = 1", "n = 2"], True),
        (["axon = 1", "axon = 2", "axon = 3"], True),
        (["n = 1", "n = 3"], False),
        (["n = 3", "n = 5"], False),  # 样本量，不是编号
        (["pH = 1", "n = 2"], False),
        (["1", "2"], False),
    ],
)
def test_nth_rows(cells, ok):
    assert conventions.nth_rows(cells) is ok


@pytest.mark.parametrize(
    ("cols", "ok"),
    [
        (("Axons (%) · WT", "Axons (%) · KO"), True),
        (("Sample A · Stress", "Sample A · Strain"), False),  # 上层是样品，不是量
        (("Load (N) · x (mm)", "Load (N) · y (mm)"), False),
        (("Load (N) · Mean", "Load (N) · SD"), False),
    ],
)
def test_headed_groups(cols, ok):
    assert conventions.headed_groups(cols) is ok


def two_columns(tmp_path, names, pairs):
    path = tmp_path / "t.csv"
    path.write_text(
        "\n".join([",".join(names), *(f"{a},{b}" for a, b in pairs)]) + "\n", encoding="utf-8"
    )
    return adf.inspect_data_source(path, None, v2=True)


def test_two_columns_need_a_named_control_to_be_groups(tmp_path):
    paired = [(x, x * 1.1 + 0.2) for x in (5.1, 4.2, 6.3, 5.7, 4.9, 7.2, 3.8, 6.6, 5.4, 4.4)]
    # 明说是对照的一对，相关与否都是两组；只凭两个名字说不准（也可能是两种测法），照旧先画关系
    assert R.named_groups(two_columns(tmp_path, ("WT", "KO"), paired)) == ("WT", "KO")
    assert R.named_groups(two_columns(tmp_path, ("Crtx", "Cb"), paired)) is None
