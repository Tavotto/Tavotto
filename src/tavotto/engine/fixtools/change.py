"""「改」组工具（ADR 0149 §七）：装包 / 切运行方式 / 换 Python / 换环境 / 转写 / 回滚（`run_command` 在 `command.py`，两档，见 ADR 0149 §七 #1374 修订）。

**每个动作的执行都在自己的出处里**，本模块只做「守门 → 问用户 → 打快照 → 调出处」：

* 装 / 卸包：`deprepair._pip_install` / `_pip_uninstall`（同一份 argv 出处、只装 wheel、镜像回退、取消）+ `pool.mutating_environment`
  （环境独占锁，池里用这个解释器的 worker 先收掉）。需求串先过 `depresolve.parse_requirement`（`-r` / URL / 路径 / 带标记的都死在那里）。
  系统自带 / 内置 runtime 的解释器永不装（`convertdeps.describe_env` 同一口径）。「常见大包」名单 = `convertdeps.in_allowlist`
  （`autoinstall_dists.txt`，PyPI 公开下载量生成）：名单内不问，名单外与 `select_environment` 经 `ctx.ask` 问用户。
* 切运行方式：`execpolicy.set_mode`（项目级 `execution_policy`；`safe` = `safe_only`，`native` = `compatible`，即允许 safe 被自己的守卫拦下时回退 native）。
* 换环境：`projectenv.remember(..., automatic=False)`（与界面「选择运行环境」同一个写入）。
* 换 Python：执行器由 `FixContext` 注入（`python_changer`），缺省走 `executors`；转写 `convert_script` 不执行任何东西，只记 `ctx.handoff`，会话收尾后交给「生成可编辑版本」（ADR 0143）。

所有会改东西的工具在执行前打快照（`snapshots.py`），快照 id 进审计行与工具返回，`rollback` 用它恢复。
**没有 `ctx.ask`（无界面）= 未获同意**：需要点头的动作一律 `needs_approval`，审计记 `blocked`。
"""

from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path

from .. import rasterhint, sourcebuild
from ..agent_runner.wires import ToolResult
from . import executors, snapshots
from .base import FixContext, FixTool, err, obj, ok
from .envchecks import candidate_note
from .knownissue import known_issue_text
from .readscope import scrub

PACKAGES_MAX = 20

_VERSION_RE = re.compile(r"3\.\d{1,2}(\.\d{1,2})?")

# --------------------------------------------------------------------------- 询问用户
_NO_ASK = "This needs the user's approval, and no approval could be asked for in this session, so nothing was done."
_DECLINED = "The user did not approve this action, so nothing was done."


def approve(ctx: FixContext, tool: str, summary: str, **extra) -> ToolResult | None:
    """问用户点头。通过回 None（并在 `ctx.call_meta` 记 `approved_by=user`），否则回 `needs_approval` 错误。

    卡片里的文字先脱敏。没有 `ctx.ask`、用户说不、超时、`ask` 自己抛了，一律按未获同意。"""
    if ctx.ask is None:
        return err("needs_approval", _NO_ASK)
    card = {"kind": "approve", "tool": tool, "summary": scrub(summary)[:600], **extra}
    try:
        answer = ctx.ask(card)
    except Exception:  # noqa: BLE001 - 界面那头出任何问题都不能当作同意
        return err("needs_approval", _DECLINED)
    if isinstance(answer, dict) and answer.get("answer") == "yes":
        ctx.call_meta["approved_by"] = "user"
        return None
    return err("needs_approval", _DECLINED)


def _snapshot_or_error(
    ctx: FixContext, tool: str, env_ids: list[str] | None = None
) -> ToolResult | None:
    """改动前打快照；打不出来就不改（没有退路的改动不做）。"""
    if snapshots.take(ctx, tool, env_ids) is None:
        return err(
            "snapshot_failed", "Could not save a snapshot to roll back to, so nothing was changed."
        )
    return None


def _with_snapshot(ctx: FixContext, text: str) -> str:
    snap = ctx.call_meta.get("snapshot")
    return f"{text}\nsnapshot: {snap} (use rollback to undo)" if snap else text


def _done(ctx: FixContext, text: str, summary: str) -> ToolResult:
    res = ok(_with_snapshot(ctx, text), summary)
    res.mutated = True
    return res


def _forget_env_caches(ctx: FixContext) -> None:
    from .. import projectenv

    try:
        projectenv.reset_cache(ctx.project_root)  # 装过包：此前的体检结论作废
    except Exception:  # noqa: BLE001
        pass


# --------------------------------------------------------------------------- install_packages
def _failure_line(detail: str) -> str:
    from .. import fixreference

    return fixreference.error_line_of_install(detail)


def canonical_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


#: 安装失败码 → 给模型的一句话（它看不到完整 stderr，靠这句分清下一步）
_INSTALL_HINTS = {
    "env_busy": "Another installation (possibly in another Tavotto window or session) is using this environment. "
    "Nothing was changed here. Do not retry in a loop: wait, or ask the user.",
    "dependency_requires_build": "The package exists on the index but has no ready-made wheel for this Python "
    "(source-only or built for other Python versions); Tavotto never compiles packages. Do not try another "
    "name: use a different Python version/environment, or tell the user it must be built or installed by hand.",
    "dependency_not_found": "pip found no version it can install on this Python and platform. The name may be "
    "wrong, or the package may only be published for other Python versions or platforms. Check the name with "
    "lookup_package first; if the name is right, try another Python version or environment, or tell the user.",
    "dependency_network_unavailable": "The package index could not be reached; this is a network problem, not a "
    "problem with the package. Do not change the package name.",
    "source_build_no_compiler": "Building this package on the user's computer needs a C compiler (or Python "
    "headers) that is not installed. Tavotto cannot install system tools yet: tell the user in one plain sentence "
    "what is missing (see needs_system_component) and that they can install it themselves, or use another Python "
    "version or package version that has a ready-made wheel. Do not retry the build.",
    "source_build_failed": "Building the package on the user's computer failed. Do not retry the same build: try a "
    "different package version or Python version that has a ready-made wheel, or tell the user.",
    "source_build_timeout": "Building the package took too long and was stopped. Do not retry the same build: try a "
    "different package version or Python version that has a ready-made wheel, or tell the user.",
}


SELFTEST_FAILED = "dependency_worker_selftest_failed"

#: 候选代（自检没过、会话里留着的那一代，ADR 0221 §四）不能经别的工具绕过「用用户的脚本验证 + 用户点头」
_CANDIDATE_REFUSED = (
    "That environment is a candidate that failed Tavotto's own check. It cannot be selected or installed into "
    "directly: use verify_candidate_environment, which runs the user's script in it and asks the user."
)


def selftest_note(ctx: FixContext) -> str:
    """自检没过（`dependency_worker_selftest_failed`）时附给模型的一段：最近一代的自检形状 + 指路 `read_environment_checks`。
    形状与 `read_environment_checks` 同一份（闭集；原文尾部不在这里，要看全去调那个工具）。读不到记录也给指路句。"""
    hint = "Use read_environment_checks to see the full self-test record."
    try:
        from .envchecks import environment_check_rows

        rows = environment_check_rows(ctx.project_root, with_detail=False)
        shape = next((r["selftest"] for r in rows if r.get("selftest")), None)
    except Exception:  # noqa: BLE001 - 记录读不到不该吃掉安装失败的原因
        shape = None
    if shape is None:
        return "\n" + hint
    return "\nSelf-test record: " + json.dumps(shape, ensure_ascii=False) + "\n" + hint


def _source_build_gate(
    ctx: FixContext, args: dict, python: str, reqs: list[str], names: list[str]
) -> tuple[set[str], ToolResult | None]:
    """`allow_source_build`（ADR 0221 修订 §九-1）的守门：回 `(放行源码构建的规范化包名集合, None)`，或 `(空集, 闭集错误)`。

    没传或传空列表 = 空集（默认路径一个字节不变）。空列表按「没传」：OpenAI 系模型常给可选数组参数填 `[]`，当成形状错误会让
    每次普通安装都被拒、模型照报错去补名字，在 `bad_arguments` 里打转（2026-12-01 修复评测实测，gpt-6.1-terra 两道环境题都卡在这里）。
    传了名字就要依次过：形状 → 必须是本次 `packages` 里点名的包 → 只许 Tavotto 受管环境
    （内置 runtime / 系统 Python 在调用前已拒；用户自己的 venv / Conda / 显式选过的环境一律拒）→ **默认 argv 的 dry-run 证明这个包确实没有
    适合当前环境的 wheel**（`sourcebuild.no_wheel_verdict`）。任何一关不过都不弹卡、不打快照、不装。"""
    raw = args.get("allow_source_build")
    if raw is None or raw == []:
        return set(), None
    if (
        not isinstance(raw, list)
        or len(raw) > sourcebuild.SOURCE_BUILD_MAX
        or not all(isinstance(x, str) for x in raw)
    ):
        return set(), err(
            "bad_arguments",
            f"`allow_source_build` must be a list of at most {sourcebuild.SOURCE_BUILD_MAX} plain package "
            "name(s) that also appear in `packages`. For a normal install, leave it out.",
        )
    from .. import depresolve, managedenv, packagecheck as pc
    from .availability import availability

    listed = {canonical_name(n) for n in names}
    wanted: list[str] = []
    for item in raw:
        parsed = depresolve.parse_requirement(item.strip())
        if parsed is None or parsed[1]:
            return set(), err(
                "bad_arguments",
                "`allow_source_build` takes plain package names (no version, extras or URL).",
            )
        name = canonical_name(parsed[0])
        if name not in listed:
            return set(), err(
                "bad_arguments", "Every name in `allow_source_build` must also be in `packages`."
            )
        if name not in wanted:
            wanted.append(name)
    if not managedenv.is_managed_python(ctx.project_root, python):
        return set(), err(
            sourcebuild.CODE_ENV_NOT_ALLOWED,
            "Packages are only built from source inside the environment Tavotto made for this project, never in "
            "an environment the user chose. Use change_python to get a Tavotto environment, or tell the user.",
        )
    if not ctx.package_check_approved:
        # 放行前要查包事实（出站、只发包名）：不绕过 `check_package_availability` 那张「每会话第一次问」的卡
        return set(), err(
            sourcebuild.CODE_CHECK_FIRST,
            "Before building from source, call check_package_availability for this package (the user is asked once "
            "per session), then call install_packages again.",
        )
    hooks = ctx.package_check or pc.PackageCheckHooks()
    cancel = ctx.cancel or threading.Event()
    for name in wanted:
        req = next(r for r, n in zip(reqs, names) if canonical_name(n) == name)
        info: dict = {}
        facts = availability(ctx, python, name, info)  # 索引事实：最新版有没有 wheel（不弹卡）
        reason = facts.get("reason") if isinstance(facts, dict) else None
        if reason == pc.REASON_UP_TO_DATE:
            return set(), err(
                sourcebuild.CODE_NOT_NEEDED,
                f"{name} already has a ready-made wheel for this environment, so it is not built from source. "
                "Install it normally, without allow_source_build.",
            )
        if reason not in (pc.REASON_NO_WHEEL_PYTHON, pc.REASON_NO_WHEEL_PLATFORM):
            return set(), err(
                sourcebuild.CODE_UNAVAILABLE,
                f"Tavotto could not confirm that {name} has no ready-made wheel for this environment (check_package_"
                "availability says it is not that case, or the index could not be read), so nothing was built.",
            )
        if not info.get("has_sdist"):
            return set(), err(
                sourcebuild.CODE_UNAVAILABLE,
                f"The newest {name} has no source package either, so there is nothing to build. Nothing was built.",
            )
        # 再问安装器：这一条**完整需求**用 wheel 装得上吗？装得上（含装旧版）就没有放行的理由
        try:
            dry = (hooks.dry_run or pc.default_dry_run)(python, req, cancel)
        except Exception:  # noqa: BLE001 - 查不清 = 不放行
            dry = None
        verdict = sourcebuild.no_wheel_verdict(dry, name)
        if verdict == sourcebuild.HAS_WHEEL:
            return set(), err(
                sourcebuild.CODE_NOT_NEEDED,
                f"The installer can already satisfy `{req}` with a ready-made wheel (possibly an older version), so "
                "nothing is built from source. If the script needs a newer version, ask for it explicitly, "
                f"for example `{name}>=<that version>`, together with allow_source_build.",
            )
        if verdict != sourcebuild.NO_WHEEL:
            return set(), err(
                sourcebuild.CODE_UNAVAILABLE,
                f"Tavotto could not confirm that `{req}` has no ready-made wheel (the index was unreachable, or one "
                "of its dependencies is the one without a wheel), so nothing was built.",
            )
    return set(wanted), None


def install_packages(ctx: FixContext, args: dict) -> ToolResult:
    from .. import convertdeps, depresolve, envcandidate

    python = ctx.python_of(args.get("env"))
    if python is None:
        return err(
            "env_unknown",
            "Unknown environment id. Call list_environments first and use one of its ids.",
        )
    raw = args.get("packages")
    if (
        not isinstance(raw, list)
        or not raw
        or len(raw) > PACKAGES_MAX
        or not all(isinstance(x, str) for x in raw)
    ):
        return err(
            "bad_arguments",
            f"`packages` must be a list of 1 to {PACKAGES_MAX} requirement strings such as `seaborn` or `numpy==1.26.4`.",
        )
    reqs: list[str] = []
    names: list[str] = []
    requirements: list[tuple[str, str]] = []
    for item in raw:
        parsed = depresolve.parse_requirement(item.strip())
        if parsed is None:
            return err(
                "bad_requirement",
                "Only `name`, `name==1.2.3`, `name>=1.2` (optionally with `,<2`) are accepted: "
                "no options, URLs, paths, extras or markers.",
            )
        reqs.append(f"{parsed[0]}{parsed[1]}")
        names.append(parsed[0])
        requirements.append((canonical_name(parsed[0]), parsed[1]))
    if ctx.fix_package is None and requirements:
        ctx.fix_package = requirements[
            0
        ]  # 只供匿名统计（`fixtelemetry.package_of` 过公开包名单才出去）
    if envcandidate.is_candidate_python(python):
        return err("candidate_environment", _CANDIDATE_REFUSED)
    kind = convertdeps.describe_env(python, "")["kind"]
    if kind in (convertdeps.KIND_SYSTEM, convertdeps.KIND_BUILTIN):
        return err(
            "env_not_installable",
            "Packages are never installed into the operating system's Python or Tavotto's built-in runtime. "
            "Choose another environment (list_environments) or create one with change_python.",
        )
    source_names, source_denied = _source_build_gate(ctx, args, python, reqs, names)
    if source_denied is not None:
        return source_denied
    outside = sorted(
        {
            n
            for n in names
            if not convertdeps.in_allowlist(n) and canonical_name(n) not in source_names
        }
    )
    outside_names = {canonical_name(n) for n in outside}
    agreed = [ctx.approved_installs.get(req) for req in requirements if req[0] in outside_names]
    if outside and all(a is not None for a in agreed):
        # Same normalized name AND version constraint: a pin cannot authorize
        # an unpinned upgrade/downgrade or a different range.
        ctx.call_meta["approved_by"] = "user"
        ctx.call_meta["approved_step"] = max(a for a in agreed if a is not None)
    elif outside:  # 名单外 = user_env：一律问
        denied = approve(
            ctx,
            "install_packages",
            f"Install {', '.join(reqs)} into a Python environment on this computer. "
            f"{', '.join(outside)} is not on Tavotto's list of common packages.",
            packages=reqs,
            outside_list=outside,
        )
        if denied is not None:
            return denied
    if source_names:
        # 每次装都问：不沿用 `approved_installs`、也不沿用会话里别处的同意（编译慢、可能失败，是另一种风险）
        built = [r for r, n in zip(reqs, names) if canonical_name(n) in source_names]
        denied = approve(
            ctx,
            "install_packages",
            f"No ready-made package exists for {', '.join(built)}, so it has to be built on your computer. "
            "This can take a few minutes and may fail.",
            packages=built,
            source_build=True,
        )
        if denied is not None:
            return denied
    bad = _snapshot_or_error(ctx, "install_packages", [str(args.get("env"))])
    if bad is not None:
        return bad
    res = (
        executors.run_installer(ctx, python, reqs, sorted(source_names))
        if source_names
        else executors.run_installer(ctx, python, reqs)
    )
    _forget_env_caches(ctx)
    if source_names:
        # 用户为这些包同意过源码构建：记在本会话里，之后的快照抄一份，`rollback` 撤回到这个版本时凭它放行源码构建。
        # 按逐项结果记（#2414 Codex）：整批失败时，`done` 里已经装上的源码包也算——它们此刻就在环境里
        if res.get("ok"):
            landed = set(source_names)
        else:
            landed = {
                canonical_name(n)
                for r, n in zip(reqs, names)
                if r in (res.get("done") or []) and canonical_name(n) in source_names
            }
        if landed:
            ctx.source_built.setdefault(str(args.get("env")), set()).update(landed)
    if not res.get("ok"):
        done = [d for d in (res.get("done") or []) if isinstance(d, str)]
        code = str(res.get("code") or "install_failed")[:60]
        detail = res.get("detail")
        text = (
            "The installation did not finish"
            + (f" (installed before it stopped: {', '.join(done)})" if done else "")
            + "."
        )
        if code in _INSTALL_HINTS:
            text += " " + _INSTALL_HINTS[code]
        if isinstance(detail, str) and detail.strip():
            ctx.last_install_failure = {"code": code, "line": _failure_line(detail)}
            text += "\nInstaller said: " + scrub(detail.strip())[:500]
        component = res.get("needs_system_component")
        if code == sourcebuild.CODE_NO_COMPILER and component in sourcebuild.COMPONENTS:
            text += f"\nneeds_system_component: {component}"
        if code == SELFTEST_FAILED:
            text += selftest_note(ctx)
        text += known_issue_text(ctx, code, res.get("selftest"))
        return err(code, _with_snapshot(ctx, text))
    if source_names:
        # 源码包装进了原环境（原地装，没有候选代）：装完照 ADR 0221 §九-1 再跑一次产品的 worker 自检，
        # 不过就如实报、建议回滚——编译出来的扩展可能让这个环境连一张图都画不出来
        from .. import deprepair

        try:
            st = deprepair.worker_self_test(python)
        except Exception as exc:  # noqa: BLE001 - 自检本身起不来也算没过，不吞成「装好了」
            st = {"ok": False, "detail": type(exc).__name__}
        if not st.get("ok"):
            text = (
                f"Installed {', '.join(reqs)} from source, but Tavotto's environment check failed afterwards, "
                "so this environment may no longer draw figures. Use rollback to undo this installation."
            )
            detail = st.get("detail")
            if isinstance(detail, str) and detail.strip():
                text += "\nCheck said: " + scrub(detail.strip())[-500:]
            return err(sourcebuild.CODE_SELFTEST_AFTER_BUILD, _with_snapshot(ctx, text))
    ctx.installed_here.setdefault(str(args.get("env")), set()).update(
        canonical_name(n) for n in names
    )
    return _done(ctx, f"Installed: {', '.join(reqs)}.", "packages installed")


# --------------------------------------------------------------------------- switch_execution
_EXECUTION_MODES = {"safe": "safe_only", "native": "compatible"}


def switch_execution(ctx: FixContext, args: dict) -> ToolResult:
    from .. import execpolicy

    mode = args.get("mode")
    if mode not in _EXECUTION_MODES:
        return err("bad_arguments", "`mode` must be `safe` or `native`.")
    target = _EXECUTION_MODES[mode]
    root = str(ctx.project_root)
    current = execpolicy.mode_for(root)
    if current == target:
        return ok(f"Already set: {mode}. Nothing changed.", "no change")
    if execpolicy.decided(root) and current == execpolicy.MODE_SAFE_ONLY:
        # 用户明确选过「只用安全运行」：放宽它是推翻用户的决定，要问
        denied = approve(
            ctx,
            "switch_execution",
            "Allow this project to run natively when the safe mode cannot do what the script needs? "
            "You had chosen to only use the safe mode.",
        )
        if denied is not None:
            return denied
    bad = _snapshot_or_error(ctx, "switch_execution")
    if bad is not None:
        return bad
    try:
        execpolicy.set_mode(root, target)
    except (OSError, ValueError):
        return err("settings_not_saved", "The project setting could not be saved.")
    note = (
        "The project now only runs in the safe mode."
        if mode == "safe"
        else "The project may now run natively (on your own Python, with your files) when the safe mode is "
        "blocked by its own guard."
    )
    return _done(ctx, note, f"execution set to {mode}")


# --------------------------------------------------------------------------- switch_workdir
def switch_workdir(ctx: FixContext, args: dict) -> ToolResult:
    from .. import workdir

    mode = args.get("mode")
    if mode not in workdir.MODES:
        return err("bad_arguments", f"`mode` must be one of {list(workdir.MODES)}.")
    root = str(ctx.project_root)
    if workdir.decided(root) and workdir.mode_for(root) == mode:
        return ok("The project already uses that working directory.", "no change")
    locations = {
        "sandbox": "Tavotto's temporary sandbox",
        "project": "the script's own folder",
        "project_root": "the project root folder",
    }
    denied = approve(
        ctx,
        "switch_workdir",
        f"Run this project's scripts in {locations[mode]}? Relative reads and writes use that folder. "
        "Safe-mode guards remain enabled; the script's intermediate files may be written there.",
        details=f"Project: {root}\nWorking directory mode: {mode}",
    )
    if denied is not None:
        return denied
    if ctx.cancel is not None and ctx.cancel.is_set():
        return err("cancelled", "The repair was cancelled; the working directory was not changed.")
    bad = _snapshot_or_error(ctx, "switch_workdir")
    if bad is not None:
        return bad
    try:
        workdir.set_mode(root, mode)
    except (OSError, ValueError):
        return err("settings_not_saved", "The working directory setting could not be saved.")
    ctx.verification = None
    if ctx.on_workdir_changed is not None:
        ctx.on_workdir_changed()
    return _done(
        ctx,
        "The project's working directory was updated. Verify it with try_run.",
        "working directory selected",
    )


# --------------------------------------------------------------------------- set_run_environment
_RUN_ENV_FIELDS = (("set", "set"), ("path_prepend", "path_prepend"), ("dll_dirs", "dll_dirs"))


def _run_env_details(root: str, fields: dict, clear: bool, note_pythonpath: bool) -> str:
    """卡片上逐条列出要设的值（人读得懂：每个变量一行、每个目录一行）。"""
    lines = [f"Project: {root}"]
    if clear:
        lines.append(
            "Remove all environment variables, PATH folders and DLL folders set for this project."
        )
    for field, title in (
        ("set", "Environment variables (set for every run of this project's scripts):"),
        ("path_prepend", "Folders added to the front of PATH:"),
        ("dll_dirs", "DLL search folders (Windows only):"),
    ):
        if field not in fields:
            continue
        lines.append(title)
        value = fields[field]
        if field == "set":
            lines += [f"  {k}={v}" for k, v in value.items()] or ["  (none: remove them all)"]
        else:
            lines += [f"  {d}" for d in value] or ["  (none: remove them all)"]
    if note_pythonpath:
        lines.append(
            "Note: PYTHONPATH makes the scripts look in these folders before the installed packages; "
            "a module with the same name as an installed package will win."
        )
    return "\n".join(lines)


def set_run_environment(ctx: FixContext, args: dict) -> ToolResult:
    """给项目的脚本多设环境变量 / PATH 前置目录 / Windows DLL 目录（ADR 0221 修订 §九-2）。存项目设置 `run_environment`，
    safe worker 与桌面 native 两条入口同源生效（`runenv.apply`）。每个给出的字段整个替换该字段；没给的字段不动。"""
    from .. import runenv

    clear = args.get("clear")
    if clear is not None and not isinstance(clear, bool):
        return err("bad_arguments", "`clear` must be true or false.")
    given = {f: args.get(f) for f in ("set", "path_prepend", "dll_dirs") if args.get(f) is not None}
    if isinstance(given.get("set"), list):
        # 工具 schema 里 `set` 是 name/value 数组（各家 wire 都带得动，不依赖「值为对象的 additionalProperties」）；
        # 重名 / 畸形条目不静默合并，原样交给 `runenv.clean` 报
        pairs = given["set"]
        if not all(
            isinstance(p, dict) and set(p) == {"name", "value"} and isinstance(p["name"], str)
            for p in pairs
        ):
            return err(
                "bad_arguments", "Each `set` item must be an object with `name` and `value`."
            )
        names = [p["name"] for p in pairs]
        if len(set(names)) != len(names):
            return err("run_env_bad_key", "A variable name is listed twice.")
        given["set"] = {p["name"]: p["value"] for p in pairs}
    if clear and given:
        return err(
            "bad_arguments", "`clear` cannot be combined with `set`, `path_prepend` or `dll_dirs`."
        )
    if not clear and not given:
        return err("bad_arguments", "Give `set`, `path_prepend`, `dll_dirs`, or `clear: true`.")
    root = str(ctx.project_root)
    current = runenv.for_project(root)
    try:
        wanted = runenv.clean(
            set_vars=given.get("set"),
            path_prepend=given.get("path_prepend"),
            dll_dirs=given.get("dll_dirs"),
        )
    except runenv.RunEnvError as exc:
        return err(exc.code, str(exc))
    new = {"set": {}, "path_prepend": [], "dll_dirs": []} if clear else {**current, **wanted}
    if new == current:
        return ok(
            "Those run environment settings are already in place. Nothing changed.", "no change"
        )
    shown = {"set": {}, "path_prepend": [], "dll_dirs": []} if clear else wanted
    note_pythonpath = any(k.upper() == runenv.PYTHONPATH_NAME for k in shown.get("set", {}))
    denied = approve(
        ctx,
        "set_run_environment",
        "Set environment variables for this project's scripts? They apply every time Tavotto runs the "
        "project's scripts, and you can undo them by rolling back.",
        # 不脱敏：用户批准的就是这些原文（凭据形状的键名在 `runenv.check_key` 已拒绝）
        details=_run_env_details(root, shown, bool(clear), note_pythonpath),
        note_pythonpath=note_pythonpath,
        # 写完什么都不剩 = 清除：卡片标题不能还说「设置」
        **({} if any(new.values()) else {"template": "env_clear"}),
    )
    if denied is not None:
        return denied
    if ctx.cancel is not None and ctx.cancel.is_set():
        return err("cancelled", "The repair was cancelled; the run environment was not changed.")
    bad = _snapshot_or_error(ctx, "set_run_environment")
    if bad is not None:
        return bad
    try:
        runenv.write(root, new)
    except (OSError, ValueError):
        return err("settings_not_saved", "The run environment setting could not be saved.")
    ctx.verification = None
    if ctx.on_run_environment_changed is not None:
        ctx.on_run_environment_changed()
    count = len(new["set"])
    return _done(
        ctx,
        "The project's run environment was updated"
        + (f" ({count} variable(s))" if count else "")
        + ". It applies to new runs of this project's scripts in both the safe and the native mode; verify it with try_run.",
        "run environment set" if not clear else "run environment cleared",
    )


# --------------------------------------------------------------------------- fix_entry
def fix_entry(ctx: FixContext, args: dict) -> ToolResult:
    """脚本被改写、注册表里登记的入口函数已经不在：按现有入口候选重判，只改注册表里这一条的 `entry`（TVD-CHR5）。

    **不新造逻辑**：判据与改写都是 `entryfresh.reconcile`（运行前的自动校验、刷新项目同一条）。不改用户的脚本；
    注册表是 Tavotto 在图库里的登记，且这次改写就是不带 AI 时每次运行前本来会做的那一步，所以不弹确认卡、不打快照
    （快照只覆盖项目设置与环境；再次调用本工具会按脚本此刻的内容重判，幂等）。"""
    from .. import entryfresh

    script = _script_rel(ctx)
    if not script:
        return err(
            "no_script", "There is no script under repair, so there is no entry to re-detect."
        )
    try:
        changed = entryfresh.reconcile(ctx.project_root, script)
    except Exception:  # noqa: BLE001 - 写不了注册表也要说清
        return err("registry_not_saved", "The project registry could not be updated.")
    if not changed:
        return ok(
            "The registered entry still exists in the script (or could not be judged), so nothing was changed.",
            "no change",
        )
    ctx.verification = None
    if ctx.on_registry_changed is not None:
        ctx.on_registry_changed(script)
    return _done(
        ctx,
        f"The script no longer has its registered entry function. The registry now runs it as "
        f"`{changed[script]}`. Verify it with try_run.",
        "entry updated",
    )


# --------------------------------------------------------------------------- change_python
def _script_rel(ctx: FixContext) -> str:
    """被诊断脚本的项目相对路径（执行器据此读脚本声明的 `requires-python`）；没有脚本回空串。"""
    if ctx.script_path is None:
        return ""
    try:
        return Path(ctx.script_path).relative_to(ctx.project_root).as_posix()
    except ValueError:
        return ""


def _lease_current_environment(ctx: FixContext) -> list[tuple[str, str]]:
    """项目当前用的受管环境那一代，在本修复会话结束前加**保留型**租约（`envlease.acquire_retain`）：
    换到新一代后 `managedenv.retire_unused` 经 `deprepair._generation_in_use` 看到它就不删旧代，`rollback` 才能把项目指回去。
    保留型不挡换代事务自己的 `envlease.mutating()`（用 native 租约会把 `change_python` 自己挡死）。"""
    from .. import envlease, managedenv, projectenv

    root = ctx.project_root
    targets: list[str] = []
    active = managedenv.python_of(root)
    if active:
        targets.append(str(active))
    try:
        remembered = projectenv.remembered(root)
    except Exception:  # noqa: BLE001 - 取不到只是少租一个
        remembered = None
    if remembered and managedenv.is_managed_python(root, remembered):
        targets.append(str(remembered))
    owner = f"fix:{ctx.session_id}"
    added: list[tuple[str, str]] = []
    for python in dict.fromkeys(targets):
        if (python, owner) in ctx.leases:
            continue  # 本会话此前的换代已经保留着它
        envlease.acquire_retain(python, owner)
        ctx.leases.append((python, owner))
        added.append((python, owner))
    return added


def change_python(ctx: FixContext, args: dict) -> ToolResult:
    version = args.get("version")
    if version is not None and (
        not isinstance(version, str) or not _VERSION_RE.fullmatch(version.strip())
    ):
        return err("bad_arguments", "`version` must look like `3.12` or `3.12.4`, or be left out.")
    version = version.strip() if isinstance(version, str) else None
    report = ctx.report() if ctx.report else None
    failing = (
        ((report or {}).get("result") or {}).get("error") if isinstance(report, dict) else None
    )
    if isinstance(failing, dict) and failing.get("code") == "import_folder_abi_mismatch":
        # 失败是脚本自带的私有依赖文件夹为别的 Python 版本装的（ADR 0154）：换 Python 版本救不了，那个目录永远是为别的版本装的
        return err(
            "python_change_not_applicable",
            "The failure is a folder the script itself puts on its import path that was installed for a different "
            "Python version, so changing Python cannot fix it. Use ignore_import_folder instead.",
        )
    if isinstance(failing, dict) and failing.get("code") == "module_blocked_by_os_policy":
        # Windows 的系统安全策略拒绝装载编译扩展（TVD-4H2M）：另一个 Python 里 pip 装出来的扩展同样没签名、同样被拦
        return err(
            "python_change_not_applicable",
            "The failure is Windows' security policy refusing to load a compiled module. Another Python with freshly "
            "installed packages is blocked the same way; explain this in one sentence and finish not_fixed.",
        )
    if isinstance(failing, dict) and failing.get("code") == "image_format_mismatch":
        # 失败是图片内容与扩展名不符（TVD-3MWS）：与 Python 版本无关，直接用 Python 跑同样失败
        return err(
            "python_change_not_applicable",
            "The failure is an image file whose content does not match its extension (for example a JPEG saved as "
            ".png). Running with another Python fails the same way; the file must be replaced by the user.",
        )
    bad = _snapshot_or_error(ctx, "change_python")
    if bad is not None:
        return bad
    added = _lease_current_environment(ctx)
    res = executors.run_python_changer(
        ctx,
        {
            "version": version,  # None = 由执行器按脚本 / 项目声明和 Tavotto 支持区间挑
            "project": str(ctx.project_root),
            "script": _script_rel(ctx),
        },
    )
    if not res.get("ok"):
        # 没换成：只撤销**这一次**新加的租约；本会话此前成功换代保留的旧代要留到会话收尾，否则它的快照回滚不了
        ctx.release_leases(added)
        fail_code = str(res.get("code") or "change_python_failed")[:60]
        fail_text = str(res.get("message") or "The new environment could not be created.")
        if fail_code == SELFTEST_FAILED:
            fail_text += selftest_note(ctx)
            fail_text += candidate_note(ctx)
        fail_text += known_issue_text(ctx, fail_code, res.get("selftest"))
        return err(fail_code, _with_snapshot(ctx, fail_text))
    shown = version or str(res.get("to") or "")
    text = str(res.get("message") or f"Created a Tavotto environment with Python {shown}.")
    python = res.get("python")
    if isinstance(python, str) and python:
        from .. import userenvs

        eid = userenvs.env_id(python)
        ctx.environments[eid] = (
            python  # 新环境的 id：之后 inspect_environment / install_packages 可以指认
        )
        text += f"\nnew environment id: {eid}"
    _forget_env_caches(ctx)
    return _done(ctx, text, f"python {shown or 'new'}")


# --------------------------------------------------------------------------- select_environment
def select_environment(ctx: FixContext, args: dict) -> ToolResult:
    from .. import projectenv

    env = args.get("env")
    python = ctx.python_of(env)
    if python is None:
        return err(
            "env_unknown",
            "Unknown environment id. Call list_environments first and use one of its ids.",
        )
    if not os.path.isfile(python):
        return err("env_missing", "That environment's Python is no longer there.")
    from .. import envcandidate

    if envcandidate.is_candidate_python(python):
        return err("candidate_environment", _CANDIDATE_REFUSED)
    denied = approve(
        ctx,
        "select_environment",
        "Make this project use another Python environment that already exists on this computer.",
        env=str(env),
    )
    if denied is not None:
        return denied
    bad = _snapshot_or_error(ctx, "select_environment")
    if bad is not None:
        return bad
    saved = projectenv.remember(
        ctx.project_root,
        python,
        automatic=False,
        trigger="user_selected",
        env_overlay=ctx.environment_overlays.get(str(env)),
    )
    if not saved:
        return err("settings_not_saved", "The project setting could not be saved.")
    return _done(ctx, "This project now uses that environment.", "environment selected")


# --------------------------------------------------------------------------- convert_script
def _inside(root: Path, path: Path) -> bool:
    try:
        r, p = os.path.realpath(root), os.path.realpath(path)
    except OSError:
        return False
    return p == r or p.startswith(r + os.sep)


def _hinted_library(ctx: FixContext) -> str | None:
    """准备报告里「跑完没出图」的位图提示（`no_figure_hint`，`rasterhint.detect` 的形状）指认的库；没有 / 不合法 = None。"""
    try:
        report = ctx.report() if ctx.report is not None else None
    except Exception:  # noqa: BLE001 - 报告取不到 = 没有提示
        return None
    hint = (report or {}).get("no_figure_hint")
    if isinstance(hint, dict) and hint.get("kind") == "raster_script":
        lib = hint.get("library")
        if lib in rasterhint.LIBRARIES:
            return lib
    return None


def _hinted_path(ctx: FixContext, rel: str) -> str | None:
    """报告里位图提示的原输出图路径（项目相对），仅当这份报告说的就是被交接的这个脚本；否则 None（不拿别的脚本的图当参考）。"""
    try:
        report = ctx.report() if ctx.report is not None else None
    except Exception:  # noqa: BLE001 - 报告取不到 = 没有参考图
        return None
    report = report or {}
    hint = report.get("no_figure_hint")
    if not (isinstance(hint, dict) and hint.get("kind") == "raster_script"):
        return None
    path = hint.get("path")
    if not (isinstance(path, str) and path):
        return None
    target = report.get("target")
    said = target.get("script") if isinstance(target, dict) else None
    if not isinstance(said, str) or not said:
        return None
    try:
        said_rel = Path(os.path.realpath(ctx.project_root / said)).relative_to(
            os.path.realpath(ctx.project_root)
        )
    except ValueError:
        return None
    return path if said_rel.as_posix() == rel else None


# --------------------------------------------------------------------------- write_launcher（ADR 0194 §二）
def write_launcher(ctx: FixContext, args: dict) -> ToolResult:
    """为会话脚本写（或替换）启动脚本：放在 Tavotto 自己的目录，执行它的字节、身份仍是原脚本。原脚本一个字节不动。"""
    from .. import launchscript
    from .snapshots import script_rel

    code = args.get("code")
    if not isinstance(code, str) or not code.strip():
        return err("bad_arguments", "`code` must be the launcher's Python source.")
    rel = script_rel(ctx)
    if rel is None:
        return err("no_script", "There is no script in this session to write a launcher for.")
    try:
        launchscript.validate(code)
    except launchscript.LauncherError as exc:
        return err(f"launcher_{exc.code}", str(exc))
    bad = _snapshot_or_error(ctx, "write_launcher")
    if bad is not None:
        return bad
    try:
        path, previous = launchscript.write(ctx.project_root, rel, code)
    except launchscript.LauncherError as exc:
        return err(f"launcher_{exc.code}", str(exc))
    except OSError:
        return err("launcher_not_saved", "The launcher could not be saved.")
    what = "replaced" if previous is not None else "created"
    return _done(
        ctx,
        f"Launcher {what} in Tavotto's folder ({path.relative_to(ctx.project_root).as_posix()}). From now on, running "
        f"`{rel}` in Tavotto executes this launcher as if it were `{rel}` (same __file__, sys.argv[0] and folder on "
        "sys.path), and the figures it makes belong to that script. The user's script is unchanged. Call try_run to "
        "verify.",
        f"launcher {what}",
    )


# --------------------------------------------------------------------------- set_run_arguments
def set_run_arguments(ctx: FixContext, args: dict) -> ToolResult:
    """给脚本填运行参数（与界面「运行参数」框同一份运行配置，T03）。原脚本不动。"""
    from .. import runconfig

    raw = args.get("argv")
    if not isinstance(raw, list):
        return err("bad_arguments", "`argv` must be a list of strings (one item per argument).")
    try:
        tokens = runconfig.validate_argv(raw)
    except runconfig.RunConfigError as exc:
        return err("bad_arguments", str(exc))
    if ctx.on_run_arguments_changed is None:
        return err("not_available", "Run arguments cannot be set in this session.")
    if ctx.run_arguments_sensitive:
        # 用户标成敏感的参数（密码 / 令牌）：值只活在内存里，AI 不碰——换掉它会把留下的秘密写进磁盘上的运行配置
        return err(
            "run_arguments_sensitive",
            "The user marked this script's run arguments as sensitive, so they cannot be changed here. If they are "
            "wrong, tell the user in one plain sentence which argument to change in the script's run-arguments box.",
        )
    if tuple(ctx.run_arguments or ()) == tuple(tokens):
        return ok("Those are already the run arguments. Nothing changed.", "no change")
    bad = _snapshot_or_error(ctx, "set_run_arguments")
    if bad is not None:
        return bad
    try:
        snapshots.apply_run_arguments(ctx, tuple(tokens))
    except Exception:  # noqa: BLE001 — 应用侧换会话失败：如实说做不了
        return err("run_arguments_not_set", "The run arguments could not be applied.")
    shown = " ".join(tokens) if tokens else "(none)"
    return _done(
        ctx,
        f"Run arguments set to: {shown}. try_run now runs the script with them; when the repair succeeds the "
        "application fills them into the script's run-arguments box so later runs use them too. The script is unchanged.",
        f"{len(tokens)} run argument(s) set",
    )


def convert_script(ctx: FixContext, args: dict) -> ToolResult:
    """不写任何文件：只在 `ctx.handoff` 记一笔，会话收尾后界面把它交给「生成可编辑版本」（ADR 0143）。"""
    from .. import ai_convert

    target, library = args.get("target"), args.get("library")
    if target is not None and not (isinstance(target, str) and target.strip()):
        return err(
            "bad_arguments", "`target` must be a script path inside the project, or omitted."
        )
    if library is not None and library not in rasterhint.LIBRARIES:
        return err("bad_arguments", f"`library` must be one of: {', '.join(rasterhint.LIBRARIES)}.")
    if isinstance(target, str):
        script = Path(target.strip())
        if not script.is_absolute():
            script = ctx.project_root / script
    elif ctx.script_path is not None:
        script = Path(ctx.script_path)
    else:
        return err("no_script", "There is no script to convert in this session.")
    if not script.is_file():
        return err("no_script", "That script file is not there.")
    if not _inside(ctx.project_root, script):
        return err("outside_project", "Only a script inside the project can be converted.")
    if script.suffix.lower() != ".py":
        return err("bad_arguments", "Only a Python script (.py) can be converted.")
    library = library or _hinted_library(ctx)
    if library is None:
        return err(
            "bad_arguments",
            "Say which library draws the figure: `library` is one of "
            f"{', '.join(rasterhint.LIBRARIES)}.",
        )
    if not ai_convert.enabled():
        return err("unavailable", "Making an editable version is switched off on this computer.")
    try:
        rel = Path(os.path.realpath(script)).relative_to(os.path.realpath(ctx.project_root))
    except ValueError:
        return err("outside_project", "Only a script inside the project can be converted.")
    ctx.handoff = {
        "kind": "convert",
        "script": rel.as_posix(),
        "library": library,
        "path": _hinted_path(ctx, rel.as_posix()),
    }
    return ok(
        "Noted. Nothing was written. After this session Tavotto will make a Matplotlib version for the user to "
        "compare and accept; the original script is not changed. Now call finish with outcome `convert`.",
        "editable version handed off",
    )


# --------------------------------------------------------------------------- 描述与登记
_ENV = {"type": "string", "description": "Environment id from list_environments."}

CHANGE_TOOLS: tuple[FixTool, ...] = (
    FixTool(
        "write_launcher",
        "Write (or replace) a small launcher for this script when the script cannot produce its figure when run as "
        "is, but would with a little glue: its drawing functions are never called (`from mymodule import plot; "
        "plot()`), they need inputs prepared first, or it needs an environment variable, working folder, extra "
        "sys.path entry or argv set before it runs. The launcher lives in Tavotto's own folder inside the project, "
        "never in the user's code folders, and the user's script is never modified. Tavotto then runs the launcher "
        "AS this script: `__file__`, `sys.argv[0]` and tracebacks show the script, `sys.path[0]` is the script's "
        "folder (so `import <script name>` gets the user's real file), and captured figures belong to this script. "
        "Keep it to the glue: import from the user's files and call their code; do not copy their plotting code into "
        "it. To run the script's own code after some set-up (environment variable, answers for input(), `__package__` "
        "for relative imports), end the launcher with `run_original()`: "
        "Tavotto provides it and it runs the user's real script in the launcher's globals (never runpy.run_path(__file__)). "
        "Takes a snapshot (rollback restores the previous launcher or "
        "removes it). Then call try_run.",
        obj(
            {
                "code": {
                    "type": "string",
                    "description": "The launcher's complete Python source (at most 64 KiB).",
                }
            },
            ["code"],
        ),
        write_launcher,
        tier="tavotto",
    ),
    FixTool(
        "set_run_arguments",
        "Set the command-line arguments Tavotto passes to this script (`sys.argv[1:]`), exactly as the user would "
        "type them in the script's run-arguments box: one list item per argument, no shell quoting. Use when the "
        "report says `script_needs_arguments`, the script unpacks `sys.argv`, or argparse has required options. "
        "Read the script first to learn what it expects, and use files that really exist (paths are relative to the "
        "script's working folder). An empty list removes them. The script is never edited. Takes a snapshot "
        "(rollback restores the previous arguments). Then call try_run.",
        obj(
            {
                "argv": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": 'For example ["--data", "measurements.csv", "--out", "fig.pdf"].',
                }
            },
            ["argv"],
        ),
        set_run_arguments,
        tier="tavotto",
    ),
    FixTool(
        "install_packages",
        "Install packages into one environment (wheels only, through Tavotto's own installer, unless `allow_source_build` names a package). Packages on "
        "Tavotto's list of common packages are installed without asking; any other package asks the user first. "
        "Never installs into the operating system's Python or Tavotto's built-in runtime. A snapshot is taken "
        "first; the result names it so rollback can undo this. `env` must be an id returned by list_environments.",
        obj(
            {
                "env": _ENV,
                "packages": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Requirements such as `seaborn` or `numpy==1.26.4` (no options, URLs or paths).",
                },
                "allow_source_build": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Leave it out for a normal install. Optional, ONE plain name that is also in `packages` (give it a version bound there, such as `name>=2.0`). Only for a package that "
                    "check_package_availability (call it first) shows has no ready-made wheel for this environment and that another "
                    "Python version cannot fix: it is then built on the user's computer (slow, may fail). Tavotto "
                    "verifies there really is no wheel, asks the user every time, and only does this in the "
                    "environment Tavotto made for the project. Everything else is still wheels only.",
                },
            },
            ["env", "packages"],
        ),
        install_packages,
        tier="listed",
        waits_for_user=True,
    ),
    FixTool(
        "switch_execution",
        "Change how this project runs scripts: `safe` = only Tavotto's guarded safe mode, `native` = allow running "
        "natively (on the user's own Python and files) when the safe mode is blocked by its own guard. Asks the "
        'user first only when it would undo a choice of "safe only" the user made. Takes a snapshot.',
        obj({"mode": {"type": "string", "enum": ["safe", "native"]}}, ["mode"]),
        switch_execution,
        tier="tavotto",
        waits_for_user=True,
    ),
    FixTool(
        "switch_workdir",
        "Choose the project's working directory using Tavotto's existing setting: sandbox, project "
        "(the script's folder), or project_root. Use when a relative font/input/output path works in "
        "the project but fails in the application's sandbox. Always asks the user about real-folder "
        "reads and writes and takes a rollback snapshot. Does not relax safe-mode guards or edit scripts.",
        obj({"mode": {"type": "string", "enum": ["sandbox", "project", "project_root"]}}, ["mode"]),
        switch_workdir,
        tier="tavotto",
        waits_for_user=True,
    ),
    FixTool(
        "set_run_environment",
        "Set environment variables for this project's scripts using Tavotto's own project setting: `set` (a list of name/value "
        "string pairs, at most 16), `path_prepend` (existing absolute folders put in front of PATH, so a command or "
        "library the script starts is found) and, on Windows, `dll_dirs` (existing absolute folders registered as DLL "
        "search folders). Use when the report shows the script needs a variable it does not set itself (a thread "
        "count, a data folder, MPLBACKEND, a license path) or a tool/DLL that is installed but not found. Each field "
        "you pass replaces that field; leave a field out to keep it; `clear: true` removes everything. It applies to "
        "both the safe and the native run of this project. Refused: PATH (use path_prepend), PYTHONHOME, "
        "PYTHONSTARTUP, PYTHONINSPECT, PYTHONIOENCODING, PYTHONWARNINGS, LD_PRELOAD, LD_AUDIT, DYLD_*, TAVOTTO_*, and any name that looks like a "
        "credential (never put secrets here). PYTHONPATH is allowed but the user is told it changes import order. "
        "Always asks the user (the card lists every value) and takes a snapshot; rollback undoes it. Then call try_run. "
        "The script is never edited.",
        obj(
            {
                "set": {
                    "type": "array",
                    "items": obj(
                        {"name": {"type": "string"}, "value": {"type": "string"}}, ["name", "value"]
                    ),
                    "description": 'For example [{"name": "OMP_NUM_THREADS", "value": "1"}].',
                },
                "path_prepend": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Absolute folders that exist.",
                },
                "dll_dirs": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Absolute folders that exist (used on Windows only).",
                },
                "clear": {
                    "type": "boolean",
                    "description": "Remove every run environment setting.",
                },
            }
        ),
        set_run_environment,
        tier="tavotto",
        waits_for_user=True,
    ),
    FixTool(
        "fix_entry",
        "Use when the run report has `entry_stale` (or the error code is `script_entry_missing`): the script was "
        "rewritten and the function Tavotto registered as its entry no longer exists. Re-detects the entry from the "
        "script as it is now and updates that one field in the project registry (stems, cost and notes are untouched). "
        "Never edits the script. Then try_run to check.",
        obj({}),
        fix_entry,
        tier="tavotto",
    ),
    FixTool(
        "change_python",
        "Create a Tavotto-managed Python environment for this project, also installing what the script imports. Use it "
        "when there is no usable environment (list_environments is empty, or none can run the script) or when the "
        "packages need another Python version. Does not touch the user's own Pythons. Takes a snapshot; the result "
        "gives the new environment id for install_packages / try_run. `version` is optional (for example `3.12`): "
        "leave it out and Tavotto picks one that suits the script and the project. If a dependency installation in this "
        "project is still running, it first waits for it to finish, however long it takes while it is making "
        "progress; only if that installation shows no progress for a long time does it return `env_busy`, "
        "which is retryable.",
        obj(
            {"version": {"type": "string", "description": "Optional, for example `3.12`."}},
        ),
        change_python,
        tier="tavotto",
    ),
    FixTool(
        "select_environment",
        "Make this project use another environment that already exists on the computer. Always asks the user. "
        "Takes a snapshot. `env` must be an id returned by list_environments.",
        obj({"env": _ENV}, ["env"]),
        select_environment,
        tier="user_env",
        waits_for_user=True,
    ),
    FixTool(
        "convert_script",
        "Use when the script runs but draws its figure with Pillow, OpenCV, imageio, scikit-image, plotly or ROOT, "
        "or writes the SVG text itself without any plotting library (library `svg`) "
        '(so Tavotto cannot edit it). Writes nothing: it hands the script to Tavotto\'s own "make an editable version" '
        "flow, which the user reviews and accepts after this session; the original script is never changed. Then "
        "call finish with outcome `convert`. `target` is a .py path inside the project (default: the script being "
        "fixed); `library` is the drawing library (default: what the run report points at).",
        obj(
            {
                "target": {"type": "string", "description": "Script path inside the project."},
                "library": {"type": "string", "enum": list(rasterhint.LIBRARIES)},
            }
        ),
        convert_script,
        tier="tavotto",
    ),
    FixTool(
        "rollback",
        "Undo changes back to a snapshot named in an earlier result of this session: project settings go back "
        "exactly; packages installed since are removed and changed or removed ones go back to the old version.",
        obj(
            {
                "snapshot": {
                    "type": "string",
                    "description": "Snapshot id such as snap_20261023T051200_ab12cd.",
                }
            },
            ["snapshot"],
        ),
        snapshots.rollback,
        tier="tavotto",
    ),
)
