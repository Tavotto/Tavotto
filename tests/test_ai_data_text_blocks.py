# ruff: noqa: F811 - `project` 是从 test_ai_data_propose 导入的 fixture，用例参数同名
"""文本表（CSV / TSV / 分号）里的几块与几层表头，与工作表同一套读法（ADR 0247 修订 2026-12-24 第二版）。

判据的主语：读出来的范围、行数与列名；生成脚本那一句读出来的必须是同一张表；原来读得成的文件一个字不变。"""

from __future__ import annotations

import sys
import types
from types import SimpleNamespace

import pytest

from tavotto.engine import (
    ai_data_figure as adf,
    ai_data_layout as layout,
    ai_data_recipe as rec,
    ai_data_roles as roles,
    ai_data_template as tpl,
)
from tests.test_ai_data_propose import commit, project, propose  # noqa: F401

ROWS = "".join(f"{i},{i * 1.5},,{i},{i * 2.5}\n" for i in range(8))
SIDE = "WT,,,KO,\nt,OD,,t,OD\n" + ROWS


def put(tmp_path, text, name="t.csv", enc="utf-8"):
    p = tmp_path / name
    p.write_bytes(text.encode(enc))
    return p


def blocks(p):
    return [(b["region"], b["title"], b["rows"]) for b in layout.data_blocks(p)]


@pytest.fixture(scope="module")
def runtime():
    m = types.ModuleType("_text_blocks_rt")
    sys.modules[m.__name__] = m
    exec(tpl.runtime_module()[1].decode("utf-8"), m.__dict__)
    yield m
    del sys.modules[m.__name__]


def script_table(runtime, p, s):
    """按生成脚本里读表那一句读一遍。"""
    expr = tpl._reader_expr(
        SimpleNamespace(summary=s, path=str(p)),
        False,
        "path",
        prefix="rt.",
        raw="open(path, 'rb').read()",
    )
    header, rows = eval(expr, {"rt": runtime, "path": str(p), "open": open})
    return list(header), [[str(c) for c in r] for r in rows]


BOTH = [("A1:B10", "WT", 8), ("D1:E10", "KO", 8)]


@pytest.mark.parametrize(
    "text, name, enc, want",
    [
        (SIDE, "t.csv", "utf-8", BOTH),
        (SIDE, "t.csv", "utf-8-sig", BOTH),
        (SIDE, "t.csv", "utf-16", BOTH),
        (SIDE.replace(",", "\t"), "t.tsv", "utf-8", BOTH),
        (SIDE.replace(",", ";"), "t.csv", "utf-8", BOTH),
        (
            SIDE.replace("WT", "野生型").replace("KO", "突变体"),
            "t.csv",
            "gb18030",
            [("A1:B10", "野生型", 8), ("D1:E10", "突变体", 8)],
        ),
    ],
)
def test_side_by_side_tables_in_a_text_file_are_offered(tmp_path, runtime, text, name, enc, want):
    p = put(tmp_path, text, name, enc)
    assert blocks(p) == want
    for region, _t, n in want:
        s = adf.inspect_data_source(p, None, v2=True, region=region)
        assert (s.columns, len(s.rows), s.kind) == (["t", "OD"], n, None)
        assert script_table(runtime, p, s) == (s.columns, [[str(c) for c in r] for r in s.rows])


def test_a_line_break_inside_a_name_does_not_cut_the_table(tmp_path, runtime):
    head = 'WT,,,KO,\n"Time\n(h)","OD\n600",,"Time\n(h)","OD\n600"\n'
    p = put(tmp_path, head + ROWS)
    assert [(t, n) for _r, t, n in blocks(p)] == [("WT", 8), ("KO", 8)]
    s = adf.inspect_data_source(p, None, v2=True, region=blocks(p)[1][0])
    assert [float(r[1]) for r in s.rows] == [i * 2.5 for i in range(8)]
    assert script_table(runtime, p, s)[1] == [[str(c) for c in r] for r in s.rows]


def test_two_layers_of_names_are_read_as_one_table_and_reread_the_same(tmp_path, runtime):
    """没有各自的横轴：一张表。出图拿记下的表头行重读，读到的是同一张。"""
    body = "".join(f"{i},{i * 2},{i * 3},,{i * 4},{i * 5}\n" for i in range(1, 7))
    p = put(tmp_path, "h,WT,,,KO,\n,a,b,,a,b\n" + body)
    s = adf.inspect_data_source(p, None, v2=True)
    assert s.columns == ["h", "WT · a", "WT · b", "KO · a", "KO · b"] and len(s.rows) == 6
    again = adf.inspect_data_source(p, None, v2=True, header_row=s.header_line)
    assert (again.columns, again.rows) == (s.columns, s.rows)
    assert script_table(runtime, p, s) == (s.columns, [[str(c) for c in r] for r in s.rows])
    assert blocks(p) == []


def test_repeated_names_in_one_row_are_still_refused_but_the_blocks_are_offered(tmp_path):
    p = put(tmp_path, "t,OD,,t,OD\n" + ROWS)
    assert adf.read_text_table(p).code == "data_header_invalid"
    assert blocks(p) == [("A1:B9", "OD", 8), ("D1:E9", "OD", 8)]


def test_percent_columns_in_a_block_are_numbers(tmp_path, runtime):
    rows = "".join(f"{i},{i * 1.5}%,,{i},{i * 2.5}%\n" for i in range(8))
    p = put(tmp_path, "WT,,,KO,\nt,share,,t,share\n" + rows)
    s = adf.inspect_data_source(p, None, v2=True, region="D1:E10")
    assert s.per_column["share"].kind == "numeric"


COND = "".join(f"{i},{i * 1.5},{i * 2}\n" for i in range(1, 7))


@pytest.mark.parametrize(
    "text, region, columns",
    [
        # `name` / `unit` 标签行
        ("name,Time,OD\nunit,h,a.u.\n" + "".join(f",{i},{i * 2}\n" for i in range(1, 7)), "A1:C8",
         ["Time", "OD"]),
        # 实验条件行下面才是列名
        ("V=1mL,T=20,\nt,a,b\n" + COND, "A1:C8", ["t", "a", "b"]),
        # 一格里的估计值与区间
        ("name,OR (95% CI),,t,OD\n"
         + "".join(f"g{i},\"{i}.5 (0.{i}, {i + 1})\",,{i},{i * 2}\n" for i in range(1, 7)), "A1:B7",
         ["name", "OR estimate", "OR 95% CI low", "OR 95% CI high"]),
    ],
    ids=["name-unit", "condition", "interval"],
)  # fmt: skip
def test_header_shapes_shared_with_worksheets_read_the_same_in_the_script(
    tmp_path, runtime, text, region, columns
):
    p = put(tmp_path, text)
    s = adf.inspect_data_source(p, None, v2=True, region=region)
    assert s.columns == columns and len(s.rows) == 6
    assert script_table(runtime, p, s) == (s.columns, [[str(c) for c in r] for r in s.rows])


@pytest.mark.parametrize(
    "text",
    [
        "t,OD\n" + "".join(f"{i},{i * 2}\n" for i in range(8)),
        "a,b,c,d\nx,y,x,y\n"
        + "".join(f"{i},{i},{i},{i}\n" for i in range(8)),  # 下一层重名、没有分隔列
        "# note\nt,OD\n" + "".join(f"{i},{i * 2}\n" for i in range(8)),
    ],
)
def test_files_the_old_reading_handles_do_not_change(tmp_path, monkeypatch, text):
    p = put(tmp_path, text)
    now = adf.read_text_table(p)
    monkeypatch.setattr(adf, "_as_sheet", lambda *_a, **_k: None)
    assert adf.read_text_table(p) == now
    assert now.summary is None or "read_grid" not in tpl._reader_expr(
        SimpleNamespace(summary=now.summary, path="t.csv"), False
    )


def test_a_missing_cell_is_refused_not_shifted(tmp_path):
    """少一格的行补在右边会整行错位：整份不读，那一块也不列；别的块对得齐就照列。"""
    rows = ROWS.splitlines(keepends=True)
    p = put(tmp_path, "a,b,c\n1,2,3\n4,5\n6,7,8\n9,1,2\n")
    assert adf.read_text_table(p).code == "data_ragged" and blocks(p) == []
    p = put(
        tmp_path, "WT,,,KO,\nt,OD,,t,OD\n" + "".join(rows[:4]) + "9,1.5,,9\n" + "".join(rows[4:])
    )
    with pytest.raises(adf.DataSourceError) as e:
        adf.inspect_data_source(p, None, v2=True, region="D1:E11")
    assert e.value.code == "data_ragged"


def test_whitespace_and_json_lines_files_have_no_blocks(tmp_path):
    assert adf.text_book(put(tmp_path, "t  OD\n1  2\n2  3\n3  4\n4  5\n", "t.txt")) is None
    assert adf.text_book(put(tmp_path, '{"a": 1}\n{"a": 2}\n', "t.jsonl")) is None


def test_the_model_is_not_asked_for_a_header_row_when_a_block_is_picked(tmp_path, monkeypatch):
    p = put(tmp_path, SIDE)
    s = adf.inspect_data_source(p, None, v2=True, region="A1:B10")
    monkeypatch.setattr(
        roles, "make_preview", lambda *_a: pytest.fail("整份文件的表头行对一块没有意义")
    )
    asked = []

    def call(**kw):
        asked.append(kw["system"])
        raise RuntimeError("stop")

    entry = adf.TableEntry("t.csv", None, False, s)
    with pytest.raises(RuntimeError):
        roles.understand(entry, s, "", data_path=p, call=call)
    assert len(asked) == 1


# ------------------------------------------------------------------ 三个接口
def test_a_block_of_a_text_file_is_listed_picked_and_committed(project):
    _m, client, figs, _s = project
    (figs / "data").mkdir(exist_ok=True)
    # 右边那张短一截：整份读不成，只能挑一块
    rows = [f"{i},{i * 1.5},,{i},{i * 2.5}\n" if i < 6 else f"{i},{i * 1.5},,,\n" for i in range(9)]
    put(figs / "data", "WT,,,KO,\nt,OD,,t,OD\n" + "".join(rows), "two.csv")
    files = client.get("/api/ai/data-files?formats=all").get_json()["files"]
    (row,) = [f for f in files if f["path"] == "data/two.csv"]
    assert row["table"]["blocks"] == 2

    def overview(**q):
        return client.get(
            "/api/ai/data-overview", query_string={"path": "data/two.csv", **q}
        ).get_json()

    regions = [(b["region"], b["rows"]) for b in overview()["blocks"]]
    assert regions == [("A1:B11", 9), ("D1:E8", 6)]
    one = overview(region="D1:E8")
    assert (one["status"], one["rows"], one["columns"]) == ("ok", 6, 2) and "blocks" not in one
    out = propose(
        client, table="two.csv", region="D1:E8", render="lazy", understand=False
    ).get_json()
    assert out["kind"] == "candidates", out
    done = commit(client, out["session"], out["items"][0]["id"])
    assert done.status_code == 200 and done.get_json()["data_check"] == "verified", done.get_json()
    (script,) = (figs / "data" / "tavotto_figures").glob("*_figure*.py")
    text = script.read_text(encoding="utf-8")
    assert "read_grid(" in text and "D1:E8" in text


@pytest.mark.parametrize("same", [True, False])
def test_an_axis_written_again_for_each_group_is_not_drawn_as_data(tmp_path, same):
    """`smooth · s | smooth · fMT | rough · s | rough · fMT`：两组的 `s` 逐行相同，是横轴；不相同、方向又相反就没有证据。"""
    xs = [0.18, 0.08, -0.01, -0.06, -0.09]
    text = "smooth,,,rough,\ns,fMT,,s,fMT\n" + "".join(
        f"{x},{0.4 - i * 0.05},,{x if same else x + 0.3 * i},{0.04 - i * 0.01}\n"
        for i, x in enumerate(xs)
    )
    s = adf.inspect_data_source(put(tmp_path, text), None, v2=True)
    assert rec.named_xy_pairs(s) is same
    entry = adf.TableEntry(s.path_name, None, False, s)
    got = rec.default_candidates(
        adf.FolderProfile((entry,), (), False, None), table=s.path_name, sheet=None,
        confirmed=rec.Confirmed(), values=s, picks={}, hint=None,
    )  # fmt: skip
    first = got.items[0].recipe
    if same:
        assert first.stack == ("smooth · fMT", "rough · fMT")
        assert first.stack_xs == ("smooth · s", "rough · s")
        assert first.stack_labels == ("smooth", "rough")
    else:
        assert not first.stack_xs


@pytest.mark.parametrize("same", [True, False])
def test_an_axis_repeated_under_the_same_heading_is_not_drawn_as_data(tmp_path, same):
    """`wt · Timing | wt · Apical | wt · Timing | wt · Basal`：同名、同值的那一列是重写的横轴。"""
    text = "wt,,,wt,\nTiming (h),Apical (um),,Timing (h),Basal (um)\n" + "".join(
        f"{t},{1 + t * 0.3},,{t if same else t * 1.5 + 1},{2 - t * 0.1}\n" for t in (0, 2, 4, 6, 8)
    )
    s = adf.inspect_data_source(put(tmp_path, text), None, v2=True)
    assert len(s.columns) == 4
    assert rec.named_xy_pairs(s) is same
