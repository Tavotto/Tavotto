# ruff: noqa: F811 - `project` 是从 test_ai_data_propose 导入的 fixture，用例参数同名
"""组名只写在每组第一行、下面空着（合并单元格也是这样）：读表时补到本组各行（ADR 0247 修订 2026-12-24 第三版）。

补错组名 = 数据归错组，比不补更糟，所以每一条证据都带一个反例；不补的表读法与脚本一字不变。"""

from __future__ import annotations

import sys
import types

import pytest

from tavotto.engine import (
    ai_data_figure as adf,
    ai_data_layout as layout,
    ai_data_merge as merge_tables_mod,
    ai_data_template as tpl,
)
from tests.test_ai_data_propose import commit, project, propose  # noqa: F401

openpyxl = pytest.importorskip("openpyxl")


def once(rows):
    """把每组第 2 行起的组名抹掉。"""
    out, last = [], None
    for r in rows:
        out.append(["" if r[0] == last else r[0], *r[1:]])
        last = r[0]
    return out


TIME = [
    [g, i, round(i * k + 0.3 * (i % 2), 2)]
    for g, k in (("WT", 1), ("KO", 2), ("Het", 1.4))
    for i in range(6)
]
HEAD = ["Group", "Time", "OD"]


def put(folder, rows, kind="xlsx", merge=False):
    folder.mkdir(exist_ok=True)
    p = folder / f"t.{kind}"
    if kind == "csv":
        p.write_text("\n".join(",".join(map(str, r)) for r in rows) + "\n", encoding="utf-8")
        return p
    wb = openpyxl.Workbook()
    for r in rows:
        wb.active.append([None if c == "" else c for c in r])
    if merge:
        for a in range(2, 20, 6):
            wb.active.merge_cells(f"A{a}:A{a + 5}")
    wb.save(p)
    return p


def read(p, **k):
    return adf.inspect_data_source(p, None, v2=True, **k)


@pytest.mark.parametrize("kind, merge", [("xlsx", False), ("xlsx", True), ("csv", False)])
@pytest.mark.parametrize("head", [HEAD, ["", "Time", "OD"]])
def test_the_table_reads_like_one_with_every_group_written(tmp_path, kind, merge, head):
    s = read(put(tmp_path / "a", [head, *once(TIME)], kind, merge))
    full = read(put(tmp_path / "b", [head, *TIME], kind))
    assert s.fill_down == (0,) and full.fill_down == ()
    assert (s.columns, s.rows) == (full.columns, full.rows)
    assert s.groups == full.groups and s.per_column == full.per_column


def test_two_leading_columns_without_names(tmp_path):
    """`（空） | （空） | left | right`：以前整张读不成。"""
    rows = [[g, f"sub{i}", i * 0.5, i * 0.7] for g in ("vocal", "manual") for i in range(5)]
    for kind in ("xlsx", "csv"):
        s = read(put(tmp_path / kind, [["", "", "left", "right"], *once(rows)], kind))
        assert s.columns == ["col1", "col2", "left", "right"]
        assert [r[0] for r in s.rows] == ["vocal"] * 5 + ["manual"] * 5
        again = read(tmp_path / kind / f"t.{kind}", header_row=s.header_line)
        assert (again.columns, again.rows) == (s.columns, s.rows)


def test_two_columns_only_may_repeat_values(tmp_path):
    rows = [[g, v] for g in ("WT", "KO") for v in (3, 3, 4, 5)]
    s = read(put(tmp_path, [["Group", "Count"], *once(rows)]))
    assert s.fill_down == (0,) and [r[0] for r in s.rows] == ["WT"] * 4 + ["KO"] * 4


@pytest.mark.parametrize(
    "rows",
    [
        [["", 0, 1.1], *once(TIME)],  # 第一行没有组名：不知道属于谁
        once(TIME)[:6],  # 只有一组
        [*once(TIME)[:12], ["Het", 0, 1.0]],  # 有一组只有一行：更像备注
        [*once(TIME)[:12], *once(TIME)[:6]],  # 组名又出现一次
        [[1 if r[0] == "WT" else 2 if r[0] else "", *r[1:]] for r in once(TIME)[:12]],  # 是数
        [[r[0], r[1] // 2, r[2]] for r in once(TIME)],  # 第二列在组里重复
        [[r[0], "" if i == 3 else r[1], r[2]] for i, r in enumerate(once(TIME))],  # 第二列有空
        [*once(TIME)[:6], ["", "Mean", 3.1], ["", "SD", 0.4], *once(TIME)[6:]],  # 组里有统计行
        [[f"g{i // 2}" if i % 2 == 0 else "", i % 2, i] for i in range(26)],  # 13 组
    ],
    ids=[
        "no-first",
        "one-group",
        "single-row",
        "repeated",
        "numbers",
        "dup-x",
        "blank-x",
        "stats",
        "many",
    ],
)
def test_without_the_evidence_nothing_is_filled(tmp_path, rows):
    s = read(put(tmp_path, [HEAD, *rows]))
    assert s.fill_down == ()
    assert [r[0] for r in s.rows] == [str(r[0]) for r in rows]


def test_the_old_reader_does_not_fill(tmp_path):
    p = put(tmp_path, [HEAD, *once(TIME)], "csv")
    assert [r[0] for r in adf.inspect_data_source(p).rows][:2] == ["WT", ""]


def test_the_agents_reading_line_is_the_same_table(tmp_path):
    p = put(tmp_path, [HEAD, *once(TIME)])
    line = layout._call(read(p), p, "rt")
    assert line.startswith("header, rows = rt.fill_groups(rt.read_xlsx(")
    p = put(tmp_path, [HEAD, *once(TIME)], "csv")
    assert "rt.fill_groups(rt." in layout._call(read(p), p, "rt")


@pytest.mark.parametrize("kind", ["xlsx", "csv"])
def test_each_group_gets_its_own_line_and_the_script_agrees(project, kind):
    """改前三组混成一条均值线。提交会真跑脚本并核对画出的数。"""
    _m, client, figs, _s = project
    put(figs / "data", [HEAD, *once(TIME)], kind)
    out = propose(
        client,
        table=f"t.{kind}",
        **({"sheet": "Sheet"} if kind == "xlsx" else {}),
        render="lazy",
        understand=False,
    ).get_json()
    first = out["items"][0]["values"]
    assert (first["x"], first["y"], first["group"]) == ("Time", ["OD"], "Group")
    done = commit(client, out["session"], out["items"][0]["id"])
    assert done.status_code == 200 and done.get_json()["data_check"] == "verified", done.get_json()
    (script,) = (figs / "data" / "tavotto_figures").glob("*_figure*.py")
    assert "fill_groups(" in script.read_text(encoding="utf-8")


def test_merging_does_not_decide_to_fill_again(tmp_path):
    """两份各只有一组（单份证据不够、不补），拼起来却像证据齐全：脚本按各份的读法读、不会补，摘要也不许补。"""
    sources, values = [], []
    for name, g in (("a", "s1"), ("b", "s2")):
        folder = tmp_path / name
        p = put(
            folder, [["Subject", "Time", "OD"], *once([[g, i, i * 1.5] for i in range(5)])], "csv"
        )
        v = read(p)
        assert v.fill_down == ()
        sources.append(merge_tables_mod.Source(p.name, p.name, None, name, v.sha256, v.size, 1))
        values.append(v)
    entry, merged = merge_tables_mod.build(sources, values, "")
    assert entry.summary.fill_down == merged.fill_down == ()
    assert [r[0] for r in merged.rows] == [r[0] for v in values for r in v.rows]


def script_rows(p, s):
    """按生成脚本里读表那一句（含 `fill_groups`）读一遍。"""
    m = types.ModuleType("_groups_once_rt")
    sys.modules[m.__name__] = m
    try:
        exec(tpl.runtime_module()[1].decode("utf-8"), m.__dict__)
        scope = {"rt": m, "path": str(p)}
        exec(layout._call(s, p, "rt"), scope)
        header, rows = scope["header"], scope["rows"]
    finally:
        del sys.modules[m.__name__]
    return list(header), [[str(c) for c in r] for r in rows]


LONG = [[g, i, i * k] for g, k in (("WT", 1), ("KO", 2)) for i in range(1, 6)]


@pytest.mark.parametrize("kind", ["xlsx", "csv"])
@pytest.mark.parametrize(
    "rows, region, columns",
    [
        # 并排两块，只读一块
        ([[*HEAD, "", "t", "v"], *([*r, "", i, i] for i, r in enumerate(once(LONG)))], "A1:C11", HEAD),
        # 条件行下面才是列名
        ([["V=1mL", "T=20", ""], HEAD, *once(LONG)], "A1:C12", HEAD),
        # `name` / `unit` 标签行：标签列删掉之后，组名才是第一列
        ([["name", *HEAD], ["unit", "", "h", "a.u."], *(["", *r] for r in once(LONG))], "A1:D12", HEAD),
        # 一格里的区间先拆列，再补组名
        (
            [["Group", "Time", "OR (95% CI)"],
             *([g, t, f"{v}.5 ({v}.1; {v + 1})"] for g, t, v in once(LONG))],
            None,
            None,
        ),
    ],
    ids=["block", "condition", "name-unit", "interval"],
)  # fmt: skip
def test_filled_once_in_every_reading(tmp_path, kind, rows, region, columns):
    """各种读法都只在 `_summarize` 补一次；脚本读出的与摘要是同一张表。"""
    p = put(tmp_path, rows, kind)
    s = read(p, **({"region": region} if region else {}))
    assert s.fill_down == (0,)
    assert columns is None or s.columns == columns
    assert [r[0] for r in s.rows] == ["WT"] * 5 + ["KO"] * 5
    assert layout._call(s, p, "rt").count("fill_groups(") == 1
    assert script_rows(p, s) == (s.columns, [[str(c) for c in r] for r in s.rows])
    assert not adf._groups_once(s.rows), "补好的表再判一次不会再补"


def _partly_merged(folder, spans, first_row=1, first_col=1):
    """两组各三行，组名只写一次；`spans` 是组名那一列的合并范围（相对表头行的行号）。"""
    folder.mkdir(exist_ok=True)
    wb = openpyxl.Workbook()
    rows = [["Condition", "Time", "Ra"]]
    for g, vals in (("Plasma", (0.2, 0.3, 2.5)), ("CMP", (0.21, 0.29, 1.9))):
        rows += [[g if i == 0 else None, i, v] for i, v in enumerate(vals)]
    for i, r in enumerate(rows):
        for j, c in enumerate(r):
            wb.active.cell(first_row + i, first_col + j, c)
    for a, b in spans:
        wb.active.merge_cells(
            start_row=first_row + a,
            end_row=first_row + b,
            start_column=first_col,
            end_column=first_col,
        )
    wb.save(folder / "t.xlsx")
    return folder / "t.xlsx"


@pytest.mark.parametrize("at", [(1, 1), (3, 1), (1, 3)], ids=["top-left", "lower", "right"])
def test_a_name_is_not_carried_past_its_merged_cells(tmp_path, at):
    """范围外的空格不知道归哪一组：留空，不并进上面那一组。"""
    s = read(_partly_merged(tmp_path, [(1, 2), (4, 5)], *at))
    names = [r[s.columns.index("Condition")] for r in s.rows]
    assert names == ["Plasma", "Plasma", "", "CMP", "CMP", ""]
    assert (s.fill_down, s.fill_blank) == ((0,), (2, 5))


@pytest.mark.parametrize("spans", [[(1, 3), (4, 6)], []], ids=["whole-groups", "no-merges"])
def test_whole_groups_are_still_filled(tmp_path, spans):
    s = read(_partly_merged(tmp_path, spans))
    assert [r[0] for r in s.rows] == ["Plasma"] * 3 + ["CMP"] * 3
    assert s.fill_blank == ()


def test_rows_outside_the_merges_are_left_out_and_counted(project):
    _m, client, figs, _s = project
    _partly_merged(figs / "data", [(1, 2), (4, 5)])
    out = propose(client, table="t.xlsx", sheet="Sheet").get_json()
    item = next(i for i in out["items"] if i["title_code"] == "points_mean")
    assert (item["facts"]["drawn"], item["facts"]["skipped_missing"]) == (4, 2)
    done = commit(client, out["session"], item["id"]).get_json()  # 真跑脚本并核对画出的数
    assert (done["task"]["outcome"], done["data_check"]) == ("partial", "verified"), done
    assert {r["reason"] for r in done["unplotted"]["rows"]} == {"category_empty"}
    text = "".join(
        p.read_text(encoding="utf-8")
        for p in (figs / "data").rglob("*.py")
        if "tavotto_plot" not in p.name
    )
    assert "[0], [2, 5])" in text
