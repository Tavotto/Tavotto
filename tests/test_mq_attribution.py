"""`scripts/qa/mq_attribution.py`（合并队列失败归因，ADR 0244 第二期）的口径。

全部用录好的小样本（tests/fixtures/mq_attribution/），不联网。每一类归因各有一条夹具运行；证据不足必须落 unknown。
collect 用注入的假 gh 验证：组链、日志取不到记 log_unavailable、每 run 最多拉 3 份日志。
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "tests" / "fixtures" / "mq_attribution"
sys.path.insert(0, str(ROOT / "scripts" / "qa"))
spec = importlib.util.spec_from_file_location(
    "mq_attribution", ROOT / "scripts" / "qa" / "mq_attribution.py"
)
mq = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = mq
spec.loader.exec_module(mq)


def _attr() -> dict[int, dict]:
    ctx = mq.load_ctx(FIX / "cache")
    return {a["run_id"]: a for a in mq.attribute_all(ctx)}


# ---- 归因：每一类一条，加 unknown


def test_flaky_same_head_same_base_passed():
    a = _attr()[1001]
    assert a["category"] == "flaky"
    assert any(e.startswith("passed_in_run:1002") for e in a["evidence"])


def test_single_pr_when_pr_ci_red_on_same_test():
    a = _attr()[1003]
    assert a["category"] == "single_pr" and a["blamed_pr"] == 102
    assert a["evidence"][0].startswith("pr_ci_same_test")


def test_single_pr_when_later_fix_commit_touches_related_file():
    a = _attr()[1004]
    assert a["category"] == "single_pr" and a["blamed_pr"] == 103
    assert a["evidence"][0].startswith("later_fix_commit")


def test_single_pr_blamed_on_predecessor_with_same_failure():
    res = _attr()
    assert res[1006]["category"] == "single_pr" and res[1006]["blamed_pr"] == 104
    assert res[1006]["evidence"][0].startswith("predecessor_same_failure")
    # 前序自己没有任何旁证：不能因为后面那条被怪到它就倒推成 single_pr
    assert res[1005]["category"] == "unknown"


def test_combination_needs_every_member_green_alone():
    a = _attr()[1008]
    assert a["category"] == "combination"
    assert {e.split("_")[0] for e in a["evidence"]} == {"pr106", "pr107"}


def test_infra_log_404_without_failed_step():
    a = _attr()[1010]
    assert a["category"] == "infra" and "log_404_no_conclusion" in a["evidence"]
    assert a["log_status"] == "log_unavailable"


def test_infra_setup_step_and_network_signal():
    a = _attr()[1011]
    assert a["category"] == "infra"
    assert any(e.startswith("setup_step_failed") for e in a["evidence"])
    assert "log_signal:read timed out" in a["evidence"]


def test_unknown_when_no_corroboration():
    a = _attr()[1012]
    assert a["category"] == "unknown" and a["evidence"] == ["no_decisive_evidence"]


def test_group_of_two_without_both_solo_green_is_unknown():
    a = _attr()[1014]
    assert a["category"] == "unknown"
    assert "group>=2_but_not_all_solo_green" in a["evidence"]


def test_flaky_not_claimed_when_base_and_chain_changed_in_a_group():
    """107 在组 [106,107] 里红、之后单独（base 变了）绿：是 combination，不是 flaky。"""
    assert _attr()[1008]["category"] != "flaky"


def test_not_flaky_when_the_retry_also_failed():
    assert _attr()[1015]["category"] == "unknown"


def test_pr_ci_red_on_a_different_test_is_not_single_pr():
    assert _attr()[1017]["category"] == "unknown"


def test_predecessor_with_a_different_failure_is_not_blamed():
    res = _attr()
    assert res[1019]["category"] != "single_pr" and res[1018]["category"] == "unknown"


def test_chain_stops_at_predecessor_that_already_finished():
    """前序已合入 main 后，后来的 PR 的 base 也等于那个提交；它不是同组，否则链会一路接到历史尽头。"""
    a = {
        "id": 1,
        "pr": 1,
        "base_sha": "m0",
        "head_sha": "h1",
        "started": "2026-12-10T08:00:00Z",
        "updated": "2026-12-10T08:30:00Z",
    }
    b = {
        "id": 2,
        "pr": 2,
        "base_sha": "h1",
        "head_sha": "h2",
        "started": "2026-12-10T08:10:00Z",
        "updated": "2026-12-10T08:40:00Z",
    }
    c = {
        "id": 3,
        "pr": 3,
        "base_sha": "h2",
        "head_sha": "h3",
        "started": "2026-12-10T09:00:00Z",
        "updated": "2026-12-10T09:30:00Z",
    }
    by = {r["head_sha"]: r for r in (a, b, c)}
    assert mq.chain_of(b, by) == [1, 2]
    assert mq.chain_of(c, by) == [3]


def test_flaky_needs_same_base_not_just_same_pr():
    """单个 PR 重跑通过，但 base 已经变了：输入不同，不能当 flaky 的证据。"""
    assert _attr()[1020]["category"] == "unknown"


def test_flaky_needs_every_member_on_the_same_revision():
    """同 base、同组链，但组内前序成员在失败之后换了 revision：不算同输入。"""
    assert _attr()[1023]["category"] == "unknown"


def test_single_pr_only_uses_pr_ci_on_the_revision_the_group_ran():
    """PR CI 在旧 revision 上红过、失败组用的是更新的 revision：历史红不是证据。"""
    assert _attr()[1025]["category"] == "unknown"


def test_combination_needs_solo_green_on_the_same_revision():
    """成员改过代码之后才单独绿：不能证明「原来那版组合才红」。"""
    assert _attr()[1027]["category"] == "unknown"


# ---- 日志解析 / 指纹


def test_parse_pytest_log():
    r = mq.parse_log((FIX / "pytest_fail.txt").read_text(encoding="utf-8"))
    assert r["tests"] == ["tests/test_a.py::test_x[case-1]", "tests/test_b.py::test_y"]
    assert r["first_error"] == "AssertionError: assert 3 == 4"
    assert r["infra_signals"] == []


def test_parse_vitest_log():
    r = mq.parse_log((FIX / "vitest_fail.txt").read_text(encoding="utf-8"))
    assert r["tests"][0].startswith("src/components/inspector/colorScalePanels.test.tsx > ")
    assert r["first_error"] == "AssertionError: expected null to be truthy"


def test_parse_infra_log_has_signal_and_no_tests():
    r = mq.parse_log((FIX / "infra_fail.txt").read_text(encoding="utf-8"))
    assert r["tests"] == [] and "readtimeouterror" in r["infra_signals"]


def test_parse_pytest_failures_section_without_short_summary():
    """CI 的 pytest 没有 FAILED 短摘要：用 FAILURES 小节的标题 + 末尾的 path:行 拼出用例；测试里造的 HTTP 500 不是 infra。"""
    r = mq.parse_log((FIX / "pytest_sections.txt").read_text(encoding="utf-8"))
    assert r["tests"] == [
        "tests/test_ai_structured.py::test_socket_timeout_and_total_deadline_both_map_to_timeout"
    ]
    assert r["first_error"].startswith("AssertionError: assert ('timeout'")
    assert r["infra_signals"] == []


def test_http_5xx_counts_as_infra_signal_only_on_error_lines():
    r = mq.parse_log((FIX / "gh_503.txt").read_text(encoding="utf-8"))
    assert r["tests"] == [] and r["infra_signals"] == ["service unavailable"]


def test_fingerprint_falls_back_to_failed_step_for_non_test_jobs():
    job = {
        "name": "Contributor licence (CLA)",
        "tests": [],
        "first_error": "",
        "failed_steps": ["判定"],
        "log_status": "ok",
    }
    assert mq.fingerprint(job).endswith("| - | step:判定")


def test_fingerprint_ignores_shard_param_and_numbers():
    a = {
        "name": "backend-fast (3.10, 11)",
        "tests": ["tests/t.py::x[a]"],
        "first_error": "ValueError: bad 12 at /tmp/x/y.py",
    }
    b = {
        "name": "backend-fast (3.10, 4)",
        "tests": ["tests/t.py::x[b]"],
        "first_error": "ValueError: bad 99 at /var/z.py",
    }
    assert mq.fingerprint(a) == mq.fingerprint(b)
    assert mq.fingerprint(
        {"name": "j", "tests": [], "first_error": "", "log_status": "log_unavailable"}
    ).endswith("log_unavailable")


def test_parse_branch():
    assert mq.parse_branch("gh-readonly-queue/main/pr-3055-" + "a" * 40) == (3055, "a" * 40)
    assert mq.parse_branch("feature/x") is None


# ---- 周报


def test_report_numbers_and_top_fingerprints():
    ctx = mq.load_ctx(FIX / "cache")
    md = mq.build_report(ctx, 1, mq.parse_ts("2026-12-11T00:00:00Z"))
    assert "每百次入队 failed_checks" in md
    # 28 次运行里 20 次失败（1013 没拉详情）
    assert "失败 20 次" in md and "入队运行 28 次" in md
    assert "还没拉详情" in md and "1013" in md
    assert "归因完整率（非 unknown）：" in md
    # 按累计等待排序：test_c 两次共 80 分钟排第一，1010（66 分钟、日志取不回）第二
    top = md.split("## 浪费时间最多的前三个失败指纹")[1].split("## 逐次明细")[0]
    first, second = top.split("2. ")[0], top.split("2. ")[1].split("3. ")[0]
    assert "test_c.py::test_z" in first and "累计等待 80 分钟" in first
    assert "log_unavailable" in second and "累计等待 66 分钟" in second
    assert "P50" in md and "P95" in md


def test_report_excludes_runs_outside_window():
    ctx = mq.load_ctx(FIX / "cache")
    md = mq.build_report(ctx, 1, mq.parse_ts("2026-12-30T00:00:00Z"))
    assert "入队运行 0 次" in md or "窗口内没有入队运行" in md


def test_percentile():
    assert mq.percentile([], 0.5) is None
    assert mq.percentile([10, 20, 30, 40], 0.5) == 25.0
    assert mq.percentile([1, 2, 3, 4, 5], 0.95) == 4.8


# ---- collect（假 gh）


def _fake_gh(calls: list[str], pr_commits: list | None = None):
    sha = lambda n: f"{n:040x}"  # noqa: E731
    runs = {
        "workflow_runs": [
            {
                "id": 1,
                "name": "CI",
                "head_branch": f"gh-readonly-queue/main/pr-10-{sha(900)}",
                "head_sha": sha(1),
                "conclusion": "success",
                "status": "completed",
                "run_started_at": "2026-12-10T08:00:00Z",
                "updated_at": "2026-12-10T08:30:00Z",
                "run_attempt": 1,
            },
            {
                "id": 2,
                "name": "CI",
                "head_branch": f"gh-readonly-queue/main/pr-11-{sha(1)}",
                "head_sha": sha(2),
                "conclusion": "failure",
                "status": "completed",
                "run_started_at": "2026-12-10T08:05:00Z",
                "updated_at": "2026-12-10T09:00:00Z",
                "run_attempt": 1,
            },
            {
                "id": 3,
                "name": "CodeQL",
                "head_branch": f"gh-readonly-queue/main/pr-11-{sha(1)}",
                "head_sha": sha(2),
                "conclusion": "success",
            },
        ]
    }
    jobs = {
        "jobs": [
            {
                "id": 21,
                "name": "backend-fast (3.10, 2)",
                "conclusion": "failure",
                "started_at": "2026-12-10T08:06:00Z",
                "completed_at": "2026-12-10T08:50:00Z",
                "steps": [{"name": "pytest", "conclusion": "failure"}],
            },
            {
                "id": 22,
                "name": "frontend-test (1/4)",
                "conclusion": "failure",
                "started_at": "2026-12-10T08:07:00Z",
                "completed_at": "2026-12-10T08:40:00Z",
                "steps": [],
            },
            {
                "id": 23,
                "name": "windows (1)",
                "conclusion": "failure",
                "started_at": "2026-12-10T08:08:00Z",
                "completed_at": "2026-12-10T08:40:00Z",
                "steps": [],
            },
            {
                "id": 24,
                "name": "mac (1)",
                "conclusion": "failure",
                "started_at": "2026-12-10T08:09:00Z",
                "completed_at": "2026-12-10T08:40:00Z",
                "steps": [],
            },
            {
                "id": 25,
                "name": "CI fast gate",
                "conclusion": "failure",
                "started_at": "2026-12-10T08:59:00Z",
                "completed_at": "2026-12-10T09:00:00Z",
                "steps": [{"name": "聚合判定", "conclusion": "failure"}],
            },
            {"id": 26, "name": "lint", "conclusion": "success", "steps": []},
        ]
    }
    pr_commits = (
        pr_commits
        if pr_commits is not None
        else [{"sha": sha(50), "commit": {"committer": {"date": "2026-12-10T07:00:00Z"}}}]
    )
    log = (FIX / "pytest_fail.txt").read_text(encoding="utf-8")

    def runner(path: str, raw: bool):
        calls.append(path)
        if "/actions/runs?event=merge_group" in path:
            return json.dumps(runs)
        if path.endswith("/jobs?per_page=100&filter=latest") and "/runs/2/" in path:
            return json.dumps(jobs)
        if "/actions/jobs/21/logs" in path:
            return log
        if "/actions/jobs/" in path and path.endswith("/logs"):
            raise mq.NotFound(path)
        if "/commits/" in path and "/pulls/" not in path:
            return json.dumps({"files": [{"filename": "tests/test_a.py"}]})
        if "/pulls/" in path and path.endswith("/commits?per_page=100"):
            return json.dumps(pr_commits)
        if "event=pull_request" in path:
            return json.dumps({"workflow_runs": []})
        raise AssertionError(path)

    return runner


def test_collect_end_to_end_with_fake_gh(tmp_path, monkeypatch):
    calls: list[str] = []
    real_gh = mq.Gh
    monkeypatch.setattr(mq, "Gh", lambda: real_gh(runner=_fake_gh(calls), max_per_min=10_000))
    monkeypatch.setattr(mq, "now_utc", lambda: mq.parse_ts("2026-12-11T00:00:00Z"))
    args = mq.argparse.Namespace(cache=str(tmp_path), days=14)
    assert mq.cmd_collect(args) == 0
    rec = json.loads((tmp_path / "failed" / "2.json").read_text(encoding="utf-8"))
    assert rec["group_prs"] == [10, 11] and rec["pr"] == 11
    names = [j["name"] for j in rec["jobs"]]
    assert "CI fast gate" not in names and len(names) == 4
    by = {j["id"]: j for j in rec["jobs"]}
    assert by[21]["log_status"] == "ok" and by[21]["tests"][0].startswith("tests/test_a.py")
    assert by[24]["log_status"] == "not_fetched"  # 每 run 最多 3 份日志
    assert by[22]["log_status"] == "log_unavailable"  # 取不到日志要记下来，不当没有
    assert sum(1 for c in calls if c.endswith("/logs")) <= mq.MAX_LOGS_PER_RUN
    assert not (tmp_path / "failed" / "1.json").exists()  # 成功的运行只进索引
    idx = json.loads((tmp_path / "index.json").read_text(encoding="utf-8"))
    assert [r["id"] for r in idx["runs"]] == [1, 2]
    # 增量：再跑一次不重拉失败详情
    before = len(calls)
    assert mq.cmd_collect(args) == 0
    assert not any("/runs/2/jobs" in c for c in calls[before:])


def test_cli_attribute_and_report_on_fixture(tmp_path, capsys):
    import shutil

    shutil.copytree(FIX / "cache", tmp_path / "c")
    assert mq.main(["--cache", str(tmp_path / "c"), "attribute"]) == 0
    out = capsys.readouterr().out
    assert "flaky 1" in out and "infra 2" in out and "combination 1" in out
    res = json.loads((tmp_path / "c" / "attribution.json").read_text(encoding="utf-8"))
    assert all(r["evidence"] for r in res)  # 每条归因都带依据
    assert (
        mq.main(
            [
                "--cache",
                str(tmp_path / "c"),
                "report",
                "--weeks",
                "1",
                "--now",
                "2026-12-11T00:00:00Z",
            ]
        )
        == 0
    )


def test_collect_refreshes_pr_timeline_for_already_cached_failed_runs(tmp_path, monkeypatch):
    """失败之后才推的修复提交，要在下一次 collect 里看得到（job / 日志详情不重拉，PR 时间线重拉）。"""
    sha = lambda n: f"{n:040x}"  # noqa: E731
    commits = [{"sha": sha(50), "commit": {"committer": {"date": "2026-12-10T07:00:00Z"}}}]
    calls: list[str] = []
    real_gh = mq.Gh
    monkeypatch.setattr(
        mq, "Gh", lambda: real_gh(runner=_fake_gh(calls, commits), max_per_min=10_000)
    )
    monkeypatch.setattr(mq, "now_utc", lambda: mq.parse_ts("2026-12-11T00:00:00Z"))
    args = mq.argparse.Namespace(cache=str(tmp_path), days=14)
    mq.cmd_collect(args)
    before = len(calls)
    commits.append({"sha": sha(51), "commit": {"committer": {"date": "2026-12-10T10:00:00Z"}}})
    mq.cmd_collect(args)
    assert not any("/runs/2/jobs" in c for c in calls[before:])  # 详情不重拉
    pr = json.loads((tmp_path / "prs" / "11.json").read_text(encoding="utf-8"))
    later = [c for c in pr["commits"] if c["sha"] == sha(51)]
    assert later and later[0]["files"] == ["tests/test_a.py"]  # 新提交进了时间线，文件也补上了
