#!/usr/bin/env python3
"""合入后全套检查的判断逻辑——**只有纯函数，没有任何网络 / 文件 / 子进程调用**。

GitHub 的调用在 post_merge_gh.py，二分在 post_merge_bisect.py；这里只回答「这些事实说明什么」。
全文规则见 docs/rules/ci/post-merge-suite.md。四条总纪律：

1. **没跑 / 被取消 / 被跳过 / 缺格 / 没列全，都不算绿。** 只有每个应有的格都 `success` 才是 green。
2. **查不到、看不懂 = 不确定**（uncertain）：既不当作绿，也不误报红；只有看到明确的 failure /
   timed_out 才算红。
3. **红了先在同一提交上只重跑失败的部分一次**（attempt 2）。只有看到红才重跑（纯取消 / 缺格不跟人抢着
   重跑，下一轮整套再来）；第二次尝试里拿不出「这个 job 真的又执行过」的证据就算不确定。两次都红 = red；第一次红、
   重跑后过 = flaky（偶发，单独列出、单独记账，不当作绿悄悄放过）。
4. 所有判断只看 main 上的提交与 GitHub 的运行记录，不读 PR 的任何内容。

用例见 tests/test_post_merge_verdict.py。
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from xml.etree import ElementTree  # 只解析本仓库自己 CI 产出的 junit，不碰外部输入

#: 商定的名字：workflow 里的 plan 步骤、commit status 的 context、issue 标签。tests 与 workflow 对拍。
PLAN_JOB = "plan"
SKIP_MARKER_STEP = "post-merge skip marker"
STATUS_CONTEXT = "post-merge-suite"
LABEL_RED = "post-merge:red"
LABEL_FLAKY = "post-merge:flaky"
STATE_MARKER = "post-merge-suite:state"

FAIL_CONCLUSIONS = frozenset({"failure", "timed_out", "startup_failure"})


def job_failed(job: dict) -> bool:
    """这个 job 有没有明确失败的证据。超时的 job 结论是 cancelled，真正的红藏在步骤里。"""
    conclusion = job.get("conclusion") or ""
    return conclusion in FAIL_CONCLUSIONS or (
        conclusion == "cancelled"
        and any(st.get("conclusion") == "failure" for st in job.get("steps") or [])
    )


# ── 一次尝试（attempt）的分类 ───────────────────────────────────────────


@dataclass(frozen=True)
class Attempt:
    state: str  # green | red | uncertain | noop
    failed: tuple[str, ...] = ()
    not_green: tuple[tuple[str, str], ...] = ()  # (job 名, 结论)；结论 "" = 还没结论
    missing: tuple[str, ...] = ()
    problems: tuple[str, ...] = ()


def match_jobs(manifest: dict, jobs: list[dict]) -> tuple[dict[str, list[dict]], list[dict]]:
    """把 jobs API 的 job 按清单归到各个 id 下；认不出的单独返回（不丢）。"""
    entries = sorted(manifest["jobs"], key=lambda e: -len(e.get("prefix") or e["label"]))
    by_id: dict[str, list[dict]] = {e["id"]: [] for e in entries}
    unknown: list[dict] = []
    for job in jobs:
        name = job.get("name") or ""
        if name == PLAN_JOB:
            continue
        for entry in entries:
            label, prefix = entry["label"], entry.get("prefix")
            if (
                name.startswith(prefix)
                if prefix
                else (name == label or name.startswith(label + " ("))
            ):
                by_id[entry["id"]].append(job)
                break
        else:
            unknown.append(job)
    return by_id, unknown


def _plan_marker(jobs: list[dict]) -> str | None:
    """plan 的「跳过标记」步骤结论：success = 有意跳过；skipped = 要跑；找不到 plan = None。"""
    plan = next((j for j in jobs if j.get("name") == PLAN_JOB), None)
    if plan is None:
        return None
    if plan.get("conclusion") != "success":
        return "plan-not-success"
    for step in plan.get("steps") or []:
        if step.get("name") == SKIP_MARKER_STEP:
            return step.get("conclusion") or ""
    return "no-marker"


def classify(manifest: dict, jobs: list[dict], *, listing_complete: bool) -> Attempt:
    """一次尝试里全部 job 的结论 → green / red / uncertain / noop。"""
    problems: list[str] = []
    if not listing_complete:
        problems.append("job 列表没列全（total_count 与实际条数对不上）")
    marker = _plan_marker(jobs)
    if marker is None:
        return Attempt("uncertain", problems=(*problems, "列表里没有 plan 这个 job"))
    if marker == "plan-not-success":
        return Attempt("uncertain", problems=(*problems, "plan 没有成功，不知道这一轮该不该跑"))
    if marker == "no-marker":
        problems.append("plan 里找不到跳过标记步骤（workflow 与判定器的合同对不上）")
    by_id, unknown = match_jobs(manifest, jobs)
    mirrored = [j for group in by_id.values() for j in group]
    if marker == "success":
        # plan 有意决定不跑：每个镜像 job 都必须是 skipped，否则前后矛盾
        stray = [j["name"] for j in mirrored if j.get("conclusion") != "skipped"]
        if stray or problems:
            return Attempt(
                "uncertain",
                problems=(*problems, *(f"plan 说跳过，却有 job 不是 skipped：{n}" for n in stray)),
            )
        return Attempt("noop")
    failed: list[str] = []
    not_green: list[tuple[str, str]] = []
    for job in mirrored:
        conclusion = job.get("conclusion") or ""
        if conclusion == "success":
            continue
        if job_failed(job):
            failed.append(job["name"])
        else:
            not_green.append((job["name"], conclusion))
    missing = []
    for entry in manifest["jobs"]:
        got = len(by_id[entry["id"]])
        if got != entry["cells"]:
            missing.append(f"{entry['id']}: 应有 {entry['cells']} 格，实际 {got} 格")
    for job in unknown:
        problems.append(f"认不出的 job：{job.get('name')!r}")
    if failed:
        return Attempt("red", tuple(failed), tuple(not_green), tuple(missing), tuple(problems))
    if not_green or missing or problems:
        return Attempt("uncertain", (), tuple(not_green), tuple(missing), tuple(problems))
    return Attempt("green")


def merge_attempts(first: list[dict], second: list[dict]) -> list[dict]:
    """同名 job 以重跑（第二次尝试）的为准；没被重跑的沿用第一次的结论。"""
    merged = {j["name"]: j for j in first}
    for job in second:
        merged[job["name"]] = job
    return list(merged.values())


# ── 一次运行的最终裁决 ───────────────────────────────────────────────────


@dataclass
class Verdict:
    kind: str  # green | flaky | red | uncertain | noop | retry
    attempt: int
    failed: list[str] = field(default_factory=list)  # 最终仍然红的
    flaky: list[str] = field(default_factory=list)  # 第一次不绿、重跑后过了的（偶发）
    not_green: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    #: 裁决依据的同伴运行 [(run id, attempt)]，按 COMPANIONS 顺序；与同伴无关的裁决为空。
    basis: list[tuple[int, int]] = field(default_factory=list)

    def to_json(self) -> dict:
        return asdict(self)


def _ran_again(job: dict | None, rerun_started_at: str) -> bool:
    """第二次尝试的列表里可能带着沿用的旧记录：开始时间不早于重跑开始，才算真的又执行过。"""
    return (
        bool(job)
        and bool(job.get("conclusion"))
        and (job.get("started_at") or "") >= rerun_started_at
    )


def _names(attempt: Attempt) -> set[str]:
    return set(attempt.failed) | {n for n, _ in attempt.not_green}


def judge(
    manifest: dict,
    first_jobs: list[dict],
    second_jobs: list[dict] | None,
    *,
    first_complete: bool,
    second_complete: bool = True,
    rerun_started_at: str = "",
) -> Verdict:
    """第一次尝试 + （若已重跑）第二次尝试 → 裁决。`retry` = 该去重跑失败的部分（只此一次）。"""
    first = classify(manifest, first_jobs, listing_complete=first_complete)
    if first.state == "noop":
        return Verdict("noop", 1)
    if first.state == "green":
        return Verdict("green", 1)
    if second_jobs is None:
        if first.failed:
            return Verdict(
                "retry",
                1,
                failed=list(first.failed),
                not_green=[f"{n}（{c or '无结论'}）" for n, c in first.not_green],
                problems=[*first.missing, *first.problems],
            )
        # 没有红的（取消 / 缺格 / 认不出 / 没列全）：不重跑，如实报不确定，下一轮整套再来
        return Verdict(
            "uncertain",
            1,
            not_green=[f"{n}（{c or '无结论'}）" for n, c in first.not_green],
            problems=[*first.missing, *first.problems] or ["有 job 没有结论"],
        )
    # 红过的 job 必须真的又执行过；没执行的按「没结论」算。因依赖红而两次都 skipped 的不在此列。
    again = {j["name"]: j for j in second_jobs}
    combined = merge_attempts(first_jobs, second_jobs)
    unproven = {n for n in first.failed if not _ran_again(again.get(n), rerun_started_at)}
    combined = [
        {**j, "conclusion": None, "steps": []} if j["name"] in unproven else j for j in combined
    ]
    merged = classify(manifest, combined, listing_complete=first_complete and second_complete)
    flaky = sorted(set(first.failed) - _names(merged))
    if merged.state == "green":
        return Verdict("flaky" if flaky else "green", 2, flaky=flaky)
    if merged.state == "red":
        return Verdict(
            "red",
            2,
            failed=list(merged.failed),
            flaky=flaky,
            not_green=[f"{n}（{c or '无结论'}）" for n, c in merged.not_green],
            problems=[*merged.missing, *merged.problems],
        )
    return Verdict(
        "uncertain",
        2,
        flaky=flaky,
        not_green=[f"{n}（{c or '无结论'}）" for n, c in merged.not_green],
        problems=[
            *(f"重跑没有真正执行：{n}" for n in sorted(unproven)),
            *merged.missing,
            *merged.problems,
        ]
        or ["重跑后仍有 job 没有结论"],
    )


# ── commit status：每个被测提交上留一条记录，也是「判过没有」的唯一事实 ──────────────


@dataclass(frozen=True)
class StatusTag:
    kind: str
    run_id: int
    attempt: int
    basis: tuple[tuple[int, int], ...] = ()


_TAG = re.compile(
    r"^(green|flaky|red|uncertain|retry) run=(\d+) attempt=(\d+)\b(?: with=(\d+\.\d+(?:,\d+\.\d+)*))?"
)


def status_state(kind: str) -> str:
    """verdict.kind → GitHub commit status 的 state。noop 不写 status。"""
    return {
        "green": "success",
        "flaky": "success",
        "red": "failure",
        "uncertain": "error",
        "retry": "pending",
    }[kind]


def status_description(verdict: Verdict, run_id: int, detail: str = "") -> str:
    head = f"{verdict.kind} run={run_id} attempt={verdict.attempt}"
    if verdict.basis:
        head += " with=" + ",".join(f"{i}.{a}" for i, a in verdict.basis)
    tail = f" {detail}".rstrip() if detail else ""
    return (head + tail)[:140]


def parse_tag(description: str | None) -> StatusTag | None:
    m = _TAG.match(description or "")
    if not m:
        return None
    basis = tuple(
        (int(i), int(a))
        for i, a in (pair.split(".") for pair in (m.group(4) or "").split(",") if pair)
    )
    return StatusTag(m.group(1), int(m.group(2)), int(m.group(3)), basis)


def needs_judging(run: dict, tag: StatusTag | None) -> bool:
    """已完成的一轮 run 是否还没被判过（或判的是它更早的一次尝试）。"""
    if run.get("status") != "completed":
        return False
    if tag is None or tag.run_id < run["id"]:
        return True
    if tag.run_id > run["id"]:
        return False  # 同一提交上更新的一轮已经判过
    if tag.attempt < run.get("run_attempt", 1):
        return True
    # 上一轮判了 retry、重跑请求却没发出去（API 抖动）：这一轮仍停在原尝试上，再判一次 = 再请求一次重跑
    return tag.kind == "retry"


# ── 同伴 workflow（native-ggplot：macOS 的真 R，合入后与每晚跑）────────────

#: 它的结果也进「主线是否全绿」。
COMPANIONS = ("native-ggplot.yml",)
#: 覆盖被测提交的最近一次结论最多多旧（它至少每晚跑一次）。
COMPANION_MAX_AGE = timedelta(hours=36)


def companion_ref(run: dict | None) -> tuple[int, int]:
    """裁决依据记成 (run id, attempt)；没有依据记 (0, 0)。"""
    return (run["id"], run.get("run_attempt", 1)) if run else (0, 0)


def companion_moved(recorded: tuple, current: list[tuple[int, int]]) -> bool:
    """同伴有没有比当时依据**更新**的运行 / 尝试（更旧或查不到不算：只是滑出了回看窗口）。"""
    return any(now > then for then, now in zip(recorded, current))


def cancelled_evidence(jobs: list[dict], attempt: int, *, listing_complete: bool) -> str:
    """被取消的同伴运行里有没有红过：latest = 最后一次尝试里有；earlier = 只在更早的尝试里有
    （重跑没能推翻它）；unknown = 没列全、看不出；"" = 确实没有。``jobs`` 含全部尝试。"""
    failed = [j.get("run_attempt", attempt) for j in jobs if job_failed(j)]
    if failed:
        return "latest" if max(failed) >= attempt else "earlier"
    return "" if listing_complete else "unknown"


def companion_verdict(runs: list[dict], sha: str, now: datetime) -> tuple[str, dict | None]:
    """runs：main 上的同伴运行，新到旧，**只含 head_sha 是 sha 或其祖先的**。
    被取消的那些带 ``evidence``（见 cancelled_evidence）。
    返回 (green | red | rerun | pending | unknown, 依据的那一轮)。"""
    for run in runs:
        if run.get("status") != "completed":
            # 祖先上正在重跑的那轮也要等：跳过它就会拿更旧的绿盖掉刚见过的红
            if run.get("head_sha") == sha or run.get("run_attempt", 1) >= 2:
                return "pending", run
            continue
        conclusion = run.get("conclusion")
        if conclusion == "cancelled" and run.get("evidence"):
            if run["evidence"] != "latest":
                return "unknown", run
            conclusion = "failure"
        if conclusion not in FAIL_CONCLUSIONS and conclusion != "success":
            continue  # cancelled / skipped 且没红过：没有结论，往前找
        finished = datetime.fromisoformat(run["created_at"].replace("Z", "+00:00"))
        if now - finished > COMPANION_MAX_AGE:
            return "unknown", run
        if conclusion == "success":
            return "green", run
        return ("red" if run.get("run_attempt", 1) >= 2 else "rerun"), run
    return "unknown", None


def combine(verdict: Verdict, companions: list[tuple[str, str]]) -> Verdict:
    """本套裁决 + 同伴结论 [(名字, companion_verdict 的状态)]。任何一个红就是红；
    还没出结论记 retry（下一轮再判）；查不到记 uncertain。"""
    if verdict.kind not in ("green", "flaky"):
        return verdict
    red = [n for n, s in companions if s == "red"]
    if red:
        return Verdict("red", verdict.attempt, failed=red, flaky=verdict.flaky)
    waiting = [n for n, s in companions if s in ("rerun", "pending")]
    if waiting:
        return Verdict(
            "retry", verdict.attempt, flaky=verdict.flaky, problems=[f"等 {n}" for n in waiting]
        )
    unknown = [n for n, s in companions if s != "green"]
    if unknown:
        return Verdict(
            "uncertain",
            verdict.attempt,
            flaky=verdict.flaky,
            problems=[f"{n} 没有覆盖这个提交的结论" for n in unknown],
        )
    return verdict


# ── plan：要不要跑这一轮 ────────────────────────────────────────────────

#: 同时在跑的合并组达到这个数就让路：macOS 上限 60，一个合并组占 11–12 台，5 组 ≈ 55–60。
BUSY_MERGE_GROUPS = 5
#: 让路最多让到上一次结论之后多久；再久就不让（否则队列常年忙时保险永远不跑）。
MAX_STALE_HOURS = 6.0


def plan_decision(
    *,
    head_tag: StatusTag | None,
    active_merge_groups: int | None,
    hours_since_last_verdict: float | None,
    force: bool,
) -> tuple[bool, str]:
    """返回 (要不要跑, 原因)。查不到的输入（None）一律按「不让路、不跳过」处理：宁可多跑一轮，
    也不让保险静默不跑。"""
    if force:
        return True, "force"
    if head_tag is not None:
        if head_tag.kind in ("green", "flaky"):
            return False, "already-green"
        if head_tag.kind == "red":
            return False, "already-red"
        if head_tag.kind == "retry":
            return False, "retry-in-progress"
    if (
        active_merge_groups is not None
        and active_merge_groups >= BUSY_MERGE_GROUPS
        and hours_since_last_verdict is not None
        and hours_since_last_verdict < MAX_STALE_HOURS
    ):
        return False, "merge-queue-busy"
    return True, "new-commit"


# ── 连续红（streak）与 issue ────────────────────────────────────────────


def parse_pr_number(subject: str) -> int | None:
    """main 是 squash 合并，标题末尾带 `(#1234)`。"""
    m = re.search(r"\(#(\d+)\)\s*$", subject.strip())
    return int(m.group(1)) if m else None


def suspects(commits: list[dict]) -> list[dict]:
    """区间内的提交 → [{sha, subject, pr}]，旧到新。"""
    out = []
    for c in commits:
        subject = (c.get("subject") or "").splitlines()[0] if c.get("subject") else ""
        out.append({"sha": c["sha"], "subject": subject, "pr": parse_pr_number(subject)})
    return out


def update_streak(
    prev: dict | None,
    verdict: Verdict,
    *,
    sha: str,
    run_id: int,
    last_green_sha: str | None,
    failed_cases: list[str],
    now: datetime,
) -> dict:
    """把这一轮裁决并进 issue 里记的连续红状态。红了：沿用原来的首个红 / 上个全绿；绿了：标记已恢复。"""
    stamp = now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if verdict.kind in ("green", "flaky"):
        base = dict(prev or {})
        base.update(status="recovered", green_sha=sha, recovered_at=stamp)
        return base
    if verdict.kind != "red":
        return dict(prev or {"status": "none"})
    if prev and prev.get("status") == "red":
        state = dict(prev)
        state["failed"] = sorted(set(prev.get("failed", [])) | set(verdict.failed))
        state["failed_cases"] = sorted(set(prev.get("failed_cases", [])) | set(failed_cases))
        state["run_ids"] = [*prev.get("run_ids", []), run_id]
        state["latest_red_sha"] = sha
        state["updated_at"] = stamp
        return state
    return {
        "status": "red",
        "first_red_sha": sha,
        "latest_red_sha": sha,
        "last_green_sha": last_green_sha,
        "failed": sorted(verdict.failed),
        "failed_cases": sorted(failed_cases),
        "flaky": sorted(verdict.flaky),
        "run_ids": [run_id],
        "opened_at": stamp,
        "updated_at": stamp,
        "bisect": None,
    }


def find_last_green(history: list[dict], before_sha: str) -> str | None:
    """history：新到旧的 [{sha, state}]（state 是 post-merge-suite 的 status，没有则 None）。
    返回 before_sha 之前（更旧）最近一个 success 的提交；before_sha 不在列表里就判不出（None）。"""
    seen = False
    for node in history:
        if seen and node.get("state") == "success":
            return node["sha"]
        if node["sha"] == before_sha:
            seen = True
    return None


# ── 给人看的 issue、给机器读的信号 ───────────────────────────────────────


def encode_state(state: dict) -> str:
    # 用例 id 可能含 `-->`：`>` 一律转义，状态块不会被提前截断
    body = json.dumps(state, ensure_ascii=False, sort_keys=True).replace(">", "\\u003e")
    return f"<!-- {STATE_MARKER} {body} -->"


def defuse(text: str) -> str:
    """提交标题进 issue 前打断 `@名字`，不替别人发通知。"""
    return text.replace("@", "@\u200b")


def decode_state(body: str | None) -> dict | None:
    m = re.search(rf"<!-- {re.escape(STATE_MARKER)} (\{{.*?\}}) -->", body or "", re.S)
    if not m:
        return None
    try:
        data = json.loads(m.group(1))
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def suggested_commands(sus: list[dict], repo: str = "Tavotto/Tavotto") -> list[str]:
    """给人的撤回建议；**从不自动执行**。只列嫌疑 PR 的 revert PR 命令（squash 合并，一个 PR 一个提交）。"""
    prs = [s["pr"] for s in sus if s.get("pr")]
    return [f"gh pr revert {n} --repo {repo}" for n in reversed(prs)]


def render_issue(
    state: dict, sus: list[dict], verdict: Verdict, run_url: str, repo: str
) -> tuple[str, str]:
    """(标题, 正文)。正文末尾带机器可读的状态块，下一轮据此更新而不是重开。"""
    first_failed = (state.get("failed") or ["?"])[0]
    title = f"[post-merge] main 合入后全套检查红：{first_failed}"
    lines = [
        "main 上合入后的全套检查（post-merge suite）经同一提交上只重跑失败部分一次确认，**不是偶发**。",
        "",
        f"- 首个红的提交：`{state.get('first_red_sha')}`（区间内第一个被测到的红；真正的元凶在上个全绿之后到它之间）",
        f"- 上一个全绿的提交：`{state.get('last_green_sha') or '查不到'}`",
        f"- 最新红的提交：`{state.get('latest_red_sha')}`  运行：{run_url}",
        "",
        "### 失败的 job",
        *[f"- {n}" for n in state.get("failed", [])],
    ]
    cases = state.get("failed_cases") or []
    lines += ["", "### 失败的用例" + ("" if cases else "（没取到：非 pytest 失败或 junit 缺失）")]
    lines += [f"- `{c}`" for c in cases[:60]]
    if len(cases) > 60:
        lines.append(f"- …另有 {len(cases) - 60} 条，见运行产物")
    if verdict.flaky:
        lines += [
            "",
            "### 同一轮里偶发的（重跑后过了，另记账）",
            *[f"- {n}" for n in verdict.flaky],
        ]
    lines += ["", f"### 期间合入的 PR（{len(sus)} 个提交，旧到新）"]
    for s in sus[:80]:
        pr = f"#{s['pr']}" if s.get("pr") else "（无 PR 号）"
        lines.append(f"- {pr} `{s['sha'][:10]}` {defuse(s['subject'])}")
    if len(sus) > 80:
        lines.append(f"- …另有 {len(sus) - 80} 个")
    bisect = state.get("bisect")
    lines += ["", "### 二分定位"]
    if bisect:
        lines.append(bisect.get("summary", "（已记录，无摘要）"))
    else:
        lines.append("尚未完成（只对 pytest 失败做；步数有上限，结果会追加到这里）。")
    cmds = suggested_commands(sus, repo)
    lines += [
        "",
        "### 建议（只是建议，没有任何自动动作）",
        "- **暂停入队**：本 issue 带标签 `post-merge:red` 且 open，即「main 已红」的信号；交付执行器读到应暂停入队。",
        "- **撤回**：先看二分给出的嫌疑 PR，由人确认后再执行，例如："
        + (f"`{cmds[0]}`" if cmds else "（没有可用的 PR 号）"),
        "- 不自动改仓库设置、不自动推 main、不自动合并撤回 PR。恢复全绿后本 issue 会自动关闭并留言。",
        "",
        encode_state(state),
    ]
    return title, "\n".join(lines)


@dataclass(frozen=True)
class Signal:
    state: str  # ok | pause | unknown
    reason: str
    first_red_sha: str | None = None
    last_green_sha: str | None = None
    suspect_prs: tuple[int, ...] = ()
    issue: int | None = None


def signal_from(open_red_issues: list[dict] | None, head_tag: StatusTag | None) -> Signal:
    """给交付执行器读的一句话。`open_red_issues`：带 post-merge:red 标签、open 的 issue（number, body）。
    None = 没查到（unknown，**不当作 ok**）。"""
    if open_red_issues is None:
        return Signal("unknown", "查不到 issue 列表")
    if open_red_issues:
        issue = max(open_red_issues, key=lambda i: i["number"])
        state = decode_state(issue.get("body"))
        if state is None or state.get("status") != "red":
            return Signal(
                "pause", "有 open 的 post-merge:red issue，但读不出状态块", issue=issue["number"]
            )
        return Signal(
            "pause",
            "main 合入后全套检查已确认红",
            state.get("first_red_sha"),
            state.get("last_green_sha"),
            tuple(sorted({p for p in state.get("suspect_prs", []) if isinstance(p, int)})),
            issue["number"],
        )
    if head_tag is None:
        return Signal("unknown", "最新提交还没有结论（可能还没跑到）")
    if head_tag.kind in ("green", "flaky"):
        return Signal("ok", "最新被测提交全绿" + ("（含偶发）" if head_tag.kind == "flaky" else ""))
    if head_tag.kind in ("uncertain", "retry"):
        return Signal("unknown", f"最新被测提交的结论是 {head_tag.kind}")
    return Signal("unknown", "最新被测提交红但没有对应的 issue（状态不一致）")


# ── 发版前核验（release.yml 的 trust 步骤调用）─────────────────────────────


def release_check(
    *, sha: str, tag: StatusTag | None, mode: str, strict_flaky: bool = False
) -> tuple[bool, list[str]]:
    """发布 SHA 上必须有全绿的合入后结论。mode: off / observe（只提示，永远放行）/ enforce。
    查不到 / 不确定在 enforce 下一律不放行。返回 (放行?, 给人看的行)。"""
    if mode not in ("off", "observe", "enforce"):
        return False, [f"POST_MERGE_GATE_MODE 只认 off / observe / enforce，读到 {mode!r}"]
    if mode == "off":
        return True, ["合入后全套检查：模式 off，不核验"]
    ok = bool(tag) and (tag.kind == "green" or (tag.kind == "flaky" and not strict_flaky))
    if tag is None:
        why = f"发布提交 {sha[:10]} 上没有 `{STATUS_CONTEXT}` 结论（没跑到，或仍在跑）"
    elif tag.kind == "flaky":
        why = f"发布提交上的结论是 flaky（偶发，重跑后过；run {tag.run_id}）" + (
            "，strict 模式不放行" if strict_flaky else "，按全绿处理但请看偶发清单"
        )
    elif tag.kind == "green":
        why = f"发布提交 {sha[:10]} 全绿（run {tag.run_id}）"
    else:
        why = f"发布提交上的结论是 {tag.kind}（run {tag.run_id}），不是全绿"
    lines = [f"合入后全套检查：{why}"]
    if ok:
        return True, lines
    if mode == "observe":
        lines.append(
            "observe 模式：只提示不拦。要补验：在 Actions 里手动运行 Post-merge suite（force=true），等它变绿再发。"
        )
        return True, lines
    lines.append("enforce 模式：不放行。先让 Post-merge suite 在这个提交上跑出全绿。")
    return False, lines


# ── 失败用例（junit）与产物名 ───────────────────────────────────────────


def failed_cases(junit_xml: str) -> list[tuple[str, str]]:
    """junit.xml → [(classname, name)]，只取有 failure / error 子元素的 testcase。"""
    root = ElementTree.fromstring(junit_xml)
    out = []
    for case in root.iter("testcase"):
        if case.find("failure") is not None or case.find("error") is not None:
            out.append((case.get("classname") or "", case.get("name") or ""))
    return out


_FAST = re.compile(r"^backend-fast \(([\d.]+), (\d+)\)$")
_PLAT = re.compile(r"^backend-platforms \(([\w.-]+), (\d+)\)$")


def junit_artifact_name(job_name: str) -> str | None:
    """红 job 的显示名 → 它上传 junit 的 artifact 名（名字规则见 ci.yml 的「分片证据」步骤）；不是 pytest 分片返回 None。"""
    if m := _FAST.match(job_name):
        return f"pytest-backend-fast-ubuntu-latest-{m.group(1)}-shard{m.group(2)}"
    if m := _PLAT.match(job_name):
        return f"pytest-backend-platforms-{m.group(1)}-3.13-shard{m.group(2)}"
    return None


def job_runner(job_name: str) -> str:
    """给二分挑 runner：红在哪个系统就在哪个系统上二分（只认这三个，别的一律 ubuntu）。"""
    if "macos" in job_name:
        return "macos-latest"
    if "windows" in job_name:
        return "windows-latest"
    return "ubuntu-24.04"
