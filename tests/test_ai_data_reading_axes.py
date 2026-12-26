"""备选也要尊重表里定下的坐标。用界面的懒模式验证首选、备选和手动改列。"""

from __future__ import annotations

import pytest

from tests.test_ai_data_category_axis import CODES, RECORDS
from tests.test_ai_data_first_choice import _items, _proposed_items
from tests.test_ai_data_independent_axes import fixed
from tests.test_ai_data_special import genes, split_by_class
from tests.test_ai_data_xlsx_layers import book


def readings(items):
    return {c["reading"]["code"]: c for c in items if "reading" in c}


OBS = [
    [8.5, 11.0, 12.7],
    [6.1, 10.1, 14.3],
    [10.1, 10.8, 15.3],
    [8.1, 12.2, 11.1],
    [7.7, 11.5, 12.2],
]


@pytest.mark.parametrize(
    "names,extra",
    [
        (["-drug", "uninfected", "5 µM drug"], [[7.8, "", 13.3]]),
        (["0 ng/ml A", "1 ng/ml A", "2 ng/ml A"], []),
        (["Control", "Drug A", "Drug B"], [["", 9.0, 11.3], ["", 8.9, ""]]),
    ],
)
def test_independent_groups_are_not_paired_by_row(tmp_path, names, extra):
    items = _items(tmp_path, names, [*OBS, *extra])
    assert items[0]["values"]["stack"] == names
    assert not readings(items)
    # 分布、误差等同一读法的备选保留。不能为少画一张而减少首图或其余图的观测。
    assert len(items) > 1
    assert all(c["values"]["stack"] == names for c in items)
    requested = {"x": names[0], "y": names[1:]}
    manual = _proposed_items(tmp_path, answers=requested)
    assert manual[0]["values"]["x"] == names[0] and manual[0]["values"]["y"] == names[1:]
    assert not readings(manual)


def test_combination_conditions_are_not_coordinates_even_with_equal_counts(tmp_path):
    names = ["A", "B", "C", "A + B", "A + C"]
    items = _items(tmp_path, names, [[*row, 21 - row[0], 20 - row[1]] for row in OBS])
    assert items[0]["values"]["stack"] == names
    assert not readings(items)


def test_one_grid_of_conditions_cannot_be_used_as_measured_coordinates(tmp_path):
    names = ["North | A", "North | B", "South | A", "South | B"]
    items = _items(tmp_path, names, [[*row, 21 - row[0]] for row in OBS])
    assert items[0]["values"]["replicates"]
    assert not readings(items)


def test_unequal_lengths_without_group_names_do_not_settle_the_axes(tmp_path):
    names = ["rating", "complaints", "learning"]
    items = _items(tmp_path, names, [*OBS, ["", 9.0, 11.3]])
    assert set(readings(items)) == {"columns", "first_result"}


def test_a_missing_reading_with_a_subject_id_does_not_exclude_an_association(tmp_path):
    names = ["Mouse #", "WT", "Mut", "WT ctrl"]
    items = _items(tmp_path, names, [[i, *row] for i, row in enumerate([*OBS, ["", 9, 11]], 1)])
    alt = readings(items)["columns"]
    assert alt["values"]["x"] == "WT"
    again = _proposed_items(tmp_path, answers=alt["reading"]["answers"])
    assert again[0]["values"] == alt["values"]


def test_named_visits_with_matching_subjects_still_offer_their_relation(tmp_path):
    items = _items(
        tmp_path,
        ["Subject", "current score", "past score"],
        [[f"S{i}", x, y] for i, (x, y, _) in enumerate(OBS)],
    )
    assert items[0]["values"]["stack"] == ["current score", "past score"]
    assert readings(items)["columns"]["values"]["x"] == "current score"


def test_two_groups_of_repeats_do_not_regress_one_repeat_on_another(tmp_path):
    rows = [
        ["Gene", "Day 1", None, "Day 2", None],
        *[[f"g{i}", *row, 25.1 - row[1]] for i, row in enumerate(OBS)],
    ]
    book(tmp_path, rows, merges=("B1:C1", "D1:E1"))
    items = _proposed_items(tmp_path)
    assert items[0]["values"]["x"] == "Gene"
    assert items[0]["values"]["replicates"]
    assert not readings(items)


def test_probability_classes_do_not_become_coordinates_for_log_fold_change(tmp_path):
    header, rows = split_by_class(genes())
    items = _items(tmp_path, header, rows)
    assert items[0]["title_code"] == "volcano"
    assert items[0]["values"]["x"] == "Log2 FC"
    assert items[0]["values"]["y"] == header[2:]
    assert not readings(items)


@pytest.mark.parametrize(
    "header",
    [
        ["x", "y"],
        ["经度 Longitude", "纬度 Latitude"],
        ["Longitude", "Latitude", "Offset"],
    ],
)
def test_explicit_coordinate_names_are_not_automatically_reversed(tmp_path, header):
    rows = [[(i * 7 % 23) + 4.31, (i * 11 % 23) + 2.13, i / 37] for i in range(23)]
    items = _items(tmp_path, header, [row[: len(header)] for row in rows])
    assert items[0]["values"]["x"] == header[0]
    assert items[0]["values"]["y"] == [header[1]]
    if len(header) == 3:
        assert items[0]["title_code"] == "field_map"
        assert items[0]["values"]["color"] == "Offset"
    assert not readings(items)
    manual = _proposed_items(tmp_path, answers={"x": header[1], "y": header[0]})
    assert manual[0]["values"]["x"] == header[1]
    assert manual[0]["values"]["y"] == [header[0]]


def test_a_pair_of_measurements_can_still_be_interpreted_both_ways(tmp_path):
    rows = [[(i * 7 % 23) + 4.31, (i * 11 % 23) + 2.13] for i in range(23)]
    items = _items(tmp_path, ["ext (mm)", "load (N)"], rows)
    assert readings(items)["first_result"]["values"]["y"] == ["ext (mm)"]


def test_category_comparison_does_not_offer_a_trend_of_the_record_number(tmp_path):
    # 编号不是单调序列。仅凭取值不能排除，需看实际识别出的分级和指标。
    rows = [[(i * 17) % 37 + 1, *r[1:]] for i, r in enumerate(RECORDS)]
    items = _items(tmp_path, ["Numbering", *CODES[1:]], rows)
    assert items[0]["values"]["x"] == "Severity grade"
    assert items[0]["values"]["y"] == ["Index"]
    assert not readings(items)


def test_each_fixed_coordinate_keeps_its_own_responses(tmp_path):
    table = fixed()
    for i, row in enumerate(table[1:-1]):
        row[1], row[3] = (i * 3 % 11) + 0.15, (i * 5 % 11) + 0.3
    book(tmp_path, table)
    items = _proposed_items(tmp_path)
    assert items[0]["title_code"] == "scatter"
    assert len(items[0]["values"]["y"]) == 2
    assert not readings(items)
