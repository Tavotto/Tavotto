"""同一量前后两列：有对象编号时按条件展示，但不能替用户确认配对。"""

import pytest

from tests.test_ai_data_first_choice import _items


@pytest.mark.parametrize(
    "cols", [["past score", "current score"], ["mass_pre", "mass_post"], ["评分 前", "评分 后"]]
)
def test_same_measure_at_two_visits(tmp_path, cols):
    rows = [[i + 1, x, 12.3 - i % 4] for i, x in enumerate([4, 7, 6, 11, 9, 7, 8, 3, 6, 11, 10, 5])]
    items = _items(tmp_path, ["subjects", *cols], rows)
    assert items[0]["values"]["family"] == "comparison"
    assert items[0]["values"]["y"] == cols
    assert not any(i["title_code"] == "paired_lines" for i in items)


@pytest.mark.parametrize(
    "cols",
    [
        ["past score", "current age"],
        ["height", "mass"],
        ["past", "current"],
        ["current A", "current B"],
    ],
)
def test_different_measurements_are_not_pooled(tmp_path, cols):
    rows = [[i + 1, x, 12.3 - i % 4] for i, x in enumerate([4, 7, 6, 11, 9, 7, 8, 3, 6, 11, 10, 5])]
    assert not _items(tmp_path, ["subjects", *cols], rows)[0]["values"].get("stack")


@pytest.mark.parametrize("ids", [list(range(6)) * 2, [""] * 12])
def test_non_unique_or_missing_identifier_is_not_evidence(tmp_path, ids):
    rows = [
        [ids[i], x, 12.3 - i % 4] for i, x in enumerate([4, 7, 6, 11, 9, 7, 8, 3, 6, 11, 10, 5])
    ]
    assert not _items(tmp_path, ["subject_id", "past score", "current score"], rows)[0][
        "values"
    ].get("stack")


@pytest.mark.parametrize("cols", [["Signal PRE5", "Signal POST0"], ["Speed_post10", "Speed_pre1"]])
def test_numbered_visits_keep_every_sample_but_do_not_imply_a_pair(tmp_path, cols):
    rows = [[x, 12.3 - i % 4] for i, x in enumerate([4, 7, 6, 11, 9, 7, 8, 3, 6, 11, 10, 5])]
    items = _items(tmp_path, cols, rows)
    assert items[0]["title_code"] == "points_mean"
    assert items[0]["values"]["stack"] == cols
    assert not any(i["title_code"] == "paired_lines" for i in items)


@pytest.mark.parametrize(
    "cols",
    [
        ["Signal PRE1", "Signal PRE2"],
        ["Signal PRE5", "Speed POST1"],
        ["PRE5", "POST2"],
        ["Signal PRE", "Signal POST2"],
    ],
)
def test_visit_numbers_require_a_shared_quantity_and_two_stage_markers(tmp_path, cols):
    rows = [[x, 12.3 - i % 4] for i, x in enumerate([4, 7, 6, 11, 9, 7, 8, 3, 6, 11, 10, 5])]
    assert not _items(tmp_path, cols, rows)[0]["values"].get("stack")
