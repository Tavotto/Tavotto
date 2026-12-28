"""一列里有数也有名称：室温和明确的对照条件与数值水平一起保留，不给文字编坐标。"""

from __future__ import annotations

import pytest

from tavotto.engine import ai_data_figure as adf
from tests.test_ai_data_first_choice import _proposed_items
from tests.test_ai_data_xlsx_layers import book, read


def measured():
    return [
        ["Treatment T", "G1 yield", "G1-Error", "G2 yield", "G2-Error", "G3 yield"],
        ["RT", 30, 2, 10, 1.3, 1],
        [150, 53, 1.5, 13, 1.9, 0.7],
        [375, 42, 1, 11, 0, 0.4],
        [450, 28, 0.7, 10, 0.8, 0.2],
    ]


def predictions():
    return [
        [
            "Days",
            "Stay in A",
            "Switch to B",
            "a_predicted",
            "b_predicted",
            "fit_a_predicted",
            "fit_b_predicted",
        ],
        [0, 80, 0, 77, 3, 79, 1],
        [1, 62, 8, 56, 14, 58, 12],
        [2, 35, 10, 32, 13, 39, 6],
        [3, 15, 8, 16, 7, 15, 8],
        ["B", 0, 21, 3, 18, 5, 16],
    ]


def test_room_temperature_is_not_a_zero_or_a_missing_record(tmp_path):
    rows = measured()
    path = book(tmp_path, rows)
    s = read(path)
    assert [r[0] for r in s.rows] == ["RT", "150", "375", "450"]
    assert s.per_column["Treatment T"].kind == "mixed"
    items = _proposed_items(tmp_path)
    assert [i["title_code"] for i in items] == ["points_err", "points_err", "grouped_bar"]
    for i, key in enumerate(("G1", "G2")):
        assert items[i]["values"]["y"] == [key + " yield"]
        assert items[i]["error_column"] == key + "-Error"
    assert items[-1]["values"]["y"] == ["G1 yield", "G2 yield", "G3 yield"]
    assert all(i["values"]["x"] == "Treatment T" and not i["unplotted"]["count"] for i in items)
    assert all(not i.get("reading") for i in items)


def test_the_last_state_belongs_to_the_observed_and_predicted_counts(tmp_path):
    rows = predictions()
    path = book(tmp_path, rows)
    items = _proposed_items(tmp_path)
    assert len(items) == 3
    for i, item in enumerate(items):
        assert item["title_code"] == "grouped_bar"
        pair = rows[0][1 + i * 2 : 3 + i * 2]
        assert item["values"]["x"] == "Days" and item["values"]["y"] == pair
        assert item["facts"]["rows"] == 5 and item["unplotted"]["count"] == 0
        assert all(name in item["quantity"] for name in pair)
    assert read(path).rows[-1][0] == "B"
    assert adf.inspect_data_source(path, "Raw").reference_axis is None


def test_user_specified_measurements_still_win(tmp_path):
    book(tmp_path, predictions())
    x, y = "Stay in A", "Switch to B"
    top = _proposed_items(tmp_path, answers={"x": x, "y": y})[0]
    assert (top["values"]["x"], top["values"]["y"]) == (x, [y])


@pytest.mark.parametrize("change", ["missing", "marker", "order", "position", "angle", "repeat"])
def test_an_accidental_string_is_not_a_reference_level(tmp_path, change):
    rows = measured()
    if change == "missing":
        rows[1][0] = "ND"
    elif change == "marker":
        rows[1][0] = "oops"
    elif change == "order":
        rows[2][0] = 400
    elif change == "position":
        rows[1][0], rows[2][0] = rows[2][0], rows[1][0]
    elif change == "angle":
        rows[0][0] = "Angle"
    elif change == "repeat":
        rows[-1][0] = 375
    assert read(book(tmp_path, rows)).reference_axis is None


@pytest.mark.parametrize("change", ["sum", "negative", "swap", "empty", "float", "label", "time"])
def test_count_pairs_need_the_same_total_on_every_row_and_corresponding_names(tmp_path, change):
    rows = predictions()
    if change == "sum":
        rows[2][4] += 1
    elif change == "negative":
        rows[1][1:3] = [81, -1]
    elif change == "swap":
        rows[0][3], rows[0][4] = rows[0][4], rows[0][3]
    elif change == "empty":
        rows[2][6] = None
    elif change == "float":
        rows[2][3:5] = [56.5, 13.5]
    elif change == "label":
        rows[-1][0] = "NOT AVAILABLE"
    elif change == "time":
        rows[-2][0] = 1
    assert read(book(tmp_path, rows)).reference_axis is None
