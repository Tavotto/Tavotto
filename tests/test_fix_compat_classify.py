"""评测 harness 的卡点分类：沙盒 / 审批拒绝单独记，不吞掉同一层 `Rejected(...)` 壳里的别的错误（#2494 Codex P2）。"""

from __future__ import annotations

import sys
from pathlib import Path

EVAL = Path(__file__).resolve().parents[1] / "scripts" / "eval" / "fix_compat"
sys.path.insert(0, str(EVAL))

import harness  # noqa: E402

# 第六轮 Codex 原样（路径换占位）：命令安全策略拒了 rm -rf
DENIED = (
    "2026-12-01T23:23:55Z ERROR codex_core::tools::router: error=exec_command failed: CreateProcess { message: "
    "\"Rejected(\\\"`/bin/zsh -lc 'cp -R <TMP> ./x\\\\nrm -rf x/__pycache__'` rejected: rm -f style commands are "
    'not permitted. Use a safer approach\\")" }'
)
# 第五轮 Codex 原样：同一层壳，实际是找不到可执行文件 / 工作目录
NOT_DENIED = (
    'error=exec_command failed: CreateProcess { message: "Rejected(\\"Failed to create unified exec process: '
    'No such file or directory (os error 2)\\")" }'
)


def _rec(errors):
    return {"cond": "C", "success": False, "agent_errors": errors, "trajectory": []}


def test_policy_rejection_is_sandbox_denied():
    assert harness.classify_stuck(_rec([DENIED])) == "sandbox_denied"
    assert harness.classify_stuck(
        _rec(["MCP tool call requires approval, but approval policy is never"])
    ) == ("sandbox_denied")


def test_other_errors_in_the_same_wrapper_stay_model_error():
    assert harness.classify_stuck(_rec([NOT_DENIED])) == "model_error"
    assert harness.classify_stuck(_rec([DENIED, NOT_DENIED])) == "model_error"


def test_report_subcommand_reads_eval_results_and_exits_zero(tmp_path):
    """`harness.py report` 真从命令行调：读 EVAL_RESULTS 那一轮、退出 0（#2500 Codex P1：曾因 `report` 留在 argv 里退出 2）。"""
    import json
    import os
    import subprocess

    res = tmp_path / "results"
    res.mkdir()
    row = {
        "id": "argv-unpack",
        "family": "script-args",
        "cond": "A",
        "rep": 1,
        "success": True,
        "stuck": "none",
    }
    (res / "A.jsonl").write_text(json.dumps(row) + "\n", encoding="utf-8")
    env = {**os.environ, "EVAL_RESULTS": str(res)}
    out = subprocess.run(
        [sys.executable, str(EVAL / "harness.py"), "report"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=120,
    )
    assert out.returncode == 0, out.stderr
    assert "argv-unpack" in out.stdout
