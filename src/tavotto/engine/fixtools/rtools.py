"""修复 Agent 的 R 环境工具（ADR 0221 修订 §十二）：第 13 期 `read_r_environment`（observe）与 `run_r_selftest`（run）；
第 14 期 `install_r_packages`（user_env，每会话第一次弹卡）与 `set_r_runtime`（tavotto，每次弹卡），两者都先打快照；
第 15 期 `clear_r_install_lock`（tavotto，每次弹卡；只清 Tavotto 自己中断安装留下、且 10 分钟没动过的锁，删了回不去，不打快照）。
第 16 期：探测与装包失败的结果按「失败码 + R 闭集事实」认已知情形（`knownissues.R_FACTS`，ADR 0221 修订 §十二-10），命中放最前。

都经 `Rscript --vanilla` 跑**随应用发行的** `resources/native/r_environment_probe.R`：包名与目录以 argv 数据传入，
不拼进 R 代码；用户的 R 脚本一行都不执行。装包走 `nativeggplot_setup.install_packages`（与「用 R 运行」的缺包卡同一条路）。只在 R 修复会话（`ctx.r_runtime` 非空）里出现
（`fixtools.available_in`）。

叶子模块：只依赖 `base` / `readscope`；`nativeggplot` / `nativeggplot_setup` 延后 import（与 `envchecks` 同理）。
"""

from __future__ import annotations

import json
import os
import tempfile
import time
from pathlib import Path

from ..agent_runner.wires import ToolResult
from .base import FixContext, FixTool, err, home_relative, obj, offered, ok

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


def _required_packages(ctx: FixContext | None = None) -> tuple[str, ...]:
    """「用 R 运行」本身要的三个包，加上这次失败点名缺的包与本会话装过的包（`r_runtime["packages"]`）：
    自检只加载 ggplot2 全家桶的话，装了 patchwork 却没验它，`finish(fixed)` 的判据就是空的。"""
    from .. import nativeggplot_setup

    extra = (ctx.r_runtime or {}).get("packages") if ctx is not None else None
    names = list(nativeggplot_setup.REQUIRED_PACKAGES)
    for name in extra if isinstance(extra, list) else ():
        if (
            isinstance(name, str)
            and nativeggplot_setup.PACKAGE_NAME.fullmatch(name)
            and name not in names
        ):
            names.append(name)
    return tuple(
        names[: nativeggplot_setup.MAX_PACKAGES + len(nativeggplot_setup.REQUIRED_PACKAGES)]
    )


def _shown(ctx: FixContext, path: str) -> str:
    try:
        return home_relative(ctx, os.path.realpath(path))
    except (OSError, ValueError):
        return path


def _rscript(ctx: FixContext) -> str | ToolResult:
    """会话开始时定下的 Rscript；调用时再核一次（可能刚被卸载 / 移走）。"""
    from .. import nativeggplot, runcodes

    runtime = ctx.r_runtime or {}
    chosen = runtime.get("rscript")
    try:
        return nativeggplot.resolve_rscript(chosen)
    except runcodes.RunError:
        # 插件里的会话没有 `ask_user_to_install`：让用户自己装
        install = (
            "tell the user to install R from the official CRAN website"
            if ctx.host
            else "call ask_user_to_install with id `r_runtime`"
        )
        if not chosen:
            return err(
                "interpreter_not_executable",
                "No Rscript can be found on this computer, so R is most likely not installed. "
                f"{install[0].upper()}{install[1:]}.",
            )
        return err(
            "interpreter_not_executable",
            "The selected Rscript cannot be started (missing, moved, or not an Rscript). "
            "Ask the user whether R is installed and where (ask_user); if R is not installed at all, "
            f"{install}.",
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
            ",".join(_required_packages(ctx)),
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
    facts = _parse(text, _required_packages(ctx))
    if facts.get("done") != mode:
        return err(
            "r_probe_failed",
            "R started but could not finish describing itself (it may be damaged). "
            "Suggest reinstalling R from CRAN if this repeats.",
        )
    return facts


def _parse(text: str, wanted: tuple[str, ...]) -> dict:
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
            if name in wanted:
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

    marked = nativeggplot_setup.interrupted_library()
    return marked is not None and nativeggplot_setup._same_dir(marked, target)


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


# --------------------------------------------------------------------------- 已知问题（§十二-4 / §十二-10）
def _library_facts(target: str | None) -> set[str]:
    """目标包库本身的事实：不可写、有安装锁、路径含非 ASCII。Python 这边直接看，不起 R。"""
    if not target:
        return set()
    from .. import nativeggplot_setup

    found: set[str] = set()
    if not (os.path.isdir(target) and os.access(target, os.W_OK)):
        found.add("library_not_writable")
    if nativeggplot_setup.install_locks(target):
        found.add("install_locks")
    if not target.isascii():
        found.add("library_path_non_ascii")
    return found


def _probe_facts(facts: dict) -> frozenset[str]:
    """一次 R 探测 → 闭集事实（`knownissues.R_FACTS`）。只认探测片段自己报的标签，不看 R 的报错原文。"""
    found: set[str] = set()
    if facts.get("pkg_type") == "source":
        found.add("source_packages")
    if facts.get("cairo") not in ("AVAILABLE", "OK"):
        found.add("cairo_unavailable")
    target = facts.get("target")
    if target:
        if facts.get("target_exists") != "yes" or not facts.get("target_writable"):
            found.add("library_not_writable")
        if facts.get("locks"):
            found.add("install_locks")
        if not str(target).isascii():
            found.add("library_path_non_ascii")
    return frozenset(found)


def _session_code(ctx: FixContext) -> str:
    """这次修复是从哪个失败码起的（「用 R 运行」报的码）；读不到回空串。"""
    from . import hints

    try:
        report = ctx.report() if ctx.report is not None else None
    except Exception:  # noqa: BLE001 — 读不到报告只是少认一类已知问题
        return ""
    return hints.report_error(report)[0]


def _with_known_issue(ctx: FixContext, out: dict, code: str, r_facts: frozenset[str]) -> dict:
    """命中已知问题就放在最前（输出被截断时不跟着丢）。"""
    from .knownissue import known_issue_of

    known = known_issue_of(ctx, code, r_facts=r_facts)
    if known is not None and ctx.host:
        # 插件里的 R 会话不装包、不清锁：别让表里的做法点名本会话没有的工具
        work = known["workaround"]
        kept = [t for t in work["tools"] if offered(t, ctx)]
        if kept != work["tools"]:
            note = "This session cannot install R packages or remove locks; the user does that in Tavotto desktop or R."
            known = {**known, "workaround": {**work, "tools": kept, "note": note}}
    return {"known_issue": known, **out} if known is not None else out


# --------------------------------------------------------------------------- read_r_environment
def read_r_environment(ctx: FixContext, args: dict) -> ToolResult:
    facts = _probe(ctx, "read", READ_TIMEOUT_SECONDS)
    if isinstance(facts, ToolResult):
        return facts
    ctx.r_facts = _probe_facts(facts)
    out = _common(ctx, facts)
    required = _required_packages(ctx)
    out["required_packages"] = list(required)
    out["missing_packages"] = [p for p in required if facts["packages"].get(p) != "OK"]
    if facts["locks"]:
        out["install_locks"] = facts["locks"]
        out["install_locks_left_by_tavotto"] = _locks_left_by_tavotto(facts.get("target"))
    out["cairo_pdf"] = "available" if facts.get("cairo") == "AVAILABLE" else "unavailable"
    out = _with_known_issue(ctx, out, _session_code(ctx), ctx.r_facts)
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
    ctx.r_facts = _probe_facts(facts)
    out = _common(ctx, facts)
    required = _required_packages(ctx)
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
    if not passed:
        out = _with_known_issue(ctx, out, _session_code(ctx), ctx.r_facts)
    rscript = (ctx.r_runtime or {}).get("rscript")
    library = (ctx.r_runtime or {}).get("library")
    # 通过 = 此刻这个 Rscript + 包库能跑「用 R 运行」的准备步骤；`finish(fixed)` 只认它（会改执行的工具会把它清掉）
    ctx.verification = {"r_selftest": [rscript, library]} if passed else None
    return ok(
        json.dumps(out, ensure_ascii=False, indent=1),
        "R self-test passed" if passed else "R self-test failed",
    )


# --------------------------------------------------------------------------- install_r_packages
_INSTALL_HINTS = {
    "r_install_offline": "The CRAN mirror could not be reached; this is a network problem, not a problem with "
    "the package names. Do not change the names; tell the user to check the network and try again.",
    "r_package_unavailable": "CRAN has no package with these names for this R. Check the spelling in the user's "
    "script (read_file); do not guess other names.",
    "r_install_timeout": "Installing took longer than 30 minutes and was stopped (on this R, packages may be "
    "compiled from source, which is slow). The packages listed as installed are really there.",
    "r_install_failed": "R could not install these packages. Run run_r_selftest to see R's own error text before "
    "trying anything else; do not retry the same install blindly.",
}


def _package_version(library: str, name: str) -> str | None:
    try:
        text = (Path(library) / name / "DESCRIPTION").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    for line in text.splitlines():
        if line.startswith("Version:"):
            return line.split(":", 1)[1].strip()[:32] or None
    return None


_DEP_FIELDS = ("Depends", "Imports", "LinkingTo")


def _dependencies(library: str, name: str) -> set[str]:
    """包的 DESCRIPTION 里 Depends / Imports / LinkingTo 点名的包（去掉版本约束与 R 本身）。"""
    try:
        text = (Path(library) / name / "DESCRIPTION").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return set()
    fields: dict[str, str] = {}
    key = None
    for line in text.splitlines():
        if line[:1] in (" ", "\t") and key:
            fields[key] += " " + line.strip()
        elif ":" in line:
            key, _, value = line.partition(":")
            fields[key] = value.strip()
    names: set[str] = set()
    for field in _DEP_FIELDS:
        for part in fields.get(field, "").split(","):
            dep = part.split("(")[0].strip()
            if dep and dep != "R":
                names.add(dep)
    return names


def _owned_by_this_install(
    library: str, requested: list[str], named: list[str], appeared: set[str]
) -> list[str]:
    """新出现的条目里，哪些是**这次安装**带进来的：从要装的包（不论原来在不在，升级的也算起点）和 R 自己报的
    「顺带装的依赖」出发，沿 DESCRIPTION 依赖走，走到的新条目才算。

    安装进行中用户在 RStudio 里往同一个库装的无关包也会「新出现」，但不在这棵树上，回滚不能删它（Codex #2510 P1）；
    升级已有包带进的新依赖、主包没装完就被打断时已装上的依赖，都由起点覆盖（Codex #2510 P2）。"""
    owned: set[str] = set()
    seen: set[str] = set()
    stack = list(dict.fromkeys([*requested, *named]))
    while stack:
        name = stack.pop()
        if name in seen:
            continue
        seen.add(name)
        if name in appeared:
            owned.add(name)
        stack.extend(dep for dep in _dependencies(library, name) if dep not in seen)
    return sorted(owned)


def _install_target(ctx: FixContext, rscript: str) -> str | None:
    """这次装进哪个库：用户选的包库，否则 R 自己的用户库（`R_LIBS_USER`，不存在 R 会建）。问不出来回 None。"""
    from .. import nativeggplot_setup

    library = (ctx.r_runtime or {}).get("library")
    if isinstance(library, str) and library:
        return os.path.realpath(library)
    target, _, _ = nativeggplot_setup._check(rscript, [], None)
    return os.path.realpath(target) if target else None


def install_r_packages(ctx: FixContext, args: dict) -> ToolResult:
    from .. import nativeggplot_setup
    from . import snapshots
    from .change import approve

    try:
        packages = nativeggplot_setup.validate_packages(args.get("packages"))
    except ValueError:
        return err(
            "bad_arguments",
            f"`packages` must be 1 to {nativeggplot_setup.MAX_PACKAGES} CRAN package names such as `ggplot2` "
            "(letters, digits and dots only; no versions, paths or URLs).",
        )
    rscript = _rscript(ctx)
    if isinstance(rscript, ToolResult):
        return rscript
    target = _install_target(ctx, rscript)
    if target is None:
        return err(
            "r_library_unknown",
            "R did not say which package library it would install into, so nothing was installed. "
            "Run read_r_environment, then ask the user which folder to use (ask_user) and call set_r_runtime.",
        )
    if _take_plan_install(ctx, packages, target):
        pass  # 「修复计划」卡上已列出（ADR 0239 D4-2）；批准记录由 `_spend` 写入
    elif not ctx.r_install_approved:
        denied = approve(
            ctx,
            "install_r_packages",
            f"Install the R packages {', '.join(packages)} into the R package library {_shown(ctx, target)} "
            "from a CRAN mirror. Only the package names are sent.",
            template="r_install",
            packages=packages,
            library=_shown(ctx, target),
            mirror="cn"
            if nativeggplot_setup.cran_mirror() == nativeggplot_setup.CRAN_MIRROR_CN
            else "global",
        )
        if denied is not None:
            return denied
        ctx.r_install_approved = (
            True  # 维护者裁决的例外：同一会话里后续安装不再问（会话结束即失效）
        )
    before = {
        name: _package_version(target, name)
        for name in packages
        if (Path(target) / name / "DESCRIPTION").is_file()
    }
    snap = snapshots.take(ctx, "install_r_packages", r_library=target)
    if snap is None:
        return err(
            "snapshot_failed",
            "Could not save a snapshot to roll back to, so nothing was installed.",
        )
    library = (ctx.r_runtime or {}).get("library") or None
    failure = None
    r_says: list[str] = []
    named: list[str] = []
    interrupted = False
    try:
        # 用户停止修复：装包子进程（含编译）一并结束，不拖到 30 分钟超时（Codex #2510 P2）
        done = nativeggplot_setup.install_packages(rscript, packages, library, ctx.cancel)
        installed, failed = list(done.get("installed") or []), []
        named = list(done.get("dependencies") or [])
        interrupted = bool(done.get("interrupted"))
    except nativeggplot_setup.SetupError as exc:
        failure = exc
        r_says = [str(n)[:300] for n in getattr(exc, "notes", [])][-6:]
        installed = list(exc.extra.get("installed") or [])
        failed = list(exc.extra.get("failed") or [])
        named = list(getattr(exc, "dependencies", []) or [])
        interrupted = bool(getattr(exc, "interrupted", False))
    listing = snapshots.r_library_listing(target) or []
    saved = snapshots.load(ctx, snap) or {}
    already = set((saved.get("r_library") or {}).get("entries") or [])
    appeared = {n for n in listing if n not in already and not n.startswith("00LOCK")}
    added = _owned_by_this_install(target, packages, named, appeared)
    # 被打断（超时 / 停止）且有说不清来历的新条目：不认领、不删，在结果和回滚里如实说
    unclaimed = sorted(appeared - set(added)) if interrupted else []
    upgraded = [
        {"package": n, "from": before[n], "to": _package_version(target, n)}
        for n in installed
        if n in before and before[n] != _package_version(target, n)
    ]
    runtime = ctx.r_runtime if ctx.r_runtime is not None else {}
    # 只把真装上的并进自检名单：拼错的包名（r_package_unavailable）并进去，之后每次自检都失败，本会话再也到不了 fixed
    runtime["packages"] = list(dict.fromkeys([*(runtime.get("packages") or []), *installed]))
    snapshots.note_r_added(ctx, snap, added, unclaimed)
    out = {
        "library": _shown(ctx, target),
        "installed": installed,
        "failed": failed,
        "newly_added_to_library": added[:50],
        **({"upgraded": upgraded} if upgraded else {}),
        **({"r_says": r_says} if r_says else {}),
        **(
            {
                "not_tracked_for_rollback": unclaimed[:50],
                "note": "The install was interrupted, so these new library entries cannot be attributed to it; "
                "rollback leaves them in place.",
            }
            if unclaimed
            else {}
        ),
        "snapshot": snap,
        "undo": "rollback removes the newly added packages; upgraded packages keep their new version",
    }
    if failure is not None:
        # 包库现状此刻再看一遍（锁、可写），「只能源码装」沿用最近一次探测
        known_facts = frozenset(
            (ctx.r_facts & {"source_packages", "cairo_unavailable"}) | _library_facts(target)
        )
        out = _with_known_issue(ctx, out, failure.code, known_facts)
    body = json.dumps(out, ensure_ascii=False, indent=1)
    if failure is not None:
        code = failure.code
        hint = _INSTALL_HINTS.get(code, _INSTALL_HINTS["r_install_failed"])
        if code == "r_install_offline":
            res = err("r_install_offline", f"{hint}\n{body}")
        elif code == "r_package_unavailable":
            res = err("r_package_unavailable", f"{hint}\n{body}")
        elif code == "r_install_timeout":
            res = err("r_install_timeout", f"{hint}\n{body}")
        else:
            res = err("r_install_failed", f"{hint}\n{body}")
        res.mutated = bool(installed or added)
        return res
    res = ok(body, f"installed {len(installed)} R package(s)")
    res.mutated = True
    return res


# --------------------------------------------------------------------------- set_r_runtime
#: 插件里改完设置要说的话：插件不运行 R 脚本，新设置要用户在桌面重新运行才生效
HOST_RERUN_NOTE = "Tell the user: this takes effect only when they run the script again with 「用 R 运行」 in Tavotto desktop."


def _approve_runtime(ctx: FixContext, rscript: str, library: str | None) -> ToolResult | None:
    """`set_r_runtime` 的单项卡（原文不动，ADR 0221 修订 §十二-2）。"""
    from .change import approve

    return approve(
        ctx,
        "set_r_runtime",
        f"From now on run this script with Rscript {_shown(ctx, rscript)}"
        + (
            f" and the R package library {_shown(ctx, library)}"
            if library
            else " and R's default library"
        )
        + ". Only Tavotto's settings change.",
        template="r_runtime",
        rscript=_shown(ctx, rscript),
        **({"library": _shown(ctx, library)} if library else {}),
    )


def _resolve_runtime(args: dict) -> tuple[str, str | None] | ToolResult:
    """`set_r_runtime` 的参数校验（`propose_fix` 的修复计划卡用同一份）：回 `(rscript, library 或 None)`，或闭集错误。"""
    from .. import nativeggplot, rlocate, runcodes

    raw_rscript = args.get("rscript")
    raw_library = args.get("library")
    if not isinstance(raw_rscript, str) or not raw_rscript.strip():
        return err("bad_arguments", "`rscript` must be the absolute path of an Rscript executable.")
    if raw_library is not None and not isinstance(raw_library, str):
        return err("bad_arguments", "`library` must be a folder path, or omitted for R's default.")
    expanded = rlocate.stable_rscript(os.path.expanduser(raw_rscript.strip()))
    try:
        rscript = nativeggplot.resolve_rscript(expanded)
    except runcodes.RunError:
        return err(
            "interpreter_not_executable",
            "That path is not an Rscript that can be started. Use a path read_r_environment or the user gave you.",
        )
    library = (
        os.path.expanduser(raw_library.strip()) if raw_library and raw_library.strip() else None
    )
    if library is not None:
        try:
            nativeggplot.check_library(library)
        except ValueError:
            return err(
                "r_library_unavailable",
                "That package library folder does not exist or is not a folder. Ask the user (ask_user) which "
                "folder to use, or omit `library` to use R's default library.",
            )
        library = os.path.realpath(library)
    return rscript, library


def set_r_runtime(ctx: FixContext, args: dict) -> ToolResult:
    from .. import rruntime
    from . import snapshots

    resolved = _resolve_runtime(args)
    if isinstance(resolved, ToolResult):
        return resolved
    rscript, library = resolved
    script = snapshots.script_rel(ctx)
    if script is None:
        return err("no_script", "This repair has no R script to remember the setting for.")
    runtime = ctx.r_runtime if ctx.r_runtime is not None else {}
    # 写前核对的旧值：第一次提议时看到的那份（弹卡 / 预览期间别的进程改了它，就不盖过去）
    seen = runtime.setdefault("seen", rruntime.remembered(ctx.project_root, script))
    if runtime.get("rscript") == rscript and (runtime.get("library") or None) == library:
        return ok(
            "This Rscript and package library are already in use; nothing changed.", "unchanged"
        )
    if _take_plan_runtime(ctx, rscript, library):
        pass  # 「修复计划」卡上已列出（ADR 0239 D4-2）；批准记录由 `_spend` 写入
        denied = None
    else:
        denied = _approve_runtime(ctx, rscript, library)
    if denied is not None:
        return denied
    snap = snapshots.take(ctx, "set_r_runtime")
    if snap is None:
        return err(
            "snapshot_failed", "Could not save a snapshot to roll back to, so nothing was changed."
        )
    try:
        # 只有插件严格写（跨进程锁 + 核对旧值）；桌面照旧记，文件锁不可用的磁盘上不因此失败
        rruntime.remember(
            ctx.project_root, script, rscript, library, expected=seen if ctx.host else rruntime.ANY
        )
    except rruntime.Changed as exc:
        runtime["seen"] = exc.current
        return err(
            "settings_unwritable",
            "Another Tavotto window or session changed the remembered R setting for this script, so nothing "
            "was changed. Tell the user; call set_r_runtime again only if they still want to replace it.",
        )
    except OSError:
        return err(
            "settings_unwritable", "Tavotto's settings could not be written; nothing changed."
        )
    runtime.setdefault(
        "original", {"rscript": runtime.get("rscript"), "library": runtime.get("library")}
    )
    runtime.update({"rscript": rscript, "library": library, "changed": True})
    runtime["seen"] = {"rscript": rscript, **({"library": library} if library else {})}
    res = ok(
        f"This script now runs with Rscript {_shown(ctx, rscript)} and "
        + (f"the package library {_shown(ctx, library)}" if library else "R's default library")
        + f".\nsnapshot: {snap} (use rollback to undo)\nRun run_r_selftest to check it."
        + (f"\n{HOST_RERUN_NOTE}" if ctx.host else ""),
        "R runtime remembered",
    )
    res.mutated = True
    return res


# --------------------------------------------------------------------------- clear_r_install_lock
#: 锁目录里最近一次改动距今至少这么久，才当作没有安装在写它（ADR 0221 修订 §十二-2）
LOCK_QUIET_SECONDS = 600
#: 看锁目录里最新改动时最多走这么多条目；超了说不清，按「可能还在装」拒绝
LOCK_WALK_MAX = 50_000
LOCK_NAMES_SHOWN = 20


def _newest_change(root: Path) -> float | None:
    """锁目录**整棵树**里最新的修改时间（顶层目录的时间在深处写文件时不变）。不跟符号链接 / 目录联接；条目太多 / 读不了回 None。"""
    from .. import nativeggplot_setup

    try:
        newest = root.lstat().st_mtime
    except OSError:
        return None
    seen = 0
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        # `followlinks=False` 在 Windows 上仍会走进目录联接：自己剪掉
        dirnames[:] = [
            d for d in dirnames if not nativeggplot_setup.is_link_like(os.path.join(dirpath, d))
        ]
        for name in (*dirnames, *filenames):
            seen += 1
            if seen > LOCK_WALK_MAX:
                return None
            try:
                newest = max(newest, os.lstat(os.path.join(dirpath, name)).st_mtime)
            except OSError:
                continue
    return newest


def _quiet_locks(library: str, now: float) -> tuple[list[Path], bool]:
    """库里的锁，以及它们是不是都已经安静了 `LOCK_QUIET_SECONDS`。"""
    from .. import nativeggplot_setup

    locks = nativeggplot_setup.install_locks(library)
    for lock in locks:
        newest = _newest_change(lock)
        if newest is None or now - newest < LOCK_QUIET_SECONDS:
            return locks, False
    return locks, True


_LOCK_RECENT = (
    "A lock changed within the last 10 minutes (or is too large to check), so an install may still be "
    "running. Do not remove it now; tell the user in one plain sentence and try again later."
)


def _lock_gate(
    ctx: FixContext, args: dict, *, planned_target: str | None = None, plan: bool = False
) -> ToolResult | tuple[str, list[Path]]:
    """`clear_r_install_lock` 弹卡之前的四道关（修复计划卡出卡前跑同一份）：回 `(包库, 锁列表)`，或要交还给模型的结果。
    `planned_target`：同一份计划里 `runtime` 项会改掉这个脚本的包库时，按计划里的新包库判断「是不是这个脚本自己的库」。
    `plan=True`：只核对，不忘掉中断标记。"""
    from .. import nativeggplot_setup

    raw = args.get("library")
    if set(args) - {"library"} or not isinstance(raw, str) or not raw.strip():
        return err(
            "bad_arguments",
            "`library` (the package library folder that read_r_environment reported) is required.",
        )
    library = os.path.realpath(os.path.expanduser(raw.strip()))
    marked = nativeggplot_setup.interrupted_library()
    if marked is None or not nativeggplot_setup._same_dir(marked, library):
        return err(
            "r_lock_not_ours",
            "Tavotto has no record of an install of its own being interrupted in this library, so these locks may "
            "belong to an install that is still running (for example in RStudio). Do not remove them; tell the user "
            "in one plain sentence to wait for that install to finish or to restart R.",
        )
    if planned_target is not None:
        target = planned_target
    else:
        rscript = _rscript(ctx)
        if isinstance(rscript, ToolResult):
            return rscript
        target = _install_target(ctx, rscript)
    if target is None:
        return err(
            "r_library_unknown",
            "R did not say which package library this script uses, so Tavotto cannot tell whether these locks "
            "are in it. Run read_r_environment to see why.",
        )
    if not nativeggplot_setup._same_dir(target, library):
        return err(
            "r_lock_not_ours",
            "That is not the package library this script uses; only locks in the script's own library are cleared.",
        )
    locks, quiet = _quiet_locks(library, time.time())
    if not locks:
        if not plan:
            nativeggplot_setup.forget_interruption()
        return ok("There are no install locks in this library; nothing to remove.", "no locks")
    if not quiet:
        return err("r_lock_recent", _LOCK_RECENT)
    return library, locks


def clear_r_install_lock(ctx: FixContext, args: dict) -> ToolResult:
    from .. import nativeggplot_setup
    from .change import approve

    gated = _lock_gate(ctx, args)
    if isinstance(gated, ToolResult):
        return gated
    library, locks = gated
    names = [lock.name for lock in locks]
    if _take_plan_lock(ctx, library, names):
        pass  # 「修复计划」卡上已列出（ADR 0239 D4-2）；批准记录由 `_spend` 写入
    else:
        denied = approve(
            ctx,
            "clear_r_install_lock",
            f"Remove the install locks an interrupted Tavotto install left in {_shown(ctx, library)}: "
            + ", ".join(names[:LOCK_NAMES_SHOWN]),
            template="r_lock",
            library=_shown(ctx, library),
            locks=names[:LOCK_NAMES_SHOWN],
        )
        if denied is not None:
            return denied
    # 卡片可能等了很久：删之前再看一次，期间有安装开始写就不删
    locks, quiet = _quiet_locks(library, time.time())
    if not quiet:
        return err("r_lock_recent", _LOCK_RECENT)
    removed = nativeggplot_setup.remove_install_locks(locks)
    left = [lock.name for lock in locks if lock.name not in removed]
    if left:
        res = err(
            "r_lock_not_removed",
            "Some locks could not be removed (they may be in use or not writable): "
            + ", ".join(left[:LOCK_NAMES_SHOWN])
            + ". Tell the user in one plain sentence; do not retry.",
        )
        res.mutated = bool(removed)
        return res
    nativeggplot_setup.forget_interruption()
    res = ok(
        "Removed " + ", ".join(removed[:LOCK_NAMES_SHOWN]) + ". This cannot be rolled back. "
        "Install the packages again with install_r_packages if they are still missing, then run run_r_selftest.",
        f"removed {len(removed)} lock(s)",
    )
    res.mutated = True
    return res


# --------------------------------------------------------------------------- 修复计划（ADR 0239 D4-2）
#: `propose_fix(r_plan=…)` 里允许的项：装包、改运行时、删锁。三项合成一张卡，批准范围逐项记在 `ctx.r_plan_grant`
PLAN_KEYS = frozenset({"packages", "runtime", "clear_locks"})


def _target_for(ctx: FixContext, rscript: str, library: str | None) -> str | None:
    """给定的 Rscript 与包库（None = R 默认）会往哪个库装：与 `_install_target` 同一口径，只是不读 `ctx.r_runtime`。"""
    from .. import nativeggplot_setup

    if library:
        return os.path.realpath(library)
    target, _, _ = nativeggplot_setup._check(rscript, [], None)
    return os.path.realpath(target) if target else None


def build_plan(ctx: FixContext, raw: object) -> ToolResult | tuple[dict, dict]:
    """把模型给的 `r_plan` 变成 `(卡上的计划, 批准范围)`，或交还给模型的结果。

    每一项先过**各自工具弹卡之前**的全部校验（包名白名单、`resolve_rscript`、包库存在、锁的归属与静置）——
    过不了的项不上卡。批准范围只含上卡的这几项；`install_r_packages` / `set_r_runtime` / `clear_r_install_lock`
    执行时再各自逐项核对（见 `_take_plan_*`），核不上就走原来的单项卡。"""
    from .. import nativeggplot_setup
    from . import snapshots

    if ctx.r_runtime is None:
        return err("bad_arguments", "`r_plan` is only for R repair sessions.")
    if not isinstance(raw, dict) or not raw or set(raw) - PLAN_KEYS:
        return err(
            "bad_arguments",
            "`r_plan` takes `packages`, `runtime` and `clear_locks`, at least one of them.",
        )
    runtime = ctx.r_runtime
    rscript, library = runtime.get("rscript"), runtime.get("library") or None
    plan: dict = {}
    grant: dict = {}
    if "runtime" in raw:
        args = raw["runtime"]
        resolved = _resolve_runtime(args if isinstance(args, dict) else {})
        if isinstance(resolved, ToolResult):
            return resolved
        if snapshots.script_rel(ctx) is None:
            return err("no_script", "This repair has no R script to remember the setting for.")
        new_rscript, new_library = resolved
        if not (rscript == new_rscript and library == new_library):
            rscript, library = new_rscript, new_library
            plan["runtime"] = {
                "rscript": _shown(ctx, new_rscript),
                **({"library": _shown(ctx, new_library)} if new_library else {}),
            }
            grant["runtime"] = {"rscript": new_rscript, "library": new_library, "step": ctx.step}
    if not isinstance(rscript, str):
        found = _rscript(ctx)
        if isinstance(found, ToolResult):
            return found
        rscript = found
    target = None
    if "packages" in raw or "clear_locks" in raw:
        if "runtime" in plan and library is None:
            # 新 Rscript、没给包库：要启动它才知道目标库，而它还没获批——不为出卡去跑一个未获批的 Rscript
            return err(
                "bad_arguments",
                "A new Rscript has not been approved yet, so Tavotto will not start it to find its package "
                "library. Give `library` in `runtime`, or confirm `runtime` alone first and plan the rest afterwards.",
            )
        target = _target_for(ctx, rscript, library)
    if "packages" in raw:
        try:
            packages = nativeggplot_setup.validate_packages(raw["packages"])
        except ValueError:
            return err(
                "bad_arguments",
                f"`packages` must be 1 to {nativeggplot_setup.MAX_PACKAGES} CRAN package names such as `ggplot2` "
                "(letters, digits and dots only; no versions, paths or URLs).",
            )
        if target is None:
            return err(
                "r_library_unknown",
                "R did not say which package library it would install into, so nothing was planned. "
                "Run read_r_environment, then ask the user which folder to use (ask_user).",
            )
        plan["install"] = {
            "packages": list(packages),
            "library": _shown(ctx, target),
            "mirror": "cn"
            if nativeggplot_setup.cran_mirror() == nativeggplot_setup.CRAN_MIRROR_CN
            else "global",
        }
        grant["install"] = {"packages": set(packages), "target": target, "step": ctx.step}
    if "clear_locks" in raw:
        args = raw["clear_locks"]
        gated = _lock_gate(
            ctx, args if isinstance(args, dict) else {}, planned_target=target, plan=True
        )
        if isinstance(gated, ToolResult):
            return gated
        lock_library, locks = gated
        names = [lock.name for lock in locks][:LOCK_NAMES_SHOWN]
        plan["lock"] = {"library": _shown(ctx, lock_library), "locks": names}
        grant["lock"] = {"library": lock_library, "names": set(names), "step": ctx.step}
    if not plan:
        return ok("Nothing in this plan needs the user's approval.", "nothing to confirm")
    return plan, grant


def _spend(ctx: FixContext, item: str) -> None:
    """取走计划卡批准的这一项（只用一次），并按 `propose_fix` 的先例把「用户批准过、是哪一步」记进这次调用的元信息。"""
    granted = ctx.r_plan_grant.pop(item)
    ctx.call_meta["approved_by"] = "user"
    ctx.call_meta["approved_step"] = granted["step"]


def _take_plan_install(ctx: FixContext, packages: list[str], target: str) -> bool:
    """计划卡批准过这几个包、这个位置吗？是就取走这一项（只用一次）。卡上没列的包、别的位置一律不算。"""
    from .. import nativeggplot_setup

    granted = ctx.r_plan_grant.get("install")
    if (
        granted
        and set(packages) <= granted["packages"]
        and nativeggplot_setup._same_dir(granted["target"], target)
    ):
        _spend(ctx, "install")
        return True
    return False


def _take_plan_runtime(ctx: FixContext, rscript: str, library: str | None) -> bool:
    granted = ctx.r_plan_grant.get("runtime")
    if granted and granted["rscript"] == rscript and granted["library"] == library:
        _spend(ctx, "runtime")
        return True
    return False


def _take_plan_lock(ctx: FixContext, library: str, names: list[str]) -> bool:
    """锁的批准范围 = 卡上列出的那几个名字、那个包库；现在要删的锁多出一个就不算。"""
    from .. import nativeggplot_setup

    granted = ctx.r_plan_grant.get("lock")
    if (
        granted
        and set(names) <= granted["names"]
        and nativeggplot_setup._same_dir(granted["library"], library)
    ):
        _spend(ctx, "lock")
        return True
    return False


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
    FixTool(
        "install_r_packages",
        "Install CRAN packages into the R package library this script uses (the folder the user chose, otherwise "
        "R's own user library; never the system library), from a CRAN mirror. Only the package names are sent. "
        "The user is asked once per repair before the first install. A snapshot is taken first: rollback removes "
        "the packages this added (dependencies included), but packages that were upgraded keep their new version. "
        "Installing can take many minutes when R compiles from source. `packages`: 1 to 10 plain CRAN names.",
        obj(
            {
                "packages": {
                    "type": "array",
                    "items": {"type": "string"},
                    "minItems": 1,
                    "maxItems": 10,
                    "description": 'CRAN package names, e.g. ["ggplot2", "svglite"].',
                }
            },
            ["packages"],
        ),
        install_r_packages,
        "user_env",
    ),
    FixTool(
        "set_r_runtime",
        "Remember which Rscript and R package library this script runs with (Tavotto's own setting; the user's R "
        "is not changed). Use it when another installed R works, or the chosen library folder is the problem. "
        "The user confirms each time; a snapshot is taken, and rollback restores the previous setting. "
        "`rscript`: absolute path; `library`: folder path, omit for R's default library.",
        obj(
            {
                "rscript": {"type": "string", "description": "Absolute path of Rscript."},
                "library": {
                    "type": "string",
                    "description": "R package library folder; omit to use R's default.",
                },
            },
            ["rscript"],
        ),
        set_r_runtime,
        "tavotto",
    ),
    FixTool(
        "clear_r_install_lock",
        "Remove the `00LOCK` folders that an interrupted install left in the package library this script uses. "
        "Only works when Tavotto itself interrupted an install in that library (read_r_environment reports "
        "`install_locks_left_by_tavotto: true`) and the locks have not changed for 10 minutes; any other lock may "
        "belong to an install still running elsewhere and is refused. The user confirms; it cannot be rolled back. "
        "`library`: the library folder read_r_environment reported as `target_library`.",
        obj(
            {
                "library": {
                    "type": "string",
                    "description": "The package library folder that holds the locks.",
                }
            },
            ["library"],
        ),
        clear_r_install_lock,
        "tavotto",
    ),
)
