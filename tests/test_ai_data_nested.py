# ruff: noqa: F811 - project 是测试夹具
"""不能把技术重复的每个读数当作一个独立的实验单位。"""

from __future__ import annotations

import pytest

from tavotto.engine import ai_data_figure as adf
from tests.test_ai_data_propose import commit, project, propose  # noqa: F401
from tests.test_ai_data_read_messy import runtime
from tests.test_ai_data_xlsx_layers import book, read


def balanced():
    return [
        ["Length (µm)"],
        [None, "Bio-rp1", None, None, None, None, "Bio-rp2"],
        [None, "tech-rp1", None, "tech-rp2", None, None, "tech-rp1", None, "tech-rp2"],
        ["A", 1, 3, 7, 9, None, 12, 14, 10, 8],
        ["B", 3, 2, 1, 2, None, 10, 11, 11, 12],
        ["C", 1, 2, 1, 2, None, 3, 4, 3, 4],
    ]


def test_mean_within_biological_unit_before_group_summary(project, tmp_path, monkeypatch):
    _m, client, figs, _s = project
    d = figs / "data"
    d.mkdir(exist_ok=True)
    p = book(d, balanced())
    s = read(p)
    assert s.sections == "biological"
    assert s.row_numbers == [4, 5, 6]
    assert s.rows == [["A", "5.0", "11.0"], ["B", "2.0", "11.0"], ["C", "1.5", "3.5"]]
    assert "mean per biological replicate" in s.columns[1]
    mod = runtime(tmp_path, monkeypatch)
    assert mod.read_sections_xlsx(p, "Raw", "biological") == (s.columns, s.rows)
    out = propose(client, table=p.name, render="lazy", understand=False).get_json()
    item = out["items"][0]
    assert item["title_code"] == "points_mean"
    assert item["values"]["x"] == "Group" and item["values"]["y"] == s.columns[1:]
    check = commit(client, out["session"], item["id"]).get_json()
    assert check["data_check"] != "mismatch"


@pytest.mark.parametrize(
    "i, j, change",
    [
        (1, 6, "Bio-rp1"),
        (1, 1, "Day 1"),
        (2, 8, "tech-rp3"),
        (2, 3, "tech-rp1"),
        (3, 4, ""),
        (3, 5, "27"),
        (3, 9, "NA"),
        (4, 0, "A"),
        (5, 3, "1e300"),
    ],
)
def test_incomplete_or_unbalanced_units_are_not_collapsed(i, j, change):
    table = [
        ["" if x is None else str(x) for x in row] + [""] * (10 - len(row)) for row in balanced()
    ]
    nums = list(range(1, 7))
    assert adf.nested_replicates(table, nums)
    table[i][j] = change
    assert adf.nested_replicates(table, nums) is None


def trials():
    return [
        ["Replicate", "Cold", "Hot", None, "Replicate", "Cold", "Hot"],
        [1, 1, 6, None, 2, 6, 2],
        [1, 3, 9, None, 2, None, 7],
        [1, 2, None, None, 2, 4, 3],
        [None, None, None, None, 2, 1, 8],
    ]


def test_parallel_trials_keep_all_points_and_separate_means(project, tmp_path, monkeypatch):
    _m, client, figs, _s = project
    d = figs / "data"
    d.mkdir(exist_ok=True)
    p = book(d, trials())
    s = read(p)
    assert s.sections == "replicates" and s.row_numbers == [2, 3, 4, 2, 3, 4, 5]
    mod = runtime(tmp_path, monkeypatch)
    h, rows = mod.read_sections_xlsx(p, "Raw", "replicates")
    assert (h, rows) == (s.columns, s.rows)
    h, rows = mod.apply_stack(h, rows, h[1:], "value", "group", "Replicate", h[1:], keep_gaps=False)
    assert len(rows) == 12
    data = mod.comparison_data(h, rows, "group", "value", "Replicate", None, "as_given")
    assert data["groups"] == ["Replicate 1", "Replicate 2"]
    assert mod.category_labels(data, "", True) == ["Cold\n(n = 3/3)", "Hot\n(n = 2/4)"]
    assert data["cells"][("", "Hot", "Replicate 2")] == [2, 7, 3, 8]
    out = propose(client, table=p.name, render="lazy", understand=False).get_json()
    item = out["items"][0]
    assert item["title_code"] == "points_mean" and item["values"]["y"] == ["Cold", "Hot"]
    check = commit(client, out["session"], item["id"]).get_json()
    assert check["data_check"] != "mismatch"


@pytest.mark.parametrize(
    "i,j,v",
    [(0, 5, "Short"), (2, 0, "2"), (3, 4, ""), (2, 6, "ND"), (1, 3, "1"), (0, 0, "Time")],
)
def test_trial_blocks_need_stable_identifiers_and_matching_conditions(i, j, v):
    t = [["" if x is None else str(x) for x in row] for row in trials()]
    nums = [1, 2, 3, 4, 5]
    assert adf.measured_sections(t, nums, [])[0] == "replicates"
    t[i][j] = v
    assert adf.measured_sections(t, nums, []) is None
