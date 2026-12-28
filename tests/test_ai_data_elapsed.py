# ruff: noqa: F811 - project 是测试夹具
"""同一行中两时点的有符号差值，不把左右界当观测。"""

from __future__ import annotations

import pytest

from tavotto.engine import ai_data_figure as adf
from tests.test_ai_data_propose import project, propose  # noqa: F401
from tests.test_ai_data_read_messy import runtime
from tests.test_ai_data_xlsx_layers import book, read


def records():
    return [
        ["Cohort", "Time A1", "Time A2", "Time B1,L", "Time B1,R", "Time B2,L", "Time B2,R"],
        ["G", 11, 8, 3, 6, None, 6],
        ["G", 10, 16, None, None, 8, 13],
        ["G", 11, 13, None, 1, 4, None],
        ["H", -5, 0, -8, -7, -3, 0],
        ["H", 2, 2, None, None, 1, 1],
        ["H", 10, 14, 5, 10, None, None],
    ]


def test_differences_use_neither_time_origin_nor_window_bounds(project, tmp_path, monkeypatch):
    _m, client, figs, _s = project
    d = figs / "data"
    d.mkdir(exist_ok=True)
    p = book(d, records())
    s = read(p)
    assert s.sections == "elapsed" and s.columns[:-1] == records()[0]
    assert [float(row[-1]) for row in s.rows] == [-3, 6, 2, 5, 0, 4]
    assert s.rows[0][5:7] == ["", "6"]
    mod = runtime(tmp_path, monkeypatch)
    assert mod.read_sections_xlsx(p, "Raw", s.sections, s.section_details) == (s.columns, s.rows)
    out = propose(client, table=p.name, render="lazy", understand=False).get_json()
    assert [i["title_code"] for i in out["items"]] == ["ecdf", "ecdf_groups"]
    assert all(i["values"]["y"] == ["Observed Time A2 − Time A1"] for i in out["items"])
    assert out["items"][1]["values"]["group"] == "Cohort"


@pytest.mark.parametrize(
    "i,j,text",
    [
        (0, 1, "Time D1"),
        (0, 3, "Time B1,R"),
        (0, 6, "Time C2,R"),
        (1, 2, ""),
        (1, 3, "7"),
        (2, 6, "ND"),
    ],
)
def test_unmatched_or_incomplete_observations_are_not_imputed(i, j, text):
    table = [["" if c is None else str(c) for c in r] for r in records()]
    numbers = list(range(1, len(table) + 1))
    assert adf.paired_clock_table(table, numbers)
    table[i][j] = text
    assert adf.paired_clock_table(table, numbers) is None
