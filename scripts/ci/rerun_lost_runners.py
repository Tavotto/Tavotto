#!/usr/bin/env python3
"""只因云端机器出毛病而红的那一轮，自动重跑一次。两种跑法，规则全文 docs/rules/ci/ci-lanes.md：

* 默认：Native ggplot2 的 runner 失联（#2738），由 `native-ggplot-rerun.yml` 定时从 main 上运行。
* `--ci-pr`：CI 的 PR 轮，由 `ci-pr-rerun.yml` 在那一轮跑完时运行（`workflow_run`）。

只读 GitHub 的运行记录，不 checkout、不执行 PR 的任何内容。判不出就不重跑。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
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
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
        # 日志接口会 302 到对象存储：令牌只发给 api.github.com，不跟着重定向走。
        request.add_unredirected_header("Authorization", f"Bearer {self.token}")
        with urllib.request.urlopen(request, timeout=30) as response:
            body = response.read()
        if path.endswith("/logs"):
            return body.decode("utf-8", errors="replace")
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


# ───────────────────────── CI 的 PR 轮 ─────────────────────────

CI_WORKFLOW = "ci.yml"
#: 门禁任务只汇总别人的结论：不计数、不判。
CI_GATES = frozenset({"CI fast gate", "CI integration gate"})
MAX_RED_JOBS = 3
SHUTDOWN = "The runner has received a shutdown signal."
CANCELED = "The operation was canceled."
JOB_TIMEOUT = "The job has exceeded the maximum execution time of "

#: 由 runner / action 自动起名的步骤（名字里带版本号）。
ACTION_PREFIXES = (
    "Run actions/checkout@",
    "Run actions/setup-",
    "Run pnpm/action-setup@",
)
#: 下载失败只认 setup-*（checkout 只认卡住超时，不认它自己报的失败）。
SETUP_PREFIXES = ("Run actions/setup-", "Run pnpm/action-setup@")
#: 装依赖与取批准字体。
INSTALL_STEPS = frozenset(
    {
        "安装依赖",
        "安装依赖（科学栈按锁文件钉版本）",
        "装打包依赖",
        "装 Tavotto 与渲染依赖",
        "装 web 依赖",
        "装 Playwright 系统依赖：列包并识别镜像",
        "缓存 Playwright 系统依赖的 .deb 下载",
        "装 Playwright 的系统依赖",
        "装 Playwright 的浏览器",
        "Run pnpm install --frozen-lockfile",
        "缓存批准字体归档（恢复后仍逐项验 SHA-256）",
        "批准字体（按 allowlist 的 sha256 取到包内目录）",
    }
)
INSTALL_PREFIXES = ("装 web 依赖与本片的浏览器",)
#: 超时可认成机器问题的步骤。测试步骤、运行产品本身的步骤永远不在这里。
TIMEOUT_STEPS = INSTALL_STEPS | {"Set up job", "构建前端进包", "打 wheel"}
#: 下载失败可认的步骤。
DOWNLOAD_STEPS = INSTALL_STEPS | {"构建前端进包", "构建内置渲染 runtime"}
#: 出事步骤之前只许是这些：一个测试步骤都还没开始。没见过的名字按「可能是测试」处理。
BEFORE_STEPS = (
    TIMEOUT_STEPS
    | DOWNLOAD_STEPS
    | {
        "构建画布产物（e2e 与进包共用）",
        "构建画布产物进包",
        "构建画布产物给 e2e 用",
        "构建 Rust supervisor（tavotto-workerd）",
        "缓存 CPython 归档下载",
    }
)
BEFORE_PREFIXES = (
    *ACTION_PREFIXES,
    *INSTALL_PREFIXES,
    "Run dtolnay/rust-toolchain@",
    "Run Swatinem/rust-cache@",
)
#: 某一步失败后仍会跑的收尾步骤。
AFTER_PREFIXES = ("Post ", "Complete job", "上传", "失败时", "分片证据")

NETWORK = re.compile(
    r"HTTP Error 5\d\d|ERR_PNPM_FETCH_5\d\d|fetch failed|ETIMEDOUT|ECONNRESET|ECONNREFUSED|"
    r"EAI_AGAIN|WinError 10060|Connection timed out|Could not resolve host|Failed to resolve|"
    r"connection-failed|ReadTimeoutError|Read timed out|Failed to connect to"
)
#: 任何一条失败用例的痕迹（pytest 进度与汇总、Playwright、vitest、cargo）。
FAILED_TEST = re.compile(
    r"Z (?:\S+\.py )?[.sxXR]*[FE][.sxXRFE]*(?: +\[ *\d+%\])?\r?$|"
    r"\b[1-9]\d* (?:failed|errors?)\b[^\n]*\bin \d|"
    r"Z (?:\[gw\d+\] )?(?:\[ *\d+%\] )?(?:FAILED|ERROR) \S+::|::\S+ (?:FAILED|ERROR)\b|"
    r"=+ (?:FAILURES|ERRORS) =+|Z +✘ |Z +[1-9]\d* failed\r?$|"
    r"Tests +[1-9]\d* failed|test result: FAILED",
    re.M,
)
ANSI = re.compile(r"\x1b\[[0-9;]*m")


class Refuse(Exception):
    """这一轮不重跑的理由。"""


def _in(name: str, names, prefixes) -> bool:
    return name in names or name.startswith(prefixes)


def _log(api, job: dict) -> str | None:
    """job 日志；None = 平台没有这份日志（404，整机失联时常见）。别的错误照抛。"""
    try:
        text = api.call(f"/actions/jobs/{job['id']}/logs")
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return None
        raise
    text = ANSI.sub("", text)
    if FAILED_TEST.search(text):
        raise Refuse(f"日志里有失败用例：{job['name']}")
    return text


def _failed_part(log: str) -> str:
    """出错那一步的最后几十行：更早步骤里重试成功的网络告警不算数。"""
    lines = log.split("\n")
    error = next((i for i, line in enumerate(lines) if "##[error]" in line), None)
    if error is None:
        return ""
    start = max((i for i in range(error) if "##[group]Run " in lines[i]), default=0)
    return "\n".join(lines[max(start, error - 40) : error + 10])


def refuse_from_steps(job: dict) -> None:
    """只看步骤结论就能定的真失败，不花接口额度：报失败的步骤不在任何一张白名单里。"""
    for step in job.get("steps") or []:
        if step["conclusion"] == "failure" and not _in(
            step["name"], TIMEOUT_STEPS | DOWNLOAD_STEPS, (*SETUP_PREFIXES, *INSTALL_PREFIXES)
        ):
            raise Refuse(f"真失败（不是下载步骤）：{job['name']} · {step['name']}")


def machine_fault(api, job: dict) -> str:
    """这个红任务是哪一类机器故障；认不出就抛 Refuse。"""
    name = job["name"]
    steps = sorted(job.get("steps") or [], key=lambda step: step.get("number", 0))
    failed = [i for i, step in enumerate(steps) if step["conclusion"] == "failure"]
    stuck = next(
        (i for i, s in enumerate(steps) if s["conclusion"] not in ("success", "skipped")), None
    )
    #: 出事步骤之前真跑过、又不在准备名单里的第一步（按「可能是测试」处理）。
    before = next(
        (
            s["name"]
            for s in steps[: stuck or 0]
            if s["conclusion"] != "skipped" and not _in(s["name"], BEFORE_STEPS, BEFORE_PREFIXES)
        ),
        None,
    )
    notes = [
        note.get("message") or ""
        for note in api.call(f"/check-runs/{job['id']}/annotations?per_page=100")
    ]

    if any(note.startswith(LOST) for note in notes):
        if failed:
            raise Refuse(f"真失败（有步骤报了失败）：{name}")
        _log(api, job)
        return "机器失联"

    timed_out_step = failed and any(
        note.startswith(f"The action '{steps[failed[0]]['name']}' has timed out") for note in notes
    )
    if timed_out_step or (not failed and any(note.startswith(JOB_TIMEOUT) for note in notes)):
        if stuck is None:
            raise Refuse(f"超时但没有步骤记录，认不出停在哪：{name}")
        step = steps[stuck]["name"]
        if not _in(step, TIMEOUT_STEPS, (*ACTION_PREFIXES, *INSTALL_PREFIXES)):
            raise Refuse(f"超时的步骤不在白名单：{name} · {step}")
        if before:
            raise Refuse(f"超时前已经跑过测试类步骤：{name} · {before}")
        if len(failed) > 1:
            raise Refuse(f"不止一步失败：{name}")
        return "准备阶段超时"

    if failed:
        for i in failed:
            step = steps[i]["name"]
            if not _in(step, DOWNLOAD_STEPS, (*SETUP_PREFIXES, *INSTALL_PREFIXES)):
                raise Refuse(f"真失败（不是下载步骤）：{name} · {step}")
        if before:
            raise Refuse(f"失败前已经跑过测试类步骤：{name} · {before}")
        for step in steps[failed[0] + 1 :]:
            ran = step["conclusion"] != "skipped"
            if ran and not step["name"].startswith(AFTER_PREFIXES):
                raise Refuse(f"失败之后还跑了别的步骤：{name} · {step['name']}")
        log = _log(api, job)
        if log is None:
            raise Refuse(f"读不到日志：{name}")
        if not NETWORK.search(_failed_part(log)):
            raise Refuse(f"下载步骤失败但不是网络错误：{name}")
        return "准备阶段下载失败"

    if CANCELED in notes:
        log = _log(api, job)
        if log is None:
            raise Refuse(f"读不到日志：{name}")
        if f"##[error]{SHUTDOWN}" in log:
            return "runner 收到关停信号"
    raise Refuse(f"认不出的红任务：{name}")


def ci_verdict(api, run: dict) -> list[str]:
    """该重跑时返回逐任务的归类；否则抛 Refuse。先用不花接口额度的事实挡掉。"""
    if run["event"] != "pull_request":
        raise Refuse("不是 PR 轮")
    if run["status"] != "completed" or run["conclusion"] not in ("failure", "cancelled"):
        raise Refuse("没有红")
    if run["run_attempt"] != 1:
        raise Refuse("已经跑过第二次")
    sha = run["head_sha"]
    pulls = api.call(f"/commits/{sha}/pulls?per_page=100")
    if not any(p["state"] == "open" and p["head"]["sha"] == sha for p in pulls):
        raise Refuse("PR 已关闭或已有新提交")
    newer = api.call(
        f"/actions/workflows/{CI_WORKFLOW}/runs?head_sha={sha}&event=pull_request&per_page=100"
    )["workflow_runs"]
    if any(other["id"] > run["id"] for other in newer):
        raise Refuse("同一提交上有更新的一轮")
    jobs: list[dict] = []
    for page in range(1, 6):
        listing = api.call(f"/actions/runs/{run['id']}/jobs?filter=latest&per_page=100&page={page}")
        jobs.extend(listing["jobs"])
        if len(jobs) >= listing["total_count"] or not listing["jobs"]:
            break
    if len(jobs) != listing["total_count"]:
        raise Refuse("任务没有列全")
    bad = [
        job
        for job in jobs
        if job["conclusion"] not in ("success", "skipped") and job["name"] not in CI_GATES
    ]
    if not bad:
        raise Refuse("没有红的任务")
    if len(bad) > MAX_RED_JOBS:
        raise Refuse(f"红任务 {len(bad)} 个，超过 {MAX_RED_JOBS} 个")
    for job in bad:
        refuse_from_steps(job)
    faults = [f"{machine_fault(api, job)}：{job['name']}" for job in bad]
    # 事件里的 run 是触发那一刻的快照：排队、读日志期间可能已有人手动重跑，`filter=latest` 读到的就是第二次的任务。
    # 放在最后查，离动手最近。
    live = api.call(f"/actions/runs/{run['id']}")
    if live["run_attempt"] != 1 or live["status"] != "completed":
        raise Refuse("已经有人重跑过")
    return faults


def _say(line: str) -> None:
    """决定写进日志注解与 step summary。任务名来自 PR 里的 workflow，换行会变成新的工作流命令。"""
    line = " ".join(line.split())
    print("::notice::" + line.replace("%", "%25"))
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write("- " + line.replace("<", "&lt;") + "\n")


def rerun_ci_pr(api, run: dict, *, dry_run: bool) -> None:
    label = f"run {int(run['id'])} 第 {int(run['run_attempt'])} 次 {run['html_url']}"
    try:
        faults = ci_verdict(api, run)
    except Refuse as reason:
        _say(f"不重跑（{reason}）：{label}")
        return
    except Exception as error:  # 读不到就不动，下一次由人处理
        _say(f"不重跑（读取失败 {type(error).__name__}: {error}）：{label}")
        return
    if not dry_run:
        api.call(f"/actions/runs/{run['id']}/rerun-failed-jobs", method="POST")
    _say(f"重跑失败的任务（{'；'.join(faults)}）：{label}")


def main(argv: list[str] | None = None, *, api=None, now: datetime | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="只报告，不重跑")
    parser.add_argument("--ci-pr", action="store_true", help="判定 workflow_run 事件里那一轮 CI")
    args = parser.parse_args(argv)
    api = api or Api(os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_TOKEN"])
    if args.ci_pr:
        with open(os.environ["GITHUB_EVENT_PATH"], encoding="utf-8") as handle:
            run = json.load(handle)["workflow_run"]
        rerun_ci_pr(api, run, dry_run=args.dry_run)
        return 0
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
