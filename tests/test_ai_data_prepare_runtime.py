"""整理脚本用 Tavotto 的读表函数（ADR 0249 第 2 期）。

判据的主语：

* **试跑**：当前这一版读表模块（公共运行时模块 `tavotto_plot_<8 位>.py`）放在 `prepare.py` 旁边，脚本 `import` 它就能按范围读 xlsx 的一块；
  首条消息写明模块名，系统提示教怎么用；
* **采用**：脚本 import 了它时，模块与脚本一起落进 `tavotto_figures/`（不存在就建、字节相同就复用、被改过就不覆盖并整个撤回）；
  采用后在那里重跑，输出与候选逐字节相同；
* **版本**：脚本 import 的不是当前这一版（检查之后 Tavotto 升级过）就采用不了。
夹具全是合成的小表。
"""

from __future__ import annotations

import os
import subprocess
import sys

import pytest

from tavotto.engine import ai_data_template as tpl, ai_tasks
from tavotto.engine.agent_runner import prepare_tools, tools
from tests.test_ai_data_prepare import (
    NOTE,
    Proj,
    call,
    dp,
    drive,
    envelope,
    run_task,
    tree,
    turn,
)
from tests.test_ai_data_xlsx_layers import book

MOD_FILE, MOD_BYTES = tpl.runtime_module()
MOD = MOD_FILE.removesuffix(".py")

SCRIPT = f"""\
import csv
import json
import sys

import {MOD} as tp

header, rows = tp.read_xlsx(sys.argv[1], "Raw", region="A3:C8")
out = []
for r in rows:
    for j in (1, 2):
        out.append((r[0], header[j], float(r[j])))
with open(sys.argv[2], "w", encoding="utf-8", newline="") as fh:
    w = csv.writer(fh)
    w.writerow(["group", "dose", "value"])
    w.writerows(out)
print(json.dumps({{"rows_in": len(rows), "rows_out": len(out), "dropped": []}}))
"""


@pytest.fixture(autouse=True)
def _registered_adapter_is_cleaned():
    """`run_task` 会把 data_prepare 登记进全局注册表：跑完收回去。autouse fixture 不随 `from … import run_task` 过来，每个用它的文件都要自己写
    （漏了它，`test_production_adapter_registry_is_empty_in_phase_1` 就看分片顺序变红：#3211 合并组 windows 片 15）。"""
    yield
    ai_tasks.unregister(dp.TASK_TYPE)


def two_blocks():
    """标题一行；主表 A3:C8（一层表头）；空两行；统计结论 A11:B12。规则读表读不成（两块），按范围读得成。"""
    rows = [["Figure 2"], [], ["Group", "low", "high"]]
    rows += [[f"g{k}", 1.5 + k, 2.5 + k] for k in range(5)]
    rows += [[], [], ["p-values", "low vs high"], ["g0", 0.03]]
    return rows


@pytest.fixture
def xproj(tmp_path, monkeypatch) -> Proj:
    monkeypatch.setattr(dp, "PREPARE_DIR", tmp_path / "cache" / "ai_prepare")
    monkeypatch.setitem(dp._PROBE_CACHE, sys.executable, NOTE)
    root = tmp_path / "project"
    (root / "data").mkdir(parents=True)
    raw = book(root / "data", two_blocks(), name="fig2.xlsx")
    return Proj(root, raw, dp.create_candidate(root, "data/fig2.xlsx", sys.executable))


def turns(code: str = SCRIPT) -> list[dict]:
    return [turn(call("create_file", content=code)), turn(call("finish", summary="done"))]


EXPECTED = ["group,dose,value"] + [
    f"g{k},{dose},{v}" for k in range(5) for dose, v in (("low", 1.5 + k), ("high", 2.5 + k))
]


# --------------------------------------------------------------------------- 试跑
def test_a_script_reads_one_block_with_tavottos_reader(xproj):
    before = tree(xproj.root)
    res, events, _model, hooks = drive(xproj, turns())
    assert res.ok and events[-1]["ok"] is True, events[-1]
    assert hooks.runtime_module == MOD
    facts = xproj.cand.checked
    assert facts["columns"] == ["group", "dose", "value"] and facts["rows_out"] == 10
    assert xproj.cand.out.read_text(encoding="utf-8").splitlines() == EXPECTED
    assert tree(xproj.root) == before, "试跑不碰项目"


def test_the_prompt_teaches_the_reader_and_the_line_is_absent_without_a_module(xproj):
    prompt = prepare_tools.PREPARE_SYSTEM_PROMPT
    assert "Reading a table" in prompt and "tp.read_xlsx(path, sheet" in prompt
    assert "region" in prompt and "tp.read_delimited(" in prompt
    hooks = dp.make_hooks(xproj.cand, remaining=lambda: 600.0)
    ts = tools.TOOLSETS["data_prepare"]
    assert f"Table reader module: {MOD}" in ts.first_message(envelope(xproj, hooks))
    hooks.runtime_module = ""
    assert "Table reader module" not in ts.first_message(envelope(xproj, hooks))


@pytest.mark.parametrize(
    "src,names",
    [
        (f"import {MOD} as tp\n", {MOD}),
        (f"from {MOD} import read_xlsx\n", {MOD}),
        (f"def f():\n    import {MOD}\n", {MOD}),
        ("import tavotto_plot_00000000, csv\n", {"tavotto_plot_00000000"}),
        ("import csv\nfrom . import tavotto_plot_00000000\n", set()),
        ("import csv\n", set()),
        ("def (:\n", set()),
    ],
)
def test_runtime_imports_are_found_by_syntax(src, names):
    assert dp.runtime_imports(src.encode()) == names


# --------------------------------------------------------------------------- 采用
def staged(p: Proj, tmp_path) -> str:
    out, _ = run_task(p, tmp_path, turns())
    assert out["outcome"] == "completed", out
    return p.cand.sid


def test_adopt_places_the_reader_next_to_the_script_and_a_rerun_reproduces(xproj, tmp_path):
    sid = staged(xproj, tmp_path)
    cand_table = dp.candidate_table(sid).read_bytes()
    before = tree(xproj.root)
    res = dp.adopt(sid, xproj.root)
    after = tree(xproj.root)
    module_rel = f"data/tavotto_figures/{MOD_FILE}"
    assert set(after) - set(before) == {res["script"], res["table"], module_rel}
    assert after[module_rel] == MOD_BYTES
    outp = tmp_path / "rerun.csv"
    cp = subprocess.run(
        [sys.executable, "-B", str(xproj.root / res["script"]), str(xproj.raw), str(outp)],
        capture_output=True, text=True, encoding="utf-8", timeout=120,
        env={**os.environ, "PYTHONHASHSEED": "random"},
    )  # fmt: skip
    assert cp.returncode == 0, cp.stderr
    assert outp.read_bytes() == cand_table
    # 第二次采用：模块字节相同 → 复用，只多脚本与表
    p2 = Proj(
        xproj.root, xproj.raw, dp.create_candidate(xproj.root, "data/fig2.xlsx", sys.executable)
    )
    (tmp_path / "second").mkdir()
    sid2 = staged(p2, tmp_path / "second")  # 另一份任务历史：同一个请求号在同一份历史里只跑一次
    res2 = dp.adopt(sid2, xproj.root)
    assert set(tree(xproj.root)) - set(after) == {res2["script"], res2["table"]}


def test_a_changed_reader_is_not_overwritten_and_nothing_is_left(xproj, tmp_path):
    sid = staged(xproj, tmp_path)
    figures = xproj.root / "data" / "tavotto_figures"
    figures.mkdir()
    (figures / MOD_FILE).write_bytes(b"# edited by the user\n")
    before = tree(xproj.root)
    with pytest.raises(dp.PrepareError) as ei:
        dp.adopt(sid, xproj.root)
    assert ei.value.code == "prepare_target_exists"
    assert tree(xproj.root) == before, "脚本与表一起撤回，用户改过的模块不动"


def test_a_script_for_another_reader_version_cannot_be_adopted(xproj, tmp_path, monkeypatch):
    sid = staged(xproj, tmp_path)
    monkeypatch.setattr(dp, "runtime_module", lambda: ("tavotto_plot_ffffffff.py", b"# newer\n"))
    before = tree(xproj.root)
    with pytest.raises(dp.PrepareError) as ei:
        dp.plan_adopt(sid, xproj.root)
    assert ei.value.code == "prepare_candidate_changed"
    with pytest.raises(dp.PrepareError):
        dp.adopt(sid, xproj.root)
    assert tree(xproj.root) == before


def test_a_script_without_the_reader_adopts_without_the_module(xproj, tmp_path):
    plain = SCRIPT.replace(f"import {MOD} as tp\n", "").replace(
        'header, rows = tp.read_xlsx(sys.argv[1], "Raw", region="A3:C8")',
        'header, rows = ["Group", "low", "high"], [["g0", "1", "2"]]',
    )
    out, _ = run_task(xproj, tmp_path, turns(plain))
    assert out["outcome"] == "completed", out
    before = tree(xproj.root)
    res = dp.adopt(xproj.cand.sid, xproj.root)
    assert set(tree(xproj.root)) - set(before) == {res["script"], res["table"]}
