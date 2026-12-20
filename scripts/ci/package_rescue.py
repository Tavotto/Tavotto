#!/usr/bin/env python3
"""合并组里 package 没成功时：是不是**只**死了 Intel 那一格、而且死因是机器失联或 job 超时。

由 ci.yml 的 `package-rescue` 调用（规则全文 docs/rules/ci/ci-lanes.md）。只有这时才输出 `intel_only=true`、
由 `package-retry` 补跑一次；真失败、别的平台也没过、判不出、取不到数，一律 `false`（随后取消本轮）。
只用标准库、单文件：运行时从默认分支取来、以 `python3 -I` 执行。
"""

from __future__ import annotations

import json
import os
import sys
import urllib.request

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

LEG = "package (macos-26-intel, 3.13)"
#: 两种死法都没有失败步骤，只写在 check run 注解里（失联的 job 记 failure，超时的记 cancelled）。
DEATHS = (
    "The hosted runner lost communication with the server.",
    "The job has exceeded the maximum execution time of",
)


def verdict(jobs: list[dict], annotations) -> tuple[bool, str]:
    """(能不能补跑, 理由)。`annotations(job_id)` 返回那个 job 的注解文本列表。"""
    legs = [j for j in jobs if j["name"].startswith("package (")]
    dead = [j for j in legs if j["conclusion"] != "success"]
    if [j["name"] for j in dead] != [LEG]:
        return False, f"没成功的不只是 {LEG}：{[j['name'] for j in dead]}"
    job = dead[0]
    # 步骤自己报了失败就是真失败，哪怕机器随后也失联了。
    failed = [s["name"] for s in job.get("steps") or [] if s.get("conclusion") == "failure"]
    if failed:
        return False, f"真失败：{failed}"
    notes = annotations(job["id"])
    if not any(note.startswith(DEATHS) for note in notes):
        return False, f"看不出是失联或超时：{notes}"
    return True, f"{LEG} 失联或超时，没有失败步骤"


def _get(path: str):
    request = urllib.request.Request(
        f"https://api.github.com/repos/{os.environ['GITHUB_REPOSITORY']}{path}",
        headers={
            "Authorization": f"Bearer {os.environ['GH_TOKEN']}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read())


def run_jobs(get) -> list[dict]:
    base = f"/actions/runs/{os.environ['GITHUB_RUN_ID']}/attempts/{os.environ['GITHUB_RUN_ATTEMPT']}/jobs"
    jobs: list[dict] = []
    for page in range(1, 11):
        listing = get(f"{base}?per_page=100&page={page}")
        jobs += listing["jobs"]
        if len(jobs) >= listing["total_count"]:
            return jobs
        if not listing["jobs"]:
            break
    raise RuntimeError("任务没有列全")


def main(get=_get) -> int:
    try:
        ok, why = verdict(
            run_jobs(get),
            lambda job_id: [
                str(n.get("message") or "")
                for n in get(f"/check-runs/{job_id}/annotations?per_page=100")
            ],
        )
    except Exception as exc:  # noqa: BLE001 - 取不到数 = 判不出 = 不补跑
        ok, why = False, f"取不到数：{exc!r}"
    print(f"::notice::{'补跑一次' if ok else '不补跑'}（{why}）")
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
        out.write(f"intel_only={'true' if ok else 'false'}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
