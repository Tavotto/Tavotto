"""AI 修复工具箱的注册表（ADR 0149）。

一张 `REGISTRY`，两种接法共用：内置执行器经 `build_agent_tools(ctx)` 变成原生工具调用；CLI 经 MCP 的接法（D3）读同一张表。
D1 登记「看」「试」两组；D2a 加「改」组（change.py：装包 / 切执行方式 / 换 Python / 换环境 / 跑命令 / 转写 / 回滚，改动前自动打快照）；D2b 加「问与报」五个（`ask.py`：弹卡片等用户点，都是 waits_for_user）。
工具拿到注入的 `FixContext`，不 import app；每次调用写一行本地审计（`audit.py`，内容不落盘）。
"""

from __future__ import annotations

from .. import exectrace, fixmemory as _fixmemory, fixtelemetry as _fixtelemetry
from ..agent_runner.tools import Tool
from ..agent_runner.wires import ToolResult
from . import runreport as _runreport
from .ask import ASK_TOOLS
from .audit import AuditLog
from .base import (
    BLOCKED_CODES,
    FIX_SESSION_TIERS,
    READ_ONLY_OUTWARD,
    TIERS,
    FixContext,
    FixTool,
    drop_empty_optionals,
    offered,
)
from .candidate import CANDIDATE_TOOLS
from .change import CHANGE_TOOLS
from .command import COMMAND_TOOLS
from .importpath import IMPORT_PATH_TOOLS
from .link import LINK_TOOLS
from .observe import OBSERVE_TOOLS
from .packagecheck import PACKAGE_CHECK_TOOLS
from .readscope import scrub
from .reference import REFERENCE_TOOLS
from .rtools import R_TOOLS
from .syscomponents import SYSTEM_COMPONENT_TOOLS
from .trial import TRIAL_TOOLS

REGISTRY: dict[str, FixTool] = {
    t.name: t
    for t in (
        *OBSERVE_TOOLS,
        *PACKAGE_CHECK_TOOLS,
        *REFERENCE_TOOLS,
        *TRIAL_TOOLS,
        *CHANGE_TOOLS,
        *CANDIDATE_TOOLS,
        *LINK_TOOLS,
        *IMPORT_PATH_TOOLS,
        *COMMAND_TOOLS,
        *SYSTEM_COMPONENT_TOOLS,
        *R_TOOLS,
        *ASK_TOOLS,
    )
}


#: 修复进度的四步（界面的任务清单「找原因 → 动手修 → 运行验证 → 收尾」，用户 2026-11-25 拍板）：按工具所在的组归一步，
#: 不靠模型自己列计划。「问与报」里只有 `propose_fix`（说方案就是在动手修）与 `finish` 推进；`ask_user` / `pick_file` /
#: `prepare_diagnostics` 不推进（不在表里）。新加工具进了哪一组就自动归哪一步；`test_fix_stage_of_tool_covers_registry` 守着全覆盖。
FIX_STAGES: tuple[str, ...] = ("diagnose", "fix", "verify", "finish")
STAGE_OF_TOOL: dict[str, str] = {
    **{t.name: "diagnose" for t in (*OBSERVE_TOOLS, *PACKAGE_CHECK_TOOLS, *REFERENCE_TOOLS)},
    **{
        t.name: "fix"
        for t in (
            *CHANGE_TOOLS,
            *CANDIDATE_TOOLS,
            *LINK_TOOLS,
            *IMPORT_PATH_TOOLS,
            *COMMAND_TOOLS,
            *SYSTEM_COMPONENT_TOOLS,
        )
    },
    **{t.name: "verify" for t in TRIAL_TOOLS},
    "read_r_environment": "diagnose",
    "run_r_selftest": "verify",
    "install_r_packages": "fix",
    "set_r_runtime": "fix",
    "clear_r_install_lock": "fix",
    "propose_fix": "fix",
    "finish": "finish",
}
#: 不推进步骤的工具（只问用户 / 只整理说明）：与上表合起来正好是整张注册表
STAGE_NEUTRAL_TOOLS = frozenset({"ask_user", "pick_file", "prepare_diagnostics"})


def next_stage(cur: str | None, rnd: int, tool: str) -> tuple[str | None, int]:
    """工具开始时步骤怎么走（纯函数）：往后的步骤直接到；验证之后又动手修 = 下一轮（不把勾收回）；
    往前的其余情况（修着修着又看一眼文件、验证完又读日志）停在原步。认不出 / 中性的工具不动。"""
    st = STAGE_OF_TOOL.get(tool)
    if st is None:
        return cur, rnd
    if cur is None:
        return st, rnd
    if FIX_STAGES.index(st) > FIX_STAGES.index(cur):
        return st, rnd
    if st == "fix" and cur == "verify":
        return "fix", rnd + 1
    return cur, rnd


# 提示只点名本会话调得到的工具（ADR 0197 第 1 层）：注册表由这里交给 runreport，不让它反过来 import 本包（免得成环）
_runreport.TOOL_TIERS.update({name: t.tier for name, t in REGISTRY.items()})
# 「这台电脑上这样修好过」（ADR 0197 第 3 层·在线）：同样由包交给 runreport，runreport 不 import engine 的存储
_runreport.REPLAY = _fixmemory.replay_text

exectrace.register_vocabulary("tool", REGISTRY)
exectrace.register_vocabulary("tier", TIERS)


def _failed(name: str, code: str, message: str) -> ToolResult:
    return ToolResult("", name, message, is_error=True, code=code, summary=f"error: {code}")


def _approved_by(result: ToolResult, ctx: FixContext) -> str:
    if result.is_error and result.code in BLOCKED_CODES:
        return "blocked"
    return "user" if ctx.call_meta.get("approved_by") == "user" else "policy"


#: 会改变执行的档；其中报告 / 收尾类工具不算「尝试过修复」
CHANGE_TIERS = frozenset({"tavotto", "listed", "user_env"})
NOT_A_CHANGE = frozenset({"prepare_diagnostics", "rollback"})
#: 动手之前就拒绝的结果码：参数 / 档位 / 同意 / 环境 id / 无快照 / 无脚本——什么都没试
REFUSED_BEFORE_ACTING = frozenset(
    {
        "bad_arguments",
        "tier_not_allowed",
        "needs_approval",
        "env_unknown",
        "not_available",
        "snapshot_failed",
        "no_script",
        "run_arguments_sensitive",
        # verify_candidate_environment 动手之前的拒绝（不是候选 / 过期 / 过时 / 不适用 / 绕过它的别的工具）：什么都没试
        "not_a_candidate",
        "candidate_expired",
        "candidate_not_applicable",
        "candidate_stale",
        "candidate_environment",
        # set_run_environment 写之前的校验（ADR 0221 修订 §九-2）：被拒就什么都没写
        "run_env_bad_key",
        "run_env_denied_key",
        "run_env_credential_key",
        "run_env_bad_value",
        "run_env_bad_dir",
        "run_env_too_many",
        # write_launcher 写之前的校验（ADR 0194）：启动脚本不合格就什么都没写
        "launcher_syntax_error",
        "launcher_too_large",
        "launcher_not_text",
        "launcher_unsafe_dir",
    }
)


#: 修复经过（诊断包用）的上限：每条工具返回只留尾部这么多字符，整个会话最多这么多条（老的先丢）
TRANSCRIPT_ENTRY_CHARS = 2000
TRANSCRIPT_MAX_ENTRIES = 60


def _remember(ctx: FixContext, tool: str, result: ToolResult) -> None:
    """工具返回（已脱敏）进内存里的修复经过；只留尾部，条数有界。不抛。"""
    try:
        text = result.content if result.transcript_content is None else result.transcript_content
        text = text or ""
        if len(text) > TRANSCRIPT_ENTRY_CHARS:
            text = "…" + text[-TRANSCRIPT_ENTRY_CHARS:]
        ctx.transcript.append(
            {"step": ctx.step, "tool": tool, "code": result.code or "", "text": text}
        )
        del ctx.transcript[:-TRANSCRIPT_MAX_ENTRIES]
    except Exception:  # noqa: BLE001 - 记不下不影响工具调用
        pass


def _fix_made(tool: str, args: dict) -> tuple[str, dict] | None:
    """真做成的一次改动 → (种类, 真实参数)，供「记住修好的做法」（ADR 0197 第 3 层·在线）。只认四种能在别的项目复用的改动"""
    if tool == "set_run_arguments":
        return ("run_args", {"args": list(args.get("argv") or [])})
    if tool == "write_launcher":
        return ("launcher", {"text": args.get("code")})
    if tool == "link_data_file":
        return ("data_link", {"asked": args.get("requested"), "linked": args.get("chosen")})
    if tool == "switch_execution":
        return ("execution", {"mode": args.get("mode")})
    return None


def _same_slot(a: tuple[str, dict], b: tuple[str, dict]) -> bool:
    return a[0] == b[0]


def run_tool(
    tool: FixTool, ctx: FixContext, args: object, audit: AuditLog | None = None
) -> ToolResult:
    """所有接法共用的调用入口：档位检查 → handler → 脱敏 → 审计。不抛。

    执行追踪的 tool_call **只在这里记**（内置执行器与 CLI 经 MCP 都走这一个入口）：父层「等工具返回」不另记一次调用。"""
    raw_args = args
    ctx.step += 1
    ctx.call_meta = {}
    trace = getattr(ctx, "trace", None) or exectrace.NullTrace()
    span = trace.start_span(
        "tool_call",
        "tool",
        parent=getattr(ctx, "trace_parent", None),
        attributes={"tool": tool.name, "tier": tool.tier},
    )
    ctx.trace_tool_span = span
    if tool.tier not in ctx.allowed_tiers or not offered(tool.name, ctx):
        result = _failed(
            tool.name, "tier_not_allowed", "This tool is not available in this session."
        )
    elif not isinstance(args, dict):
        result = _failed(tool.name, "bad_arguments", "Arguments must be a JSON object.")
    else:
        # 审计记模型原样发来的（`raw_args`），handler 与后面的「记住做法」读去掉空可选值后的
        args = drop_empty_optionals(tool, args)
        changes_execution = (
            tool.tier in {"tavotto", "listed", "user_env", "outward"}
            and tool.name not in READ_ONLY_OUTWARD
        )
        if changes_execution:
            # Even a failed command/install can have made a partial change. A
            # previous application run must never certify that new state.
            ctx.verification = None
        try:
            result = tool.handler(ctx, args)
        except Exception as exc:  # noqa: BLE001 - 工具缺陷不抛出会话；只报类型名
            result = _failed(
                tool.name, "tool_crashed", f"The tool failed unexpectedly ({type(exc).__name__})."
            )
        finally:
            if changes_execution:
                from .. import depplan, projectenv

                # Arbitrary approved commands can touch any registered/current
                # environment. Retire facts and distribution indexes together.
                depplan.reset_cache()
                projectenv.reset_cache(ctx.project_root)
    if result.mutated:
        ctx.verification = None
    result.content = scrub(result.content)
    if result.transcript_content is not None:
        result.transcript_content = scrub(result.transcript_content)
    _remember(ctx, tool.name, result)
    _fixtelemetry.note_result(ctx, tool.name, result.code if result.is_error else "")
    ctx.trace_tool_span = None
    approved_by = _approved_by(result, ctx)
    if (
        tool.tier in CHANGE_TIERS
        and tool.name not in NOT_A_CHANGE
        and approved_by != "blocked"
        # 真改了（`mutated`），或真去做了而失败（装包失败之类）；「已经是这样，没改」与动手前的拒绝都不算（Codex #2053 P2）
        and (result.mutated or (result.is_error and result.code not in REFUSED_BEFORE_ACTING))
    ):
        ctx.changes_attempted += 1
        ctx.changes_since_try.append(tool.name)
    if result.mutated and not result.is_error and isinstance(args, dict):
        if tool.name == "rollback":
            # 回滚撤掉了快照之后的改动：哪些还生效说不准，宁可都不记（Codex #2100 P2）
            ctx.fixes_made.clear()
            ctx.fix_tools.clear()
        else:
            ctx.fix_tools.append(tool.name)
            made = _fix_made(tool.name, args)
            if made is not None and made[0] == "launcher" and isinstance(made[1].get("text"), str):
                ctx.fix_secrets |= _fixmemory.launcher_secrets(made[1]["text"])
                ctx.fix_risky = ctx.fix_risky or _fixmemory.launcher_is_risky(made[1]["text"])
            if made is not None:
                # 同一种改动后来又改了：只留最后一次（数据指认也只留最后一次——前缀规则会互相顶替，按请求路径分不清哪条
                # 还生效，Codex #2100 P2；少记一条只是少个参考，记错一条会把失效的做法当成「修好过」）
                ctx.fixes_made[:] = [f for f in ctx.fixes_made if _same_slot(f, made) is False] + [
                    made
                ]
    # 等用户的那张卡已经有了决定（批准 / 拒绝）：工具这一层与它的 user_wait 说同一句话（审计的 approved_by 不动）
    decided = getattr(ctx, "trace_wait_decision", None)
    ctx.trace_wait_decision = None
    # 被策略挡下的调用根本没执行——是护栏在工作，不是失败：记 cancelled（码照留），不当成「最早失败」（真实 Codex 验证发现）
    blocked = approved_by == "blocked"
    trace.end_span(
        span,
        exectrace.STATUS_CANCELLED
        if blocked
        else exectrace.STATUS_FAILED
        if result.is_error
        else exectrace.STATUS_OK,
        error_code=result.code if result.is_error else None,
        attributes={"approved_by": decided if decided and not blocked else approved_by},
    )
    if audit is not None:
        audit.record(
            session=ctx.session_id,
            step=ctx.step,
            tool=tool.name,
            tier=tool.tier,
            args=raw_args,
            approved_by=_approved_by(result, ctx),
            result={"ok": not result.is_error, "code": result.code, "summary": result.summary},
            snapshot=ctx.call_meta.get("snapshot"),
            approved_step=ctx.call_meta.get("approved_step"),
            sandbox=ctx.call_meta.get("sandbox"),
            command_tier=ctx.call_meta.get("command_tier"),
            attempt=ctx.call_meta.get("attempt"),
            known_issue=ctx.call_meta.get("known_issue"),
        )
    return result


def tools_for(ctx: FixContext) -> list[FixTool]:
    """本会话给模型的工具（注册表顺序）：R 修复会话只给 `R_SESSION_TOOLS`，Python 修复会话不给 R 工具。内置执行器与 CLI 经 MCP 同口径。"""
    return [t for t in REGISTRY.values() if offered(t.name, ctx)]


def build_agent_tools(ctx: FixContext, audit: AuditLog | None = None) -> list[Tool]:
    """注册表 → 内置执行器的工具（`agent_runner.tools.Tool`）。tier 随工具带上，但不会发给模型。"""
    audit = audit if audit is not None else AuditLog()
    tools: list[Tool] = []
    for ft in tools_for(ctx):

        def handler(args: dict, _ft: FixTool = ft) -> ToolResult:
            return run_tool(_ft, ctx, args, audit)

        tools.append(
            Tool(
                ft.name,
                ft.description,
                ft.schema,
                handler,
                tier=ft.tier,
                waits_for_user=ft.waits_for_user,
            )
        )
    return tools


__all__ = [
    "REGISTRY",
    "TIERS",
    "FIX_SESSION_TIERS",
    "AuditLog",
    "FixContext",
    "FixTool",
    "build_agent_tools",
    "tools_for",
    "run_tool",
]
