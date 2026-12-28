# ruff: noqa: F811 - project 是测试夹具
"""深度序列里的站点说明、非数值参照和不定量标记。保留原行号，不把底层水挪到零深度。"""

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

X = "Depth (mm)"
Y = "Conductivity (mS)"
AREA = "A1:B14"


def profile():
    return [
        ["Station K"],
        ["Water depth:", "410 m"],
        ["Location:", "Near the outflow"],
        [X, Y],
        ["Bottom water", 2.5],
        ["Bottom water", 4.7],
        [0.5, 1.0],
        [2, "ND"],
        [3, 4.0],
        [4.5, 3.0],
        [5, "ND"],
        [6, "ND"],
        [8, 2.2],
        [10, 3.7],
    ]


@pytest.mark.parametrize("area", [AREA, "A4:B14", "A1:B13"])
def test_metadata_does_not_supply_an_axis_and_the_detections_keep_their_depth(
    tmp_path, monkeypatch, area
):
    p = book(tmp_path, profile())
    s = read(p, region=area)
    assert s.columns == [X, Y] and s.header_line == 4
    assert s.sections == "depth_profile"
    assert s.row_numbers == list(range(5, 14 if area.endswith("13") else 15))
    assert s.rows[0] == ["", "2.5"] and s.rows[1] == ["", "4.7"]
    assert s.rows[3] == ["2", ""] and s.rows[5] == ["4.5", "3.0"]
    again = read(p, region=area, header_row=4)
    assert (again.columns, again.rows) == (s.columns, s.rows)
    mod = runtime(tmp_path, monkeypatch)
    assert mod.read_sections_xlsx(p, "Raw", s.sections, s.section_details, area) == (
        s.columns,
        s.rows,
    )


def test_missing_readings_break_the_curve_and_unlocated_references_are_reported(project):
    _m, client, figs, _s = project
    d = figs / "data"
    d.mkdir(exist_ok=True)
    p = book(d, profile())
    before = p.read_bytes()
    result = propose(
        client, table=p.name, sheet="Raw", region=AREA, render="lazy", understand=False
    ).get_json()
    assert result["kind"] == "candidates"
    first = result["items"][0]
    assert (
        first["title_code"] == "line_points"
        and first["values"]["x"] == X
        and first["values"]["y"] == [Y]
    )
    assert first["facts"]["drawn"] == 5
    assert first["unplotted"]["count"] == 5
    res = commit(client, result["session"], first["id"]).get_json()
    # 每个画出的点都核验成功。仍有水样未给深度、数值位置未给定量读数，任务必须如实说部分完成。
    assert (res["task"]["outcome"], res["data_check"]) == ("partial", "verified"), res
    assert p.read_bytes() == before


def test_unplotted_source_rows_and_reasons_match_the_original_table(tmp_path):
    p = book(tmp_path, profile())
    s = read(p, region=AREA)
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
        it = d["items"][0]
        _, item = proposal.get_item("p", d["session"], it["id"])
        skipped = proposal.unplotted_rows(s, item.recipe)
        assert [(r["row"], r["column"], r["reason"]) for r in skipped] == [
            (5, X, "x_not_a_value"),
            (6, X, "x_not_a_value"),
            (8, Y, "not_a_number"),
            (11, Y, "not_a_number"),
            (12, Y, "not_a_number"),
        ]
    finally:
        if d.get("session"):
            proposal.discard("p", d["session"])


def test_isolated_observations_do_not_suggest_a_continuous_response(tmp_path):
    rows = profile()
    rows[9][1] = "ND"
    rows[-1][1] = "ND"
    p = book(tmp_path, rows)
    first = _proposed_items(tmp_path, table=p.name, sheet="Raw", region=AREA)[0]
    assert first["title_code"] == "scatter" and first["facts"]["drawn"] == 3
    assert first["values"]["layers"] == [dict(mark="points", summary="none", role="main")]


def test_named_axes_take_precedence(tmp_path):
    p = book(tmp_path, profile())
    d = _proposed_items(
        tmp_path, table=p.name, sheet="Raw", region=AREA, answers={"x": Y, "y": X, "group": "none"}
    )
    assert (d[0]["values"]["x"], d[0]["values"]["y"]) == (Y, [X])


@pytest.mark.parametrize(
    "i,j,change",
    [
        (3, 0, "Time (s)"),
        (3, 0, "Depth"),
        (2, 0, "Station"),
        (3, 1, "SE"),
        (4, 0, "Blank"),
        (8, 0, "Bottom water"),
        (8, 0, 2),
        (8, 0, -1),
        (8, 0, 5),
        (7, 1, "<1"),
        (7, 1, "not reported"),
        (7, 1, "#REF!"),
        (7, 1, "--"),
    ],
)
def test_ambiguous_controls_censoring_and_unordered_positions_cannot_trigger_it(
    tmp_path, i, j, change
):
    rows = profile()
    rows[i][j] = change
    p = book(tmp_path, rows)
    try:
        s = read(p, region=AREA)
    except adf.DataSourceError:
        return
    assert s.sections != "depth_profile"


def test_a_new_station_or_changed_depth_unit_is_not_the_saved_profile(tmp_path, monkeypatch):
    p = book(tmp_path, profile())
    s = read(p, region=AREA)
    assert s.sections == "depth_profile"
    mod = runtime(tmp_path, monkeypatch)
    for i, j, text in [(0, 0, "Station L"), (1, 1, "480 m"), (3, 0, "Depth (m)"), (7, 1, "<1")]:
        rows = profile()
        rows[i][j] = text
        p = book(tmp_path, rows)
        with pytest.raises(ValueError, match="data_header_invalid"):
            mod.read_sections_xlsx(p, "Raw", s.sections, s.section_details, AREA)


def test_blank_row_after_metadata_does_not_hide_the_reported_header(tmp_path):
    rows = profile()
    rows.insert(4, [])
    path = book(tmp_path, rows)
    s = read(path, region="A1:B15")
    assert (
        s.sections == "depth_profile" and s.header_line == 4 and s.row_numbers == list(range(6, 16))
    )
    assert s.row_numbers[3] == 9 and s.rows[3] == ["2", ""]
    assert not any("410 m" in text or "outflow" in text for text in s.section_details)


def test_numeric_zero_is_observed_and_never_conflated_with_a_reference(tmp_path):
    rows = profile()
    rows[6][0] = 0
    rows[6][1] = 0
    path = book(tmp_path, rows)
    s = read(path, region=AREA)
    assert s.sections == "depth_profile" and s.rows[2] == ["0", "0"] and s.rows[1][0] == ""
