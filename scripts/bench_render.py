#!/usr/bin/env python3
"""渲染性能基线：把一个真实图库整个跑一遍，逐脚本量冷启动 / 热 override / 导出。

**先测量，后优化**——这个脚本的产物是 `docs/perf-baseline.md`，任何「优化」都
必须先在这里看到数据。它刻意走**真实的 HTTP 端点**（`/api/engine/render`、
`/api/export`）而不是直接 import 引擎：用户等的是那条链路的总时间，绕过 Flask
量出来的数字好看但没用。

每个可参数化面板测三件事：

* **冷启动**：第一次 `/api/engine/render`（会触发 build，跑用户脚本）。
  响应里带 `script_build_ms` 的那次才是真冷启动——一脚本多产物时，第二个 stem
  的「第一次」其实已经是热的，表里如实标成 warm。
* **热 override**：连发 N 次，每次改同一个元素的 `fontsize`（模拟用户拖滑块，
  值每次都不同，绝不让 worker 走「什么都没变」的捷径），取**中位数**。
  取中位不取均值：偶发的一次 GC / 磁盘抖动会把均值拉走，而我们要的是
  「常态下有多快」。
* **导出**：带 override 的单面板 `/api/export`（走 worker 的全质量出图 +
  RenderCore 合成）。

两条控制面各跑一遍（Python 池 `TAVOTTO_WORKERD=0` / Rust supervisor），
数据目录每次都是全新的临时目录——引擎缓存留在上一轮里的话，「冷启动」量到的
就是别人的热态。

用法：
    python scripts/bench_render.py --python .venv/bin/python
    python scripts/bench_render.py --python .venv/bin/python \\
        --figures ~/papers/figures --repeat 9 --out docs/perf-baseline.md
    python scripts/bench_render.py --python .venv/bin/python --plane python
"""

from __future__ import annotations

import argparse
import json
import math
import os
import platform
import re
import shutil
import socket
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from contextlib import contextmanager
from pathlib import Path
from typing import NamedTuple

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

REPO = Path(__file__).resolve().parent.parent
DEFAULT_FIGURES = REPO / "examples" / "figures"
BOOT_TIMEOUT_S = 120
RENDER_TIMEOUT_S = 900  # 冷启动可以是分钟级（heavy 脚本）

#: 表里逐列展示的计时键（顺序即列序）。`svg_ms` 不在其中——SVG 序列化与 draw
#: 在 matplotlib 里分不开，合并在 `canvas_draw_ms` 里，见 ADR 0003 §9。
TIMING_KEYS = [
    "worker_get_ms",
    "queue_wait_ms",
    "build_total_ms",
    "script_build_ms",
    "patch_apply_ms",
    "canvas_draw_ms",
    "manifest_ms",
    "manifest_prepare_ms",
    "manifest_layout_ms",
    "manifest_measure_ms",
    "manifest_final_geometry_ms",
    "total_ms",
]


def numeric_hot_sample(sample: dict) -> dict[str, float]:
    """仅保留计时白名单；用户字符串及非有限值绝不进入 Agent 的热态样本。"""
    out = {}
    for key in [*TIMING_KEYS, "wall_ms"]:
        value = sample.get(key)
        if (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and math.isfinite(value)
            and 0 <= value < 120_000
        ):
            out[key] = float(value)
    return out


class BenchError(RuntimeError):
    pass


# ------------------------------- HTTP 小工具 --------------------------------
def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _get(url: str, timeout: float = 30) -> dict:
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _req(url: str, payload: dict, method: str, timeout: float) -> dict:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method=method,
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _post(url: str, payload: dict, timeout: float = 60) -> dict:
    return _req(url, payload, "POST", timeout)


def _text(url: str, timeout: float = 60) -> str:
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


#: 预览 SVG 里逐个数的 primitive。`<path>` 是 vector primitive 的主体
#: （`pcolormesh` 在 SVG 后端上是**一个 quad 一个 path**，issue #181 的机制
#: 就在这一条上）；`<image>` 是已经栅格化的那部分（imshow、色条渐变，以及
#: 将来 hybrid preview 自己产出的那些）。
_SVG_NEEDLES = {"svg_path_count": b"<path", "svg_image_count": b"<image"}


def _svg_stats(url: str, timeout: float = 300) -> dict:
    """预览 SVG 的体积与 primitive 计数。**流式数**，绝不整份读进内存。

    #181 那张图的 SVG 是一百多 MB：`r.read()` 一次、`.decode()` 一次、
    `.encode()` 再一次，光量一个大小就能让基准脚本自己吃掉半个 G——而这个
    脚本要量的恰恰是「这份 payload 有多大」。分块数还有个好处：needle 跨块
    时靠重叠补回来，不必把上下文留在内存里。

    **重叠区里数得完整的那些要减掉**：上一块已经数过它们了。跨界的那一个不用
    减（上一块看到的是半截，没数上）。少了这一句，每有一个 `<path` 恰好整个
    落在 5 字节重叠区里就多报一个——#181 那份 126 MB 的产物因此被报成
    662 773，真值是 **662 772**（= 3 × 470² + 72，那 72 个正是 hybrid 之后
    剩下的全部矢量 path）。判据与 `tests/support/preview_hybrid_probe.py`
    的 `_svg_file_stats` 同一条，那边有对拍用例。
    """
    stats = {"svg_bytes": 0, **dict.fromkeys(_SVG_NEEDLES, 0)}
    overlap = b""
    keep = max(len(n) for n in _SVG_NEEDLES.values()) - 1
    with urllib.request.urlopen(url, timeout=timeout) as r:
        while chunk := r.read(1 << 20):
            stats["svg_bytes"] += len(chunk)
            window = overlap + chunk
            for key, needle in _SVG_NEEDLES.items():
                stats[key] += window.count(needle) - overlap.count(needle)
            overlap = window[-keep:] if keep else b""
    return stats


def _patch(url: str, payload: dict, timeout: float = 30) -> dict:
    return _req(url, payload, "PATCH", timeout)


def _wait_ready(
    base: str, proc: subprocess.Popen, timeout: float, *, interval: float = 0.5
) -> dict:
    deadline = time.time() + timeout
    last: Exception | None = None
    while time.time() < deadline:
        if proc.poll() is not None:
            raise BenchError(f"进程在就绪前退出，returncode={proc.returncode}")
        try:
            return _get(f"{base}/api/version", timeout=5)
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            last = exc
            time.sleep(interval)
    raise BenchError(f"{timeout:.0f}s 内 /api/version 仍不可访问: {last}")


# ------------------------------- 测量 ---------------------------------------
def _pick_patch(manifest: dict) -> dict | None:
    """从 manifest 里挑一个「改了真会重画」的属性作为热 override 的靶子。

    优先 `fontsize`（每个图都有文字，值域连续，改一点点就必然触发一次完整
    重绘，正是用户拖滑块时发生的事）；退而求其次是线宽。一个都挑不到就回
    None，那时热测走空 patch 列表——仍然经过 apply / draw / manifest 全程，
    只是少了一次真正的属性写入。
    """
    for prop in ("fontsize", "linewidth", "lw"):
        for el in manifest.get("elements", []):
            for field in el.get("editable", []):
                if field.get("prop") == prop and field.get("type") == "number":
                    try:
                        base = float(field.get("value"))
                    except (TypeError, ValueError):
                        continue
                    return {"gid": el["gid"], "prop": prop, "value": base}
    return None


def _variant(patch: dict | None, i: int, *, sweep: bool = False) -> list:
    """第 i 次热渲染要发的全量 patch 列表（值每次都不同）。"""
    if patch is None:
        return []
    # 原基线和耐久测量仍在 ±0.5pt 之间来回。内联预览逐对改变幅度，
    # 在同一区间覆盖 100 个值，防止隔一版的旧图碰巧与请求的字号相同。
    delta = (50 - i // 2 % 50) / 100 if sweep and patch["prop"] == "fontsize" else 0.5
    return [{**patch, "value": round(patch["value"] + (delta if i % 2 else -delta), 2)}]


def confirmed_edit(response: dict, patches: list[dict]) -> bool:
    """Only count the requested numeric edit returned by the named element."""
    if len(patches) != 1:
        return False
    patch = patches[0]
    fields = [
        field
        for element in (response.get("manifest") or {}).get("elements", [])
        if element.get("gid") == patch["gid"]
        for field in element.get("editable", [])
        if field.get("prop") == patch["prop"]
    ]
    return (
        len(fields) == 1
        and fields[0].get("type") == "number"
        and type(fields[0].get("value")) in (int, float)
        and fields[0]["value"] == patch["value"]
    )


def paired_preview(response: dict, patch: dict, paths: tuple[str, ...], panel: str = "") -> bool:
    """Check the actual path-font glyphs and all fixture curves in this reply."""
    svg = response.get("svg")
    if not paths or not isinstance(svg, str):
        return False
    try:
        root = ET.fromstring(svg)
    except ET.ParseError:
        return False
    return curve_paths(root, panel) == paths and matching_glyphs(root, patch)


def matching_glyphs(root: ET.Element, patch: dict) -> bool:
    """Check the edited text group's scale and every referenced glyph in this SVG."""
    if root.tag != "{http://www.w3.org/2000/svg}svg" or patch.get("prop") != "fontsize":
        return False
    titles = [g for g in root.findall(".//{*}g") if g.get("id") == patch.get("gid")]
    if len(titles) != 1:
        return False
    groups = titles[0].findall("{*}g")
    if len(groups) != 1 or groups[0].find("{*}use") is None:
        return False
    definitions = {p.get("id") for p in root.findall(".//{*}path[@id]")}
    for glyph in groups[0].findall("{*}use"):
        href = glyph.get("{http://www.w3.org/1999/xlink}href", glyph.get("href", ""))
        if not href.startswith("#") or href[1:] not in definitions:
            return False
    match = re.fullmatch(
        r"translate\([^)]+\)\s*scale\((\d*\.?\d+)\s+(-\d*\.?\d+)\)",
        groups[0].get("transform", ""),
    )
    if not match:
        return False
    x, y = map(float, match.groups())
    return x == -y and math.isclose(x * 100, patch["value"], rel_tol=1e-15)


class RenderCase(NamedTuple):
    script: Path
    curves_per_axis: tuple[int, ...]
    limit_ms: int


# The title edit must leave every series on its original axes. Ignore random clip IDs.
EDIT_MATRIX = {
    "decay_series.pdf": RenderCase(REPO / "tests/support/decay_series.py", (6,), 800),
    "multi_panel.pdf": RenderCase(
        REPO / "tests/fixtures/figurebench/multi_panel/figure.py", (1, 1, 1, 1), 1500
    ),
}


def curve_paths(root: ET.Element, panel: str = "") -> tuple[str, ...]:
    counts = EDIT_MATRIX[panel].curves_per_axis if panel in EDIT_MATRIX else (2,)
    groups = [g for g in root.iter() if re.fullmatch(r"axes_\d+\.lines_\d+", g.get("id", ""))]
    if len(groups) != sum(counts):
        return ()
    by_id = {g.get("id"): g for g in groups if g.tag == "{http://www.w3.org/2000/svg}g"}
    paths = []
    for axis, count in enumerate(counts):
        for index in range(count):
            gid = f"axes_{axis}.lines_{index}"
            group = by_id.get(gid)
            if group is None:
                return ()
            match = group.findall("{*}path")
            if len(match) != 1 or "L" not in match[0].get("d", ""):
                return ()
            paths.append(match[0].get("d"))
    return tuple(paths)


def _median(samples: list[dict], key: str) -> float | None:
    vals = [s[key] for s in samples if isinstance(s.get(key), (int, float))]
    return round(statistics.median(vals), 1) if vals else None


def bench_panel(
    base: str,
    panel: dict,
    repeat: int,
    export_stem: str,
    preview_dpi: int | None = None,
    inline_svg: bool = False,
) -> dict:
    """单个面板：冷启动 → 热 override×repeat（取中位）→ 导出。

    `preview_dpi` 用来量「预览降质换快显」这个旋钮值不值——它只改预览 SVG
    里嵌入位图的分辨率，导出与 manifest 一律不受影响。
    """
    pid = panel["id"]
    extra = {"preview_dpi": preview_dpi} if preview_dpi else {}
    if inline_svg:
        extra["inline_svg"] = True
    rec: dict = {"id": pid, "cost": panel.get("cost", ""), "preview_dpi": preview_dpi or "(默认)"}

    t0 = time.perf_counter()
    res = _post(
        f"{base}/api/engine/render", {"id": pid, "patches": [], **extra}, timeout=RENDER_TIMEOUT_S
    )
    cold = dict(res.get("timings") or {})
    cold["wall_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    # 只有真的跑了脚本才算冷启动（一脚本多产物时第二个 stem 是热的）
    rec["cold"] = cold
    rec["really_cold"] = "script_build_ms" in cold

    patch = _pick_patch(res.get("manifest") or {})
    rec["patch"] = f"{patch['gid']}.{patch['prop']}" if patch else "(空列表)"
    rev = res["rev"]  # --repeat 0 时下面的循环一次都不跑
    samples: list[dict] = []
    paths = ()
    if inline_svg and res.get("svg"):
        try:
            paths = curve_paths(ET.fromstring(res["svg"]), pid)
        except ET.ParseError as exc:
            raise BenchError("无效的首绘 SVG") from exc
    confirmed = paired = 0
    distinct = set()
    for i in range(repeat):
        patches = _variant(patch, i, sweep=inline_svg)
        t = time.perf_counter()
        r = _post(
            f"{base}/api/engine/render",
            {"id": pid, "patches": patches, **extra},
            timeout=RENDER_TIMEOUT_S,
        )
        s = dict(r.get("timings") or {})
        s["wall_ms"] = round((time.perf_counter() - t) * 1000, 1)
        samples.append(s)
        if "script_build_ms" not in s and confirmed_edit(r, patches):
            confirmed += 1
            distinct.add(patches[0]["value"])
            if inline_svg and paired_preview(r, patches[0], paths, pid):
                paired += 1
        rev = r["rev"]  # 取 SVG 要带上（服务端拿它做缓存穿透）
    rec["hot"] = {k: _median(samples, k) for k in [*TIMING_KEYS, "wall_ms"]}
    rec["hot_n"] = repeat
    rec["confirmed_hot_edits"] = confirmed
    if inline_svg:
        # The paired curve check is defined only for the two-line fixture.
        rec["paired_previews"] = paired if paths else None
        rec["distinct_hot_edits"] = len(distinct)
    # 过去只保存中位数，Agent 无法识别偶发 P95 卡顿，也无法证明样本足够。
    # 仅保留固定数字键，不包含用户脚本、路径、文字、异常细节。
    rec["hot_samples"] = [numeric_hot_sample(s) for s in samples]
    # 预览 SVG 的体积与 primitive 计数：前端每次渲染都要把它下载 + 解析 +
    # 塞进 DOM，属于「快显」的另一半（含 imshow 的面板里体积是 dpi 的直接
    # 函数，纯矢量图上是常数）。**path 数比体积更能说明问题**——体积随
    # colormap 与坐标精度浮动，而「一个 quad 一个 path」是 issue #181 的机制
    # 本身（docs/adr/0022）。
    svg = _svg_stats(f"{base}/api/engine/svg?id={urllib.parse.quote(pid)}&rev={rev}")
    rec.update(svg)
    rec["svg_kb"] = round(svg["svg_bytes"] / 1024, 1)

    spec = {
        "page_w_mm": 90,
        "page_h_mm": 70,
        "formats": ["pdf"],
        "stem": export_stem,
        "objects": [
            {
                "type": "panel",
                "id": pid,
                "x_mm": 5,
                "y_mm": 5,
                "w_mm": 80,
                "h_mm": 60,
                "overrides": _variant(patch, 0),
            }
        ],
    }
    t = time.perf_counter()
    out = _post(f"{base}/api/export", spec, timeout=RENDER_TIMEOUT_S)
    rec["export_wall_ms"] = round((time.perf_counter() - t) * 1000, 1)
    rec["export_ok"] = bool(out.get("files"))
    return rec


@contextmanager
def running_backend(
    launch: list[str],
    figures: Path,
    workdir: Path,
    plane: str,
    workerd: str | None,
    fresh_home: bool = False,
    *,
    poll_interval: float = 0.5,
):
    """One process per trial, including failure during the readiness check."""
    port = _free_port()
    base = f"http://127.0.0.1:{port}"
    data_dir = workdir / "data"
    config_dir = workdir / "config"
    export_dir = workdir / "exports"
    for d in (data_dir, config_dir, export_dir):
        d.mkdir(parents=True, exist_ok=True)

    env = {
        **os.environ,
        "TAVOTTO_DATA_DIR": str(data_dir),
        "TAVOTTO_CONFIG_DIR": str(config_dir),
        "TAVOTTO_NO_UPDATE_CHECK": "1",
        # 跑基准既不该联网，也不该往真实的分析后端灌一堆机器造出来的事件
        "TAVOTTO_NO_TELEMETRY": "1",
        "TAVOTTO_ALLOW_SHUTDOWN": "1",
        # 显式指定控制面：不指定的话开发机上有没有 cargo 产物会让两次运行
        # 悄悄跑在不同的实现上——那就不是对照了
        "TAVOTTO_WORKERD": workerd or "0",
        # 基线量的是渲染链路；会话认证（微秒级 guard）另有专属测试，
        # 开着只会让每条 HTTP 都要先办 cookie 手续
        "TAVOTTO_INSECURE_NO_AUTH": "1",
    }
    if fresh_home:
        home = workdir / "home"
        home.mkdir(parents=True, exist_ok=True)
        env["HOME"] = env["USERPROFILE"] = str(home)

    cmd = [*launch, "--port", str(port), "--no-browser", "--figures", str(figures)]
    print(f"\n=== 控制面 {plane} ===\n$ {' '.join(cmd)}", flush=True)
    # **绝不用 PIPE**：这四个脚本一次都不读子进程的 stdout（诊断走
    # 数据目录里的 app.log）。开了不读的管道，64 KiB 缓冲写满之后
    # 应用**下一次写日志就永久阻塞**——而它握着 logging 的全局 handler
    # 锁，于是每个请求线程都堵在 acquire 上，整个 HTTP 服务停摆。
    # 2026-08-22 实测：soak 两次独立运行都确定性地死在第 160 轮
    # （日志量正好填满缓冲），py-spy 的栈是 emit→pipe_write +
    # 八个线程 acquire。改成落文件：既没有这个失败模式，又比 DEVNULL
    # 多留一份启动期 traceback（那些进不了 app.log）。
    with (workdir / "server-stdout.log").open("w", encoding="utf-8") as log:
        started = time.perf_counter()
        proc = subprocess.Popen(cmd, env=env, stdout=log, stderr=subprocess.STDOUT)
    try:
        _wait_ready(base, proc, BOOT_TIMEOUT_S, interval=poll_interval)
        yield base, started, time.perf_counter()
    finally:
        if proc.poll() is None:
            try:
                _post(f"{base}/api/shutdown", {}, timeout=10)
                proc.wait(timeout=30)
            except (urllib.error.URLError, OSError, TimeoutError, subprocess.TimeoutExpired):
                pass
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


def run_plane(
    launch: list[str],
    figures: Path,
    workdir: Path,
    plane: str,
    workerd: str | None,
    repeat: int,
    fresh_home: bool = False,
    preview_dpi: int | None = None,
    inline_svg: bool = False,
) -> list[dict]:
    """起一次服务，测完整个图库，干净退出。`plane` 只用于命名与报告。

    **默认沿用真实的 HOME**（与 `smoke_app.py` 刻意不同）：matplotlib 的字体
    缓存放在用户目录里，重置 HOME 就等于每次冷启动都要重建一次字体缓存——
    实测在这台机器上是 **9 秒**，它会盖过所有别的数字，而真实用户一台机器
    只付一次。要量「新机器上的第一次」用 `--fresh-home`，那是另一个问题
    （首次体验），不该混进稳态基线里。
    """
    with running_backend(launch, figures, workdir, plane, workerd, fresh_home) as (base, _, _):
        export_dir = workdir / "exports"
        # 导出落到临时目录：默认是项目内的 tavottofile/export/，
        # 跑一次基线就往用户（或仓库的 examples/）图库里塞一堆成图
        _patch(f"{base}/api/project/settings", {"export_dir": str(export_dir)})

        panels = [p for p in _get(f"{base}/api/panels")["panels"] if p.get("script")]
        if not panels:
            raise BenchError(f"{figures} 里没有可参数化面板（注册表为空？）")
        rows = []
        for i, panel in enumerate(panels):
            print(f"  · {panel['id']} …", end="", flush=True)
            rec = bench_panel(base, panel, repeat, f"bench{i}", preview_dpi, inline_svg)
            rec["plane"] = plane
            rows.append(rec)
            print(
                f" 冷 {rec['cold']['wall_ms']:.0f}ms / "
                f"热中位 {rec['hot']['wall_ms']:.0f}ms / "
                f"导出 {rec['export_wall_ms']:.0f}ms",
                flush=True,
            )
        return rows


# ------------------------------- 报告 ---------------------------------------
def _cell(v) -> str:
    return "—" if v is None else (f"{v:.1f}" if isinstance(v, float) else str(v))


def markdown(rows: list[dict], meta: dict) -> str:
    out: list[str] = []
    out.append(f"机器：{meta['machine']}")
    out.append("")
    out.append(
        f"图库：`{meta['figures']}`　解释器：`{meta['python']}`　"
        f"热态样本：每面板 {meta['repeat']} 次取中位"
        + (f"　预览 dpi={meta['preview_dpi']}" if meta.get("preview_dpi") else "")
        + ("　**--fresh-home（含字体缓存重建，非稳态）**" if meta.get("fresh_home") else "")
    )
    out.append("")

    planes = []
    for r in rows:
        if r["plane"] not in planes:
            planes.append(r["plane"])

    for plane in planes:
        mine = [r for r in rows if r["plane"] == plane]
        out.append(f"### 控制面：{plane}")
        out.append("")
        out.append(
            "| 面板 | cost | 冷 wall | 冷 worker_get | 冷 build 往返 | "
            "冷 script_build | 热 wall(中位) | queue_wait | patch_apply | "
            "canvas_draw | manifest | worker total | SVG | path | image | 导出 wall |"
        )
        out.append("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
        for r in mine:
            cold, hot = r["cold"], r["hot"]
            out.append(
                f"| `{r['id']}` | {r['cost'] or '—'} | "
                f"{_cell(cold.get('wall_ms'))}{'' if r['really_cold'] else '（warm）'} | "
                f"{_cell(cold.get('worker_get_ms'))} | "
                f"{_cell(cold.get('build_total_ms'))} | "
                f"{_cell(cold.get('script_build_ms'))} | "
                f"{_cell(hot.get('wall_ms'))} | {_cell(hot.get('queue_wait_ms'))} | "
                f"{_cell(hot.get('patch_apply_ms'))} | {_cell(hot.get('canvas_draw_ms'))} | "
                f"{_cell(hot.get('manifest_ms'))} | {_cell(hot.get('total_ms'))} | "
                f"{_cell(r.get('svg_kb'))}KB | {_cell(r.get('svg_path_count'))} | "
                f"{_cell(r.get('svg_image_count'))} | {_cell(r['export_wall_ms'])} |"
            )
        out.append("")
    out.append(
        "单位全部是毫秒（SVG / path / image 三列除外）。`path` 与 `image` 是"
        "预览 SVG 里的 primitive 计数——**大图的成本主要由 path 数决定**，"
        "体积只是它的影子（issue #181 / ADR 0022）。`wall` 是客户端看到的整次 HTTP 往返；"
        "`worker_get` 是取（必要时 spawn）会话；`build 往返` 是父进程量到的"
        "整条 build 命令（含子解释器启动与 import matplotlib），"
        "`script_build` 是其中 worker 自己那一段——两者之差就是**进程与"
        "import 的开销**；`worker total` 是那次 render 的 worker 往返，"
        "其余各列由 worker 自报。"
    )
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument(
        "--python", default=sys.executable, help="跑 Tavotto 的解释器（默认当前解释器）"
    )
    ap.add_argument("--exe", default=None, help="打包产物（与 --python 二选一）")
    ap.add_argument("--figures", default=str(DEFAULT_FIGURES))
    ap.add_argument(
        "--inline-svg",
        action="store_true",
        help="与桌面相同，在每个渲染响应中带回 SVG，并核对双曲线样图",
    )
    ap.add_argument("--repeat", type=int, default=7, help="热 override 采样次数")
    ap.add_argument("--plane", choices=["both", "python", "workerd"], default="both")
    ap.add_argument(
        "--preview-dpi",
        type=int,
        default=None,
        help="每条 render 都带上这个预览 dpi（量降质换快显的旋钮）",
    )
    ap.add_argument(
        "--fresh-home",
        action="store_true",
        help="连 HOME 一起隔离：量的是「新机器上的第一次」（含 matplotlib 字体缓存重建），不是稳态",
    )
    ap.add_argument("--out", default=None, help="把 markdown 表写到这个文件")
    ap.add_argument("--json", default=None, help="原始测量结果（便于事后对比）")
    args = ap.parse_args(argv)

    launch = [args.exe] if args.exe else [args.python, "-m", "tavotto"]
    figures = Path(args.figures).resolve()
    if not figures.is_dir():
        print(f"图库目录不存在: {figures}", file=sys.stderr)
        return 2

    # workerd 二进制：release 优先（debug 版的 Rust 慢得没有参考价值）
    workerd = next(
        (
            str(p)
            for p in (
                REPO / "workerd" / "target" / "release" / "tavotto-workerd",
                REPO / "workerd" / "target" / "debug" / "tavotto-workerd",
            )
            if p.is_file()
        ),
        None,
    )

    planes: list[tuple[str, str | None]] = []
    if args.plane in ("both", "python"):
        planes.append(("Python 池（TAVOTTO_WORKERD=0）", None))
    if args.plane in ("both", "workerd"):
        if workerd:
            planes.append((f"workerd（{Path(workerd).parent.name}）", workerd))
        elif args.plane == "workerd":
            print("找不到 tavotto-workerd 二进制（先 cargo build --release）", file=sys.stderr)
            return 2
        else:
            print("! 没有 tavotto-workerd 二进制，跳过该控制面", file=sys.stderr)

    rows: list[dict] = []
    for label, exe in planes:
        workdir = Path(tempfile.mkdtemp(prefix="tavotto-bench-"))
        try:
            rows += run_plane(
                launch,
                figures,
                workdir,
                label,
                exe,
                args.repeat,
                args.fresh_home,
                args.preview_dpi,
                args.inline_svg,
            )
        finally:
            shutil.rmtree(workdir, ignore_errors=True)

    meta = {
        "machine": f"{platform.platform()} / {platform.processor() or platform.machine()}",
        "figures": str(figures),
        "python": launch[0],
        "repeat": args.repeat,
        "inline_svg": args.inline_svg,
        "fresh_home": args.fresh_home,
        "preview_dpi": args.preview_dpi,
    }
    table = markdown(rows, meta)
    print("\n" + table)
    if args.out:
        Path(args.out).write_text(table + "\n", encoding="utf-8")
        print(f"\n已写入 {args.out}")
    if args.json:
        Path(args.json).write_text(
            json.dumps({"meta": meta, "rows": rows}, ensure_ascii=False, indent=1), encoding="utf-8"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
