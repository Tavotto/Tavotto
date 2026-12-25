"""工作表自动读不出时由用户框选（ADR 0247 修订 2026-12-25）：概览带整张表原样的格子，框选的一块按已有的 `region` 读。"""

from __future__ import annotations

import pytest

from tavotto.engine import ai_data_figure as adf, ai_data_overview as ov

openpyxl = pytest.importorskip("openpyxl")

ROWS = [
    ["实验记录 2026-11"],
    ["温度 37 ℃", "培养 72 h", None, None, "操作：第 3 批"],
    [],
    [None, "时间 (h)", "对照", "低剂量", "高剂量", None, "备注"],
    [None, 0, 0.11, 0.12, 0.11, None, "接种"],
    [None, 12, 0.24, 0.21, 0.17],
    [None, 24, 0.52, 0.43, 0.28, None, "换液"],
    [None, 36, 0.91, 0.6840000000000001, 0.39],
    [],
    ["合计", None, 1.78, 1.44, 0.95],
    ["说明：OD600，三孔平均"],
]


def book(tmp_path, rows, name="a.xlsx"):
    wb = openpyxl.Workbook()
    for r in rows:
        wb.active.append(r)
    wb.save(tmp_path / name)
    return name


def test_a_sheet_with_no_readable_header_comes_with_its_cells(tmp_path):
    out = ov.overview(tmp_path, book(tmp_path, ROWS))
    assert (out["status"], out["code"]) == ("unreadable", "data_header_invalid")
    assert "blocks" not in out
    assert [g["line"] for g in out["grid"]] == [1, 2, 4, 5, 6, 7, 8, 10, 11], (
        "行号照工作表，空行不给"
    )
    assert out["grid"][2]["cells"] == ["", "时间 (h)", "对照", "低剂量", "高剂量", "", "备注"]
    assert out["grid"][0]["cells"] == ["实验记录 2026-11"], "行尾的空格子不给"
    assert out["grid"][6]["cells"][3] == "0.684", "与 Excel 显示的一样"


def test_the_selected_box_is_read_as_a_table(tmp_path):
    out = ov.overview(tmp_path, book(tmp_path, ROWS), region="B4:E8")
    assert (out["status"], out["rows"], out["columns"]) == ("ok", 4, 4)
    assert [f["name"] for f in out["fields"]] == ["时间 (h)", "对照", "低剂量", "高剂量"]
    assert "grid" not in out


@pytest.mark.parametrize("region", ["B5:E8", "A9:G9"])
def test_a_box_without_column_names_can_be_selected_again(tmp_path, region):
    out = ov.overview(tmp_path, book(tmp_path, ROWS), region=region)
    assert out["status"] == "unreadable"
    assert len(out["grid"]) == 9


@pytest.mark.parametrize(
    "rows",
    [
        [["x", "y"], [1, 2], [2, 3], [3, 5]],  # 读得成
        [["说明"], ["这里没有数字", "也没有表"], ["完"]],  # 一个数都没有
        [],
    ],
    ids=["readable", "no-numbers", "empty"],
)
def test_no_cells_when_there_is_nothing_to_select(tmp_path, rows):
    assert "grid" not in ov.overview(tmp_path, book(tmp_path, rows))


def test_control_characters_and_long_text_are_cleaned(tmp_path):
    rows = [["第一行\n第二行", "字" * 500], *ROWS]
    cells = ov.sheet_grid(tmp_path / book(tmp_path, rows), None)[0]["cells"]
    assert cells[0] == "第一行 第二行"
    assert len(cells[1]) == ov.CELL_CHARS


def test_an_unknown_sheet_is_still_an_error(tmp_path):
    with pytest.raises(adf.DataSourceError):
        ov.overview(tmp_path, book(tmp_path, ROWS), sheet="没有这张")
