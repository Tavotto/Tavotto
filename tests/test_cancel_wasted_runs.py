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


# ───────────────────────────── 同 SHA 只留最新一轮 ─────────────────────────────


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


def older(**changes):
    return pr_run(150, **changes)


def newer(**changes):
    return pr_run(200, **{"status": "pending", **changes})


ALIVE = ["pending", "queued", "in_progress", "waiting", "requested"]
FINISHED = [
    {"status": "completed", "conclusion": c}
    for c in ("success", "failure", "cancelled", "skipped", None)
]


class TestSupersededVerdict:
    def verdict(self, cand=None, newest=None):
        return cwr.superseded_verdict(
            cand or older(), newest=newest or newer(), pr_number=PR, head_sha=SHA
        )

    @pytest.mark.parametrize("old_status", ALIVE)
    @pytest.mark.parametrize("new_status", ALIVE)
    def test_cancels_the_older_unfinished_run_while_a_newer_one_is_alive(
        self, old_status, new_status
    ):
        v = self.verdict(older(status=old_status), newer(status=new_status))
        assert v.cancel and v.reason == "superseded-by-200"

    @pytest.mark.parametrize("changes", [{"status": s} for s in ALIVE] + FINISHED)
    def test_the_newest_run_is_never_cancelled(self, changes):
        run = newer(**changes)
        v = self.verdict(run, run)
        assert not v.cancel and v.reason == "newest"

    def test_a_run_newer_than_the_known_newest_is_never_cancelled(self):
        assert self.verdict(pr_run(300), newer()).reason == "newest"

    @pytest.mark.parametrize("changes", FINISHED + [{"status": "weird"}, {"status": None}])
    def test_keeps_the_older_run_when_the_newest_is_not_alive(self, changes):
        v = self.verdict(newest=newer(**changes))
        assert not v.cancel and v.reason == "newest-not-alive"

    @pytest.mark.parametrize("changes", FINISHED)
    def test_a_finished_older_run_is_left_alone(self, changes):
        assert self.verdict(older(**changes)).reason == "not-active"

    @pytest.mark.parametrize("attempt", [2, None])
    def test_keeps_a_rerun(self, attempt):
        assert self.verdict(older(run_attempt=attempt)).reason == "rerun"

    @pytest.mark.parametrize("sign", [-1, 1])
    def test_burst_window(self, sign):
        def gap(seconds):
            return self.verdict(newest=newer(created_at=iso(-3600 + sign * seconds)))

        assert gap(cwr.DUPLICATE_WINDOW_S).cancel
        assert gap(cwr.DUPLICATE_WINDOW_S + 1).reason == "outside-burst-window"

    @pytest.mark.parametrize("which", ["cand", "newest"])
    @pytest.mark.parametrize("created", [None, "yesterday"])
    def test_keeps_when_a_creation_time_is_unreadable(self, which, created):
        make = older if which == "cand" else newer
        assert self.verdict(**{which: make(created_at=created)}).reason == "time-unknown"

    @pytest.mark.parametrize(
        ("changes", "reason"),
        [
            ({"head_sha": OTHER_SHA}, "other-sha"),
            ({"name": "CodeQL", "path": ".github/workflows/codeql.yml"}, "not-pr-ci"),
            ({"path": ".github/workflows/nightly.yml"}, "not-pr-ci"),
            ({"event": "push"}, "not-pr-ci"),
            ({"event": "merge_group"}, "not-pr-ci"),
            ({"pull_requests": []}, "pr-unknown"),
            ({"pull_requests": [{"number": 9}]}, "pr-unknown"),
        ],
    )
    def test_keeps_when_either_run_is_not_this_prs_ci_on_this_sha(self, changes, reason):
        assert self.verdict(older(**changes)).reason == reason
        assert self.verdict(newest=newer(**changes)).reason == f"newest-{reason}"

    def test_keeps_when_there_is_no_newest_run(self):
        v = cwr.superseded_verdict(older(), newest=None, pr_number=PR, head_sha=SHA)
        assert not v.cancel and v.reason == "newest-unknown"


class TestNewestPrRun:
    def newest(self, runs):
        return cwr.newest_pr_run(runs, head_sha=SHA)

    def test_picks_the_largest_id_whatever_its_state_or_order(self):
        done = pr_run(300, status="completed", conclusion="cancelled")
        assert self.newest([done, older(), newer()]) is done

    def test_ignores_other_workflows_events_and_shas(self):
        others = [
            pr_run(900, name="CodeQL", path=".github/workflows/codeql.yml"),
            pr_run(901, event="push"),
            pr_run(902, head_sha=OTHER_SHA),
        ]
        assert self.newest([older(), *others])["id"] == 150
        assert self.newest(others) is None

    def test_a_run_without_an_id_makes_it_unknown(self):
        assert self.newest([older(), pr_run(None)]) is None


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


PULL = {
    "state": "open",
    "head": {"sha": SHA, "repo": {"full_name": "T/T"}},
    "base": {"repo": {"full_name": "T/T"}},
}


def dup_api(*, runs, pull=PULL, relisted=None, fresh=None):
    """`relisted` = 第二次起列出来的样子；`fresh` = 单独读某个 run 时的回答（None = 读不到）。"""
    listings = []

    def runs_route(path):
        assert "event=pull_request" in path and f"head_sha={SHA}" in path
        listings.append(path)
        now = runs if len(listings) == 1 or relisted is None else relisted
        return {"total_count": len(now), "workflow_runs": now}

    by_id = {r["id"]: r for r in (runs if relisted is None else relisted)}
    by_id.update(fresh or {})

    def run_route(path):
        run = by_id[int(path.rsplit("/", 1)[1])]
        if run is None:
            raise cwr.ApiError(500, "boom")
        return run

    return FakeApi(
        {
            "/actions/workflows/ci.yml/runs": runs_route,
            f"/pulls/{PR}": pull,
            "/actions/runs/": run_route,
        }
    )


def run_dup(api, **kw):
    return cwr.run_duplicates(api, pr_number=PR, head_sha=SHA, dry_run=kw.get("dry_run", False))


CANCEL_150 = ["/actions/runs/150/cancel"]


class TestDuplicatesFlow:
    def runs(self):
        return [older(), newer()]

    def test_cancels_only_the_oldest_of_a_three_run_burst(self):
        # #3408 的形状：同一秒三轮，旧的在跑、中间那个已被并发组顶掉、最新的 pending。
        middle = pr_run(170, status="completed", conclusion="cancelled")
        api = dup_api(runs=[newer(), middle, older()])
        run_dup(api)
        assert api.posts == CANCEL_150

    def test_cancels_every_unfinished_older_run(self):
        api = dup_api(runs=[older(), pr_run(170, status="pending"), newer()])
        run_dup(api)
        assert api.posts == ["/actions/runs/150/cancel", "/actions/runs/170/cancel"]

    @pytest.mark.parametrize("changes", FINISHED)
    def test_leaves_older_runs_alone_once_the_newest_has_ended(self, changes):
        api = dup_api(runs=[older(), newer(**changes)])
        run_dup(api)
        assert api.posts == []

    def test_dry_run_posts_nothing(self):
        api = dup_api(runs=self.runs())
        run_dup(api, dry_run=True)
        assert api.posts == []

    def test_an_incomplete_listing_cancels_nothing(self):
        api = dup_api(runs=self.runs())
        api.routes["/actions/workflows/ci.yml/runs"] = {
            "total_count": 3,
            "workflow_runs": self.runs(),
        }
        run_dup(api)
        assert api.posts == []

    @pytest.mark.parametrize(
        "fail", ["/actions/workflows/ci.yml/runs", f"/pulls/{PR}", "/actions/runs/"]
    )
    def test_any_unreadable_answer_cancels_nothing(self, fail):
        api = dup_api(runs=self.runs())
        api.fail = (fail,)
        run_dup(api)
        assert api.posts == []

    @pytest.mark.parametrize("run_id", [150, 200])
    def test_keeps_when_either_run_cannot_be_reread(self, run_id):
        api = dup_api(runs=self.runs(), fresh={run_id: None})
        run_dup(api)
        assert api.posts == []

    @pytest.mark.parametrize(
        "fresh",
        [
            {150: older(status="completed", conclusion="success")},
            {150: older(run_attempt=2)},
            {200: newer(status="completed", conclusion="cancelled")},
            {200: newer(status="completed", conclusion="failure")},
        ],
    )
    def test_keeps_when_a_state_changed_before_the_cancel(self, fresh):
        api = dup_api(runs=self.runs(), fresh=fresh)
        run_dup(api)
        assert api.posts == []

    @pytest.mark.parametrize("relisted", [[older(), newer(), pr_run(300)], [older()], []])
    def test_keeps_when_the_newest_is_no_longer_the_same_run(self, relisted):
        api = dup_api(runs=self.runs(), relisted=relisted, fresh={150: older(), 200: newer()})
        run_dup(api)
        assert api.posts == []

    @pytest.mark.parametrize(
        "patch",
        [
            {"state": "closed"},
            {"head": {"sha": OTHER_SHA, "repo": {"full_name": "T/T"}}},
            {"head": {"sha": SHA, "repo": {"full_name": "someone/T"}}},
            {"head": {"sha": SHA, "repo": None}},
        ],
    )
    def test_keeps_when_the_pr_moved_on_closed_or_is_a_fork(self, patch):
        api = dup_api(runs=self.runs(), pull={**PULL, **patch})
        run_dup(api)
        assert api.posts == []

    def test_a_single_run_means_nothing_to_do(self):
        api = dup_api(runs=[newer()])
        run_dup(api)
        assert api.posts == []
        assert not any(p.startswith(f"/pulls/{PR}") for _m, p in api.calls)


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

    def test_ci_workflow_identity_matches_what_the_script_filters_on(self):
        text = CI_YML.read_text("utf-8")
        assert re.match(r"name: CI\n", text)
        assert cwr.CI_WORKFLOW_PATH == ".github/workflows/ci.yml"
        assert (ROOT / cwr.CI_WORKFLOW_PATH).is_file()

    def test_ci_concurrency_group_is_per_event_and_sha(self):
        """同 SHA 的几轮进同一个组、互不取消：取消了较旧的，最新那一轮才起跑。"""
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
        # 能写的只有 actions；读 PR 要一个只读权限，不靠「公开仓库恰好可读」
        granted = dict(
            line.split("#")[0].strip().split(": ") for line in job.splitlines() if line.strip()
        )
        assert granted == {
            "contents": "read",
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
