# ruff: noqa: F811 - project 是测试夹具
"""宽问卷只在能完整解释分类和分母时统计记录。原表、预览和脚本各有明确的边界。"""

from __future__ import annotations

import json

import pytest

from tavotto.engine import (
    ai_data_figure as adf,
    ai_data_overview as overview,
    ai_data_prepare_reading as rd,
    xlsxread,
)
from tests.test_ai_data_propose import commit, project, propose  # noqa: F401
from tests.test_ai_data_xlsx_layers import book, read


def pad(rows, n=64):
    return [[*(f"Q{i}" for i in range(n)), *rows[0]], *[[1] * n + r for r in rows[1:]]]


def survey():
    return [
        ["Participant type", "Income_cat", "Attitude_Cat"],
        *[
            [group, f"Range{i % 3}", "Support option" if i < k else "Do not support option"]
            for group, n, k in (("Staff", 5, 2), ("Others", 8, 6))
            for i in range(n)
        ],
    ]


def codes():
    return [
        ["Pain severity", "Cough_severity", "FatigueSeverity"],
        *[[i % 3 + 1, i % 3 + 1 if i < 9 else 1, 3 - i % 3] for i in range(12)],
    ]


@pytest.mark.parametrize("source", [codes, survey])
def test_percentage_is_per_column_or_group_and_verified(project, source):
    _m, client, figs, _s = project
    data = figs / "data"
    data.mkdir(exist_ok=True)
    p = book(data, pad(source()))
    original = p.read_bytes()
    s = read(p)
    assert s.source_shape == (len(source()) - 1, 67)
    assert all(sum(map(float, r[1:])) == pytest.approx(100) for r in s.rows)
    if source is codes:
        assert s.columns == ["Severity", "Code 1 (%)", "Code 2 (%)", "Code 3 (%)"]
        assert s.rows[1] == ["Cough\n(12 records)", "50.0", "25.0", "25.0"]
    else:
        assert s.columns[0] == "Participant type"
        assert s.rows == [
            ["Staff\n(5 records)", "40.0", "60.0"],
            ["Others\n(8 records)", "75.0", "25.0"],
        ]
    ov = overview.overview(data, p.name, sheet="Raw")
    assert ov["frequency"] == {"rows": len(source()) - 1, "columns": 67}
    assert ov["rows"] == len(s.rows)
    profile = adf.profile_folder(data)
    summary = profile.tables[0].summary
    assert summary.frequency == s.frequency and summary.source_shape == s.source_shape
    assert summary.rows == [] and summary.columns == s.columns
    assert "Staff" not in json.dumps(profile.to_dict()) and "Support option" not in json.dumps(
        profile.to_dict()
    )
    # finish(reading) 承诺逐行写出原表，不能把百分比冒充原始记录。
    with pytest.raises(rd.ReadingError, match="data_too_wide"):
        rd.build(str(p), {"sheet": "Raw"}, "reader")
    out = propose(client, table=p.name, render="lazy", understand=False).get_json()
    top = out["items"][0]
    assert top["title_code"] == "stacked_bar"
    assert top["values"]["y"] == s.columns[1:]
    assert commit(client, out["session"], top["id"]).get_json()["data_check"] == "verified"
    (script,) = (data / "tavotto_figures").glob("*_figure*.py")
    code = script.read_text("utf-8")
    assert "tp.frequency_table(" in code and "Support option" not in code
    assert original == p.read_bytes()


@pytest.mark.parametrize(
    "source,i,j,value",
    [
        (codes, 0, 0, ""),
        (codes, 0, 1, "Pain severity"),
        (codes, 9, 0, "NaN"),
        (codes, 4, 2, 99),
        (codes, 7, 1, None),
        (survey, 5, 0, None),
        (survey, 4, 2, "undecided"),
        (survey, 2, 2, None),
        (survey, 0, 0, "Household"),
        (survey, 0, 1, "Weight"),
    ],
)
def test_do_not_guess_a_denominator_or_classification(tmp_path, source, i, j, value):
    rows = source()
    rows[i][j] = value
    with pytest.raises(adf.DataSourceError, match="data_too_wide"):
        read(book(tmp_path, pad(rows)))


def test_two_plausible_questions_do_not_get_a_default(tmp_path):
    raw = survey()
    rows = [
        [*raw[0], "Policy_Category"],
        *[[*r, "yes" if j % 2 else "no"] for j, r in enumerate(raw[1:])],
    ]
    with pytest.raises(adf.DataSourceError, match="data_too_wide"):
        read(book(tmp_path, pad(rows)))


def test_no_general_relaxation_and_no_silent_reduction_of_a_readable_table(tmp_path):
    p = book(tmp_path, pad(survey()))
    with xlsxread.XlsxBook(p) as wb:
        with pytest.raises(xlsxread.XlsxError, match="data_too_wide"):
            wb.read()
    with pytest.raises(adf.DataSourceError, match="data_too_wide"):
        adf.inspect_data_source(p)
    with pytest.raises(adf.DataSourceError, match="data_too_wide"):
        read(p, header_row=1)
    with pytest.raises(adf.DataSourceError, match="data_too_wide"):
        read(book(tmp_path, pad(codes(), xlsxread.WIDE_COLUMNS)))
    raw = read(book(tmp_path, survey()))
    assert not raw.frequency and raw.rows == survey()[1:]


def register(n=10):
    return [
        ["State code", "State", "District code", "District", "Major class", "Subclass"],
        *[[10, "North", 101, "East", "Class A", "a"] for _ in range(n)],
        [20, "South", 201, "West", "Class B", "b"],
        [20, "South", 201, "West", "Class C", "c"],
    ]


def test_coded_register_counts_records_and_allows_reading_the_original(tmp_path):
    table = register()
    p = book(tmp_path, table)
    s = read(p)
    assert s.frequency == ("counts", "Major class")
    assert s.rows == [["Class A", "10"], ["Class B", "1"], ["Class C", "1"]]
    assert s.source_region == "A1:F13"
    ov = overview.overview(tmp_path, p.name, sheet="Raw")
    assert ov["frequency"] == {"rows": 12, "columns": 6, "region": "A1:F13"}
    raw = read(p, region=ov["frequency"]["region"])
    assert raw.columns == table[0] and len(raw.rows) == 12 and not raw.frequency
    script = rd.build(str(p), {"sheet": "Raw"}, "reader")
    assert script.rows == 12 and script.columns == tuple(table[0])
    assert "frequency_table" not in script.script


def test_large_count_ratio_keeps_log_points_and_labels_exact_bar_values(project):
    _m, client, figs, _s = project
    data = figs / "data"
    data.mkdir(exist_ok=True)
    p = book(data, register(1001))
    out = propose(client, table=p.name, render="lazy", understand=False).get_json()
    top = out["items"][0]
    assert top["title_code"] == "ranking_bar" and top["values"]["y"] == ["Records"]
    assert any(
        i["title_code"] == "ranking_points" and i["values"]["scale"] == "log_y"
        for i in out["items"]
    )
    assert commit(client, out["session"], top["id"]).get_json()["data_check"] == "verified"
    (script,) = (data / "tavotto_figures").glob("*_figure*.py")
    assert "zip(cats, heights)" in script.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "i,j,new",
    [
        (0, 1, "Name"),
        (0, 4, "Notes"),
        (0, 5, "Top category"),
        (1, 4, None),
        (1, 5, 7),
        (1, 0, None),
        (5, 4, "NA"),
    ],
)
def test_codes_do_not_hide_a_measurement_or_an_unclear_category(tmp_path, i, j, new):
    rows = register()
    rows[i][j] = new
    assert not read(book(tmp_path, rows)).frequency
