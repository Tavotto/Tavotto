"""白跑 run 的取消（scripts/ci/cancel_wasted_runs.py + cancel-wasted-runs.yml）。

两类：判断是纯函数（逐条列出「该取消」与每一种「不该取消」）；流程用假 API 走一遍，
确认 dry-run 不发 POST、任何一处读不到都不取消；workflow 与 ci.yml 的结构契约另钉
（脚本的判断依赖 ci.yml 的几处写法，那几处一动，这里先红）。
"""

from __future__ import annotations

import importlib.util
import re
import subprocess
import sys
import textwrap
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location(
    "cancel_wasted_runs", ROOT / "scripts" / "ci" / "cancel_wasted_runs.py"
)
cwr = importlib.util.module_from_spec(_spec)
sys.modules["cancel_wasted_runs"] = cwr  # dataclass 要按模块名找到自己
_spec.loader.exec_module(cwr)

WORKFLOW = ROOT / ".github" / "workflows" / "cancel-wasted-runs.yml"
CI_YML = ROOT / ".github" / "workflows" / "ci.yml"

NOW = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)
SHA = "a" * 40
OTHER_SHA = "b" * 40
PR = 3302


def iso(delta_s: float) -> str:
    return (NOW + timedelta(seconds=delta_s)).strftime("%Y-%m-%dT%H:%M:%SZ")


# ───────────────────────────── 合并组 ─────────────────────────────

BRANCH = "gh-readonly-queue/main/pr-3209-" + "c" * 40
REF = f"refs/heads/{BRANCH}"
LIVE = frozenset({"refs/heads/gh-readonly-queue/main/pr-1-" + "d" * 40})


def group_run(**changes):
    run = {
        "id": 100,
        "name": "CI",
        "path": ".github/workflows/ci.yml",
        "event": "merge_group",
        "status": "in_progress",
        "head_branch": BRANCH,
        "created_at": iso(-1800),
    }
    run.update(changes)
    return run


ABSENT2 = ("absent", "absent")


class TestStaleGroupVerdict:
    def verdict(self, run=None, *, listing=LIVE, confirmations=ABSENT2):
        return cwr.stale_group_verdict(
            run or group_run(), now=NOW, listing=listing, confirmations=confirmations
        )

    def test_cancels_a_group_whose_branch_is_confirmed_gone(self):
        v = self.verdict()
        assert v.cancel and v.reason == "ref-confirmed-absent"

    @pytest.mark.parametrize("status", ["queued", "waiting", "pending", "requested"])
    def test_every_unfinished_status_is_eligible(self, status):
        assert self.verdict(group_run(status=status)).cancel

    def test_keeps_when_the_ref_still_exists(self):
        v = self.verdict(listing=LIVE | {REF}, confirmations=ABSENT2)
        assert not v.cancel and v.reason == "ref-exists"

    def test_keeps_when_the_listing_failed(self):
        v = self.verdict(listing=None)
        assert not v.cancel and v.reason == "listing-failed"

    def test_keeps_when_the_listing_is_empty(self):
        v = self.verdict(listing=frozenset())
        assert not v.cancel and v.reason == "listing-empty"

    @pytest.mark.parametrize(
        "confirmations",
        [
            (),
            ("absent",),
            ("absent", "unknown"),
            ("unknown", "absent"),
            ("present", "absent"),
            ("absent", "present"),
            ("unknown", "unknown"),
        ],
    )
    def test_keeps_unless_two_independent_checks_say_absent(self, confirmations):
        v = self.verdict(confirmations=confirmations)
        assert not v.cancel and v.reason == "ref-absence-unconfirmed"

    def test_keeps_a_run_that_is_too_new(self):
        v = self.verdict(group_run(created_at=iso(-(cwr.MIN_GROUP_AGE_S - 1))))
        assert not v.cancel and v.reason == "run-too-new"

    def test_keeps_a_run_at_exactly_the_minimum_age_boundary_minus_one_second_only(self):
        assert self.verdict(group_run(created_at=iso(-cwr.MIN_GROUP_AGE_S))).cancel

    def test_keeps_a_run_without_a_creation_time(self):
        assert self.verdict(group_run(created_at=None)).reason == "no-created-at"

    @pytest.mark.parametrize("status", ["completed", None, "weird"])
    def test_keeps_finished_or_unknown_status(self, status):
        assert self.verdict(group_run(status=status)).reason == "not-active"

    def test_keeps_other_workflows(self):
        v = self.verdict(group_run(name="CodeQL", path=".github/workflows/codeql.yml"))
        assert not v.cancel and v.reason == "not-ci-workflow"

    def test_keeps_a_run_with_the_ci_name_from_another_file(self):
        assert not self.verdict(group_run(path=".github/workflows/nightly.yml")).cancel

    def test_keeps_push_to_main_runs(self):
        v = self.verdict(group_run(event="push", head_branch="main"))
        assert not v.cancel and v.reason == "not-merge-group-event"

    def test_keeps_a_merge_group_event_run_whose_branch_is_not_a_queue_branch(self):
        v = self.verdict(group_run(head_branch="main"))
        assert not v.cancel and v.reason == "not-queue-branch"

    @pytest.mark.parametrize(
        "branch",
        [
            "gh-readonly-queue/",
            "gh-readonly-queue/main/pr 1",
            "gh-readonly-queue/main/$(x)",
            "gh-readonly-queue/main/..;rm",
            None,
            7,
        ],
    )
    def test_keeps_odd_branch_names(self, branch):
        assert not self.verdict(group_run(head_branch=branch)).cancel


# ───────────────────────────── 同 SHA 的排队 run ─────────────────────────────


def pr_run(id_, **changes):
    run = {
        "id": id_,
        "name": "CI",
        "path": ".github/workflows/ci.yml",
        "event": "pull_request",
        "status": "in_progress",
        "conclusion": None,
        "head_sha": SHA,
        "run_attempt": 1,
        "created_at": iso(-3600),
        "pull_requests": [{"number": PR}],
    }
    run.update(changes)
    return run


def candidate(**changes):
    fields = {"status": "pending", "created_at": iso(-3600 + 10 + 5), **changes}
    return pr_run(200, **fields)


def peer(full_ci=True, **changes):
    return cwr.Peer(pr_run(150, **changes), full_ci)


def facts(current=(), events=(), complete=True):
    return cwr.LabelFacts(frozenset(current), tuple(events), complete)


LABELED_BOTH = facts(
    current={"full-ci", "risk:normal"},
    events=[("labeled", "full-ci"), ("labeled", "risk:normal")],
)
NO_FULL_CI = facts(current={"risk:normal", "documentation"}, events=[("labeled", "risk:normal")])


class TestDuplicateVerdict:
    def verdict(self, *, cand=None, total=0, peers=None, labels=LABELED_BOTH, now=NOW):
        return cwr.duplicate_verdict(
            cand or candidate(),
            candidate_jobs_total=total,
            peers=[peer()] if peers is None else peers,
            labels=labels,
            pr_number=PR,
            head_sha=SHA,
            now=now,
        )

    # 该取消的
    def test_cancels_when_an_earlier_run_already_carries_full_ci(self):
        v = self.verdict()
        assert v.cancel and v.reason == "covered-by-earlier-run-with-full-ci"

    def test_cancels_when_the_earlier_run_already_succeeded(self):
        assert self.verdict(peers=[peer(status="completed", conclusion="success")]).cancel

    def test_cancels_without_full_ci_when_the_pr_never_had_the_label(self):
        v = self.verdict(labels=NO_FULL_CI, peers=[peer(full_ci=None)])
        assert v.cancel and v.reason == "covered-by-earlier-run"

    def test_one_covering_peer_among_bad_ones_is_enough(self):
        bad = cwr.Peer(pr_run(120, status="completed", conclusion="failure"), True)
        assert self.verdict(peers=[bad, peer()]).cancel

    # full-ci 不明、没有证据
    def test_keeps_when_the_earlier_run_did_not_carry_full_ci(self):
        v = self.verdict(peers=[peer(full_ci=False)])
        assert not v.cancel and "peer-full-ci-unproven" in v.reason

    def test_keeps_when_it_cannot_be_told_whether_the_earlier_run_carried_full_ci(self):
        v = self.verdict(peers=[peer(full_ci=None)])
        assert not v.cancel and "peer-full-ci-unproven" in v.reason

    def test_keeps_when_full_ci_appears_only_in_the_event_history(self):
        labels = facts(current={"risk:normal"}, events=[("labeled", "full-ci")])
        assert not self.verdict(labels=labels, peers=[peer(full_ci=None)]).cancel

    # unlabeled
    def test_never_touches_a_pr_that_ever_had_full_ci_removed(self):
        labels = facts(
            current={"risk:normal"},
            events=[("labeled", "full-ci"), ("unlabeled", "full-ci")],
        )
        v = self.verdict(labels=labels)
        assert not v.cancel and v.reason == "full-ci-unlabeled"

    def test_an_unrelated_unlabeled_event_does_not_block(self):
        labels = facts(
            current={"full-ci"},
            events=[("labeled", "full-ci"), ("labeled", "docs"), ("unlabeled", "docs")],
        )
        assert self.verdict(labels=labels).cancel

    # 影响判定结果的别的标签
    @pytest.mark.parametrize("label", sorted(cwr.OUTCOME_LABELS))
    def test_keeps_when_an_outcome_changing_label_is_or_was_involved(self, label):
        now_has = facts(
            current={"full-ci", label}, events=[("labeled", "full-ci"), ("labeled", label)]
        )
        was_removed = facts(
            current={"full-ci"},
            events=[("labeled", "full-ci"), ("labeled", label), ("unlabeled", label)],
        )
        for labels in (now_has, was_removed):
            v = self.verdict(labels=labels)
            assert not v.cancel and v.reason == "outcome-label-involved"

    # 标签事实读不全
    @pytest.mark.parametrize("labels", [None, facts(complete=False)])
    def test_keeps_when_label_facts_are_missing_or_incomplete(self, labels):
        v = self.verdict(labels=labels)
        assert not v.cancel and v.reason == "labels-unknown"

    # 候选自己
    def test_keeps_a_run_that_already_started_jobs(self):
        v = self.verdict(total=1)
        assert not v.cancel and v.reason == "has-jobs"

    def test_keeps_when_the_job_count_is_unknown(self):
        v = self.verdict(total=None)
        assert not v.cancel and v.reason == "jobs-unknown"

    @pytest.mark.parametrize("status", ["queued", "in_progress", "completed", "waiting"])
    def test_only_pending_runs_are_candidates(self, status):
        v = self.verdict(cand=candidate(status=status))
        assert not v.cancel and v.reason == "not-pending"

    def test_keeps_a_rerun(self):
        assert self.verdict(cand=candidate(run_attempt=2)).reason == "rerun"

    def test_keeps_a_run_that_is_too_new(self):
        v = self.verdict(now=NOW - timedelta(seconds=3600 - cwr.MIN_PENDING_AGE_S + 1 + 5 - 5))
        assert not v.cancel and v.reason == "run-too-new"

    def test_keeps_a_run_on_a_different_sha(self):
        v = self.verdict(cand=candidate(head_sha=OTHER_SHA))
        assert not v.cancel and v.reason == "other-sha"

    def test_keeps_non_ci_workflows_and_other_events(self):
        assert (
            self.verdict(cand=candidate(name="CodeQL", path=".github/workflows/codeql.yml")).reason
            == "not-pr-ci"
        )
        assert self.verdict(cand=candidate(event="push")).reason == "not-pr-ci"
        assert self.verdict(cand=candidate(event="merge_group")).reason == "not-pr-ci"

    def test_keeps_a_run_not_attributed_to_this_pr(self):
        assert self.verdict(cand=candidate(pull_requests=[])).reason == "pr-unknown"
        assert self.verdict(cand=candidate(pull_requests=[{"number": 1}])).reason == "pr-unknown"

    # 前一轮不合格
    @pytest.mark.parametrize(
        ("changes", "reason"),
        [
            ({"head_sha": OTHER_SHA}, "peer-other-sha"),
            ({"status": "completed", "conclusion": "failure"}, "peer-failed-or-cancelled"),
            ({"status": "completed", "conclusion": "cancelled"}, "peer-failed-or-cancelled"),
            ({"status": "completed", "conclusion": None}, "peer-failed-or-cancelled"),
            ({"status": "pending"}, "peer-failed-or-cancelled"),
            ({"id": 300}, "peer-not-earlier"),
            ({"id": 200}, "peer-not-earlier"),
            ({"name": "CodeQL", "path": ".github/workflows/codeql.yml"}, "peer-not-pr-ci"),
            ({"event": "merge_group"}, "peer-not-pr-ci"),
            ({"event": "push"}, "peer-not-pr-ci"),
            ({"pull_requests": []}, "peer-pr-unknown"),
            ({"pull_requests": [{"number": 9}]}, "peer-pr-unknown"),
            ({"created_at": iso(-3600 - cwr.DUPLICATE_WINDOW_S - 60)}, "peer-outside-burst-window"),
            ({"created_at": iso(-3600 + 60)}, "peer-outside-burst-window"),
            ({"created_at": None}, "peer-time-unknown"),
        ],
    )
    def test_keeps_when_the_earlier_run_is_not_a_valid_cover(self, changes, reason):
        v = self.verdict(peers=[peer(**changes)])
        assert not v.cancel and reason in v.reason

    def test_keeps_when_there_is_no_earlier_run_at_all(self):
        v = self.verdict(peers=[])
        assert not v.cancel and v.reason.startswith("no-covering-peer")


class TestFullCiFromJobs:
    def test_expanded_cache_seed_jobs_prove_full_ci(self):
        jobs = [{"name": "cache seed (ubuntu-24.04, workerd)", "conclusion": None}]
        assert cwr.full_ci_from_jobs(jobs) is True

    def test_a_finished_expanded_seed_job_proves_it_too(self):
        assert (
            cwr.full_ci_from_jobs(
                [{"name": "cache seed (macos-latest, x)", "conclusion": "success"}]
            )
            is True
        )

    def test_unexpanded_skipped_seed_means_no_full_ci(self):
        jobs = [
            {"name": "cache seed (${{ matrix.os }}, ${{ matrix.rust }})", "conclusion": "skipped"}
        ]
        assert cwr.full_ci_from_jobs(jobs) is False

    @pytest.mark.parametrize(
        "jobs",
        [
            None,
            [],
            [{"name": "frontend", "conclusion": "success"}],
            [{"name": "cache seed (${{ matrix.os }}, ${{ matrix.rust }})", "conclusion": None}],
        ],
    )
    def test_anything_unclear_is_unknown(self, jobs):
        assert cwr.full_ci_from_jobs(jobs) is None


# ───────────────────────────── 流程（假 API） ─────────────────────────────


class FakeApi:
    """按路径前缀回放；记录所有 POST。`fail` 里的前缀一律抛 ApiError。"""

    def __init__(self, routes, fail=()):
        self.routes, self.fail, self.posts, self.calls = routes, tuple(fail), [], []

    def call(self, path, *, method="GET"):
        self.calls.append((method, path))
        if method == "POST":
            self.posts.append(path)
            return {}
        if any(path.startswith(f) for f in self.fail):
            raise cwr.ApiError(500, "boom")
        best = max((k for k in self.routes if path.startswith(k)), key=len, default=None)
        if best is None:
            raise cwr.ApiError(404, "not found")
        value = self.routes[best]
        return value(path) if callable(value) else value


def group_api(*, refs, runs=None, ref_status=404):
    runs = [group_run()] if runs is None else runs

    def runs_for(path):
        # 按状态分开查在流程自带的令牌下列不全（2026-12-22）：只许一次列出、本地筛
        assert "status=" not in path and "event=merge_group" in path and "created=%3E%3D" in path
        return {"total_count": len(runs), "workflow_runs": runs}

    def ref_route(path):
        if ref_status == 404:
            raise cwr.ApiError(404, "Not Found")
        if ref_status == 200:
            return {}
        raise cwr.ApiError(ref_status, "boom")

    return FakeApi(
        {
            "/actions/workflows/ci.yml/runs": runs_for,
            f"/git/matching-refs/heads/{cwr.QUEUE_PREFIX}": [{"ref": r} for r in refs],
            "/git/ref/heads/": ref_route,
            f"/actions/runs/{runs[0]['id']}" if runs else "/x": runs[0] if runs else {},
        }
    )


def run_stale(api, **kw):
    sleeps = []
    cwr.run_stale_groups(api, now=NOW, dry_run=kw.pop("dry_run", False), wait=sleeps.append, **kw)
    return sleeps


class TestStaleGroupsFlow:
    def test_cancels_a_group_with_a_missing_branch_after_waiting_between_confirmations(self):
        api = group_api(refs=LIVE)
        sleeps = run_stale(api)
        assert api.posts == ["/actions/runs/100/cancel"]
        assert sleeps == [cwr.CONFIRM_WAIT_S]

    def test_finished_groups_in_the_same_listing_are_left_alone(self):
        """一次列出的里面有已结束的：只动没结束的那一个。"""
        done = dict(group_run(), id=99, status="completed", conclusion="success")
        api = group_api(refs=LIVE, runs=[group_run(), done])
        run_stale(api)
        assert api.posts == ["/actions/runs/100/cancel"]

    def test_an_incomplete_listing_cancels_nothing_and_says_why(self, capsys):
        api = group_api(refs=LIVE)
        api.routes["/actions/workflows/ci.yml/runs"] = {
            "total_count": 3,
            "workflow_runs": [group_run()],
        }
        run_stale(api)
        assert api.posts == []
        out = capsys.readouterr().out
        assert "总数 3，只读到 1 条" in out and "没有列全" in out

    def test_dry_run_posts_nothing(self):
        api = group_api(refs=LIVE)
        run_stale(api, dry_run=True)
        assert api.posts == []

    def test_a_live_branch_is_left_alone_and_never_even_confirmed(self):
        api = group_api(refs=LIVE | {REF})
        sleeps = run_stale(api)
        assert api.posts == [] and sleeps == []
        assert not any(p.startswith("/git/ref/") for _m, p in api.calls)

    def test_an_empty_listing_cancels_nothing(self):
        api = group_api(refs=[])
        run_stale(api)
        assert api.posts == []

    def test_a_failed_listing_cancels_nothing(self):
        api = group_api(refs=LIVE)
        api.fail = (f"/git/matching-refs/heads/{cwr.QUEUE_PREFIX}",)
        run_stale(api)
        assert api.posts == []

    def test_an_incomplete_run_listing_cancels_nothing(self):
        api = group_api(refs=LIVE)
        api.fail = ("/actions/workflows/ci.yml/runs",)
        run_stale(api)
        assert api.posts == []

    @pytest.mark.parametrize("ref_status", [200, 500, 403])
    def test_a_ref_that_is_present_or_unreadable_is_never_cancelled(self, ref_status):
        api = group_api(refs=LIVE, ref_status=ref_status)
        run_stale(api)
        assert api.posts == []

    def test_a_run_that_finished_during_the_wait_is_not_cancelled(self):
        api = group_api(refs=LIVE)
        api.routes["/actions/runs/100"] = dict(group_run(), status="completed")
        run_stale(api)
        assert api.posts == []

    def test_a_too_new_group_is_not_even_considered(self):
        api = group_api(refs=LIVE, runs=[group_run(created_at=iso(-30))])
        run_stale(api)
        assert api.posts == []

    def test_explain_mode_evaluates_a_finished_run_without_cancelling(self):
        done = group_run(status="completed", conclusion="cancelled")
        api = group_api(refs=LIVE, runs=[done])
        results = cwr.run_stale_groups(
            api, now=NOW, dry_run=True, wait=lambda s: None, only_run=100
        )
        assert api.posts == [] and results[0][1].reason == "ref-confirmed-absent"


def dup_api(*, runs, pull=None, events=None, jobs=None, total=0, fresh=None):
    pull = pull or {
        "state": "open",
        "labels": [{"name": "full-ci"}, {"name": "risk:normal"}],
        "head": {"sha": SHA, "repo": {"full_name": "T/T"}},
        "base": {"repo": {"full_name": "T/T"}},
    }
    events = (
        events
        if events is not None
        else [
            {"event": "labeled", "label": {"name": "full-ci"}},
            {"event": "labeled", "label": {"name": "risk:normal"}},
        ]
    )
    jobs = jobs or {}

    def jobs_route(path):
        rid = int(re.search(r"/runs/(\d+)/jobs", path).group(1))
        if "per_page=1&" in path or path.endswith("per_page=1"):
            return {"total_count": total if rid == 200 else 50, "jobs": []}
        listing = jobs.get(rid, [])
        return {"total_count": len(listing), "jobs": listing}

    routes = {
        "/actions/workflows/ci.yml/runs": {"total_count": len(runs), "workflow_runs": runs},
        f"/pulls/{PR}": pull,
        f"/issues/{PR}/events": events,
        "/actions/runs/": jobs_route,
    }
    api = FakeApi(routes)
    run200 = next((r for r in runs if r["id"] == 200), None)
    fresh = fresh if fresh is not None else run200

    base_call = api.call

    def call(path, *, method="GET"):
        if method == "GET" and re.fullmatch(r"/actions/runs/\d+", path):
            api.calls.append((method, path))
            return fresh
        return base_call(path, method=method)

    api.call = call
    return api


SEED_ON = [{"name": "cache seed (ubuntu-24.04, workerd)", "conclusion": None}]
SEED_OFF = [{"name": "cache seed (${{ matrix.os }}, ${{ matrix.rust }})", "conclusion": "skipped"}]


def run_dup(api, **kw):
    return cwr.run_duplicates(
        api, pr_number=PR, head_sha=SHA, now=NOW, dry_run=kw.get("dry_run", False)
    )


class TestDuplicatesFlow:
    def runs(self):
        return [pr_run(150), candidate()]

    def test_cancels_the_pending_run_covered_by_a_full_ci_run(self):
        api = dup_api(runs=self.runs(), jobs={150: SEED_ON})
        run_dup(api)
        assert api.posts == ["/actions/runs/200/cancel"]

    def test_dry_run_posts_nothing(self):
        api = dup_api(runs=self.runs(), jobs={150: SEED_ON})
        run_dup(api, dry_run=True)
        assert api.posts == []

    def test_keeps_the_pending_run_when_the_earlier_one_lacks_full_ci(self):
        # 真实情形：opened 的 payload 还没带上 full-ci，labeled 那一轮才是带重型的。
        api = dup_api(runs=self.runs(), jobs={150: SEED_OFF})
        run_dup(api)
        assert api.posts == []

    def test_keeps_when_the_earlier_runs_jobs_cannot_be_read(self):
        api = dup_api(runs=self.runs(), jobs={150: SEED_ON})
        api.fail = ("/actions/runs/150/jobs",)
        run_dup(api)
        assert api.posts == []

    def test_keeps_a_candidate_that_started_jobs(self):
        api = dup_api(runs=self.runs(), jobs={150: SEED_ON}, total=3)
        run_dup(api)
        assert api.posts == []

    def test_keeps_a_candidate_that_started_between_the_check_and_the_cancel(self):
        started = dict(candidate(), status="in_progress")
        api = dup_api(runs=self.runs(), jobs={150: SEED_ON}, fresh=started)
        run_dup(api)
        assert api.posts == []

    def test_keeps_when_events_cannot_be_listed_completely(self):
        api = dup_api(runs=self.runs(), jobs={150: SEED_ON})
        api.fail = (f"/issues/{PR}/events",)
        run_dup(api)
        assert api.posts == []

    def test_keeps_when_the_pr_moved_on_or_closed(self):
        for patch in (
            {"state": "closed"},
            {"head": {"sha": OTHER_SHA, "repo": {"full_name": "T/T"}}},
        ):
            pull = {
                "state": "open",
                "labels": [{"name": "full-ci"}],
                "head": {"sha": SHA, "repo": {"full_name": "T/T"}},
                "base": {"repo": {"full_name": "T/T"}},
                **patch,
            }
            api = dup_api(runs=self.runs(), jobs={150: SEED_ON}, pull=pull)
            run_dup(api)
            assert api.posts == []

    def test_keeps_a_fork_pull_request(self):
        pull = {
            "state": "open",
            "labels": [{"name": "full-ci"}],
            "head": {"sha": SHA, "repo": {"full_name": "someone/T"}},
            "base": {"repo": {"full_name": "T/T"}},
        }
        api = dup_api(runs=self.runs(), jobs={150: SEED_ON}, pull=pull)
        run_dup(api)
        assert api.posts == []

    def test_keeps_a_deleted_head_repository(self):
        pull = {
            "state": "open",
            "labels": [],
            "head": {"sha": SHA, "repo": None},
            "base": {"repo": {"full_name": "T/T"}},
        }
        api = dup_api(runs=self.runs(), jobs={150: SEED_ON}, pull=pull)
        run_dup(api)
        assert api.posts == []

    def test_an_unlabeled_full_ci_history_is_never_touched(self):
        events = [
            {"event": "labeled", "label": {"name": "full-ci"}},
            {"event": "unlabeled", "label": {"name": "full-ci"}},
        ]
        api = dup_api(runs=self.runs(), jobs={150: SEED_ON}, events=events)
        run_dup(api)
        assert api.posts == []

    def test_no_pending_run_means_nothing_to_do(self):
        api = dup_api(runs=[pr_run(150), pr_run(200)], jobs={150: SEED_ON})
        run_dup(api)
        assert api.posts == []
        assert not any(p.startswith(f"/pulls/{PR}") for _m, p in api.calls)

    def test_labels_are_read_after_the_runs_are_listed(self):
        api = dup_api(runs=self.runs(), jobs={150: SEED_ON})
        run_dup(api)
        order = [p for _m, p in api.calls]
        first_runs = next(
            i for i, p in enumerate(order) if p.startswith("/actions/workflows/ci.yml/runs")
        )
        first_labels = next(i for i, p in enumerate(order) if p.startswith(f"/issues/{PR}/events"))
        assert first_runs < first_labels


class TestMain:
    def test_api_trouble_never_fails_the_job(self, capsys):
        api = FakeApi({}, fail=("/",))
        assert cwr.main(["stale-groups"], api=api, now=NOW, wait=lambda s: None) == 0
        assert cwr.main(["duplicate-pr", "--pr", "1", "--head-sha", SHA], api=api, now=NOW) == 0
        assert api.posts == []

    def test_a_malformed_sha_is_ignored_without_any_call(self):
        api = FakeApi({})
        assert (
            cwr.main(["duplicate-pr", "--pr", "1", "--head-sha", "abc; rm -rf"], api=api, now=NOW)
            == 0
        )
        assert api.calls == []

    def test_dry_run_flag_reaches_both_modes(self):
        api = group_api(refs=LIVE)
        assert cwr.main(["--dry-run", "stale-groups"], api=api, now=NOW, wait=lambda s: None) == 0
        assert api.posts == []


# ───────────────────────────── 结构契约 ─────────────────────────────


def _job_block(text: str, job_id: str) -> str:
    m = re.search(rf"(?ms)^  {re.escape(job_id)}:\n(.*?)(?=^  [A-Za-z0-9_-]+:\n|\Z)", text)
    assert m, f"{job_id} 不在了"
    return m.group(1)


def _code(text: str) -> str:
    return "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith("#"))


class TestCiYmlAssumptions:
    """脚本的判断建立在 ci.yml 的几处写法上；它们一动，这里先红。"""

    def test_outcome_labels_are_the_ones_the_scripts_read(self):
        def const(path, name):
            return re.search(
                rf'(?m)^{name} = "([^"]+)"', (ROOT / "scripts" / "ci" / path).read_text("utf-8")
            ).group(1)

        assert cwr.OUTCOME_LABELS == {
            const("release_note_gate.py", "EXEMPT_LABEL"),
            const("feature_registry.py", "REMOVAL_LABEL"),
        }

    def test_every_read_of_pr_labels_in_ci_yml_is_accounted_for(self):
        """ci.yml 里读 PR 标签的位置只有：`contains(…, 'full-ci')` 与两处整表传给脚本
        （release-note-gate、功能登记表）。再多一处读取，说明又有标签能改变判定结果。"""
        code = _code(CI_YML.read_text("utf-8"))
        reads = [ln for ln in code.splitlines() if "github.event.pull_request.labels.*.name" in ln]
        contains = [
            ln
            for ln in reads
            if "contains(github.event.pull_request.labels.*.name, 'full-ci')" in ln
        ]
        whole = [ln for ln in reads if "toJSON(github.event.pull_request.labels.*.name)" in ln]
        assert len(contains) + len(whole) == len(reads), reads
        assert len(whole) == 2, whole
        assert len(contains) >= 5

    def test_label_event_fields_are_only_used_by_the_full_ci_gate_flag(self):
        code = _code(CI_YML.read_text("utf-8"))
        uses = [
            ln for ln in code.splitlines() if "github.event.label" in ln or "event.action" in ln
        ]
        assert len(uses) == 1 and "GATE_FULL_CI" in uses[0], uses

    def test_cache_seed_decides_on_the_payload_alone(self):
        """full_ci_from_jobs 的证据：cache-seed 没有 needs，if 是 push 或 PR 带 full-ci，
        名字是展开前含 `${{` 的矩阵名。"""
        block = _job_block(CI_YML.read_text("utf-8"), "cache-seed")
        assert "name: cache seed (${{ matrix.os }}, ${{ matrix.rust }})" in block
        assert not re.search(r"(?m)^    needs:", block)
        cond = re.search(r"(?ms)^    if: >-\n(.*?)^    [a-z-]+:", block).group(1)
        flat = " ".join(cond.split())
        assert flat == (
            "github.event_name == 'push' || (github.event_name == 'pull_request' "
            "&& contains(github.event.pull_request.labels.*.name, 'full-ci'))"
        )
        assert cwr.CACHE_SEED_PREFIX == "cache seed ("

    def test_ci_workflow_identity_matches_what_the_script_filters_on(self):
        text = CI_YML.read_text("utf-8")
        assert re.match(r"name: CI\n", text)
        assert cwr.CI_WORKFLOW_PATH == ".github/workflows/ci.yml"
        assert (ROOT / cwr.CI_WORKFLOW_PATH).is_file()

    def test_ci_concurrency_group_is_per_event_and_sha(self):
        """脚本里「同 SHA 至多一个排队的 run」的前提。"""
        text = CI_YML.read_text("utf-8")
        assert "github.event.pull_request.head.sha || github.event.merge_group.head_sha" in text
        assert "cancel-in-progress: false" in text


class TestWorkflowContract:
    text = WORKFLOW.read_text("utf-8")
    code = _code(text)

    def test_triggers_are_exactly_labeled_and_synchronized_prs_to_main_merge_group_and_a_sparse_schedule(
        self,
    ):
        on = re.search(r"(?ms)^on:\n(.*?)^permissions:", self.code).group(1)
        assert re.findall(r"(?m)^  ([a-z_]+):", on) == ["pull_request", "merge_group", "schedule"]
        assert "branches: [main]" in on
        assert re.search(r"types: \[labeled, synchronize\]", on) and "unlabeled" not in on
        assert "edited" not in on
        assert "types: [checks_requested]" in on
        assert len(re.findall(r"- cron:", on)) == 1

    def test_never_uses_pull_request_target_or_workflow_run(self):
        assert "pull_request_target" not in self.code and "workflow_run" not in self.code

    def test_least_privilege(self):
        top = re.search(r"(?m)^permissions:\n((?:  .*\n)+)", self.code).group(1)
        assert top.split() == ["contents:", "read"]
        job = re.search(r"(?m)^    permissions:\n((?:      .*\n)+)", self.code).group(1)
        # 能写的只有 actions；读 PR 与标签事件各要一个只读权限，不靠「公开仓库恰好可读」
        granted = dict(
            line.split("#")[0].strip().split(": ") for line in job.splitlines() if line.strip()
        )
        assert granted == {
            "contents": "read",
            "issues": "read",
            "pull-requests": "read",
            "actions": "write",
        }
        assert self.code.count("permissions:") == 2

    def test_fork_pull_requests_are_skipped_and_failure_cannot_hurt(self):
        assert "github.event.pull_request.head.repo.full_name == github.repository" in self.code
        assert re.search(r"(?m)^    continue-on-error: true", self.code)
        assert re.search(r"(?m)^    timeout-minutes: \d+", self.code)
        assert "runs-on: ubuntu-24.04" in self.code

    def test_checks_out_the_default_branch_script_only_and_pins_the_action(self):
        assert re.search(r"uses: actions/checkout@[0-9a-f]{40} # v5", self.code)
        assert "ref: ${{ github.event.repository.default_branch || 'main' }}" in self.code
        assert "persist-credentials: false" in self.code
        assert "sparse-checkout: scripts/ci/cancel_wasted_runs.py" in self.code
        assert "github.head_ref" not in self.code and "pull_request.head.ref" not in self.code

    def test_event_data_reaches_the_script_only_through_environment_variables(self):
        run_blocks = re.findall(r"(?ms)^        run: (.*?)(?=^      - |\Z)", self.code)
        assert run_blocks
        for block in run_blocks:
            assert "${{" not in block, block
        assert 'duplicate-pr --pr "$PR_NUMBER" --head-sha "$HEAD_SHA"' in self.code

    def test_runs_the_script_isolated(self):
        assert self.code.count("python3 -I scripts/ci/cancel_wasted_runs.py") == 2

    @pytest.mark.skipif(sys.platform == "win32", reason="这个 job 只在 ubuntu 上跑 bash")
    def test_a_default_branch_without_the_script_is_a_quiet_no_op(self, tmp_path):
        """脚本取默认分支：引入它的 PR 自己与它的合并组上还没有脚本，两步都只能退出 0、不许红。"""
        blocks = re.findall(r"(?m)^        run: \|\n((?:          .*\n)+)", self.text)
        assert len(blocks) == 2
        for block in blocks:
            done = subprocess.run(
                ["bash", "-e", "-c", textwrap.dedent(block)],
                cwd=tmp_path,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=30,
            )
            assert done.returncode == 0, done.stderr
            assert "::notice::" in done.stdout

    def test_does_not_touch_the_gates(self):
        """不改 ci.yml 的 Gate：没有任何 Gate 把这个 workflow 当成必需检查或上游。"""
        ci = CI_YML.read_text("utf-8")
        assert "cancel-wasted" not in ci and "Cancel wasted" not in ci
