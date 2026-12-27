"""打开 29 张公开留出题后找到的四种共同错因（ADR 0178 修订 2026-12-26）。"""

from __future__ import annotations

import pytest

from tavotto.engine import ai_data_figure as adf, ai_data_recipe as R
from tests.test_ai_data_first_choice import _items
from tests.test_ai_data_named_rows import SPECIES, _mess, _top


# --------------------------------------------------------------------------- 带引号的空白分隔表
def test_quotes_written_by_r_are_not_part_of_names_or_labels(tmp_path):
    lines = ['"site name" "lat" "n"']
    lines += [f'"{s} hill" {v} {k + 3}' for k, (s, v) in enumerate(zip(SPECIES, _mess(10, 40, 50)))]
    f = tmp_path / "t.txt"
    f.write_text("\n".join(lines) + "\n", encoding="utf-8")
    s = adf.inspect_data_source(f, None, v2=True)
    assert s.columns == ["site name", "lat", "n"]
    assert s.rows[0][0] == "maple hill" and len(s.rows) == 10


@pytest.mark.parametrize(
    ("line", "cells"),
    [
        ("a  b\tc", ["a", "b", "c"]),
        ('"a b" 1 "c"', ["a b", "1", "c"]),
        ('5" 6" x', ['5"', '6"', "x"]),  # 英寸，不是引号
        ('"a b 1', ['"a', "b", "1"]),  # 没配对
        ('"" 1', ["", "1"]),
    ],
)
def test_ws_cells(line, cells):
    assert adf.ws_cells(line) == cells


# --------------------------------------------------------------------------- 复数编号
def test_numbered_subjects_are_not_an_axis(tmp_path):
    rows = [[k + 1, a, b] for k, (a, b) in enumerate(zip(_mess(12, 2, 9), _mess(12, 2, 9, 6)))]
    items = _items(tmp_path, ["subjects", "social", "non-social"], rows)
    assert all(i["values"].get("x") != "subjects" for i in items)


def test_a_count_of_patients_is_still_a_measurement(tmp_path):
    counts = [12, 40, 33, 51, 28, 19, 44, 37, 25, 30]
    f = tmp_path / "t.csv"
    f.write_text(
        "year,patients\n" + "\n".join(f"{2001 + k},{n}" for k, n in enumerate(counts)) + "\n",
        encoding="utf-8",
    )
    s = adf.inspect_data_source(f, None, v2=True)
    assert "patients" not in s.row_index and "patients" not in s.id_like


# --------------------------------------------------------------------------- 成对写的误差列
YIELDS = ["C2 yield", "C2-Error", "C3 yield", "C3-Error", "C2+ selectivity"]


def test_repeated_pairs_tell_which_column_the_error_belongs_to():
    assert adf.error_match("C2-Error", YIELDS) == ("unknown", ["C2 yield"])


@pytest.mark.parametrize(
    "others",
    [
        ["relative humidity"],  # 只有一对：说不准
        ["relative humidity", "absolute pressure", "absolute error"],  # 另一对的量名不同
    ],
)
def test_one_shared_word_alone_is_not_a_pair(others):
    assert adf.error_match("relative error", others) == (None, [])


def test_a_measurement_with_its_error_comes_before_one_without(tmp_path):
    cols = [_mess(8, 300, 700), _mess(8, 9, 20, 2), _mess(8, 8, 40, 3), _mess(8, 1, 3, 4)]
    rows = [[100 * k or "RT", *v] for k, v in enumerate(zip(*cols, _mess(8, 90, 98, 7)))]
    items = _items(tmp_path, ["Temperature", *YIELDS], rows)
    # 室温没有给定数值，必须保留该行及它的误差。
    assert _top(items) == ("points_err", "Temperature", ["C2 yield"])
    assert items[0]["error_column"] == "C2-Error"
    assert items[0]["unplotted"]["count"] == 0


# --------------------------------------------------------------------------- 名字表不连线
def test_named_rows_are_not_joined_by_a_line(tmp_path):
    rows = [["WT", 35, 12], ["noa1", 17, 26], ["nia1", 13, 37]]
    items = _items(tmp_path, ["line", "With leaf", "Without leaf"], rows)
    assert _top(items) == ("ranking_points", "line", ["With leaf", "Without leaf"])


def test_long_sorted_columns_still_count_as_an_axis(tmp_path):
    rows = [[s, 10 * (k + 1), v] for k, (s, v) in enumerate(zip(SPECIES, _mess(10, 20, 90)))]
    f = tmp_path / "t.csv"
    f.write_text(
        "name,dose,reply\n" + "\n".join(",".join(map(str, r)) for r in rows) + "\n",
        encoding="utf-8",
    )
    s = adf.inspect_data_source(f, None, v2=True)
    top = type("T", (), {"family": "trend", "x": "dose"})()
    assert R.named_rows(s, top) is None
