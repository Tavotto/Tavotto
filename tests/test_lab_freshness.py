"""Lab 检查的新鲜度门禁（issue #287）：判据、72 小时边界，以及 workflow 的形状。

盯的事故：旧的 lab/main 200 个 main 提交 0 个成功而没有任何红灯。
不用 PyYAML（不在 `.venv` 里，importorskip 会让整个模块静默跳过——那正是空门禁）。
"""

from __future__ import annotations

import datetime as _dt
import importlib.util
import json
import re
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "check_lab_freshness.py"
WORKFLOWS = ROOT / ".github" / "workflows"
LAB_CI = WORKFLOWS / "lab-ci.yml"
FRESH = WORKFLOWS / "lab-freshness.yml"
NIGHTLY = WORKFLOWS / "nightly.yml"

if not SCRIPT.is_file():
    pytest.skip("没有 scripts/（wheel/sdist 里不含 CI 脚本）", allow_module_level=True)


def _load():
    spec = importlib.util.spec_from_file_location("check_lab_freshness", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


checker = _load()
NOW = _dt.datetime(2026, 12, 12, 12, 0, tzinfo=_dt.timezone.utc)


def _job(hours_ago: float, conclusion: str | None = "success", name: str = "Lab checks") -> dict:
    ts = NOW - _dt.timedelta(hours=hours_ago)
    return {
        "name": name,
        "conclusion": conclusion,
        "completed_at": ts.strftime("%Y-%m-%dT%H:%M:%SZ") if conclusion else None,
    }


def test_recent_success_is_ok():
    status, age, _ = checker.evaluate([_job(5)], 3, NOW)
    assert status == checker.OK and age == pytest.approx(5, abs=0.01)


def test_boundary_is_72_hours():
    assert checker.evaluate([_job(71.9)], 3, NOW)[0] == checker.OK
    assert checker.evaluate([_job(72.1)], 3, NOW)[0] == checker.STALE


def test_only_success_counts():
    jobs = [_job(1, c) for c in ("failure", "cancelled", "skipped", None)]
    assert checker.evaluate(jobs, 5, NOW)[0] == checker.NO_SUCCESS


def test_other_jobs_do_not_count():
    """单独一项的绿、夜跑里别的 job 的绿，都不能替汇总作证。"""
    jobs = [_job(1, name="lab-checks (golden)"), _job(1, name="windows-install")]
    assert checker.evaluate(jobs, 5, NOW)[0] == checker.NO_SUCCESS


def test_newest_success_wins_over_older_ones():
    status, age, _ = checker.evaluate([_job(100), _job(10), _job(200)], 5, NOW)
    assert status == checker.OK and age == pytest.approx(10, abs=0.01)


def test_no_runs_at_all_is_its_own_answer():
    assert checker.evaluate([], 0, NOW)[0] == checker.NO_DATA


def test_cli_exit_codes(tmp_path, capsys):
    f = tmp_path / "s.json"
    now = NOW.strftime("%Y-%m-%dT%H:%M:%SZ")
    for jobs, seen, code in (([_job(80)], 3, 1), ([], 3, 1), ([], 0, 1), ([_job(8)], 3, 0)):
        f.write_text(json.dumps({"runs_seen": seen, "jobs": jobs}), encoding="utf-8")
        assert checker.main(["--jobs-json", str(f), "--now", now]) == code
        assert ("::error" in capsys.readouterr().out) == bool(code)


def _fake_api(monkeypatch, runs):
    """runs：新到旧的 (id, 创建时刻, jobs)。按 branch / created 回放 GitHub 的过滤。"""
    calls = []

    def get(url, token):
        calls.append(url)
        u = urlparse(url)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if u.path.endswith("/jobs"):
            return {"jobs": next(r[2] for r in runs if str(r[0]) == u.path.split("/")[-2])}
        assert u.path.endswith("/actions/workflows/nightly.yml/runs")
        assert q["branch"] == "main", "别的分支上的手动夜跑不能替 main 作证"
        assert q["created"].startswith(">=")
        since = checker._parse(q["created"][2:])
        return {"workflow_runs": [{"id": r[0]} for r in runs if r[1] >= since]}

    monkeypatch.setattr(checker, "_get", get)
    return calls


def _ago(hours: float) -> _dt.datetime:
    return NOW - _dt.timedelta(hours=hours)


def test_looks_past_red_nights_and_stops_at_the_first_green(monkeypatch):
    runs = [
        (1, _ago(18), [_job(17, "failure")]),
        (2, _ago(42), [_job(41)]),
        (3, _ago(66), [_job(65)]),
    ]
    calls = _fake_api(monkeypatch, runs)
    jobs, seen = checker.fetch_jobs(None, NOW)
    assert seen == 2 and len(calls) == 3
    assert checker.evaluate(jobs, seen, NOW)[0] == checker.OK


def test_a_run_created_just_before_the_window_still_counts(monkeypatch):
    """run 73 小时前创建、汇总 71 小时前才完成：仍在窗口内。"""
    _fake_api(monkeypatch, [(1, _ago(73), [_job(71)])])
    jobs, seen = checker.fetch_jobs(None, NOW)
    assert checker.evaluate(jobs, seen, NOW)[0] == checker.OK


def test_no_recent_runs_is_red(monkeypatch):
    _fake_api(monkeypatch, [(1, _ago(200), [_job(199)])])
    jobs, seen = checker.fetch_jobs(None, NOW)
    assert checker.evaluate(jobs, seen, NOW)[0] == checker.NO_DATA


def _code(path: Path) -> str:
    return "\n".join(
        ln
        for ln in path.read_text(encoding="utf-8").splitlines()
        if not ln.lstrip().startswith("#")
    )


def _nightly_job(name: str) -> str:
    found = re.search(rf"(?ms)^  {re.escape(name)}:\n(.*?)(?=^  \S|\Z)", _code(NIGHTLY))
    assert found, f"nightly.yml 里没有 {name}"
    return found.group(1)


CHECKS = {
    "slow": "pytest -m slow",
    "sequences": "tests/test_override_sequences.py",
    "package-upgrade": 'scripts/ci/upgrade_acceptance.py --candidate "${WHEELS[0]}"',
    "golden": "scripts/ci/visual_regression.py",
    "compat": "compat_matrix.py --all --fidelity --browser --gate nightly",
    "soak": 'soak.py --python "$PY" --iterations 500',
}


def test_nightly_runs_all_six_checks():
    job = _nightly_job("lab-checks")
    (listed,) = re.findall(r"(?m)^        check: \[(.+)\]$", job)
    assert [c.strip() for c in listed.split(",")] == list(CHECKS)
    for name, command in CHECKS.items():
        branch = re.search(rf"(?ms)^            {name}\)(.*?);;", job)
        assert branch and command in branch.group(1), f"{name} 没有跑 {command}"
    assert "scripts/ci/lab_acceptance.py --dist dist" in job
    assert 'TAVOTTO_SEQ_SEEDS: "32"' in job
    assert "continue-on-error" not in job and "|| true" not in job
    assert "fail-fast: false" in job
    assert "runs-on: ubuntu-24.04" in job


def test_the_summary_job_is_the_one_freshness_looks_for():
    job = _nightly_job("lab-checks-result")
    assert re.search(rf"(?m)^    name: {re.escape(checker.JOB_NAME)}$", job)
    assert re.search(r"(?m)^    needs: lab-checks$", job)
    # 没有 always()，上游一红它就被跳过，夜跑页面上看不到结论
    assert re.search(r"(?m)^    if: always\(\)$", job)
    assert "RESULT: ${{ needs.lab-checks.result }}" in job
    assert re.search(r'(?m)^          \[ "\$RESULT" = "success" \]$', job)
    assert checker.WORKFLOW == NIGHTLY.name
    assert re.search(r'(?m)^    - cron: "', _code(NIGHTLY))


def test_lab_ci_is_dispatched_by_hand_only():
    """常驻 Lab 机器已停用：定时派发只会排队或被挤掉。"""
    on = re.search(r"(?ms)^on:\n(.*?)^\S", _code(LAB_CI)).group(1)
    assert re.findall(r"(?m)^  (\w+):", on) == ["workflow_dispatch"]


def test_freshness_workflow_shape():
    code = _code(FRESH)
    assert "scripts/check_lab_freshness.py" in code
    assert re.search(r"(?m)^  push:\n    branches: \[main\]", code), "只靠 cron 会被整槽丢弃"
    assert re.search(r"(?m)^  schedule:", code)
    assert "actions: read" in code and "write" not in code, "只读：不写仓库、不上报"
    assert "pull_request" not in code and "merge_group" not in code
    # 观测者与被观测者不共享并发组
    assert "lab-qualification" not in code
