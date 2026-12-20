"""发行档 Lab 不跑「前端与 Rust」，前提是合并组的 ci.yml 已经逐条跑过同一批命令。

维护者 2026-12-19 同意去掉这一步。前提要是不成立了（ci.yml 删掉、改名或不再在合并组跑），这里先红。
"""

from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml")

WORKFLOWS = Path(__file__).resolve().parent.parent / ".github" / "workflows"

# 命令（开头匹配） → ci.yml 里负责它的 job
COVERED_BY = {
    "pnpm lint": "frontend",
    "pnpm i18n:check": "frontend",
    "pnpm build": "frontend",
    "pnpm test --shard=": "frontend-test",
    "cargo fmt --check": "workerd",
    "cargo clippy --all-targets -- -D warnings": "workerd",
    "cargo test": "workerd",
}


def _jobs(name: str) -> dict:
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))["jobs"]


def uncovered(ci_jobs: dict) -> list[str]:
    missing = []
    for command, job_id in COVERED_BY.items():
        job = ci_jobs.get(job_id) or {}
        runs = [
            line.strip()
            for step in job.get("steps") or []
            # 带条件或允许失败的步骤不算数：它可能没跑，或红了也不拦
            if not step.get("if") and not step.get("continue-on-error")
            for line in (step.get("run") or "").splitlines()
        ]
        in_merge_group = "merge_group" in str(job.get("if") or "merge_group")
        if not in_merge_group or job.get("continue-on-error"):
            missing.append(command)
        elif not any(r == command or (command[-1] == "=" and r.startswith(command)) for r in runs):
            missing.append(command)
    return missing


def test_merge_group_still_runs_every_dropped_command():
    assert not uncovered(_jobs("ci.yml")), (
        "合并组不再跑这些命令，而发行档 Lab 已经不跑了：补回 ci.yml，或在 "
        f"_lab-qualification.yml 重新对 release 打开「前端与 Rust」：{uncovered(_jobs('ci.yml'))}"
    )


def test_only_the_release_and_main_tiers_skip_the_step():
    steps = _jobs("_lab-qualification.yml")["qualify"]["steps"]
    (step,) = [s for s in steps if str(s.get("name", "")).startswith("前端与 Rust")]
    assert step["if"] == "env.LAB_MODE == 'nightly' || env.LAB_MODE == 'weekly'"
    # 步骤里的命令变多了，上面的对照表也要跟着补
    run = step["run"]
    assert run.count("pnpm ") - run.count("pnpm install") == 4
    assert run.count("cargo ") == 3


@pytest.mark.parametrize("command", sorted(COVERED_BY))
def test_dropping_a_command_from_ci_is_reported(command):
    jobs = _jobs("ci.yml")
    job = jobs[COVERED_BY[command]]
    job["steps"] = [s for s in job["steps"] if command not in (s.get("run") or "")]
    assert command in uncovered(jobs)


def test_a_job_that_left_the_merge_group_is_reported():
    jobs = _jobs("ci.yml")
    jobs["workerd"]["if"] = "github.event_name == 'pull_request'"
    assert "cargo test" in uncovered(jobs)
