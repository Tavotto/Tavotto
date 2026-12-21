"""每行一组、矩阵（ADR 0247 P2）：表头只有一层横向合并的组名、第一列是行名、下面直接是数。

判据的主语：

* **读表**：合并铺开的几列按 `组名 · 1`、`组名 · 2`… 编号（父进程、拿记下的行号重读、生成的脚本三者是同一张表）；表头里写出来的重名不在这里编号；
* **每行一组**：行名是分组、横排的数是这一组的几次重复，第一张是组间比较（点 + 均值），画的数就是表里那几格；
* **矩阵**：行数多于 `ROW_GROUPS_MAX`、列是编号的几组重复时热图排第一（维护者 2026-12-21 Desk c-36d7fbfabc）；没有编号证据的名字 × 数值表照旧只把热图当备选；
  空格子留白，热图照样给。夹具全是合成的小表。
"""

from __future__ import annotations

from tavotto.engine import ai_data_figure as adf, ai_data_recipe as R
from tests.test_ai_data_xlsx_layers import N, book, read, same_table_three_ways


def sham_tac(rows=(("WT", 6, 6), ("Trpm4 cKO", 6, 7))):
    """`(空) | Sham（B1:G1）| (空) | TAC（I1:O1）`，每行一个基因型；H 列是整列为空的分隔列。"""
    head = [N, "Sham", N, N, N, N, N, N, "TAC", N, N, N, N, N, N]
    body = []
    for k, (name, a, b) in enumerate(rows):
        sham = [100.0 + k + j for j in range(a)] + [N] * (6 - a)
        tac = [160.0 + k + j for j in range(b)] + [N] * (7 - b)
        body.append([name, *sham, N, *tac])
    return [head, *body], ["B1:G1", "I1:O1"]


def candidates(tmp_path, path, s, **picks):
    profile = adf.profile_folder(path.parent)
    res = R.default_candidates(
        profile, table=path.name, sheet="Raw", confirmed=R.Confirmed(), values=s, picks=picks
    )
    assert isinstance(res, R.Candidates), res
    return res


# =========================================================================== 读表
def test_one_merged_group_layer_is_numbered_and_the_three_reads_agree(tmp_path, monkeypatch):
    rows, merges = sham_tac()
    path = book(tmp_path, rows, merges=merges)
    s = read(path)
    assert s.columns == [
        "col1",
        *(f"Sham · {k}" for k in range(1, 7)),
        *(f"TAC · {k}" for k in range(1, 8)),
    ]
    assert [r[0] for r in s.rows] == ["WT", "Trpm4 cKO"]
    same_table_three_ways(tmp_path, monkeypatch, path, s)


def test_one_merged_name_over_every_column(tmp_path):
    rows = [[N, "Relative activity (%)", N, N]] + [
        [f"c{k}", 98.0 + k, 101.5, 99.0 - k] for k in range(7)
    ]
    s = read(book(tmp_path, rows, merges=["B1:D1"]))
    assert s.columns == ["col1", *(f"Relative activity (%) · {k}" for k in (1, 2, 3))]


def test_without_a_merge_a_single_header_row_reads_as_before(tmp_path):
    rows = [[N, "Relative activity (%)", N, N]] + [
        [f"c{k}", 98.0 + k, 101.5, 99.0 - k] for k in range(7)
    ]
    try:
        s = read(book(tmp_path, rows))
    except adf.DataSourceError as exc:
        assert exc.code == "data_header_invalid"
    else:
        assert not any(" · " in c for c in s.columns), s.columns


# =========================================================================== 每行一组
def test_rows_are_groups_and_the_columns_are_their_replicates(tmp_path):
    rows, merges = sham_tac()
    path = book(tmp_path, rows, merges=merges)
    s = read(path)
    found = R.row_groups_columns(s)
    assert found is not None and found[0] == "col1"
    assert [lab for _c, lab in found[1]] == ["Sham"] * 6 + ["TAC"] * 7
    res = candidates(tmp_path, path, s)
    top = res.items[0]
    assert top.code == "points_mean"
    rec = top.recipe
    assert rec.stack_x == "col1" and rec.stack == tuple(c for c, _l in found[1])
    assert "col1" in (rec.x, rec.group) and R.STACK_CAT in (rec.x, rec.group)
    # 画的就是表里那几格：长表的值与原表逐格对应（空格子不产生值）
    long = R.with_cells_applied(s, rec)
    got = sorted((r[0], float(r[1]), r[2]) for r in long.rows if r[1])
    want = sorted(
        (row[0], float(row[i + 1]), lab)
        for row in s.rows
        for i, (_c, lab) in enumerate(found[1])
        if row[i + 1]
    )
    assert got == want


def test_a_row_with_fewer_than_two_numbers_is_not_a_group(tmp_path):
    rows, merges = sham_tac(rows=(("WT", 1, 0), ("KO", 6, 7)))
    s = read(book(tmp_path, rows, merges=merges))
    assert R.row_groups_columns(s) is None


def test_named_roles_keep_the_old_rules(tmp_path):
    rows, merges = sham_tac()
    s = read(book(tmp_path, rows, merges=merges))
    assert R.row_groups_default(s, None, {"y": "Sham · 1"}) is None
    assert R.row_groups_default(s, None, {}) is not None


def test_a_hint_naming_two_columns_keeps_the_old_rules(tmp_path):
    rows, merges = sham_tac()
    s = read(book(tmp_path, rows, merges=merges))
    assert R.row_groups_default(s, "Sham · 1 vs TAC · 1", {}) is None
    assert R.row_groups_default(s, "随便画一下", {}) is not None


def test_different_units_in_the_group_names_are_not_one_quantity(tmp_path):
    head = [N, "mass_mg", N, "length_mm", N]
    rows = [head, ["WT", 1.0, 1.2, 10.0, 11.0], ["KO", 2.0, 2.2, 20.0, 21.0]]
    s = read(book(tmp_path, rows, merges=["B1:C1", "D1:E1"]))
    assert R.row_groups_columns(s) is None


# =========================================================================== 矩阵
def genes(n_rows, *, numbered=True, hole=False):
    head = (
        [N, "PBMC", N, N, "HL-60", N, N]
        if numbered
        else ["gene", "PBMC", "HL60", "KG1", "MV411", "THP1", "U937"]
    )
    body = [[f"G{k}", *(0.1 * k + 0.01 * j for j in range(6))] for k in range(n_rows)]
    if hole:
        body[2][3] = N
    return [head, *body], (["B1:D1", "E1:G1"] if numbered else [])


def test_numbered_matrix_with_many_rows_puts_the_heatmap_first_and_leaves_holes_blank(tmp_path):
    rows, merges = genes(12, hole=True)
    path = book(tmp_path, rows, merges=merges)
    s = read(path)
    assert R.row_groups_columns(s) is None  # 12 行当不了分组
    res = candidates(tmp_path, path, s, y="unsure", x="unsure")
    assert res.items[0].code == "heatmap"


def test_without_numbered_replicates_the_heatmap_stays_an_alternative(tmp_path):
    rows, merges = genes(12, numbered=False)
    path = book(tmp_path, rows, merges=merges)
    s = read(path)
    codes = [c.code for c in candidates(tmp_path, path, s, y="unsure", x="unsure").items]
    assert "heatmap" in codes and codes[0] != "heatmap"


def test_a_table_that_is_both_gets_the_groups_first_and_the_heatmap_too(tmp_path):
    rows, merges = genes(7)
    path = book(tmp_path, rows, merges=merges)
    s = read(path)
    assert R.row_groups_columns(s) is not None and R.heatmap_columns(s) is not None
    codes = [c.code for c in candidates(tmp_path, path, s).items]
    assert codes[0] == "points_mean" and "heatmap" in codes


def test_an_empty_matrix_row_gets_no_heatmap(tmp_path):
    rows, merges = genes(12)
    rows[3] = [rows[3][0], *([N] * 6)]
    s = read(book(tmp_path, rows, merges=merges))
    assert R.heatmap_columns(s) is None
