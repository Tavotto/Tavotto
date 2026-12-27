# ruff: noqa: F811 - project 是测试夹具
"""带明确轴标题的坐标矩阵。每格一个点，重复、缺口、单位歧义都不偷偷补齐。"""

from __future__ import annotations

import pytest

from tavotto.engine import (
    ai_data_figure as adf,
    ai_data_prepare_reading as rd,
    ai_data_template as tpl,
    xlsxread,
)
from tests.test_ai_data_propose import commit, project, propose  # noqa: F401
from tests.test_ai_data_read_messy import runtime
from tests.test_ai_data_xlsx_layers import book, read


def grid(nx=260, ny=6):
    return [
        ["Positions in μm", None, "Intensity QE %"],
        [None, None, "X Axis →"],
        [None, None, *[j / 4 for j in range(nx)]],
        *[
            ["Y Axis" if i == 0 else "", ny - i, *[(1000 * i + j - 2) / 10 for j in range(nx)]]
            for i in range(ny)
        ],
    ]


def test_each_grid_value_keeps_its_coordinates_and_script_reloads_the_file(tmp_path, monkeypatch):
    path = book(tmp_path, grid())
    s = read(path)
    assert s.spatial_grid and s.columns == ["X (μm)", "Y (μm)", "QE (%)"]
    assert len(s.rows) == 1560
    expected = [[j / 4, 6 - i, (1000 * i + j - 2) / 10] for i in range(6) for j in range(260)]
    assert [[float(v) for v in row] for row in s.rows] == expected
    profile = adf.profile_folder(tmp_path)
    assert profile.tables[0].summary.spatial_grid and not profile.tables[0].summary.rows
    assert (
        tpl._xlsx_reader_expr(profile.tables[0], "DATA", "SHEET")
        == "read_spatial_xlsx(DATA, SHEET)"
    )
    mod = runtime(tmp_path, monkeypatch)
    assert mod.read_spatial_xlsx(path, "Raw") == (s.columns, s.rows)
    table = grid()
    table[5][4] = 87
    book(tmp_path, table)
    header, rows = mod.read_spatial_xlsx(path, "Raw")
    assert header == s.columns and float(rows[2 * 260 + 2][2]) == 87
    table[5][4] = None
    book(tmp_path, table)
    with pytest.raises(ValueError, match="data_too_wide"):
        mod.read_spatial_xlsx(path, "Raw")


def test_grid_is_a_field_map_with_all_measurements(project):
    _m, client, figs, _s = project
    data = figs / "data"
    data.mkdir(exist_ok=True)
    p = book(data, grid(67, 11))
    original = p.read_bytes()
    result = propose(client, table=p.name, render="lazy", understand=False).get_json()
    top = result["items"][0]
    assert top["title_code"] == "field_map"
    assert top["values"]["x"] == "X (μm)" and top["values"]["y"] == ["Y (μm)"]
    assert top["values"]["color"] == "QE (%)"
    assert top["facts"]["drawn"] == 737
    assert commit(client, result["session"], top["id"]).get_json()["data_check"] == "verified"
    assert p.read_bytes() == original


@pytest.mark.parametrize(
    "i,j,value",
    [
        (1, 2, "Some values"),
        (3, 0, "Time"),
        (5, 0, "Total"),
        (5, 4, None),
        (5, 4, "not measured"),
        (5, 4, "1e500"),
        (5, 4, "1%"),
        (2, 5, 0.5),
        (2, 5, 0.50000000001),
        (4, 1, 6),
        (2, 11, 0.1),
        (0, 1, 45),
        (1, 4, "extra"),
    ],
)
def test_reject_incomplete_tables_and_ambiguous_coordinates(i, j, value):
    raw = grid()
    width = len(raw[2])
    raw = [
        [str(v) if v is not None else "" for v in row] + [""] * (width - len(row)) for row in raw
    ]
    raw[i][j] = "" if value is None else str(value)
    with pytest.raises(xlsxread.XlsxError, match="data_too_wide"):
        xlsxread._spatial_table(raw)


def test_no_new_general_width_or_memory_allowance(tmp_path, monkeypatch):
    p = book(tmp_path, grid())
    for limit in (xlsxread.MAX_COLUMNS, xlsxread.WIDE_COLUMNS):
        with (
            xlsxread.XlsxBook(p, limit) as wb,
            pytest.raises(xlsxread.XlsxError, match="data_too_wide"),
        ):
            wb.read()
    with pytest.raises(adf.DataSourceError, match="data_too_wide"):
        adf.inspect_data_source(p)
    with pytest.raises(adf.DataSourceError, match="data_too_wide"):
        read(p, header_row=3)
    with pytest.raises(rd.ReadingError, match="data_too_wide"):
        rd.build(str(p), {"sheet": "Raw"}, "reader")
    monkeypatch.setattr(xlsxread, "MAX_CELLS", 9 * 262 * 4 - 1)
    with pytest.raises(adf.DataSourceError, match="data_xlsx_too_large"):
        read(p)


def test_far_column_and_missing_measurement_are_refused(tmp_path):
    for table in [grid(2047, 4), grid()]:
        table[4][5] = None
        with pytest.raises(adf.DataSourceError, match="data_too_wide"):
            read(book(tmp_path, table))
