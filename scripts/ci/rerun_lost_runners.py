#!/usr/bin/env python3
"""Native ggplot2：只因托管 runner 失联而红的那一轮，自动重跑一次（#2738）。

由 `.github/workflows/native-ggplot-rerun.yml` 定时从 main 上运行；规则全文 docs/rules/ci/ci-lanes.md。
只读 GitHub 的运行记录，不 checkout、不执行 PR 的任何内容。判不出就不重跑。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

WORKFLOW = "native-ggplot.yml"
#: GitHub 在失联 job 的 check-run 上留的注解开头；测试失败、超时、取消都没有这一句。
LOST = "The hosted runner lost communication with the server."
WINDOW_HOURS = 24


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
        with urllib.request.urlopen(request, timeout=30) as response:
            body = response.read()
        return json.loads(body) if body else {}


def recent_runs(api, now: datetime) -> list[dict]:
    since = (now - timedelta(hours=WINDOW_HOURS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    created = urllib.parse.quote(f">={since}", safe="")
    runs: list[dict] = []
    for page in range(1, 11):
        batch = api.call(
            f"/actions/workflows/{WORKFLOW}/runs?created={created}&per_page=100&page={page}"
        )["workflow_runs"]
        runs.extend(batch)
        if len(batch) < 100:
            return runs
    raise RuntimeError("运行记录超过 1000 条，列不全就判不出哪一轮最新")


def newest_runs(runs: list[dict]) -> list[dict]:
    """每个分支、每种事件只留最新一轮：重跑旧的会经 concurrency 取消正在跑的新一轮。"""
    newest: dict[tuple, dict] = {}
    for run in runs:
        key = (run["event"], (run.get("head_repository") or {}).get("id"), run["head_branch"])
        if key not in newest or run["id"] > newest[key]["id"]:
            newest[key] = run
    return list(newest.values())


def why_not(api, run: dict) -> str | None:
    """不该重跑的理由；None = 这一轮只因 runner 失联而红。"""
    if run["status"] != "completed" or run["conclusion"] != "failure":
        return "没有红"
    if run["run_attempt"] != 1:
        return "已经重跑过"
    if run["event"] == "pull_request":
        pulls = api.call(f"/commits/{run['head_sha']}/pulls?per_page=100")
        if not any(p["state"] == "open" and p["head"]["sha"] == run["head_sha"] for p in pulls):
            return "PR 已关闭或已有新提交"
    listing = api.call(f"/actions/runs/{run['id']}/jobs?filter=latest&per_page=100")
    if listing["total_count"] != len(listing["jobs"]):
        return "任务没有列全"
    bad = [j for j in listing["jobs"] if j["conclusion"] not in ("success", "skipped")]
    if not bad:
        return "没有红的任务"
    for job in bad:
        # 步骤自己报了失败就是真失败，哪怕机器随后也失联了。
        if any(step["conclusion"] == "failure" for step in job.get("steps") or []):
            return f"真失败：{job['name']}"
        notes = api.call(f"/check-runs/{job['id']}/annotations?per_page=100")
        if not any((note.get("message") or "").startswith(LOST) for note in notes):
            return f"不是失联：{job['name']}"
    return None


def main(argv: list[str] | None = None, *, api=None, now: datetime | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="只报告，不重跑")
    args = parser.parse_args(argv)
    api = api or Api(os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_TOKEN"])
    for run in newest_runs(recent_runs(api, now or datetime.now(timezone.utc))):
        label = f"{run['event']} {run['head_branch']} {run['html_url']}"
        reason = why_not(api, run)
        if reason:
            print(f"跳过（{reason}）：{label}")
            continue
        if not args.dry_run:
            api.call(f"/actions/runs/{run['id']}/rerun-failed-jobs", method="POST")
        print(f"::notice::只因 runner 失联而红，重跑失败的任务：{label}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
