"""整理 agent 只交「读哪一块」、不写脚本（ADR 0249 第 3 期，`finish(reading=…)`）。

判据的主语：

* **写出来的表**：就是规则读表按这一块读出的表（列名、行数、单位行、几层表头都一样），逐行原样；
* **契约不变**：脚本由 Tavotto 写，之后的检查 / 采用 / 重跑与模型自己写的脚本是同一条路；
* **读不成**：回稳定码，已有的脚本不动、不占检查次数。
夹具全是合成的小表。
"""

from __future__ import annotations

import os
import subprocess
import sys

import pytest

from tavotto.engine import ai_data_figure as adf, ai_data_prepare_reading as rd
from tavotto.engine.agent_runner import prepare_tools, tools
from tests.test_ai_data_prepare import NOTE, Proj, call, dp, drive, envelope, run_task, tree, turn
from tests.test_ai_data_prepare_runtime import MOD, MOD_FILE, two_blocks
from tests.test_ai_data_xlsx_layers import book

MAIN = ["Group,low,high"] + [f"g{k},{1.5 + k},{2.5 + k}" for k in range(5)]


def project(tmp_path, monkeypatch, rows, merges=(), name="fig2.xlsx") -> Proj:
    monkeypatch.setattr(dp, "PREPARE_DIR", tmp_path / "cache" / "ai_prepare")
    monkeypatch.setitem(dp._PROBE_CACHE, sys.executable, NOTE)
    root = tmp_path / "project"
    (root / "data").mkdir(parents=True)
    if name.endswith(".xlsx"):
        raw = book(root / "data", rows, merges, name=name)
    else:
        raw = root / "data" / name
        raw.write_text(rows, encoding="utf-8")
    return Proj(root, raw, dp.create_candidate(root, f"data/{name}", sys.executable))


@pytest.fixture
def xproj(tmp_path, monkeypatch) -> Proj:
    return project(tmp_path, monkeypatch, two_blocks())


def finish(**reading) -> list[dict]:
    return [turn(call("finish", summary="done", reading=reading))]


def lines(p: Proj) -> list[str]:
    return p.cand.out.read_text(encoding="utf-8").splitlines()


def session(p: Proj):
    hooks = dp.make_hooks(p.cand, remaining=lambda: 600.0)
    return {t.name: t for t in tools.TOOLSETS["data_prepare"].tools(envelope(p, hooks))}, hooks


# --------------------------------------------------------------------------- 写出来的表
def test_finish_with_a_reading_writes_the_block_without_a_script(xproj):
    before = tree(xproj.root)
    res, events, _model, _hooks = drive(xproj, finish(sheet="Raw", region="A3:C8"))
    assert res.ok and events[-1]["ok"] is True, events[-1]
    assert lines(xproj) == MAIN
    facts = xproj.cand.checked
    assert facts["report"] == {"rows_in": 5, "rows_out": 5, "dropped": []}
    assert facts["accounting"] == "reconciled" and facts["determinism"] == "full"
    script = xproj.cand.script.read_text(encoding="utf-8")
    assert f"from {MOD} import read_xlsx" in script and "'A3:C8'" in script
    assert str(xproj.root) not in script
    assert tree(xproj.root) == before, "不碰项目"


def test_group_names_written_once_are_written_out(tmp_path, monkeypatch):
    """组名只写在每组第一行：写出来的 CSV 每一行都有组名（与规则读表补的是同一份）。"""
    rows = [["Group", "Time", "OD"]]
    rows += [
        [g if t == 0 else None, t, t + k] for k, g in enumerate(("WT", "KO")) for t in range(4)
    ]
    p = project(tmp_path, monkeypatch, rows)
    res, events, _model, _hooks = drive(p, finish(region="A1:C9"))
    assert res.ok and events[-1]["ok"] is True, events[-1]
    assert [ln.split(",")[0] for ln in lines(p)] == ["Group", *["WT"] * 4, *["KO"] * 4]


def test_a_header_row_inside_the_region_is_used(xproj):
    res, *_ = drive(xproj, finish(region="A1:C8", header_row=3))
    assert res.ok and lines(xproj) == MAIN


def test_layered_headers_and_units_survive_and_match_the_rule_reader(tmp_path, monkeypatch):
    layered = [["", "Control", "", "Treated", ""], ["Time", "r1", "r2", "r1", "r2"]]
    layered += [[t, 1.0 + t, 1.1 + t, 2.0 + t, 2.2 + t] for t in range(6)]
    p = project(tmp_path / "a", monkeypatch, layered, ("B1:C1", "D1:E1"))
    want = adf.inspect_data_source(p.raw, "Raw", v2=True, region="A1:E8")
    assert want.header_layers is not None
    res, *_ = drive(p, finish(region="A1:E8"))
    assert res.ok
    got = adf.inspect_data_source(p.cand.out, v2=True)
    assert (got.columns, got.rows) == (want.columns, want.rows)

    units = [["note"], [], ["time", "signal"], ["min", "a.u."]] + [[t, t * 1.5] for t in range(6)]
    p = project(tmp_path / "b", monkeypatch, units)
    want = adf.inspect_data_source(p.raw, "Raw", v2=True, region="A3:B10")
    assert want.units_row
    res, *_ = drive(p, finish(region="A3:B10"))
    assert res.ok
    got = adf.inspect_data_source(p.cand.out, v2=True)
    assert got.units_row and got.col_units == want.col_units != {} and got.rows == want.rows


def test_awkward_sheet_and_cell_texts_stay_literal(tmp_path, monkeypatch):
    rows = [["na{me}", 'a "b", c'], ["x{0}", 1], ["y'z", 2], ["=1+1", 3]]
    p = project(tmp_path, monkeypatch, rows)
    res, events, *_ = drive(p, finish(region="A1:B4"))
    assert res.ok, events[-1]
    got = adf.inspect_data_source(p.cand.out, v2=True)
    assert got.columns == rows[0] and [r[0] for r in got.rows] == ["x{0}", "y'z", "=1+1"]


def test_plot_is_still_taken_from_the_same_call(xproj):
    t = turn(
        call(
            "finish",
            summary="done",
            reading={"region": "A3:C8"},
            plot={"x": "Group", "y": ["low", "high"]},
        )
    )
    res, *_ = drive(xproj, [t])
    assert res.ok and xproj.cand.extras["suggested"] == {"y": ["low", "high"], "x": "Group"}


# --------------------------------------------------------------------------- 采用
def test_adopt_and_rerun_work_as_for_a_written_script(xproj, tmp_path):
    out, _ = run_task(xproj, tmp_path, finish(region="A3:C8"))
    assert out["outcome"] == "completed", out
    table = dp.candidate_table(xproj.cand.sid).read_bytes()
    before = tree(xproj.root)
    res = dp.adopt(xproj.cand.sid, xproj.root)
    module_rel = f"data/tavotto_figures/{MOD_FILE}"
    assert set(tree(xproj.root)) - set(before) == {res["script"], res["table"], module_rel}
    outp = tmp_path / "rerun.csv"
    cp = subprocess.run(
        [sys.executable, "-B", str(xproj.root / res["script"]), str(xproj.raw), str(outp)],
        capture_output=True, text=True, encoding="utf-8", timeout=120,
        env={**os.environ, "PYTHONHASHSEED": "random"},
    )  # fmt: skip
    assert cp.returncode == 0, cp.stderr
    assert outp.read_bytes() == table


# --------------------------------------------------------------------------- 读不成
@pytest.mark.parametrize(
    ("reading", "code"),
    [
        ({"region": "H20:J30"}, "data_header_invalid"),
        ({"region": "A3:C8", "header_row": 11}, "data_header_row_invalid"),
        ({"region": "nope"}, "data_header_invalid"),
        ({"region": 3}, "bad_arguments"),
        ({"header_row": True}, "bad_arguments"),
        ({"header_row": 0}, "bad_arguments"),
        ({"sheet": ""}, "bad_arguments"),
        ({"layers": 2}, "bad_arguments"),
        ({}, "bad_arguments"),
        ("A3:C8", "bad_arguments"),
    ],
)
def test_a_bad_reading_changes_nothing_and_costs_no_check(xproj, reading, code):
    tm, hooks = session(xproj)
    assert not tm["create_file"].handler({"content": "print('mine')\n"}).is_error
    res = tm["finish"].handler({"summary": "x", "reading": reading})
    assert res.is_error and res.code == code and not res.completed
    assert xproj.cand.script.read_text(encoding="utf-8") == "print('mine')\n"
    assert hooks.extras["usage"]()["checks_run"] == 0


def test_an_unknown_sheet_is_refused(xproj):
    with pytest.raises(rd.ReadingError):
        rd.build(str(xproj.raw), {"sheet": "Missing"}, MOD)


def test_text_tables_have_no_blocks(tmp_path, monkeypatch):
    p = project(tmp_path, monkeypatch, "a,b\n1,2\n3,4\n", name="t.csv")
    tm, _ = session(p)
    res = tm["finish"].handler({"reading": {"region": "A1:B3"}})
    assert res.is_error and res.code == "reading_not_xlsx" and not p.cand.script.exists()


def test_a_changed_file_is_refused_before_anything_is_written(xproj):
    tm, _ = session(xproj)
    xproj.raw.write_bytes(xproj.raw.read_bytes() + b"\0")
    res = tm["finish"].handler({"reading": {"region": "A3:C8"}})
    assert res.is_error and res.code == "source_changed" and not xproj.cand.script.exists()


def test_a_block_that_fails_the_check_can_be_replaced_by_another_reading(xproj):
    """没有数值列的块读得成、过不了检查：说明脚本现在是哪一份，换一块再来就行。"""
    tm, hooks = session(xproj)
    res = tm["finish"].handler({"reading": {"region": "A3:A8"}})
    assert not res.completed and "no_numeric_column" in res.content
    assert "another `reading`" in res.content and res.mutated
    assert hooks.extras["usage"]()["checks_run"] == 1
    assert tm["finish"].handler({"reading": {"region": "A3:C8"}}).completed
    assert lines(xproj) == MAIN


def test_no_checks_left_keeps_the_script(xproj):
    tm, _ = session(xproj)
    tm["create_file"].handler({"content": "print('mine')\n"})
    for _ in range(prepare_tools.MAX_CHECKS):
        tm["check"].handler({})
    res = tm["finish"].handler({"reading": {"region": "A3:C8"}})
    assert res.code == "check_budget" and not res.mutated and "now holds" not in res.content
    assert xproj.cand.script.read_text(encoding="utf-8") == "print('mine')\n"


def test_a_table_that_reads_back_differently_is_not_accepted(xproj, monkeypatch):
    real = rd.build

    def other(*a):
        made = real(*a)
        return rd.ReadingScript(made.script, ("Group", "low", "other"), made.rows)

    monkeypatch.setattr(rd, "build", other)
    tm, _ = session(xproj)
    res = tm["finish"].handler({"reading": {"region": "A3:C8"}})
    assert not res.completed and "reading_changed" in res.content
    # 模型改过脚本之后，这条只管「照读法写的那一份」的判据不再适用
    script = xproj.cand.script.read_text(encoding="utf-8")
    tm["create_file"].handler({"content": script + "# changed\n"})
    # 改过之后最后一行仍是报告：注释不影响输出
    assert tm["finish"].handler({"summary": "ok"}).completed


def test_the_model_is_told_about_it(xproj):
    tm, hooks = session(xproj)
    props = tm["finish"].schema["properties"]["reading"]
    assert set(props["properties"]) == rd.READING_KEYS and props["additionalProperties"] is False
    assert "call finish with `reading`" in prepare_tools.PREPARE_SYSTEM_PROMPT
    hooks.script_from_reading = None
    res = tm["finish"].handler({"reading": {"region": "A3:C8"}})
    assert res.is_error and not xproj.cand.script.exists()
