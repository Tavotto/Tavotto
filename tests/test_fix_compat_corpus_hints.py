"""评测题库 × 失败提示（ADR 0197 第 3 层·离线）：未修前还失败的每道题，都要拿到一条点名正确工具的提示。

不叫模型、不起 sidecar。量的是**实测**结局：`results/` 里最近一轮 `baseline.jsonl` 的 `before`（真 sidecar 跑出来的
未修前结局，`harness.py run baseline` / `probe` 产出）。题库 `hint: {code, trace?, tool}` 必须与之对上：
实测还失败的题都要写，`code` 就是实测的结局码；实测已经出图（产品自己修好了、不用 AI）的题不写。
产品换了结局码，下一轮 baseline 一跑就和题库对不上；提示表漏了某个形状，这里直接红。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from tavotto.engine.fixtools import REGISTRY, hints

EVAL = Path(__file__).resolve().parents[1] / "scripts" / "eval" / "fix_compat"
_ALL = json.loads((EVAL / "corpus.json").read_text(encoding="utf-8"))
#: 环境故障家族（ADR 0221 §六）的「未修前」不是一次准备会话的结局，而是一键安装的稳定错误码（`fault.expect`），
#: 且要联网建受管环境，不在 baseline.jsonl 的口径里——它们由 test_dev_fault_injection.py 看护
CORPUS = {cid: case for cid, case in _ALL.items() if case.get("family") != "environment"}
CASES = {cid: case["hint"] for cid, case in CORPUS.items() if "hint" in case}


def _latest_baseline() -> tuple[str, dict[str, dict]]:
    """最近一轮（目录名以日期开头，按名排序取最后）的 baseline：题 → 未修前的实测摘要。"""
    runs = sorted(p for p in EVAL.glob("results/20*/baseline.jsonl"))
    assert runs, "results/ 下没有带日期的 baseline.jsonl"
    # 只跑环境题的一轮（如 12-03 的 R 题首轮）没有脚本兼容题，不算这里的「最近一轮」：往前找
    for run in reversed(runs):
        rows = [json.loads(line) for line in run.read_text(encoding="utf-8").splitlines() if line]
        # 环境题（`harness.py run baseline` 从 12-01 起也跑它们）不在这里的口径里，见 CORPUS 上方说明
        before = {
            r["id"]: r.get("before") or {}
            for r in rows
            if (_ALL.get(r["id"]) or {}).get("family") != "environment"
        }
        if before:
            return run.parent.name, before
    raise AssertionError("results/ 下没有含脚本兼容题的 baseline.jsonl")


def test_expectations_match_the_latest_measured_outcomes():
    run, before = _latest_baseline()
    assert set(before) == set(CORPUS), f"{run}：baseline 的题与题库不一致"
    still_failing = {cid for cid, b in before.items() if b.get("phase") != "completed"}
    assert set(CASES) == still_failing, (
        f"{run}：实测还失败的题 {sorted(still_failing)}，题库写了期望的题 {sorted(CASES)}"
    )
    for cid in CASES:
        assert CASES[cid]["code"] == before[cid].get("outcome_code"), (cid, run, before[cid])


@pytest.mark.parametrize("cid", sorted(CASES))
def test_the_failure_before_the_fix_gets_a_hint_naming_the_fixing_tool(cid):
    spec = CASES[cid]
    shape = hints.shape_of(spec["code"], spec.get("trace", ""))
    got = hints.hint_for(shape, lambda _name: True)
    if spec["tool"] is None:
        # 对照题：没有「修好它的工具」（不改脚本就没有出路），提示表有没有这个形状都不要求
        assert CORPUS[cid].get("solvable") is False, (
            f"{cid}: 只有 solvable=false 的对照题才可以写 tool: null"
        )
        return
    assert spec["tool"] in REGISTRY, spec["tool"]
    if spec.get("no_product_hint"):
        # 已知缺口：实测还失败、有工具能修，但提示表里这个形状还没有提示。写明缺口，等产品补了提示
        # 这里会红，提醒把 no_product_hint 去掉（不让缺口悄悄变成永久豁免）
        assert got is None, f"{cid}: 形状 {shape!r} 已经有提示了，去掉题库里的 no_product_hint"
        return
    assert got is not None, f"{cid}: 形状 {shape!r} 没有提示"
    assert re.search(rf"\b{re.escape(spec['tool'])}\b", got[1]), (cid, got)
