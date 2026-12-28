# ruff: noqa: F811 - project 是测试夹具
"""量名、单位、通道名三行。每个通道都有独立坐标与一份归一化副本。"""

from __future__ import annotations

import pytest

from tavotto.engine import (
    ai_data_conventions as conventions,
    ai_data_figure as adf,
    ai_data_recipe as recipe,
)
from tests.test_ai_data_propose import commit, project, propose  # noqa: F401
from tests.test_ai_data_xlsx_layers import book, read


def traces():
    return [
        ["Time", "Signal", "Signal", "Time", "Signal", "Normalized1"],
        ["μs", "a.u.", "a.u.", "μs", "a.u.", ""],
        ["alpha"] * 3 + ["beta"] * 3,
        *[
            [i, 2 * i, i / 10, *([i // 2, 3 * i, round(i / 7, 5)] if i < 8 else [None, None, None])]
            for i in range(11)
        ],
    ]


def test_independent_clocks_have_separate_panels_and_keep_each_reading(project):
    _m, client, figs, _s = project
    data = figs / "data"
    data.mkdir(exist_ok=True)
    path = book(data, traces())
    s = read(path)
    assert s.trace_pairs == (("alpha · Time", "alpha · Signal"), ("beta · Time", "beta · Signal"))
    assert read(path, header_row=s.header_line).trace_pairs == s.trace_pairs
    assert s.col_units["alpha · Time"] == "μs"
    profile = adf.profile_folder(data)
    out = recipe.default_candidates(
        profile, table=path.name, sheet="Raw", confirmed=recipe.Confirmed(), values=s
    )
    top = out.items[0].recipe
    assert top.channel_panels and top.x == "Time"
    assert top.stack_xs == ("alpha · Time", "beta · Time") and top.stack == (
        "alpha · Signal",
        "beta · Signal",
    )
    long = recipe.with_cells_applied(s, top)
    assert len(long.rows) == 19
    assert long.rows[11:13] == [["0", "0", "beta"], ["0", "3", "beta"]]
    result = propose(client, table=path.name, render="lazy", understand=False).get_json()
    c = result["items"][0]
    assert c["title_code"] == "trend_facets"
    assert c["facts"]["drawn"] == 19 and c["facts"]["groups"] == 2
    assert c["values"]["panels"] == [0, 1] and c["values"]["facet"] is None
    assert "replicates" not in c["values"]
    assert [layer["mark"] for layer in c["values"]["layers"]] == ["points"]
    assert result["roles"]["pairs"] == [list(pair) for pair in s.trace_pairs]
    assert commit(client, result["session"], c["id"]).get_json()["data_check"] == "verified"
    (script,) = (data / "tavotto_figures").glob("*_figure*.py")
    code = script.read_text(encoding="utf-8")
    assert "Time (μs)" in code and "Signal (a.u.)" in code


@pytest.mark.parametrize(
    "i,j,cell",
    [
        (0, 3, "Force"),
        (0, 5, "SD"),
        (1, 3, "s"),
        (1, 4, "mV"),
        (2, 4, "alpha"),
        (5, 4, None),
        (6, 2, None),
        (7, 2, 0.4001),
        (8, 3, -1),
        (9, 2, "ND"),
    ],
)
def test_independent_column_must_not_be_treated_as_a_normalised_copy(i, j, cell):
    table = traces()
    table[i][j] = cell
    table = [["" if value is None else str(value) for value in row] for row in table]
    assert adf._timed_channels(table, list(range(1, len(table) + 1)), 0) is None


def test_explicit_choice_can_use_the_normalised_series(tmp_path):
    path = book(tmp_path, traces())
    s = read(path)
    out = recipe.default_candidates(
        adf.profile_folder(tmp_path),
        table=path.name,
        sheet="Raw",
        confirmed=recipe.Confirmed(),
        values=s,
        picks={"x": s.columns[0], "y": s.columns[2]},
    )
    assert out.items[0].recipe.y == (s.columns[2],) and not out.items[0].recipe.stack_xs


def test_one_candidate_only_expands_independent_clocks_once(tmp_path, monkeypatch):
    """一个通道配方就够时，只展开一次整表，仍让 enforce_order 做取值校验。"""
    path = book(tmp_path, traces())
    source = read(path)
    profile = adf.profile_folder(tmp_path)
    expanded = []
    apply_stack = adf.apply_stack

    def track(*args, **kwargs):
        header, rows = apply_stack(*args, **kwargs)
        expanded.append(len(rows))
        return header, rows

    monkeypatch.setattr(adf, "apply_stack", track)
    out = recipe.default_candidates(
        profile, table=path.name, sheet="Raw", confirmed=recipe.Confirmed(), values=source
    )
    assert len(out.items) == 1 and out.items[0].recipe.channel_panels
    assert expanded == [19]


@pytest.mark.parametrize(
    "mismatch",
    ["3.2", "n = 7", "axon = 2", "n = " + "1" * 5000],
    ids=["signal", "gap", "other", "out_of_range"],
)
def test_a_counter_stops_at_the_first_contradicting_value(mismatch):
    def samples():
        yield "n = 1"
        yield mismatch
        pytest.fail("已经遇到不连续的值，不应再遍历整列")

    assert not conventions.nth_rows(samples())


def test_a_counter_requires_at_least_two_labels_and_checks_the_final_one():
    assert not conventions.nth_rows(iter(()))
    assert not conventions.nth_rows(iter(["重复 1"]))
    assert conventions.nth_rows(iter(["Rep 01", "REP 02", "rep 03"]))
    assert not conventions.nth_rows(iter(["重复 1", "重复 2", "重复 4"]))
