# ruff: noqa: F811 - project 是测试夹具
"""只有汇总量时，读点与原表误差，不能制造个体观测。"""

from __future__ import annotations

import pytest

from tavotto.engine import ai_data_figure as adf, ai_data_layout as layout
from tests.test_ai_data_propose import commit, project, propose  # noqa: F401
from tests.test_ai_data_read_messy import runtime
from tests.test_ai_data_xlsx_layers import book, read


def reported():
    return [
        ["Figure 1A", None, None, "Figure 1B"],
        ["Group", "Statistical results", None, "Group", "Statistical results"],
        ["A (n, mean ± SEM)", "31, -2.25 ± 0.5", None, "A (n, mean ± SD)", "31, 31 ± 1.1 seconds"],
        ["B (n, mean ± SEM)", "42, -1.3 ± 0.12", None, "B (n, mean ± SD)", "42, 21 ± 0.4"],
        ["C (n, mean ± SEM)", "11, 1.42 ± 0.18", None, "C (n, mean ± SD)", "11, 29 ± 2.7"],
        ["ANOVA", "P < 0.05", None, "ANOVA", "P = 0.34"],
    ]


def test_select_report_preserves_n_unit_and_stated_error(project, tmp_path, monkeypatch):
    _m, client, figs, _s = project
    d = figs / "data"
    d.mkdir(exist_ok=True)
    p = book(d, reported())
    blocks = layout.data_blocks(p, "Raw")
    assert [(b["region"], b["title"], b["rows"]) for b in blocks] == [
        ("A1:B5", "Figure 1A", 3),
        ("D1:E5", "Figure 1B", 3),
    ]
    mod = runtime(tmp_path, monkeypatch)
    for b, kind in zip(blocks, ["sem", "sd"]):
        s = read(p, region=b["region"])
        assert s.sections == "reported" and s.header_line == 2
        assert s.rows[0][:2] == ["A (n = 31)", "31"]
        assert s.rows[0][2:] == (["-2.25", "0.5"] if kind == "sem" else ["31", "1.1"])
        assert ("seconds" in s.columns[2]) == (kind == "sd")
        assert (s.columns, s.rows) == mod.read_sections_xlsx(
            p, "Raw", "reported", s.section_details, s.region
        )
        out = propose(
            client, table=p.name, sheet="Raw", region=s.region, render="lazy", understand=False
        ).get_json()
        item = out["items"][0]
        assert item["title_code"] == "points_err" and item["error"] == kind
        assert item["values"]["y"] == [s.columns[2]] and len(s.rows) == 3
    assert commit(client, out["session"], item["id"]).get_json()["data_check"] != "mismatch"


def treatments(q, offset):
    return [
        [None, q, "std", "r", "LCL", "UCL", "Min", "Max"],
        ["A", 2 + offset, 1, 8, 1 + offset, 3 + offset, offset, 4 + offset],
        ["B", 3 + offset, 1.7, 9, 1 + offset, 5 + offset, offset, 7 + offset],
        ["C", 5 + offset, 0.8, 8, 4 + offset, 6 + offset, 4 + offset, 6 + offset],
        [None, q, "groups"],
        ["C", 5 + offset, "a"],
        ["A", 2 + offset, "b"],
        ["B", 3 + offset, "ab"],
    ]


def test_separate_measures_keep_each_sd_and_do_not_recompute_se(project, tmp_path, monkeypatch):
    _m, client, figs, _s = project
    d = figs / "data"
    d.mkdir(exist_ok=True)
    p = book(d, treatments("Height", 0) + treatments("Weight", 20))
    s = read(p)
    assert s.sections == "treatments" and s.section_details == ("Height", "Weight")
    assert s.row_numbers == [2, 3, 4]
    assert s.rows[1][1:5] == ["3", "1.7", "9", "1"] and s.rows[1][8] == "23"
    mod = runtime(tmp_path, monkeypatch)
    assert mod.read_sections_xlsx(p, "Raw", s.sections, s.section_details) == (s.columns, s.rows)
    out = propose(client, table=p.name, render="lazy", understand=False).get_json()
    assert [item["values"]["y"] for item in out["items"]] == [["Height"], ["Weight"]]
    assert all(item["error"] == "sd" for item in out["items"])


def cells(rows, width):
    return [
        ["" if c is None else str(c) for c in row[:width]] + [""] * max(0, width - len(row))
        for row in rows
    ]


@pytest.mark.parametrize(
    "i,j,change",
    [
        (2, 1, "31, 0.5/ ± 1/"),
        (3, 0, "B (n, mean ± SD)"),
        (3, 1, "12, 2 ± 4 kg"),
        (4, 1, "11, 3 ± -1"),
        (4, 1, "0, 1 ± 0.1"),
    ],
)
def test_no_unlabelled_error_or_mixed_units(i, j, change):
    t = cells(reported()[:5], 2)
    nums = list(range(1, 6))
    assert adf.reported_means(t, nums)
    t[i][j] = change
    assert adf.reported_means(t, nums) is None


@pytest.mark.parametrize(
    "i,j,change", [(5, 1, "1"), (2, 2, "-2"), (1, 4, "3"), (9, 3, "3"), (10, 0, "D"), (12, 2, "SD")]
)
def test_inconsistent_reports_do_not_join(i, j, change):
    t = cells(treatments("Length", 0) + treatments("Mass", 11), 8)
    nums = list(range(1, len(t) + 1))
    assert adf.treatment_means(t, nums)
    t[i][j] = change
    assert adf.treatment_means(t, nums) is None
