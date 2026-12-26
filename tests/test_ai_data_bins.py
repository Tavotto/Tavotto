# ruff: noqa: F811 - project 是测试夹具
"""分箱表中每列一个区间，或每行一组带单位的坐标。"""

from __future__ import annotations

import pytest

from tavotto.engine import ai_data_figure as adf
from tests.test_ai_data_propose import commit, project, propose  # noqa: F401
from tests.test_ai_data_read_messy import runtime
from tests.test_ai_data_xlsx_layers import book, read


def counts():
    return [
        ["Note", None, "Number of events"],
        [None, "Time bin", "Day", "Night"],
        [None, "5 ms", 10, 0],
        [None, "15 ms", 12, 7],
        [None, "20 ms", 1, 2],
    ]


def test_nonzero_column_offset_and_time_unit_are_replayed(tmp_path, monkeypatch):
    p = book(tmp_path, counts(), ["C1:D1"])
    s = read(p, region="B1:D5")
    assert s.region == "B1:D5" and s.sections == "bin_counts" and s.header_line == 2
    again = read(p, region=s.region, header_row=s.header_line)
    assert again.columns == s.columns and again.rows == s.rows
    assert s.columns == ["Time bin", "Day", "Night"] and s.col_units == {"Time bin": "ms"}
    assert s.rows == [["5", "10", "0"], ["15", "12", "7"], ["20", "1", "2"]]
    mod = runtime(tmp_path, monkeypatch)
    assert mod.read_sections_xlsx(p, "Raw", s.sections, s.section_details, s.region) == (
        s.columns,
        s.rows,
    )
    with adf.xlsxread.XlsxBook(p) as wb:
        all_rows = wb.read("Raw")
        assert adf.panel_reading(all_rows, wb.row_numbers, wb.merges) is None


def profiles():
    return [
        [None, "Diameter (nm)"],
        [None, "1 - 2", "2 - 4", "4 - 9"],
        ["A before", 10, 25, 8],
        ["A after", 5, 20, 2],
        ["B before", 10, 20, 15],
        ["B after", 1, 5, 3],
        ["A % reduction", 50, 20, 75],
        ["B % reduction", 90, 75, 80],
        [None, "Diameter (nm)"],
        [None, "1.0 - 2", None, "2 - 4", None, "4 - 9"],
        ["A", 50, None, 20, None, 75],
        ["B (incremental %)", 40, None, 55, None, 5],
    ]


def test_unequal_bin_widths_and_percentage_points(project, tmp_path, monkeypatch):
    _m, client, figs, _s = project
    d = figs / "data"
    d.mkdir(exist_ok=True)
    p = book(d, profiles(), ["B1:D1", "B9:G9"])
    s = read(p)
    assert s.sections == "intervals" and s.columns[:2] == ["Bin", "Diameter (nm)"]
    assert s.rows[1] == ["2", "2 - 4", "25", "20", "20", "5", "20", "75", "55"]
    mod = runtime(tmp_path, monkeypatch)
    assert mod.read_sections_xlsx(p, "Raw", s.sections, s.section_details) == (s.columns, s.rows)
    out = propose(client, table=p.name, render="lazy", understand=False).get_json()
    top, reductions, changes = out["items"]
    assert top["title_code"] == "line_points" and top["values"]["x"] == "Bin"
    assert top["values"]["y"] == s.columns[2:6]
    assert reductions["values"]["y"] == s.columns[6:8] and changes["values"]["y"] == s.columns[8:]
    assert commit(client, out["session"], top["id"]).get_json()["data_check"] != "mismatch"


@pytest.mark.parametrize(
    "i,j,change",
    [(1, 2, "1 - 4"), (3, 0, "C after"), (6, 1, 49), (9, 5, "4 - 8"), (10, 2, "5"), (11, 3, 45)],
)
def test_mismatched_bins_series_or_summaries_block_automatic_join(i, j, change):
    t = [["" if c is None else str(c) for c in r] + [""] * (7 - len(r)) for r in profiles()]
    nums = list(range(1, len(t) + 1))
    merges = [(1, 1, 3), (9, 1, 6)]
    assert adf.interval_profiles(t, nums, merges)
    t[i][j] = str(change)
    assert adf.interval_profiles(t, nums, merges) is None


@pytest.mark.parametrize("j,change", [(0, "15 min"), (0, "4 ms"), (1, "2.4"), (2, "-7")])
def test_time_units_order_and_counts_must_be_unambiguous(j, change):
    t = [["" if c is None else str(c) for c in r[1:]] + [""] * (4 - len(r)) for r in counts()]
    nums = list(range(1, len(t) + 1))
    assert adf.bin_counts(t, nums, [(1, 1, 2)])
    t[3][j] = change
    assert adf.bin_counts(t, nums, [(1, 1, 2)]) is None
