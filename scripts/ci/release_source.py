#!/usr/bin/env python3
"""发布前核来源：`source_run_id` 指的那次 run 真是发布链第一段，且 Lab 验的就是它的产物。

`release-publish.yml::trust2` 调用。载荷里的 id 由另一个仓库转发，形状对不等于来历对：
按 GitHub 上的事实核，核不上就红，不发布。

`lab/release` 描述末尾的 `source_run=<id>` 由 Tavotto/ci-infra 从 2026-12-20 起写。**没写时只警告**
（过渡期：第一次带着它跑通演练之后再改成必须有）；写了就必须对得上。

纯标准库；判断是纯函数 `evaluate`，用例见 tests/test_release_source.py。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from release_reuse import LAB_CONTEXT, REPOSITORY, WORKFLOW_PATH  # noqa: E402

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

_MENTION = "source_run="
_SOURCE_RUN = re.compile(r".* source_run=([0-9]+)")


def _run_problems(run: dict, sha: str, tag: str, run_id: int) -> list[str]:
    expected = {
        "id": run_id,
        "path": WORKFLOW_PATH,
        "status": "completed",
        "conclusion": "success",
    }
    event = run.get("event")
    if event == "push":
        expected |= {"head_branch": tag, "head_sha": sha}
    elif event == "workflow_dispatch":
        # 派发的 head_sha 是当时 main 的头，不一定是被发布的 SHA；产物清单里的 source_sha 另有校验
        expected |= {"head_branch": "main"}
    problems = [
        f"第一段 run 的 {key} 是 {run.get(key)!r}，应为 {want!r}"
        for key, want in expected.items()
        if run.get(key) != want
    ]
    if event not in ("push", "workflow_dispatch"):
        problems.append(f"第一段 run 的 event 是 {event!r}，只认 push（tag）与 workflow_dispatch")
    for key in ("repository", "head_repository"):
        name = (run.get(key) or {}).get("full_name")
        if name != REPOSITORY:
            problems.append(f"第一段 run 的 {key} 是 {name!r}，应为 {REPOSITORY!r}")
    return problems


def _binding(lab_status: dict, run_id: int) -> tuple[list[str], list[str]]:
    """返回 (问题, 警告)。"""
    lab = [s for s in lab_status["statuses"] if s["context"] == LAB_CONTEXT]
    if len(lab) != 1:
        return [f"{LAB_CONTEXT} 应恰好一条，实际 {len(lab)} 条"], []
    description = lab[0].get("description") or ""
    if _MENTION not in description:
        return [], [f"{LAB_CONTEXT} 没有写明验的是哪次 run 的产物，这次无法核对"]
    bound = _SOURCE_RUN.fullmatch(description)
    if description.count(_MENTION) != 1 or not bound:
        return [f"{LAB_CONTEXT} 的 source_run 写法看不懂：{description!r}"], []
    if bound.group(1) != str(run_id):
        return [f"Lab 验的是 run {bound.group(1)} 的产物，要发布的却是 run {run_id} 的"], []
    return [], []


def evaluate(
    run: dict, lab_status: dict, *, sha: str, tag: str, run_id: int
) -> tuple[list[str], list[str]]:
    """返回 (问题, 警告)；有问题就不许发布。看不懂的数据算问题。"""
    try:
        problems, warnings = _binding(lab_status, run_id)
        return [*_run_problems(run, sha, tag, run_id), *problems], warnings
    except (AttributeError, KeyError, TypeError) as exc:
        return [f"GitHub 返回的数据看不懂：{type(exc).__name__}: {exc}"], []


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="发布前核 source_run_id 的来历")
    parser.add_argument("--run-json", required=True, type=Path)
    parser.add_argument("--lab-status-json", required=True, type=Path)
    parser.add_argument("--sha", required=True)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--run-id", required=True, type=int)
    args = parser.parse_args(argv)

    problems, warnings = evaluate(
        json.loads(args.run_json.read_text(encoding="utf-8")),
        json.loads(args.lab_status_json.read_text(encoding="utf-8")),
        sha=args.sha,
        tag=args.tag,
        run_id=args.run_id,
    )
    for text in warnings:
        print(f"::warning::{text}")
    for text in problems:
        print(f"::error::{text}")
    if problems:
        return 1
    print(f"✅ 产物来自发布链第一段 run {args.run_id}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
