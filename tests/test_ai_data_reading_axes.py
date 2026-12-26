"""备选也要尊重表里定下的坐标。用界面的懒模式验证首选、备选和手动改列。"""

from __future__ import annotations

import pytest

from tests.test_ai_data_first_choice import _items, _proposed_items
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
