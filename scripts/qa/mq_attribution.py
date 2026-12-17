#!/usr/bin/env python3
"""合并队列失败归因（影子；只读 GitHub，不重跑、不改队列）。ADR 0244 第二期。

    python scripts/qa/mq_attribution.py collect --days 14      # 拉 merge_group 的 CI 运行，缓存到 ~/TavottoQA/mq/
    python scripts/qa/mq_attribution.py attribute              # 给每次失败归因，写 attribution.json
    python scripts/qa/mq_attribution.py report --weeks 1       # 周报 markdown（stdout，或 --out 文件）

缓存目录默认 ``~/TavottoQA/mq/``，可用 ``--cache`` 或环境变量 ``TAVOTTO_MQ_CACHE`` 改。布局：

* ``index.json``      窗口内所有 merge_group 的 CI 运行（成败都有，轻量），用于入队数、入队到合入时长、串联关系。
* ``failed/<id>.json`` 每次失败的详情：组内 PR、失败 job / step、日志里的失败用例与首行错误（取不到记 ``log_unavailable``）。
* ``prs/<N>.json``     PR 自己的提交时间线、PR CI 在各提交上的失败 job、之后推的提交改了哪些文件（只拉归因要用的）。
* ``attribution.json`` ``attribute`` 的结果；``collect`` 是增量的（已缓存的失败运行不再重拉）。

## 「组」怎么认

合并队列里每个 PR 各有一条 ``gh-readonly-queue/main/pr-<N>-<base_sha>`` 分支、各有自己的一次 CI 运行；``base_sha`` 要么是
main 上的提交，要么是排在前面那个 PR 的合并提交（= 前一条运行的 head_sha）。顺着 base_sha 反查 head_sha 就得到组内前序 PR。
合并提交只有一个父提交，所以 PR 自己的 head 取不到，按 PR 提交时间线取「运行开始前最后一个提交」（强推过的 PR 可能不准）。

## 归因（证据不足一律 unknown，不猜；顺序即优先级）

1. ``infra``：失败 job 没有失败步骤且日志 404（runner 失联 / 超时无结论）、conclusion 为 timed_out、失败步骤是准备类
   （安装 / 下载 / checkout / 缓存）、或日志命中 runner 关机 / dns / pypi / npm 超时等特征，且日志里没有失败用例。
2. ``flaky``：同一 PR、同一 head 的另一次合并组运行（同 base，或同样的组内前序）里，失败的那个 job 过了。
3. ``single_pr``：PR 自己的 PR CI 上同一 job + 同一用例红过；或该 PR 在失败之后推了改这个用例相关文件的提交；
   或组内前序 PR 自己的那次运行也以同一指纹失败（责任 PR 记在 ``blamed_pr``）。
4. ``combination``：组内有 ≥2 个 PR，每个 PR 都有单独不带其他成员的成功合并组运行，而且没有 single_pr 证据。
5. ``unknown``。

局限：flaky 只认「同输入重跑通过」，看不到 main 上的重跑；PR CI 同用例判断依赖 PR 提交时间线近似；「组合才红」只能旁证，
所以 combination 要求双方都有后续单独通过。这些都是故意偏保守——宁可 unknown。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from collections import Counter, defaultdict, deque
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

REPO = "Tavotto/Tavotto"
SCHEMA = 7
DEFAULT_CACHE = "~/TavottoQA/mq"
CATEGORIES = ("flaky", "single_pr", "combination", "cascade", "orphan_group", "infra", "unknown")
MAX_LOGS_PER_RUN = 3
MAX_LATER_COMMITS = 5
MAX_CALLS_PER_MIN = 50

BRANCH_RE = re.compile(r"gh-readonly-queue/[^/]+/pr-(\d+)-([0-9a-f]{7,40})$")
GATE_RE = re.compile(r"\bgate$")
ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
TS_RE = re.compile(r"^﻿?\d{4}-\d\d-\d\dT[\d:.]+Z ?")
SETUP_STEP_RE = re.compile(
    r"^(set up|install|安装|下载|download|setup|checkout|cache|restore|initialize|run actions/|post )",
    re.I,
)
INFRA_LOG_RE = re.compile(
    r"(runner has received a shutdown signal|lost communication with the server|"
    r"the self-hosted runner|ETIMEDOUT|ECONNRESET|EAI_AGAIN|Temporary failure in name resolution|"
    r"Could not resolve host|Read timed out|Connection timed out|ReadTimeoutError|"
    r"Max retries exceeded|RPC failed|No space left on device|operation was canceled)",
    re.I,
)
#: 「HTTP 5xx」这类字样在测试输出里太常见（测试本身就会造一个 500）：只认 ##[error] / gh: 开头的行
INFRA_ERRLINE_RE = re.compile(r"(HTTP 5\d\d|Service Unavailable|Bad Gateway)", re.I)
PY_HEADER_RE = re.compile(r"^_{2,} (\S.*?) _{2,}$")
PY_LOC_RE = re.compile(r"^(\S+\.py):\d+: ")
PY_FAIL_RE = re.compile(r"^(?:FAILED|ERROR) (\S+?)(?: - (.*))?$")
VITEST_FAIL_RE = re.compile(r"^\s*FAIL\s+(\S.*)$")
ERR_LINE_RE = re.compile(r"^(?:E\s+)?([A-Za-z_][\w.]*(?:Error|Exception|Failure)\b.*)$")


# ---------------------------------------------------------------- gh 封装


class NotFound(Exception):
    """HTTP 404（日志过期 / 取不回）。"""


class Gh:
    """只读 ``gh api``，带限速（和 pr-watch 共用同一账号配额）。``runner`` 可注入，测试不联网。"""

    def __init__(self, runner=None, max_per_min: int = MAX_CALLS_PER_MIN):
        self.runner = runner or self._real
        self.max_per_min = max_per_min
        self.stamps: deque[float] = deque()
        self.calls = 0

    @staticmethod
    def _real(path: str, raw: bool) -> str:
        if path.startswith("graphql:"):  # GraphQL：path 里 "graphql:" 之后是查询文本
            cmd = ["gh", "api", "graphql", "-f", f"query={path[len('graphql:') :]}"]
        else:
            cmd = ["gh", "api", "--allow-escape-sequences", path] if raw else ["gh", "api", path]
        p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if p.returncode != 0:
            msg = (p.stderr or "") + (p.stdout or "")
            if "HTTP 404" in msg or "BlobNotFound" in msg:
                raise NotFound(path)
            raise RuntimeError(f"gh api {path} 失败：{msg.strip()[:300]}")
        return p.stdout

    def _throttle(self) -> None:
        now = time.monotonic()
        while self.stamps and now - self.stamps[0] > 60:
            self.stamps.popleft()
        if len(self.stamps) >= self.max_per_min:
            time.sleep(max(0.0, 60 - (now - self.stamps[0])) + 0.5)
        self.stamps.append(time.monotonic())

    def api(self, path: str, raw: bool = False):
        self._throttle()
        self.calls += 1
        for attempt in range(3):
            try:
                out = self.runner(path, raw)
                return out if raw else json.loads(out)
            except RuntimeError:  # 5xx / 限流 / 连接被掐：退避重试，仍失败再抛
                if attempt == 2:
                    raise
                time.sleep(5 * (attempt + 1))


# ---------------------------------------------------------------- 工具


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def parse_ts(s: str | None) -> datetime | None:
    if not s:
        return None
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def minutes(a: str | None, b: str | None) -> float:
    x, y = parse_ts(a), parse_ts(b)
    return round((y - x).total_seconds() / 60, 1) if x and y else 0.0


def cache_dir(arg: str | None) -> Path:
    return Path(arg or os.environ.get("TAVOTTO_MQ_CACHE") or DEFAULT_CACHE).expanduser()


def load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def save_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")  # 先写临时文件再替换：中途被打断不留半截 JSON
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def parse_branch(branch: str) -> tuple[int, str] | None:
    m = BRANCH_RE.search(branch or "")
    return (int(m.group(1)), m.group(2)) if m else None


def norm_job(name: str) -> str:
    """去掉分片号：``frontend-test (3/4)`` → ``frontend-test (N/N)``；``backend-fast (3.10, 11)`` → ``backend-fast (3.10, N)``。"""
    name = re.sub(r"\(\d+/\d+\)", "(N/N)", name)
    return re.sub(r", \d+\)$", ", N)", name)


def norm_test(t: str) -> str:
    t = re.sub(r"\[.*\]$", "", t)  # pytest 参数化
    return t.strip()


def norm_msg(m: str, limit: int = 80) -> str:
    m = re.sub(r"0x[0-9a-fA-F]+|\b[0-9a-f]{7,40}\b", "H", m)
    m = re.sub(r"(?:[A-Za-z]:)?[\\/][\w.\\/-]+", "P", m)
    m = re.sub(r"\d+(?:\.\d+)?", "N", m)
    return re.sub(r"\s+", " ", m).strip()[:limit]


def fingerprint(job: dict) -> str:
    """指纹 = job（去分片号）+ 用例 + 错误首行（归一化）。"""
    tests = job.get("tests") or []
    test = norm_test(tests[0]) if tests else "-"
    err = norm_msg(job.get("first_error") or "")
    if not err and not tests:
        steps = job.get("failed_steps") or []
        if job.get("log_status") == "log_unavailable":
            err = "log_unavailable"
        elif steps:
            err = f"step:{steps[0]}"
    return f"{norm_job(job.get('name', '?'))} | {test} | {err or '-'}"


# ---------------------------------------------------------------- 日志解析


def parse_log(text: str) -> dict:
    """从 job 日志取失败用例、首行错误、infra 特征。取不到内容时 tests 为空。"""
    tests: list[str] = []
    first_error = ""
    signals: set[str] = set()
    orphan: set[str] = set()
    pending_vitest = False
    pending_py: str | None = None
    for raw in text.splitlines():
        line = TS_RE.sub("", ANSI_RE.sub("", raw)).rstrip()
        # 陈旧合并组（已被队列销毁、旧 run 没被取消）里 CLA 判定器的信号。脚本源码也会被回显，所以只认
        # 实际输出：以 "jq: error" 开头的行，或判定器输出的那行 JSON。
        if line.startswith("jq: error") and "candidate absent or ambiguous" in line:
            orphan.add("candidate_absent_or_ambiguous")
        if line.startswith("{") and "mergeQueue 位置、成员或候选不完整" in line:
            orphan.add("queue_incomplete")
        m = INFRA_LOG_RE.search(line)
        if m and not line.startswith("##[group]"):
            signals.add(m.group(1).lower())
        if line.startswith(("##[error]", "gh: ")):
            m = INFRA_ERRLINE_RE.search(line)
            if m:
                signals.add(m.group(1).lower())
        hm = PY_HEADER_RE.match(line)
        if hm:  # pytest 的 FAILURES 小节：「____ test_name ____」，文件名在该小节末尾的「path.py:行: 异常」
            if pending_py and pending_py not in tests:
                tests.append(pending_py)
            pending_py = hm.group(1)
            continue
        if pending_py:
            lm = PY_LOC_RE.match(line)
            if lm:
                tid = f"{lm.group(1)}::{pending_py}"
                if tid not in tests:
                    tests.append(tid)
                pending_py = None
                continue
            if not first_error and line.startswith("E "):
                first_error = line[1:].strip()
                continue
        pm = PY_FAIL_RE.match(line)
        if pm and "::" in pm.group(1):
            tid = pm.group(1)
            if tid not in tests:
                tests.append(tid)
            if not first_error and pm.group(2):
                first_error = pm.group(2).strip()
            continue
        vm = VITEST_FAIL_RE.match(line)
        if vm and " > " in vm.group(1):
            tid = vm.group(1).strip()
            if tid not in tests:
                tests.append(tid)
            pending_vitest = not first_error
            continue
        if pending_vitest:
            em = ERR_LINE_RE.match(line.strip())
            if em:
                first_error = em.group(1)
                pending_vitest = False
        if line.startswith("##[error]") and not first_error:
            msg = line[len("##[error]") :].strip()
            if not msg.startswith("Process completed with exit code"):
                first_error = msg
    if pending_py and pending_py not in tests:
        tests.append(pending_py)
    return {
        "tests": tests[:20],
        "first_error": first_error[:300],
        "infra_signals": sorted(signals),
        "orphan_signals": sorted(orphan),
    }


# ---------------------------------------------------------------- collect


def list_runs(gh: Gh, since: datetime, until: datetime | None = None) -> list[dict]:
    """窗口内所有 merge_group 的 CI 运行。GitHub 列表接口最多翻 1000 条，所以按天切窗口各自翻页。"""
    until = until or now_utc()
    out: dict[int, dict] = {}
    day = since.replace(hour=0, minute=0, second=0, microsecond=0)
    while day <= until:
        rng = f"{day.strftime('%Y-%m-%dT00:00:00Z')}..{day.strftime('%Y-%m-%dT23:59:59Z')}"
        page = 1
        while True:
            d = gh.api(
                f"/repos/{REPO}/actions/runs?event=merge_group&per_page=100&page={page}"
                f"&created={quote(rng, safe='')}"
            )
            runs = d.get("workflow_runs", [])
            for r in runs:
                parsed = parse_branch(r.get("head_branch", "")) if r.get("name") == "CI" else None
                if not parsed:
                    continue
                out[r["id"]] = {
                    "id": r["id"],
                    "pr": parsed[0],
                    "base_sha": parsed[1],
                    "head_sha": r["head_sha"],
                    "branch": r["head_branch"],
                    "conclusion": r.get("conclusion"),
                    "status": r.get("status"),
                    "started": r.get("run_started_at"),
                    "updated": r.get("updated_at"),
                    "attempt": r.get("run_attempt", 1),
                }
            if len(runs) < 100 or page >= 10:  # 单日不会到 1000；到了就是被截断
                if page >= 10:
                    print(f"警告：{rng} 超过 1000 条被截断", file=sys.stderr)
                break
            page += 1
        day += timedelta(days=1)
    return list(out.values())


def chain_of(run: dict, by_head: dict[str, dict]) -> list[int]:
    """组内 PR，从最前序到自己。

    base_sha 是前序运行的 head_sha 就接上；但前序已经合入 main 之后，新入队的 PR 的 base 同样等于那个提交
    （main 上的提交就是它的合并提交），所以只在前序运行**当时还没结束**（updated 晚于本运行开始）时才算同组。
    """
    prs, seen, cur = [run["pr"]], {run["id"]}, run
    while True:
        prev = by_head.get(cur["base_sha"]) or next(
            (r for h, r in by_head.items() if h.startswith(cur["base_sha"])), None
        )
        if not prev or prev["id"] in seen:
            return prs
        pu, cs = parse_ts(prev["updated"]), parse_ts(cur["started"])
        if pu is None or cs is None or pu <= cs:
            return prs
        seen.add(prev["id"])
        prs.insert(0, prev["pr"])
        cur = prev


def pick_primary(jobs: list[dict]) -> list[dict]:
    real = [j for j in jobs if not GATE_RE.search(j["name"])]
    for want in (("failure", "timed_out"), ("cancelled",)):
        got = [j for j in real if j.get("conclusion") in want]
        if got:
            return sorted(got, key=lambda j: j.get("started_at") or "")
    return [j for j in jobs if j.get("conclusion") in ("failure", "timed_out", "cancelled")]


def fetch_attempts(gh: Gh, run: dict) -> list[dict]:
    """同一个 run id 每次 attempt 的结论和各 job 结论（同输入重跑的证据）。只对 run_attempt > 1 的运行调用。"""
    out = []
    for n in range(1, run["attempt"] + 1):
        meta = gh.api(f"/repos/{REPO}/actions/runs/{run['id']}/attempts/{n}")
        jobs = gh.api(f"/repos/{REPO}/actions/runs/{run['id']}/attempts/{n}/jobs?per_page=100")[
            "jobs"
        ]
        out.append(
            {
                "n": n,
                "conclusion": meta.get("conclusion"),
                "started": meta.get("run_started_at"),
                "updated": meta.get("updated_at"),
                "jobs": {j["name"]: j.get("conclusion") for j in jobs},
            }
        )
    return out


def collect_failed_run(
    gh: Gh,
    run: dict,
    chain: list[int],
    attempt: int | None = None,
    attempts: list[dict] | None = None,
) -> dict:
    """``attempt`` 为 None：取最新一次 attempt（最终失败）；否则取指定的、后来被重跑到绿的那次失败 attempt。"""
    jobs_path = (
        f"/repos/{REPO}/actions/runs/{run['id']}/attempts/{attempt}/jobs?per_page=100"
        if attempt
        else f"/repos/{REPO}/actions/runs/{run['id']}/jobs?per_page=100&filter=latest"
    )
    jobs_raw = gh.api(jobs_path)["jobs"]
    primary = pick_primary(jobs_raw)
    out_jobs = []
    for i, j in enumerate(primary):
        steps = [
            s["name"] for s in j.get("steps", []) if s.get("conclusion") in ("failure", "cancelled")
        ]
        rec = {
            "id": j["id"],
            "name": j["name"],
            "conclusion": j.get("conclusion"),
            "duration_min": minutes(j.get("started_at"), j.get("completed_at")),
            "completed_at": j.get("completed_at"),
            "failed_steps": steps,
            "tests": [],
            "first_error": "",
            "infra_signals": [],
            "orphan_signals": [],
            "log_status": "not_fetched",
        }
        if i < MAX_LOGS_PER_RUN:
            try:
                text = gh.api(f"/repos/{REPO}/actions/jobs/{j['id']}/logs", raw=True)
                rec.update(parse_log(text))
                rec["log_status"] = "ok"
            except NotFound:
                rec["log_status"] = "log_unavailable"
        out_jobs.append(rec)
    # 本 run 自己最早的失败信号：失败 job 的完成时刻、失败 step 的完成时刻、失败 Gate 的完成时刻，取最早
    signals = []
    for j in jobs_raw:
        if j.get("conclusion") in ("failure", "timed_out"):
            signals.append(j.get("completed_at"))
            signals += [
                st.get("completed_at")
                for st in j.get("steps", [])
                if st.get("conclusion") == "failure"
            ]
    first_failure_at = min((x for x in signals if x), default=None)
    return {
        "schema": SCHEMA,
        "run_id": run["id"],
        "first_failure_at": first_failure_at,
        "attempt": attempt or run["attempt"],
        "final_failure": attempt is None,
        "attempts": attempts or [],
        "pr": run["pr"],
        "group_prs": chain,
        "head_sha": run["head_sha"],
        "base_sha": run["base_sha"],
        "conclusion": run["conclusion"],
        "started": run["started"],
        "updated": run["updated"],
        "wall_min": minutes(run["started"], run["updated"]),
        "jobs": out_jobs,
    }


def head_at(commits: list[dict], when: str | None) -> str | None:
    """运行开始前最后一个提交（近似该 PR 当时的 head）。"""
    t = parse_ts(when)
    best = None
    for c in commits:
        if t is None or parse_ts(c["date"]) <= t:
            best = c["sha"]
    return best


ORPHAN_REMOVAL_REASONS = {
    "manual"
}  # 与本 run 结论无关的移出原因（GraphQL RemovedFromMergeQueueEvent.reason）


def fetch_queue_events(gh: Gh, n: int) -> list[dict]:
    """PR 进出合并队列的事件，用 GraphQL 才带「移出原因」（manual / failed_checks / merged / branch_protection_failure）。
    合入时那次移出同时记一条 merged。"""
    q = (
        'query{repository(owner:"%s",name:"%s"){pullRequest(number:%d){'
        "timelineItems(itemTypes:[ADDED_TO_MERGE_QUEUE_EVENT,REMOVED_FROM_MERGE_QUEUE_EVENT],first:100){nodes{"
        "__typename ... on AddedToMergeQueueEvent{createdAt} "
        "... on RemovedFromMergeQueueEvent{createdAt reason}}}}}}" % (*REPO.split("/"), n)
    )
    nodes = gh.api("graphql:" + q)["data"]["repository"]["pullRequest"]["timelineItems"]["nodes"]
    out = []
    for e in nodes:
        if e["__typename"] == "AddedToMergeQueueEvent":
            out.append({"event": "added_to_merge_queue", "at": e["createdAt"]})
        else:
            out.append(
                {
                    "event": "removed_from_merge_queue",
                    "at": e["createdAt"],
                    "reason": e.get("reason"),
                }
            )
            if e.get("reason") == "merged":
                out.append({"event": "merged", "at": e["createdAt"]})
    return out


def ensure_pr(gh: Gh, cache: Path, n: int, refreshed: set[int] | None = None) -> dict:
    """PR 的提交时间线。每次 collect 对每个 PR 刷新一次（失败之后才推的修复提交要看得到）；
    已拉过的提交文件列表按 sha 保留。"""
    p = cache / "prs" / f"{n}.json"
    pr = load_json(p, None)
    if pr is None or (refreshed is not None and n not in refreshed):
        old_files = {c["sha"]: c.get("files") for c in (pr or {}).get("commits", [])}
        commits = gh.api(f"/repos/{REPO}/pulls/{n}/commits?per_page=100")
        pr = {
            "commits": [
                {
                    "sha": c["sha"],
                    "date": (c["commit"].get("committer") or c["commit"]["author"])["date"],
                    "files": old_files.get(c["sha"]),
                }
                for c in commits
            ],
            "ci": (pr or {}).get("ci", {}),
            "queue_events": fetch_queue_events(gh, n),
        }
        save_json(p, pr)
        if refreshed is not None:
            refreshed.add(n)
    return pr


def collect_pr_evidence(gh: Gh, cache: Path, rec: dict, refreshed: set[int] | None = None) -> None:
    """给失败运行里的每个组内 PR 补：PR CI 在其 head 上同名 job 的失败；失败后推的提交改了哪些文件。"""
    names = {
        norm_job(j["name"]) for j in rec["jobs"] if j["conclusion"] in ("failure", "timed_out")
    }
    for n in rec["group_prs"]:
        pr = ensure_pr(gh, cache, n, refreshed)
        dirty = False
        sha = head_at(pr["commits"], rec["started"])
        if sha and names and pr["ci"].get(sha) is None:
            try:
                pr["ci"][sha] = pr_ci_failures(gh, sha, names)
            except RuntimeError as e:  # PR CI 取不到：记 None（证据缺失），不拖垮这次失败的记录
                print(f"PR #{n} 的 CI 取不到：{e}", file=sys.stderr)
                pr["ci"][sha] = None
            dirty = True
        later = [c for c in pr["commits"] if parse_ts(c["date"]) > parse_ts(rec["started"])]
        for c in later[:MAX_LATER_COMMITS]:
            if c["files"] is None:
                d = gh.api(f"/repos/{REPO}/commits/{c['sha']}")
                c["files"] = [f["filename"] for f in d.get("files", [])]
                dirty = True
        if dirty:
            save_json(cache / "prs" / f"{n}.json", pr)


def pr_ci_failures(gh: Gh, sha: str, names: set[str]) -> list[dict] | None:
    """该提交上 pull_request 的 CI：与失败 job 同名（去分片号）的失败 job，附用例。取不到记 None。"""
    try:
        runs = gh.api(f"/repos/{REPO}/actions/runs?head_sha={sha}&event=pull_request&per_page=20")
    except NotFound:
        return None
    ci = [r for r in runs.get("workflow_runs", []) if r.get("name") == "CI"]
    if not ci:
        return []
    rid = max(ci, key=lambda r: r["id"])["id"]
    jobs = gh.api(f"/repos/{REPO}/actions/runs/{rid}/jobs?per_page=100&filter=latest")["jobs"]
    out, fetched = [], 0
    for j in jobs:
        if j.get("conclusion") not in ("failure", "timed_out") or norm_job(j["name"]) not in names:
            continue
        item = {"job": j["name"], "tests": [], "first_error": "", "log_status": "not_fetched"}
        if fetched < 1:
            fetched += 1
            try:
                item.update(
                    parse_log(gh.api(f"/repos/{REPO}/actions/jobs/{j['id']}/logs", raw=True))
                )
                item["log_status"] = "ok"
            except NotFound:
                item["log_status"] = "log_unavailable"
        out.append(item)
    return out


def cmd_collect(a) -> int:
    cache = cache_dir(a.cache)
    gh = Gh()
    since = now_utc() - timedelta(days=a.days)
    runs = list_runs(gh, since)
    # 前序运行可能在窗口之前：并入已有索引，避免组链断开
    old = {r["id"]: r for r in load_json(cache / "index.json", {"runs": []})["runs"]}
    for r in runs:
        old[r["id"]] = r
    allruns = sorted(old.values(), key=lambda r: r["started"] or "")
    by_head = {r["head_sha"]: r for r in allruns}
    done = 0
    refreshed: set[int] = set()
    todo: list[tuple[dict, int | None, list[dict]]] = []
    for r in runs:
        attempts: list[dict] = []
        if r["attempt"] > 1 and r["conclusion"] in ("failure", "timed_out", "success"):
            ap = cache / "attempts" / f"{r['id']}.json"
            attempts = load_json(ap, None)
            if attempts is None or len(attempts) != r["attempt"]:
                try:
                    attempts = fetch_attempts(gh, r)
                    save_json(ap, attempts)
                except RuntimeError as e:
                    print(f"跳过 run {r['id']} 的 attempts：{e}", file=sys.stderr)
                    attempts = []
        if r["conclusion"] in ("failure", "timed_out"):
            todo.append((r, None, attempts))
        elif r["conclusion"] == "success":
            # 先红后被重跑到绿的 attempt：同样是一次失败事件，而且是同输入的最硬证据
            for a in attempts:
                if a["n"] < r["attempt"] and a["conclusion"] in ("failure", "timed_out"):
                    todo.append(
                        ({**r, "started": a["started"], "updated": a["updated"]}, a["n"], attempts)
                    )
    for r, attempt, attempts in todo:
        key = f"{r['id']}-a{attempt}" if attempt else str(r["id"])
        p = cache / "failed" / f"{key}.json"
        cached = load_json(p, {})
        try:
            # 缓存以 run_attempt 为键：重跑后 attempt 变了就整条重取
            fresh = cached.get("schema") == SCHEMA and cached.get("attempt", 1) == (
                attempt or r["attempt"]
            )
            if fresh:
                # job / 日志详情不会变，照旧缓存；PR 时间线和 PR CI 证据每次都刷新
                collect_pr_evidence(gh, cache, cached, refreshed)
                continue
            rec = collect_failed_run(gh, r, chain_of(r, by_head), attempt, attempts)
            collect_pr_evidence(gh, cache, rec, refreshed)
        except RuntimeError as e:  # 单次失败不拖垮整轮；下次增量会重拉
            print(f"跳过 run {r['id']}：{e}", file=sys.stderr)
            continue
        save_json(p, rec)
        done += 1
    # 成功运行也要知道各 PR 当时的 head（flaky 判断），补 PR 时间线
    save_json(cache / "index.json", {"schema": SCHEMA, "runs": allruns})
    failed = sum(1 for r in runs if r["conclusion"] in ("failure", "timed_out"))
    print(
        f"{len(runs)} 次入队运行、{failed} 次失败（新拉 {done} 次详情）、gh 调用 {gh.calls} 次 → {cache}"
    )
    return 0


# ---------------------------------------------------------------- attribute


def related(test: str, files: list[str]) -> bool:
    """失败之后推的提交是否改了这个用例相关的文件：用例文件本身，或同名主干（去掉 test/spec 后缀）出现在被改文件名里。"""
    path = re.split(r"::| > ", test)[0].strip()
    base = Path(path).name
    stem = re.sub(r"(^test_|_test$|\.test$|\.spec$)", "", Path(base).stem)
    stem = re.sub(r"\.(test|spec)$", "", stem)
    for f in files:
        if f == path or f.endswith("/" + path) or path.endswith("/" + f):
            return True
        if len(stem) >= 4 and stem.lower() in Path(f).name.lower():
            return True
    return False


def main_job(rec: dict) -> dict | None:
    jobs = rec.get("jobs") or []
    for key in ("tests", "first_error"):
        for j in jobs:
            if j.get(key):
                return j
    return jobs[0] if jobs else None


def own_first_failure(rec: dict) -> str:
    """本 run 自己最早的失败信号；老记录没有就退回失败 job 完成时刻，再退回运行结束时刻。"""
    if rec.get("first_failure_at"):
        return rec["first_failure_at"]
    done = [jj["completed_at"] for jj in rec.get("jobs") or [] if jj.get("completed_at")]
    return min(done) if done else rec["updated"]


def orphan_evidence(rec: dict, ctx: dict) -> list[str]:
    ev: list[str] = []
    mine = own_first_failure(rec)
    # 组内成员本次入队之后、本 run 最早失败信号之前的非合入移出
    removals = []
    for n in rec["group_prs"]:
        evs = ctx["prs"].get(str(n), {}).get("queue_events") or []
        merged_at = {e["at"] for e in evs if e["event"] == "merged"}
        added = [
            e["at"]
            for e in evs
            if e["event"] == "added_to_merge_queue" and e["at"] <= rec["started"]
        ]
        if not added:
            continue
        for e in evs:
            if (
                e["event"] == "removed_from_merge_queue"
                and e["at"] not in merged_at
                and max(added) <= e["at"] < mine
            ):
                removals.append((n, e))
    for n, e in sorted(removals, key=lambda x: x[1]["at"]):
        if e.get("reason") in ORPHAN_REMOVAL_REASONS:
            ev.append(f"removed_{e['reason']}:pr{n}@{e['at']}")
            break
    if not ev and removals:
        preds = set(rec["group_prs"]) - {rec["pr"]}
        for n, e in sorted(removals, key=lambda x: x[1]["at"]):
            if rec["started"] >= e["at"]:
                continue
            for d in ctx["failed"]:
                if (
                    d["run_id"] != rec["run_id"]
                    and d.get("final_failure", True)
                    and d["pr"] != rec["pr"]
                    and preds & set(d["group_prs"])
                    and own_first_failure(d) < e["at"]
                ):
                    ev.append(f"destroyed_by:run{d['run_id']}")
                    ev.append(f"member_dequeued:pr{n}@{e['at']}")
                    break
            if ev:
                break
    # CLA 日志信号：candidate absent or ambiguous 是 ci.yml 里「本组的 base/head 在队列里找不到（或匹配到多个）」，
    # 单独就是销毁证据；queue_incomplete 是 cla_gate 的 _queue_entries 校验（重复位置 / id、缺字段、SHA 格式错）
    # 的统一报错，真正的 CLA 失败也会报这句，所以必须另有 (a) 或 (b) 才算。
    sig = [x for jj in rec.get("jobs") or [] for x in jj.get("orphan_signals", [])]
    for x in sig:
        if x != "queue_incomplete" or ev:
            ev.append(f"cla_stale_group_signal:{x}")
    return ev


def attribute_one(rec: dict, ctx: dict) -> dict:
    """返回 {category, evidence:[...], blamed_pr, fingerprint}。ctx 带 index（所有运行）、prs（PR 缓存）、failed（失败详情）。"""
    j = main_job(rec)
    if j is None:
        return {
            "category": "unknown",
            "evidence": ["no_failed_job_recorded"],
            "blamed_pr": None,
            "fingerprint": "-",
        }
    fp = fingerprint(j)
    ev: list[str] = []

    # -1. 孤儿组：这次运行属于已经被别的东西销毁的陈旧合并组（旧 run 没被取消、后来才红）。
    #     需要正面证据，证明是「别的」销毁了它，而不是本 run 自己失败导致 PR 被移出：
    #     (a) 移出原因是手动等与本 run 结论无关的；(b) 另一个失败 run 包含本组前序成员，先于移出失败，且本 run
    #     先于移出开跑；(c) CLA 判定器读到的陈旧组信号（run 自己读到的队列事实）。
    #     并且：移出不早于本 run 自己最早的失败信号时，一律不判（(c) 除外）。
    orphan = orphan_evidence(rec, ctx)
    if orphan:
        return {
            "category": "orphan_group",
            "evidence": orphan,
            "blamed_pr": None,
            "fingerprint": fp,
        }

    # 0. 同一个 run id 重跑：这次 attempt 里失败的 job，在之后的 attempt 里通过 —— 输入完全相同，最硬的 flaky 证据
    for a in sorted(rec.get("attempts") or [], key=lambda a: a["n"]):
        if a["n"] > rec.get("attempt", 1) and a["jobs"].get(j["name"]) == "success":
            return {
                "category": "flaky",
                "evidence": [f"same_run_rerun_green:attempt{a['n']}"],
                "blamed_pr": None,
                "fingerprint": fp,
            }
    runs = ctx["index"]
    by_head = {r["head_sha"]: r for r in runs}

    # 1. infra
    infra = []
    if not j.get("tests"):
        if j["log_status"] == "log_unavailable" and (
            not j["failed_steps"] or j["conclusion"] in ("cancelled", "timed_out")
        ):
            infra.append("log_404_no_conclusion")
        if j["conclusion"] == "timed_out":
            infra.append("job_timed_out")
        for s in j["failed_steps"]:
            if SETUP_STEP_RE.search(s):
                infra.append(f"setup_step_failed:{s}")
        infra += [f"log_signal:{s}" for s in j.get("infra_signals", [])]
    if infra:
        return {"category": "infra", "evidence": infra, "blamed_pr": None, "fingerprint": fp}

    pr = rec["pr"]
    prs = ctx["prs"]
    t0 = rec["started"]
    jname = norm_job(j["name"])

    # 2. flaky：另一次合并组运行里该 job 过了，且输入真的相同——同 base SHA、同一串成员、
    #    每个成员的 revision（head_at）都相同；拿不准（取不到 revision）就不判 flaky。
    members = rec["group_prs"]

    def revisions(when: str) -> list[str | None]:
        return [head_at(prs.get(str(n), {}).get("commits", []), when) for n in members]

    mine = revisions(t0)
    if all(mine):
        for r in runs:
            if r["pr"] != pr or r["id"] == rec["run_id"] or r["conclusion"] != "success":
                continue
            if r["base_sha"] != rec["base_sha"] or chain_of(r, by_head) != members:
                continue
            if revisions(r["started"]) != mine:
                continue
            return {
                "category": "flaky",
                "evidence": [
                    f"same_base:{rec['base_sha'][:9]}",
                    f"same_member_revisions:{','.join(m[:9] for m in mine)}",
                    f"passed_in_run:{r['id']}",
                ],
                "blamed_pr": None,
                "fingerprint": fp,
            }

    # 3. single_pr
    tests = {norm_test(t) for t in j.get("tests", [])}
    for n in rec["group_prs"]:
        pr_rec = prs.get(str(n), {})
        rev = head_at(pr_rec.get("commits", []), t0)  # 只认失败组当时该 PR 的 revision 上的 PR CI
        for sha, fails in ((rev, (pr_rec.get("ci") or {}).get(rev)),) if rev else ():
            for f in fails or []:
                if norm_job(f["job"]) != jname:
                    continue
                if tests and tests & {norm_test(t) for t in f.get("tests", [])}:
                    return {
                        "category": "single_pr",
                        "evidence": [f"pr_ci_same_test:{sha[:9]}"],
                        "blamed_pr": n,
                        "fingerprint": fp,
                    }
                if (
                    not tests
                    and f.get("first_error")
                    and norm_msg(f["first_error"]) == norm_msg(j.get("first_error", ""))
                ):
                    return {
                        "category": "single_pr",
                        "evidence": [f"pr_ci_same_error:{sha[:9]}"],
                        "blamed_pr": n,
                        "fingerprint": fp,
                    }
        for c in pr_rec.get("commits", []):
            if parse_ts(c["date"]) > parse_ts(t0) and c.get("files"):
                probes = list(tests) or [j.get("first_error", "")]
                if any(related(t, c["files"]) for t in probes if t):
                    return {
                        "category": "single_pr",
                        "evidence": [f"later_fix_commit:{c['sha'][:9]}"],
                        "blamed_pr": n,
                        "fingerprint": fp,
                    }
    for n in rec["group_prs"]:
        if n == pr:
            continue
        for other in ctx["failed"]:
            if other["pr"] == n and other["run_id"] != rec["run_id"]:
                oj = main_job(other)
                if oj and fingerprint(oj) == fp and fp.split(" | ")[1] != "-":
                    return {
                        "category": "single_pr",
                        "evidence": [f"predecessor_same_failure:run{other['run_id']}"],
                        "blamed_pr": n,
                        "fingerprint": fp,
                    }

    # 4. combination
    if len(rec["group_prs"]) >= 2:
        solo = []
        for n in rec["group_prs"]:
            others = set(rec["group_prs"]) - {n}
            ok = None
            for r in runs:
                if (
                    r["pr"] == n
                    and r["conclusion"] == "success"
                    and not (set(chain_of(r, by_head)) & others)
                    # 单独绿的证据要用同一个 revision：成员改过代码再单独绿的不算
                    and head_at(prs.get(str(n), {}).get("commits", []), r["started"])
                    == head_at(prs.get(str(n), {}).get("commits", []), t0)
                    and head_at(prs.get(str(n), {}).get("commits", []), t0)
                ):
                    ok = r
                    break
            if ok is None:
                break
            solo.append(f"pr{n}_solo_green:run{ok['id']}")
        else:
            return {
                "category": "combination",
                "evidence": solo,
                "blamed_pr": None,
                "fingerprint": fp,
            }
        ev.append("group>=2_but_not_all_solo_green")

    ev.append("no_decisive_evidence")
    return {"category": "unknown", "evidence": ev, "blamed_pr": None, "fingerprint": fp}


def load_ctx(cache: Path) -> dict:
    idx = load_json(cache / "index.json", {"runs": []})["runs"]
    failed = [load_json(p, None) for p in sorted((cache / "failed").glob("*.json"))]
    failed = [f for f in failed if f]
    prs = {p.stem: load_json(p, {}) for p in (cache / "prs").glob("*.json")}
    return {"index": idx, "failed": failed, "prs": prs}


def _cascade_source(rec: dict, own: dict, others: list[tuple[dict, dict]]) -> dict | None:
    """本次失败叠在更早的失败运行上、指纹相同（或同一种取不到日志的 infra 特征）、时间上重叠 —— 返回最早的源头记录。"""
    best = None
    for o, oa in others:
        if (
            o["run_id"] == rec["run_id"]
            or not o.get("final_failure", True)
            or oa["category"] == "orphan_group"
        ):
            continue
        if not set(o["group_prs"]) <= set(rec["group_prs"]) or o["pr"] == rec["pr"]:
            continue
        if not (parse_ts(o["started"]) < parse_ts(rec["started"]) < parse_ts(o["updated"])):
            continue
        same_fp = (
            own["fingerprint"] == oa["fingerprint"] and own["fingerprint"].split(" | ")[1] != "-"
        )
        same_infra = (
            own["category"] == "infra"
            and oa["category"] == "infra"
            and sorted(own["evidence"]) == sorted(oa["evidence"])
        )
        if not (same_fp or same_infra):
            continue
        if best is None or parse_ts(o["started"]) < parse_ts(best[0]["started"]):
            best = (o, oa)
    return best[0] if best else None


def attribute_all(ctx: dict) -> list[dict]:
    recs = sorted(ctx["failed"], key=lambda r: (r["started"] or "", r["run_id"]))
    own = {id(r): attribute_one(r, ctx) for r in recs}
    pairs = [(r, own[id(r)]) for r in recs]
    out, root = [], {}
    for rec in recs:
        a = dict(own[id(rec)])
        src = None
        if a["category"] != "orphan_group" and not a["evidence"][0].startswith(
            "same_run_rerun_green"
        ):
            src = _cascade_source(rec, a, pairs)
        row = {
            "run_id": rec["run_id"],
            "attempt": rec.get("attempt", 1),
            "final_failure": rec.get("final_failure", True),
            "pr": rec["pr"],
            "group_prs": rec["group_prs"],
            "started": rec["started"],
            "wall_min": rec["wall_min"],
            **a,
            "log_status": (main_job(rec) or {}).get("log_status"),
            "source_run": rec["run_id"],
            "own_category": a["category"],
        }
        if src is not None:
            row["source_run"] = root.get(src["run_id"], src["run_id"])
            row["category"] = "cascade"
            row["evidence"] = [f"cascade_of_run:{src['run_id']}"] + a["evidence"]
            row["blamed_pr"] = None
        root[rec["run_id"]] = row["source_run"]
        out.append(row)
    cat = {r["run_id"]: r["own_category"] for r in out}
    for r in out:
        r["source_category"] = cat.get(r["source_run"], r["own_category"])
        if r["category"] == "cascade":
            r["evidence"].insert(1, f"source_category:{r['source_category']}")
    return out


def cmd_attribute(a) -> int:
    cache = cache_dir(a.cache)
    res = attribute_all(load_ctx(cache))
    save_json(cache / "attribution.json", res)
    c = Counter(r["category"] for r in res)
    print(f"{len(res)} 次失败：" + "、".join(f"{k} {c.get(k, 0)}" for k in CATEGORIES))
    return 0


# ---------------------------------------------------------------- report


def percentile(vals: list[float], p: float) -> float | None:
    if not vals:
        return None
    s = sorted(vals)
    k = (len(s) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(s) - 1)
    return round(s[lo] + (s[hi] - s[lo]) * (k - lo), 1)


def build_report(ctx: dict, weeks: int, now: datetime) -> str:
    start = now - timedelta(weeks=weeks)
    runs = [r for r in ctx["index"] if (parse_ts(r["started"]) or now) >= start]
    failed_runs = [r for r in runs if r["conclusion"] in ("failure", "timed_out")]
    ids = {r["id"] for r in failed_runs}
    # 失败事件 = 最终失败的运行 + 先红后被重跑到绿的 attempt
    attr = [
        a
        for a in attribute_all(ctx)
        if (a["final_failure"] and a["run_id"] in ids)
        or (not a["final_failure"] and (parse_ts(a["started"]) or now) >= start)
    ]
    detail = {f["run_id"] for f in ctx["failed"] if f.get("final_failure", True)}
    missing = sorted(ids - detail)
    # 孤儿组（已被队列销毁的陈旧组空跑）不是踢人的失败：单列，不计入 failed_checks 与各项完整率
    orphans = [a for a in attr if a["category"] == "orphan_group"]
    attr_all = attr
    attr = [a for a in attr if a["category"] != "orphan_group"]
    n_enq, n_fail = len(runs), len(attr) + len(missing)
    cancelled = sum(1 for r in runs if r["conclusion"] == "cancelled")
    cnt = Counter(a["category"] for a in attr_all)
    known = len(attr) - cnt.get("unknown", 0)
    # 连带失败并到源头：独立失败事件 = 非 cascade 的次数；按源头算的完整率 = 独立事件里非 unknown 的比例
    indep = [a for a in attr if a["category"] != "cascade"]
    indep_known = sum(1 for a in indep if a["own_category"] != "unknown")

    # 入队到合入：每个 PR 的首次运行开始 → 成功运行结束
    first: dict[int, str] = {}
    for r in sorted(ctx["index"], key=lambda r: r["started"] or ""):
        first.setdefault(r["pr"], r["started"])
    waits = [
        minutes(first[r["pr"]], r["updated"])
        for r in runs
        if r["conclusion"] == "success" and r["pr"] in first
    ]

    by_fp: dict[str, dict] = defaultdict(
        lambda: {"min": 0.0, "n": 0, "cats": Counter(), "runs": [], "unavail": 0}
    )
    for a in attr:
        e = by_fp[a["fingerprint"]]
        e["min"] += a["wall_min"]
        e["n"] += 1
        e["cats"][a["category"]] += 1
        e["runs"].append(a["run_id"])
        e["unavail"] += a["log_status"] == "log_unavailable"
    top = sorted(by_fp.items(), key=lambda kv: -kv[1]["min"])[:3]

    def pct(x: int, d: int) -> str:
        return f"{100 * x / d:.0f}%" if d else "-"

    L = [
        f"# 合并队列失败归因周报（{start.strftime('%Y-%m-%d')} ~ {now.strftime('%Y-%m-%d')}）",
        "",
        f"- 入队运行 {n_enq} 次（merge_group 的 CI），失败 {n_fail} 次；**每百次入队 failed_checks = "
        f"{100 * n_fail / n_enq:.1f}**"
        if n_enq
        else "- 窗口内没有入队运行",
        f"- 另有 {cancelled} 次被取消（前序失败连带，不计入失败）",
        f"- **归因完整率（逐次口径，非 unknown；cascade 算已归因）：{pct(known, len(attr))}**"
        f"（{known}/{len(attr)}）",
        f"- **独立失败事件数（cascade 并到源头之后）：{len(indep)}**（逐次 {len(attr)} 次）；"
        f"**按源头算的归因完整率：{pct(indep_known, len(indep))}**（{indep_known}/{len(indep)}）",
        "- 入队到合入（分钟，按各 PR 首次入队运行开始到成功运行结束近似）："
        f"P50 {percentile(waits, 0.5)}，P95 {percentile(waits, 0.95)}（{len(waits)} 个成功运行）",
    ]
    if missing:
        L.append(f"- 注意：{len(missing)} 次失败还没拉详情（先跑 collect）：{missing[:10]}")
    orphan_min = sum(a["wall_min"] for a in orphans)
    L.insert(
        4,
        f"- **孤儿组空跑：{len(orphans)} 次、白跑 {orphan_min:.0f} 分钟**（不计入上面的 failed_checks 与完整率）",
    )
    L += [
        "",
        "## 各类占比（不含孤儿组）",
        "",
        "| 类别 | 次数 | 占失败 | 累计等待分钟 |",
        "|---|---|---|---|",
    ]
    for c in CATEGORIES:
        if c == "orphan_group":
            continue
        mins = sum(a["wall_min"] for a in attr if a["category"] == c)
        L.append(f"| {c} | {cnt.get(c, 0)} | {pct(cnt.get(c, 0), len(attr))} | {mins:.0f} |")
    L += ["", "## 浪费时间最多的前三个失败指纹", ""]
    if not top:
        L.append("（窗口内没有失败）")
    for i, (fp, e) in enumerate(top, 1):
        cats = "、".join(f"{k} {v}" for k, v in e["cats"].most_common())
        note = f"；其中 {e['unavail']} 次日志取不回（log_unavailable）" if e["unavail"] else ""
        L += [
            f"{i}. `{fp}`",
            f"   - 累计等待 {e['min']:.0f} 分钟、{e['n']} 次；归因：{cats}{note}",
            f"   - 运行：{', '.join(str(x) for x in e['runs'][:5])}",
        ]
    if orphans:
        L += ["", "## 孤儿组明细（正面证据）", ""]
        for o in sorted(orphans, key=lambda a: a["started"] or ""):
            L.append(
                f"- run {o['run_id']}（PR {'+'.join(str(n) for n in o['group_prs'])}，{o['wall_min']:.0f} 分钟）：{'; '.join(o['evidence'])}"
            )
    L += [
        "",
        "## 逐次明细",
        "",
        "| run | PR（组） | 类别 | 等待分钟 | 依据 |",
        "|---|---|---|---|---|",
    ]
    for a in sorted(attr_all, key=lambda a: a["started"] or ""):
        grp = "+".join(str(n) for n in a["group_prs"])
        L.append(
            f"| {a['run_id']} | {grp} | {a['category']} | {a['wall_min']:.0f} | {'; '.join(a['evidence'])[:120]} |"
        )
    return "\n".join(L) + "\n"


def cmd_report(a) -> int:
    ctx = load_ctx(cache_dir(a.cache))
    now = parse_ts(a.now) if a.now else now_utc()
    md = build_report(ctx, a.weeks, now)
    if a.out:
        Path(a.out).expanduser().parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).expanduser().write_text(md, encoding="utf-8")
        print(f"报告 → {a.out}")
    else:
        print(md)
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="合并队列失败归因（影子；只读 GitHub）")
    ap.add_argument(
        "--cache", help=f"缓存目录（默认 {DEFAULT_CACHE}，或环境变量 TAVOTTO_MQ_CACHE）"
    )
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("collect")
    c.add_argument("--days", type=int, default=14)
    sub.add_parser("attribute")
    r = sub.add_parser("report")
    r.add_argument("--weeks", type=int, default=1)
    r.add_argument("--out")
    r.add_argument("--now", help="测试用：把「现在」固定成某个 ISO 时间")
    a = ap.parse_args(argv)
    return {"collect": cmd_collect, "attribute": cmd_attribute, "report": cmd_report}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
