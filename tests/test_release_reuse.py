"""`scripts/ci/release_reuse.py`：演练产物能不能直接用来发布。

样例取自 1.0.3 演练（run 50487091106）的真实 API 返回，只补上 ci-infra 今后会写的 `source_run=`。
"""

import copy
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts" / "ci"))
import release_reuse as rr  # noqa: E402

SHA = "ec6bf68094c14c8acb2051e85e30eff5e27c87c3"
RUN_ID = 50487091106
NOW = datetime(2026, 12, 19, 15, 0, tzinfo=timezone.utc)


def _facts() -> dict:
    repo = {"full_name": "Tavotto/Tavotto"}
    return {
        "run": {
            "id": RUN_ID,
            "path": ".github/workflows/release.yml",
            "event": "workflow_dispatch",
            "status": "completed",
            "conclusion": "success",
            "head_branch": "main",
            "head_sha": SHA,
            "run_attempt": 1,
            "created_at": "2026-12-19T12:25:16Z",
            "repository": dict(repo),
            "head_repository": dict(repo),
        },
        "artifacts": {
            "total_count": len(rr.REQUIRED_ARTIFACTS) + 1,
            "artifacts": [
                {"name": n, "expired": False, "expires_at": "2027-03-19T12:25:18Z"}
                for n in (*rr.REQUIRED_ARTIFACTS, "debug-symbols-dmg")
            ],
        },
        "statuses": [
            {
                "id": 2,
                "context": "lab/release",
                "state": "success",
                "created_at": "2026-12-19T14:41:12Z",
                "target_url": "https://github.com/Tavotto/ci-infra/actions/runs/50490482989",
                "description": f"lab/release 通过 source_run={RUN_ID}",
            },
            {
                "id": 1,
                "context": "lab/main",
                "state": "error",
                "created_at": "2026-12-19T14:46:00Z",
                "target_url": None,
                "description": None,
            },
        ],
    }


def _evaluate(facts: dict, now: datetime = NOW) -> dict:
    return rr.evaluate(**facts, sha=SHA, run_id=RUN_ID, now=now)


def test_the_real_rehearsal_would_be_reusable_once_the_lab_names_it():
    assert _evaluate(_facts()) == {"reuse": True, "lab_run_id": "50490482989", "problems": []}


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("id", 1),
        ("path", ".github/workflows/ci.yml"),
        ("event", "push"),
        ("status", "in_progress"),
        ("conclusion", "failure"),
        ("head_branch", "v1.0.3"),
        ("head_sha", "a" * 40),
        ("run_attempt", 2),
        ("repository", {"full_name": "someone/Tavotto"}),
        ("head_repository", {"full_name": "someone/Tavotto"}),
        ("head_repository", None),
        ("created_at", "2026-12-20T12:00:00Z"),
        ("created_at", "not a time"),
    ],
)
def test_a_run_that_is_not_the_trusted_rehearsal_is_refused(key, value):
    facts = _facts()
    facts["run"][key] = value
    assert not _evaluate(facts)["reuse"]


def test_the_rehearsal_expires_after_fourteen_days():
    created = datetime(2026, 12, 19, 12, 25, 16, tzinfo=timezone.utc)
    assert _evaluate(_facts(), created + timedelta(days=14))["reuse"]
    assert not _evaluate(_facts(), created + timedelta(days=14, seconds=1))["reuse"]


@pytest.mark.parametrize("name", rr.REQUIRED_ARTIFACTS)
def test_every_required_artifact_must_exist_exactly_once_and_stay_alive(name):
    def changed(edit) -> bool:
        facts = _facts()
        listing = facts["artifacts"]["artifacts"]
        edit(listing, next(a for a in listing if a["name"] == name))
        facts["artifacts"]["total_count"] = len(listing)
        return _evaluate(facts)["reuse"]

    assert not changed(lambda items, a: items.remove(a))
    assert not changed(lambda items, a: items.append(copy.deepcopy(a)))
    assert not changed(lambda items, a: a.update(expired=True))
    assert not changed(lambda items, a: a.update(expires_at="2026-12-21T14:59:59Z"))
    assert changed(lambda items, a: a.update(expires_at="2026-12-21T15:00:00Z"))


def test_a_truncated_artifact_listing_is_refused():
    facts = _facts()
    facts["artifacts"]["total_count"] += 1
    assert not _evaluate(facts)["reuse"]


@pytest.mark.parametrize(
    "change",
    [
        {"state": "failure"},
        {"state": "pending"},
        {"context": "lab/nightly"},
        {"target_url": "https://github.com/Tavotto/Tavotto/actions/runs/50490482989"},
        {"target_url": "https://github.com/Tavotto/ci-infra/actions/runs/1/../2"},
        {"target_url": None},
        {"description": "lab/release 通过"},
        {"description": None},
        {"description": "lab/release 通过 source_run=50500556011"},
        {"description": f"lab/release 通过 source_run={RUN_ID}9"},
        {"description": f"lab/release 通过 source_run={RUN_ID} 但有保留"},
        {"description": f"lab/release 通过 source_run=1 source_run={RUN_ID}"},
        {"description": f"lab/release 通过 source_run={RUN_ID} source_run={RUN_ID}"},
    ],
)
def test_the_lab_verdict_must_be_green_and_name_this_run(change):
    facts = _facts()
    facts["statuses"][0].update(change)
    result = _evaluate(facts)
    assert not result["reuse"]
    assert result["problems"]
    assert result["lab_run_id"] == ""


def test_an_older_green_does_not_survive_a_newer_red():
    facts = _facts()
    red = {**facts["statuses"][0], "id": 3, "state": "failure"}
    facts["statuses"].append({**red, "created_at": "2026-12-19T14:50:00Z"})
    assert not _evaluate(facts)["reuse"]
    # 同一秒的两条，后写的（id 大的）算数
    facts["statuses"][-1]["created_at"] = facts["statuses"][0]["created_at"]
    assert not _evaluate(facts)["reuse"]


@pytest.mark.parametrize("key", ["run", "artifacts", "statuses"])
@pytest.mark.parametrize("junk", [None, {}, [], [None], "x"])
def test_unreadable_answers_mean_no(key, junk):
    assert not _evaluate({**_facts(), key: junk})["reuse"]


def test_a_failing_or_hanging_gh_means_no(monkeypatch):
    def broken(*args, **kwargs):
        raise subprocess.TimeoutExpired("gh", 60)

    monkeypatch.setattr(rr.subprocess, "run", broken)
    assert not rr.decide(SHA, str(RUN_ID), NOW)["reuse"]
    failed = subprocess.CompletedProcess([], 1, "", "HTTP 502")
    monkeypatch.setattr(rr.subprocess, "run", lambda *a, **k: failed)
    result = rr.decide(SHA, str(RUN_ID), NOW)
    assert not result["reuse"]
    assert "HTTP 502" in result["problems"][0]


@pytest.mark.parametrize(
    ("sha", "run_id"), [("main", "1"), (SHA, ""), (SHA, "1/artifacts"), (SHA[:12], "1")]
)
def test_malformed_arguments_never_reach_github(monkeypatch, sha, run_id):
    monkeypatch.setattr(rr, "_gh", lambda path: pytest.fail(f"不该请求 {path}"))
    assert not rr.decide(sha, run_id, NOW)["reuse"]


def test_the_answer_is_written_for_the_workflow(monkeypatch, tmp_path):
    out, summary = tmp_path / "out", tmp_path / "summary"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    args = ["--sha", SHA, "--run-id", str(RUN_ID)]
    answers = iter(
        [
            {"reuse": True, "lab_run_id": "5", "problems": []},
            {"reuse": False, "lab_run_id": "", "problems": ["原因甲"]},
        ]
    )
    monkeypatch.setattr(rr, "decide", lambda *a: next(answers))
    assert rr.main(args) == 0
    assert out.read_text(encoding="utf-8") == "reuse=true\nlab_run_id=5\n"
    assert rr.main(args) == 0
    assert out.read_text(encoding="utf-8").endswith("reuse=false\nlab_run_id=\n")
    assert "原因甲" in summary.read_text(encoding="utf-8")


def test_required_artifacts_are_exactly_what_the_second_stage_downloads():
    """第二段多下载一个产物而这里没跟上，就会放行一次缺产物的复用。"""
    text = (ROOT / ".github/workflows/release-publish.yml").read_text(encoding="utf-8")
    job = text.split("\n  validate_artifacts:\n")[1].split("\n  github_release:\n")[0]
    named, patterns = set(), set()
    for step in re.split(r"\n      - ", job):
        if "actions/download-artifact@" in step and "inputs.source_run_id" in step:
            named |= set(re.findall(r"(?m)^\s+name: (\S+)$", step))
            patterns |= set(re.findall(r"(?m)^\s+pattern: (\S+)$", step))
    assert patterns == {"desktop-tauri-*", "artifact-manifest-*"}
    for listing in re.findall(r"for name in (.+); do", job):
        named |= set(listing.split())
    assert named == set(rr.REQUIRED_ARTIFACTS)
