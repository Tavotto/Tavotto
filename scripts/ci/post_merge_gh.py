#!/usr/bin/env python3
"""合入后全套检查的 GitHub 这一层：读运行记录、写 commit status / issue、请求重跑。

判断一律在 post_merge_verdict.py（纯函数）；这里只取事实、照结论动手。子命令：

* ``plan``          —— post-merge-suite.yml：这一轮要不要跑；
* ``judge``         —— post-merge-judge.yml：裁决已完成的轮次，必要时重跑一次失败部分、开 / 更新 issue、
  给出二分任务；
* ``bisect-report`` —— 把二分结果追加进 issue；
* ``signal``        —— 给交付执行器读的一行 JSON：ok / pause / unknown；
* ``release-check`` —— 发版前核验发布提交上的结论（没接进 release.yml，见细则「发版前核验」）。

只读 main 上的提交与运行记录，不读、不执行任何 PR 的内容。纯标准库。
全文规则见 docs/rules/ci/post-merge-suite.md；用例见 tests/test_post_merge_gh.py。
"""

from __future__ import annotations

import argparse
import http.client
import io
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

# workflow 里用 `python3 -I` 起本脚本：-I 不把脚本目录放进 sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent))

import post_merge_verdict as V  # noqa: E402

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / ".github" / "post-merge-suite.expected.json"
SUITE = "post-merge-suite.yml"
BOT = "github-actions[bot]"
#: 每次裁决回看多少轮（3 小时一轮，10 轮 ≈ 30 小时，够补上裁决器停摆的空档）。
RUN_WINDOW = 10
COMPANION_WINDOW = 10
#: 二分任务按系统分，workflow 里各有一个字面量 runs-on 的 job。
BISECT_OS = {"ubuntu-24.04": "linux", "macos-latest": "macos", "windows-latest": "windows"}
MAX_CASES = 50
#: 只读请求遇到 5xx、断线、响应没收全时，隔这么多秒再试（2026-12-25：一次断线就让整轮裁决作废）。
GET_RETRY_WAITS = (2, 8, 20)


class _NoAuthRedirect(urllib.request.HTTPRedirectHandler):
    """产物下载会 302 到对象存储，那边不认（也不该拿到）GitHub 的 token。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None:
            new.remove_header("Authorization")
        return new


class Api:
    def __init__(self, repo: str, token: str, base: str = "https://api.github.com"):
        self.repo = repo
        self._token = token
        self._base = base
        self._opener = urllib.request.build_opener(_NoAuthRedirect)

    def _request(self, method: str, path: str, body=None, **query) -> bytes:
        url = f"{self._base}/repos/{self.repo}/{path}"
        if query:
            url += "?" + urllib.parse.urlencode(query)
        req = urllib.request.Request(
            url,
            method=method,
            data=None if body is None else json.dumps(body).encode(),
            headers={
                "Authorization": f"Bearer {self._token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "post-merge-suite",
            },
        )
        # 只有 GET 重试：写操作断线时可能已经生效，重发会多一条评论 / 多一次重跑
        for wait in (*GET_RETRY_WAITS, None) if method == "GET" else (None,):
            try:
                with self._opener.open(req, timeout=60) as resp:
                    return resp.read()
            except (OSError, http.client.HTTPException) as err:
                answered = isinstance(err, urllib.error.HTTPError) and err.code < 500
                if answered or wait is None:
                    raise
            time.sleep(wait)
        raise AssertionError("unreachable")

    def get(self, path: str, **query):
        return json.loads(self._request("GET", path, **query) or b"null")

    def post(self, path: str, body=None):
        return json.loads(self._request("POST", path, body) or b"null")

    def patch(self, path: str, body):
        return json.loads(self._request("PATCH", path, body) or b"null")

    def download(self, path: str) -> bytes:
        return self._request("GET", path)


#: 每页条数。全套检查一轮有一百多个 job，GitHub 对 `/attempts/<n>/jobs?per_page=100` 稳定回 502，50 正常
#: （2026-12-24 实测；裁决因此停了十九小时）。
PAGE = 50


def pages(api, path: str, key: str | None = None, limit: int = 20, **query) -> tuple[list, bool]:
    """翻页取全；返回 (条目, 是否确认取全)。``key`` 给出时响应是 ``{total_count, <key>: []}``。"""
    out: list = []
    total = None
    for page in range(1, limit + 1):
        data = api.get(path, per_page=PAGE, page=page, **query)
        chunk = data[key] if key else data
        if key:
            total = data.get("total_count")
        out += chunk
        if len(chunk) < PAGE or (total is not None and len(out) >= total):
            return out, total is None or len(out) >= total
    return out, False


# ── 读事实 ──────────────────────────────────────────────────────────────


def latest_status(api, sha: str) -> tuple[V.StatusTag | None, str | None]:
    """(标签, 写入时间)。statuses 列表新到旧，取本套 context 的第一条。"""
    for status in api.get(f"commits/{sha}/statuses", per_page=100):
        if status.get("context") == V.STATUS_CONTEXT:
            return V.parse_tag(status.get("description")), status.get("created_at")
    return None, None


def suite_runs(api) -> list[dict]:
    """main 上本套最近的运行，新到旧。"""
    data = api.get(f"actions/workflows/{SUITE}/runs", branch="main", per_page=RUN_WINDOW)
    return data["workflow_runs"]


def attempt_jobs(api, run_id: int, attempt: int) -> tuple[list[dict], bool]:
    return pages(api, f"actions/runs/{run_id}/attempts/{attempt}/jobs", "jobs")


def is_ancestor_or_same(api, older: str, sha: str) -> bool:
    if older == sha:
        return True
    return api.get(f"compare/{older}...{sha}", per_page=1).get("status") == "ahead"


def companion_runs(api, workflow: str, sha: str) -> list[dict]:
    data = api.get(f"actions/workflows/{workflow}/runs", branch="main", per_page=30)
    mine = [r for r in data["workflow_runs"] if r.get("event") != "pull_request"]
    out = [r for r in mine[:COMPANION_WINDOW] if is_ancestor_or_same(api, r["head_sha"], sha)]
    for i, run in enumerate(out):
        if run.get("status") == "completed" and run.get("conclusion") == "cancelled":
            jobs, complete = pages(api, f"actions/runs/{run['id']}/jobs", "jobs", filter="all")
            evidence = V.cancelled_evidence(
                jobs, run.get("run_attempt", 1), listing_complete=complete
            )
            out[i] = {**run, "evidence": evidence}
    return out


def companion_states(api, sha: str, now: datetime) -> list[tuple[str, str, dict | None]]:
    return [
        (name, *V.companion_verdict(companion_runs(api, name, sha), sha, now))
        for name in V.COMPANIONS
    ]


def open_issues(api, label: str) -> list[dict]:
    """带标签、open、由 workflow 自己开的 issue（不含 PR）。"""
    found, _ = pages(api, "issues", labels=label, state="open")
    return [i for i in found if "pull_request" not in i and i["user"]["login"] == BOT]


def failed_cases_of(api, run_id: int, failed_jobs: list[str]) -> dict[tuple[str, str], list]:
    """红的 pytest 分片 → {(runner, python): [[classname, name]]}。取不到就少给，不猜。"""
    wanted = {V.junit_artifact_name(name): name for name in failed_jobs}
    wanted.pop(None, None)
    if not wanted:
        return {}
    artifacts, _ = pages(api, f"actions/runs/{run_id}/artifacts", "artifacts")
    groups: dict[tuple[str, str], list] = {}
    for artifact in artifacts:
        job = wanted.get(artifact["name"])
        if job is None or artifact.get("expired"):
            continue
        try:
            blob = api.download(f"actions/artifacts/{artifact['id']}/zip")
            with zipfile.ZipFile(io.BytesIO(blob)) as bundle:
                cases = V.failed_cases(bundle.read("junit.xml").decode("utf-8", "replace"))
        except (urllib.error.URLError, zipfile.BadZipFile, KeyError, SyntaxError, OSError) as exc:
            print(f"::warning::读不到 {artifact['name']} 的 junit：{exc}")
            continue
        version = V._FAST.match(job)
        key = (V.job_runner(job), version.group(1) if version else "3.13")
        groups.setdefault(key, []).extend(list(c) for c in cases)
    return {k: sorted(v)[:MAX_CASES] for k, v in groups.items() if v}


# ── plan ────────────────────────────────────────────────────────────────


def plan(api, sha: str, *, force: bool, now: datetime) -> tuple[bool, str]:
    """查不到的输入按「不让路、不跳过」处理：宁可多跑一轮。"""
    tag = None
    busy = stale_hours = None
    try:
        tag, _ = latest_status(api, sha)
        busy = sum(
            api.get("actions/workflows/ci.yml/runs", event="merge_group", status=s, per_page=1)[
                "total_count"
            ]
            for s in ("in_progress", "queued")
        )
        for run in suite_runs(api):
            seen, written = latest_status(api, run["head_sha"])
            if seen and seen.kind != "retry" and written:
                then = datetime.fromisoformat(written.replace("Z", "+00:00"))
                stale_hours = (now - then).total_seconds() / 3600
                break
    except (urllib.error.URLError, KeyError, ValueError) as exc:
        print(f"::warning::plan 查询失败，按要跑处理：{exc}")
    return V.plan_decision(
        head_tag=tag, active_merge_groups=busy, hours_since_last_verdict=stale_hours, force=force
    )


# ── judge ───────────────────────────────────────────────────────────────


def _ensure_label(api, name: str) -> None:
    try:
        api.post("labels", {"name": name, "color": "b60205"})
    except urllib.error.HTTPError as exc:
        if exc.code != 422:  # 422 = 已经有了
            raise


def _rerun(api, run_id: int) -> None:
    try:
        api.post(f"actions/runs/{run_id}/rerun-failed-jobs")
    except urllib.error.HTTPError as exc:
        # 同伴 workflow 另有自己的「失联重跑」，撞上了就等下一轮再看
        print(f"::warning::请求重跑 {run_id} 失败（HTTP {exc.code}），下一轮再看")


def _set_status(api, run: dict, verdict: V.Verdict) -> None:
    detail = "; ".join(verdict.failed or verdict.problems or verdict.flaky)
    api.post(
        f"statuses/{run['head_sha']}",
        {
            "state": V.status_state(verdict.kind),
            "context": V.STATUS_CONTEXT,
            "description": V.status_description(verdict, run["id"], detail),
            "target_url": run.get("html_url"),
        },
    )


def _suspects(api, state: dict) -> list[dict]:
    good, bad = state.get("last_green_sha"), state.get("first_red_sha")
    if not good or not bad:
        return []
    data = api.get(f"compare/{good}...{bad}", per_page=250)
    return V.suspects(
        [{"sha": c["sha"], "subject": c["commit"]["message"]} for c in data.get("commits", [])]
    )


def _last_green(api, older_runs: list[dict]) -> str | None:
    for run in older_runs:  # 新到旧
        tag, _ = latest_status(api, run["head_sha"])
        if tag and tag.kind in ("green", "flaky"):
            return run["head_sha"]
    return None


def _record_flaky(api, run: dict, verdict: V.Verdict) -> None:
    _ensure_label(api, V.LABEL_FLAKY)
    found = open_issues(api, V.LABEL_FLAKY)
    if not found:
        found = [
            api.post(
                "issues",
                {
                    "title": "[post-merge] 偶发记录（同一提交上重跑失败部分后通过）",
                    "body": "每条评论是一轮里第一次没过、只重跑失败部分后通过的 job。不暂停入队。",
                    "labels": [V.LABEL_FLAKY],
                },
            )
        ]
    lines = [f"`{run['head_sha'][:10]}` {run.get('html_url')}", *[f"- {n}" for n in verdict.flaky]]
    path = f"issues/{found[0]['number']}/comments"
    body = "\n".join(lines)
    # 同伴有了新结论会再判同一轮：同样的内容只记一次
    if all(c.get("body") != body for c in pages(api, path)[0]):
        api.post(path, {"body": body})


def _record_red(api, run: dict, verdict: V.Verdict, older: list[dict], now: datetime) -> dict:
    """开 / 更新红 issue，返回二分任务 ``{"issue": n, "linux": {...}, …}``（不做二分就是空）。"""
    groups = failed_cases_of(api, run["id"], verdict.failed)
    cases = sorted({"::".join(c) for group in groups.values() for c in group})
    found = open_issues(api, V.LABEL_RED)
    issue = max(found, key=lambda i: i["number"]) if found else None
    prev = V.decode_state(issue["body"]) if issue else None
    state = V.update_streak(
        prev,
        verdict,
        sha=run["head_sha"],
        run_id=run["id"],
        last_green_sha=None if prev and prev.get("status") == "red" else _last_green(api, older),
        failed_cases=cases,
        now=now,
    )
    state["run_ids"] = sorted(set(state["run_ids"]))
    sus = _suspects(api, state)
    if not state.get("bisect"):
        state["suspect_prs"] = sorted({s["pr"] for s in sus if s["pr"]})
    wanted = (
        bool(groups) and bool(state.get("last_green_sha")) and not state.get("bisect_requested")
    )
    if wanted:
        state["bisect_requested"] = True
    title, body = V.render_issue(state, sus, verdict, run.get("html_url", ""), api.repo)
    if issue:
        api.patch(f"issues/{issue['number']}", {"body": body})
        api.post(
            f"issues/{issue['number']}/comments",
            {"body": f"仍然红：`{run['head_sha'][:10]}` {run.get('html_url')}"},
        )
    else:
        _ensure_label(api, V.LABEL_RED)
        issue = api.post("issues", {"title": title, "body": body, "labels": [V.LABEL_RED]})
    if not wanted:
        return {}
    tasks: dict = {"issue": issue["number"]}
    # 同一系统只二分一组（多个 Python 版本一起红时取最低的那个）
    for (runner, python), found_cases in sorted(groups.items()):
        tasks.setdefault(
            BISECT_OS[runner],
            {
                "python": python,
                "good": state["last_green_sha"],
                "bad": state["first_red_sha"],
                "cases": found_cases,
            },
        )
    return tasks


def _record_green(api, run: dict) -> None:
    for issue in open_issues(api, V.LABEL_RED):
        state = V.decode_state(issue.get("body"))
        # 等于最新那轮红 = 同伴重跑后这一轮改判绿了，照样关
        if state and run["id"] < max(state.get("run_ids") or [0]):
            continue
        api.post(
            f"issues/{issue['number']}/comments",
            {"body": f"已恢复全绿：`{run['head_sha']}` {run.get('html_url')}"},
        )
        api.patch(f"issues/{issue['number']}", {"state": "closed", "state_reason": "completed"})


def judge_run(
    api, manifest: dict, run: dict, others: list[dict], now: datetime
) -> tuple[V.Verdict | None, dict]:
    """裁决一轮已完成的运行并落地。``others``：同一批运行（新到旧）。"""
    attempt = run.get("run_attempt", 1)
    first, first_complete = attempt_jobs(api, run["id"], 1)
    if not first and run.get("conclusion") == "cancelled":
        return None, {}  # 排队时就被更新的一轮顶掉，从没起过 job
    second = None
    second_complete = True
    rerun_started = ""
    if attempt >= 2:
        second, second_complete = attempt_jobs(api, run["id"], attempt)
        rerun_started = api.get(f"actions/runs/{run['id']}/attempts/2")["run_started_at"]
    verdict = V.judge(
        manifest,
        first,
        second,
        first_complete=first_complete,
        second_complete=second_complete,
        rerun_started_at=rerun_started,
    )
    if verdict.kind == "noop":
        return verdict, {}
    if verdict.kind == "retry":
        # 本套同时最多一轮：有别的轮次在跑时请求重跑，它只能排队、还可能被更新的排队顶掉
        if not any(r["id"] != run["id"] and r.get("status") != "completed" for r in others):
            _rerun(api, run["id"])
        _set_status(api, run, verdict)
        return verdict, {}
    if verdict.kind in ("green", "flaky"):
        states = companion_states(api, run["head_sha"], now)
        for _, state, found in states:
            if state == "rerun":
                _rerun(api, found["id"])
        verdict = V.combine(verdict, [(name, state) for name, state, _ in states])
        verdict.basis = [V.companion_ref(found) for _, _, found in states]
    newer = [r for r in others if r["id"] > run["id"]]
    older = [r for r in others if r["id"] < run["id"]]
    bisect: dict = {}
    if verdict.flaky and verdict.kind != "retry":  # 等同伴期间会反复判，别重复记
        _record_flaky(api, run, verdict)
    if verdict.kind == "red":
        if _last_green(api, newer) is None:  # 更新的提交已经全绿：这条旧红不再开 issue
            bisect = _record_red(api, run, verdict, older, now)
    elif verdict.kind in ("green", "flaky"):
        _record_green(api, run)
    # status 最后写：上面任何一步失败，下一轮还会再判这一轮
    _set_status(api, run, verdict)
    return verdict, bisect


def judge(api, manifest: dict, now: datetime) -> dict:
    runs = suite_runs(api)
    bisect: dict = {}
    for run in sorted(runs, key=lambda r: r["id"]):
        if run.get("status") != "completed":
            continue
        tag, _ = latest_status(api, run["head_sha"])
        if not V.needs_judging(run, tag):
            # 本套没变，但裁决用过的同伴结论有了更新的运行 / 尝试：再判一次
            if not (tag and tag.basis and tag.run_id == run["id"]):
                continue
            states = companion_states(api, run["head_sha"], now)
            if not V.companion_moved(tag.basis, [V.companion_ref(r) for _, _, r in states]):
                continue
        verdict, tasks = judge_run(api, manifest, run, runs, now)
        bisect = tasks or bisect
        if verdict:
            print(
                json.dumps(
                    {"run": run["id"], "sha": run["head_sha"], **verdict.to_json()},
                    ensure_ascii=False,
                )
            )
    return bisect


# ── 二分回填、信号、发版核验 ────────────────────────────────────────────


def bisect_report(api, issue_number: int, results: list[dict]) -> None:
    issue = api.get(f"issues/{issue_number}")
    state = V.decode_state(issue.get("body"))
    if not results:
        results = [{"summary": "二分没有跑出结果（见 post-merge-judge 的运行日志）。"}]
    summary = "\n\n".join(r["summary"] for r in results)
    suspects = [
        sha for r in results if r.get("status") != "premise-failed" for sha in r.get("suspects", [])
    ]
    body = issue.get("body") or ""
    if state is not None:
        subjects = [
            {"sha": sha, "subject": api.get(f"commits/{sha}")["commit"]["message"]}
            for sha in dict.fromkeys(suspects)
        ]
        prs = sorted({s["pr"] for s in V.suspects(subjects) if s["pr"]})
        state["bisect"] = {"summary": summary[:4000]}
        if prs:
            state["suspect_prs"] = prs
        start = body.find(f"<!-- {V.STATE_MARKER} ")
        body = body[:start] + V.encode_state(state)
        api.patch(f"issues/{issue_number}", {"body": body})
    api.post(f"issues/{issue_number}/comments", {"body": "### 二分定位\n\n" + V.defuse(summary)})


def signal(api) -> V.Signal:
    try:
        red = open_issues(api, V.LABEL_RED)
        tag = None
        for run in suite_runs(api):
            tag, written = latest_status(api, run["head_sha"])
            if tag:
                then = datetime.fromisoformat(written.replace("Z", "+00:00"))
                if (datetime.now(timezone.utc) - then).total_seconds() > 24 * 3600:
                    tag = None  # 一天没有新结论：不能再说 ok
                break
    except (urllib.error.URLError, KeyError, ValueError) as exc:
        return V.Signal("unknown", f"查询失败：{exc}")
    return V.signal_from(red, tag)


# ── 命令行 ──────────────────────────────────────────────────────────────


def _output(path: str | None, **values: str) -> None:
    if not path:
        return
    with open(path, "a", encoding="utf-8") as handle:
        for key, value in values.items():
            handle.write(f"{key}={value}\n")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="command", required=True)
    p = sub.add_parser("plan")
    p.add_argument("--sha", required=True)
    p.add_argument("--force", default="false")
    p.add_argument("--github-output")
    p = sub.add_parser("judge")
    p.add_argument("--github-output")
    p = sub.add_parser("bisect-report")
    p.add_argument("--issue", required=True, type=int)
    sub.add_parser("signal")
    p = sub.add_parser("release-check")
    p.add_argument("--sha", required=True)
    p.add_argument("--mode", default="observe")
    args = ap.parse_args(argv)
    api = Api(
        os.environ.get("GITHUB_REPOSITORY", "Tavotto/Tavotto"),
        os.environ.get("GH_TOKEN") or os.environ["GITHUB_TOKEN"],
    )
    now = datetime.now(timezone.utc)
    if args.command == "plan":
        run, reason = plan(api, args.sha, force=args.force == "true", now=now)
        print(json.dumps({"run": run, "reason": reason}, ensure_ascii=False))
        _output(args.github_output, run=str(run).lower(), reason=reason, sha=args.sha)
        return 0
    if args.command == "judge":
        manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
        bisect = judge(api, manifest, now)
        outputs = {
            name: json.dumps(bisect[name]) if name in bisect else "" for name in BISECT_OS.values()
        }
        _output(args.github_output, issue=str(bisect.get("issue", "")), **outputs)
        return 0
    if args.command == "bisect-report":
        results = [
            json.loads(os.environ[name.upper()])
            for name in BISECT_OS.values()
            if os.environ.get(name.upper())
        ]
        bisect_report(api, args.issue, results)
        return 0
    if args.command == "signal":
        print(json.dumps(asdict(signal(api)), ensure_ascii=False))
        return 0
    tag, _ = latest_status(api, args.sha)
    ok, lines = V.release_check(sha=args.sha, tag=tag, mode=args.mode)
    print("\n".join(lines))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
