"""机器故障自动重跑：只有「全部红的任务都认得出是机器故障」才重跑，且只重跑一次。

两种跑法：Native ggplot2 的失联（定时），CI 的 PR 轮（跑完即判）。
"""

import copy
import importlib.util
import json
import re
import urllib.error
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location(
    "rerun_lost_runners", ROOT / "scripts" / "ci" / "rerun_lost_runners.py"
)
rerun = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rerun)

NOW = datetime(2026, 12, 11, 12, tzinfo=timezone.utc)
# 2026-12-03 夜跑 job 144581905452 的注解原文。
LOST_NOTE = (
    "The hosted runner lost communication with the server. Anything in your workflow that "
    "terminates the runner process, starves it for CPU/Memory, or blocks its network access can "
    "cause this error."
)
EXIT_NOTE = "Process completed with exit code 1."
TIMEOUT_NOTE = "The job has exceeded the maximum execution time of 1h15m0s"


def _run(id_=1, **changes):
    return {
        "id": id_,
        "event": "schedule",
        "head_branch": "main",
        "head_repository": {"id": 7},
        "head_sha": "a" * 40,
        "status": "completed",
        "conclusion": "failure",
        "run_attempt": 1,
        "html_url": f"https://example.test/{id_}",
        **changes,
    }


def _job(id_, conclusion="failure", note=LOST_NOTE, steps=()):
    return {
        "id": id_,
        "name": f"job {id_}",
        "conclusion": conclusion,
        "steps": [{"conclusion": value} for value in steps],
        "_note": note,
    }


class FakeApi:
    def __init__(self, runs, jobs=(), pulls=(), total=None):
        self.runs, self.jobs, self.pulls = runs, list(jobs), list(pulls)
        self.total = len(self.jobs) if total is None else total
        self.posted = []

    def call(self, path, *, method="GET"):
        if method == "POST":
            self.posted.append(path)
            return {}
        if path.startswith("/actions/workflows/native-ggplot.yml/runs?"):
            page = int(re.search(r"&page=(\d+)", path)[1])
            return {"workflow_runs": self.runs[(page - 1) * 100 : page * 100]}
        if path.startswith("/commits/"):
            return self.pulls
        if re.match(r"/actions/runs/\d+/jobs\?", path):
            return {
                "total_count": self.total,
                "jobs": [{k: v for k, v in job.items() if k != "_note"} for job in self.jobs],
            }
        match = re.match(r"/check-runs/(\d+)/annotations", path)
        (job,) = [job for job in self.jobs if job["id"] == int(match[1])]
        return [{"message": job["_note"]}] if job["_note"] else []


def _posted(api, *argv):
    assert rerun.main(list(argv), api=api, now=NOW) == 0
    return api.posted


def test_a_run_lost_with_its_runner_is_rerun():
    jobs = [_job(1, "success", None, ["success"]), _job(2, steps=["success", None]), _job(3)]
    assert _posted(FakeApi([_run(5)], jobs)) == ["/actions/runs/5/rerun-failed-jobs"]


@pytest.mark.parametrize(
    "other",
    [
        _job(2, note=EXIT_NOTE, steps=["success", "failure"]),
        _job(2, note=LOST_NOTE, steps=["failure"]),
        _job(2, "cancelled", TIMEOUT_NOTE),
        _job(2, "timed_out", TIMEOUT_NOTE),
        _job(2, note=None),
    ],
    ids=["test-failure", "failed-then-lost", "cancelled", "timed-out", "no-annotation"],
)
def test_any_other_red_job_keeps_the_run_red(other):
    assert _posted(FakeApi([_run()], [_job(1), other])) == []


@pytest.mark.parametrize(
    "changes",
    [
        {"run_attempt": 2},
        {"conclusion": "success"},
        {"conclusion": "cancelled"},
        {"status": "in_progress", "conclusion": None},
    ],
)
def test_only_a_first_failed_attempt_is_rerun(changes):
    assert _posted(FakeApi([_run(**changes)], [_job(1)])) == []


def test_an_incomplete_job_list_is_not_judged():
    assert _posted(FakeApi([_run()], [_job(1)], total=101)) == []


@pytest.mark.parametrize(
    ("state", "sha", "expected"),
    [("open", "a" * 40, 1), ("closed", "a" * 40, 0), ("open", "b" * 40, 0)],
)
def test_a_pull_request_run_must_still_be_its_head(state, sha, expected):
    run = _run(event="pull_request", head_branch="feat")
    api = FakeApi([run], [_job(1)], [{"state": state, "head": {"sha": sha}}])
    assert len(_posted(api)) == expected


def test_an_older_run_never_displaces_a_newer_one_on_the_same_branch():
    newer = _run(9, status="in_progress", conclusion=None)
    assert _posted(FakeApi([_run(5), newer], [_job(1)])) == []
    # 别的分支、别的事件、别的 fork 不算同一条线。
    for other in ({"head_branch": "x"}, {"event": "push"}, {"head_repository": {"id": 8}}):
        assert len(_posted(FakeApi([_run(5), {**newer, **other}], [_job(1)]))) == 1


def test_every_page_of_runs_is_read():
    filler = [_run(n, head_branch=f"b{n}", conclusion="success") for n in range(100, 200)]
    assert _posted(FakeApi([*filler, _run(5)], [_job(1)])) == ["/actions/runs/5/rerun-failed-jobs"]


def test_dry_run_changes_nothing():
    assert _posted(FakeApi([_run()], [_job(1)]), "--dry-run") == []


def test_the_write_token_stays_on_trusted_main_code():
    workflow = (ROOT / ".github/workflows/native-ggplot-rerun.yml").read_text(encoding="utf-8")
    code = "\n".join(line for line in workflow.splitlines() if not line.lstrip().startswith("#"))
    events = code.split("\non:\n", 1)[1].split("\npermissions:", 1)[0]
    assert set(re.findall(r"(?m)^  (\w+):", events)) == {"schedule", "workflow_dispatch"}
    assert "\npermissions:\n  contents: read\n\n" in code
    assert "if: github.ref == 'refs/heads/main'" in code
    assert "ref:" not in code and "persist-credentials: false" in code
    assert (ROOT / ".github/workflows" / rerun.WORKFLOW).is_file()


# ───────────────────────── CI 的 PR 轮 ─────────────────────────

#: 2026-12-16..30 真实失败任务的步骤结论、注解原文与出错段日志（精简，只留判定用得到的字段）。
SAMPLES = json.loads((ROOT / "tests/fixtures/ci_pr_rerun/samples.json").read_text("utf-8"))
SHA = "b" * 40


def _sample(key, id_=1, **changes):
    return {**copy.deepcopy(SAMPLES[key]), "id": id_, **changes}


def _gate(id_=900, name="CI integration gate"):
    return {"id": id_, "name": name, "conclusion": "failure", "steps": [], "annotations": []}


def _ci_run(**changes):
    return {
        "id": 50,
        "event": "pull_request",
        "status": "completed",
        "conclusion": "failure",
        "run_attempt": 1,
        "head_sha": SHA,
        "html_url": "https://example.test/50",
        **changes,
    }


def _http(code):
    return urllib.error.HTTPError("https://example.test", code, "x", None, None)


class CiApi:
    def __init__(self, jobs, *, pulls=None, newer=(), errors=None, live=None):
        self.jobs = list(jobs)
        #: 动手前再查到的这一轮（事件快照之后可能变了）
        self.live = _ci_run(**(live or {}))
        self.pulls = [{"state": "open", "head": {"sha": SHA}}] if pulls is None else pulls
        self.newer = list(newer)
        #: 路径片段 → 要抛的异常
        self.errors = errors or {}
        self.calls, self.posted = [], []

    def call(self, path, *, method="GET"):
        self.calls.append(path)
        for part, error in self.errors.items():
            if part in path:
                raise error
        if method == "POST":
            self.posted.append(path)
            return {}
        if path.startswith("/commits/"):
            return self.pulls
        if path.startswith("/actions/workflows/ci.yml/runs?head_sha="):
            return {"workflow_runs": [_ci_run(), *self.newer]}
        if path == "/actions/runs/50":
            return self.live
        if path.startswith("/actions/runs/50/jobs?"):
            page = int(path.rsplit("page=", 1)[1])
            listed = self.jobs[(page - 1) * 100 : page * 100]
            return {"total_count": len(self.jobs), "jobs": listed}
        found = re.match(r"/check-runs/(\d+)/annotations|/actions/jobs/(\d+)/logs", path)
        (job,) = [job for job in self.jobs if job["id"] == int(found[1] or found[2])]
        if found[1]:
            return [{"message": message} for message in job["annotations"]]
        if job["log"] is None:
            raise _http(404)
        return job["log"]


def _ci(api, tmp_path, monkeypatch, run=None, *argv):
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"workflow_run": run or _ci_run()}), encoding="utf-8")
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event))
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary.md"))
    assert rerun.main(["--ci-pr", *argv], api=api) == 0
    return api.posted


RERUN = ["/actions/runs/50/rerun-failed-jobs"]


@pytest.mark.parametrize(
    ("key", "kind"),
    [
        ("lost_in_pytest", "机器失联"),
        ("lost_without_steps", "机器失联"),
        ("shutdown", "runner 收到关停信号"),
        ("hung_frontend_build", "准备阶段超时"),
        ("hung_pnpm_setup", "准备阶段超时"),
        ("font_download", "准备阶段下载失败"),
        ("runtime_pip_download", "准备阶段下载失败"),
    ],
)
def test_a_machine_fault_is_rerun_once_and_recorded(key, kind, tmp_path, monkeypatch, capsys):
    api = CiApi([_sample(key), _gate()])
    assert _ci(api, tmp_path, monkeypatch) == RERUN
    for record in (capsys.readouterr().out, (tmp_path / "summary.md").read_text("utf-8")):
        assert kind in record and SAMPLES[key]["name"] in record


def test_a_timed_out_run_that_ends_cancelled_still_counts(tmp_path, monkeypatch):
    api = CiApi([_sample("hung_frontend_build"), _gate()])
    assert _ci(api, tmp_path, monkeypatch, _ci_run(conclusion="cancelled")) == RERUN


@pytest.mark.parametrize(
    ("key", "reason"),
    [
        ("real_test_failure", "真失败"),
        ("playwright_step_timeout", "超时的步骤不在白名单|真失败"),
        ("e2e_step_in_timeout", "超时的步骤不在白名单"),
        ("hung_without_steps", "没有步骤记录"),
        ("font_download_after_tests", "已经跑过测试类步骤"),
    ],
)
def test_real_samples_that_stay_red(key, reason, tmp_path, monkeypatch, capsys):
    assert _ci(CiApi([_sample(key), _gate()]), tmp_path, monkeypatch) == []
    assert re.search(reason, capsys.readouterr().out)


def test_one_unrecognised_red_job_keeps_the_whole_run(tmp_path, monkeypatch):
    jobs = [_sample("hung_frontend_build", 1), _sample("real_test_failure", 2), _gate()]
    assert _ci(CiApi(jobs), tmp_path, monkeypatch) == []


def test_at_most_three_red_jobs_and_gates_do_not_count(tmp_path, monkeypatch):
    jobs = [_sample("hung_frontend_build", n) for n in (1, 2, 3)]
    gates = [_gate(900, "CI fast gate"), _gate(901)]
    assert _ci(CiApi([*jobs, *gates]), tmp_path, monkeypatch) == RERUN
    four = CiApi([*jobs, _sample("hung_frontend_build", 4), *gates])
    assert _ci(four, tmp_path, monkeypatch) == []
    assert not any("annotations" in path for path in four.calls)


def test_jobs_beyond_the_first_page_are_read(tmp_path, monkeypatch):
    green = [{"id": n, "name": f"g{n}", "conclusion": "success"} for n in range(1000, 1100)]
    api = CiApi([*green, _sample("hung_frontend_build", 2)])
    assert _ci(api, tmp_path, monkeypatch) == RERUN


def test_a_plain_step_failure_is_refused_without_reading_annotations(tmp_path, monkeypatch):
    api = CiApi([_sample("hung_frontend_build", 1), _sample("real_test_failure", 2)])
    assert _ci(api, tmp_path, monkeypatch) == []
    assert not any("annotations" in path for path in api.calls)


@pytest.mark.parametrize(
    "api_changes",
    [
        {"pulls": []},
        {"pulls": [{"state": "closed", "head": {"sha": SHA}}]},
        {"pulls": [{"state": "open", "head": {"sha": "c" * 40}}]},
        {"newer": [{"id": 51}]},
        {"errors": {"annotations": _http(502)}},
        {"errors": {"/jobs?": TimeoutError()}},
    ],
    ids=["no-pr", "closed", "stale-head", "newer-run", "annotations-unreadable", "jobs-unreadable"],
)
def test_stale_or_unreadable_runs_are_left_alone(api_changes, tmp_path, monkeypatch, capsys):
    api = CiApi([_sample("hung_frontend_build"), _gate()], **api_changes)
    assert _ci(api, tmp_path, monkeypatch) == []
    assert "::notice::不重跑" in capsys.readouterr().out


@pytest.mark.parametrize(
    "changes",
    [{"run_attempt": 2}, {"conclusion": "success"}, {"event": "merge_group"}, {"event": "push"}],
)
def test_runs_outside_the_scope_cost_no_api_calls(changes, tmp_path, monkeypatch):
    api = CiApi([_sample("hung_frontend_build")])
    assert _ci(api, tmp_path, monkeypatch, _ci_run(**changes)) == []
    assert api.calls == []


@pytest.mark.parametrize(
    "live",
    [
        {"run_attempt": 2},
        {"run_attempt": 2, "status": "in_progress", "conclusion": None},
        {"status": "queued", "conclusion": None},
    ],
)
def test_a_run_someone_reran_after_the_event_is_left_alone(live, tmp_path, monkeypatch, capsys):
    """事件快照仍写着第一次，但动手前已经有人重跑过：再调一次就是第三次。"""
    api = CiApi([_sample("hung_frontend_build"), _gate()], live=live)
    assert _ci(api, tmp_path, monkeypatch) == []
    assert "已经有人重跑过" in capsys.readouterr().out


def test_the_live_attempt_is_the_last_thing_read_before_the_rerun(tmp_path, monkeypatch):
    api = CiApi([_sample("font_download"), _gate()])
    assert _ci(api, tmp_path, monkeypatch) == RERUN
    assert api.calls[-2:] == ["/actions/runs/50", *RERUN]
    broken = CiApi([_sample("font_download"), _gate()])
    real = broken.call

    def call(path, *, method="GET"):
        if path == "/actions/runs/50":
            raise _http(500)
        return real(path, method=method)

    broken.call = call
    assert _ci(broken, tmp_path, monkeypatch) == []


@pytest.mark.parametrize("key", ["font_download", "shutdown"])
@pytest.mark.parametrize("code", [404, 403, 500])
def test_a_log_that_must_be_read_but_cannot_be_blocks_the_rerun(key, code, tmp_path, monkeypatch):
    api = CiApi([_sample(key)], errors={"/logs": _http(code)})
    assert _ci(api, tmp_path, monkeypatch) == []


def test_an_unreadable_log_blocks_a_lost_job_unless_it_simply_does_not_exist(tmp_path, monkeypatch):
    for code, expected in ((404, RERUN), (500, [])):
        api = CiApi([_sample("lost_in_pytest")], errors={"/logs": _http(code)})
        assert _ci(api, tmp_path, monkeypatch) == expected


@pytest.mark.parametrize(
    "trace",
    [
        "Z ..F.....                                                               [ 10%]",
        "Z tests/test_a.py ....F",
        "Z FAILED tests/test_a.py::test_b - AssertionError",
        "Z [gw1] [ 42%] FAILED tests/test_a.py::test_b",
        "Z = 1 failed, 40 passed in 3.2s =",
        "Z   ✘  12 [chromium] › e2e/a.spec.ts:3:1 › b",
        "Z       Tests  2 failed | 900 passed",
        "Z test result: FAILED. 1 passed; 1 failed",
    ],
)
@pytest.mark.parametrize("key", ["lost_in_pytest", "shutdown", "font_download"])
def test_any_trace_of_a_failed_case_blocks_the_rerun(key, trace, tmp_path, monkeypatch, capsys):
    job = _sample(key)
    job["log"] = f"2026-12-30T00:00:00.0000000{trace}\n" + (job["log"] or "")
    assert _ci(CiApi([job]), tmp_path, monkeypatch) == []
    assert "失败用例" in capsys.readouterr().out


def test_a_download_step_that_failed_for_another_reason_stays_red(tmp_path, monkeypatch):
    job = _sample("font_download")
    job["log"] = job["log"].replace("WinError 10060", "WinError 5")
    assert _ci(CiApi([job]), tmp_path, monkeypatch) == []


def test_a_network_warning_from_long_before_the_error_does_not_count(tmp_path, monkeypatch):
    job = _sample("font_download")
    job["log"] = "\n".join(["ECONNRESET, will retry", *["ok"] * 60, "##[error]boom"])
    assert _ci(CiApi([job]), tmp_path, monkeypatch) == []


@pytest.mark.parametrize(
    "step", ["pytest", "装进干净环境并冒烟", "起服务并请求首页", "从没见过的步骤"]
)
def test_only_listed_steps_may_hang(step, tmp_path, monkeypatch):
    job = _sample("hung_frontend_build")
    next(s for s in job["steps"] if s["name"] == "构建前端进包")["name"] = step
    assert _ci(CiApi([job]), tmp_path, monkeypatch) == []


def test_a_listed_step_after_an_unlisted_one_is_not_recognised(tmp_path, monkeypatch):
    job = _sample("hung_frontend_build")
    next(s for s in job["steps"] if s["name"].startswith("Run actions/checkout@"))["name"] = (
        "pytest"
    )
    assert _ci(CiApi([job]), tmp_path, monkeypatch) == []


def test_a_listed_step_with_its_own_time_limit_counts_as_preparation(tmp_path, monkeypatch):
    job = _sample("font_download")
    name = next(s["name"] for s in job["steps"] if s["conclusion"] == "failure")
    job["annotations"] = [f"The action '{name}' has timed out after 5 minutes."]
    job["log"] = None
    assert _ci(CiApi([job]), tmp_path, monkeypatch) == RERUN


def test_work_that_ran_after_the_failed_download_blocks_the_rerun(tmp_path, monkeypatch):
    job = _sample("font_download")
    next(s for s in job["steps"] if s["name"] == "pytest")["conclusion"] = "success"
    assert _ci(CiApi([job]), tmp_path, monkeypatch) == []


@pytest.mark.parametrize(
    ("step", "expected"),
    [("Run actions/setup-python@v6", RERUN), ("Run actions/checkout@v5", [])],
    ids=["setup", "checkout"],
)
def test_only_setup_actions_count_as_download_steps(step, expected, tmp_path, monkeypatch):
    job = _sample("font_download")
    failed = next(s for s in job["steps"] if s["conclusion"] == "failure")
    for other in job["steps"]:
        if 1 < other["number"] < failed["number"]:
            other["conclusion"] = "skipped"
    failed["name"] = step
    assert _ci(CiApi([job]), tmp_path, monkeypatch) == expected


def test_a_reported_step_failure_beats_a_lost_annotation(tmp_path, monkeypatch):
    job = _sample("font_download")
    job["annotations"] = [LOST_NOTE]
    assert _ci(CiApi([job]), tmp_path, monkeypatch) == []


def test_a_plain_cancellation_is_not_a_shutdown(tmp_path, monkeypatch):
    job = _sample("shutdown")
    job["log"] = "##[error]The operation was canceled."
    assert _ci(CiApi([job]), tmp_path, monkeypatch) == []


def test_ci_dry_run_changes_nothing(tmp_path, monkeypatch):
    api = CiApi([_sample("hung_frontend_build")])
    assert _ci(api, tmp_path, monkeypatch, None, "--dry-run") == []


def test_a_job_name_cannot_start_a_second_workflow_command(tmp_path, monkeypatch, capsys):
    job = _sample("hung_frontend_build", name="package\n::add-mask::x")
    _ci(CiApi([job]), tmp_path, monkeypatch)
    assert [line[:10] for line in capsys.readouterr().out.splitlines()] == ["::notice::"]


def test_the_token_is_not_forwarded_when_logs_redirect(monkeypatch):
    seen = []

    class Body:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return b"line"

    monkeypatch.setattr(
        rerun.urllib.request, "urlopen", lambda r, timeout: seen.append(r) or Body()
    )
    assert rerun.Api("o/r", "t").call("/actions/jobs/1/logs") == "line"
    assert seen[0].unredirected_hdrs["Authorization"] == "Bearer t"
    assert "Authorization" not in seen[0].headers


def test_every_listed_step_name_still_exists_in_ci():
    ci = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    runner_named = ("Set up job", "Run pnpm install --frozen-lockfile")
    for name in rerun.BEFORE_STEPS - set(runner_named):
        assert name in ci, f"ci.yml 里已经没有步骤「{name}」：改名后这里认不出它"
    assert "run: pnpm install --frozen-lockfile" in ci


def test_no_listed_step_is_a_test_step():
    for name in rerun.TIMEOUT_STEPS | rerun.DOWNLOAD_STEPS:
        assert not re.search(r"(?i)pytest|test|冒烟|校验|黄金路径|请求首页", name), name


def test_the_pr_rerun_workflow_runs_only_default_branch_code():
    workflow = (ROOT / ".github/workflows/ci-pr-rerun.yml").read_text(encoding="utf-8")
    code = "\n".join(line for line in workflow.splitlines() if not line.lstrip().startswith("#"))
    events = code.split("\non:\n", 1)[1].split("\npermissions:", 1)[0]
    assert re.findall(r"(?m)^  (\w+):", events) == ["workflow_run"]
    assert "workflows: [CI]" in events and "types: [completed]" in events
    assert "\npermissions:\n  contents: read\n\n" in code
    assert set(re.findall(r"(?m)^      ([a-z-]+): (write|read)$", code)) == {
        ("contents", "read"),
        ("actions", "write"),
        ("checks", "read"),
        ("pull-requests", "read"),
    }
    # 不取 PR 内容：checkout 不给 ref / repository，只跑默认分支上的脚本。
    assert "ref:" not in code and "repository:" not in code
    assert "persist-credentials: false" in code
    assert re.findall(r"(?m)^\s*run: (.*)$", code) == [
        "python3 -I scripts/ci/rerun_lost_runners.py --ci-pr"
    ]
    # 外部可控文字不进表达式拼接：只读事件类型、结论与数字 id。
    used = set(re.findall(r"github\.event\.workflow_run\.(\w+)", code))
    assert used == {"event", "conclusion", "id"}
