#!/usr/bin/env python3
"""合入后全套检查确认红之后：只跑失败的用例，在「上个全绿 … 首个红」之间二分，给出嫌疑提交 / PR。

分两层：`Bisect` 与 `resolve_nodeid` 是纯逻辑（用例见 tests/test_post_merge_bisect.py）；`run` 才碰 git 与
pytest，由 `post-merge-judge.yml` 的 bisect job 在与失败相同的系统上调用。

* **步数有上限**（`--max-steps`，默认 6，够 64 个提交）：到顶没收敛就如实给出剩下的嫌疑区间，不硬凑一个答案。
* **先验两端**：首个红的提交上这些用例必须真的红、上个全绿的提交上必须真的绿；否则不二分，直接说
  「不可复现 / 环境差异」，因为在不成立的前提上二分只会得出看似精确的错答案。两次验证不计入步数。
* 某个提交上跑不出结论（装不上依赖、用例当时还不存在、超时）记 skip，不当作 good 也不当作 bad。
* 只检出 main 上已合入的提交；不执行任何 PR 分支的内容。

纯标准库。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

GOOD, BAD, SKIP = "good", "bad", "skip"


def resolve_nodeid(classname: str, name: str, exists: Callable[[str], bool]) -> str | None:
    """junit 的 classname + name → pytest node id。classname 是点分的模块路径加类名，哪段是文件要看磁盘：
    取最长的、对应 `.py` 真存在的前缀。找不到文件返回 None（不猜）。"""
    parts = classname.split(".") if classname else []
    for k in range(len(parts), 0, -1):
        path = "/".join(parts[:k]) + ".py"
        if exists(path):
            return "::".join([path, *parts[k:], name])
    return None


def outcome_of(returncode: int | None) -> str:
    """pytest 退出码 → good / bad / skip。0 = 全过；1 = 有用例失败；其余（收集错误、用例不存在、
    用法错误、超时 None）都是「这个提交上判不出」。"""
    if returncode == 0:
        return GOOD
    if returncode == 1:
        return BAD
    return SKIP


@dataclass
class BisectResult:
    suspects: list[str]  # 首个坏提交可能在的区间，旧到新
    exact: bool
    steps: int
    capped: bool
    status: str  # converged | capped | exhausted | premise-failed
    note: str = ""
    log: list[dict] = field(default_factory=list)


class Bisect:
    """commits：旧到新，**不含**上个全绿的提交，**含**首个红的提交（最后一个）。首个坏提交 ∈ commits。"""

    def __init__(self, commits: list[str], max_steps: int):
        if not commits:
            raise ValueError("区间里没有提交")
        self.commits = commits
        self.max_steps = max_steps
        self.lo = -1  # 已知好的最大下标（-1 = 区间之外的上个全绿）
        self.hi = len(commits) - 1  # 已知坏的最小下标
        self.skipped: set[int] = set()
        self.log: list[dict] = []

    def _open(self) -> list[int]:
        return [i for i in range(self.lo + 1, self.hi) if i not in self.skipped]

    def next_probe(self) -> str | None:
        if len(self.log) >= self.max_steps:
            return None
        open_ = self._open()
        if not open_:
            return None
        mid = (self.lo + self.hi) // 2
        return self.commits[min(open_, key=lambda i: (abs(i - mid), i))]

    def record(self, sha: str, outcome: str) -> None:
        i = self.commits.index(sha)
        self.log.append({"sha": sha, "outcome": outcome})
        if outcome == GOOD:
            self.lo = max(self.lo, i)
        elif outcome == BAD:
            self.hi = min(self.hi, i)
        elif outcome == SKIP:
            self.skipped.add(i)
        else:
            raise ValueError(outcome)

    def result(self) -> BisectResult:
        suspects = self.commits[self.lo + 1 : self.hi + 1]
        exact = len(suspects) == 1
        if exact:
            status = "converged"
        elif len(self.log) >= self.max_steps:
            status = "capped"
        else:
            status = "exhausted"  # 剩下的提交都 skip 了，没法再缩
        return BisectResult(
            suspects, exact, len(self.log), status == "capped", status, log=self.log
        )


def run_bisect(
    commits: list[str], good_sha: str, probe: Callable[[str], str], max_steps: int
) -> BisectResult:
    """`probe(sha)` 在该提交上跑失败的用例，返回 good / bad / skip。先验两端，再二分。"""
    bad_sha = commits[-1]
    first = probe(bad_sha)
    if first != BAD:
        return BisectResult(
            commits,
            False,
            0,
            False,
            "premise-failed",
            f"首个红的提交 {bad_sha[:10]} 上这些用例这次没有红（{first}）：偶发或环境差异，不二分",
            [{"sha": bad_sha, "outcome": first}],
        )
    base = probe(good_sha)
    if base != GOOD:
        return BisectResult(
            commits,
            False,
            0,
            False,
            "premise-failed",
            f"上个全绿的提交 {good_sha[:10]} 上这些用例这次不是绿的（{base}）：环境差异，不二分",
            [{"sha": bad_sha, "outcome": first}, {"sha": good_sha, "outcome": base}],
        )
    bisect = Bisect(commits, max_steps)
    while (sha := bisect.next_probe()) is not None:
        bisect.record(sha, probe(sha))
    return bisect.result()


def summarize(result: BisectResult, subjects: dict[str, str]) -> str:
    """给 issue 看的一段话。"""

    def line(sha: str) -> str:
        return f"`{sha[:10]}` {subjects.get(sha, '')}".rstrip()

    if result.status == "premise-failed":
        return f"没有二分：{result.note}。"
    head = {
        "converged": "二分收敛，嫌疑提交只有一个：",
        "capped": f"二分用完 {result.steps} 步仍未收敛，嫌疑区间（旧到新）：",
        "exhausted": "区间里其余提交都判不出结论（skip），嫌疑区间（旧到新）：",
    }[result.status]
    return "\n".join([head, *[f"- {line(s)}" for s in result.suspects]])


# ── 以下碰 git / pytest ─────────────────────────────────────────────────


def _git(*args: str) -> str:
    return subprocess.run(
        ["git", *args],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    ).stdout


def make_probe(nodeids: list[str], install_cmd: str, timeout_s: int) -> Callable[[str], str]:
    def probe(sha: str) -> str:
        subprocess.run(
            ["git", "-c", "advice.detachedHead=false", "checkout", "--force", "--detach", sha],
            check=True,
        )
        installed = subprocess.run(install_cmd, shell=True, timeout=timeout_s)  # noqa: S602 - 命令来自 workflow 写死的输入
        if installed.returncode != 0:
            return SKIP
        try:
            done = subprocess.run(
                [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-q", *nodeids],
                timeout=timeout_s,
            )
        except subprocess.TimeoutExpired:
            return SKIP
        return outcome_of(done.returncode)

    return probe


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--task-env", required=True, help="环境变量名，值是 judge 给的 {good, bad, cases} JSON"
    )
    ap.add_argument("--max-steps", type=int, default=6)
    ap.add_argument("--install-cmd", required=True)
    ap.add_argument("--timeout-minutes", type=int, default=40)
    ap.add_argument("--github-output", help="把结果写成 result=<单行 JSON>")
    args = ap.parse_args(argv)
    if not 1 <= args.max_steps <= 12:
        raise SystemExit("--max-steps 只认 1..12")
    task = json.loads(os.environ[args.task_env])
    good, bad = task["good"], task["bad"]
    if not all(re.fullmatch(r"[0-9a-f]{40}", sha) for sha in (good, bad)):
        raise SystemExit("good / bad 必须是完整的提交 SHA")
    commits = _git("rev-list", "--first-parent", "--reverse", f"{good}..{bad}").split()
    if not commits or commits[-1] != _git("rev-parse", bad).strip():
        raise SystemExit("good..bad 之间没有提交，或 bad 不在 good 的 first-parent 后代上")
    subjects = {
        line.split(" ", 1)[0]: line.split(" ", 1)[1] if " " in line else ""
        for line in _git("log", "--first-parent", "--format=%H %s", f"{good}..{bad}").splitlines()
    }
    # 用例 id 以首个红的提交上的文件布局为准
    _git("checkout", "--detach", bad)
    cases = task["cases"]
    nodeids = [
        n for c, name in cases if (n := resolve_nodeid(c, name, lambda p: Path(p).is_file()))
    ]
    if not nodeids:
        raise SystemExit("没有一条失败用例能对上文件，无法二分")
    result = run_bisect(
        commits,
        good,
        make_probe(nodeids, args.install_cmd, args.timeout_minutes * 60),
        args.max_steps,
    )
    payload = {
        "status": result.status,
        "exact": result.exact,
        "steps": result.steps,
        "suspects": result.suspects,
        "summary": summarize(result, subjects),
        "nodeids": nodeids,
        "log": result.log,
    }
    if args.github_output:
        short = {k: payload[k] for k in ("status", "exact", "steps", "suspects", "summary")}
        with open(args.github_output, "a", encoding="utf-8") as f:
            f.write("result=" + json.dumps(short) + "\n")
    print(payload["summary"])
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write("### 二分定位\n\n" + payload["summary"] + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
