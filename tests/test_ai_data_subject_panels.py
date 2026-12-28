# ruff: noqa: F811 - project 是测试夹具
"""同一批个体的不同指标不能混用时间、量纲或观测。"""

import pytest

from tavotto.engine import (
    ai_data_conventions as conventions,
    ai_data_figure as adf,
    ai_data_recipe as recipe,
)
from tests.test_ai_data_propose import commit, project, propose  # noqa: F401
from tests.test_ai_data_xlsx_layers import book, read


def panels():
    header = ["WT", "Animal1", "Animal2", "Animal3"]
    return [
        [*header, None, *header],
        ["Time (h)", *(["Depth (mm)"] * 3), None, "Time (h)", *(["Speed (mm/h)"] * 3)],
        *[[i, i - 1, i, i + 1, None, i + 0.25, i + 0.5, i + 1, i + 2] for i in range(1, 12)],
    ]


def test_each_measurement_keeps_its_own_coordinates_and_all_subjects(project):
    _m, client, figs, _s = project
    data = figs / "data"
    data.mkdir(exist_ok=True)
    path = book(data, panels())
    s = read(path)
    assert s.columns[0] == "A · WT · Time (h)"
    assert s.columns[4] == "F · WT · Time (h)"
    assert s.columns == read(path, header_row=s.header_line).columns
    result = propose(client, table=path.name, render="lazy", understand=False).get_json()
    for n, q in enumerate(["Depth (mm)", "Speed (mm/h)"]):
        item = result["items"][n]
        assert item["quantity"] == q and item["title_code"] == "line_band"
        assert item["values"]["x"] == s.columns[n * 4]
        assert item["values"]["y"] == s.columns[n * 4 + 1 : n * 4 + 4]
        assert item["values"]["replicates"]
        assert item["values"]["layers"][0]["summary"] == "mean_sd"
        assert item["facts"]["drawn"] == 33 and item["facts"]["x_values"] == 11
        assert commit(client, result["session"], item["id"]).get_json()["data_check"] == "verified"


@pytest.mark.parametrize(
    "i,j,new", [(0, 8, "Animal4"), (0, 3, "Label"), (1, 2, "Pressure (bar)"), (1, 5, "Weight (g)")]
)
def test_headers_have_to_agree(i, j, new):
    rows = panels()
    rows[i][j] = new
    names = [f"{a} · {b}" for a, b in zip(*rows[:2]) if a and b]
    assert not conventions.subject_panels(names)


@pytest.mark.parametrize("i,j,new", [(4, 5, 2.25), (4, 7, None), (3, 0, 20)])
def test_decline_if_clocks_repeat_or_subjects_are_missing(tmp_path, i, j, new):
    table = panels()
    table[i][j] = new
    path = book(tmp_path, table)
    s = read(path)
    f = adf.profile_folder(tmp_path)
    assert not recipe._subject_candidates(f, f.tables[0], s, recipe.Confirmed(), {})


def test_explicit_request_uses_individual_columns(tmp_path):
    p = book(tmp_path, panels())
    s = read(p)
    out = recipe.default_candidates(
        adf.profile_folder(tmp_path),
        table=p.name,
        sheet="Raw",
        confirmed=recipe.Confirmed(),
        values=s,
        picks={"x": s.columns[4], "y": s.columns[6], "replicates": "off"},
    )
    top = out.items[0].recipe
    assert top.x == s.columns[4] and top.y == (s.columns[6],) and not top.stack
