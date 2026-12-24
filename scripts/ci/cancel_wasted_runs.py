#!/usr/bin/env python3
"""取消两种纯粹白跑的 CI run：作废的合并组、同一 head SHA 上已被更新一轮取代的 run。

由 `.github/workflows/cancel-wasted-runs.yml` 在默认分支上取这份脚本运行；规则全文与实证见
`docs/rules/ci/ci-lanes.md`「白跑的 run」。不 checkout、不执行 PR 的任何内容；事件里带来的
分支名、PR 号、SHA 只当数据（校验形状后进 API 路径，不进 shell）。

判断（纯函数，`tests/test_cancel_wasted_runs.py` 逐条覆盖）与 GitHub 调用分开：
  * `stale_group_verdict`  ：合并组的临时分支已确认不存在 → 取消它的 CI run。
  * `superseded_verdict`   ：同 SHA 上还有更新的一轮活着 → 取消较旧的、没结束的那一轮；
                             最新一轮绝不取消（必过检查只认它）。
任何一处读不全、读不到、读出空、判不清，一律不取消。失败也不让 workflow 红：退出码恒为 0。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

CI_WORKFLOW_FILE = "ci.yml"
CI_WORKFLOW_PATH = ".github/workflows/ci.yml"
CI_WORKFLOW_NAME = "CI"
QUEUE_PREFIX = "gh-readonly-queue/"
#: 合并组临时分支名的形状（`gh-readonly-queue/main/pr-123-<40 位 sha>`）；形状不对不碰。
QUEUE_BRANCH = re.compile(r"^gh-readonly-queue/[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)*$")
SHA = re.compile(r"^[0-9a-f]{40}$")
#: 还没结束的 run 状态（GitHub 的 `status` 取值）。
ACTIVE = ("queued", "in_progress", "waiting", "pending", "requested")

#: 刚建立的组可能短暂查不到分支：太新的 run 一律不碰。
MIN_GROUP_AGE_S = 300
#: 只看这么久以内建立的合并组 run（关键路径不到 2 小时；更早的不会还在跑）。
GROUP_WINDOW_H = 12
#: 第一次发现分支不存在之后，隔这么久再单独确认一次。
CONFIRM_WAIT_S = 45
#: 被取消的那一轮与最新一轮的创建时间差不超过这个：只处理开 PR 时连打标签那一簇。
#: 同 SHA 那一类不设最小年龄：判断只看 run id 与状态，刚建的一轮还没列出来时只会少取消。
DUPLICATE_WINDOW_S = 300


# ─────────────────────────────── 纯函数：判断 ───────────────────────────────


@dataclass(frozen=True)
class Verdict:
    cancel: bool
    reason: str


def parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def is_ci_run(run: dict) -> bool:
    return run.get("path") == CI_WORKFLOW_PATH and run.get("name") == CI_WORKFLOW_NAME


def stale_group_candidate(run: dict, *, now: datetime, listing: frozenset[str] | None) -> Verdict:
    """合并组 run 是不是「分支已不在」的候选（还要两次单独确认才取消）。

    `listing` = 当前全部 `refs/heads/gh-readonly-queue/…` 的集合；`None` = 没列成 / 没列全。
    """
    if not is_ci_run(run):
        return Verdict(False, "not-ci-workflow")
    if run.get("event") != "merge_group":
        return Verdict(False, "not-merge-group-event")
    if run.get("status") not in ACTIVE:
        return Verdict(False, "not-active")
    branch = run.get("head_branch")
    if not isinstance(branch, str) or not branch.startswith(QUEUE_PREFIX):
        return Verdict(False, "not-queue-branch")
    if not QUEUE_BRANCH.match(branch):
        return Verdict(False, "odd-branch-name")
    created = parse_time(run.get("created_at"))
    if created is None:
        return Verdict(False, "no-created-at")
    if (now - created).total_seconds() < MIN_GROUP_AGE_S:
        return Verdict(False, "run-too-new")
    if listing is None:
        return Verdict(False, "listing-failed")
    if not listing:
        return Verdict(False, "listing-empty")
    if f"refs/heads/{branch}" in listing:
        return Verdict(False, "ref-exists")
    return Verdict(True, "ref-missing-in-listing")


def confirmations_prove_absent(confirmations: Sequence[str]) -> bool:
    """两次独立的单个分支查询都明确说「不存在」（404）；`unknown` / `present` / 少于两次都不算。"""
    return len(confirmations) >= 2 and all(c == "absent" for c in confirmations)


def stale_group_verdict(
    run: dict,
    *,
    now: datetime,
    listing: frozenset[str] | None,
    confirmations: Sequence[str],
) -> Verdict:
    first = stale_group_candidate(run, now=now, listing=listing)
    if not first.cancel:
        return first
    if not confirmations_prove_absent(confirmations):
        return Verdict(False, "ref-absence-unconfirmed")
    return Verdict(True, "ref-confirmed-absent")


def _has_pr(run: dict, pr_number: int) -> bool:
    return any(p.get("number") == pr_number for p in run.get("pull_requests") or [])


def newest_pr_run(runs: Sequence[dict], *, head_sha: str) -> dict | None:
    """这个 SHA 上 id 最大的一轮 PR CI（不论状态）；没有、或有一轮读不出 id → None。"""
    same = [
        r
        for r in runs
        if is_ci_run(r) and r.get("event") == "pull_request" and r.get("head_sha") == head_sha
    ]
    if not same or not all(isinstance(r.get("id"), int) for r in same):
        return None
    return max(same, key=lambda r: r["id"])


def superseded_verdict(
    candidate: dict, *, newest: dict | None, pr_number: int, head_sha: str
) -> Verdict:
    """同 SHA 上的 `candidate` 要不要取消：只取消被更新一轮取代、且还没结束的那一轮。

    必过检查只认这个 SHA 上最新的一轮，所以最新一轮绝不取消；它自己要还活着（否则旧的
    可能是唯一还会给出结论的一轮），两轮创建时间差 ≤ `DUPLICATE_WINDOW_S`，重跑不碰。
    """
    if not is_ci_run(candidate) or candidate.get("event") != "pull_request":
        return Verdict(False, "not-pr-ci")
    if candidate.get("head_sha") != head_sha:
        return Verdict(False, "other-sha")
    if not _has_pr(candidate, pr_number):
        return Verdict(False, "pr-unknown")
    if newest is None or not isinstance(candidate.get("id"), int):
        return Verdict(False, "newest-unknown")
    if candidate["id"] >= newest["id"]:
        return Verdict(False, "newest")
    if candidate.get("status") not in ACTIVE:
        return Verdict(False, "not-active")
    if candidate.get("run_attempt") != 1:
        return Verdict(False, "rerun")
    if not is_ci_run(newest) or newest.get("event") != "pull_request":
        return Verdict(False, "newest-not-pr-ci")
    if newest.get("head_sha") != head_sha:
        return Verdict(False, "newest-other-sha")
    if not _has_pr(newest, pr_number):
        return Verdict(False, "newest-pr-unknown")
    if newest.get("status") not in ACTIVE:
        return Verdict(False, "newest-not-alive")
    created, later = parse_time(candidate.get("created_at")), parse_time(newest.get("created_at"))
    if created is None or later is None:
        return Verdict(False, "time-unknown")
    if abs((later - created).total_seconds()) > DUPLICATE_WINDOW_S:
        return Verdict(False, "outside-burst-window")
    return Verdict(True, f"superseded-by-{newest['id']}")


# ─────────────────────────────── GitHub 调用 ───────────────────────────────


class ApiError(Exception):
    def __init__(self, status: int, message: str = ""):
        super().__init__(f"HTTP {status} {message}".strip())
        self.status = status


class Api:
    def __init__(self, repository: str, token: str):
        self.base = f"https://api.github.com/repos/{repository}"
        self.token = token

    def call(self, path: str, *, method: str = "GET"):
        request = urllib.request.Request(
            self.base + path,
            method=method,
            headers={
                "Authorization": f"Bearer {self.token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                body = response.read()
        except urllib.error.HTTPError as exc:
            raise ApiError(exc.code, exc.reason) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise ApiError(0, str(exc)) from exc
        return json.loads(body) if body else {}


def paged(api, path: str, key: str | None, *, max_pages: int = 20) -> tuple[list, bool]:
    """翻页读完；返回 (条目, 是否列全)。读失败、超页数、总数对不上都算没列全。"""
    items: list = []
    sep = "&" if "?" in path else "?"
    for page in range(1, max_pages + 1):
        try:
            data = api.call(f"{path}{sep}per_page=100&page={page}")
        except ApiError as exc:
            print(f"::notice::读不全 {path} 第 {page} 页：{exc}")
            return items, False
        batch = data.get(key, []) if key else data
        if not isinstance(batch, list):
            print(f"::notice::读不全 {path} 第 {page} 页：回答不是列表")
            return items, False
        items.extend(batch)
        total = data.get("total_count") if key and isinstance(data, dict) else None
        if total is not None and len(items) >= total:
            return items, True
        if len(batch) < 100:
            if total is not None:
                print(f"::notice::读不全 {path}：总数 {total}，只读到 {len(items)} 条")
            return items, total is None
    return items, False


def list_queue_refs(api) -> frozenset[str] | None:
    items, complete = paged(api, f"/git/matching-refs/heads/{QUEUE_PREFIX}", None)
    if not complete:
        return None
    return frozenset(i["ref"] for i in items if isinstance(i, dict) and "ref" in i)


def ref_state(api, branch: str) -> str:
    """`present` / `absent`（明确 404）/ `unknown`（其余一切）。"""
    try:
        api.call(f"/git/ref/heads/{urllib.parse.quote(branch, safe='/')}")
    except ApiError as exc:
        return "absent" if exc.status == 404 else "unknown"
    return "present"


def cancel_run(api, run_id: int) -> str:
    try:
        api.call(f"/actions/runs/{run_id}/cancel", method="POST")
    except ApiError as exc:
        return f"cancel-failed:{exc}"
    return "cancelled"


def _fresh_run(api, run_id: int) -> dict | None:
    try:
        return api.call(f"/actions/runs/{run_id}")
    except ApiError:
        return None


def run_stale_groups(
    api,
    *,
    now: datetime,
    dry_run: bool,
    wait: Callable[[float], None] = time.sleep,
    confirm_wait: float = CONFIRM_WAIT_S,
    only_run: int | None = None,
) -> list[tuple[int, Verdict]]:
    """扫描未结束的合并组 CI run，取消分支已确认不存在的。

    `only_run`：只评估这一个 run（用于对历史 run 做只读演示，此时跳过「未结束」的状态判断）。
    """
    if only_run is not None:
        run = _fresh_run(api, only_run)
        runs = [dict(run, status="in_progress")] if run else []
        complete = bool(run)
    else:
        # 不按 `status=` 分五次查：2026-12-22 上线后四次真跑（合并组事件三次、定时一次）全部「没有列全」，
        # 用个人令牌查同样五个地址却都列得全。一次列出近几小时的，状态在本地筛；读不全时 `paged` 会写明原因。
        since = (now - timedelta(hours=GROUP_WINDOW_H)).strftime("%Y-%m-%dT%H:%M:%SZ")
        runs, complete = paged(
            api,
            f"/actions/workflows/{CI_WORKFLOW_FILE}/runs?event=merge_group"
            f"&created={urllib.parse.quote(f'>={since}', safe='')}",
            "workflow_runs",
        )
        runs = [r for r in runs if r.get("status") in ACTIVE]
    results: list[tuple[int, Verdict]] = []
    if not complete:
        print("::warning::没有列全未结束的合并组 run，本轮不取消任何 run")
        return results
    listing = list_queue_refs(api)
    candidates = []
    for run in runs:
        first = stale_group_candidate(run, now=now, listing=listing)
        results.append((run["id"], first))
        print(f"合并组 run {run['id']} {run.get('head_branch')}：{first.reason}")
        if first.cancel:
            candidates.append(run)
    if not candidates:
        return results
    states = {r["id"]: [ref_state(api, r["head_branch"])] for r in candidates}
    wait(confirm_wait if only_run is None else 0)
    for run in candidates:
        states[run["id"]].append(ref_state(api, run["head_branch"]))
    for run in candidates:
        final = stale_group_verdict(
            run, now=now, listing=listing, confirmations=tuple(states[run["id"]])
        )
        results = [(i, final if i == run["id"] else v) for i, v in results]
        if not final.cancel:
            print(f"保留合并组 run {run['id']}：{final.reason} {states[run['id']]}")
            continue
        fresh = _fresh_run(api, run["id"]) if only_run is None else run
        if not fresh or fresh.get("status") not in ACTIVE:
            print(f"保留合并组 run {run['id']}：取消前已结束")
            continue
        if dry_run:
            print(f"::notice::[dry-run] 会取消作废合并组的 run {run['id']}（{run['head_branch']}）")
        else:
            outcome = cancel_run(api, run["id"])
            print(f"::notice::作废合并组的 run {run['id']}（{run['head_branch']}）：{outcome}")
    return results


def _full_name(side: dict | None) -> str | None:
    return ((side or {}).get("repo") or {}).get("full_name")


def list_pr_runs(api, head_sha: str) -> list[dict] | None:
    runs, complete = paged(
        api,
        f"/actions/workflows/{CI_WORKFLOW_FILE}/runs?event=pull_request&head_sha={head_sha}",
        "workflow_runs",
    )
    return runs if complete else None


def run_duplicates(
    api, *, pr_number: int, head_sha: str, dry_run: bool
) -> list[tuple[int, Verdict]]:
    results: list[tuple[int, Verdict]] = []
    runs = list_pr_runs(api, head_sha)
    if runs is None:
        print("::warning::没有列全这个 SHA 上的 CI run，不取消任何 run")
        return results
    newest = newest_pr_run(runs, head_sha=head_sha)
    older = [
        r
        for r in runs
        if newest is not None and r.get("status") in ACTIVE and r.get("id") != newest["id"]
    ]
    if not older:
        print("这个 SHA 上没有可能被取代的 CI run，无事可做")
        return results
    try:
        pull = api.call(f"/pulls/{pr_number}")
    except ApiError:
        print("::warning::读不到 PR，不取消任何 run")
        return results
    if (
        pull.get("state") != "open"
        or (pull.get("head") or {}).get("sha") != head_sha
        or _full_name(pull.get("head")) != _full_name(pull.get("base"))
        or _full_name(pull.get("base")) is None
    ):
        print("PR 已关闭、已有新提交或来自 fork，不处理")
        return results
    for candidate in older:
        verdict = superseded_verdict(
            candidate, newest=newest, pr_number=pr_number, head_sha=head_sha
        )
        results.append((candidate["id"], verdict))
        if not verdict.cancel:
            print(f"保留 run {candidate['id']}：{verdict.reason}")
            continue
        # 取消前重读：最新的仍是同一轮、仍活着，较旧的仍没结束。
        relisted = list_pr_runs(api, head_sha)
        again = newest_pr_run(relisted, head_sha=head_sha) if relisted is not None else None
        fresh = _fresh_run(api, candidate["id"])
        fresh_newest = _fresh_run(api, newest["id"])
        if (
            again is None
            or again["id"] != newest["id"]
            or not fresh
            or not superseded_verdict(
                fresh, newest=fresh_newest, pr_number=pr_number, head_sha=head_sha
            ).cancel
        ):
            print(f"保留 run {candidate['id']}：取消前状态变了或读不到")
            continue
        if dry_run:
            print(f"::notice::[dry-run] 会取消 run {candidate['id']}（{verdict.reason}）")
        else:
            outcome = cancel_run(api, candidate["id"])
            print(
                f"::notice::取消同 SHA 上被取代的 run {candidate['id']}（{verdict.reason}）：{outcome}"
            )
    return results


def main(
    argv: list[str] | None = None, *, api=None, now: datetime | None = None, wait=time.sleep
) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="只报告，不取消")
    sub = parser.add_subparsers(dest="mode", required=True)
    stale = sub.add_parser("stale-groups", help="取消分支已不存在的合并组 CI run")
    stale.add_argument(
        "--explain-run",
        type=int,
        help="只读演示：评估这一个（可以是已结束的）合并组 run，强制 dry-run",
    )
    dup = sub.add_parser("duplicate-pr", help="取消同 SHA 上被更新一轮取代的 run")
    dup.add_argument("--pr", type=int, required=True)
    dup.add_argument("--head-sha", required=True)
    args = parser.parse_args(argv)
    if args.mode == "duplicate-pr" and not SHA.match(args.head_sha):
        print("::warning::head sha 形状不对，不处理")
        return 0
    try:
        api = api or Api(os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_TOKEN"])
        now = now or datetime.now(timezone.utc)
        if args.mode == "stale-groups":
            explain = args.explain_run
            run_stale_groups(
                api,
                now=now,
                dry_run=args.dry_run or explain is not None,
                wait=wait,
                only_run=explain,
            )
        else:
            run_duplicates(api, pr_number=args.pr, head_sha=args.head_sha, dry_run=args.dry_run)
    except Exception as exc:  # 白跑清理失败只是多跑一会儿，绝不让 workflow 红
        print(f"::warning::白跑清理中止：{type(exc).__name__}: {exc}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
