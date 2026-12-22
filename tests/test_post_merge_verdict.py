"""合入后全套检查的裁决纯函数（scripts/ci/post_merge_verdict.py）。"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "ci"))

import post_merge_verdict as V  # noqa: E402

MANIFEST = {
    "jobs": [
        {"id": "lint", "label": "Python quality (Ruff)", "cells": 1},
        {"id": "backend-fast", "label": "backend-fast", "cells": 2},
        {
            "id": "plat",
            "label": "backend-platforms",
            "cells": 1,
            "prefix": "backend-platforms (windows-latest,",
        },
        {
            "id": "mac",
            "label": "backend-platforms",
            "cells": 1,
            "prefix": "backend-platforms (macos-latest,",
        },
    ]
}
NAMES = [
    "Python quality (Ruff)",
    "backend-fast (3.10, 1)",
    "backend-fast (3.13, 1)",
    "backend-platforms (windows-latest, 1)",
    "backend-platforms (macos-latest, 1)",
]
RERUN_AT = "2026-12-22T10:00:00Z"
BEFORE, AFTER = "2026-12-22T08:00:00Z", "2026-12-22T10:01:00Z"
NOW = datetime(2026, 12, 22, 12, tzinfo=timezone.utc)


def plan(skipped: bool = False, conclusion: str = "success") -> dict:
    return {
        "name": "plan",
        "conclusion": conclusion,
        "steps": [{"name": V.SKIP_MARKER_STEP, "conclusion": "success" if skipped else "skipped"}],
    }


def jobs(*, started: str = BEFORE, **override) -> list[dict]:
    """默认全绿；``override`` 用下标 j0…j4 改结论，None = 删掉这个 job。"""
    out = [plan()]
    for i, name in enumerate(NAMES):
        conclusion = override.get(f"j{i}", "success")
        if conclusion is not None:
            out.append({"name": name, "conclusion": conclusion, "started_at": started, "steps": []})
    return out


def judge(first, second=None, **kw):
    kw.setdefault("first_complete", True)
    return V.judge(MANIFEST, first, second, rerun_started_at=RERUN_AT, **kw)


def test_all_success_is_green():
    assert judge(jobs()).kind == "green"


def test_anything_short_of_all_success_is_not_green():
    for bad in ("cancelled", "skipped", "", "neutral", "action_required", None):
        verdict = judge(jobs(j1=bad))
        assert verdict.kind == "uncertain", bad  # 不绿，也不误报红、不重跑


def test_incomplete_listing_missing_plan_or_unknown_job_is_uncertain():
    assert judge(jobs(), first_complete=False).kind == "uncertain"
    assert judge(jobs()[1:]).kind == "uncertain"
    assert judge([plan(conclusion="failure"), *jobs()[1:]]).kind == "uncertain"
    assert judge([*jobs(), {"name": "新来的", "conclusion": "success"}]).kind == "uncertain"


def test_skip_is_noop_only_when_every_job_is_skipped():
    skipped = [plan(skipped=True), *({"name": n, "conclusion": "skipped"} for n in NAMES)]
    assert judge(skipped).kind == "noop"
    skipped[1] = {"name": NAMES[0], "conclusion": "success"}
    assert judge(skipped).kind == "uncertain"


def test_first_red_asks_for_one_rerun():
    assert judge(jobs(j2="failure")).kind == "retry"
    assert judge(jobs(j2="timed_out")).kind == "retry"


def test_timeout_hidden_in_a_cancelled_job_counts_as_failure():
    first = jobs(j2="cancelled")
    first[3]["steps"] = [{"name": "pytest", "conclusion": "failure"}]
    assert judge(first).kind == "retry"


def test_red_twice_is_red():
    verdict = judge(jobs(j2="failure"), jobs(j2="failure", started=AFTER))
    assert (verdict.kind, verdict.failed, verdict.attempt) == ("red", [NAMES[2]], 2)


def test_red_then_green_is_flaky_and_named():
    verdict = judge(jobs(j2="failure"), jobs(started=AFTER))
    assert (verdict.kind, verdict.flaky) == ("flaky", [NAMES[2]])


def test_rerun_that_did_not_execute_confirms_nothing():
    # 排队时被顶掉的重跑：列表里只有第一次的旧记录（或 cancelled）
    for second in (jobs(j2="failure"), [plan()], jobs(j2="cancelled", started=AFTER)):
        assert judge(jobs(j2="failure"), second).kind == "uncertain"


def test_dependents_skipped_twice_do_not_hide_a_real_red():
    first = jobs(j0="failure", j1="skipped")
    second = jobs(j0="failure", j1="skipped", started=AFTER)
    second[2]["started_at"] = BEFORE  # 依赖红了，这一格没有重新执行
    assert judge(first, second).kind == "red"


def test_cancelled_only_run_is_not_rerun():
    assert judge(jobs(j1="cancelled", j2="skipped")).kind == "uncertain"


def test_needs_judging():
    run = {"id": 7, "status": "completed", "run_attempt": 2}
    assert V.needs_judging(run, None)
    assert V.needs_judging(run, V.StatusTag("retry", 7, 1))
    assert not V.needs_judging(run, V.StatusTag("red", 7, 2))
    assert not V.needs_judging(run, V.StatusTag("green", 8, 1))
    assert not V.needs_judging({**run, "status": "in_progress"}, None)


def test_plan_decision():
    def decide(tag=None, busy=0, stale=0.5, force=False):
        return V.plan_decision(
            head_tag=tag, active_merge_groups=busy, hours_since_last_verdict=stale, force=force
        )[0]

    assert decide()
    for kind in ("green", "flaky", "red", "retry"):
        assert not decide(V.StatusTag(kind, 1, 1)), kind
    assert decide(V.StatusTag("uncertain", 1, 1))
    assert not decide(busy=V.BUSY_MERGE_GROUPS)
    assert decide(busy=V.BUSY_MERGE_GROUPS, stale=V.MAX_STALE_HOURS + 1)
    assert decide(busy=None) and decide(busy=9, stale=None)
    assert decide(V.StatusTag("green", 1, 1), force=True)


def native(conclusion="success", sha="s", attempt=1, status="completed", age=1):
    created = (NOW - timedelta(hours=age)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "id": 1,
        "head_sha": sha,
        "status": status,
        "conclusion": conclusion,
        "run_attempt": attempt,
        "created_at": created,
    }


def test_companion_verdict():
    def state(*runs):
        return V.companion_verdict(list(runs), "s", NOW)[0]

    assert state(native()) == "green"
    assert state(native("failure")) == "rerun"
    assert state(native("failure", attempt=2)) == "red"
    assert state(native(status="in_progress", conclusion=None)) == "pending"
    # 旧提交上还在跑的不算数，往前找有结论的
    assert state(native(status="queued", sha="old"), native()) == "green"
    assert state(native("cancelled"), native("failure", attempt=2)) == "red"
    assert state(native(age=40)) == "unknown"
    assert state() == "unknown"


def test_combine_companion():
    green = V.Verdict("green", 1)
    assert V.combine(green, [("n", "green")]).kind == "green"
    assert V.combine(green, [("n", "red")]).kind == "red"
    assert V.combine(green, [("n", "pending")]).kind == "retry"
    assert V.combine(green, [("n", "rerun")]).kind == "retry"
    assert V.combine(green, [("n", "unknown")]).kind == "uncertain"
    assert V.combine(V.Verdict("uncertain", 1), [("n", "red")]).kind == "uncertain"


def test_streak_keeps_the_first_red_and_recovers():
    red = V.Verdict("red", 2, failed=["a"])
    state = V.update_streak(
        None, red, sha="r1", run_id=1, last_green_sha="g", failed_cases=["x"], now=NOW
    )
    state = V.update_streak(
        state,
        V.Verdict("red", 2, failed=["b"]),
        sha="r2",
        run_id=2,
        last_green_sha=None,
        failed_cases=[],
        now=NOW,
    )
    assert (state["first_red_sha"], state["last_green_sha"], state["latest_red_sha"]) == (
        "r1",
        "g",
        "r2",
    )
    assert state["failed"] == ["a", "b"]
    assert (
        V.update_streak(
            state,
            V.Verdict("uncertain", 1),
            sha="u",
            run_id=3,
            last_green_sha=None,
            failed_cases=[],
            now=NOW,
        )
        == state
    )
    assert (
        V.update_streak(
            state,
            V.Verdict("green", 1),
            sha="g2",
            run_id=4,
            last_green_sha=None,
            failed_cases=[],
            now=NOW,
        )["status"]
        == "recovered"
    )


def test_state_block_survives_hostile_case_names_and_mentions_are_defused():
    state = {"status": "red", "failed_cases": ["t[a --> b} -->]"], "failed": ["j"]}
    title, body = V.render_issue(
        state,
        [{"sha": "a" * 40, "subject": "@someone x", "pr": 5}],
        V.Verdict("red", 2),
        "url",
        "o/r",
    )
    assert V.decode_state(body) == state
    assert "@someone" not in body
    assert "gh pr revert 5 --repo o/r" in body


def test_signal():
    assert V.signal_from(None, V.StatusTag("green", 1, 1)).state == "unknown"
    assert V.signal_from([], None).state == "unknown"
    assert V.signal_from([], V.StatusTag("uncertain", 1, 1)).state == "unknown"
    assert V.signal_from([], V.StatusTag("retry", 1, 1)).state == "unknown"
    assert V.signal_from([], V.StatusTag("green", 1, 1)).state == "ok"
    body = V.encode_state({"status": "red", "first_red_sha": "r", "suspect_prs": [9]})
    signal = V.signal_from([{"number": 3, "body": body}], V.StatusTag("green", 1, 1))
    assert (signal.state, signal.issue, signal.suspect_prs) == ("pause", 3, (9,))
    assert V.signal_from([{"number": 3, "body": "改坏了"}], None).state == "pause"


def test_release_check():
    def ok(kind, mode="enforce"):
        tag = V.StatusTag(kind, 1, 1) if kind else None
        return V.release_check(sha="a" * 40, tag=tag, mode=mode)[0]

    assert ok("green") and ok("flaky")
    for kind in ("red", "uncertain", "retry", None):
        assert not ok(kind), kind
        assert ok(kind, "observe") and ok(kind, "off")
    assert not ok("green", "enforced")


def test_junit_cases_and_artifact_names():
    xml = (
        '<testsuites><testsuite><testcase classname="tests.test_a.TestB" name="test_c">'
        '<failure/></testcase><testcase classname="tests.test_a" name="ok"/>'
        '<testcase classname="tests.test_d" name="e"><error/></testcase></testsuite></testsuites>'
    )
    assert V.failed_cases(xml) == [("tests.test_a.TestB", "test_c"), ("tests.test_d", "e")]
    assert V.job_runner("backend-platforms (macos-latest, 3)") == "macos-latest"
    assert V.job_runner("backend-fast (3.10, 3)") == "ubuntu-24.04"


def test_junit_artifact_names_match_ci_yml():
    ci = (
        (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        if (ROOT / ".github").is_dir()
        else None
    )
    assert (
        V.junit_artifact_name("backend-fast (3.14, 12)")
        == "pytest-backend-fast-ubuntu-latest-3.14-shard12"
    )
    assert V.junit_artifact_name("backend-platforms (windows-latest, 2)") == (
        "pytest-backend-platforms-windows-latest-3.13-shard2"
    )
    assert V.junit_artifact_name("posix-e2e (1/5)") is None
    if ci:
        for template in (
            "name: pytest-backend-fast-ubuntu-latest-${{ matrix.python }}-shard${{ matrix.shard }}",
            "name: pytest-backend-platforms-${{ matrix.os }}-3.13-shard${{ matrix.shard }}",
        ):
            assert template in ci


def test_verdict_is_json_serialisable():
    json.dumps(judge(jobs(j2="failure")).to_json())


def test_companion_cancelled_runs_and_ancestor_reruns():
    def state(*runs):
        return V.companion_verdict(list(runs), "s", NOW)[0]

    def cancelled(evidence, attempt=1):
        return {**native("cancelled", attempt=attempt), "evidence": evidence}

    assert state(cancelled("latest"), native()) == "rerun"
    assert state(cancelled("latest", 2), native()) == "red"
    assert state(cancelled("earlier", 2), native()) == "unknown"
    assert state(cancelled("unknown"), native()) == "unknown"
    assert state(cancelled(""), native()) == "green"
    rerunning = native(status="in_progress", conclusion=None, sha="old", attempt=2)
    assert state(rerunning, native()) == "pending"

    failed = {"conclusion": "cancelled", "run_attempt": 1, "steps": [{"conclusion": "failure"}]}
    assert V.cancelled_evidence([failed], 1, listing_complete=True) == "latest"
    assert V.cancelled_evidence([failed], 2, listing_complete=True) == "earlier"
    assert V.cancelled_evidence([], 1, listing_complete=False) == "unknown"


def test_status_tag_carries_the_companion_basis():
    verdict = V.Verdict("green", 1, basis=[(900, 2)])
    tag = V.parse_tag(V.status_description(verdict, 7))
    assert tag == V.StatusTag("green", 7, 1, ((900, 2),))
    assert V.companion_moved(tag.basis, [(900, 3)])
    assert V.companion_moved(tag.basis, [(901, 1)])
    assert not V.companion_moved(tag.basis, [(900, 2)])
    assert not V.companion_moved(tag.basis, [(0, 0)])
