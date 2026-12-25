"""外部 agent 看表结构并点名读哪一块（ADR 0249 第 3 期）：`tavotto_data_layout` 与 `tavotto_data_propose` 的 `reading`。

判据的主语：

* **看结构**：宿主工具与内置 `look_table` 是同一个函数（`ai_data_service.layout` → `ai_data_layout.table_layout`）；只认发现遍历列出的数据文件，
  越界 / 不存在 / 窗口写错都有稳定码；
* **点名一块**：`reading.region` 只读这一块（引擎 `inspect_data_source(region=…)`），出备选、提交按同一块读，生成的脚本里写着这块范围、图上数据核对一致；
* **核不过当没给**（维护者 2026-12-21 Desk c-67018f696d）：范围读不出表时照常出备选，结果的 `reading.applied` 为 false；形状写错是调用错误（`bad_arguments`）。
夹具全是合成的小表。
"""

from __future__ import annotations

import pytest

from tavotto.engine import ai_data_figure as adf
from tests.test_ai_data_profile import make_xlsx
from tests.test_mcp_data_figure import (  # noqa: F401 - 夹具
    _call,
    _env,
    _srv,
    gate,
    needs_worker,
    server,
)

GROUPS = ("ctrl", "drugA", "drugB")


def side_by_side():
    """标题一行；两块并排：A3:B12（产率）与 D3:E12（纯度），中间一列空着。"""
    rows = [["Figure 3"], [], ["Group", "yield", None, "Group", "purity"]]
    for gi, g in enumerate(GROUPS):
        for k in range(3):
            rows.append([g, 50 + gi * 5 + k, None, g, round(90 + gi + k * 0.5, 1)])
    return rows


def _xlsx_project(tmp_path):
    proj = tmp_path / "work" / "proj"
    (proj / "data").mkdir(parents=True)
    make_xlsx(proj / "data" / "fig3.xlsx", {"Raw": side_by_side()})
    return proj


# --------------------------------------------------------------------------- 引擎：点名一块
def test_an_explicit_region_reads_only_that_block(tmp_path):
    path = make_xlsx(tmp_path / "t.xlsx", {"Raw": side_by_side()})
    s = adf.inspect_data_source(path, "Raw", v2=True, region="D3:E12")
    assert s.columns == ["Group", "purity"] and len(s.rows) == 9 and s.region == "D3:E12"
    assert s.header_line == 3
    again = adf.inspect_data_source(path, "Raw", v2=True, region="D3:E12", header_row=3)
    assert (again.columns, again.rows) == (s.columns, s.rows), "按记下的表头行重读是同一张表"


@pytest.mark.parametrize(
    "kw,code",
    [
        ({"region": "E12:D3"}, "data_header_invalid"),  # 左上不在右下的左上方
        ({"region": "d3:e12"}, "data_header_invalid"),
        ({"region": "H20:J30"}, "data_header_invalid"),  # 块是空的
        ({"region": "D3:E12", "header_row": 20}, "data_header_row_invalid"),
    ],
)
def test_a_bad_region_has_a_stable_code(tmp_path, kw, code):
    path = make_xlsx(tmp_path / "t.xlsx", {"Raw": side_by_side()})
    with pytest.raises(adf.DataSourceError) as ei:
        adf.inspect_data_source(path, "Raw", v2=True, **kw)
    assert ei.value.code == code


def test_a_region_on_a_text_table_reads_that_block(tmp_path):
    """逗号 / 制表符 / 分号的文本表也有行列，可以只读一块（ADR 0247 修订 2026-12-24 第二版）；按空白切的没有列位置，照旧拒绝。"""
    path = tmp_path / "t.csv"
    path.write_text("a,b\n1,2\n", encoding="utf-8")
    one = adf.inspect_data_source(path, None, v2=True, region="A1:A2")
    assert (one.columns, one.rows) == (["a"], [["1"]])
    spaced = tmp_path / "t.txt"
    spaced.write_text("a  b\n1  2\n2  3\n3  4\n", encoding="utf-8")
    with pytest.raises(adf.DataSourceError):
        adf.inspect_data_source(spaced, None, v2=True, region="A1:A2")
    assert adf.inspect_data_source(path, None, v2=True).columns == ["a", "b"], "不给 = 不变"


# --------------------------------------------------------------------------- 宿主：看结构
def test_layout_shows_both_blocks(tmp_path):
    proj = _xlsx_project(tmp_path)
    res = _call(
        _srv(),
        "tavotto_data_layout",
        {"project_path": str(proj), "folder": "data", "table": "fig3.xlsx"},
    )
    assert not res.get("isError"), res
    out = res["structuredContent"]
    assert out["ok"] and out["kind"] == "xlsx" and out["sheet"] == "Raw"
    assert out["table"] == "fig3.xlsx" and out["folder"] == "data"
    # 只隔一列空列的两块被认成一块（`xlsx_blocks` 的现状）；格子里两块的表头都在，agent 照格子点名 D3:E12
    assert [b["range"] for b in out["blocks"] if b["data"]] == ["A3:E12"]
    assert out["cells"]["A3"] == "Group" and out["cells"]["B3"] == "yield"
    assert (
        out["cells"]["D3"] == "Group"
        and out["cells"]["E3"] == "purity"
        and "C3" not in out["cells"]
    )
    assert str(tmp_path) not in str(res), "结果里没有绝对路径"
    assert "A3:E12" in res["content"][0]["text"]


def test_layout_accepts_the_project_relative_path_from_inspect(tmp_path):
    proj = _xlsx_project(tmp_path)
    res = _call(
        _srv(),
        "tavotto_data_layout",
        {"project_path": str(proj), "folder": "data", "table": "data/fig3.xlsx"},
    )
    assert not res.get("isError"), res


@pytest.mark.parametrize(
    "args,code",
    [
        ({"table": "missing.xlsx"}, "data_not_found"),
        ({"table": "../../outside.xlsx"}, "data_not_found"),
        ({"table": "fig3.xlsx", "window": "nope"}, "propose_input_invalid"),
        ({"table": "fig3.xlsx", "sheet": "NoSuchSheet"}, "propose_input_invalid"),
    ],
)
def test_layout_refusals_have_stable_codes(tmp_path, args, code):
    proj = _xlsx_project(tmp_path)
    (tmp_path / "work" / "outside.xlsx").write_bytes((proj / "data" / "fig3.xlsx").read_bytes())
    res = _call(
        _srv(), "tavotto_data_layout", {"project_path": str(proj), "folder": "data", **args}
    )
    assert res["isError"] and res["structuredContent"]["code"] == code, res


def test_layout_follows_the_data_figure_switch(tmp_path, gate):  # noqa: F811 - 夹具
    proj = _xlsx_project(tmp_path)
    gate["on"] = False
    res = _call(_srv(), "tavotto_data_layout", {"project_path": str(proj), "table": "x.xlsx"})
    assert res["isError"]


# --------------------------------------------------------------------------- 宿主：点名读哪一块
@needs_worker
def test_reading_a_named_block_is_proposed_and_committed_from_that_block(tmp_path):
    proj = _xlsx_project(tmp_path)
    before = (proj / "data" / "fig3.xlsx").read_bytes()
    srv = _srv()
    res = _call(
        srv,
        "tavotto_data_propose",
        {
            "project_path": str(proj),
            "folder": "data",
            "table": "fig3.xlsx",
            "reading": {"sheet": "Raw", "region": "D3:E12", "header_row": 3},
            "include_thumbnails": False,
        },
    )
    assert not res.get("isError"), res
    view = res["structuredContent"]
    assert view["reading"] == {"applied": True}
    assert view["kind"] == "candidates", view
    used = {c for i in view["items"] for c in (i["values"].get("y") or [])}
    assert used == {"purity"}, "画的是点名那一块的数值列"
    done = _call(
        srv,
        "tavotto_data_commit",
        {"project_path": str(proj), "session": view["session"], "id": view["items"][0]["id"]},
    )
    assert not done.get("isError"), done
    out = done["structuredContent"]
    assert out["data_check"] in ("verified", "unverifiable"), out
    script = (proj / out["script"]).read_text(encoding="utf-8")
    assert "'D3:E12'" in script, "脚本照同一块读"
    assert (proj / "data" / "fig3.xlsx").read_bytes() == before


@needs_worker
def test_a_reading_that_does_not_check_out_is_ignored(tmp_path):
    proj = _xlsx_project(tmp_path)
    res = _call(
        _srv(),
        "tavotto_data_propose",
        {
            "project_path": str(proj),
            "folder": "data",
            "table": "fig3.xlsx",
            "reading": {"region": "H20:J30"},
            "include_thumbnails": False,
        },
    )
    assert not res.get("isError"), res
    view = res["structuredContent"]
    assert view["reading"]["applied"] is False and view["reading"]["code"] == "data_header_invalid"
    assert "没有用上" in res["content"][0]["text"]


@pytest.mark.parametrize(
    "extra",
    [
        {"reading": {"region": "D3:E12"}},  # 没有 table
        {"table": "fig3.xlsx", "reading": {"cols": "D:E"}},
        {"table": "fig3.xlsx", "reading": {"header_row": True}},
        {"table": "fig3.xlsx", "reading": "D3:E12"},
        {"table": "fig3.xlsx", "sheet": "Raw", "reading": {"sheet": "Other"}},
    ],
)
def test_a_malformed_reading_is_a_call_error(tmp_path, extra):
    proj = _xlsx_project(tmp_path)
    res = _call(
        _srv(), "tavotto_data_propose", {"project_path": str(proj), "folder": "data", **extra}
    )
    assert res["isError"]


# --------------------------------------------------------------------------- 评审：点名的表头行 / 块与整表读法不一致
def test_an_explicit_header_row_replaces_the_cached_profile_summary(tmp_path):
    """XLSX 的整表摘要读法不带表头行：点名了表头行就要按它重读并换掉缓存的摘要，不能悄悄沿用第 1 行。"""
    from tavotto.engine import ai_data_propose as prop

    folder = tmp_path / "d"
    folder.mkdir()
    rows = [["Group", "value"], ["a", 1], ["b", 2], ["Sample", "signal"], ["s1", 3.5], ["s2", 4.5]]
    make_xlsx(folder / "t.xlsx", {"Raw": rows})
    profile = adf.profile_folder(folder, {})
    assert any(t.path == "t.xlsx" for t in profile.tables)
    got = prop.with_explicit_table(profile, folder, "t.xlsx", "Raw", {"t.xlsx": 4})
    mine = [t for t in got.tables if t.path == "t.xlsx" and t.sheet == "Raw"]
    assert len(mine) == 1 and list(mine[0].summary.columns) == ["Sample", "signal"]


def test_a_valid_region_with_header_row_is_not_rejected_by_the_whole_sheet_profile(tmp_path):
    """两块并排、长短不一，整张工作表读不成一张表：点名其中一块并给表头行，照样按这一块读，不被整表失败拦下。"""
    from tavotto.engine import ai_data_propose as prop

    folder = tmp_path / "d"
    folder.mkdir()
    rows = [
        ["x", "y", None, "g", "v"],
        [1, 2, None, "a", 5],
        [2, 3, None, "b", 6],
        [3, 4, None, "c", 7],
        [4, 5],
        [5, 6],
    ]
    make_xlsx(folder / "t.xlsx", {"Raw": rows})
    hrows = {"t.xlsx": 1}
    folder_profile = adf.profile_folder(folder, hrows)
    got = prop.with_explicit_table(folder_profile, folder, "t.xlsx", "Raw", hrows, "D1:E4")
    mine = [t for t in got.tables if t.path == "t.xlsx"]
    assert len(mine) == 1 and list(mine[0].summary.columns) == ["g", "v"]


# --------------------------------------------------------------------------- 回执预算
def test_layout_of_a_sheet_with_many_blocks_stays_inside_the_budget(tmp_path):
    """条数随文件增长的字段有上限、省掉多少说得出；翻窗口能看到后面的块。"""
    proj = tmp_path / "work" / "proj"
    (proj / "data").mkdir(parents=True)
    name = "长" * 30
    rows = []
    for _ in range(1000):
        rows += [[name + str(j) for j in range(6)], [1, 2, 3, 4, 5, 6], []]
    make_xlsx(proj / "data" / "many.xlsx", {"Raw": rows})
    srv = _srv()
    args = {"project_path": str(proj), "folder": "data", "table": "many.xlsx"}

    res = _call(srv, "tavotto_data_layout", args)
    assert not res.get("isError"), res
    assert server._inspection_result_size(res) <= server.DATA_RESULT_BUDGET_BYTES
    out = res["structuredContent"]
    keep = server._LAYOUT_LIST_MAX["blocks"]
    assert len(out["blocks"]) == keep and out["more_blocks"] == 1000 - keep
    assert "elided" not in out, "收过之后不该再落到文字截断那一档"
    assert f"另有 {1000 - keep} 块" in res["content"][0]["text"]

    later = _call(srv, "tavotto_data_layout", {**args, "window": "A2701"})["structuredContent"]
    assert any(b["range"].startswith("A2701:") for b in later["blocks"])


def test_layout_trims_long_column_names_and_many_sheets():
    out = server._trim_layout(
        {
            "sheets": [{"name": f"s{i}", "hidden": False} for i in range(500)],
            "reading": {"ok": True, "columns": ["x" * 30000, "y"]},
        }
    )
    assert len(out["sheets"]) == server._LAYOUT_LIST_MAX["sheets"] and out["more_sheets"] == 400
    assert [len(c) for c in out["reading"]["columns"]] == [server._LAYOUT_NAME_CHARS, 1]
