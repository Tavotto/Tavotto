# ruff: noqa: F811 - project 是测试夹具
"""三个线性化坐标各自成图，重复表头不成为一行观测，初始浓度不能当响应。"""

import math

import pytest

from tavotto.engine import ai_data_figure as adf
from tests.test_ai_data_propose import commit, project, propose  # noqa: F401
from tests.test_ai_data_read_messy import runtime
from tests.test_ai_data_xlsx_layers import book, read


def measurements(c, count=6):
    rows = [["t (s)", "C0", "qt", "qe", "log(qe-qt)", "t/qt", "sqrt(t)"], [0, c]]
    for i in range(1, count + 1):
        t = i * i
        q = i * c / 10
        rows.append([t, c, q, c, math.log10(c - q), t / q, math.sqrt(t)])
    return rows


def test_validated_transforms_are_fitted_per_initial_condition(project, tmp_path, monkeypatch):
    _m, client, figs, _s = project
    folder = figs / "data"
    folder.mkdir(exist_ok=True)
    rows = [*measurements(20), [], *measurements(30)]
    path = book(folder, rows)
    area = "A1:G17"
    s = read(path, region=area)
    assert s.sections == "kinetic" and s.columns[-1] == "Series"
    assert len(s.rows) == 14 and {r[-1] for r in s.rows} == {"C0 = 20", "C0 = 30"}
    out = propose(
        client, table=path.name, sheet="Raw", region=area, render="lazy", understand=False
    ).get_json()
    items = out["items"]
    assert [(i["values"]["x"], i["values"]["y"]) for i in items] == [
        ("t (s)", ["log(qe-qt)"]),
        ("t (s)", ["t/qt"]),
        ("sqrt(t)", ["qt"]),
    ]
    assert all(i["title_code"] == "scatter_fit" and i["values"]["group"] == "Series" for i in items)
    assert all(i["facts"]["drawn"] == 12 and i["facts"]["skipped_missing"] == 2 for i in items)
    assert commit(client, out["session"], items[0]["id"]).get_json()["data_check"] == "verified"
    mod = runtime(tmp_path, monkeypatch)
    assert mod.read_sections_xlsx(path, "Raw", "kinetic", s.section_details, area) == (
        s.columns,
        s.rows,
    )
    rows[3][-1] = 19
    with pytest.raises(ValueError, match="data_header_invalid"):
        mod.read_sections_xlsx(book(folder, rows), "Raw", "kinetic", s.section_details, area)


def test_a_short_group_does_not_borrow_observations_for_a_fit(project):
    _m, client, figs, _s = project
    folder = figs / "data"
    folder.mkdir(exist_ok=True)
    path = book(folder, [*measurements(10, 4), [], *measurements(30)])
    out = propose(
        client, table=path.name, sheet="Raw", region="A1:G15", render="lazy", understand=False
    ).get_json()
    assert [i["title_code"] for i in out["items"]] == ["scatter"] * 3


@pytest.mark.parametrize(
    "row,col,bad",
    [
        (2, 0, -5),
        (1, 0, -0.5),
        (2, 1, 5),
        (2, 2, 0),
        (3, 3, 100),
        (3, 4, 2),
        (2, 5, 9),
        (3, 6, 99),
        (4, 1, ""),
        (5, 0, 2),
        (0, 1, "Yield"),
    ],
)
def test_a_formula_heading_alone_cannot_authorize_a_transform(row, col, bad):
    raw = measurements(20)
    raw[row][col] = bad
    table = [[*map(str, r), *([""] * (7 - len(r)))] for r in raw]
    assert adf.kinetic_sections(table, list(range(1, len(table) + 1))) is None
