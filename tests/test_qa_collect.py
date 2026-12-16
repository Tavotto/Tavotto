"""`scripts/qa/collect.py`（卡点聚合）与 `scripts/qa/health.py`（失明监督）的口径。全部用合成的 results.json。

collect 守的是分流规则：同一卡点连续多晚只聚成 1 项、跨任务合并、「模型自己点错」单列不升级、只有模型看到的卡点要
多天才升级而机器确认的错误第一次就进待复现。health 守 Astra 的首个验收目标：缺报告、空报告、部分任务没跑起来、
证据缺失四种情况都认得出来。
"""

from __future__ import annotations

import importlib.util
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
QA = ROOT / "scripts" / "qa"
sys.path.insert(0, str(QA))


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, QA / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


collect = _load("collect")
health = _load("health")

STUCK = "数据列表里 units_second_row.csv 后面标着「没认准」，没有解释是什么意思。"
TASKS8 = [
    "line-from-csv",
    "merge-runs",
    "four-figures",
    "missing-package",
    "data-elsewhere",
    "write-then-read",
    "recolor-bars",
    "edit-and-export",
]


def _row(tid, stuck=(), completed=True, page_errors=(), metrics=None, why="做成了。"):
    return {
        "id": tid,
        "goal": "g",
        "ended": "自己说做完了",
        "steps": 4,
        "seconds": 10,
        "verdict": {
            "completed": completed,
            "why": why,
            "stuck_points": [
                {"steps": s[0], "what": s[1], "kind": s[2]}
                if len(s) == 3
                else {"steps": "2", "what": s[0], "kind": s[1]}
                for s in stuck
            ],
        },
        "metrics": metrics or {},
        "log": [{"step": 2, "page_errors": list(page_errors)}] if page_errors else [],
    }


def _run(root: Path, name: str, rows, *, shots=True, report=True) -> Path:
    d = root / name
    d.mkdir(parents=True)
    if rows is not None:
        (d / "results.json").write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    if report:
        (d / "report.md").write_text("# r\n", encoding="utf-8")
    if shots and rows:
        for r in rows:
            if isinstance(r, dict) and "failure" not in r:
                (d / "shots" / r["id"]).mkdir(parents=True)
                (d / "shots" / r["id"] / "02.png").write_bytes(b"png")
    return d


def _issues(root: Path, **kw) -> list[dict]:
    return collect.build(collect.nr.discover([root]), **kw)["issues"]


# ── collect ───────────────────────────────────────────────────────────────────


def test_same_stuck_point_five_nights_is_one_issue(tmp_path):
    for day in range(12, 17):
        _run(
            tmp_path, f"202612{day}-060000", [_row("line-from-csv", [("2-3", STUCK, "看不懂文字")])]
        )
    issues = _issues(tmp_path)
    assert len(issues) == 1
    i = issues[0]
    assert i["fingerprint"] == "model|没认准"
    assert len(i["days_in_window"]) == 5 and i["triage"] == "escalate"
    assert i["first_seen"].startswith("20261212") and i["last_seen"].startswith("20261216")
    assert i["evidence"][0].endswith("02.png")


def test_rewording_across_nights_still_one_issue(tmp_path):
    # 同一处的措辞每晚都不同，只有引用的界面原文（「没认准」）稳定
    texts = [
        "文件后面标着「没认准」，用户看不懂。",
        "「没认准」没有解释，不知道能不能画。",
        "用户担心被标成「没认准」的文件读不出来。",
    ]
    for i, t in enumerate(texts):
        _run(tmp_path, f"2026121{i + 2}-060000", [_row("line-from-csv", [(t, "看不懂文字")])])
    assert len(_issues(tmp_path)) == 1


def test_same_spot_in_two_tasks_counts_once(tmp_path):
    rows = [
        _row("line-from-csv", [("2-3", STUCK, "看不懂文字")]),
        _row("merge-runs", [("4-9", "merge_b.csv 标着「没认准」，界面没有解释。", "看不懂文字")]),
    ]
    _run(tmp_path, "20261216-060000", rows)
    issues = _issues(tmp_path)
    assert len(issues) == 1
    assert issues[0]["tasks"] == ["line-from-csv", "merge-runs"]
    assert issues[0]["areas"] == ["数据出图"]


def test_model_only_stuck_needs_three_days_in_the_last_five(tmp_path):
    for day in (15, 16):
        _run(tmp_path, f"202612{day}-060000", [_row("line-from-csv", [("2", STUCK, "看不懂文字")])])
    assert _issues(tmp_path)[0]["triage"] == "watch"
    _run(tmp_path, "20261217-060000", [_row("line-from-csv", [("2", STUCK, "看不懂文字")])])
    assert _issues(tmp_path)[0]["triage"] == "escalate"


def test_old_appearances_outside_the_window_do_not_count(tmp_path):
    # 三天出现在窗口之外（更早），最近五个有效运行日里只出现一天
    for day in (1, 2, 3):
        _run(
            tmp_path,
            f"202612{day:02d}-060000",
            [_row("line-from-csv", [("2", STUCK, "看不懂文字")])],
        )
    for day in (10, 11, 12, 13):
        _run(tmp_path, f"202612{day}-060000", [_row("line-from-csv")])
    _run(tmp_path, "20261214-060000", [_row("line-from-csv", [("2", STUCK, "看不懂文字")])])
    i = _issues(tmp_path)[0]
    assert len(i["days_seen"]) == 4 and len(i["days_in_window"]) == 1 and i["triage"] == "watch"


def test_model_misclick_is_listed_apart_and_never_escalated(tmp_path):
    for day in range(12, 17):
        _run(
            tmp_path,
            f"202612{day}-060000",
            [
                _row(
                    "recolor-bars",
                    [("3", "点了一个不明的「图标按钮 X」没有推进任务。", "模型自己点错")],
                )
            ],
        )
    (i,) = _issues(tmp_path)
    assert i["triage"] == "misclick" and len(i["days_in_window"]) == 5
    assert "模型自己点错" in collect.digest(collect.build(collect.nr.discover([tmp_path])))


def test_machine_confirmed_error_is_triaged_on_first_sight(tmp_path):
    rows = [_row("merge-runs", page_errors=["TypeError: x is not a function at 0x7f3a"])]
    _run(tmp_path, "20261216-060000", rows)
    (i,) = _issues(tmp_path)
    assert i["triage"] == "repro" and i["source"] == "机器确认" and len(i["days_in_window"]) == 1


def test_machine_errors_with_different_numbers_merge_but_paths_dont_leak(tmp_path):
    _run(tmp_path, "20261215-060000", [_row("a", page_errors=["Boom at /tmp/x1/a.js:12"])])
    _run(tmp_path, "20261216-060000", [_row("b", page_errors=["Boom at /tmp/y9/a.js:98"])])
    assert len(_issues(tmp_path)) == 1


def test_expected_block_code_is_not_an_error_but_unexpected_is(tmp_path):
    ok = _row("write-then-read", metrics={"blocked_codes": ["safe_file_operation_blocked"]})
    odd = _row("merge-runs", metrics={"blocked_codes": ["something_new"]})
    _run(tmp_path, "20261216-060000", [ok, odd])
    (i,) = _issues(tmp_path)
    assert i["fingerprint"] == "machine|被拦|something_new"


def test_failed_task_is_infra_not_product(tmp_path):
    rows = [
        _row("merge-runs"),
        {"id": "four-figures", "failure": "浏览器驱动退出了（见 browser.log）"},
    ]
    _run(tmp_path, "20261216-060000", rows)
    (i,) = _issues(tmp_path)
    assert i["triage"] == "infra"


def test_invalid_runs_do_not_count_as_valid_days(tmp_path):
    _run(tmp_path, "20261215-060000", [{"id": "a", "failure": "x"}])  # 全没跑起来
    _run(tmp_path, "20261216-060000", [_row("line-from-csv", [("2", STUCK, "看不懂文字")])])
    r = collect.build(collect.nr.discover([tmp_path]))
    assert r["valid_days"] == ["2026-12-16"] and r["skipped_runs"][0]["run"] == "20261215-060000"


def test_quality_note_in_why_merges_with_stuck_point_about_the_same_defect(tmp_path):
    _run(
        tmp_path,
        "20261215-060000",
        [
            _row(
                "edit-and-export",
                [("6-7", "字号改成 18 后纵轴标题超出了图框，被截断。", "不知道下一步")],
            )
        ],
    )
    _run(
        tmp_path,
        "20261216-060000",
        [_row("edit-and-export", why="导出成功，但纵轴标题在两端被裁掉，显示为 ghness。")],
    )
    (i,) = _issues(tmp_path)
    assert i["fingerprint"] == "model|文字被截断" and len(i["days_seen"]) == 2


def test_negated_truncation_is_not_a_finding(tmp_path):
    _run(tmp_path, "20261216-060000", [_row("edit-and-export", why="标题没有被截断，导出完整。")])
    assert _issues(tmp_path) == []


def test_collect_cli_writes_issues_and_digest(tmp_path):
    _run(
        tmp_path / "runs", "20261216-060000", [_row("line-from-csv", [("2", STUCK, "看不懂文字")])]
    )
    out = tmp_path / "out"
    assert collect.main([str(tmp_path / "runs"), "--out", str(out)]) == 0
    data = json.loads((out / "issues.json").read_text(encoding="utf-8"))
    assert data["mode"] == "shadow" and len(data["issues"]) == 1
    assert "没认准" in (out / "digest.md").read_text(encoding="utf-8")


# ── health ────────────────────────────────────────────────────────────────────

NOW = datetime(2026, 12, 17, 0, 30)


def _healthy(root: Path, name: str = "20261216-060000") -> Path:
    return _run(root, name, [_row(t) for t in TASKS8])


def _check(root: Path, **kw) -> dict:
    return health.check_novice(root, now=kw.pop("now", NOW), **kw)


def test_health_ok_when_everything_is_there(tmp_path):
    _healthy(tmp_path)
    assert _check(tmp_path)["status"] == "ok"


def test_health_unknown_without_root_runs_or_when_paused(tmp_path):
    assert _check(tmp_path / "nope")["status"] == "unknown"
    assert _check(tmp_path)["status"] == "unknown"
    (tmp_path / "PAUSE").write_text("")
    _healthy(tmp_path)
    assert _check(tmp_path)["status"] == "unknown"


def test_health_missing_report_for_the_latest_run(tmp_path):
    _healthy(tmp_path, "20261215-100000")
    _run(tmp_path, "20261216-060000", None, report=False)  # 夜跑起来了，什么也没留下
    r = _check(tmp_path, now=datetime(2026, 12, 16, 12, 0))
    assert r["status"] == "degraded"
    assert any(f["code"] == "latest_run_empty" for f in r["findings"])


def test_health_blind_when_report_is_overdue(tmp_path):
    _healthy(tmp_path)
    r = _check(tmp_path, now=datetime(2026, 12, 18, 12, 0))
    assert r["status"] == "blind" and any(f["code"] == "overdue" for f in r["findings"])


def test_health_blind_when_the_only_run_has_no_report(tmp_path):
    _run(tmp_path, "20261216-060000", None, report=False)
    assert _check(tmp_path)["status"] == "blind"


def test_health_empty_report(tmp_path):
    _run(tmp_path, "20261216-060000", [])
    r = _check(tmp_path)
    assert r["status"] == "blind" and "没有一份有效报告" in r["summary"]


def test_health_empty_latest_report_after_a_good_one_is_degraded(tmp_path):
    _healthy(tmp_path, "20261215-100000")
    _run(tmp_path, "20261216-060000", [])
    r = _check(tmp_path, now=datetime(2026, 12, 16, 12, 0))
    assert r["status"] == "degraded" and "空的" in r["summary"]


def test_health_run_still_in_progress_is_not_a_finding(tmp_path):
    _healthy(tmp_path, "20261216-060000")
    _run(tmp_path, "20261217-000000", None, report=False)
    assert _check(tmp_path)["status"] == "ok"


def test_health_partial_tasks_not_run_even_though_walk_would_exit_zero(tmp_path):
    rows = [_row(t) for t in TASKS8[:6]]
    rows += [{"id": t, "failure": "浏览器驱动退出了"} for t in TASKS8[6:]]
    _run(tmp_path, "20261216-060000", rows)
    r = _check(tmp_path)
    assert r["status"] == "degraded" and r["failed"] == 2
    assert any(f["code"] == "tasks_failed" for f in r["findings"])


def test_health_tasks_that_never_started_are_counted(tmp_path):
    _run(tmp_path, "20261216-060000", [_row(t) for t in TASKS8[:6]])
    r = _check(tmp_path)
    assert r["status"] == "degraded" and any(f["code"] == "tasks_missing" for f in r["findings"])


def test_health_blind_when_most_tasks_did_not_run(tmp_path):
    rows = [_row(TASKS8[0])] + [{"id": t, "failure": "x"} for t in TASKS8[1:]]
    _run(tmp_path, "20261216-060000", rows)
    assert _check(tmp_path)["status"] == "blind"


def test_health_missing_evidence(tmp_path):
    d = _healthy(tmp_path)
    for png in (d / "shots" / "merge-runs").glob("*.png"):
        png.unlink()
    r = _check(tmp_path)
    assert r["status"] == "degraded"
    assert any(f["code"] == "evidence_missing" and "merge-runs" in f["text"] for f in r["findings"])


def test_health_blind_when_no_task_has_any_evidence(tmp_path):
    _run(tmp_path, "20261216-060000", [_row(t) for t in TASKS8], shots=False)
    assert _check(tmp_path)["status"] == "blind"


def test_health_missing_report_md_is_a_gap(tmp_path):
    _run(tmp_path, "20261216-060000", [_row(t) for t in TASKS8], report=False)
    assert any(f["code"] == "no_report_md" for f in _check(tmp_path)["findings"])


def test_health_export_pdf_not_kept_only_judged_for_the_new_format(tmp_path):
    old = [_row(t) for t in TASKS8]
    _run(tmp_path, "20261216-010000", old)  # 旧格式：没有 artifacts 键，不判
    assert _check(tmp_path)["status"] == "ok"
    new = [_row(t) for t in TASKS8]
    new[-1]["artifacts"] = []
    _run(tmp_path, "20261216-060000", new)
    r = _check(tmp_path)
    assert r["status"] == "degraded" and any(f["code"] == "export_not_kept" for f in r["findings"])
    run = tmp_path / "20261216-060000"

    def write(arts):
        new[-1]["artifacts"] = arts
        (run / "results.json").write_text(json.dumps(new), encoding="utf-8")
        return _check(tmp_path)

    # Codex #3043 P2：超过留存上限（只有名字和大小、没有 path）或留存文件已不在，都不算有证据
    r = write([{"name": "x.pdf", "size": 3 * 2**30}])
    assert r["status"] == "degraded" and any(f["code"] == "export_not_kept" for f in r["findings"])
    r = write([{"name": "x.pdf", "size": 3, "path": "exports/edit-and-export/x.pdf"}])
    assert r["status"] == "degraded", "path 指向的文件不存在"
    (run / "exports" / "edit-and-export").mkdir(parents=True)
    (run / "exports" / "edit-and-export" / "x.pdf").write_bytes(b"%PD")
    assert _check(tmp_path)["status"] == "ok"


def test_health_cli_exit_codes(tmp_path, capsys):
    _healthy(tmp_path)
    assert health.main(["novice", str(tmp_path), "--now", "2026-12-17T00:30"]) == 0
    assert health.main(["novice", str(tmp_path), "--now", "2026-12-19T00:30"]) == 2
    assert health.main(["novice", str(tmp_path / "nope")]) == 3
    capsys.readouterr()
