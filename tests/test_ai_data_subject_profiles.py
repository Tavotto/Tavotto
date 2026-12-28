# ruff: noqa: F811 - project 是测试夹具
"""同一坐标、每个个体多种量。结构和观测要分别核对。"""

import pytest

from tavotto.engine import (
    ai_data_conventions as conventions,
    ai_data_recipe as recipe,
    ai_data_template as template,
)
from tests.test_ai_data_first_choice import _proposed_items
from tests.test_ai_data_propose import commit, project, propose  # noqa: F401
from tests.test_ai_data_xlsx_layers import book, read

X = "Position (%)"
YS = ["Pressure (kPa)", "Speed (µm/h)"]
AREA = "A2:M10"


def table():
    subjects = [f"Mouse {j}" for j in range(1, 7)]
    rows = [
        ["Profile"],
        [None, *(s for s in subjects for _ in YS)],
        [X, *(YS * len(subjects))],
    ]
    for i in range(7):
        line = [10 * i]
        for j in range(6):
            line += [i + j / 10, 100 + 3 * i + j]
        if i != 4:
            line[1] = None
        if i == 2:
            line[3] = None
        line[8] = None
        rows.append(line)
    return rows


@pytest.mark.parametrize("repeat", [False, True])
def test_one_plot_per_measurement_includes_single_points_and_skips_only_empty_series(
    tmp_path, repeat
):
    rows = table()
    if repeat:
        rows[-1] = list(rows[-2])
    p = book(tmp_path, rows)
    s = read(p, region=AREA)
    out = _proposed_items(tmp_path, table=p.name, sheet="Raw", region=AREA)
    assert [item["title_code"] for item in out] == ["scatter" if repeat else "line_units"] * 2
    for j, it in enumerate(out):
        v = it["values"]
        assert v["x"] == X and it["quantity"] == YS[j]
        assert {i["mark"] for i in v["layers"]} == ({"points"} if repeat else {"line", "points"})
        assert all(i["summary"] == "none" for i in v["layers"])
        counts = {i["y"]: i["n"] for i in it["series_facts"]["series"]}
        want = {
            s.columns[k]: sum(row[k] is not None for row in rows[3:])
            for k in range(1 + j, 13, 2)
            if k != 8
        }
        assert counts == want and set(v["y"]) == set(want)
        assert len(v["y"]) == len(want)
        assert template._shared_label(v["y"], s) == YS[j]


@pytest.mark.parametrize(
    "i,j,val",
    [
        (1, 4, "Mouse 5"),
        (1, 2, "Group B"),
        (2, 0, "Sample ID"),
        (2, 4, "Speed (mm/h)"),
        (4, 0, -5),
        (4, 0, None),
        (4, 1, "ND"),
    ],
)
def test_no_silent_combination_with_bad_headers_or_ambiguous_positions(tmp_path, i, j, val):
    rows = table()
    rows[i][j] = val
    s = read(book(tmp_path, rows), region=AREA)
    assert not recipe._subject_profiles(s)


@pytest.mark.parametrize(
    "label", ["SEM (kPa)", "Mean (kPa)", "P (adjusted)", "Time (h)", "Temperature"]
)
def test_statistics_and_clocks_are_not_second_measurements(label):
    names = [f"Mouse {n} · {q}" for n in range(6) for q in [YS[0], label]]
    assert not conventions.subject_measures([X, *names])


def test_only_for_selected_range_and_manual_axis_choice_wins(tmp_path):
    p = book(tmp_path, table())
    s = read(p, region=AREA)
    assert not recipe._subject_profiles(read(p))
    chosen = s.columns[5]
    out = _proposed_items(
        tmp_path,
        table=p.name,
        sheet="Raw",
        region=AREA,
        answers=dict(x=X, y=chosen, group="none"),
    )
    assert out[0]["values"]["y"] == [chosen] and out[0]["values"]["x"] == X


@pytest.mark.parametrize("idx", [0, 1])
def test_individual_lines_commit_against_original_source(project, idx):
    _m, client, figs, _s = project
    folder = figs / "data"
    folder.mkdir(exist_ok=True)
    path = book(folder, table())
    before = path.read_bytes()
    d = propose(
        client, table=path.name, sheet="Raw", region=AREA, render="lazy", understand=False
    ).get_json()
    it = d["items"][idx]
    assert it["title_code"] == "line_units"
    got = commit(client, d["session"], it["id"]).get_json()
    assert got["data_check"] == "verified", got
    assert path.read_bytes() == before
