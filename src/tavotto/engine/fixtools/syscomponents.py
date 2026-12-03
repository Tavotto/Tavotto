"""系统组件两个工具（ADR 0221 §九-3，第 12 期）：`install_system_component`（清单内、可自动、提权）与 `ask_user_to_install`（请你来装）。

壳只做：参数校验（唯一参数是清单 id；模型没有任何自由文本进得了卡片或命令）→ 平台 / 模式检查 → 已装好直接回（不弹卡）→
弹卡 → 调 `engine/syscomponents` 的流程 → 闭集结果。清单、下载、签名校验、提权、verify 的全部细节与不变式在 `engine/syscomponents.py`。

* `install_system_component`（`user_env` 档、`waits_for_user`）：**每次**弹醒目卡（沿用 `run_command` 第②档的 `danger` 卡样式：组件名、来源、
  为什么要装、「接下来系统会弹授权框」）；不点头什么都不做。不打快照：它不改项目设置也不改环境里的包，系统组件 Tavotto 也回滚不了
  （结果里不写「用 rollback 撤销」）。
* `ask_user_to_install`（默认档，同 `ask_user`；`waits_for_user`）：清单里没法 / 不该自动装的项，弹一张「请你来装」卡：一句为什么 +
  官方链接或一条命令 + 两个按钮（答 `yes` = 装好了，`no` = 先不装）。「装好了」之后 Tavotto 自己跑清单里的 verify，把结果给模型；
  用户说装好了而 verify 不通过，如实报 `not_verified`，不采信。
* 两个工具都不碰 `run_command`，硬拦表（sudo / runas / pkexec …）不变。
"""

from __future__ import annotations

from .. import syscomponents as sc
from ..agent_runner.wires import ToolResult
from .ask import _NO_ANSWER, _ask, _needs_approval, _no_answer
from .base import FixContext, FixTool, err, home_relative, obj, ok
from .change import _script_rel, approve


def _zh(ctx: FixContext) -> bool:
    return str(ctx.locale or "").lower().startswith("zh")


def _hooks(ctx: FixContext) -> sc.SystemComponentHooks | None:
    h = ctx.system_components
    return h if isinstance(h, sc.SystemComponentHooks) else None


CODE_PYTHON_UNRESOLVED = "python_unresolved"
#: 清单里「R 本身」那一项：只在 R 修复会话里能请用户装，复验种类是 `rscript`
R_COMPONENT = "r_runtime"


def _found(ctx: FixContext, comp: sc.Component) -> str:
    """R 装好了：把找到的 Rscript 告诉模型（会话里定的若是别处一个失效的路径，它要 `set_r_runtime` 改过来）。"""
    if (comp.verify or {}).get("kind") != "rscript":
        return ""
    from .. import rlocate

    path = rlocate.find_rscript()
    return f"\nrscript_found: {home_relative(ctx, path)}" if path else ""


def _next_step(ctx: FixContext) -> str:
    if ctx.r_runtime is not None:
        return "\nNext: call read_r_environment, then run_r_selftest."
    return "\nNext: run try_run to check the script now."


def _python(ctx: FixContext, comp: sc.Component) -> str | None | ToolResult:
    """**此刻**这个项目会用的解释器：`pool.resolve_worker_python`（项目级解释器唯一出处，不 discover、不起子进程）。

    只有核对要看解释器的组件（`python_h`）才需要它；解析失败（如失效的显式选择、确认模式里选中了用不了的环境）
    就**明确报错**，不退回会话开始时的快照——拿旧环境核对会误报「已经装好」（#2420 Codex 复核）。"""
    if (comp.verify or {}).get("kind") != "python_h":
        return None
    from .. import pool

    script = _script_rel(ctx) or None
    try:
        py = pool.resolve_worker_python(str(ctx.project_root), script=script, discover=False)[0]
    except Exception:  # noqa: BLE001 - 失效的显式选择等：如实说解析不出来，交给模型先选好环境
        py = None
    if isinstance(py, str) and py:
        return py
    return err(
        CODE_PYTHON_UNRESOLVED,
        "Tavotto cannot tell which Python this project uses right now, so it cannot check the Python headers. "
        "Fix or choose the project's environment first (list_environments / select_environment), then try again.",
    )


def _lookup(ctx: FixContext, args: dict, tool: str) -> sc.Component | ToolResult:
    """参数 → 清单里的一项；不认的 id / 平台不符都在这里挡掉（还没弹卡、没下载）。"""
    if set(args) - {"id"} or not isinstance(args.get("id"), str):
        return err(
            "bad_arguments",
            "`id` (a string from the system component list) is required; nothing else is accepted.",
        )
    try:
        manifest = sc.load_manifest()
    except ValueError:
        return err(sc.CODE_UNKNOWN, "No system components are available in this version.")
    comp = manifest.get(args["id"])
    if comp is None:
        return err(
            sc.CODE_UNKNOWN,
            f"`{tool}` only accepts an id from the built-in list: {', '.join(sorted(manifest))}.",
        )
    # R 修复会话只请用户装 R（ADR 0221 修订 §十二-3）；Python 修复会话不认 R 这一项（装了 R 也修不好 Python）
    if (ctx.r_runtime is not None) != (comp.id == R_COMPONENT):
        return err(
            sc.CODE_UNKNOWN,
            f"`{comp.id}` is not offered in this repair."
            + (
                f" Only `{R_COMPONENT}` (R itself) can be asked for here."
                if ctx.r_runtime is not None
                else ""
            ),
        )
    if sc.platform_of(_hooks(ctx)) not in comp.platforms:
        return err(
            sc.CODE_WRONG_PLATFORM, f"`{comp.id}` is not for this computer's operating system."
        )
    return comp


# --------------------------------------------------------------------------- install_system_component
def install_system_component(ctx: FixContext, args: dict) -> ToolResult:
    found = _lookup(ctx, args, "install_system_component")
    if isinstance(found, ToolResult):
        return found
    comp = found
    if comp.mode != sc.MODE_AUTO:
        return err(
            sc.CODE_NOT_AUTO,
            f"`{comp.id}` is not installed by Tavotto; call ask_user_to_install with the same id.",
        )
    hooks, python = _hooks(ctx), _python(ctx, comp)
    if isinstance(python, ToolResult):
        return python
    if sc.is_installed(comp, hooks, python):
        return ok(f"component: {comp.id}\nstatus: already_installed", "already installed")
    zh = _zh(ctx)
    denied = approve(
        ctx,
        "install_system_component",
        comp.title(zh),
        danger=True,
        component=comp.id,
        title=comp.title(zh),
        why=comp.why(zh),
        source=comp.source_label(zh),
        elevation=comp.elevation["kind"] if comp.elevation else "",
    )
    if denied is not None:
        return denied
    out = sc.install(comp, hooks, ctx.cancel, python)
    if not out.ok:
        res = err(out.code, out.message)
        if out.exit_code is not None:
            res.content += f"\nexit_code: {out.exit_code}"
        return res
    text = f"component: {comp.id}\nstatus: installed"
    if out.reboot:
        text += "\nrestart_needed: true (tell the user the computer may need a restart before it takes effect)"
    text += "\nNext: run try_run to check the script now."
    res = ok(text, "installed")
    res.mutated = True
    return res


# --------------------------------------------------------------------------- ask_user_to_install
def ask_user_to_install(ctx: FixContext, args: dict) -> ToolResult:
    found = _lookup(ctx, args, "ask_user_to_install")
    if isinstance(found, ToolResult):
        return found
    comp = found
    if comp.manual is None:
        return err(sc.CODE_NOT_MANUAL, f"`{comp.id}` has no steps the user can follow.")
    hooks, python = _hooks(ctx), _python(ctx, comp)
    if isinstance(python, ToolResult):
        return python
    if sc.is_installed(comp, hooks, python):
        return ok(
            f"component: {comp.id}\nstatus: already_installed{_found(ctx, comp)}",
            "already installed",
        )
    zh = _zh(ctx)
    steps = sc.manual_steps(comp, hooks, zh)
    res = _ask(
        ctx,
        {
            "kind": "approve",
            "tool": "ask_user_to_install",
            "summary": comp.title(zh),
            "component": comp.id,
            "title": comp.title(zh),
            "why": comp.why(zh),
            "link": steps["link"],
            "how": steps["how"],
            "manual": True,
        },
    )
    if res is None:
        return _needs_approval("ask_user_to_install")
    answer = res["answer"]
    if answer in _NO_ANSWER:
        return _no_answer(res)
    if answer != "yes":
        return ok(
            f"component: {comp.id}\nstatus: user_declined\n"
            "The user chose not to install it now. Do not ask again; tell them in one plain sentence what will not work, or finish.",
            "declined",
        )
    ctx.call_meta["approved_by"] = "user"
    if sc.is_installed(comp, hooks, python):
        done = ok(
            f"component: {comp.id}\nstatus: installed{_found(ctx, comp)}{_next_step(ctx)}",
            "installed",
        )
        done.mutated = True
        return done
    return err(
        "not_verified",
        f"The user says `{comp.id}` is installed, but the check does not find it yet "
        "(a new terminal or a restart is sometimes needed). Do not assume it works; say so in one plain sentence.",
    )


_IDS = sc.component_ids()
_ID_SCHEMA: dict = {"type": "string", "description": "A component id from the built-in list."}
if _IDS:
    _ID_SCHEMA["enum"] = list(_IDS)

SYSTEM_COMPONENT_TOOLS: tuple[FixTool, ...] = (
    FixTool(
        "install_system_component",
        "Install ONE system component from Tavotto's built-in, fixed list (never anything else): the Microsoft Visual C++ "
        "runtime on Windows (`vcredist_x64`) or Apple's Command Line Tools on macOS (`xcode_clt`). Use it when a build or "
        "an import fails because such a component is missing (a result with `needs_system_component`, an import error "
        "naming VCRUNTIME140 / MSVCP140, a missing C compiler on macOS; NOT `module_blocked_by_os_policy`) - NEVER try to install system components with "
        "run_command. The only argument is the `id`. The user is asked EVERY time in a prominent card (what, from where, "
        "why, and that the system will show its own authorization dialog); the operating system does the authorization, "
        "Tavotto never sees a password. On Windows the installer is downloaded from Microsoft, its digital signature is "
        "checked, and only then is it started with administrator rights; if the check fails it is deleted and not run. "
        "Returns `installed` (verified) or a closed error code. Components that are not offered here (`msvc_build_tools`, "
        "`c_compiler`, `python_headers`) go to ask_user_to_install.",
        obj({"id": _ID_SCHEMA}, ["id"]),
        install_system_component,
        tier="user_env",
        waits_for_user=True,
    ),
    FixTool(
        "ask_user_to_install",
        "Ask the user to install ONE system component themselves, from Tavotto's built-in list: `msvc_build_tools` "
        "(Windows C++ compiler), `c_compiler` and `python_headers` (Linux), or any listed component when "
        "install_system_component could not do it. The only argument is the `id`; the card text, the official link or "
        "the one command to run all come from the list - you cannot add words to it. Shows a card with why it is needed, the "
        "link or command, and two buttons (installed / not now). After 'installed' Tavotto checks for the component "
        "itself and returns `installed` or `not_verified`. Use it for a missing C/C++ compiler or Python headers "
        "(for example when a result says `needs_system_component`); never try to install them with run_command. "
        "In an R repair the only id is `r_runtime` (R itself, when no Rscript can be found); the result then names "
        "the Rscript it found.",
        obj({"id": _ID_SCHEMA}, ["id"]),
        ask_user_to_install,
        waits_for_user=True,
    ),
)
