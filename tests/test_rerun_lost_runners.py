"""Native ggplot2 失联自动重跑：只有「全部红的任务都是 runner 失联」才重跑，且只重跑一次。"""

import importlib.util
import re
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
