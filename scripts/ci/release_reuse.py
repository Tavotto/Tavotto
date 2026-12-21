#!/usr/bin/env python3
"""判断：正式发布能不能直接用某次演练的产物。

只回答「能 / 不能 + 原因」，不派发、不下载、不发布。**任何一条核不上、读不到、看不懂，答案都是
「不能」**——调用方据此走完整路径（重新构建 + 重新过 Lab），所以这里的失败永远偏向多做一遍。

核四件事：
1. 那次 run 是本仓库 main 上手动派发的 `release.yml`、第一次执行就成功、提交就是要发布的 SHA、够新；
2. 第二段要下载的产物一个不少、没过期、没有重名；
3. 该 SHA 最新的 `lab/release` 是 success；
4. 那条 status 写明 Lab 验的就是这次 run（描述末尾的 `source_run=<id>`，由 ci-infra 写）。

哪次演练由 `--run-id` 给，或写在正式 tag 的附注里（单独一行 `rehearsal-run: <id>`，`--tag` 去读）。
`release.yml::trust` 的「走哪条路」一步读这个答案：开关没开时正式发布照走完整路径。

纯标准库。取数走 `gh api`，判断是纯函数 `evaluate`，用例见 tests/test_release_reuse.py。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _common  # noqa: E402,F401  （import 即把输出钉成 UTF-8）

REPOSITORY = "Tavotto/Tavotto"
WORKFLOW_PATH = ".github/workflows/release.yml"
LAB_CONTEXT = "lab/release"
MAX_AGE = timedelta(days=14)
#: 产物离过期至少还要有这么久，免得发布到一半取不到
MIN_ARTIFACT_LIFE = timedelta(days=2)

#: `release-publish.yml::validate_artifacts` 要从第一段 run 下载的全部产物
REQUIRED_ARTIFACTS = (
    "dist",
    "desktop-tauri-nsis",
    "desktop-tauri-dmg",
    "desktop-tauri-dmg-intel",
    "artifact-manifest-python",
    "artifact-manifest-nsis",
    "artifact-manifest-dmg",
    "artifact-manifest-dmg-intel",
    "updater-manifest",
)

_LAB_RUN_URL = re.compile(r"https://github\.com/Tavotto/ci-infra/actions/runs/([0-9]+)")
_SOURCE_RUN = re.compile(r" source_run=([0-9]+)")
_REHEARSAL = re.compile(r"rehearsal-run:(.*)")


def _time(value: object) -> datetime:
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError(f"时间没有时区：{value}")
    return parsed


def _run_problems(run: dict, sha: str, run_id: int, now: datetime) -> list[str]:
    expected = {
        "id": run_id,
        "path": WORKFLOW_PATH,
        "event": "workflow_dispatch",
        "status": "completed",
        "conclusion": "success",
        "head_branch": "main",
        "head_sha": sha,
        # 重跑会不会替换产物没有核实过，所以只认第一次
        "run_attempt": 1,
    }
    problems = [
        f"演练 run 的 {key} 是 {run.get(key)!r}，应为 {want!r}"
        for key, want in expected.items()
        if run.get(key) != want
    ]
    for key in ("repository", "head_repository"):
        name = (run.get(key) or {}).get("full_name")
        if name != REPOSITORY:
            problems.append(f"演练 run 的 {key} 是 {name!r}，应为 {REPOSITORY!r}")
    age = now - _time(run["created_at"])
    if age > MAX_AGE:
        problems.append(f"演练已过去 {age.days} 天，超过 {MAX_AGE.days} 天")
    elif age < timedelta(0):
        problems.append(f"演练的创建时间在将来：{run['created_at']}")
    return problems


def _artifact_problems(listing: dict, now: datetime) -> list[str]:
    artifacts = listing["artifacts"]
    if listing["total_count"] != len(artifacts):
        return [f"产物清单没读全：共 {listing['total_count']} 个，只读到 {len(artifacts)} 个"]
    problems = []
    for name in REQUIRED_ARTIFACTS:
        found = [a for a in artifacts if a["name"] == name]
        if len(found) != 1:
            problems.append(f"产物 {name} 有 {len(found)} 个，应恰好 1 个")
        elif found[0]["expired"] is not False:
            problems.append(f"产物 {name} 已过期")
        elif _time(found[0]["expires_at"]) - now < MIN_ARTIFACT_LIFE:
            problems.append(f"产物 {name} 将在 {found[0]['expires_at']} 过期，剩余时间不足")
    return problems


def _lab_problems(statuses: list[dict], run_id: int) -> tuple[list[str], str]:
    lab = [s for s in statuses if s["context"] == LAB_CONTEXT]
    if not lab:
        return [f"该提交没有 {LAB_CONTEXT} 结论"], ""
    # 只看最新一条：同一提交后来又红过的话，旧的绿不算数
    latest = max(lab, key=lambda s: (_time(s["created_at"]), s["id"]))
    problems = []
    if latest["state"] != "success":
        problems.append(f"最新的 {LAB_CONTEXT} 是 {latest['state']!r}")
    url = _LAB_RUN_URL.fullmatch(latest.get("target_url") or "")
    if not url:
        problems.append(f"{LAB_CONTEXT} 没有指向 ci-infra 的 run：{latest.get('target_url')!r}")
    description = latest.get("description") or ""
    bound = _SOURCE_RUN.findall(description)
    if len(bound) != 1 or not description.endswith(f" source_run={bound[0]}"):
        problems.append(f"{LAB_CONTEXT} 没有写明验的是哪次 run 的产物")
    elif bound[0] != str(run_id):
        problems.append(f"Lab 验的是 run {bound[0]} 的产物，不是 {run_id}")
    return problems, url.group(1) if url else ""


def evaluate(
    *, run: dict, artifacts: dict, statuses: list[dict], sha: str, run_id: int, now: datetime
) -> dict:
    """返回 `{"reuse": bool, "lab_run_id": str, "problems": [...]}`。看不懂的数据也算核不上。"""
    try:
        lab_problems, lab_run_id = _lab_problems(statuses, run_id)
        problems = [
            *_run_problems(run, sha, run_id, now),
            *_artifact_problems(artifacts, now),
            *lab_problems,
        ]
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        problems, lab_run_id = [f"GitHub 返回的数据看不懂：{type(exc).__name__}: {exc}"], ""
    return {
        "reuse": not problems,
        "lab_run_id": "" if problems else lab_run_id,
        "problems": problems,
    }


def _gh(path: str) -> object:
    done = subprocess.run(
        ["gh", "api", path], capture_output=True, text=True, encoding="utf-8", timeout=60
    )
    if done.returncode:
        raise RuntimeError(f"gh api {path} 退出码 {done.returncode}：{done.stderr.strip()[:300]}")
    return json.loads(done.stdout)


def rehearsal_in_tag(tag: str, sha: str) -> str:
    """正式 tag 附注里写的演练 run id；没写、写重了或读不到都抛 ValueError / RuntimeError。

    走 API 而不读本地仓库：`actions/checkout` 在 tag 触发时可能把附注 tag 换成裸提交。
    """
    if not re.fullmatch(r"v[0-9A-Za-z.+-]+", tag):
        raise ValueError(f"tag 名形状不对：{tag!r}")
    ref = _gh(f"repos/{REPOSITORY}/git/ref/tags/{tag}")["object"]
    if ref["type"] != "tag":
        raise ValueError(f"{tag} 没有附注，读不到 rehearsal-run")
    annotation = _gh(f"repos/{REPOSITORY}/git/tags/{ref['sha']}")
    if annotation["object"]["sha"] != sha:
        raise ValueError(f"{tag} 指向 {annotation['object']['sha']}，不是要发布的 {sha}")
    lines = [m for m in map(_REHEARSAL.fullmatch, annotation["message"].splitlines()) if m]
    if len(lines) != 1:
        raise ValueError(f"{tag} 的附注里 rehearsal-run 有 {len(lines)} 行，应恰好 1 行")
    return lines[0].group(1).strip()


def decide(sha: str, run_id: str, now: datetime) -> dict:
    if not re.fullmatch(r"[0-9a-f]{40}", sha) or not re.fullmatch(r"[1-9][0-9]*", run_id):
        problem = f"参数形状不对：sha={sha!r} run_id={run_id!r}"
        return {"reuse": False, "lab_run_id": "", "problems": [problem]}
    base = f"repos/{REPOSITORY}"
    try:
        run = _gh(f"{base}/actions/runs/{run_id}")
        artifacts = _gh(f"{base}/actions/runs/{run_id}/artifacts?per_page=100")
        statuses = _gh(f"{base}/commits/{sha}/statuses?per_page=100")
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        return {"reuse": False, "lab_run_id": "", "problems": [f"读 GitHub 失败：{exc}"]}
    return evaluate(
        run=run, artifacts=artifacts, statuses=statuses, sha=sha, run_id=int(run_id), now=now
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="判断正式发布能不能直接用某次演练的产物")
    parser.add_argument("--sha", required=True, help="要发布的完整 40 位提交")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--run-id", help="那次演练（release.yml）的 run id")
    source.add_argument("--tag", help="正式 tag；从它的附注里读演练的 run id")
    args = parser.parse_args(argv)

    run_id, result = args.run_id, None
    if args.tag is not None:
        try:
            run_id = rehearsal_in_tag(args.tag, args.sha)
        except (AttributeError, KeyError, OSError, RuntimeError, TypeError, ValueError) as exc:
            problems = [f"读不到演练的 run id：{exc}"]
            result = {"reuse": False, "lab_run_id": "", "problems": problems}
        except subprocess.SubprocessError as exc:
            problems = [f"读 GitHub 失败：{exc}"]
            result = {"reuse": False, "lab_run_id": "", "problems": problems}
    if result is None:
        result = decide(args.sha, run_id, datetime.now(timezone.utc))
    lines = [
        f"演练 run {run_id or '（未知）'} 的产物"
        f"{'可以复用' if result['reuse'] else '不能复用，走完整路径'}",
        *(f"- {p}" for p in result["problems"]),
    ]
    print("\n".join(lines))
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write("## 能否复用演练产物\n\n" + "\n".join(lines) + "\n")
    if output := os.environ.get("GITHUB_OUTPUT"):
        with open(output, "a", encoding="utf-8") as fh:
            fh.write(
                f"reuse={str(result['reuse']).lower()}\n"
                f"source_run_id={run_id if result['reuse'] else ''}\n"
                f"lab_run_id={result['lab_run_id']}\n"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
