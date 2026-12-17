"""XLSX 表头有两三层、夹着整列为空的分隔列（ADR 0246）：只在原来读不成（`data_header_invalid`）时才试，拼出来的列名是 `<组> · <下层>`。

判据的主语：**读出来的那张表**（父进程、拿记下的行号重读、生成的脚本三者必须是同一张）。夹具全是合成的小表（试点的留出集不拿来调）。
"""

from __future__ import annotations

import zipfile

import pytest

from tavotto.engine import ai_data_figure as adf, ai_data_recipe as R, ai_data_template as tpl
from tests.test_ai_data_profile import make_xlsx
from tests.test_ai_data_read_messy import runtime

N = None
DATA3 = [[k, 10 + k, 11 + k, 12 + k, 30 + k, 31 + k, 29 + k] for k in range(1, 7)]


def book(tmp_path, rows, merges=(), name="t.xlsx"):
    """`rows` 写成工作表 Raw；`merges`（`B1:D1` 这种）写进工作表的 `<mergeCells>`。"""
    path = make_xlsx(tmp_path / name, {"Raw": rows})
    if merges:
        with zipfile.ZipFile(path) as z:
            members = {i.filename: z.read(i.filename) for i in z.infolist()}
        xml = members["xl/worksheets/sheet1.xml"].decode()
        cells = "".join(f'<mergeCell ref="{m}"/>' for m in merges)
        xml = xml.replace(
            "</worksheet>", f'<mergeCells count="{len(merges)}">{cells}</mergeCells></worksheet>'
        )
        members["xl/worksheets/sheet1.xml"] = xml.encode()
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            for k, v in members.items():
                z.writestr(k, v)
    return path


def read(path, **kw):
    return adf.inspect_data_source(path, "Raw", v2=True, **kw)


def same_table_three_ways(tmp_path, monkeypatch, path, s):
    """父进程读出来的、拿 `header_line` 重读的、生成的脚本读的：同一张表。"""
    again = read(path, header_row=s.header_line)
    assert (again.columns, again.rows, again.header_layers) == (s.columns, s.rows, s.header_layers)
    entry = adf.TableEntry("t.xlsx", "Raw", True, s)
    expr = tpl._xlsx_reader_expr(entry, "DATA", "SHEET")
    args = eval(expr[len("read_xlsx(DATA, SHEET, ") : -1])  # noqa: S307 - 自己生成的字面量
    header, rows = runtime(tmp_path, monkeypatch).read_xlsx(path, "Raw", *args)
    assert header == s.columns and rows == [list(r) for r in s.rows]


def test_merged_groups_over_replicate_numbers(tmp_path, monkeypatch):
    head = [
        ["Day", "Sham", N, N, "TAC", N, N],
        [N, "1", "2", "3", "1", "2", "3"],
    ]
    path = book(tmp_path, [*head, *DATA3], merges=("B1:D1", "E1:G1"))
    s = read(path)
    assert s.columns == ["Day", "Sham · 1", "Sham · 2", "Sham · 3", "TAC · 1", "TAC · 2", "TAC · 3"]
    assert s.header_layers[0] == 2 and len(s.rows) == len(DATA3) and s.row_numbers[0] == 3
    same_table_three_ways(tmp_path, monkeypatch, path, s)
    # 拼出来的名字按重复测量读：条件名里不带那个点
    x, members = R.replicate_columns(s)
    assert x == "Day" and {label for _c, label in members} == {"Sham", "TAC"}


def test_merged_groups_with_an_empty_lower_layer_are_numbered(tmp_path, monkeypatch):
    """上面一层是量（合并跨过全部数值列）、下一层是组名（各自合并）、再下面直接是数：同一组的几列是几次重复，依次编号。"""
    head = [
        ["Time (h)", "OD600", N, N, N, N, N],
        [N, "Glucose", N, N, "Acetate", N, N],
    ]
    path = book(tmp_path, [["Growth curve"], *head, *DATA3], merges=("B2:G2", "B3:D3", "E3:G3"))
    s = read(path)
    assert s.columns == [
        "Time (h)",
        *(f"OD600 · Glucose · {i}" for i in (1, 2, 3)),
        *(f"OD600 · Acetate · {i}" for i in (1, 2, 3)),
    ]
    same_table_three_ways(tmp_path, monkeypatch, path, s)
    _x, members = R.replicate_columns(s)
    assert {label for _c, label in members} == {"OD600 · Glucose", "OD600 · Acetate"}


def test_groups_without_merge_information_follow_the_left_name(tmp_path, monkeypatch):
    head = [["Protein A", N, "Protein B", N], ["Control", "Treated", "Control", "Treated"]]
    path = book(tmp_path, [*head, *[[k, k + 1, k + 2, k + 3] for k in range(5)]])
    s = read(path)
    assert s.columns == [
        "Protein A · Control",
        "Protein A · Treated",
        "Protein B · Control",
        "Protein B · Treated",
    ]
    same_table_three_ways(tmp_path, monkeypatch, path, s)


def test_mean_and_sd_under_one_name_keep_the_unnamed_column_separate(tmp_path, monkeypatch):
    """最下一层空着的那格（`n`）不属于左边那一组：不接名字。"""
    head = [["stage", "width", N, "height", N, "n"], [N, "mean", "sd", "mean", "sd", N]]
    path = book(
        tmp_path,
        [*head, *[[f"S{k}", k, 0.1, k * 2, 0.2, 5] for k in range(4)]],
        merges=("B1:C1", "D1:E1"),
    )
    s = read(path)
    assert s.columns == ["stage", "width · mean", "width · sd", "height · mean", "height · sd", "n"]
    same_table_three_ways(tmp_path, monkeypatch, path, s)


def test_explicit_merges_bound_the_group_names(tmp_path, monkeypatch):
    """这一层写了合并范围：组名只铺到合并的那几格，右边单独的一列（`n`）不接上去（Codex #3075）。"""
    head = [["stage", "width", N, "height", N, N], [N, "mean", "sd", "mean", "sd", "n"]]
    path = book(
        tmp_path,
        [*head, *[[f"S{k}", k, 0.1, k * 2, 0.2, 5] for k in range(4)]],
        merges=("B1:C1", "D1:E1"),
    )
    s = read(path)
    assert s.columns == ["stage", "width · mean", "width · sd", "height · mean", "height · sd", "n"]
    same_table_three_ways(tmp_path, monkeypatch, path, s)


def test_an_all_empty_separator_column_is_dropped(tmp_path, monkeypatch):
    rows = [["dose", "WT", N, "KO"], *[[k, k * 1.5, N, k * 2.5] for k in range(1, 6)]]
    path = book(tmp_path, rows)
    s = read(path)
    assert s.columns == ["dose", "WT", "KO"] and s.header_layers == (1, ("dose", "WT", "KO"), (2,))
    same_table_three_ways(tmp_path, monkeypatch, path, s)


def test_single_columns_of_different_length_are_groups_with_different_n(tmp_path, monkeypatch):
    """只有一列的段长短不一 = 各组样本数不同，照读（不是并排的几张表）。"""
    rows = [["WT", N, "KO"], *[[k * 1.5, N, k * 2.5] for k in range(1, 6)], [7.5, N, N]]
    path = book(tmp_path, rows)
    s = read(path)
    assert s.columns == ["WT", "KO"] and len(s.rows) == 6
    same_table_three_ways(tmp_path, monkeypatch, path, s)


def test_titles_and_a_leading_empty_column_read_like_the_recorded_row(tmp_path, monkeypatch):
    """标题行 + 整列为空的第一列：读法与拿记下的表头行重读完全一样（照原来的读法，第一列叫 `col1`）。"""
    rows = [
        ["Figure 4B"],
        ["Polysome profile"],
        [N, "Fraction", "WT", "Mut"],
        *[[N, k, k * 0.3, k * 0.2] for k in range(1, 8)],
    ]
    path = book(tmp_path, rows)
    s = read(path)
    assert s.header_line == 3 and s.columns[1:] == ["Fraction", "WT", "Mut"]
    again = read(path, header_row=s.header_line)
    assert (again.columns, again.rows) == (s.columns, s.rows)


@pytest.mark.parametrize(
    "rows",
    [
        # 表头空着、下面有数据：不替用户起名字
        [["dose", "WT", N, "KO"], *[[k, k * 1.5, k, k * 2.5] for k in range(1, 6)]],
        # 去掉分隔列后不相邻的重名（`mean | sd |（空）| mean | sd`）：不猜是谁的
        [["mean", "sd", N, "mean", "sd"], *[[k, 0.1, N, k, 0.2] for k in range(1, 6)]],
        # 只有一层组名、下面直接是数（每行是一组、重复横排）：本期不做
        [[N, "Sham", N, N, "TAC", N, N], *[[f"g{k}", 1, 2, 3, 4, 5, 6] for k in range(3)]],
        # 并排的两张表（各有横轴、长短不同）：删掉分隔列会把它们拼成一张，不读
        [
            ["A", "time", "y", N, "B", "dose", "z"],
            *[[N, k, k, N, N, k, k] for k in range(3)],
            *[[N, k, k] for k in range(3, 8)],
        ],
        # 四层：不猜
        [
            ["x", N, "y", N],
            ["p", N, "q", N],
            ["r", N, "s", N],
            ["u", "v", "u", "v"],
            *[[k, k, k, k] for k in range(5)],
        ],
    ],
    ids=[
        "blank-name-over-data",
        "non-adjacent-duplicates",
        "one-group-layer",
        "side-by-side",
        "four-layers",
    ],
)
def test_anything_else_is_still_reported_as_an_invalid_header(tmp_path, rows):
    merges = ("B1:D1", "E1:G1") if rows[0][:2] == [N, "Sham"] else ()
    with pytest.raises(adf.DataSourceError) as e:
        read(book(tmp_path, rows, merges=merges))
    assert e.value.code == "data_header_invalid"


def test_tables_that_already_read_are_untouched(tmp_path):
    """读得成的表（含两行都是名字的：第二行照旧是一行数据）不走这条路，脚本里读表那一句逐字不变。"""
    path = book(
        tmp_path, [["Gene", "Value"], ["symbol", "a.u. x"], *[[f"G{k}", k] for k in range(5)]]
    )
    s = read(path)
    assert s.header_layers is None and s.columns == ["Gene", "Value"] and len(s.rows) == 6
    assert (
        tpl._xlsx_reader_expr(adf.TableEntry("t.xlsx", "Raw", True, s), "DATA", "SHEET")
        == "read_xlsx(DATA, SHEET)"
    )
