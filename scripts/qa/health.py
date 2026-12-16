#!/usr/bin/env python3
"""流水线「失明」监督（影子）：独立于夜跑本身，从运行目录的产物判断这条流水线还看不看得见产品。

    python scripts/qa/health.py novice ~/TavottoNovice                      # 人话一行 + 退出码
    python scripts/qa/health.py novice ~/TavottoNovice --json --period-hours 24 --expected-tasks 8

状态（退出码）：``ok`` 0 / ``degraded`` 1 / ``blind`` 2 / ``unknown`` 3。

* ``blind``：没有有效报告、最近一次有效报告超过「周期 + 宽限」、或真正跑起来的任务不足一半。**这时夜跑的「全绿」没有意义。**
* ``degraded``：还在出报告，但缺任务、部分任务没跑起来、最近一次运行没产出报告、证据（截图 / 导出文件 / report.md）缺失。
* ``unknown``：判不了——根目录不存在、从没有过运行记录、故意暂停（``PAUSE``）。
* 为什么要独立查逐任务结果：``novice_walk.py`` 只有**全部**任务没跑起来才返回非零，部分失败时退出码仍是 0（Astra 在 :652 指出）。

新手夜跑之外的流水线：写一个 ``check_xxx(root, *, now, **opts) -> dict`` 并登记进 ``PIPELINES`` 即可，结果结构见 ``_result``。
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import novice_runs as nr  # noqa: E402

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

ORDER = {"ok": 0, "degraded": 1, "blind": 2}
EXIT = {"ok": 0, "degraded": 1, "blind": 2, "unknown": 3}
#: novice_walk.TASKS 的个数（12-15 起八个）；任务表变了用 --expected-tasks 覆盖，不在这里 import 夜跑脚本
NOVICE_EXPECTED_TASKS = 8
EXPORT_TASK = "edit-and-export"


def _result(status: str, findings: list[dict], **facts: object) -> dict:
    """统一结构：status、summary（一句人话）、findings（逐条）、facts（流水线自己的事实）。"""
    top = [f for f in findings if f["level"] == status] or findings
    summary = top[0]["text"] if top else "一切正常"
    label = {"ok": "正常", "degraded": "有缺口", "blind": "失明", "unknown": "判不了"}[status]
    return {"status": status, "summary": f"{label}：{summary}", "findings": findings, **facts}


def _f(level: str, code: str, text: str) -> dict:
    return {"level": level, "code": code, "text": text}


def _has_evidence(run: nr.Run, row: dict) -> bool:
    d = run.path / "shots" / str(row.get("id"))
    return d.is_dir() and any(d.glob("*.png"))


def check_novice(
    root: Path,
    *,
    now: datetime,
    period_hours: float = 24,
    grace_hours: float = 6,
    expected_tasks: int = NOVICE_EXPECTED_TASKS,
    running_hours: float = 4,
) -> dict:
    root = Path(root).expanduser()
    if not root.is_dir():
        return _result("unknown", [_f("unknown", "no_root", f"找不到运行根目录 {root}")])
    if (root / "PAUSE").exists():
        return _result("unknown", [_f("unknown", "paused", "夜跑被故意暂停了（有 PAUSE 文件）")])
    runs = nr.discover([root])
    if not runs:
        return _result("unknown", [_f("unknown", "no_runs", "还没有任何运行记录")])

    findings: list[dict] = []
    latest = runs[-1]
    good = [r for r in runs if r.valid]
    limit = timedelta(hours=period_hours + grace_hours)

    # 1. 有没有有效报告、超没超期
    if not good:
        findings.append(
            _f(
                "blind",
                "no_valid_report",
                "有运行目录，但没有一份有效报告（没有任何任务真正跑起来）",
            )
        )
        return _result("blind", findings, latest_run=latest.name, expected=expected_tasks)
    last_ok = good[-1]
    age = now - last_ok.started
    if age > limit:
        findings.append(
            _f(
                "blind",
                "overdue",
                f"最近一次有效报告是 {last_ok.started:%m-%d %H:%M}，已过 {age.total_seconds() / 3600:.0f} 小时"
                f"（周期 {period_hours:g} + 宽限 {grace_hours:g}），夜跑可能没在跑",
            )
        )

    # 2. 比最近有效报告更新的运行没产出（缺报告 / 空报告 / 损坏）：还在跑的不算
    if latest is not last_ok:
        in_progress = now - latest.started < timedelta(hours=running_hours) and latest.rows is None
        if not in_progress:
            findings.append(
                _f(
                    "degraded",
                    "latest_run_empty",
                    f"最近一次运行 {latest.started:%m-%d %H:%M} 没产出可用报告：{latest.problem or '没有任何任务跑起来'}",
                )
            )

    # 3. 最近有效报告里：任务数、没跑起来的、证据
    rows = [r for r in last_ok.rows or [] if isinstance(r, dict)]
    ran = last_ok.ran
    failed = [r for r in rows if "failure" in r]
    if len(ran) < expected_tasks / 2:
        findings.append(
            _f(
                "blind",
                "mostly_not_run",
                f"预期 {expected_tasks} 个任务，只有 {len(ran)} 个真正跑起来",
            )
        )
    if len(rows) < expected_tasks:
        findings.append(
            _f(
                "degraded",
                "tasks_missing",
                f"预期 {expected_tasks} 个任务，报告里只有 {len(rows)} 个，少了 {expected_tasks - len(rows)} 个没跑到",
            )
        )
    if failed:
        findings.append(
            _f(
                "degraded",
                "tasks_failed",
                f"{len(failed)} 个任务没跑起来（{'、'.join(str(r.get('id')) for r in failed)}），但夜跑的退出码仍可能是 0",
            )
        )
    if not last_ok.has_report:
        findings.append(_f("degraded", "no_report_md", "有 results.json 但没有 report.md"))
    no_shots = [str(r.get("id")) for r in ran if not _has_evidence(last_ok, r)]
    if no_shots:
        level = "blind" if len(no_shots) == len(ran) else "degraded"
        findings.append(
            _f(
                level,
                "evidence_missing",
                f"{len(no_shots)} 个任务有判定却没有截图证据（{'、'.join(no_shots)}）",
            )
        )
    for r in ran:
        if r.get("id") == EXPORT_TASK and "artifacts" in r:
            # 只认真留下来的 PDF：超过留存上限的只记了名字和大小、没有 path；留存后又被删的文件也不算
            kept = [
                a
                for a in r["artifacts"] or []
                if str(a.get("name", "")).lower().endswith(".pdf")
                and a.get("path")
                and (last_ok.path / str(a["path"])).is_file()
            ]
            if not kept:
                findings.append(
                    _f("degraded", "export_not_kept", "edit-and-export 没有留存导出的 PDF")
                )

    status = max((f["level"] for f in findings), key=lambda x: ORDER[x], default="ok")
    return _result(
        status,
        findings,
        latest_run=latest.name,
        latest_valid_run=last_ok.name,
        age_hours=round(age.total_seconds() / 3600, 1),
        expected=expected_tasks,
        ran=len(ran),
        failed=len(failed),
    )


PIPELINES = {"novice": check_novice}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="流水线失明监督（影子；只读）")
    ap.add_argument("pipeline", choices=sorted(PIPELINES))
    ap.add_argument("root", type=Path)
    ap.add_argument("--period-hours", type=float, default=24)
    ap.add_argument("--grace-hours", type=float, default=6)
    ap.add_argument("--expected-tasks", type=int, default=NOVICE_EXPECTED_TASKS)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--now", help="测试用：ISO 时间，默认当前本地时间")
    a = ap.parse_args(argv)
    now = datetime.fromisoformat(a.now) if a.now else datetime.now()
    res = PIPELINES[a.pipeline](
        a.root,
        now=now,
        period_hours=a.period_hours,
        grace_hours=a.grace_hours,
        expected_tasks=a.expected_tasks,
    )
    if a.json:
        print(json.dumps(res, ensure_ascii=False, indent=1))
    else:
        print(res["summary"])
        for f in res["findings"]:
            print(f"  - [{f['level']}] {f['text']}")
    return EXIT[res["status"]]


if __name__ == "__main__":
    sys.exit(main())
