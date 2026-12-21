#!/usr/bin/env python3
"""每晚的 Lab 检查还有没有**在给出绿**：main 上 72 小时内没有一次成功就红（issue #287）。

为什么需要这一道：夜跑红了看得见，**没跑**看不见——定时触发会被 GitHub 整槽丢弃，workflow 也可能被停用，
沉默与「没事」长得一模一样。2026-12-02 至 12-11 的 200 个 main 提交里旧的 lab/main 一次都没成功过，
整段时间没有任何红灯。

判据只数 `nightly.yml` 在 main 上的汇总 job `Lab checks`（六项全成功才成功）：夜跑里别的 job 红不连累它，
也不能替它作证。按 job 的 `completed_at` 算年龄。红了应由人去看红在哪，本脚本只回答「还有没有人在给出绿」。

用法：
    python3 scripts/check_lab_freshness.py                   # 走 GitHub API
    python3 scripts/check_lab_freshness.py --jobs-json f.json  # 离线 fixture
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import sys
import urllib.error
import urllib.request

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

REPO = os.environ.get("GITHUB_REPOSITORY", "Tavotto/Tavotto")
WORKFLOW = "nightly.yml"
#: `nightly.yml::lab-checks-result` 的显示名。
JOB_NAME = "Lab checks"
#: issue #287 / 用户 12-12 批准：72 小时。每晚一次，容得下连续丢两晚，仍远短于「连红一周无人知晓」。
MAX_AGE_HOURS = 72
#: run 的创建时刻早于 job 的完成时刻：多往前看这么久，不漏掉窗口边上的那一次。
RUN_SLACK_HOURS = 12

OK = "OK"
STALE = "STALE"
NO_SUCCESS = "NO_SUCCESS"
#: 窗口内一次夜跑都没有：没触发、被停用，或者问错了地方。
NO_DATA = "NO_DATA"


def _parse(ts: str) -> _dt.datetime:
    return _dt.datetime.fromisoformat(ts.replace("Z", "+00:00"))


def evaluate(
    jobs: list[dict], runs_seen: int, now: _dt.datetime, max_age_hours: float = MAX_AGE_HOURS
) -> tuple[str, float | None, str]:
    """→ (状态, 距最近一次成功的小时数, 给人看的一句话)。

    `jobs` 是窗口内夜跑的 job 记录（平铺，含 `name` / `conclusion` / `completed_at`）；
    `runs_seen` 是查到多少次夜跑，用来区分「没人跑」与「跑了但没有绿」。
    """
    if runs_seen <= 0:
        return (
            NO_DATA,
            None,
            f"{REPO} 的 main 上查不到最近的 {WORKFLOW} 运行：定时没触发、workflow 被停用，"
            "或者仓库 / 分支 / token 权限不对。",
        )
    ok = [
        j
        for j in jobs
        if j.get("name") == JOB_NAME
        and j.get("conclusion") == "success"
        and isinstance(j.get("completed_at"), str)
    ]
    if not ok:
        return (
            NO_SUCCESS,
            None,
            f"最近 {runs_seen} 次 {WORKFLOW} 里没有一次 `{JOB_NAME}` 成功，"
            "到它的运行页看 lab-checks 哪一项没绿。",
        )
    when = max(_parse(j["completed_at"]) for j in ok)
    age = (now - when).total_seconds() / 3600
    stamp = when.astimezone(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if age > max_age_hours:
        return (
            STALE,
            age,
            f"最近一次 `{JOB_NAME}` 成功是 {stamp}，距今 {age:.1f} 小时，超过阈值 "
            f"{max_age_hours} 小时。到 {WORKFLOW} 的运行页看这几晚为什么没有绿。",
        )
    return OK, age, f"最近一次 `{JOB_NAME}` 成功 {stamp}，距今 {age:.1f} 小时。"


def _get(url: str, token: str | None) -> object:
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            **({"Authorization": f"Bearer {token}"} if token else {}),
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        # **绝不打印响应体**，它可能回显我们发过去的 header
        print(f"::error::查询 GitHub API 失败: HTTP {exc.code}", file=sys.stderr)
        raise SystemExit(2) from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        print(f"::error::查询 GitHub API 失败: {type(exc).__name__}", file=sys.stderr)
        raise SystemExit(2) from None


def fetch_jobs(
    token: str | None, now: _dt.datetime, max_age_hours: float = MAX_AGE_HOURS
) -> tuple[list[dict], int]:
    """从新到旧逐次夜跑取 job，碰到窗口内的一次成功就停。夜跑还没整个跑完也看：汇总 job 可能先完成。"""
    since = (now - _dt.timedelta(hours=max_age_hours + RUN_SLACK_HOURS)).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    base = f"https://api.github.com/repos/{REPO}/actions"
    page = _get(
        f"{base}/workflows/{WORKFLOW}/runs?branch=main&created=%3E%3D{since}&per_page=100", token
    )
    runs = page.get("workflow_runs", []) if isinstance(page, dict) else []
    out: list[dict] = []
    seen = 0
    for run in runs:
        seen += 1
        rows = _get(f"{base}/runs/{run['id']}/jobs?per_page=100", token)
        out += rows.get("jobs", []) if isinstance(rows, dict) else []
        if evaluate(out, seen, now, max_age_hours)[0] == OK:
            break
    return out, seen


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--jobs-json", default=None, help="离线 fixture：{runs_seen, jobs}")
    ap.add_argument("--max-age-hours", type=float, default=MAX_AGE_HOURS)
    ap.add_argument("--now", default=None, help="覆盖当前时刻（ISO8601），供测试用")
    args = ap.parse_args(argv)

    now = _parse(args.now) if args.now else _dt.datetime.now(_dt.timezone.utc)
    if args.jobs_json:
        with open(args.jobs_json, encoding="utf-8") as fh:
            data = json.load(fh)
        jobs, seen = data.get("jobs", []), int(data.get("runs_seen", 0))
    else:
        jobs, seen = fetch_jobs(os.environ.get("GITHUB_TOKEN"), now, args.max_age_hours)

    status, _age, msg = evaluate(jobs, seen, now, args.max_age_hours)
    if status == OK:
        print(f"* {msg}")
        return 0
    # NO_DATA 与 NO_SUCCESS 也红：它们同样意味着「我们不知道还有没有人在给出绿」
    print(f"::error title=Lab 检查陈旧（{status}）::{msg}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
