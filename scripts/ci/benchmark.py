#!/usr/bin/env python3
"""性能回归门禁：在固定机器上跑基线，与历史比较。

**测量本身复用 `scripts/bench_render.py`**——那份脚本已经把「怎么量才有意义」
解决过一遍了（真实 HTTP 链路而不是直接 import 引擎、冷热分开、取中位数而不是
均值、每次数据目录全新）。这里只补它没有的那一半：**把数字存下来，并和上一次比**。

固定机器是这条门禁成立的前提，也是它最脆弱的地方：

* **先查污染再测量**。别人的构建正占着 16 个核时量出来的数字毫无意义。
  把「机器忙」误报成「Tavotto 变慢了」，比不量还糟——它会让人去优化一个
  根本不存在的回归。查出来就明确报 `environment_contaminated`，
  **不静默接受一份没意义的 benchmark**。
* **候选版永不覆盖基线**。release 只比不写；只有 main 模式跑绿之后才滚动更新。
  否则「和基线比」会退化成「和自己比」。
* **基线带完整元数据**（SHA / CPU / Python / 时间戳）。换过机器或换过解释器
  之后的数字与上一版不可比，没有元数据就无法事后判断那次回归是真是假。

阈值第一阶段刻意宽松（中位数劣化 > 25%）。目标是抓住「明显变慢了」，
不是抓抖动——等积累几周数据之后再收紧。

用法：
    python scripts/ci/benchmark.py --python .venv/bin/python --mode main
    python scripts/ci/benchmark.py --python .venv/bin/python --mode release --no-update
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_HERE.parent))

import bench_render  # noqa: E402
import cold_render  # noqa: E402
from _common import (  # noqa: E402
    CiError,
    ensure_layout,
    run_metadata,
    summary,
    summary_table,
    write_report,
)
from render_reliability import percentiles  # noqa: E402

REPO = _HERE.parents[1]
DEFAULT_FIGURES = REPO / "examples" / "figures"
# 第一阶段的门槛。宽松是有意的：先证明这条链路能稳定产出可比数字，
# 再谈收紧。收紧之前请先看 baselines/perf/ 里累积的历史波动。
REGRESSION_PCT = 25.0
# 环境污染判据。load average 用「每核负载」而不是绝对值，16 核机器上
# load=4 是空闲，4 核机器上 load=4 已经满了。
MAX_LOAD_PER_CPU = 0.35
MIN_FREE_RAM_GIB = 4.0


# ---------------------------------------------------------------- 环境体检
def _load_avg() -> float:
    try:
        return os.getloadavg()[0]
    except (OSError, AttributeError):
        return 0.0


def _free_ram_gib() -> float:
    try:
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("MemAvailable:"):
                return round(int(line.split()[1]) / 1024 / 1024, 1)
    except (OSError, ValueError, IndexError):
        pass
    return -1.0


def check_environment() -> tuple[bool, dict]:
    """机器现在适不适合量性能。"""
    cpus = os.cpu_count() or 1
    load = _load_avg()
    free = _free_ram_gib()
    per_cpu = load / cpus
    facts = {
        "load_avg_1m": round(load, 2),
        "cpu_count": cpus,
        "load_per_cpu": round(per_cpu, 3),
        "free_ram_gib": free,
    }
    reasons = []
    if per_cpu > MAX_LOAD_PER_CPU:
        reasons.append(
            f"每核负载 {per_cpu:.2f} > {MAX_LOAD_PER_CPU}（load {load:.1f} / {cpus} 核）"
        )
    if 0 <= free < MIN_FREE_RAM_GIB:
        reasons.append(f"可用内存仅 {free} GiB < {MIN_FREE_RAM_GIB}")
    facts["reasons"] = reasons
    return (not reasons), facts


# ---------------------------------------------------------------- 测量
def measure(
    python: str, figures: Path, repeat: int, out_json: Path, inline_svg: bool = False
) -> dict:
    """跑 bench_render.py，拿它的原始 JSON。

    只跑 **Python 池** 一条控制面（`--plane python`）：workerd 那条也值得看，
    但两条一起跑会让墙钟翻倍，而回归判定只需要一条稳定的参照系。
    要对照两条控制面时用 bench_render 自己跑，那是它本来的用途。
    """
    cmd = [
        python,
        str(REPO / "scripts" / "bench_render.py"),
        "--python",
        python,
        "--figures",
        str(figures),
        "--repeat",
        str(repeat),
        "--plane",
        "python",
        "--json",
        str(out_json),
    ]
    if inline_svg:
        cmd.append("--inline-svg")
    print(f"$ {' '.join(cmd)}", flush=True)
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=5400)
    if r.returncode != 0:
        raise CiError(
            "bench_failed",
            f"bench_render.py 退出码 {r.returncode}：\n{r.stdout[-1500:]}\n{r.stderr[-1500:]}",
        )
    try:
        return json.loads(out_json.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise CiError("bench_no_json", f"读不到 bench_render 的 JSON：{exc}") from exc


def extract_metrics(raw: dict) -> dict[str, float]:
    """把 bench_render 的原始行压成「指标名 → 毫秒」。

    只取**总时长**这一层：分项（script_build / patch_apply / canvas_draw）
    在排查时有用，但拿它们做门禁会让噪声源翻好几倍。
    """
    out: dict[str, float] = {}
    for row in raw.get("rows", []):
        pid = row.get("id", "?")
        cold = row.get("cold") or {}
        hot = row.get("hot") or {}
        if row.get("really_cold") and isinstance(cold.get("total_ms"), (int, float)):
            out[f"{pid}::cold_total_ms"] = float(cold["total_ms"])
        if isinstance(hot.get("total_ms"), (int, float)):
            out[f"{pid}::hot_total_ms"] = float(hot["total_ms"])
        if isinstance(row.get("export_wall_ms"), (int, float)) and row.get("export_ok"):
            out[f"{pid}::export_ms"] = float(row["export_wall_ms"])
    return out


# ---------------------------------------------------------------- 基线
SIMPLE_PANEL = "Fig1_kinetics.pdf"
HOT_P95_LIMIT_MS = 300
MATRIX_LIMITS_MS = {p: case.limit_ms for p, case in bench_render.EDIT_MATRIX.items()}


def measure_matrix(python: str, repeat: int, tmp: Path) -> dict:
    """Build only repository fixtures in a fresh project, outside timed requests."""
    executable = Path(shutil.which(python) or python).absolute()
    project = tmp / "figures"
    try:
        project.mkdir()
        for panel, case in bench_render.EDIT_MATRIX.items():
            script = (project / panel).with_suffix(".py")
            shutil.copyfile(case.script, script)
            subprocess.run(
                [str(executable), script.name],
                cwd=project,
                check=True,
                env={**os.environ, "MPLBACKEND": "Agg"},
                timeout=120,
            )
    except (OSError, subprocess.SubprocessError) as exc:
        raise CiError("matrix_fixture_failed", f"无法生成热编辑测试项目 {exc}") from exc
    return measure(python, project, repeat, tmp / "matrix.json", True)


def render_evidence(raw: dict, panel: str = SIMPLE_PANEL) -> dict:
    """Keep the original order, including incomplete timings on failures. No source metadata."""
    rows = [r for r in raw.get("rows", []) if r.get("id") == panel]
    if len(rows) != 1:
        return {"render_panel_count": len(rows)}
    row = rows[0]
    counts = ("hot_n", "confirmed_hot_edits", "distinct_hot_edits", "paired_previews")
    return {
        "render_counts": {k: row[k] for k in counts if type(row.get(k)) is int},
        "render_samples": [
            bench_render.numeric_hot_sample(s) if isinstance(s, dict) else {}
            for s in row.get("hot_samples") or []
        ],
    }


def hot_budget(
    raw: dict, repeat: int, panel: str = SIMPLE_PANEL, limit_ms: int = HOT_P95_LIMIT_MS
) -> dict:
    """Necessary HTTP budget for one fixed fixture. This excludes WebView paint."""
    rows = [r for r in raw.get("rows", []) if r.get("id") == panel]
    if len(rows) != 1 or repeat < 60:
        raise CiError("invalid_render_corpus", f"需要唯一的 {panel} 样图和至少 60 次热渲染")
    row = rows[0]
    samples = row.get("hot_samples") or []
    distinct = row.get("distinct_hot_edits")
    if (
        row.get("patch") != "axes_0.title.fontsize"
        or row.get("hot_n") != repeat
        or row.get("confirmed_hot_edits") != repeat
        or row.get("paired_previews") != repeat
        or type(distinct) is not int
        or not 60 <= distinct <= repeat
        or row.get("export_ok") is not True
        or not row.get("svg_bytes", 0) > 0
        or not isinstance(samples, list)
        or len(samples) != repeat
        or not all(isinstance(s, dict) for s in samples)
    ):
        raise CiError("unverified_render", f"{panel} 样本数、热态字号、预览或导出未通过核对")
    wall = [sample.get("wall_ms") for sample in samples]
    if not all(type(t) in (int, float) and 0 < t < 120_000 for t in wall):
        raise CiError("missing_render_latency", "热渲染缺少有效的完整 HTTP 计时")
    return {
        "panel": panel,
        "limit_ms": limit_ms,
        "confirmed_hot_edits": row["confirmed_hot_edits"],
        "distinct_hot_edits": row["distinct_hot_edits"],
        "paired_previews": row["paired_previews"],
        "export_ok": row["export_ok"],
        **percentiles(wall),
        "wall_ms": wall,
    }


def baseline_path(root: Path) -> Path:
    return root / "baselines" / "perf" / "rolling.json"


def load_baseline(root: Path) -> dict | None:
    p = baseline_path(root)
    if not p.is_file():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def save_baseline(root: Path, payload: dict) -> Path:
    """原子写，并留一份上一代。

    留旧的那份不是洁癖：基线一旦被一次异常的测量污染，没有上一代就只能
    靠人回忆「上周大概是多少」。
    """
    dest = baseline_path(root)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_file():
        shutil.copy2(dest, dest.with_suffix(".previous.json"))
    tmp = dest.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, dest)
    return dest


def compare(current: dict[str, float], baseline: dict | None) -> tuple[bool, list[dict]]:
    """逐指标比较。返回 (有没有回归, 明细)。"""
    if not baseline or not baseline.get("metrics"):
        return True, []
    base = baseline["metrics"]
    findings: list[dict] = []
    regressed = False
    for key, now in sorted(current.items()):
        was = base.get(key)
        if not isinstance(was, (int, float)) or was <= 0:
            findings.append(
                {
                    "metric": key,
                    "now_ms": round(now, 1),
                    "baseline_ms": None,
                    "delta_pct": None,
                    "verdict": "new",
                }
            )
            continue
        delta = (now - was) / was * 100.0
        bad = delta > REGRESSION_PCT
        regressed = regressed or bad
        findings.append(
            {
                "metric": key,
                "now_ms": round(now, 1),
                "baseline_ms": round(was, 1),
                "delta_pct": round(delta, 1),
                "verdict": "regression" if bad else ("faster" if delta < -10 else "ok"),
            }
        )
    return (not regressed), findings


# ---------------------------------------------------------------- 主流程
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="性能回归门禁")
    ap.add_argument("--python", default=sys.executable)
    ap.add_argument("--figures", default=str(DEFAULT_FIGURES))
    ap.add_argument("--repeat", type=int, default=7, help="热渲染采样次数（含 warmup）")
    ap.add_argument(
        "--mode", default="main", choices=["main", "nightly", "release", "weekly", "pr"]
    )
    ap.add_argument(
        "--check-render-budget",
        action="store_true",
        help="校验固定双曲线图的编辑与 HTTP P95（最少 60 次）",
    )
    ap.add_argument(
        "--check-render-matrix", action="store_true", help="固定机追加六条曲线与四个子图的独立门禁"
    )
    ap.add_argument(
        "--check-cold-start",
        action="store_true",
        help="每轮新进程核验首张图。PR 做一次正确性检查，固定机按 --repeat 检查 P95",
    )
    ap.add_argument("--no-update", action="store_true", help="只比不写。release 模式下强制生效")
    ap.add_argument(
        "--gate", default=None, help="true/false 覆盖 LAB_PERF_GATE；不传时读环境变量，默认不阻断"
    )
    ap.add_argument(
        "--allow-contaminated",
        action="store_true",
        help="机器忙时仍然测量（数字仅供参考，不参与门禁）",
    )
    args = ap.parse_args(argv)
    hosted = args.mode == "pr"
    if args.check_cold_start and (
        not args.check_render_budget or args.repeat < cold_render.MIN_RUNS
    ):
        ap.error("冷启动检查需要 --check-render-budget 和至少 60 次热渲染")
    if args.check_render_matrix and (hosted or not args.check_render_budget):
        ap.error("扩展语料用于固定机，需要 --check-render-budget")
    if hosted and (not args.check_render_budget or args.repeat < 60):
        ap.error("PR 快检要求 --check-render-budget 和至少 60 次热渲染")

    root = ensure_layout()
    gate_raw = args.gate if args.gate is not None else os.environ.get("LAB_PERF_GATE", "false")
    gate = str(gate_raw).lower() == "true"

    clean, env_facts = check_environment()
    # PR 的一次性 hosted VM 检查热请求和首张图正确性，负载也记入报告。
    # 即使 VM 忙也执行绝对上限。固定机的可比性检查和滚动基线与之隔离。
    if not hosted and not clean and (args.check_render_budget or not args.allow_contaminated):
        msg = "；".join(env_facts["reasons"])
        print(f"::error::benchmark 环境被污染：{msg}", file=sys.stderr)
        summary(
            f"\n> **benchmark 环境被污染** — {msg}\n>\n"
            f"> 这台机器现在的数字没有参考价值。**不接受一份无意义的 benchmark**——"
            f"把「机器忙」当成「Tavotto 变慢了」会让人去优化一个不存在的回归。\n"
        )
        write_report(
            "benchmark.json",
            {
                "ok": False,
                "code": "environment_contaminated",
                "environment": env_facts,
                "metadata": run_metadata(args.mode),
            },
            root,
        )
        return 1

    tmp = Path(tempfile.mkdtemp(prefix="artifact-bench-", dir=str(root / "tmp")))
    evidence = {}
    try:
        raw = measure(
            args.python, Path(args.figures), args.repeat, tmp / "raw.json", args.check_render_budget
        )
        if args.check_render_budget:
            evidence = render_evidence(raw)
        metrics = extract_metrics(raw)
        budget = hot_budget(raw, args.repeat) if args.check_render_budget else None
        matrix = {}
        if args.check_render_matrix:
            extra = measure_matrix(args.python, args.repeat, tmp)
            evidence["matrix_evidence"] = {p: render_evidence(extra, p) for p in MATRIX_LIMITS_MS}
            matrix = {
                p: hot_budget(extra, args.repeat, p, limit) for p, limit in MATRIX_LIMITS_MS.items()
            }
        budgets = {SIMPLE_PANEL: budget, **matrix} if budget else {}
        hot_metrics = {f"{panel}::hot_wall_p95_ms": b["p95"] for panel, b in budgets.items()}
        required_metrics = dict(hot_metrics)
        cold = None
        if args.check_cold_start:
            runs = 1 if hosted else args.repeat
            evidence["cold_evidence"] = {}
            cold_render.measure(args.python, runs, tmp / "cold", evidence["cold_evidence"])
            cold = cold_render.budget(evidence["cold_evidence"], runs, smoke=hosted)
            if not hosted:
                required_metrics[cold_render.METRIC] = cold["p95"]
        metrics.update(required_metrics)
        if not metrics:
            raise CiError(
                "no_metrics", "bench_render 没产出任何可比指标（示例项目里没有可参数化面板？）"
            )
    except CiError as exc:
        print(f"::error::{exc.message}", file=sys.stderr)
        summary(f"\n> **benchmark 失败** `{exc.code}` — {exc.message}\n")
        write_report(
            "benchmark.json",
            {
                "ok": False,
                "code": exc.code,
                **evidence,
                "metadata": run_metadata(args.mode),
                "environment": env_facts,
            },
            root,
        )
        return 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    baseline = None if hosted else load_baseline(root)
    ok, findings = compare(metrics, baseline)
    # 托管机（PR 快检）上的毫秒数只记录、不判红：负载波动下 P95 实测 152–261 ms，离 300 ms
    # 只有一成余量，会偶发假红。正确性核对（样本数、字号、预览配对、导出）照样判红；
    # 固定实验机（main / nightly）照旧按预算判。
    budget_exceeded = any(b["p95"] > b["limit_ms"] for b in budgets.values())
    budget_failed = (
        (budget_exceeded and not hosted)
        or (cold is not None and not hosted and cold["p95"] > cold["limit_ms"])
        or any(f["metric"] in required_metrics and f["verdict"] == "regression" for f in findings)
    )
    ok = ok and not budget_failed

    # 候选版永不写基线。写了的话「和基线比」就变成「和自己比」，
    # 这条门禁从此再也不会红。
    may_update = (args.mode == "main") and not args.no_update and clean and ok
    updated = False
    if may_update:
        save_baseline(
            root,
            {
                "metrics": metrics,
                "render_budget": budget,
                "cold_budget": cold,
                "matrix_budgets": matrix,
                "metadata": run_metadata(args.mode),
                "environment": env_facts,
                "regression_pct_threshold": REGRESSION_PCT,
            },
        )
        updated = True

    payload = {
        "ok": ok,
        "gate_enforced": gate,
        "render_budget_enforced": args.check_render_budget and not hosted,
        "render_budget_exceeded": budget_exceeded,
        "render_budget": budget,
        "matrix_budgets": matrix,
        "cold_budget": cold,
        "baseline_cold_budget": (baseline or {}).get("cold_budget"),
        "baseline_matrix_budgets": (baseline or {}).get("matrix_budgets", {}),
        "baseline_render_budget": (baseline or {}).get("render_budget"),
        "baseline_metadata": (baseline or {}).get("metadata"),
        **evidence,
        "mode": args.mode,
        "environment": env_facts,
        "environment_clean": clean,
        "baseline_sha": (baseline or {}).get("metadata", {}).get("sha", ""),
        "baseline_timestamp": (baseline or {}).get("metadata", {}).get("timestamp", ""),
        "baseline_updated": updated,
        "metrics": metrics,
        "findings": findings,
        "metadata": run_metadata(args.mode),
    }
    write_report("benchmark.json", payload, root)

    for panel, checked in budgets.items():
        line = (
            f"{panel} 热编辑 HTTP（不含画布显示） · n={checked['n']} · "
            f"P50 {checked['p50']} ms · P95 {checked['p95']} ms · P99 {checked['p99']} ms · "
            f"P95 上限 {checked['limit_ms']} ms"
        )
        summary(f"\n### {line}\n")
        print(line)
        if hosted and checked["p95"] > checked["limit_ms"]:
            print(
                f"::warning::{panel} 托管机热编辑 P95 {checked['p95']} ms "
                f"超过 {checked['limit_ms']} ms（只记录）"
            )
        previous = (
            payload["baseline_render_budget"]
            if panel == SIMPLE_PANEL
            else payload["baseline_matrix_budgets"].get(panel)
        )
        if previous:
            summary(
                f"\n基线 `{payload['baseline_sha'][:12]}` · n={previous['n']} · "
                f"P50 {previous['p50']} ms · P95 {previous['p95']} ms · P99 {previous['p99']} ms\n"
            )
    if cold:
        line = (
            f"{cold['panel']} 新进程启动至首张正确 HTTP 响应（扣本次脚本执行，不含画布） · "
            f"n={cold['n']} · "
        )
        if hosted:
            line += f"单次 {cold['p50']:.1f} ms · 仅检查正确性"
        else:
            line += (
                f"P50 {cold['p50']:.1f} ms · P95 {cold['p95']:.1f} ms · "
                f"P99 {cold['p99']:.1f} ms · P95 上限 {cold['limit_ms']} ms"
            )
        summary(f"\n### {line}\n")
        print(line)
    if budget_failed:
        print(
            f"::error::渲染 P95 超过对应上限或相对基线退化超过 {REGRESSION_PCT}%",
            file=sys.stderr,
        )
        return 1

    if hosted:
        summary("\nPR 快检仅验证热编辑 HTTP 绝对预算和返回内容，跨版本对照由固定实验机执行。\n")
        return 0

    if baseline is None:
        summary(
            "\n### 性能基线\n\n> 尚无历史基线，本次只记录不比较。"
            "（基线在 main 模式跑绿后滚动建立）\n"
        )
        print("尚无历史基线，已记录本次结果" + ("并写入基线" if updated else ""))
        return 0

    rows = []
    for f in findings:
        mark = {"regression": "❌", "faster": "🚀", "ok": "✅", "new": "🆕"}[f["verdict"]]
        delta = "—" if f["delta_pct"] is None else f"{f['delta_pct']:+.1f}%"
        rows.append((f["metric"], mark, f"{f['now_ms']} ms（基线 {f['baseline_ms']} ms，{delta}）"))
    summary(
        f"\n### 性能对比 · 基线 `{payload['baseline_sha'][:8] or '?'}`"
        f"{'（本次已更新基线）' if updated else ''}\n\n" + summary_table(rows)
    )

    regressions = [f for f in findings if f["verdict"] == "regression"]
    for f in regressions:
        print(
            f"::warning::性能回归 {f['metric']}: {f['now_ms']} ms vs 基线 {f['baseline_ms']} ms "
            f"（{f['delta_pct']:+.1f}%）"
        )

    if regressions and not gate:
        # 报告但不阻断：初期先收集数据，`LAB_PERF_GATE=true` 之后再变硬门禁。
        summary(
            f"\n> 检测到 {len(regressions)} 项性能回归，但 `LAB_PERF_GATE` 未开启，本次不阻断。\n"
        )
        print(f"\n性能：{len(regressions)} 项回归（未开启门禁，不阻断）")
        return 0
    print(f"\n性能：{'通过' if ok else f'{len(regressions)} 项回归'}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
