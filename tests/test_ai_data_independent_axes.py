# ruff: noqa: F811 - project 是测试夹具
"""相同的列名不保证同一套横坐标。保留每套数据的原始长度和行序。"""

from __future__ import annotations

import pytest

from tavotto.engine import ai_data_figure as adf, ai_data_recipe as recipe
from tests.test_ai_data_propose import commit, project, propose  # noqa: F401
from tests.test_ai_data_recipe import check, codes, rec
from tests.test_ai_data_xlsx_layers import book, read, same_table_three_ways


def recording():
    return [
        ["x1", "", "", "x2", ""],
        *[[i, i / 2, 5, i / 3, i / 4] for i in range(1, 10)],
        [10, 5, 5, "--", None],
        [11, 5.5, 5, None, None],
        [12, 6, 5, 0, 9],
        [12, 6, 5, 0.1, 5],
    ]


def test_each_numbered_block_has_its_own_axis(project, tmp_path, monkeypatch):
    _m, client, figs, _s = project
    data = figs / "data"
    data.mkdir(exist_ok=True)
    path = book(data, recording())
    s = read(path)
    assert s.numbered_axes == (("x1", "col2", "col3"), ("x2", "col5"))
    same_table_three_ways(tmp_path, monkeypatch, path, s)
    result = propose(client, table=path.name, render="lazy", understand=False).get_json()
    line, scatter = result["items"][:2]
    assert line["title_code"] == "line_points"
    assert (line["values"]["x"], line["values"]["y"]) == ("x1", ["col2", "col3"])
    assert line["series_facts"]["rows_all"] == 13
    assert scatter["title_code"] == "scatter"
    assert (scatter["values"]["x"], scatter["values"]["y"]) == ("x2", ["col5"])
    assert scatter["facts"]["drawn"] == 11
    assert scatter["cells"][0]["ignored"] == 1
    for item in [line, scatter]:
        assert commit(client, result["session"], item["id"]).get_json()["data_check"] == "verified"


@pytest.mark.parametrize(
    "i, j, value",
    [(0, 3, "x3"), (0, 1, "voltage"), (2, 0, ""), (3, 2, "ND"), (4, 4, ""), (10, 4, "10")],
)
def test_incomplete_or_named_blocks_are_not_inferred(i, j, value):
    table = [["" if v is None else str(v) for v in row] for row in recording()]
    table[i][j] = value
    assert not adf._numbered_axes(table, 0)


@pytest.mark.parametrize("i, j, value", [(-1, 1, 5), (4, 0, 8)])
def test_numbered_headers_never_authorise_conflicting_lines(tmp_path, i, j, value):
    rows = recording()
    rows[i][j] = value
    path = book(tmp_path, rows)
    s = read(path)
    assert not recipe._numbered_curve(recipe._Values(s), "x1", ["col2", "col3"])
    r = rec(
        path.name,
        "trend",
        ["points", "line"],
        ["col2", "col3"],
        sheet="Raw",
        x="x1",
        order="by_row",
    )
    problems = recipe.validate_recipe(
        adf.profile_folder(tmp_path), r, confirmed=recipe.Confirmed(), values=s
    )
    assert "roles_invalid" in codes(problems)


def fixed():
    return [
        ["Strain (%)", "Signal (%)"] * 2,
        *[[1, i * 2, 3, 7 + i] for i in range(8)],
        [None, 13, None, None],
    ]


def test_fixed_pairs_show_raw_values_and_report_orphan_reading(project):
    _m, client, figs, _s = project
    data = figs / "data"
    data.mkdir(exist_ok=True)
    path = book(data, fixed())
    s = read(path)
    assert recipe._fixed_pair_axes(s)
    result = propose(client, table=path.name, render="lazy", understand=False).get_json()
    top = result["items"][0]
    assert top["title_code"] == "scatter"
    assert result["roles"]["pairs"] == [s.columns[:2], s.columns[2:]]
    assert top["facts"]["rows"] == 17
    assert top["facts"]["drawn"] == 16 and top["facts"]["skipped_missing"] == 1
    assert top["unplotted"]["count"] == 1
    assert commit(client, result["session"], top["id"]).get_json()["data_check"] == "verified"


@pytest.mark.parametrize("change", ["constant", "varied", "same", "units"])
def test_pairs_require_distinct_constants_and_identical_quantities(tmp_path, change):
    table = fixed()
    if change == "constant":
        for row in table[1:-1]:
            row[1] = 3
    if change == "varied":
        table[2][0] = 2
    if change == "same":
        for row in table[1:-1]:
            row[2] = 1
    if change == "units":
        table[0][3] = "Signal (dB)"
    assert not recipe._fixed_pair_axes(read(book(tmp_path, table)))


def test_fit_requires_variation_within_every_group(tmp_path):
    rows = [f"{g},{i if g == 'B' else 9},{i + 2}" for g in "AB" for i in range(8)]
    (tmp_path / "xy.csv").write_text("group,x,y\n" + "\n".join(rows), encoding="utf-8")
    profile = adf.profile_folder(tmp_path)

    def problems(marks):
        r = rec("xy.csv", "relationship", marks, ["y"], x="x", group="group")
        return codes(check(profile, tmp_path, r))

    assert not problems(["points"])
    assert problems(["points", "fit_line"]) == {"x_single_valued"}


def test_distinct_units_are_not_disambiguating_letters(tmp_path):
    table = fixed()
    table[0] = ["Force (N)", "Response (V)", "Force (T)", "Response (W)"]
    s = read(book(tmp_path, table))
    assert not recipe._fixed_pair_axes(s)
    assert not recipe._sheet_copies(s.columns[::2], s)
