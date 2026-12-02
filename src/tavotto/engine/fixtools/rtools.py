"""修复 Agent 的 R 环境工具（ADR 0221 修订 §十二，第 13 期）：`read_r_environment`（observe）与 `run_r_selftest`（run）。

都经 `Rscript --vanilla` 跑**随应用发行的** `resources/native/r_environment_probe.R`：包名与目录以 argv 数据传入，
不拼进 R 代码；用户的 R 脚本一行都不执行，什么都不装、不删。只在 R 修复会话（`ctx.r_runtime` 非空）里出现
（`fixtools.available_in`）。

叶子模块：只依赖 `base` / `readscope`；`nativeggplot` / `nativeggplot_setup` 延后 import（与 `envchecks` 同理）。
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from ..agent_runner.wires import ToolResult
from .base import FixContext, FixTool, err, home_relative, obj, ok

PROBE_NAME = "r_environment_probe.R"
READ_TIMEOUT_SECONDS = 30
#: 逐个加载 ggplot2 全家桶 + 开一次 Cairo 设备；新机器第一次加载可能要几十秒
SELFTEST_TIMEOUT_SECONDS = 90
LIB_PATHS_MAX = 8
LOCKS_MAX = 20


def _probe_script() -> Path:
    from .. import nativeggplot

    return nativeggplot._RESOURCES / PROBE_NAME


def _default_runner(command: list[str], timeout: int) -> str | None:
    from .. import nativeggplot_setup

    return nativeggplot_setup._run(command, None, timeout)


def _required_packages() -> tuple[str, ...]:
    from .. import nativeggplot_setup

    return nativeggplot_setup.REQUIRED_PACKAGES


def _shown(ctx: FixContext, path: str) -> str:
    try:
        return home_relative(ctx, os.path.realpath(path))
    except (OSError, ValueError):
        return path


def _rscript(ctx: FixContext) -> str | ToolResult:
    """会话开始时定下的 Rscript；调用时再核一次（可能刚被卸载 / 移走）。"""
    from .. import nativeggplot, runcodes

    runtime = ctx.r_runtime or {}
    try:
        return nativeggplot.resolve_rscript(runtime.get("rscript"))
    except runcodes.RunError:
        return err(
            "interpreter_not_executable",
            "The selected Rscript cannot be started (missing, moved, or not an Rscript). "
            "Ask the user whether R is installed and where (ask_user).",
        )


def _probe(ctx: FixContext, mode: str, timeout: int) -> dict | ToolResult:
    rscript = _rscript(ctx)
    if isinstance(rscript, ToolResult):
        return rscript
    library = (ctx.r_runtime or {}).get("library")
    runner = ctx.r_runner or _default_runner
    with tempfile.TemporaryDirectory(prefix="tavotto-rprobe-") as scratch:
        command = [
            rscript,
            "--vanilla",
            str(_probe_script()),
            mode,
            ",".join(_required_packages()),
            scratch,
        ]
        if isinstance(library, str) and library:
            command.append(library)
        text = runner(command, timeout)
    if text is None:
        return err(
            "r_setup_timeout",
            f"R did not answer within {timeout} seconds. It may be busy or very slow to start; try once more.",
        )
    facts = _parse(text)
    if facts.get("done") != mode:
        return err(
            "r_probe_failed",
            "R started but could not finish describing itself (it may be damaged). "
            "Suggest reinstalling R from CRAN if this repeats.",
        )
    return facts


def _parse(text: str) -> dict:
    facts: dict = {"lib_paths": [], "locks": [], "packages": {}, "package_notes": {}}
    for line in text.splitlines():
        if not line.startswith("TAVOTTO_"):
            continue
        tag, _, rest = line.partition("\t")
        parts = rest.split("\t")
        if tag == "TAVOTTO_R_VERSION":
            facts["r_version"] = rest[:32]
        elif tag == "TAVOTTO_PKG_TYPE":
            facts["pkg_type"] = rest[:32]
        elif tag == "TAVOTTO_PLATFORM":
            facts["platform"] = rest[:64]
        elif tag == "TAVOTTO_LIB_PATH" and len(facts["lib_paths"]) < LIB_PATHS_MAX:
            facts["lib_paths"].append(rest)
        elif tag == "TAVOTTO_TARGET":
            facts["target"] = rest
        elif tag == "TAVOTTO_TARGET_EXISTS":
            facts["target_exists"] = rest
        elif tag == "TAVOTTO_TARGET_WRITABLE":
            facts["target_writable"] = rest == "yes"
        elif tag == "TAVOTTO_LOCK" and len(facts["locks"]) < LOCKS_MAX:
            facts["locks"].append(rest[:80])
        elif tag == "TAVOTTO_PACKAGE" and len(parts) >= 2:
            status, name = parts[0], parts[1]
            if name in _required_packages():
                facts["packages"][name] = status
                if len(parts) >= 3 and parts[2].strip():
                    facts["package_notes"][name] = parts[2][:300]
        elif tag == "TAVOTTO_CAIRO":
            facts["cairo"] = parts[0]
            if len(parts) >= 2 and parts[1].strip():
                facts["cairo_note"] = parts[1][:300]
        elif tag == "TAVOTTO_DONE":
            facts["done"] = rest
    return facts


def _locks_left_by_tavotto(target: str | None) -> bool:
    """Tavotto 自己杀过一次安装、且记下的就是这个库（`nativeggplot_setup` 的中断标记）。只读。"""
    if not target:
        return False
    from .. import nativeggplot_setup

    try:
        marker = json.loads(nativeggplot_setup._marker_path().read_text(encoding="utf-8"))
        marked = marker["library"]
        return (
            isinstance(marked, str)
            and bool(marked)
            and nativeggplot_setup._same_dir(marked, target)
        )
    except (OSError, ValueError, KeyError, TypeError):
        return False


def _common(ctx: FixContext, facts: dict) -> dict:
    target = facts.get("target")
    out: dict = {
        "rscript": _shown(ctx, str((ctx.r_runtime or {}).get("rscript") or "")),
        "r_version": facts.get("r_version"),
        "pkg_type": facts.get("pkg_type"),
        "platform": facts.get("platform"),
        "lib_paths": [_shown(ctx, p) for p in facts["lib_paths"]],
        "target_library": _shown(ctx, target) if target else None,
        "target_library_chosen_by_user": bool((ctx.r_runtime or {}).get("library")),
    }
    if target:
        out["target_exists"] = facts.get("target_exists") == "yes"
        out["target_writable"] = bool(facts.get("target_writable"))
    return out


# --------------------------------------------------------------------------- read_r_environment
def read_r_environment(ctx: FixContext, args: dict) -> ToolResult:
    facts = _probe(ctx, "read", READ_TIMEOUT_SECONDS)
    if isinstance(facts, ToolResult):
        return facts
    out = _common(ctx, facts)
    required = _required_packages()
    out["required_packages"] = list(required)
    out["missing_packages"] = [p for p in required if facts["packages"].get(p) != "OK"]
    if facts["locks"]:
        out["install_locks"] = facts["locks"]
        out["install_locks_left_by_tavotto"] = _locks_left_by_tavotto(facts.get("target"))
    out["cairo_pdf"] = "available" if facts.get("cairo") == "AVAILABLE" else "unavailable"
    summary = (
        f"R {facts.get('r_version') or '?'}; missing {len(out['missing_packages'])} package(s)"
    )
    return ok(json.dumps(out, ensure_ascii=False, indent=1), summary)


# --------------------------------------------------------------------------- run_r_selftest
def run_r_selftest(ctx: FixContext, args: dict) -> ToolResult:
    # 先作废上一次的证据：这次超时 / 输出坏 / Rscript 不见了，都不能让旧的「通过」放行 finish(fixed)
    ctx.verification = None
    facts = _probe(ctx, "selftest", SELFTEST_TIMEOUT_SECONDS)
    if isinstance(facts, ToolResult):
        return facts
    out = _common(ctx, facts)
    required = _required_packages()
    failed = [p for p in required if facts["packages"].get(p) != "OK"]
    cairo_ok = facts.get("cairo") == "OK"
    out["packages_loaded"] = [p for p in required if p not in failed]
    out["packages_failed"] = [
        {
            "package": p,
            **({"error": facts["package_notes"][p]} if p in facts["package_notes"] else {}),
        }
        for p in failed
    ]
    out["cairo_pdf"] = {"OK": "ok", "FAIL": "failed", "UNAVAILABLE": "unavailable"}.get(
        facts.get("cairo") or "", "unknown"
    )
    if facts.get("cairo_note"):
        out["cairo_error"] = facts["cairo_note"]
    passed = not failed and cairo_ok
    out["passed"] = passed
    rscript = (ctx.r_runtime or {}).get("rscript")
    library = (ctx.r_runtime or {}).get("library")
    # 通过 = 此刻这个 Rscript + 包库能跑「用 R 运行」的准备步骤；`finish(fixed)` 只认它（会改执行的工具会把它清掉）
    ctx.verification = {"r_selftest": [rscript, library]} if passed else None
    return ok(
        json.dumps(out, ensure_ascii=False, indent=1),
        "R self-test passed" if passed else "R self-test failed",
    )


# --------------------------------------------------------------------------- 登记
R_TOOLS: tuple[FixTool, ...] = (
    FixTool(
        "read_r_environment",
        "Describe the R that runs the user's ggplot2 script: Rscript path and version, package type "
        "(`source` means packages are compiled, which is slow), library paths, the target package library and "
        "whether it exists and is writable, which required packages are missing, leftover `00LOCK` install locks "
        "(and whether Tavotto itself left them), and whether R can produce Cairo PDF. Read-only; runs none of the "
        "user's code.",
        obj({}),
        read_r_environment,
        "observe",
    ),
    FixTool(
        "run_r_selftest",
        "Actually load the required R packages and open a Cairo PDF device with the current Rscript and package "
        "library, then report what failed and R's own error text. `passed: true` is the only evidence that the R "
        "environment is repaired; run it after the last change and before finish with outcome fixed.",
        obj({}),
        run_r_selftest,
        "run",
    ),
)
