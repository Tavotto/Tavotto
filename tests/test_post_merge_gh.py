"""post_merge_gh.py：用假 API 走一遍裁决落地（只重跑一次、开 issue、不重复、恢复后关闭）。"""

from __future__ import annotations

import http.client
import io
import sys
import urllib.error
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "ci"))

import post_merge_gh as GH  # noqa: E402
import post_merge_verdict as V  # noqa: E402

NOW = datetime(2026, 12, 22, 12, tzinfo=timezone.utc)
MANIFEST = {"jobs": [{"id": "backend-fast", "label": "backend-fast", "cells": 1}]}
JOB = "backend-fast (3.10, 1)"


def _jobs(conclusion: str, started: str) -> list[dict]:
    plan = {
        "name": "plan",
        "conclusion": "success",
        "steps": [{"name": V.SKIP_MARKER_STEP, "conclusion": "skipped"}],
    }
    return [plan, {"name": JOB, "conclusion": conclusion, "started_at": started, "steps": []}]


class FakeApi:
    repo = "o/r"

    def __init__(self):
        self.runs: list[dict] = []
        self.jobs: dict[tuple[int, int], list[dict]] = {}
        self.statuses: dict[str, list[dict]] = {}
        self.issues: list[dict] = []
        self.reruns: list[int] = []
        self.native = [
            {
                "id": 900,
                "head_sha": "g",
                "status": "completed",
                "conclusion": "success",
                "run_attempt": 1,
                "created_at": "2026-12-22T04:00:00Z",
                "event": "schedule",
            }
        ]

    def add(self, run_id: int, sha: str, conclusion: str, attempt: int = 1):
        self.runs.insert(
            0,
            {
                "id": run_id,
                "head_sha": sha,
                "status": "completed",
                "run_attempt": attempt,
                "conclusion": conclusion,
                "html_url": "u",
            },
        )
        self.jobs[(run_id, attempt)] = _jobs(conclusion, f"2026-12-22T{attempt:02d}:30:00Z")

    def kind(self, sha: str) -> str:
        return V.parse_tag(self.statuses[sha][0]["description"]).kind

    def get(self, path: str, **query):
        if path.startswith("commits/") and path.endswith("/statuses"):
            return self.statuses.get(path.split("/")[1], [])
        if path == f"actions/workflows/{GH.SUITE}/runs":
            return {"workflow_runs": self.runs}
        if path == "actions/workflows/native-ggplot.yml/runs":
            return {"workflow_runs": self.native}
        if path.startswith("actions/runs/"):
            parts = path.split("/")
            if parts[-1] == "jobs" and len(parts) == 4:  # 全部尝试
                got = self.jobs[(int(parts[2]), 0)]
                return {"total_count": len(got), "jobs": got}
            if parts[-1] == "jobs":
                got = self.jobs[(int(parts[2]), int(parts[4]))]
                return {"total_count": len(got), "jobs": got}
            if parts[-1] == "artifacts":
                return {
                    "total_count": 1,
                    "artifacts": [
                        {"id": 1, "name": "pytest-backend-fast-ubuntu-latest-3.10-shard1"}
                    ],
                }
            return {"run_started_at": "2026-12-22T02:00:00Z"}
        if path.startswith("compare/"):
            return {
                "status": "ahead",
                "commits": [{"sha": "r", "commit": {"message": "fix: x (#12)"}}],
            }
        if path.endswith("/comments"):
            return []
        if path == "issues":
            label = query["labels"]
            return [i for i in self.issues if label in i["labels"] and i["state"] == "open"]
        raise AssertionError(path)

    def post(self, path: str, body=None):
        if path.startswith("statuses/"):
            body = {**body, "created_at": "2026-12-22T11:00:00Z"}
            self.statuses.setdefault(path.split("/")[1], []).insert(0, body)
        elif path.endswith("rerun-failed-jobs"):
            self.reruns.append(int(path.split("/")[2]))
        elif path == "issues":
            issue = {
                **body,
                "number": len(self.issues) + 1,
                "state": "open",
                "user": {"login": GH.BOT},
            }
            self.issues.append(issue)
            return issue
        elif path != "labels" and not path.endswith("/comments"):
            raise AssertionError(path)
        return {}

    def patch(self, path: str, body):
        self.issues[int(path.split("/")[1]) - 1].update(body)

    def download(self, path: str) -> bytes:
        blob = io.BytesIO()
        with zipfile.ZipFile(blob, "w") as bundle:
            bundle.writestr(
                "junit.xml", '<s><testcase classname="tests.t" name="n"><failure/></testcase></s>'
            )
        return blob.getvalue()


def test_red_reruns_once_then_opens_one_issue_with_a_bisect_task():
    api = FakeApi()
    api.add(1, "g", "success")
    assert GH.judge(api, MANIFEST, NOW) == {}
    assert api.kind("g") == "green"

    api.add(2, "r", "failure")
    GH.judge(api, MANIFEST, NOW)
    assert api.reruns == [2] and api.kind("r") == "retry" and not api.issues

    api.runs[0]["run_attempt"] = 2
    api.jobs[(2, 2)] = _jobs("failure", "2026-12-22T02:30:00Z")
    tasks = GH.judge(api, MANIFEST, NOW)
    assert api.reruns == [2], "只重跑一次"
    assert api.kind("r") == "red"
    [issue] = api.issues
    state = V.decode_state(issue["body"])
    assert (state["first_red_sha"], state["last_green_sha"], state["suspect_prs"]) == (
        "r",
        "g",
        [12],
    )
    assert set(tasks) == {"issue", "linux"} and tasks["issue"] == 1
    task = tasks["linux"]
    assert (task["good"], task["bad"], task["python"]) == ("g", "r", "3.10")
    assert GH.signal(api).state == "pause"

    assert GH.judge(api, MANIFEST, NOW) == {} and len(api.issues) == 1

    api.add(3, "f", "success")
    GH.judge(api, MANIFEST, NOW)
    assert api.issues[0]["state"] == "closed"


def test_rerun_waits_while_another_suite_run_is_active():
    api = FakeApi()
    api.add(1, "r", "failure")
    api.runs.insert(0, {"id": 2, "head_sha": "n", "status": "in_progress"})
    GH.judge(api, MANIFEST, NOW)
    assert api.reruns == [] and api.kind("r") == "retry"
    api.runs.pop(0)
    GH.judge(api, MANIFEST, NOW)
    assert api.reruns == [1]


def test_native_red_makes_main_not_green():
    api = FakeApi()
    api.native[0].update(conclusion="failure", run_attempt=2)
    api.add(1, "g", "success")
    GH.judge(api, MANIFEST, NOW)
    assert api.kind("g") == "red" and api.issues


def test_never_started_run_leaves_no_status():
    api = FakeApi()
    api.add(1, "g", "cancelled")
    api.jobs[(1, 1)] = []
    GH.judge(api, MANIFEST, NOW)
    assert api.statuses == {}


def test_failed_status_write_order_keeps_the_run_unjudged():
    api = FakeApi()
    api.add(1, "r", "failure", attempt=2)
    api.jobs[(1, 1)] = _jobs("failure", "2026-12-22T01:30:00Z")
    boom = api.post

    def post(path, body=None):
        if path == "issues":
            raise RuntimeError("API 抖动")
        return boom(path, body)

    api.post = post
    try:
        GH.judge(api, MANIFEST, NOW)
    except RuntimeError:
        pass
    assert api.statuses == {}


def test_plan_runs_when_queries_fail():
    class Down(FakeApi):
        def get(self, path, **query):
            raise KeyError(path)

    assert GH.plan(Down(), "x", force=False, now=NOW) == (True, "new-commit")


def test_later_native_attempt_rejudges_without_rerunning_the_suite():
    api = FakeApi()
    api.native[0].update(conclusion="failure", run_attempt=2)
    api.add(1, "g", "success")
    GH.judge(api, MANIFEST, NOW)
    assert api.kind("g") == "red" and api.issues[0]["state"] == "open"
    written = len(api.statuses["g"])
    GH.judge(api, MANIFEST, NOW)
    assert len(api.statuses["g"]) == written, "依据没变就不重判"

    api.native[0].update(conclusion="success", run_attempt=3)
    GH.judge(api, MANIFEST, NOW)
    assert api.kind("g") == "green" and api.issues[0]["state"] == "closed"

    api.native[0].update(conclusion="failure", run_attempt=4)
    GH.judge(api, MANIFEST, NOW)
    assert api.kind("g") == "red" and api.issues[-1]["state"] == "open"
    assert api.reruns == []


def test_native_leaving_the_window_keeps_the_verdict():
    api = FakeApi()
    api.add(1, "g", "success")
    GH.judge(api, MANIFEST, NOW)
    api.native = []
    GH.judge(api, MANIFEST, NOW)
    assert api.kind("g") == "green" and len(api.statuses["g"]) == 1


def test_cancelled_native_run_with_a_failed_step_is_not_green():
    api = FakeApi()
    older = dict(api.native[0])
    api.native = [{**older, "id": 901, "conclusion": "cancelled"}, older]
    api.jobs[(901, 0)] = [
        {"conclusion": "cancelled", "run_attempt": 1, "steps": [{"conclusion": "failure"}]}
    ]
    api.add(1, "g", "success")
    GH.judge(api, MANIFEST, NOW)
    assert api.kind("g") == "retry" and api.reruns == [901]


def test_attempt_jobs_pages_below_the_size_github_answers_with_502():
    """一轮一百多个 job：每页 100 条 GitHub 稳定回 502（2026-12-24），得用更小的页取全。"""
    jobs = [{"id": i} for i in range(106)]
    asked = []

    class Paged:
        def get(self, path, per_page, page, **query):
            if per_page > 50:
                raise RuntimeError("HTTP Error 502: Bad Gateway")
            asked.append(page)
            return {"total_count": 106, "jobs": jobs[(page - 1) * per_page : page * per_page]}

    assert GH.attempt_jobs(Paged(), 1, 2) == (jobs, True)
    assert asked == [1, 2, 3]


class _CutShort(io.BytesIO):
    def read(self, *_):
        raise http.client.IncompleteRead(b"", 180045)


def _http_error(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError("u", code, "x", {}, None)


def _api_answering(monkeypatch, *answers):
    """真的 Api，换掉 opener：依次给出 answers（异常就抛）；返回 (api, 请求记录, 等待记录)。"""
    api, calls, waits = GH.Api("o/r", "t"), [], []
    rest = list(answers)

    def open_(req, timeout):
        calls.append(req.get_method())
        answer = rest.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(api._opener, "open", open_)
    monkeypatch.setattr(GH.time, "sleep", waits.append)
    return api, calls, waits


@pytest.mark.parametrize(
    "broken", [_CutShort(), _http_error(502), urllib.error.URLError("reset"), TimeoutError()]
)
def test_get_retries_a_dropped_or_unanswered_response(monkeypatch, broken):
    api, calls, waits = _api_answering(monkeypatch, broken, io.BytesIO(b'{"ok": 1}'))
    assert api.get("x") == {"ok": 1}
    assert len(calls) == 2 and waits == [GH.GET_RETRY_WAITS[0]]


def test_get_gives_up_and_stays_red_when_github_keeps_failing(monkeypatch):
    tries = len(GH.GET_RETRY_WAITS) + 1
    api, calls, _ = _api_answering(monkeypatch, *[_http_error(502) for _ in range(tries)])
    with pytest.raises(urllib.error.HTTPError):
        api.get("x")
    assert len(calls) == tries


def test_refusals_and_writes_are_sent_once(monkeypatch):
    api, calls, waits = _api_answering(monkeypatch, _http_error(404), _CutShort(), _http_error(502))
    with pytest.raises(urllib.error.HTTPError):
        api.get("x")
    with pytest.raises(http.client.IncompleteRead):
        api.post("x", {})
    with pytest.raises(urllib.error.HTTPError):
        api.patch("x", {})
    assert calls == ["GET", "POST", "PATCH"] and waits == []
