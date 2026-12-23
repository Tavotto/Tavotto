# ruff: noqa: F811 - `project` 是从 test_ai_data_propose 导入的 fixture，用例参数同名
"""一张工作表里放着几块数据：列出来让用户挑一块（ADR 0247 修订 2026-12-23）。

判据的主语是三个接口的响应与写出的脚本：清单说有几块、概览给出哪几块、带着那一块出图并提交后核对的就是那一块；
只有一块 / 整张读得成的表逐字照旧。"""

from __future__ import annotations

import shutil
from pathlib import Path

from tests.test_ai_data_propose import commit, project, propose  # noqa: F401

CASE = (
    Path(__file__).parent
    / "fixtures/data_figure_cases/public/elife-64901-fig6-data1-v2.xlsx"  # 四个小图各一块（CC BY）
)
SHEET = "Fig6_PoleGrowthDensity"


def put(figs):
    (figs / "data").mkdir(exist_ok=True)
    shutil.copy(CASE, figs / "data" / "fig6.xlsx")


def overview(client, **q):
    return client.get(
        "/api/ai/data-overview", query_string={"path": "data/fig6.xlsx", "sheet": SHEET, **q}
    )


def test_the_list_says_how_many_blocks_and_the_overview_lists_them(project):
    _m, client, figs, _s = project
    put(figs)
    files = client.get("/api/ai/data-files?formats=all").get_json()["files"]
    (book,) = [f for f in files if f["path"] == "data/fig6.xlsx"]
    (sheet,) = [s for s in book["sheets"] if s["name"] == SHEET]
    assert sheet["status"] == "unreadable" and sheet["blocks"] == 4
    ov = overview(client).get_json()
    assert ov["status"] == "unreadable"
    assert [(b["region"], b["title"], b["rows"]) for b in ov["blocks"]][:2] == [
        ("A1:A2215", "Figure 6B", 2213),
        ("D1:H80", "Figure 6C", 78),
    ]
    # 列名上面有两行标题的都带上：列名相同的两块才分得开
    assert [b["title"] for b in ov["blocks"]][2:] == ["Figure 6E · 5 min", "35 min"]
    assert ov["blocks"][0]["columns"] == ["Density difference (mg/ml)"]


def test_a_picked_block_is_read_drawn_and_committed(project):
    _m, client, figs, _s = project
    put(figs)
    ov = overview(client, region="D1:H80").get_json()
    assert (ov["status"], ov["rows"], ov["columns"]) == ("ok", 78, 5) and "blocks" not in ov
    out = propose(
        client, table="fig6.xlsx", sheet=SHEET, region="D1:H80", render="lazy", understand=False
    ).get_json()
    assert out["kind"] == "candidates", out
    done = commit(client, out["session"], out["items"][0]["id"])
    assert done.status_code == 200 and done.get_json()["data_check"] == "verified", done.get_json()
    (script,) = (figs / "data" / "tavotto_figures").glob("*_figure*.py")
    assert "D1:H80" in script.read_text(encoding="utf-8")


def test_a_figure_label_above_a_single_column_is_not_its_name(project):
    _m, client, figs, _s = project
    put(figs)
    assert (
        overview(client, region="A1:A2215").get_json()["fields"][0]["name"]
        == "Density difference (mg/ml)"
    )
    out = propose(
        client, table="fig6.xlsx", sheet=SHEET, region="A1:A2215", render="lazy", understand=False
    ).get_json()
    assert out["items"][0]["values"]["y"] == ["Density difference (mg/ml)"]


def test_a_bad_region_is_refused(project):
    _m, client, figs, _s = project
    put(figs)
    assert overview(client, region="x").status_code == 400
    assert (
        propose(client, table="fig6.xlsx", sheet=SHEET, region="x", render="lazy").status_code
        == 400
    )


def test_a_readable_sheet_offers_no_blocks(project):
    _m, client, figs, _s = project
    (figs / "data").mkdir(exist_ok=True)
    src = CASE.parent / "elife-55774-fig3-data1-v2.xlsx"
    shutil.copy(src, figs / "data" / "fig6.xlsx")
    ov = client.get("/api/ai/data-overview", query_string={"path": "data/fig6.xlsx"}).get_json()
    assert "blocks" not in ov
