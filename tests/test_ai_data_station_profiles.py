# ruff: noqa: F811 - project 是测试夹具
"""同一站点多个深度的测量，不能按经纬度跨站连线。"""

from __future__ import annotations

import pytest

from tavotto.engine import (
    ai_data_figure as adf,
    ai_data_propose as proposal,
)
from tests.test_ai_data_first_choice import _proposed_items
from tests.test_ai_data_propose import commit, project, propose  # noqa: F401
from tests.test_ai_data_read_messy import runtime
from tests.test_ai_data_xlsx_layers import book, read

WATER = "Water depth (m)"
DEPTH = "Sediment depth (cm)"
Y = "Conductivity (mS)"
HEAD = ["Station", "Latitude", "Longitude", WATER, DEPTH, Y]
AREA = "B1:G62"


def stations(order=(0, 1, 2, 3, 4, 5)):
    measurements = []
    for i in range(12):
        for j in range(5):
            reading = 20 + (i + j) % 7 + j / 10
            measurements.append(
                [
                    f"site {i}",
                    10 + i / 20,
                    122 + i / 10,
                    200 + i * 10,
                    j * 0.5,
                    "#REF!" if (i, j) == (3, 2) else reading,
                ]
            )
    return [
        [None, "Measurements"],
        *[[None, *[r[j] for j in order]] for r in [HEAD, *measurements]],
    ]


@pytest.mark.parametrize("order", [(0, 1, 2, 3, 4, 5), (1, 4, 0, 2, 5, 3)])
def test_response_against_sampling_depth_and_one_colour_per_position(tmp_path, order):
    p = book(tmp_path, stations(order))
    s = read(p, region=AREA)
    assert s.sections == "station_profiles"
    assert s.columns == [HEAD[i] for i in order] and s.header_line == 2
    assert s.row_numbers == list(range(3, 63))
    d = proposal.propose(
        tmp_path,
        project="p",
        folder=None,
        table=p.name,
        sheet="Raw",
        region=AREA,
        render="lazy",
        understand=False,
    )
    try:
        points, field = d["items"]
        assert points["title_code"] == "scatter"
        assert points["values"]["x"] == DEPTH and points["values"]["y"] == [Y]
        assert [x["mark"] for x in points["values"]["layers"]] == ["points"]
        assert field["title_code"] == "field_map"
        assert (field["values"]["x"], field["values"]["y"], field["values"]["color"]) == (
            DEPTH,
            [WATER],
            Y,
        )
        for it in (points, field):
            _, item = proposal.get_item("p", d["session"], it["id"])
            assert proposal.unplotted_rows(s, item.recipe) == [
                dict(row=20, column=Y, reason="not_a_number")
            ]
    finally:
        if d.get("session"):
            proposal.discard("p", d["session"])


@pytest.mark.parametrize("idx", [0, 1])
def test_each_view_validates_against_original_positions_even_with_bad_cell(project, idx):
    _m, client, figs, _s = project
    folder = figs / "data"
    folder.mkdir(exist_ok=True)
    path = book(folder, stations())
    before = path.read_bytes()
    d = propose(
        client, table=path.name, sheet="Raw", region=AREA, render="lazy", understand=False
    ).get_json()
    it = d["items"][idx]
    assert it["unplotted"]["count"] == 1
    got = commit(client, d["session"], it["id"]).get_json()
    assert (got["task"]["outcome"], got["data_check"]) == ("partial", "verified"), got
    assert path.read_bytes() == before


def test_identical_positions_across_stations_do_not_hide_a_colour(tmp_path):
    rows = stations()
    for row in rows[2:7]:
        row[4] = 210
    p = book(tmp_path, rows)
    out = _proposed_items(tmp_path, table=p.name, sheet="Raw", region=AREA)
    assert [v["title_code"] for v in out] == ["scatter"]


def test_named_axes_override_station_defaults(tmp_path):
    p = book(tmp_path, stations())
    out = _proposed_items(
        tmp_path,
        table=p.name,
        sheet="Raw",
        region=AREA,
        answers=dict(x="Longitude", y="Latitude", group="none"),
    )
    assert out[0]["values"]["x"] == "Longitude" and out[0]["values"]["y"] == ["Latitude"]


@pytest.mark.parametrize(
    "i,j,bad",
    [
        (1, 1, "Name"),
        (1, 3, "Height (m)"),
        (1, 4, "Depth"),
        (1, 5, "Age (yr)"),
        (1, 6, "Error"),
        (2, 2, 94),
        (2, 3, 190),
        (3, 2, 22),
        (3, 4, 210),
        (4, 5, 0.25),
        (4, 5, "unknown"),
        (4, 6, "<1"),
    ],
)
def test_conflicts_do_not_establish_repeated_profiles(tmp_path, i, j, bad):
    rows = stations()
    rows[i][j] = bad
    p = book(tmp_path, rows)
    try:
        s = read(p, region=AREA)
    except adf.DataSourceError:
        return
    assert s.sections != "station_profiles"


def test_renamed_response_and_reordered_axes_cannot_reuse_old_script(tmp_path, monkeypatch):
    p = book(tmp_path, stations())
    s = read(p, region=AREA)
    assert s.sections == "station_profiles"
    mod = runtime(tmp_path, monkeypatch)
    assert mod.read_sections_xlsx(p, "Raw", s.sections, s.section_details, s.region) == (
        s.columns,
        s.rows,
    )
    rows = stations()
    rows[1][-1] = "Conductivity (S)"
    p = book(tmp_path, rows)
    with pytest.raises(ValueError, match="data_header_invalid"):
        mod.read_sections_xlsx(p, "Raw", s.sections, s.section_details, s.region)


def test_small_station_set_can_be_shown_by_name_with_no_interpolation(tmp_path):
    path = book(tmp_path, stations()[:22])
    out = _proposed_items(tmp_path, table=path.name, sheet="Raw", region="B1:G22")
    first = out[0]
    assert first["title_code"] == "scatter" and first["values"]["group"] == "Station"
    assert first["values"]["y"] == [Y] and first["facts"]["drawn"] == 19
    assert all(layer["mark"] == "points" for layer in first["values"]["layers"])


def test_water_depth_units_must_not_be_confused_with_capitals(tmp_path):
    rows = stations()
    rows[1][4] = "Water depth (M)"
    assert read(book(tmp_path, rows), region=AREA).sections != "station_profiles"


def test_an_empty_reading_is_not_assumed_to_be_a_broken_formula(tmp_path):
    rows = stations()
    rows[20][-1] = None
    assert read(book(tmp_path, rows), region=AREA).sections != "station_profiles"
