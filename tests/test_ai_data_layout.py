"""看一张表的结构（ADR 0249 第 1 期）：`ai_data_layout.table_layout` 与整理 agent 的 `look_table`。

判据的主语：

* **窗口有界**：一次最多 `LAYOUT_ROWS` × `LAYOUT_COLS`、每格最多 `LAYOUT_CELL_CHARS` 字（维护者 2026-12-21 Desk c-67018f696d 定 40 × 26 × 40），`next` 能翻到其余部分；
* **结构如实**：几块数据（范围 + 是不是数据 + 第一行）、窗口内的合并单元格、规则读法（读得成给表头行与层数，读不成给稳定码）；
* **整理 agent**：`look_table` 只认 `source/<标签>`，返回的字节计进原文累计上限（与 `read_file` 同一份），文件变了就拒。
夹具全是合成的小表。
"""

from __future__ import annotations

import json
import sys

import pytest

from tavotto.engine import ai_data_layout as L
from tavotto.engine.agent_runner import prepare_tools
from tests.test_ai_data_prepare import NOTE, RAW, Proj, dp, toolmap
from tests.test_ai_data_xlsx_layers import N, book


def two_blocks():
    """标题一行；主表 A3:C9（两层表头，B3:C3 合并）；空两行；统计结论 A12:C14。"""
    rows = [["Figure 2"], [], [N, "Dose", N], ["Group", "low", "high"]]
    rows += [[f"g{k}", 1.5 + k, 2.5 + k] for k in range(5)]
    rows += [[], [], ["p-values", N, N], [N, "low vs high", N], ["g0", 0.03, N]]
    return rows, ["B3:C3"]


def test_blocks_merges_and_reading_are_reported(tmp_path):
    rows, merges = two_blocks()
    out = L.table_layout(book(tmp_path, rows, merges=merges), "Raw")
    assert out["ok"] and out["kind"] == "xlsx" and out["sheet"] == "Raw"
    assert out["sheets"] == [{"name": "Raw", "hidden": False}]
    assert out["used"] == "A1:C14" and out["window"] == "A1:C14"
    assert (
        out["cells"]["B3"] == "Dose" and out["cells"]["A4"] == "Group" and "B2" not in out["cells"]
    )
    assert out["merges"] == ["B3:C3"]
    ranges = {b["range"]: b["data"] for b in out["blocks"]}
    assert ranges["A3:C9"] is True and ranges["A1:A1"] is False
    assert any(r.startswith("A12") for r in ranges)
    assert out["next"] is None
    assert out["reading"]["ok"] in (True, False)
    if not out["reading"]["ok"]:
        assert out["reading"]["code"].startswith("data_")


def test_the_window_is_bounded_and_pages_with_next(tmp_path):
    rows = [[f"c{j}" for j in range(30)]] + [[i * 30 + j for j in range(30)] for i in range(60)]
    path = book(tmp_path, rows)
    first = L.table_layout(path, "Raw")
    assert first["window"] == "A1:Z40"
    assert len({k for k in first["cells"]}) == 40 * 26
    assert first["next"] == {"down": "A41", "right": "AA1"}
    right = L.table_layout(path, "Raw", first["next"]["right"])
    assert right["window"] == "AA1:AD40" and right["cells"]["AA1"] == "c26"
    down = L.table_layout(path, "Raw", "A41:B999")
    assert down["window"] == "A41:B61" and down["next"] == {"right": "C41"}


def test_long_cells_are_cut(tmp_path):
    long = "x" * 100
    out = L.table_layout(book(tmp_path, [["name", "v"], [long, 1], ["b", 2]]), "Raw")
    assert out["cells"]["A2"] == "x" * (L.LAYOUT_CELL_CHARS - 1) + "…"


def test_bad_window_and_sheet_are_refused(tmp_path):
    path = book(tmp_path, [["a", "b"], [1, 2]])
    for w in ("Z", "B7:A1", "1A"):
        with pytest.raises(L.LayoutError) as e:
            L.table_layout(path, "Raw", w)
        assert e.value.code == "layout_window_invalid"
    with pytest.raises(L.LayoutError) as e:
        L.table_layout(path, "Nope")
    assert e.value.code == "layout_sheet_not_found"


def test_text_tables_get_the_same_view(tmp_path):
    p = tmp_path / "t.csv"
    p.write_text("time,signal\n0,1.5\n1,2.5\n2,3.5\n", encoding="utf-8")
    out = L.table_layout(p)
    assert out["ok"] and out["kind"] == "text" and out["sheets"] == []
    assert out["cells"]["A1"] == "time" and out["cells"]["B4"] == "3.5"
    assert out["reading"] == {
        "ok": True,
        "header_row": 1,
        "header_layers": 1,
        "region": None,
        "layout": out["reading"]["layout"],
        "rows": 3,
        "columns": ["time", "signal"],
    }


def test_text_tables_keep_quoted_delimiters_and_multiline_fields(tmp_path):
    p = tmp_path / "q.csv"
    p.write_text('dose,n\n"dose, low",1\n"a\nb",2\nz,3\n', encoding="utf-8", newline="")
    out = L.table_layout(p)
    assert out["cells"]["A2"] == "dose, low" and out["cells"]["B2"] == "1"
    assert "C2" not in out["cells"]
    # 跨行字段只占一条记录，行号 = 起始物理行号
    assert out["cells"]["B3"] == "2" and out["cells"]["A5"] == "z"


def test_text_tables_are_not_materialized_for_a_small_window(tmp_path):
    p = tmp_path / "big.csv"
    p.write_text("a,b\n" + "1,2\n" * 50000, encoding="utf-8")
    out = L.table_layout(p, window="A49999:B50001")
    assert out["window"] == "A49999:B50001" and out["cells"]["B50001"] == "2"
    assert out["used"] == "A1:B50001"


def test_the_tool_description_states_the_agreed_window():
    assert (L.LAYOUT_ROWS, L.LAYOUT_COLS, L.LAYOUT_CELL_CHARS) == (40, 26, 40)


# =========================================================================== 整理 agent 的 look_table
@pytest.fixture
def proj(tmp_path, monkeypatch) -> Proj:
    """与 `test_ai_data_prepare.proj` 同形（那边是夹具，不能直接 import 来用）。"""
    monkeypatch.setattr(dp, "PREPARE_DIR", tmp_path / "cache" / "ai_prepare")
    monkeypatch.setitem(dp._PROBE_CACHE, sys.executable, NOTE)
    root = tmp_path / "project"
    (root / "data").mkdir(parents=True)
    raw = root / "data" / "run1.log"
    raw.write_text(RAW, encoding="utf-8", newline="")
    return Proj(root, raw, dp.create_candidate(root, "data/run1.log", sys.executable))


def _xlsx_proj(proj, tmp_path):
    rows, merges = two_blocks()
    path = book(tmp_path, rows, merges=merges)
    target = proj.root / "data" / "fig2.xlsx"
    target.write_bytes(path.read_bytes())
    cand = dp.create_candidate(proj.root, "data/fig2.xlsx", sys.executable, sid="bbbbbbbbbbbb")
    return Proj(proj.root, target, cand)


def test_look_table_reads_the_source_and_counts_toward_the_budget(proj, tmp_path, monkeypatch):
    p = _xlsx_proj(proj, tmp_path)
    t = toolmap(p)
    assert "look_table" in t
    res = t["look_table"].handler({"path": "source/data/fig2.xlsx"})
    assert not res.is_error, res.content
    out = json.loads(res.content)
    assert out["merges"] == ["B3:C3"] and out["cells"]["B3"] == "Dose"
    # 只认 source/…；窗口写错给 bad_arguments
    assert t["look_table"].handler({"path": "prepare.py"}).is_error
    assert (
        t["look_table"].handler({"path": "source/data/fig2.xlsx", "window": "??"}).code
        == "bad_arguments"
    )
    # 计进原文累计上限：上限比一次结果小就拒
    monkeypatch.setattr(prepare_tools, "SOURCE_TOTAL_MAX", 50)
    t2 = toolmap(p)
    assert t2["look_table"].handler({"path": "source/data/fig2.xlsx"}).code == "read_budget"


def test_look_table_refuses_a_changed_source(proj, tmp_path):
    p = _xlsx_proj(proj, tmp_path)
    t = toolmap(p)
    p.raw.write_bytes(p.raw.read_bytes() + b"\0")
    assert t["look_table"].handler({"path": "source/data/fig2.xlsx"}).code == "source_changed"


def test_empty_optional_arguments_count_as_not_given(proj, tmp_path):
    """OpenAI 的 Responses 接口曾把可选参数全变必填，模型只好填空串 / 空表，工具逐个退回（2026-12-23 真模型实测，十几轮撞到上限）。"""
    p = _xlsx_proj(proj, tmp_path)
    t = toolmap(p)
    path = "source/data/fig2.xlsx"
    want = t["look_table"].handler({"path": path})
    got = t["look_table"].handler({"path": path, "sheet": "", "window": ""})
    assert not got.is_error and got.content == want.content
    ask = t["ask_user"].handler
    choices = ["Block A", "Block B"]
    assert not ask({"question": "Which?", "options": choices, "fields": []}).is_error
    field = {"label": "Block", "options": choices, "initial": "Block A"}
    assert not ask({"question": "Which?", "options": [], "fields": [field]}).is_error
    assert not ask({"question": "Which?", "options": [], "fields": []}).is_error  # 开放式提问
    assert ask({"question": "Which?", "options": choices, "fields": [field]}).is_error


def test_a_wrong_sheet_name_is_answered_with_the_real_ones(proj, tmp_path):
    p = _xlsx_proj(proj, tmp_path)
    t = toolmap(p)
    path = "source/data/fig2.xlsx"
    sheet = json.loads(t["look_table"].handler({"path": path}).content)["sheet"]
    res = t["look_table"].handler({"path": path, "sheet": "Figure 6"})
    assert res.code == "bad_arguments" and json.dumps(sheet) in res.content


def test_a_title_above_a_single_column_is_not_its_name(tmp_path):
    """单列块上面压着图号：列名是第二行那个，图号另给 `title`，读表语句真的读得出这些数。"""
    rows = [
        ["Figure 6B", N, "Figure 6C", N, N, "Figure 6E", N],
        ["Density", N, "ID", "Growth", N, "5 min", N],
        [0.5, N, 0, 0.25, N, "ID", "Growth"],
    ]
    rows += [[i + 0.5, N, i, i + 0.25, N, i, i + 0.75] for i in range(1, 8)]
    rows += [[i + 0.5] for i in range(8, 60)]  # 单列那块长得多，才是另一张表
    path = book(tmp_path, rows)
    out = L.table_layout(path, None, None, "tp")
    assert not out["reading"]["ok"]  # 整张表读不成，才逐块读
    one = out["blocks"][0]
    assert (one["title"], one["reading"]["columns"], one["reading"]["rows"]) == (
        "Figure 6B",
        ["Density"],
        60,
    )
    from tests.test_ai_data_prepare_omission import run_call  # noqa: PLC0415

    header, got = run_call(path, one["reading"]["read_with"], tmp_path)
    assert header == ["Density"] and got[0] == ["0.5"]


def test_a_fragment_inside_a_table_is_not_a_second_table(tmp_path):
    """一列里只填了几行（上下都空着）：那一段是这张表的一部分，不另列一块。"""
    rows = [["Gene", "Value", "Extra", "Note"]]
    rows += [[f"g{i}", i + 0.5, N, i + 0.1 if 6 <= i <= 12 else N] for i in range(1, 16)]
    path = book(tmp_path, rows)
    assert [b["range"] for b in L.table_layout(path)["blocks"]] == ["A1:D16"]


@pytest.mark.parametrize(
    ("first", "titled"),
    [
        ("Figure 6B", True),
        ("Fig. S3a", True),
        ("Supplementary Table 1", True),
        ("图 2", True),
        ("Value", False),
        ("Table", False),
        ("Figure of merit", False),
    ],
)
def test_only_a_figure_label_makes_the_first_cell_a_title(tmp_path, first, titled):
    """单列表第一个观测可能是文字（低于检出限的 `<0.1`）：第一格不是图号 / 表号就不能当标题、把观测当列名丢掉。"""
    path = book(tmp_path, [[first], ["<0.1"], *([i + 0.5] for i in range(1, 8))])
    with L.xlsxread.XlsxBook(path) as b:
        sheet = b.resolve(None).name
        assert L._titled_column(b, sheet, "A1:A9") == ((2, first) if titled else None)
