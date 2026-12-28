# ruff: noqa: F811 - project 是测试夹具
"""重复条件表头下的原信号、浓度比、对数值是同一次观测的三种表示。"""

from __future__ import annotations

import math

import pytest

from tavotto.engine import ai_data_figure as adf, ai_data_recipe as recipe
from tests.test_ai_data_propose import commit, project, propose  # noqa: F401
from tests.test_ai_data_read_messy import runtime
from tests.test_ai_data_xlsx_layers import book, read


def run(label, initial, times, ph):
    return [
        ["2024.4.2"],
        ["V=150mL", "T=20℃", "A=1", f"pH={ph}", 0.084, label],
        ["Time (min)", "Area", "Ct/C0", "ln(Ct/C0)"],
        *[[t, initial / (t + 1), 1 / (t + 1), math.log(1 / (t + 1))] for t in times],
    ]


def notebook():
    return (
        run("control", 30, [0, 1, 2, 4, 5], 6)
        + run("sample", 120, [0, 0.5, 2, 3], 8)
        + [[None, None, None, "Result", 0.01]]
    )


def test_run_boundaries_are_not_repeats_or_crossed_lines(project):
    _m, client, figs, _s = project
    data = figs / "data"
    data.mkdir(exist_ok=True)
    p = book(data, notebook())
    s = read(p)
    assert s.sections == "runs"
    assert s.columns == ["Time (min)", "Area", "Ct/C0", "ln(Ct/C0)", "Series"]
    assert len(s.rows) == 9 and s.row_numbers == [4, 5, 6, 7, 8, 12, 13, 14, 15]
    assert [row[-1] for row in s.rows] == ["control (pH=6)"] * 5 + ["sample (pH=8)"] * 4
    out = propose(client, table=p.name, render="lazy", understand=False).get_json()
    top = out["items"][0]
    assert top["title_code"] == "line_points"
    assert top["values"]["group"] == "Series" and top["values"]["y"] == ["Ct/C0"]
    assert top["facts"]["drawn"] == 9 and top["facts"]["groups"] == 2
    assert [item["values"]["y"][0] for item in out["items"]] == [
        "Ct/C0",
        "Ct/C0",
        "ln(Ct/C0)",
        "Area",
    ]
    facets = out["items"][1]
    assert facets["title_code"] == "trend_facets" and facets["values"]["facet"] == "Series"
    assert commit(client, out["session"], facets["id"]).get_json()["data_check"] == "verified"
    assert commit(client, out["session"], top["id"]).get_json()["data_check"] == "verified"


def test_runtime_rechecks_each_segment_and_explicit_choice_wins(tmp_path, monkeypatch):
    rows = notebook()
    rows[10][3] = "ln（Ct/C0）"
    p = book(tmp_path, rows)
    s = read(p)
    assert s.sections == "runs"
    mod = runtime(tmp_path, monkeypatch)
    assert mod.read_sections_xlsx(p, "Raw", "runs") == (s.columns, s.rows)
    one = read(p, region="A3:D8")
    assert one.sections is None and len(one.rows) == 5
    out = recipe.default_candidates(
        adf.profile_folder(tmp_path),
        table=p.name,
        sheet="Raw",
        values=s,
        confirmed=recipe.Confirmed(),
        picks={"x": s.columns[0], "y": "Area", "group": "Series"},
    )
    assert out.items[0].recipe.y == ("Area",)
    rows[14][2] = 0.8
    book(tmp_path, rows)
    with pytest.raises(ValueError, match="data_header_invalid"):
        mod.read_sections_xlsx(p, "Raw", "runs")


def test_duplicate_names_use_distinct_source_rows(tmp_path):
    rows = notebook()
    rows[9] = rows[1]
    s = read(book(tmp_path, rows))
    assert [row[-1] for row in s.rows] == ["#3"] * 5 + ["#11"] * 4


@pytest.mark.parametrize(
    "i,j,value",
    [
        (2, 1, "Other signal"),
        (4, 1, 4),
        (7, 2, 0.53),
        (4, 3, -0.5),
        (4, 0, 0),
        (11, 0, 3),
        (11, 2, 0),
        (13, 1, None),
        (13, 4, 5),
        (12, 0, 0),
    ],
)
def test_incomplete_or_conflicting_runs_are_never_combined(i, j, value):
    rows = notebook()
    rows[i].extend([None] * (6 - len(rows[i])))
    rows[i][j] = value
    rows = [["" if v is None else str(v) for v in row] + [""] * (6 - len(row)) for row in rows]
    assert adf.recorded_runs(rows, list(range(1, len(rows) + 1))) is None
