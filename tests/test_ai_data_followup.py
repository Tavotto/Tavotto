# ruff: noqa: F811 - project 是测试夹具
"""随访置信区间的方向、所属测验与上下端点。"""

from __future__ import annotations

import pytest

from tavotto.engine import ai_data_figure as adf
from tests.test_ai_data_propose import commit, project, propose  # noqa: F401
from tests.test_ai_data_read_messy import runtime
from tests.test_ai_data_xlsx_layers import book, read

MERGES = ["D1:F1", "G1:I1", "B3:C3", "B9:C9"]


def followup():
    table = [
        [None, None, None, "Scale A", None, None, "Scale B"],
        [None, None, None, *(["Reference", "Treatment", "Difference"] * 2)],
    ]
    for j in [1, 2, 5]:
        table.extend(
            [
                [f"{j} weeks", "Mean", None, 10, 10 + j, j, 7, 7 - j, -j],
                [
                    None,
                    "95%\n confidence interval",
                    "Lower bound",
                    8,
                    7 + j,
                    j - 1.5,
                    6,
                    6 - j,
                    -j - 2,
                ],
                [None, None, "Upper bound", 12, 12 + j, j + 3, 8, 8 - j, -j + 1],
            ]
        )
    return table


def test_unequal_intervals_and_months_are_not_regularized(project, tmp_path, monkeypatch):
    _m, client, figs, _s = project
    d = figs / "data"
    d.mkdir(exist_ok=True)
    p = book(d, followup(), MERGES)
    s = read(p)
    assert s.sections == "followup"
    assert s.columns[:2] == ["Week", "Measure"] and s.row_numbers == [3, 3, 6, 6, 9, 9]
    mod = runtime(tmp_path, monkeypatch)
    h, rows = mod.read_sections_xlsx(p, "Raw", "followup")
    assert (h, rows) == (s.columns, s.rows)
    data = mod.trend_data(
        h,
        rows,
        "Week",
        ["Difference"],
        None,
        "Measure",
        None,
        False,
        "Difference 95% CI",
        endpoints=True,
    )
    xs, ys, errs = mod.trend_error_points(data, "Scale A", "", "Difference")
    assert xs == [1, 2, 5] and ys == [1, 2, 5]
    assert errs == [[1.5] * 3, [3] * 3]
    assert mod.trend_error_points(data, "Scale B", "", "Difference")[2] == [[2] * 3, [1] * 3]
    out = propose(client, table=p.name, render="lazy", understand=False).get_json()
    groups, difference = out["items"]
    assert groups["values"]["y"] == ["Reference", "Treatment"]
    assert all(c["kind"] == "ci95" and c["stated"] for c in groups["error_columns"])
    assert difference["values"]["y"] == ["Difference"] and difference["error"] == "ci95"
    assert commit(client, out["session"], difference["id"]).get_json()["data_check"] != "mismatch"


@pytest.mark.parametrize(
    "i,j,wrong",
    [
        (1, 8, "Other"),
        (3, 1, "90% confidence interval"),
        (3, 3, 12),
        (5, 0, "2 years"),
        (5, 5, -2),
        (8, 0, "2 weeks"),
        (9, 4, "NA"),
    ],
)
def test_must_have_consistent_roles_and_intervals(i, j, wrong):
    t = [["" if c is None else str(c) for c in r] + [""] * (9 - len(r)) for r in followup()]

    def result():
        return adf.measured_sections(t, list(range(1, len(t) + 1)), [(1, 3, 5), (1, 6, 8)])

    assert result()
    t[i][j] = str(wrong)
    assert result() is None
