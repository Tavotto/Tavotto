#!/usr/bin/env python3
"""lab/main 有没有**成结论**：main 上 72 小时内没有一次 lab/main 成功就红（issue #287）。

为什么需要这一道：Lab 资格验证由 `lab-ci.yml` 派发到私有仓库 ci-infra，结论以 commit
status `lab/<mode>` 写回被验的 SHA。派发之后公开仓库里没有任何东西再看它——
`lab-ci.yml` 自己只要派发成功就是绿的。2026-12-02 至 12-11 的 200 个 main 提交里
lab/main 198 个被更新的派发挤掉、0 个成功，而整段时间没有任何红灯：被挤掉的 run
不产生结论，沉默与「没事」长得一模一样。issue #287 要的正是这道**元判据**。

判据只数 `state == success` 的 `lab/main` status，并且按 status 的 `created_at`
（结论落地的时刻）算年龄，不按提交时间——仓库一周没人合东西时，定时派发在旧 SHA 上
写下的新结论照样算新鲜。`failure` / `error` / `pending` 不算成功：lab 真红了应该由
人去看红在哪，而本脚本回答的只是「还有没有人在给出绿」。

用法：
    python3 scripts/check_lab_freshness.py                       # 走 GitHub API
    python3 scripts/check_lab_freshness.py --statuses-json f.json  # 离线 fixture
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
#: ci-infra 的 `report` job 写回的 commit status 上下文（`lab/<mode>`）。
CONTEXT = "lab/main"
#: issue #287 / 用户 12-12 批准：72 小时。定时派发每 6 小时一次，这个窗口容得下
#: 一次整槽被 GitHub 丢弃加一次 lab 排队，仍远短于「连红一周无人知晓」。
MAX_AGE_HOURS = 72
#: 往回看的范围按**时间**而不是固定个数：窗口内的 main 提交全部要看（Codex #2824：72 小时
#: 曾有 99 个合入，固定 30 个会把 16 小时前的一次成功挤出视野，假报 NO_SUCCESS）。
#: 每页 100 个，最多翻这么多页——只是防失控的上限，正常 1 页就够。
COMMIT_PAGE_SIZE = 100
MAX_COMMIT_PAGES = 10

OK = "OK"
STALE = "STALE"
NO_SUCCESS = "NO_SUCCESS"
#: **观测无效，不是「很旧」**：一个提交都查不到只可能是我们问错了地方（仓库 / 分支 / token）。
NO_DATA = "NO_DATA"


def _parse(ts: str) -> _dt.datetime:
    return _dt.datetime.fromisoformat(ts.replace("Z", "+00:00"))


def evaluate(
    statuses: list[dict], commits_seen: int, now: _dt.datetime, max_age_hours: float = MAX_AGE_HOURS
) -> tuple[str, float | None, str]:
    """→ (状态, 距最近一次 lab/main 成功的小时数, 给人看的一句话)。

    `statuses` 是回看范围内所有提交的 status 记录（平铺，含 `context` / `state` /
    `created_at` / 可选 `sha`）；`commits_seen` 是实际查了多少个提交，用来区分
    「观测无效」与「真的没有成功」。
    """
    if commits_seen <= 0:
        return (
            NO_DATA,
            None,
            f"查不到 {REPO} main 上的任何提交。这是**观测无效**，不是「很旧」——"
            "先确认仓库、分支名与 token 权限。",
        )
    ok = [
        s
        for s in statuses
        if s.get("context") == CONTEXT
        and s.get("state") == "success"
        and isinstance(s.get("created_at"), str)
    ]
    if not ok:
        return (
            NO_SUCCESS,
            None,
            f"main 最近 {commits_seen} 个提交上没有任何一次 `{CONTEXT}` 成功。"
            "到 Tavotto/ci-infra 的 Actions 看 lab-qualification 的 main 档为什么没有绿"
            "（被挤掉、runner 离线、还是真红）。",
        )
    newest = max(ok, key=lambda s: _parse(s["created_at"]))
    when = _parse(newest["created_at"])
    age = (now - when).total_seconds() / 3600
    stamp = when.astimezone(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    sha = (newest.get("sha") or "")[:9]
    where = f"（提交 {sha}）" if sha else ""
    if age > max_age_hours:
        return (
            STALE,
            age,
            f"最近一次 `{CONTEXT}` 成功是 {stamp}{where}，距今 {age:.1f} 小时，超过阈值 "
            f"{max_age_hours} 小时。lab-ci.yml 每 6 小时派发一次 main 档；"
            "到 Tavotto/ci-infra 的 Actions 看为什么这几天没有绿。",
        )
    return OK, age, f"最近一次 `{CONTEXT}` 成功 {stamp}{where}，距今 {age:.1f} 小时。"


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


def list_window_shas(token: str | None, now: _dt.datetime, max_age_hours: float) -> list[str]:
    """main 上提交时间落在窗口内的全部提交（新到旧，分页取全），再加窗口之前最近的一个提交。

    窗口前那一个总要看：一段时间没有合入时，定时派发一直验同一个旧头，成功就落在那个提交上，
    之后哪怕刚合入新提交，那次成功仍在 72 小时内。
    """
    since = (now - _dt.timedelta(hours=max_age_hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
    shas: list[str] = []
    for page in range(1, MAX_COMMIT_PAGES + 1):
        rows = _get(
            f"https://api.github.com/repos/{REPO}/commits?sha=main&since={since}"
            f"&per_page={COMMIT_PAGE_SIZE}&page={page}",
            token,
        )
        rows = rows if isinstance(rows, list) else []
        shas += [c["sha"] for c in rows if isinstance(c, dict) and c.get("sha")]
        if len(rows) < COMMIT_PAGE_SIZE:
            break
    # 再加窗口**之前**最近的一个 main 提交（Codex #2824 定向复审）：main 停更几天时定时派发一直验同一个旧头，
    # 成功落在它上面；刚合入一个新提交后，窗口里只剩新提交，不看旧头就会把 1 小时前的成功漏掉
    before = _get(
        f"https://api.github.com/repos/{REPO}/commits?sha=main&until={since}&per_page=1", token
    )
    for c in before if isinstance(before, list) else []:
        if isinstance(c, dict) and c.get("sha") and c["sha"] not in shas:
            shas.append(c["sha"])
    return shas


def fetch_statuses(
    token: str | None,
    now: _dt.datetime,
    max_age_hours: float = MAX_AGE_HOURS,
) -> tuple[list[dict], int]:
    """从新到旧逐个提交取 status，**碰到窗口内的一次 lab/main 成功就停**。

    正常情况下（刚有一次成功落在 main 头上）这是 2 次调用。
    """
    shas = list_window_shas(token, now, max_age_hours)
    out: list[dict] = []
    seen = 0
    for sha in shas:
        seen += 1
        page = _get(
            f"https://api.github.com/repos/{REPO}/commits/{sha}/statuses?per_page=100", token
        )
        for st in page if isinstance(page, list) else []:
            out.append({**st, "sha": sha})
        if evaluate(out, seen, now, max_age_hours)[0] == OK:
            break
    return out, seen


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--statuses-json", default=None, help="离线 fixture：{commits_seen, statuses}")
    ap.add_argument("--max-age-hours", type=float, default=MAX_AGE_HOURS)
    ap.add_argument("--now", default=None, help="覆盖当前时刻（ISO8601），供测试用")
    args = ap.parse_args(argv)

    now = _parse(args.now) if args.now else _dt.datetime.now(_dt.timezone.utc)
    if args.statuses_json:
        with open(args.statuses_json, encoding="utf-8") as fh:
            data = json.load(fh)
        statuses, seen = data.get("statuses", []), int(data.get("commits_seen", 0))
    else:
        statuses, seen = fetch_statuses(os.environ.get("GITHUB_TOKEN"), now, args.max_age_hours)

    status, _age, msg = evaluate(statuses, seen, now, args.max_age_hours)
    if status == OK:
        print(f"* {msg}")
        return 0
    # NO_DATA 与 NO_SUCCESS 也红：它们同样意味着「我们不知道 lab 还在不在给出绿」
    print(f"::error title=Lab 资格验证陈旧（{status}）::{msg}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
