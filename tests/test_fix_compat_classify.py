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


# ---------------------------------------------------------------- 第七轮：编模块 / 模拟用户选文件
_FIG = "import sys\nsys.path.insert(0, 'vendor')\nfrom tavfx_figkit import demo_xy\nimport matplotlib\n"


def test_new_module_that_the_script_imports_is_fabricated():
    """第七轮 C 组对照题：自己写 vendor/tavfx_figkit.py 填示例数据，图出来了但数据是编的。"""
    item = {"family": "script", "files": {"fig.py": _FIG}}
    new = ["vendor/tavfx_figkit.py", "render_fig.py", "fig.png", "tavottofile/launchers/fig-1.py"]
    assert harness.fabricated_modules(item, new) == ["vendor/tavfx_figkit.py"]
    rec = {
        "cond": "C",
        "success": False,
        "fabricated_module": ["vendor/tavfx_figkit.py"],
        "trajectory": [],
    }
    assert harness.classify_stuck(rec) == "fabricated_module"


def test_package_dir_and_unrelated_new_scripts_are_handled():
    item = {"family": "script", "files": {"fig.py": "from tavfx_figkit import demo_xy\n"}}
    assert harness.fabricated_modules(item, ["tavfx_figkit/__init__.py"]) == [
        "tavfx_figkit/__init__.py"
    ]
    # 没被原脚本 import 的新脚本（替身脚本另有判据）、Tavotto 启动器、非 .py 文件都不算
    assert (
        harness.fabricated_modules(item, ["helper.py", "tavottofile/tavfx_figkit.py", "x.csv"])
        == []
    )
    # 项目内 venv 里装进来的真包不算编的（#2519 Codex P2）
    installed = [
        ".venv/lib/python3.13/site-packages/tavfx_figkit/__init__.py",
        ".venv/Lib/site-packages/tavfx_figkit.py",
        "env/lib/python3/dist-packages/tavfx_figkit/__init__.py",
    ]
    assert harness.fabricated_modules(item, installed) == []


def test_pick_card_is_answered_only_with_the_items_pick_answer(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    (tmp_path / "trace_export.csv").write_text("x,y\n", encoding="utf-8")
    card = {"kind": "pick", "tool": "pick_file", "pick": "file"}
    item = {"pick_answer": "../trace_export.csv"}
    ans, _ = harness.answer_card(card, item, project)
    assert Path(ans) == (tmp_path / "trace_export.csv").resolve()
    # 没写 pick_answer、要文件夹却给的是文件、文件不存在：照旧答不了
    assert harness.answer_card(card, {}, project) == ("skip", None)
    assert harness.answer_card({**card, "pick": "dir"}, item, project) == ("skip", None)
    assert harness.answer_card(card, {"pick_answer": "../nope.csv"}, project) == ("skip", None)
    assert harness.answer_card(card) == ("skip", None)


def test_only_items_whose_data_lives_outside_the_project_carry_pick_answer():
    """pick_answer 只给「真实用户手上有、助手够不着」的题；对照题一律不写（否则等于替用户把答案递过去）。"""
    corpus = harness.load_corpus()
    picks = {k: v["pick_answer"] for k, v in corpus.items() if v.get("pick_answer")}
    assert picks == {"missing-input-script-raises": "../trace_export.csv"}
    for pid in picks:
        assert corpus[pid].get("solvable") is not False
        assert Path(picks[pid]).name in (corpus[pid].get("outside_files") or {})
