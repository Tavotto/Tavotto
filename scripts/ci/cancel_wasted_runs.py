#!/usr/bin/env python3
"""取消两种纯粹白跑的 CI run：作废的合并组、同一 head SHA 上多余的排队 run。

由 `.github/workflows/cancel-wasted-runs.yml` 在默认分支上取这份脚本运行；规则全文与实证见
`docs/rules/ci/ci-lanes.md`「白跑的 run」。不 checkout、不执行 PR 的任何内容；事件里带来的
分支名、PR 号、SHA 只当数据（校验形状后进 API 路径，不进 shell）。

判断（纯函数，`tests/test_cancel_wasted_runs.py` 逐条覆盖）与 GitHub 调用分开：
  * `stale_group_verdict`  ：合并组的临时分支已确认不存在 → 取消它的 CI run。
  * `duplicate_verdict`    ：同 SHA 上排队中、一个 job 都没起过的 CI run，被前一轮完整覆盖 → 取消。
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
RUNNING = frozenset({"queued", "in_progress", "waiting", "requested"})

#: 刚建立的组可能短暂查不到分支：太新的 run 一律不碰。
MIN_GROUP_AGE_S = 300
#: 只看这么久以内建立的合并组 run（关键路径不到 2 小时；更早的不会还在跑）。
GROUP_WINDOW_H = 12
#: 第一次发现分支不存在之后，隔这么久再单独确认一次。
CONFIRM_WAIT_S = 45
#: 排队的 run 要比这更老才判（让标签事件在时间线里落定）。
MIN_PENDING_AGE_S = 10
#: 被取消的那一轮与「覆盖它」的前一轮，创建时间差不超过这个：只处理开 PR 时连打标签那一簇。
DUPLICATE_WINDOW_S = 300

FULL_CI = "full-ci"
#: ci.yml 里**读 PR 标签**的全部位置，除了 `full-ci` 的 `contains()` 之外就是这两个标签
#: （release-note-gate 的豁免、功能登记表的下线）。值与各自脚本里的常量逐字相同，
#: 单元测试对拍；ci.yml 里读标签的位置数也由测试钉住，新增一处读取会让测试红。
OUTCOME_LABELS = frozenset({"no-release-note", "feature:removal"})
CACHE_SEED_PREFIX = "cache seed ("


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


@dataclass(frozen=True)
class LabelFacts:
    """一个 PR 的标签事实：现在有哪些，以及历史上标签的增删事件。`complete` = 事件列全了。"""

    current: frozenset[str]
    events: tuple[tuple[str, str], ...]  # (labeled / unlabeled, 标签名)
    complete: bool


@dataclass(frozen=True)
class Peer:
    """同 SHA 上另一轮 CI run；`full_ci` = 这一轮是否带着 full-ci 起跑（True 才算证据，None = 看不出）。"""

    run: dict
    full_ci: bool | None


def full_ci_from_jobs(jobs: Sequence[dict] | None) -> bool | None:
    """从一轮的 job 列表判断它起跑时的 payload 带不带 `full-ci`。

    `cache-seed` 没有 needs，`if` 是「push，或 PR 且带 full-ci」：run 一创建它就按 payload 求值——
    带 full-ci 的 PR run 里它展开成 `cache seed (<os>, <rust>)` 并开始排队 / 运行；不带则是
    名字里还留着 `${{` 的 skipped。只有前一种算证据（True）；后一种是 False；列表里没有这个 job 是 None。
    """
    if not jobs:
        return None
    seeds = [j for j in jobs if str(j.get("name", "")).startswith(CACHE_SEED_PREFIX)]
    if not seeds:
        return None
    if any("${{" not in j["name"] and j.get("conclusion") != "skipped" for j in seeds):
        return True
    if all("${{" in j["name"] and j.get("conclusion") == "skipped" for j in seeds):
        return False
    return None


def _peer_covers(
    candidate: dict, peer: Peer, *, pr_number: int, head_sha: str, need_full_ci: bool
) -> str | None:
    """这一轮 peer 能不能覆盖 candidate；返回不覆盖的理由，None = 覆盖。"""
    run = peer.run
    if not is_ci_run(run) or run.get("event") != "pull_request":
        return "peer-not-pr-ci"
    if run.get("head_sha") != head_sha:
        return "peer-other-sha"
    if not _has_pr(run, pr_number):
        return "peer-pr-unknown"
    if run.get("id", 0) >= candidate.get("id", 0):
        return "peer-not-earlier"
    status, conclusion = run.get("status"), run.get("conclusion")
    if not (status in RUNNING or (status == "completed" and conclusion == "success")):
        return "peer-failed-or-cancelled"
    started, created = parse_time(run.get("created_at")), parse_time(candidate.get("created_at"))
    if started is None or created is None:
        return "peer-time-unknown"
    gap = (created - started).total_seconds()
    if not 0 <= gap <= DUPLICATE_WINDOW_S:
        return "peer-outside-burst-window"
    if need_full_ci and peer.full_ci is not True:
        return "peer-full-ci-unproven"
    return None


def _has_pr(run: dict, pr_number: int) -> bool:
    return any(p.get("number") == pr_number for p in run.get("pull_requests") or [])


def duplicate_verdict(
    candidate: dict,
    *,
    candidate_jobs_total: int | None,
    peers: Sequence[Peer],
    labels: LabelFacts | None,
    pr_number: int,
    head_sha: str,
    now: datetime,
) -> Verdict:
    """同 SHA 上排队中的 `candidate` 要不要取消。

    取消它的前提——它**与前一轮做的事完全一样**：
      * 它从没起过 job（`pending` 且 jobs 总数 == 0：不产生 check run，不会在 SHA 上留红）；
      * 摘掉 full-ci 的 run 另有语义（Gate 按 full-ci 判红），整个 PR 只要有过这类事件就不碰；
      * 影响判定结果的标签（full-ci / 豁免发行说明 / 下线功能）：PR 上从没出现过 → 它与前一轮只可能差
        无关标签；出现过的只有 full-ci，且前一轮已带着 full-ci 起跑（job 里有展开的 cache seed）；
        另两个标签出现过就不判；
      * 前一轮（id 更小、同 PR、同 SHA）仍在跑或已成功，且与它在同一簇事件里（创建相差 ≤ 5 分钟）。
    """
    if not is_ci_run(candidate) or candidate.get("event") != "pull_request":
        return Verdict(False, "not-pr-ci")
    if candidate.get("head_sha") != head_sha:
        return Verdict(False, "other-sha")
    if not _has_pr(candidate, pr_number):
        return Verdict(False, "pr-unknown")
    if candidate.get("status") != "pending":
        return Verdict(False, "not-pending")
    if candidate.get("run_attempt", 1) != 1:
        return Verdict(False, "rerun")
    if candidate_jobs_total is None:
        return Verdict(False, "jobs-unknown")
    if candidate_jobs_total != 0:
        return Verdict(False, "has-jobs")
    created = parse_time(candidate.get("created_at"))
    if created is None or (now - created).total_seconds() < MIN_PENDING_AGE_S:
        return Verdict(False, "run-too-new")
    if labels is None or not labels.complete:
        return Verdict(False, "labels-unknown")
    seen = {name for _action, name in labels.events} | set(labels.current)
    if ("unlabeled", FULL_CI) in labels.events:
        return Verdict(False, "full-ci-unlabeled")
    if seen & OUTCOME_LABELS:
        return Verdict(False, "outcome-label-involved")
    need_full_ci = FULL_CI in seen
    reasons = []
    for peer in peers:
        why = _peer_covers(
            candidate, peer, pr_number=pr_number, head_sha=head_sha, need_full_ci=need_full_ci
        )
        if why is None:
            return Verdict(
                True, "covered-by-earlier-run" + ("-with-full-ci" if need_full_ci else "")
            )
        reasons.append(why)
    return Verdict(False, "no-covering-peer:" + (",".join(sorted(set(reasons))) or "none"))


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


def label_facts(api, pr_number: int) -> LabelFacts | None:
    try:
        pull = api.call(f"/pulls/{pr_number}")
    except ApiError:
        return None
    current = frozenset(label["name"] for label in pull.get("labels") or [])
    events, complete = paged(api, f"/issues/{pr_number}/events", None)
    pairs = tuple(
        (e["event"], e["label"]["name"])
        for e in events
        if e.get("event") in ("labeled", "unlabeled") and e.get("label")
    )
    return LabelFacts(current, pairs, complete)


def run_duplicates(
    api,
    *,
    pr_number: int,
    head_sha: str,
    now: datetime,
    dry_run: bool,
) -> list[tuple[int, Verdict]]:
    results: list[tuple[int, Verdict]] = []
    runs, complete = paged(
        api,
        f"/actions/workflows/{CI_WORKFLOW_FILE}/runs?event=pull_request&head_sha={head_sha}",
        "workflow_runs",
    )
    if not complete:
        print("::warning::没有列全这个 SHA 上的 CI run，不取消任何 run")
        return results
    pending = [r for r in runs if r.get("status") == "pending"]
    if not pending:
        print("这个 SHA 上没有排队中的 CI run，无事可做")
        return results
    # 先列 run、后读标签：任何一个被列出来的 run，它 payload 里的标签都早于下面这次读取。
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
    labels = label_facts(api, pr_number)
    peer_cache: dict[int, Peer] = {}

    def peers_for(candidate: dict) -> list[Peer]:
        out = []
        for run in runs:
            if run["id"] == candidate["id"]:
                continue
            if run["id"] not in peer_cache:
                jobs, ok = paged(
                    api, f"/actions/runs/{run['id']}/jobs?filter=latest", "jobs", max_pages=5
                )
                peer_cache[run["id"]] = Peer(run, full_ci_from_jobs(jobs) if ok else None)
            out.append(peer_cache[run["id"]])
        return out

    for candidate in pending:
        try:
            total = api.call(f"/actions/runs/{candidate['id']}/jobs?per_page=1").get("total_count")
        except ApiError:
            total = None
        verdict = duplicate_verdict(
            candidate,
            candidate_jobs_total=total,
            peers=peers_for(candidate),
            labels=labels,
            pr_number=pr_number,
            head_sha=head_sha,
            now=now,
        )
        results.append((candidate["id"], verdict))
        if not verdict.cancel:
            print(f"保留 run {candidate['id']}：{verdict.reason}")
            continue
        # 取消前再核一次：它此刻仍是排队中、仍没有任何 job。起了 job 的 run 绝不碰。
        fresh = _fresh_run(api, candidate["id"])
        try:
            fresh_total = api.call(f"/actions/runs/{candidate['id']}/jobs?per_page=1").get(
                "total_count"
            )
        except ApiError:
            fresh_total = None
        if not fresh or fresh.get("status") != "pending" or fresh_total != 0:
            print(f"保留 run {candidate['id']}：取消前它已经开始")
            continue
        if dry_run:
            print(f"::notice::[dry-run] 会取消 run {candidate['id']}（{verdict.reason}）")
        else:
            outcome = cancel_run(api, candidate["id"])
            print(
                f"::notice::取消同 SHA 上多余的排队 run {candidate['id']}（{verdict.reason}）：{outcome}"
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
    dup = sub.add_parser("duplicate-pr", help="取消同 SHA 上被前一轮覆盖的排队 run")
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
            run_duplicates(
                api, pr_number=args.pr, head_sha=args.head_sha, now=now, dry_run=args.dry_run
            )
    except Exception as exc:  # 白跑清理失败只是多跑一会儿，绝不让 workflow 红
        print(f"::warning::白跑清理中止：{type(exc).__name__}: {exc}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
