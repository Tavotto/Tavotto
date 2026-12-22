#!/usr/bin/env python3
"""长时 soak：反复走真实用户路径，盯资源泄漏与状态污染。

**不是** `for 1000: GET /api/version`——那种循环唯一能证明的是 HTTP 服务器还活着。
真正会泄漏的是渲染路径：worker 子进程、常驻 figure、SVG 缓存、导出的临时文件。
所以每一轮都做用户真会做的那串动作：

    渲染 → 改参数再渲染 → 导出 → 换个面板 → 再来

启动/请求/孤儿判定全部**复用既有实现**（`scripts/smoke_app.py`），patch 靶子的
挑选复用 `scripts/bench_render.py`。刻意不另写一套 fake protocol：两份实现迟早
分叉，而分叉那天 soak 测的就已经不是产品的真实路径了。

泄漏判据分两类，严格程度不同：

* **孤儿进程 —— 硬失败**。跑完之后属于本次运行的 worker / workerd 一个都不该剩。
  归属靠**本次隔离数据目录出现在命令行里**判定，不是 `pgrep tavotto`：同一台机器上
  维护者自己开着的实例与本次运行毫无关系，误报一次，这条提示下次就被无视了。
* **FD / RSS 趋势 —— 看斜率，不看终值**。Python 的分配器有高水位，要求
  「结束 RSS == 初始 RSS」只会得到一条恒红的门禁。这里把 warmup 之后的样本
  做线性拟合，只在**持续单向增长**且幅度可观时才判定为泄漏。

用法：
    python scripts/ci/soak.py --iterations 100 --python .venv/bin/python
    python scripts/ci/soak.py --iterations 500 --json soak-metrics.json
"""

from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_HERE.parent))  # scripts/ ——复用既有冒烟与基线工具

import bench_render as BR  # noqa: E402

# 这两个模块是本仓库既有的真实用户路径实现。复用它们而不是重写，是为了让
# soak 跑的就是用户跑的那条路——CLAUDE.md 里「别再造第二个权威」的同一条纪律。
import smoke_app as SA  # noqa: E402
from _common import (  # noqa: E402
    CiError,
    ensure_layout,
    run_metadata,
    summary,
    summary_table,
    write_report,
)
from benchmark import SIMPLE_PANEL  # noqa: E402
from render_reliability import percentiles  # noqa: E402

REPO = _HERE.parents[1]
DEFAULT_FIGURES = REPO / "examples" / "figures"
RENDER_TIMEOUT = 600
DRIFT_LIMIT_PCT = 10


# ---------------------------------------------------------------- 资源采样
def _proc_children(pid: int) -> list[int]:
    """进程树（含自身）。只在 Linux 上完整；别的平台返回 [pid]。"""
    out = [pid]
    task = Path(f"/proc/{pid}/task")
    if not task.is_dir():
        return out
    frontier = [pid]
    seen = {pid}
    while frontier:
        cur = frontier.pop()
        for t in Path(f"/proc/{cur}/task").glob("*/children"):
            try:
                kids = [int(x) for x in t.read_text().split()]
            except (OSError, ValueError):
                continue
            for k in kids:
                if k not in seen:
                    seen.add(k)
                    out.append(k)
                    frontier.append(k)
    return out


def _rss_kib(pid: int) -> int:
    try:
        for line in Path(f"/proc/{pid}/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1])
    except (OSError, ValueError, IndexError):
        pass
    return 0


def _threads(pid: int) -> int:
    try:
        for line in Path(f"/proc/{pid}/status").read_text().splitlines():
            if line.startswith("Threads:"):
                return int(line.split()[1])
    except (OSError, ValueError, IndexError):
        pass
    return 0


def _fd_count(pid: int) -> int:
    try:
        return len(list(Path(f"/proc/{pid}/fd").iterdir()))
    except OSError:
        return 0


def _birth(pid: int) -> str | None:
    """Linux stat field 22. A process name may itself contain spaces and parentheses."""
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[19]
    except (OSError, IndexError, UnicodeError):
        return None


def sample(pid: int, observed: set[tuple[int, str]] | None = None) -> dict:
    """整棵进程树的资源快照。

    只看父进程是不够的：Tavotto 的渲染跑在 worker 子进程里，泄漏最可能出现在
    「worker 起了没回收」而不是 Flask 父进程自己涨。
    """
    tree = _proc_children(pid)
    if observed is not None:
        for child in tree[1:]:
            if birth := _birth(child):
                observed.add((child, birth))
    return {
        "processes": len(tree),
        "rss_kib": sum(_rss_kib(p) for p in tree),
        "fds": sum(_fd_count(p) for p in tree),
        "threads": sum(_threads(p) for p in tree),
    }


def _supported() -> bool:
    """有没有 /proc。没有就只跑功能不判泄漏，并在报告里如实标注。"""
    return Path("/proc").is_dir()


# ---------------------------------------------------------------- 趋势判定
def _slope(xs: list[float], ys: list[float]) -> float:
    """最小二乘斜率。样本不足或全平时回 0。"""
    n = len(xs)
    if n < 3:
        return 0.0
    mx = sum(xs) / n
    my = sum(ys) / n
    den = sum((x - mx) ** 2 for x in xs)
    if den == 0:
        return 0.0
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / den


def analyse(samples: list[dict], warmup: int) -> dict:
    """从时间序列里判断有没有泄漏。

    **看斜率不看终值**：Python 的分配器有高水位，头几轮把科学栈 import 进来
    之后 RSS 必然比初始高一大截，那不是泄漏。真正的泄漏长成「每一轮都比上
    一轮高一点」的持续单向增长，所以丢掉 warmup 之后做线性拟合。
    """
    usable = samples[warmup:]
    if len(usable) < 3:
        return {
            "verdict": "inconclusive",
            "reason": f"warmup 之后只剩 {len(usable)} 个样本，不足以判趋势",
        }

    xs = [float(s["iteration"]) for s in usable]
    fd_slope = _slope(xs, [float(s["fds"]) for s in usable])
    rss_slope = _slope(xs, [float(s["rss_kib"]) for s in usable])
    span = xs[-1] - xs[0] or 1.0

    fd_growth = fd_slope * span  # 整段区间里 FD 净增多少
    rss_growth_mib = rss_slope * span / 1024

    findings: list[str] = []
    # 阈值刻意宽松：第一阶段的目标是抓住「明显泄漏」，不是抓抖动。
    # 每轮稳定多占 1 个 FD，100 轮就是 +100——那是真泄漏；+5 是噪声。
    if fd_growth > 40:
        findings.append(
            f"FD 在 {int(span)} 轮里净增约 {fd_growth:.0f} 个（斜率 {fd_slope:.3f}/轮）"
        )
    if rss_growth_mib > 300:
        findings.append(
            f"RSS 在 {int(span)} 轮里净增约 {rss_growth_mib:.0f} MiB（斜率 {rss_slope / 1024:.2f} MiB/轮）"
        )

    proc_counts = [s["processes"] for s in usable]
    if proc_counts and max(proc_counts) - min(proc_counts) > 8:
        findings.append(f"进程数波动 {min(proc_counts)}→{max(proc_counts)}，可能有 worker 没回收")

    return {
        "verdict": "leak" if findings else "ok",
        "findings": findings,
        "fd_slope_per_iter": round(fd_slope, 4),
        "rss_slope_kib_per_iter": round(rss_slope, 2),
        "fd_growth_over_span": round(fd_growth, 1),
        "rss_growth_mib_over_span": round(rss_growth_mib, 1),
        "warmup_skipped": warmup,
        "samples_used": len(usable),
    }


def stability(samples: list[dict], warmup: int, panels: int) -> dict:
    """按同一面板比较首尾两窗的 HTTP 渲染 P95 与操作完成后的进程树 RSS 中位数。"""
    missing = {"verdict": "inconclusive", "reason": "需要完整的逐轮测量，每张图首尾各至少 60 次"}
    if panels < 1 or warmup < 0 or not samples:
        return missing
    values = ("render_ms", "rss_kib", "threads", "processes", "fds")
    groups: list[list[dict]] = [[] for _ in range(panels)]
    for i, row in enumerate(samples):
        if row.get("iteration") != i or row.get("panel") != i % panels:
            return missing
        if any(
            type(row.get(k)) not in (int, float) or not math.isfinite(row[k]) or row[k] <= 0
            for k in values
        ):
            return missing
        if i >= warmup:
            groups[i % panels].append(row)
    # 每张图各取约 1/3，凑足 10 次的整倍数，使两档字号和每五次的导出频率相同。
    n = min(map(len, groups)) // 30 * 10
    if n < 60:
        return missing
    comparisons = []
    findings = []
    for panel, rows in enumerate(groups):
        first, last = rows[:n], rows[-n:]
        before, after = (percentiles([s["render_ms"] for s in side]) for side in (first, last))
        start_rss, end_rss = (
            statistics.median(s["rss_kib"] for s in side) for side in (first, last)
        )
        result = {
            "panel": panel,
            "first_ms": before,
            "last_ms": after,
            "first_rss_kib": start_rss,
            "last_rss_kib": end_rss,
        }
        for label, start, end in (
            ("p95", before["p95"], after["p95"]),
            ("rss", start_rss, end_rss),
        ):
            change = (end - start) * 100 / start
            result[f"{label}_growth_pct"] = round(change, 4)
            if end * 100 > start * (100 + DRIFT_LIMIT_PCT):
                findings.append(f"面板 {panel} {label} 增长 {change:.2f}%")
        comparisons.append(result)
    return {
        "verdict": "regression" if findings else "ok",
        "limit_pct": DRIFT_LIMIT_PCT,
        "panels": comparisons,
        "findings": findings,
    }


# ---------------------------------------------------------------- 主流程
def run_soak(
    launch: list[str],
    figures: Path,
    workdir: Path,
    iterations: int,
    sample_every: int,
    warmup: int,
    *,
    check_stability: bool = False,
) -> dict:
    port = SA._free_port()
    base = f"http://127.0.0.1:{port}"
    data_dir = workdir / "data"
    config_dir = workdir / "config"
    for d in (data_dir, config_dir):
        d.mkdir(parents=True, exist_ok=True)

    env = {
        **os.environ,
        "TAVOTTO_DATA_DIR": str(data_dir),
        "TAVOTTO_CONFIG_DIR": str(config_dir),
        "HOME": str(workdir / "home"),
        "USERPROFILE": str(workdir / "home"),
        "APPDATA": str(workdir / "AppData" / "Roaming"),
        "LOCALAPPDATA": str(workdir / "AppData" / "Local"),
        "TAVOTTO_NO_UPDATE_CHECK": "1",
        "TAVOTTO_NO_TELEMETRY": "1",
        "TAVOTTO_ALLOW_SHUTDOWN": "1",
    }
    env.pop("TAVOTTO_INSECURE_NO_AUTH", None)
    for key in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA"):
        Path(env[key]).mkdir(parents=True, exist_ok=True)

    builtin = figures.resolve() == DEFAULT_FIGURES.resolve()
    if builtin:
        # Keep the many soak exports and project records out of later benchmarks.
        figures = shutil.copytree(
            figures,
            workdir / "figures",
            ignore=shutil.ignore_patterns("tavottofile", "__pycache__"),
        )
    cmd = [*launch, "--port", str(port), "--no-browser", "--figures", str(figures)]
    print(f"$ {' '.join(cmd)}", flush=True)
    _child_log = (workdir / "server-stdout.log").open("w", encoding="utf-8")
    # **绝不用 PIPE**：这四个脚本一次都不读子进程的 stdout（诊断走
    # 数据目录里的 app.log）。开了不读的管道，64 KiB 缓冲写满之后
    # 应用**下一次写日志就永久阻塞**——而它握着 logging 的全局 handler
    # 锁，于是每个请求线程都堵在 acquire 上，整个 HTTP 服务停摆。
    # 2026-08-22 实测：soak 两次独立运行都确定性地死在第 160 轮
    # （日志量正好填满缓冲），py-spy 的栈是 emit→pipe_write +
    # 八个线程 acquire。改成落文件：既没有这个失败模式，又比 DEVNULL
    # 多留一份启动期 traceback（那些进不了 app.log）。
    proc = subprocess.Popen(cmd, env=env, stdout=_child_log, stderr=subprocess.STDOUT)

    samples: list[dict] = []
    errors: list[dict] = []
    observed: set[tuple[int, str]] = set()
    ops = 0
    verified = 0
    exported = 0
    started = time.monotonic()
    try:
        SA._wait_ready(base, proc, SA.BOOT_TIMEOUT_S)
        # ADR 0008，同 visual_regression。soak 一轮里会连起多个实例，
        # 而 `_AUTH` 是模块级的——helper 每次先清空正是为了这个。
        SA.adopt_session_credentials(data_dir, port)
        panels = SA._get(f"{base}/api/panels")["panels"]
        scripted = [p for p in panels if p.get("script")]
        if not scripted:
            raise CiError(
                "no_scripted_panel", "示例项目里没有可参数化面板，soak 无从施力（注册表为空？）"
            )

        if builtin and sorted(p["id"] for p in scripted) != sorted(
            f.name for f in DEFAULT_FIGURES.glob("*.pdf")
        ):
            raise CiError("incomplete_corpus", "项目面板与样例 PDF 不一致")
        targets = []
        for panel in scripted:
            first = SA._post(
                f"{base}/api/engine/render",
                {"id": panel["id"], "patches": [], "inline_svg": True},
                timeout=RENDER_TIMEOUT,
            )
            patch = BR._pick_patch(first.get("manifest") or {})
            if not patch:
                raise CiError("no_numeric_edit", "有面板没有可验证的数值编辑")
            if builtin and (patch["prop"] != "fontsize" or patch["gid"] != "axes_0.title"):
                raise CiError("wrong_edit", "固定样图必须实际编辑标题字号")
            try:
                svg = ET.fromstring(first.get("svg") or "")
            except ET.ParseError as exc:
                raise CiError("invalid_preview", "首绘没有有效的 SVG") from exc
            paths = BR.curve_paths(svg) if panel["id"] == SIMPLE_PANEL else None
            if paths == () or svg.tag != "{http://www.w3.org/2000/svg}svg":
                raise CiError("invalid_preview", "首绘缺少预期的图形")
            targets.append((patch, paths))
            ops += 1

        for i in range(iterations):
            visit, index = divmod(i, len(scripted))
            target = scripted[index]
            patch, paths = targets[index]
            # 偶数张图也要逐张交替，按全局轮次会把同一数值写回原处。
            edits = BR._variant(patch, visit)
            render_ms = None
            segments = {}
            export_ms = None
            t0 = time.monotonic()
            try:
                # 1) 改参数渲染——这是用户拖滑块时真正发生的事
                res = SA._post(
                    f"{base}/api/engine/render",
                    {"id": target["id"], "patches": edits, "inline_svg": True},
                    timeout=RENDER_TIMEOUT,
                )
                elapsed = (time.monotonic() - t0) * 1000
                segments = BR.numeric_hot_sample(res.get("timings") or {})
                svg = ET.fromstring(res.get("svg") or "")
                if (
                    not BR.confirmed_edit(res, edits)
                    or svg.tag != "{http://www.w3.org/2000/svg}svg"
                    or (patch["prop"] == "fontsize" and not BR.matching_glyphs(svg, edits[0]))
                    or (paths is not None and BR.curve_paths(svg) != paths)
                ):
                    raise CiError("unconfirmed_edit", f"第 {i} 轮的编辑与图形不符")
                render_ms = round(elapsed, 3)
                verified += 1
                ops += 1

                # 2) 每 5 轮导出一次同一份编辑，走全质量出图和 PDF 合成，
                #    是最容易留下临时文件与句柄的一条路径。
                if i % 5 == 0:
                    spec = {
                        "page_w_mm": 80,
                        "page_h_mm": 40,
                        "formats": ["pdf"],
                        "stem": f"soak-{i}",
                        "objects": [
                            {
                                "type": "panel",
                                "id": target["id"],
                                "x_mm": 5,
                                "y_mm": 5,
                                "w_mm": 60,
                                "h_mm": 30,
                                "overrides": edits,
                            }
                        ],
                    }
                    exporting = time.monotonic()
                    out = SA._post(f"{base}/api/export", spec, timeout=RENDER_TIMEOUT)
                    export_ms = round((time.monotonic() - exporting) * 1000, 3)
                    pdf = Path(out["export_dir"]) / out["files"][0]["name"]
                    with pdf.open("rb") as stream:
                        if stream.read(5) != b"%PDF-" or pdf.stat().st_size < 500:
                            raise CiError("invalid_export", f"第 {i} 轮没有完整的 PDF")
                        stream.seek(-128, os.SEEK_END)
                        if not stream.read().rstrip().endswith(b"%%EOF"):
                            raise CiError("invalid_export", f"第 {i} 轮的 PDF 被截断")
                    exported += 1
                    ops += 1
            except Exception as exc:  # noqa: BLE001 - 逐轮记录不中断
                errors.append({"iteration": i, "error": str(exc)[:300]})
                if len(errors) > max(5, iterations // 10):
                    raise CiError(
                        "too_many_errors", f"soak 第 {i} 轮：错误累计 {len(errors)} 次，提前中止"
                    ) from exc

            if i % sample_every == 0 or i == iterations - 1:
                snap = sample(proc.pid, observed)
                snap.update(
                    {
                        "iteration": i,
                        "panel": index,
                        "segments": segments,
                        "render_ms": render_ms,
                        "export_ms": export_ms,
                        "latency_s": round(time.monotonic() - t0, 3),
                        "elapsed_s": round(time.monotonic() - started, 1),
                    }
                )
                samples.append(snap)
                if i % (sample_every * 10) == 0:
                    print(
                        f"  [{i:4d}/{iterations}] rss={snap['rss_kib'] // 1024}MiB "
                        f"fd={snap['fds']} proc={snap['processes']} "
                        f"{snap['latency_s']:.2f}s",
                        flush=True,
                    )

        # 干净退出：验的是关得掉，不是杀得死
        try:
            SA._post(f"{base}/api/shutdown", {}, timeout=60)
        except Exception:  # noqa: BLE001
            pass
        try:
            if proc.wait(timeout=120) != 0:
                errors.append({"iteration": -1, "error": "应用退出码异常"})
        except subprocess.TimeoutExpired:
            proc.kill()
            errors.append({"iteration": -1, "error": "应用没有在 120s 内干净退出，已强杀"})
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=30)
        _child_log.close()

    # 孤儿判定放在进程真的收掉之后
    time.sleep(2)
    orphans = SA._leftover_workers(data_dir)
    survivors = [p for p, birth in observed if _birth(p) == birth]
    drift = stability(samples, warmup, len(scripted))
    if not _supported() or not observed:
        drift = {"verdict": "inconclusive", "reason": "没有采到可追踪的渲染子进程"}

    analysis = (
        analyse(samples, warmup)
        if _supported()
        else {
            "verdict": "unsupported",
            "reason": "本平台没有 /proc，只跑了功能不判资源趋势",
        }
    )
    return {
        "ok": not orphans
        and not survivors
        and not errors
        and verified == iterations
        and exported == (iterations + 4) // 5
        and (not check_stability or (drift["verdict"] == "ok" and verified >= 1000))
        and analysis["verdict"] in ("ok", "unsupported", "inconclusive"),
        "stability_enforced": check_stability,
        "stability": drift,
        "verified_edits": verified,
        "checked_exports": exported,
        "fixtures": [p["id"] for p in scripted] if builtin else None,
        "observed_children": len(observed),
        "surviving_children": survivors,
        "iterations": iterations,
        "operations": ops,
        "errors": errors,
        "orphans": orphans,
        "samples": samples,
        "analysis": analysis,
        "elapsed_s": round(time.monotonic() - started, 1),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Tavotto soak / 泄漏检测")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--python", default=sys.executable, help="用 `-m tavotto` 启动")
    g.add_argument("--exe", default=None, help="打包产物")
    ap.add_argument("--figures", default=str(DEFAULT_FIGURES))
    ap.add_argument("--iterations", type=int, default=100)
    ap.add_argument("--sample-every", type=int, default=1)
    ap.add_argument(
        "--check-stability",
        action="store_true",
        help="严格校验逐轮进程树 RSS 和分图 HTTP P95，至少 1000 次实际编辑",
    )
    ap.add_argument(
        "--warmup",
        type=int,
        default=5,
        help="前 N 个样本不参与趋势判定（科学栈 import 的高水位不是泄漏）",
    )
    ap.add_argument("--json", default=None, help="把 metrics 写到这个文件")
    ap.add_argument("--keep", action="store_true")
    args = ap.parse_args(argv)
    if args.sample_every < 1 or args.iterations < 1 or args.warmup < 0:
        ap.error("轮数与采样间隔必须为正，预热样本数不能为负")
    if args.check_stability and (args.iterations < 1000 or args.sample_every != 1):
        ap.error("严格检查需要至少 1000 轮、逐轮采样")

    root = ensure_layout()
    workdir = Path(tempfile.mkdtemp(prefix="artifact-soak-", dir=str(root / "tmp")))
    launch = [args.exe] if args.exe else [args.python, "-m", "tavotto"]

    try:
        result = run_soak(
            launch,
            Path(args.figures),
            workdir,
            args.iterations,
            args.sample_every,
            args.warmup,
            check_stability=args.check_stability,
        )
    except CiError as exc:
        print(f"::error::{exc.message}", file=sys.stderr)
        summary(f"\n> **soak 失败** `{exc.code}` — {exc.message}\n")
        return 1
    finally:
        if not args.keep:
            shutil.rmtree(workdir, ignore_errors=True)

    result["metadata"] = run_metadata()
    write_report("soak.json", result, root)
    if args.json:
        Path(args.json).write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    a = result["analysis"]
    drift = result["stability"]
    trend_status = {"ok": "✅", "leak": "❌"}.get(a["verdict"], "未判定")
    rows = [
        (
            "操作数",
            "✅" if not result["errors"] else "❌",
            f"{result['operations']} 次 / {result['iterations']} 轮，错误 {len(result['errors'])}",
        ),
        (
            "孤儿进程",
            "❌"
            if result["orphans"] or result["surviving_children"]
            else ("✅" if result["observed_children"] else "未判定"),
            f"命令行残留 {len(result['orphans'])}，进程树残留 {len(result['surviving_children'])}",
        ),
        (
            "FD 趋势",
            trend_status,
            f"{a.get('fd_growth_over_span', '—')} 个 / 全程"
            if "fd_growth_over_span" in a
            else a.get("reason", ""),
        ),
        (
            "RSS 趋势",
            trend_status,
            f"{a.get('rss_growth_mib_over_span', '—')} MiB / 全程"
            if "rss_growth_mib_over_span" in a
            else "",
        ),
    ]
    for p in drift.get("panels", []):
        rows.append(
            (
                f"面板 {p['panel']} 首尾变化",
                "强制" if args.check_stability else "观测",
                f"渲染 P95 {p['p95_growth_pct']:+.2f}%，RSS {p['rss_growth_pct']:+.2f}%",
            )
        )
    if drift["verdict"] != "ok":
        reasons = drift.get("findings") or [drift["reason"]]
        level = "error" if args.check_stability else "notice"
        for reason in reasons:
            print(f"::{level}::soak — {reason}")
    summary(
        f"\n### Soak · {result['iterations']} 轮 / {result['elapsed_s']}s\n\n" + summary_table(rows)
    )
    for line in a.get("findings", []):
        print(f"::warning::泄漏疑似 — {line}")
    for e in result["errors"][:10]:
        print(f"::error::soak 第 {e['iteration']} 轮：{e['error']}", file=sys.stderr)

    print(
        f"\nsoak: {'通过' if result['ok'] else '失败'} "
        f"（{result['operations']} 次操作，{result['elapsed_s']}s）"
    )
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
