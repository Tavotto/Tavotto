"""AI 桥：让本机的编码 Agent CLI 非交互地深度修改 fig 脚本。

流程：快照脚本 → spawn CLI（cwd=figures 目录）→ stdout 逐行流式回调（SSE）→
进程结束后对比快照生成 unified diff。CLI 直接改动脚本文件；文件 watcher
随即作废渲染会话，前端重渲染即可看到效果——用户不满意可 revert 恢复快照。

**这里只管会话编排**（快照 / SSE / diff / revert / cancel / history）。
「支持哪些 Agent、怎么找到它、怎么拼命令行、输出怎么分类、装哪个 npm 包」
一律在 `engine/ai_agents.py` 的注册表里，本模块遍历它，不写
`if agent == "codex"` 这种分支。第三方接口的存取与注入在
`engine/ai_providers.py`；注入结果由本模块算好后交给适配器拼装。

纯标准库，Flask 父进程 import。
"""

from __future__ import annotations

import difflib
import functools
import hashlib
import json
import logging
import os
import re
import shlex
import shutil
import signal
import sqlite3
import stat
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import replace
from pathlib import Path

from . import (
    agentconfirm,
    ai_agents,
    ai_attachments,
    ai_connections,
    ai_history,
    ai_oauth,
    ai_providers,
    cli_failure,
    config,
    convertwrite,
    exectrace,
    fontuniform,
    hosted_ai,
    logsafe,
    managedcli,
    projectenv,
    scriptlock,
)
from .agent_runner import loop as agent_loop
from .agent_runner.tools import TOOL_NAMES as _RUNNER_TOOLS
from .agenttools import catalog as agenttools_catalog, ondemand as agenttools_ondemand
from .ai_agents import spawn_env as _spawn_env  # noqa: F401 — run() 与旧调用方仍认这个名字
from .runtime import (  # noqa: F401 — 重导出，历史调用方仍认这个名字
    CREATE_NEW_CONSOLE,
    CREATE_NO_WINDOW,
)

LOG = logging.getLogger("tavotto.ai")

SNAP_DIR = config.data_dir() / "cache" / "ai_snapshots"
TIMEOUT_S = 900  # 单次 AI 任务上限
#: 无输出看门狗：CLI 这么久没吐任何一行 → 推 `ai.stalled` 让界面说「没有动静」并给取消 / 重试。**只提示，不杀进程**
#: （慢慢思考的模型会被误杀）；总超时 `TIMEOUT_S` 不变。检查间隔 `STALL_POLL_S` 决定提示最迟晚到多久
STALL_AFTER_S = 120
STALL_POLL_S = 5.0
SNAP_KEEP = 20  # 快照保留的最近会话数（超龄的 revert 入口早已不可见）
SESSIONS: dict[str, dict] = {}


def _prune_snapshots(keep: int = SNAP_KEEP) -> int:
    """按 sidecar mtime 保留最近 keep 个会话的快照三件套（快照/sidecar/stderr）。"""
    try:
        sidecars = sorted(SNAP_DIR.glob("*.json"), key=lambda p: p.stat().st_mtime)
    except OSError:
        return 0
    removed = 0
    for side in sidecars[:-keep] if keep else sidecars:
        for p in SNAP_DIR.glob(f"{side.stem}*"):
            try:
                p.unlink()
                removed += 1
            except OSError:
                continue
    return removed


# ---------------------------------------------------------------------------
# 稳定错误码（app 层原样转成 JSON；前端按 code 出人话，后端不猜用户语言）
# ---------------------------------------------------------------------------
class AgentError(RuntimeError):
    """带稳定 code 的 Agent 操作失败。code 一旦发布不能改名。"""

    def __init__(self, code: str, params: dict | None = None, message: str = ""):
        super().__init__(message or code)
        self.code = code
        self.params = params or {}


#: `find_request` 的 status：请求登记过（已执行），但会话的历史记录被用户删掉了，结局不可知
REQUEST_HISTORY_DELETED = "history_deleted"
#: 请求被新指令取代（`supersedes` 的墓碑预留）：一定没执行，也不会再执行——不能提供同 rid 重发
REQUEST_SUPERSEDED = "superseded"


class DuplicateRequest(Exception):
    """同一个 `client_request_id` 已经登记过：不 spawn，调用方返回既有会话（幂等）。"""

    def __init__(self, sid: str):
        super().__init__(sid)
        self.sid = sid


#: 「这个请求线程里的 run() 已经 spawn 出了 CLI 进程」的标记（线程本地，Flask 每个请求一个线程）。路由包装层据此区分
#: spawn 之前的异常（可以安全地清掉账本行）和之后的（绝不能清：那条指令可能正在执行）
_SPAWN_MARK = threading.local()


def reset_spawn_mark() -> None:
    _SPAWN_MARK.started = False


def spawn_started() -> bool:
    return bool(getattr(_SPAWN_MARK, "started", False))


def _finish_on_demand(sess: dict) -> None:
    """脚本改动落定之后、`ai.done` 之前：做按需取工具记下的事（建议卡）。"""
    od_context = sess.get("od_context")
    if od_context is not None and sess["status"] == "done":
        od_context.finish(sess["finishing"])


#: 任务结局上「脚本没动，但做了别的」的事实（实时事件与历史行同名；`exports` 带内容，其余是真假）
_SIDE_EFFECTS = ("layout_written", "run_settings_written", "exports", "outward")


def _task_clock(sid: str):
    """任务时限用的时钟：等用户点确认卡的时间不走字。Task Core 的期限与无输出提示共用这一份。"""
    return lambda: time.monotonic() - agentconfirm.waited(sid)


def _confirm_card(sess: dict, emit, card_request) -> tuple:
    """挂出确认卡、等用户点；同意了才执行。超时 / 拒绝 / 取消 / 内容变了一律不执行（回给模型的话写明什么都没发生）。"""
    card, sid = card_request.card, sess["id"]
    card.session, card.owner = sid, sess["card_owner"]
    card.project = sess.get("card_project", "")
    # 用户在本任务里拒过的同一份内容不再弹卡：直接把「用户已拒绝」回给模型
    content = json.dumps(
        [card.kind, card.view, card.private, (card.figure or {}).get("object_id")],
        sort_keys=True,
        ensure_ascii=False,
    )
    declined = sess.setdefault("declined_cards", set())
    if content in declined:
        error = f"The user already declined this. {card_request.nothing} Do not ask again."
        code = agentconfirm.DECLINED
        return False, json.dumps({"code": code, "error": error}), code
    proc = sess["proc"]
    outcome = agentconfirm.ask(
        card,
        alive=lambda: sess["status"] == "running" and proc.poll() is None,
        # 事件只是「再读一次」的提示；收起时带上结局，界面据此写「没有等到确认」
        notify=lambda _card: emit(
            "ai.confirm",
            {
                "session": sid,
                "cardKind": card.kind,
                **({"outcome": card.outcome} if card.done.is_set() else {}),
            },
        ),
    )
    if outcome == agentconfirm.APPROVED:
        return card_request.execute(card)
    if outcome == agentconfirm.DECLINED:
        declined.add(content)
    nothing = card_request.nothing
    said = {
        agentconfirm.DECLINED: f"The user declined. {nothing}",
        agentconfirm.EXPIRED: f"No confirmation was given. {nothing}",
        agentconfirm.CHANGED: f"The content changed while waiting. {nothing}",
        agentconfirm.FAILED: f"The card could not be prepared ({card.failure}). {nothing}",
    }.get(outcome, f"The task was cancelled. {nothing}")
    return False, json.dumps({"code": outcome, "error": said}), outcome


def _ledger_write(what: str, sid: str, write, *, retry: bool = True) -> BaseException | None:
    """收尾类写库（终态之外的）：锁忙有界重试；仍不成**不抛**。`retry=False`（停止 / 退出软件，用户在等）只试一次，
    最终状态由随后的终态记录（含补记）收口。回失败原因（记上了回 None）。"""
    try:
        if retry:
            ai_history.retry_busy(write)
        else:
            write()
    except (sqlite3.Error, OSError) as exc:
        LOG.error("AI 会话%s没能写进历史库（session %s）: %s", what, sid, exc)
        return exc
    return None


def _finish_session(
    sess: dict, *, error: str | None = None, task_result: dict | None = None
) -> None:
    """**终态字段的唯一写入点**：`SESSION_TERMINAL_FIELDS` 里的那一组同时落到内存会话和历史库，再置 `final`。
    `get()` 优先返回内存会话、重启后的合并路径整体以历史库为准——两边分叉（比如异常分支只把 error 写进历史库）会让对账拿到
    `final: true` 但没有 error 的快照，恢复后的失败提示就是空白的。清单只有一份：这里按它写、`get()` 按它读。"""
    agentconfirm.forget(str(sess.get("id") or ""))
    od_context = sess.pop("od_context", None)
    if od_context is not None:
        try:
            od_context.close()
        except Exception:  # noqa: BLE001 —— 收临时 worker 失败不许拖住终态
            LOG.exception("收掉按需取工具的上下文失败（session %s）", sess.get("id"))
        # 运行设置动过（任务成败、取消都一样）：告诉画布重建。脚本没变，走脚本刷新会被 watcher 的签名去重吞掉
        if od_context.run_settings_dirty and od_context.settings_changed is not None:
            try:
                od_context.settings_changed()
            except Exception:  # noqa: BLE001 —— 通知失败不许拖住终态
                LOG.warning(
                    "运行设置改动后通知画布失败（session %s）", sess.get("id"), exc_info=True
                )
    # 只改了排版、脚本没动的任务不能说成「没有改动」：事实记在任务结局上（实时）与历史行上（重开 / 任务历史）
    layout_written = od_context is not None and od_context.layout_writes > 0
    if layout_written and isinstance(sess.get("task"), dict):
        sess["task"] = {**sess["task"], "layout_written": True}
    run_settings_written = od_context is not None and bool(
        od_context.run_writes - od_context.env_writes
    )
    if run_settings_written and isinstance(sess.get("task"), dict):
        sess["task"] = {**sess["task"], "run_settings_written": True}
    # 导出过文件同理：界面要说得出导出了什么、在哪里，不靠模型的回话
    exports = list(od_context.exports) if od_context is not None else []
    if exports and isinstance(sess.get("task"), dict):
        sess["task"] = {**sess["task"], "exports": exports}
    # 确认卡做成的对外动作与环境变量：只记做成了的。任务失败 / 超时 / 被停止也照记（否则用户会再发一遍），
    # 所以没有 TAF 任务结局的会话也补一个只带它的 `task`
    outward = list(od_context.outward) if od_context is not None else []
    if outward:
        sess["task"] = {**(sess.get("task") or {}), "outward": outward}
    if error is not None:
        sess["error"] = error
    for k in SESSION_TERMINAL_FIELDS:
        sess.setdefault(k, None)  # 内存会话上一定带齐清单里的每个键
    sess["rev"] = None  # 记上了才有版本号：没记上不冒充（客户端对账只认历史库里的 rev）

    ended_ms = int(time.time() * 1000)

    def write_end() -> None:
        # 终态事实的版本号：随 `ai.done` 给出，客户端据此对账（#1115）。`status` 现读：补记之前可能已经被回滚
        sess["rev"] = ai_history.record_end(
            sess["id"],
            sess["status"],
            diff=sess["diff"] or "",
            changed=bool(sess["changed"]),
            error=sess["error"],
            transcript=sess["transcript"] or [],
            refresh=sess["refresh"],
            task_result=task_result,
            layout_written=layout_written,
            run_settings_written=run_settings_written,
            exports=exports,
            outward=outward,
            ended_ms=ended_ms,
        )

    ai_history.record_end_or_defer(sess["id"], write_end)
    if (
        sess["status"] != "cancelled"
    ):  # 被意图取消的由执行入口记 `ok`（两者会竞态）；这里只收"意图到得太晚"的
        _ledger_write(  # 结果与终态一致，不悬挂
            "取消结果",
            sess["id"],
            lambda: ai_history.record_cancel_result(sess["id"], "finished"),
        )
    # 结束时刻：详情的 `ended_ms`（#1098 单独合入时前端靠它判 cancelled 快照是不是终态；这里与 `final` 同时置位）
    convertwrite.close(str(sess.get("id") or ""))  # 代写工具的令牌随会话终态失效
    ai_attachments.remove_session(
        str(sess.get("id") or "")
    )  # 旧路径的参考图随会话收尾删（候选里的随候选清理）
    sess["ended_ms"] = ended_ms
    sess["final"] = True
    _trace_settle_session(sess, task_result)


# ---------------------------------------------------------------- 执行追踪（ADR 0151；只观察，永不抛）

exectrace.register_vocabulary(
    "agent", [a.id for a in ai_agents.AGENT_REGISTRY] + [ai_agents.BUILTIN_ID]
)
exectrace.register_vocabulary("tool", _RUNNER_TOOLS)
# 按需取的工具名与组名也是静态注册表（目录里登记的）：追踪里只出现这些，不出现模型或用户给的字符串
exectrace.register_vocabulary(
    "tool", [s.wire_name for s in agenttools_catalog.CATALOG if s.on_demand]
)
exectrace.register_vocabulary("tool_group", sorted(agenttools_catalog.GROUPS))
# 按需取的工具不在执行器的默认清单里，名字从目录取（`tool_requested` 事件的 `tool` 属性）
exectrace.register_vocabulary(
    "tool", sorted(s.name for s in agenttools_catalog.CATALOG if s.on_demand)
)
exectrace.register_vocabulary("refresh", ("pending", "ok", "failed", "skipped", "not_wired"))
exectrace.register_vocabulary("cli_event", ai_agents.CLI_EVENT_TYPES)
exectrace.register_vocabulary("cli_item", ai_agents.CLI_ITEM_TYPES)
exectrace.register_vocabulary("endpoint_kind", ai_agents.ENDPOINT_KINDS)
exectrace.register_vocabulary("sandbox_mode", ai_agents.SANDBOX_MODES)

#: `CliRunFacts.snapshot()` 的键 → `agent_run` span 的 attributes 键（登记在 `exectrace.ATTRIBUTES`）
_CLI_FACT_ATTRS = {
    **{
        k: f"cli_{k}"
        for k in (
            "events",
            "commands",
            "commands_failed",
            "commands_declined",
            "commands_open",
            "file_changes",
            "file_changes_failed",
            "files_inside",
            "files_outside",
            "reasoning",
            "messages",
            "errors",
            "turns_failed",
            "target_touched",
            "target_on_disk",
            "target_bytes",
            "target_tool_ok",
            "first_event_ms",
            "max_gap_ms",
            "idle_end_ms",
            "last_event",
            "last_item",
        )
    },
    "endpoint": "endpoint_kind",
    "sandbox_mode": "cli_sandbox_mode",
    "fail_status": "cli_fail_status",
}


def _cli_fact_attributes(facts: dict | None) -> dict:
    """运行事实 → span attributes（`first_event_ms` 为 None = 一个事件都没收到，不写这一键）。"""
    if not facts:
        return {}
    return {attr: facts[k] for k, attr in _CLI_FACT_ATTRS.items() if facts.get(k) is not None}


#: 会话 status → 根 Trace 的终局（Agent 退出、文件变了、刷新、任务结局四件事分开记在根的 attributes 上）
_TRACE_END = {
    "done": exectrace.STATUS_OK,
    "failed": exectrace.STATUS_FAILED,
    "cancelled": exectrace.STATUS_CANCELLED,
    "timeout": exectrace.STATUS_TIMEOUT,
    "interrupted": exectrace.STATUS_INTERRUPTED,
}


def _spend_cap(task_hooks: dict | None, endpoint: dict | None) -> int | None:
    """调用方（`task_hooks["spend_cap_micro"]`）给的本次花费上限（人民币微元）。**只对内置 AI 连接生效**：
    别的连接网关不结算、没有人民币可言，一律忽略。非法值（负数 / 布尔 / 非整数）= 不设。"""
    cap = (task_hooks or {}).get("spend_cap_micro")
    if isinstance(cap, bool) or not isinstance(cap, int) or cap < 0:
        return None
    return cap if hosted_ai.is_hosted(endpoint) else None


def _note_spend(sess: dict, line: str, endpoint: dict | None) -> None:
    """执行器 `usage` 事件 → 本会话的结算累计。内置 AI 连接下某轮没回结算（`charged_micro` 缺失）= 花费未知。"""
    try:
        if '"usage"' not in line or not line.startswith("{") or not hosted_ai.is_hosted(endpoint):
            return
        ev = json.loads(line)
        if not isinstance(ev, dict) or ev.get("type") != "usage":
            return
        charged = ev.get("charged_micro")
        spend = sess["spend"]
        if isinstance(charged, int) and not isinstance(charged, bool) and charged >= 0:
            spend["micro"] += charged
        else:
            spend["unknown"] = True
    except Exception:  # noqa: BLE001 —— 观察失败不影响会话
        pass


def _parse_tool_request(line: str) -> dict | None:
    """runner stdout 的一行是不是 `tool_request`（严格 JSON 解析：模型文字里恰好含这几个字不算）。"""
    try:
        msg = json.loads(line)
    except ValueError:
        return None
    return msg if isinstance(msg, dict) and msg.get("type") == "tool_request" else None


def _trace_runner_event(trace, parent, line: str, model, endpoint) -> None:
    """内置执行器 stdout 的一行结构化事件 → 模型请求 / 工具调用观察。CLI 的原始文本一个字都不进 Trace。"""
    try:
        if not line.startswith("{"):
            return
        ev = json.loads(line)
        kind = ev.get("type") if isinstance(ev, dict) else None
        if kind == "usage":
            from . import ai_pricing

            usage = ai_pricing.usage_with_cost(ev, endpoint, model)
            trace.reported(
                "model_request",
                "model",
                exectrace.STATUS_OK if ev.get("ok", True) else exectrace.STATUS_FAILED,
                duration_ms=ev.get("ms"),
                parent=parent,
                attempt=1,
                error_code=None if ev.get("ok", True) else "model_request_failed",
                attributes=ai_pricing.model_attributes(endpoint, model),
                usage=usage,
            )
        elif kind == "tool":
            # 工具结束才有这一行、没有开始时刻：零宽观察点，不推算区间
            trace.point(
                "tool_call",
                "tool",
                exectrace.STATUS_OK if ev.get("ok") else exectrace.STATUS_FAILED,
                parent=parent,
                error_code=None if ev.get("ok") else "tool_failed",
                attributes={"tool": ev.get("name")},
            )
    except Exception:  # noqa: BLE001 —— 观察失败不影响会话
        pass


_RUNNER_STDERR_CODE = re.compile(r"^agent_runner: ([a-z_]{1,32})(?: |$)", re.M)

#: 「这一项没有事实」的占位。也要经 `logsafe.known` 放行，否则 `-` 在诊断包里会被哈希
_NO_FACT = frozenset({"-"})


def _code(value: object, allowed) -> object:
    """闭集码 → `logsafe.known` 明文；缺省 → `-`；集合外的值原样交回（诊断包里照样哈希，app.log 里是原值）。"""
    if not value:
        return logsafe.known("-", _NO_FACT)
    return logsafe.known(value, allowed)


def _codes(values: list, allowed) -> object:
    """一组码：全在 `allowed` 里 → 明文；有一个不在 → 整组以逗号拼成普通字符串（诊断包里哈希）；空 → `-`。"""
    if not values:
        return logsafe.known("-", _NO_FACT)
    shown = logsafe.known_each(values, allowed)
    return shown if shown is not values else ",".join(str(v) for v in values)


def _stderr_facts(sid: str) -> tuple[int | None, object]:
    """内置执行器 stderr 的事实：字节数与 `agent_runner: <词>` 的第一个词（诊断函数只写短码）。
    有字节却没有短码 = 解释器级崩溃（traceback），其内容含路径，不进日志。"""
    try:
        data = (SNAP_DIR / f"{sid}.stderr.log").read_bytes()
    except OSError:
        return None, _code("", _NO_FACT)
    if not data:
        return None, _code("", _NO_FACT)
    text = data[-65536:].decode("utf-8", errors="replace")
    codes = []
    for code in _RUNNER_STDERR_CODE.findall(text):
        if code not in codes:
            codes.append(code)
    return len(data), _codes(codes[:4], agent_loop.STDERR_CODES)


def _end_facts(sess: dict, proc, sid: str, builtin: bool) -> tuple:
    """「AI 会话结束」那行日志的失败事实，**逐项**返回（日志模板是固定字面量，每项是独立参数）：
    `(exit, runner, runner_detail, unmet, unmet_reasons, stderr_bytes, stderr_codes)`。

    诊断包只明文放行数字与 `logsafe.known*` 过的值，所以码类事实都经源码里的闭集常量放行
    （`agent_loop.DONE_REASONS` 同源的 `ai_agents.RUNNER_ERRORS` / `exectrace.RUNNER_DETAILS` /
    `ai_tasks.UNMET_*` / `agent_loop.STDERR_CODES`）；集合外的值（自由文本 / 路径 / 新增未登记的码）
    不会明文出门。缺省的字符串槽位是 `-`，数字槽位是 None。
    `unmet` / `unmet_reasons` 按同样的顺序一一对应（`约束`、`原因`）。"""
    from . import ai_tasks  # 惰性：与本模块其它处一致（ai_tasks 依赖面大，不在 import 期拉进来）

    code = getattr(proc, "returncode", None)
    runner = detail = None
    if builtin:
        runner = sess.get("runner_error")
        if runner:
            detail = sess.get("runner_detail")
        elif isinstance(code, int) and code != 0 and sess.get("status") == "failed":
            runner = "no_done_event"
    unmet = [u for u in ((sess.get("task") or {}).get("unmet") or [])[:6] if isinstance(u, dict)]
    size, stderr_codes = (
        _stderr_facts(sid)
        if builtin and sess.get("status") == "failed"
        else (None, _code("", _NO_FACT))
    )
    return (
        code if isinstance(code, int) else None,
        _code(runner, ai_agents.RUNNER_ERRORS),
        _code(detail, exectrace.RUNNER_DETAILS),
        _codes([str(u.get("constraint_id") or "") for u in unmet], ai_tasks.UNMET_CONSTRAINT_IDS),
        _codes([str(u.get("reason_code") or "") for u in unmet], ai_tasks.UNMET_REASON_CODES),
        size,
        stderr_codes,
    )


def _is_relay(endpoint: dict | None) -> bool:
    """这次会话是不是走第三方中转：记录里写了 base_url 才算（官方登录没有）。只返回布尔，不碰地址本身。"""
    return bool(endpoint and str(endpoint.get("base_url") or "").strip())


def _run_facts(agent: str, cwd: str, cand, script: str):
    """该 Agent 的运行事实累计器（没有就 None）。目标名只取文件名，用于判「改到过目标文件」。"""
    adapter = ai_agents.get_agent(agent)
    if adapter is None:
        return None
    target = cand.target_name if cand is not None else Path(script).name
    return adapter.run_facts(str(cwd or ""), target)


def _cli_log_facts(sess: dict) -> tuple:
    """「AI 会话结束」日志里 CLI 运行事实的部分，**逐项**返回（与模板里 `cli_events=` … `endpoint=` 一一对应，共 22 项）。
    数字 / 布尔 / None 本来就明文；两个事件类别与接口类别经 `logsafe.known` 对 `ai_agents.CLI_*` 常量集合放行。
    没有事实（内置执行器 / 没起 CLI）→ 数字槽位是 None、码槽位是 `-`。"""
    f = ai_agents.merge_run_facts(sess.get("cli_runs") or [])
    if f is None:
        dash = _code("", _NO_FACT)
        return (None,) * 13 + (dash, dash, None, None, None, dash, None, dash, None)
    return (
        f["events"],
        f["commands"],
        f["commands_failed"],
        f["commands_declined"],
        f["commands_open"],
        f["file_changes"],
        f["files_inside"],
        f["files_outside"],
        f["target_touched"],
        f.get("target_on_disk"),
        f.get("target_bytes"),
        f["errors"],
        f["turns_failed"],
        _code(f["last_event"], ai_agents.CLI_EVENT_TYPES),
        _code(f["last_item"], ai_agents.CLI_ITEM_TYPES),
        f["first_event_ms"],
        f["max_gap_ms"],
        f["idle_end_ms"],
        _code(f["endpoint"], ai_agents.ENDPOINT_KINDS),
        f.get("target_tool_ok"),  # 仅转换会话的 Codex 有；其余 None
        _code(f.get("sandbox_mode"), ai_agents.SANDBOX_MODES),
        f.get("fail_status"),  # 三位 HTTP 状态码（Codex 自拼前缀里取的数字），没有就 None
    )


def _trace_agent_exit(trace, span, sess: dict, proc, facts: dict | None = None) -> None:
    try:
        status = sess.get("status")
        extra = _cli_fact_attributes(facts)
        if status in ("cancelled", "timeout"):
            trace.end_span(span, status, attributes=extra or None)
        elif proc.returncode == 0:
            trace.end_span(span, exectrace.STATUS_OK, attributes={"exit_ok": True, **extra})
        else:
            trace.end_span(
                span,
                exectrace.STATUS_FAILED,
                error_code=sess.get("runner_error") or "agent_exit_nonzero",
                attributes={
                    "exit_ok": False,
                    **extra,
                    **(
                        {"runner_detail": sess["runner_detail"]}
                        if sess.get("runner_detail")
                        else {}
                    ),
                    **(
                        {"failure_category": sess["failure_category"]}
                        if sess.get("failure_category")
                        else {}
                    ),
                },
            )
    except Exception:  # noqa: BLE001
        pass


def _trace_settle_session(sess: dict, task_result: dict | None) -> None:
    """终态唯一写入点上冻结 Trace：根的终局随会话 status；文件变没变、刷新结局、任务结局各记一条，不合并。"""
    try:
        trace = sess.get("trace")
        if trace is None:
            return
        outcome = (task_result or {}).get("outcome")
        error = sess.get("error")
        code = None
        if sess["status"] == "failed":
            code = (task_result or {}).get("error") or (
                "ai_session_error" if error else "ai_failed"
            )
        trace.finish(
            _TRACE_END.get(sess["status"], exectrace.STATUS_UNKNOWN),
            error_code=code,
            attributes={
                "changed": bool(sess.get("changed")),
                "refresh": (sess.get("refresh") or {}).get("status"),
                **({"outcome": outcome} if outcome else {}),
            },
        )
    except Exception:  # noqa: BLE001
        pass


def _drop_attempt_files(sid: str, snap: Path, cand=None) -> None:
    """这次尝试没有真正起任务（被拒绝）：清掉为它备好的快照 / sidecar / 日志（TAF：连同候选目录），不留半成品。"""
    convertwrite.close(sid)
    ai_attachments.remove_session(sid)
    for leftover in (snap, SNAP_DIR / f"{sid}.json", SNAP_DIR / f"{sid}.stderr.log"):
        try:
            leftover.unlink()
        except OSError:
            pass
    if cand is not None:
        _remove_cand(cand)


def _remove_cand(cand) -> None:
    """删候选目录（改图候选与转换候选各有自己的根，删除都限定在各自的根之内）。"""
    from . import ai_convert, ai_figure_edit

    if isinstance(cand, ai_convert.ConvertCandidate):
        ai_convert.remove_dir(cand.dir)
    else:
        ai_figure_edit.remove_candidate(cand.dir)


def _release_cand(cand) -> None:
    """会话收尾：转换候选通过检查则留存待采用，其余删除。"""
    from . import ai_convert

    if isinstance(cand, ai_convert.ConvertCandidate):
        ai_convert.release(cand)
    elif getattr(cand, "hold", None) is None and not cand.extras.get("resume_sid"):
        _remove_cand(cand)


def _taf_enabled() -> bool:
    """TAF 改图（ADR 0138 Phase 3）的实验开关。开关关着时 `ai_figure_edit` 只被 import 来读这个布尔值，旧路径逐字不变。"""
    from . import ai_figure_edit

    return ai_figure_edit.enabled()


def find_request(project: str, client_request_id: str) -> dict | None:
    """这个项目里这个请求 id 对应的会话摘要 `{session, status, changed, script}`，没有返回 None。

    先看内存（刚起、还没落库的也在），再看历史库（后端重启后）。**按项目隔离**：主语是
    (项目, 请求 id)，不是请求 id 本身。"""
    project = str(Path(project).resolve())
    for sess in list(SESSIONS.values()):
        if sess.get("client_request_id") == client_request_id and sess.get("project") == project:
            return {
                "session": sess["id"],
                "status": sess["status"],
                "changed": bool(sess.get("changed")),
                "script": sess["script"],
            }
    hist = ai_history.find_by_request(project, client_request_id)
    if hist is None:
        # 历史行没了（用户删了任务历史）不等于没执行过：幂等账本是独立的一份。
        # 命中就明说「执行过、记录已删」——前端据此不再放开重发
        rec = ai_history.find_request_record(project, client_request_id)
        if rec is None:
            return None
        if rec["session"] == ai_history.SUPERSEDED:
            return {"session": "", "status": REQUEST_SUPERSEDED, "changed": False, "script": None}
        return {
            "session": rec["session"],
            "status": REQUEST_HISTORY_DELETED,
            "changed": False,
            "script": None,
        }
    return {
        "session": hist["id"],
        "status": hist["status"],
        "changed": hist["changed"],
        "script": hist["script"],
    }


def require_agent(agent_id: str) -> ai_agents.AgentDefinition:
    """按 id 取适配器；**未知 id 一律当场拒绝**，绝不继续往下传。

    这是「不把请求体里的字符串拼进命令行」的那道闸：安装包名、可执行文件、
    第三方接口全部只从适配器上取，请求体只提供一个必须命中注册表的 id。
    """
    agent = ai_agents.get_agent(agent_id)
    if agent is None:
        raise AgentError("ai_agent_unknown", {"agent": agent_id})
    return agent


# ---------------------------------------------------------------------------
# 能力探测
# ---------------------------------------------------------------------------
_CAPS_CACHE: dict = {}
#: 缓存代数。每次 invalidate / refresh 加一；一次探测只有在它**起跑时**的代数
#: 仍是当前代数时才写回缓存——诊断接口超预算后留在后台的那次探测（#512）
#: 读的是改设置之前的快照，跑完不许把旧结论盖回去。
_CAPS_GEN = 0
_CAPS_LOCK = threading.Lock()

#: 界面状态机的六个值。语义见 docs/adr/0015。
STATES = ("ready", "installed", "needs_auth", "broken", "not_installed", "disabled")


def _state(
    installed: bool, enabled: bool, res: ai_agents.Resolution, endpoint_backed: bool = False
) -> str:
    """把探测结论收敛成界面状态。

    「没装」不是错误，「装了但起不来」才是——两者必须分开说：前者的下一步是
    去装，后者的下一步是修（或改用另一个候选）。登录状态查不准时一律说
    「已安装」，**绝不为了让那一行变绿而偷偷发一个真实 Prompt**。

    `endpoint_backed` = 第三方接口**真的接管了这次调用**（`spawn_overrides`
    确实产出了参数或环境变量）。这时 CLI 自己的登录态**与能不能派活无关**
    ——注入那套凭据的全部意义就是让 CLI 不必用官方登录跑起来。判据的主语
    是「这次运行会不会成」，不是「这个 CLI 登没登录过」；把后者当成前者，
    表现是「配好了 DeepSeek 的用户发现 Codex 从选择器里整个消失了」。
    就绪检查的原始结论仍然照实记在 diagnostics 里，只是不再当闸。
    """
    if not installed:
        return "broken" if res.broken_path else "not_installed"
    if not enabled:
        return "disabled"
    if res.readiness.state == "ready":
        return "ready"
    if res.readiness.state == "needs_auth" and not endpoint_backed:
        return "needs_auth"
    return "installed"


def _effective_enabled(saved: dict, installed: bool) -> bool:
    """`enabled` 是三态：没表过态 = 跟着「装没装」走。

    用户从没动过开关时，装上了就该能用（不该逼他先去设置里打开一次）；
    **明确关过就一直关着**，下次探测成功也不自动翻回来。
    """
    stored = saved.get("enabled")
    return bool(stored) if isinstance(stored, bool) else installed


def _agent_caps(agent: ai_agents.AgentDefinition, saved: dict, npm_available: bool) -> dict:
    res = ai_agents.resolve(agent)
    installed = res.argv is not None
    enabled = _effective_enabled(saved, installed)
    login_spec = agent.login_spec()

    caps = agent.model_capabilities() if installed else ai_agents.ModelCapabilities()
    models = list(caps.models)
    default_model = caps.default_model
    details = list(caps.model_details)

    endpoint = None
    endpoint_backed = False
    models_overridden = False
    if installed and agent.endpoint_family:
        endpoint = ai_providers.resolve(agent.id)
        if endpoint and endpoint.get("models"):
            # 接了第三方接口时改用该接口自己填的模型清单（网关认的模型名与
            # 官方无关）
            models = list(endpoint["models"])
            default_model = endpoint.get("default_model") or models[0]
            # 网关的模型名与官方目录无关：不带官方的显示名 / 档位
            details = []
            models_overridden = True
        # 「算不算真的接管了」**问注入方自己**，不在这里另写一份判据：
        # codex 侧 base_url 为空时 spawn_overrides 其实一个字节都不注入，
        # 那种情况 CLI 自己的登录态仍然算数。两份规则迟早分叉，而分叉的
        # 表现是「界面说可用、一跑就报未登录」。
        args, env = ai_providers.spawn_overrides(agent.id, endpoint)
        endpoint_backed = bool(args or env)

    state = _state(installed, enabled, res, endpoint_backed)
    # 档位只认官方目录的 Agent（Claude）：网关接管时不暴露档位
    # 没有任何可选档位（如 Claude 读不到模型目录）就不宣称能选档位
    effort_ok = (
        agent.supports_effort_selection
        and bool(caps.efforts)
        and not (agent.effort_official_only and (endpoint_backed or models_overridden))
    )

    info: dict = {
        "id": agent.id,
        "display_name": agent.display_name,
        "icon_key": agent.icon_key,
        "state": state,
        "installed": installed,
        "enabled": enabled,
        # 「能不能真的派活给它」——界面据此过滤选择器，后端 run 也照这条判。
        "usable": enabled and installed and state in ("ready", "installed"),
        "version": res.version,
        "executable_path": res.path,
        "path_override": str(saved["path_override"]) if saved.get("path_override") else None,
        "detection_source": res.source,
        "models": models,
        "default_model": default_model,
        # 加字段（ADR 0175）：确定只吃文字、看不了参考图的型号；没有就不出这个键，判不出的不列
        **({"no_vision": nv} if (nv := ai_attachments.text_only_models(models)) else {}),
        # 加字段：与 models 并行的型号详情（显示名 / 说明 / 每型号自己的强度档位）
        "model_details": [
            {
                "id": d.id,
                "display_name": d.display_name,
                "description": d.description,
                "efforts": list(d.efforts),
                # 加字段：True = 目录明确给了该型号（efforts 空 = 明确无档位）；False = 未知
                "efforts_known": d.efforts_known,
                "default_effort": d.default_effort,
            }
            for d in details
        ],
        "efforts": list(caps.efforts) if effort_ok else [],
        "default_effort": caps.default_effort if effort_ok else None,
        "endpoint": ai_providers.public(endpoint) if endpoint else None,
        # 加字段：模型清单来自比这份 CLI 新的版本（新型号可能用不了）时给出怎么更新；否则 None
        "cli_update": (
            None
            if not installed or endpoint_backed or models_overridden
            else cli_update_plan(agent, res)
        ),
        "active_endpoint_id": (ai_providers.active_id(agent.id) if agent.endpoint_family else None),
        "features": {
            "third_party_endpoints": bool(agent.endpoint_family),
            "model_selection": agent.supports_model_selection,
            "effort_selection": effort_ok,
            "wire_api_selection": agent.supports_wire_api,
            "readiness_probe": agent.supports_readiness_probe,
            "login": login_spec is not None,
        },
        # 登录按钮上的账号名（「登录 ChatGPT」）；不支持登录 = null
        "login_account": login_spec.account if login_spec else None,
        # 诊断（详情页的折叠区）：找过哪儿、第一个坏候选、就绪检查的结论。
        # **`argv` 不在这里**——前端没有消费者，那就不公开。
        "diagnostics": {
            "searched": list(res.searched),
            "broken_path": res.broken_path,
            "readiness": res.readiness.state,
            "readiness_detail": res.readiness.detail,
        },
    }
    if agent.install_spec:
        info["install"] = {
            "method": agent.install_spec.method,
            "package": agent.install_spec.package,
            # 托管安装（`managedcli`）不需要 npm：这个平台上有锁定的官方包就一定能装
            "managed": managedcli.offered(agent.id),
            "available": npm_available or managedcli.offered(agent.id),
            **install_status(agent.id),
        }
    return info


def capabilities(refresh: bool = False) -> dict:
    """实测本机每个已注册 Agent：安装 / 版本 / 就绪 / 模型 / 推理强度。

    遍历 `ai_agents.AGENT_REGISTRY`，一条硬编码分支都没有——加第四个 Agent
    只需要往注册表里放一个适配器。模型与推理强度由适配器各自声明（两家能力
    不同构：claude CLI 不暴露推理强度开关，就不给这一档）。
    """
    global _CAPS_CACHE, _CAPS_GEN
    with _CAPS_LOCK:
        if refresh:
            # refresh = 真的重新探测。解析缓存不清的话，改完自定义路径或点
            # 「重新检测」拿到的仍是上一次的结论——新路径根本没被 --version
            # 验过，界面于是一直说「未检测到」（issue #89 的另一半）。
            _CAPS_GEN += 1
            ai_agents.clear_cache()
        elif _CAPS_CACHE:
            return _CAPS_CACHE
        gen = _CAPS_GEN
    saved = config.ai_agent_settings()
    npm_available = _npm_argv() is not None
    agent_infos = [_agent_caps(a, saved.get(a.id) or {}, npm_available) for a in ai_agents.agents()]
    infos_by_id = {a["id"]: a for a in agent_infos}
    caps = {
        # 旧字段：只有两家 CLI。内置执行器**不在这里**（旧前端会把它当一个执行器显示），它只经 connections 的 route 体现
        "agents": agent_infos,
        # 「连接」视图（接口约定 2026-10-24）：厂商目录 / 已连接的连接 / 排序提示
        "vendors": ai_connections.vendors(infos_by_id),
        "connections": ai_connections.connections(infos_by_id),
        "locale_region": ai_connections.locale_region(),
        "endpoints": [ai_providers.public(p) for p in ai_providers.list_providers()],
        "presets": ai_providers.PRESETS,
        # 账号登录（设备码 OAuth）：没有 Tavotto 自己的 client_id 的厂商 oauth_available=false → 界面不出现入口
        "oauth": ai_oauth.available(),
        "checked_at_ms": int(time.time() * 1000),
    }
    with _CAPS_LOCK:
        # 起跑之后有人 invalidate / refresh 过：这份结论读的是旧设置，照样交给
        # 调用方（它问的就是那一刻），但不写回共享缓存。
        if gen == _CAPS_GEN:
            _CAPS_CACHE = caps
    return caps


def resolve_connection(connection_id: str) -> tuple[str, dict | None]:
    """连接 id → `(agent_id, endpoint 记录 | None)`（路由规则见 `ai_connections`）；改图请求带 `connection` 时用。
    找不到 / 走不通 → `ai_connections.ConnectionRefused`。"""
    infos = {a["id"]: a for a in capabilities().get("agents", [])}
    return ai_connections.resolve_connection(connection_id, infos)


def cached_capabilities() -> dict:
    """当前缓存里的能力表（不探测、可能为空）。诊断在刷新超时后拿它兜底。"""
    with _CAPS_LOCK:
        return _CAPS_CACHE


def capabilities_generation() -> int:
    """当前能力缓存代数：调用方据此判断手里那次探测是否已被 invalidate / refresh 作废。"""
    with _CAPS_LOCK:
        return _CAPS_GEN


def invalidate_capabilities() -> None:
    """改过路径 / 开关 / 第三方接口后必须清缓存，否则界面一直是旧探测结果。"""
    global _CAPS_CACHE, _CAPS_GEN
    with _CAPS_LOCK:
        _CAPS_GEN += 1
        _CAPS_CACHE = {}
        ai_agents.clear_cache()


def agent_caps(agent_id: str) -> dict | None:
    """某个 Agent 的当前能力条目（不重新探测）。"""
    for info in capabilities().get("agents", []):
        if info["id"] == agent_id:
            return info
    return None


def capabilities_if_cached() -> dict | None:
    """已有的能力缓存（**绝不触发探测**——探测要起 CLI 子进程）；还没探测过 = None。同步路径（`propose` 要立刻回响应）用。"""
    with _CAPS_LOCK:
        return _CAPS_CACHE or None


def require_usable(agent_id: str) -> dict:
    """派活之前的最后一道闸。**判据就是 `usable` 那一个字段**。

    不能只靠前端隐藏——这些状态的 Agent 仍可以被直接调 API 唤起。
    也不能在这里重列一遍「installed and enabled and …」：那是 `usable` 的
    第二份定义，而两份定义分叉的表现是「界面把它藏了、API 还放它进来」。
    先分别判 installed / enabled / needs_auth 只为**给出对得上的 code**，
    最后那道 `usable` 才是兜底——将来 usable 多一个成因，这里自动跟上。
    """
    require_agent(agent_id)
    if agent_id == ai_agents.BUILTIN_ID:
        # 内置执行器没有 CLI 可探测：判据 = 有可用的 Key 连接（且没被 TAVOTTO_AI_BUILTIN=0 强制关掉）
        if not ai_connections.builtin_usable():
            raise AgentError("ai_agent_not_usable", {"agent": agent_id})
        return {"id": agent_id, "usable": True}
    info = agent_caps(agent_id)
    if info is None:  # 理论上到不了
        raise AgentError("ai_agent_unknown", {"agent": agent_id})
    if not info["installed"]:
        raise AgentError("ai_agent_not_installed", {"agent": agent_id})
    if not info["enabled"]:
        raise AgentError("ai_agent_disabled", {"agent": agent_id})
    if info["state"] == "needs_auth":
        # 注意这条排在 endpoint 判定**之后**（见 `_state`）：接了第三方接口
        # 的用户本来就不需要 CLI 的官方登录，不该被这道闸挡住。
        raise AgentError("ai_agent_needs_auth", {"agent": agent_id})
    if not info["usable"]:
        raise AgentError("ai_agent_not_usable", {"agent": agent_id})
    return info


# ---------------------------------------------------------------------------
# 通用 Agent 设置（启用开关 / 自定义可执行文件）
# ---------------------------------------------------------------------------
def set_agent_enabled(agent_id: str, enabled: bool) -> dict:
    """开关某个 Agent 在 Tavotto 里的使用。

    只影响 Tavotto 用不用它：**不卸载 CLI、不改 CLI 自己的任何配置**。
    完全没装、也没有有效自定义路径的 Agent 不允许打开——那只会造出一个
    「开着但一用就报错」的状态。
    """
    require_agent(agent_id)
    info = agent_caps(agent_id)
    if enabled and not (info and info["installed"]):
        raise AgentError("ai_agent_not_installed", {"agent": agent_id})
    config.set_ai_agent_settings(agent_id, {"enabled": bool(enabled)})
    invalidate_capabilities()
    return capabilities(refresh=True)


# ---------------------------------------------------------------------------
# CLI 比模型清单旧（2026-11-04 用户反馈：Codex 桌面版先升级、刷新了共用的 models_cache.json，
# Tavotto 启动的那份旧 CLI 选到新型号就 404）
# ---------------------------------------------------------------------------
#: 怎么更新的闭集：switch = 本机已有一份够新的同名 CLI，改用它；install = 应用内托管安装的锁版本够新，装一份；
#: manual = 两样都没有，只能用户自己更新（前端按 `source` 给一句怎么做）
CLI_UPDATE_ACTIONS = ("switch", "install", "manual")


def _newer_candidate(
    agent: ai_agents.AgentDefinition, res: ai_agents.Resolution, wanted: str
) -> str | None:
    """候选里第一个版本不低于 `wanted`、且不是当前那份的可执行文件。只在已经判出「旧了」时才跑（多几次 `--version`）。"""
    for cand in ai_agents.candidates(agent):
        if cand.path == res.path or (res.argv and cand.path in res.argv):
            continue
        argv = ai_agents.resolve_shim(cand.path) or [cand.path]
        if argv[-1] == res.path:
            continue
        got = ai_agents.probe_version(argv)
        if got is not None and not ai_agents.older_than(got, wanted):
            return cand.path
    return None


def _managed_lock_version(agent_id: str) -> str | None:
    try:
        cli = managedcli.cli_for(agent_id)
    except (OSError, ValueError, KeyError):
        return None
    return cli.version if cli else None


def _cli_update_target(
    agent: ai_agents.AgentDefinition, res: ai_agents.Resolution
) -> tuple[dict, str | None] | None:
    """→ (公开的计划, switch 时要改用的路径)。CLI 不比模型清单旧 / 判不出 → None。"""
    seen = agent.catalog_client_version()
    if not ai_agents.older_than(res.version, seen):
        return None
    cur = ai_agents.version_key(res.version)
    assert seen is not None and cur is not None
    plan = {"current": ".".join(map(str, cur)), "seen": seen, "source": res.source}
    # 用户自己指定了路径（custom）：那是他选的那份，不替他换成别的文件；候选里 custom 排在托管安装前面，
    # 装托管版也顶不掉它，下一次还是 404——所以只给 manual
    if res.source == "custom":
        return {**plan, "action": "manual"}, None
    newer = _newer_candidate(agent, res, seen)
    if newer:
        return {**plan, "action": "switch"}, newer
    lock = _managed_lock_version(agent.id)
    # 锁版本要追得上模型清单：装一份比清单还旧的，新型号照样用不了
    if agent.install_spec and lock and not ai_agents.older_than(lock, seen):
        return {**plan, "action": "install"}, None
    return {**plan, "action": "manual"}, None


def cli_update_plan(agent: ai_agents.AgentDefinition, res: ai_agents.Resolution) -> dict | None:
    """capabilities 的 `cli_update`：`{current, seen, source, action}`（action ∈ `CLI_UPDATE_ACTIONS`），不旧 → None。
    路径不公开——`start_cli_update` 自己再算一遍。"""
    got = _cli_update_target(agent, res)
    return got[0] if got else None


def start_cli_update(agent_id: str) -> dict:
    """「更新 Codex」：按 `cli_update_plan` 的结论做。switch = 设自定义路径（与设置页同一个入口、同一套验证）后回
    `{"status": "done"}`；install = 应用内托管安装（回安装进度，前端轮询 `GET …/install`）；manual / 已经不旧 = 409。
    请求体里不接受任何路径或包名。"""
    agent = require_agent(agent_id)
    res = ai_agents.resolve(agent)
    got = _cli_update_target(agent, res) if res.argv else None
    if got is None:
        raise AgentError("ai_cli_update_unavailable", {"agent": agent_id})
    plan, newer = got
    if plan["action"] == "switch" and newer:
        set_agent_path_override(agent_id, newer)
        return {"status": "done", "via": "switch"}
    if plan["action"] == "install":
        return start_install(agent_id)
    raise AgentError("ai_cli_update_unavailable", {"agent": agent_id})


def set_agent_path_override(agent_id: str, path: str | None) -> dict:
    """指定 / 清除自定义可执行文件。

    非空值走**与自动探测同一套** shim 解析 + `--version` 启动验证：验不过
    就抛错、一个字节都不写——用户原来那份有效设置绝不能被一次手滑清掉。
    只接受一个文件路径，不接受任意 shell 命令串。
    """
    agent = require_agent(agent_id)
    value = (path or "").strip()
    if not value:
        # 显式恢复自动检测
        config.set_ai_agent_settings(agent_id, {"path_override": None})
        invalidate_capabilities()
        return capabilities(refresh=True)
    res = ai_agents.validate_executable(agent, value)
    if res.argv is None:
        # 两个 code 分开抛（而不是三元表达式选一个）：门禁按字面量扫源码，
        # 拼出来的 code 它看不见，而看不见的 code 不会被要求配双语文案。
        if res.error == "timeout":
            raise AgentError("ai_agent_probe_timeout", {"path": value})
        raise AgentError("ai_agent_executable_invalid", {"path": value})
    config.set_ai_agent_settings(agent_id, {"path_override": value})
    invalidate_capabilities()
    return capabilities(refresh=True)


# ---------------------------------------------------------------------------
# 一键安装（npm 用户级全局包；给「根本没装过 CLI」的用户一条不出软件的路）
# ---------------------------------------------------------------------------
INSTALL_TIMEOUT_S = 600
_INSTALLS: dict[str, dict] = {}  # agent -> {"status", "code", "log", "started"}
_INSTALL_LOCK = threading.Lock()


def _npm_argv() -> list[str] | None:
    """npm 可执行路径。npm.cmd 直接跑没有元字符问题——install 的参数全是
    适配器里写死的常量，不含用户输入，无须经 resolve_shim 绕开 cmd.exe。"""
    p = shutil.which("npm")
    if not p:
        dirs = [d for d in ai_agents.search_dirs("npm") if Path(d).is_dir()]
        if dirs:
            p = shutil.which("npm", path=os.pathsep.join(dirs))
    return [p] if p else None


def install_status(agent_id: str) -> dict:
    st = _INSTALLS.get(agent_id)
    if not st:
        return {"status": "idle"}
    return {k: st[k] for k in ("status", "code", "log", "progress", "phase", "via") if k in st}


#: 按脚本的锁（ADR 0110 §五）：持有者清单与唯一写入口在 `scriptlock`
script_guard = scriptlock.script_guard

#: 「查请求 id → 登记会话」要成为一步：两个同 id 的 POST 并发到达，后者必须看见前者。
#: 锁序固定为 script_guard → _REQUEST_LOCK，别处不反过来取。
_REQUEST_LOCK = threading.RLock()


def _feed_stdin(proc: subprocess.Popen, text: str, keep_open: bool = False) -> None:
    """把提示词写进子进程的 stdin 再关掉（写不进去 = 子进程已经退了，不是错）。放线程里：提示词可能超过管道缓冲，
    而子进程读 stdin 的时刻不由我们定，主线程不能被卡在 write 上。`keep_open`：之后还要往 stdin 写 `check` 的回复（转换任务）。"""

    def feed() -> None:
        try:
            assert proc.stdin is not None
            proc.stdin.write(text)
            proc.stdin.flush()
        except (OSError, ValueError):
            pass
        finally:
            if not keep_open:
                try:
                    proc.stdin.close()  # type: ignore[union-attr]
                except (OSError, ValueError, AttributeError):
                    pass

    threading.Thread(target=feed, daemon=True, name="ai-builtin-stdin").start()


def _popen(
    cmd: list[str],
    cwd: str,
    env: dict,
    stderr_log,
    stdin_text: str | None = None,
    keep_stdin_open: bool = False,
) -> subprocess.Popen:
    """起一次 Agent CLI。首次运行与 TAF 修正共用这一处，进程参数只有一份。

    `stdin_text`（只有内置执行器给）：提示词经 stdin 交给子进程，不进 argv。其余一律 DEVNULL。"""
    proc = subprocess.Popen(
        cmd,
        cwd=cwd,
        env=env,
        # 桌面 sidecar 的 stdin 是父进程死亡信号管道，不外传；内置执行器的提示词走我们新开的管道
        stdin=subprocess.DEVNULL if stdin_text is None else subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=stderr_log,  # CLI 的 hook/统计噪音不进对话
        text=True,
        bufsize=1,
        # 显式 UTF-8：Windows 上 text=True 跟随系统区域编码（cp936），
        # CLI 回来的中文/JSON 一解码就炸，表现为「任务刚起就结束」
        encoding="utf-8",
        errors="replace",
        creationflags=CREATE_NO_WINDOW,
        # POSIX 上自成一个进程组：取消 / 超时时连它起的子进程一起收掉（`_terminate` / `_await_exit`）；
        # Windows 的 `taskkill /T` 按 pid 找子树，不需要单独的组
        start_new_session=os.name != "nt",
    )
    if stdin_text is not None:
        _feed_stdin(proc, stdin_text, keep_stdin_open)
    return proc


def _terminate(sess: dict) -> None:
    """杀掉会话的整个进程组（POSIX `killpg`；Windows `taskkill /T`，要趁组长还活着）。只是发出终止——
    「已经退出」由 `_await_exit` 观察到才算（`script_busy` 看的是它）。"""
    proc = sess.get("proc")
    if proc is None or getattr(proc, "returncode", None) is not None:
        # A cancellation may arrive between two attempts. A reaped child's
        # numeric PID can already belong to an unrelated process.
        return
    pid = getattr(proc, "pid", None)
    try:
        if not isinstance(pid, int):
            pass  # 没有 pid 的替身：只剩下面的 kill()
        elif os.name == "nt":
            subprocess.run(
                ["taskkill", "/T", "/F", "/PID", str(pid)],
                stdin=subprocess.DEVNULL,  # 桌面 sidecar 的 stdin 是父进程死亡信号管道，不外传
                capture_output=True,
                timeout=10,
                creationflags=CREATE_NO_WINDOW,
            )
        else:
            os.killpg(pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        proc.kill()
    except OSError:
        pass


#: 组长退出之后，等组里剩下的子进程被收掉的上限
_GROUP_REAP_S = 5.0


def _await_exit(sess: dict) -> None:
    """等会话进程退出，再把组里剩下的子进程收掉、确认一个不剩，最后才置 `exited`（幂等）。

    取消 / 超时的状态在 `kill()` 那一刻就变了，但进程可能还在把一次写入写完、它起的子进程也可能还活着——
    这之前 `script_busy` 一律算忙，确认过的改写 / 复原不会和 Agent 的迟到写入竞争（Codex 评 #730 P1）。
    POSIX 按进程组确认（`killpg(pgid, 0)` 报「没有这个组」才算）；Windows 只能确认组长退出（`taskkill /T` 在
    `_terminate` 里趁组长活着收掉子树）。"""
    proc = sess.get("proc")
    exited = sess.get("exited")
    try:
        if proc is not None:
            proc.wait()
            if os.name != "nt" and isinstance(getattr(proc, "pid", None), int):
                deadline = time.monotonic() + _GROUP_REAP_S
                while time.monotonic() < deadline:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        break  # 组里一个都不剩
                    except OSError:
                        break
                    time.sleep(0.02)
    finally:
        if exited is not None:
            exited.set()


def busy_session(script_path: str | Path) -> str | None:
    """占着这份脚本的那次编码 Agent 会话的 id（没有则 None）。判据见 `script_busy`；前端据此接上正在跑的那次。"""
    target = scriptlock.script_key(script_path)
    for sid, sess in list(SESSIONS.items()):
        exited = sess.get("exited")
        still_alive = exited is not None and not exited.is_set()
        if sess.get("status") != "running" and not still_alive:
            continue
        try:
            if os.path.normcase(os.path.realpath(sess.get("script_path") or "")) == target:
                return sess.get("id") or sid
        except (OSError, ValueError):
            continue
    return None


def script_busy(script_path: str | Path) -> bool:
    """这份脚本此刻有没有编码 Agent 会话还没**真正结束**（改写脚本要让路，ADR 0110 §五）：状态还在跑，
    或者状态已经是取消 / 超时 / 中断、但还没观察到进程（连同进程组）退出（`_await_exit`，Codex 评 #730 P1）。

    要当作「之后一直成立」来用，必须在 `script_guard` 里判、并在同一段锁里把事做完。
    """
    return busy_session(script_path) is not None


#: 托管安装各阶段占进度条的区间（下载占大头；校验 / 解包 / 探测按实际耗时的量级分）
_PHASE_SPAN = {
    managedcli.PHASE_DOWNLOAD: (0.0, 0.80),
    managedcli.PHASE_VERIFY: (0.80, 0.86),
    managedcli.PHASE_EXTRACT: (0.86, 0.95),
    managedcli.PHASE_PROBE: (0.95, 1.0),
}


def _managed_progress(state: dict):
    """托管安装的进度回调：只写 `phase` 与 0–1 的 `progress`（单调不回退，下载换源重来时进度条不倒退）。"""

    def on_progress(phase: str, done: int, total: int) -> None:
        lo, hi = _PHASE_SPAN.get(phase, (0.0, 1.0))
        frac = 0.0 if total <= 0 else max(0.0, min(1.0, done / total))
        state["phase"] = phase
        state["progress"] = max(float(state.get("progress", 0.0)), round(lo + (hi - lo) * frac, 4))

    return on_progress


def _managed_work(agent_id: str, state: dict) -> None:
    """后台线程体：`managedcli.provision` → 清缓存 → 重新真探测才定成败。不登录。"""
    try:
        managedcli.provision(agent_id, on_progress=_managed_progress(state))
        # 装好不算数：重新探测，CLI 真能 --version（经 resolve 的同一条候选链）才算装上
        invalidate_capabilities()
        info = None
        for entry in capabilities(refresh=True).get("agents", []):
            if entry["id"] == agent_id:
                info = entry
                break
        if info and info["installed"]:
            state.update(status="done", progress=1.0)
        else:
            state.update(status="error", code="installed_but_not_found")
    except managedcli.ManagedCliError as exc:
        state.update(status="error", code=exc.code)
    except Exception as exc:  # noqa: BLE001 — 线程里不许漏异常
        LOG.exception("托管安装线程异常")
        state.update(status="error", code="spawn_failed", log=type(exc).__name__)
    finally:
        LOG.info(
            "managed install %s -> %s %s", agent_id, state.get("status"), state.get("code", "")
        )


def start_install(agent_id: str) -> dict:
    """安装 Agent CLI。有锁定的官方包的平台（`managedcli.offered`）走**应用内托管安装**（不要 npm / 终端）；
    其余回落到后台 `npm install -g <包>`。两条路结束后都**重新真探测**才定成败。

    包名只从适配器的固定 install spec 上取，绝不把请求体里的字符串拼进
    命令行；不用 `shell=True`，参数一律数组。
    """
    agent = require_agent(agent_id)
    spec = agent.install_spec
    if spec is None:
        raise AgentError("ai_agent_install_unsupported", {"agent": agent_id})
    with _INSTALL_LOCK:
        st = _INSTALLS.get(agent_id)
        if st and st.get("status") == "running":
            return install_status(agent_id)
        if managedcli.offered(agent_id):
            state = {
                "status": "running",
                "started": time.time(),
                "via": "managed",
                "phase": managedcli.PHASE_DOWNLOAD,
                "progress": 0.0,
            }
            _INSTALLS[agent_id] = state
            threading.Thread(
                target=_managed_work,
                args=(agent_id, state),
                daemon=True,
                name=f"ai-install-{agent_id}",
            ).start()
            return install_status(agent_id)
        npm = _npm_argv()
        if npm is None:
            # 现场没有 npm：结构化告知，让界面引导用户先装 Node.js LTS——
            # 绝不静默下载 Node 安装器（那是另一个量级的越权）
            _INSTALLS[agent_id] = {"status": "error", "code": "npm_missing"}
            return install_status(agent_id)
        state: dict = {"status": "running", "started": time.time()}
        _INSTALLS[agent_id] = state

    def work() -> None:
        try:
            out = subprocess.run(
                [*npm, "install", "-g", spec.package],
                capture_output=True,
                text=True,
                timeout=INSTALL_TIMEOUT_S,
                encoding="utf-8",
                errors="replace",
                stdin=subprocess.DEVNULL,
                creationflags=CREATE_NO_WINDOW,
            )
            state["log"] = ((out.stdout or "") + "\n" + (out.stderr or "")).strip()[-4000:]
            if out.returncode != 0:
                state.update(status="error", code="npm_failed")
                return
            # npm 说成了不算数：重新探测，CLI 真能 --version 才算装上
            invalidate_capabilities()
            info = None
            for entry in capabilities(refresh=True).get("agents", []):
                if entry["id"] == agent_id:
                    info = entry
                    break
            if info and info["installed"]:
                state.update(status="done")
            else:
                state.update(status="error", code="installed_but_not_found")
        except subprocess.TimeoutExpired:
            state.update(
                status="error",
                code="timeout",
                log=f"npm install timed out after {INSTALL_TIMEOUT_S}s",
            )
        except OSError as exc:
            state.update(status="error", code="spawn_failed", log=str(exc))
        finally:
            LOG.info("npm install %s -> %s", agent_id, state.get("status"))

    threading.Thread(target=work, daemon=True, name=f"ai-install-{agent_id}").start()
    return install_status(agent_id)


# ---------------------------------------------------------------------------
# 官方登录按钮（只启动官方命令；Tavotto 不读、不存、不刷新、不转发任何登录凭据）
# ---------------------------------------------------------------------------
LOGIN_TIMEOUT_S = 600  # 后台登录进程的存活上限；超时由 Tavotto 结束它自己起的那一个
#: agent -> {"proc", "started"}；同一 Agent 同时只有一个后台登录进程
_LOGINS: dict[str, dict] = {}
_LOGIN_LOCK = threading.Lock()


def _login_argv(agent: ai_agents.AgentDefinition) -> tuple[ai_agents.LoginSpec, list[str], dict]:
    """→ (规格, 完整 argv, 环境)。argv = 探测通过的那份真实启动 argv + 适配器写死的子命令；
    环境与探测、运行同一份 `spawn_env`。请求体里没有、也不接受任何命令字段。"""
    spec = agent.login_spec()
    if spec is None:
        raise AgentError("ai_agent_login_unsupported", {"agent": agent.id})
    res = ai_agents.resolve(agent)
    if res.argv is None:
        raise AgentError("ai_agent_not_installed", {"agent": agent.id})
    return spec, [*res.argv, *spec.argv_suffix], ai_agents.spawn_env(res.path)


def _end_login_proc(proc, grace: float) -> None:
    """结束 Tavotto 自己起的一个登录进程：terminate → 等 grace 秒 → 仍在则 kill → wait。
    登录超时线程与关停路径共用这一段。"""
    try:
        proc.terminate()
        try:
            proc.wait(timeout=grace)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
    except OSError:  # 进程已经没了
        pass


def stop_logins(grace: float = 2.0) -> int:
    """进程收尾前（/api/shutdown、桌面 sidecar 清理——两者之后都是硬退出，daemon 线程不会替我们收）：
    结束 `_LOGINS` 里仍在跑的后台登录进程并清登记。只动 Tavotto 自己登记的进程，不按名字找。"""
    with _LOGIN_LOCK:
        procs = [st["proc"] for st in _LOGINS.values() if st["proc"].poll() is None]
        _LOGINS.clear()
    for proc in procs:
        _end_login_proc(proc, grace)
    return len(procs)


def login_status(agent_id: str) -> dict:
    """后台登录进程还在不在（前端据此决定何时重新探测）。"""
    require_agent(agent_id)
    with _LOGIN_LOCK:
        st = _LOGINS.get(agent_id)
        running = bool(st and st["proc"].poll() is None)
        url = st.get("auth_url") if running else None
    out: dict = {"status": "running" if running else "idle"}
    if url:
        out["auth_url"] = url
    return out


#: 读线程最多看多少字节的输出（超出的继续读走但丢弃，免得把子进程堵在满管道上）
LOGIN_OUTPUT_CAP = 64 * 1024
_ANSI = re.compile(rb"\x1b\[[0-9;?]*[A-Za-z]")
_URL = re.compile(rb"https://[^\s\"'<>\x00-\x1f]+")


def _extract_auth_url(line: bytes, hosts: tuple[str, ...]) -> str | None:
    """一行输出里第一条主机精确命中白名单的 https 地址；没有就 None。其余内容一个字节都不留。"""
    from urllib.parse import urlsplit

    for m in _URL.finditer(_ANSI.sub(b"", line)):
        try:
            url = m.group(0).decode("ascii")
            parts = urlsplit(url)
        except (UnicodeDecodeError, ValueError):
            continue
        if parts.scheme == "https" and parts.hostname in hosts and not parts.username:
            return url
    return None


def _watch_login_output(stream, state: dict, hosts: tuple[str, ...]) -> None:
    """逐行读后台登录命令的输出，只提取授权地址存进登录登记。**不记日志、不存别的行。**"""
    seen = 0
    try:
        for line in iter(lambda: stream.readline(8192), b""):
            seen += len(line)
            if seen > LOGIN_OUTPUT_CAP or state.get("auth_url"):
                continue  # 超出上限 / 已拿到：继续读走（不堵管道）但丢弃
            url = _extract_auth_url(line, hosts)
            if url:
                state["auth_url"] = url
    except (OSError, ValueError):
        pass


def _shell_quote(argv: list[str]) -> str:
    return " ".join(shlex.quote(a) for a in argv)


#: Linux 上常见的终端模拟器：(可执行文件, 「后面是要执行的命令」的参数)
_LINUX_TERMINALS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("x-terminal-emulator", ("-e",)),
    ("gnome-terminal", ("--",)),
    ("konsole", ("-e",)),
    ("xfce4-terminal", ("-x",)),
    ("xterm", ("-e",)),
)


#: 写进终端脚本（macOS `.command` / Linux `sh -c`）的环境变量闭集，适配器无关：只带「CLI 要找到自己的
#: 配置 / 走同一条网络」所需的那些，不带整份环境。**刻意不含任何密钥**（`ANTHROPIC_API_KEY` /
#: `ANTHROPIC_AUTH_TOKEN` / `OPENAI_API_KEY` 之类）：脚本落在磁盘上，登录场景本来就是官方账号登录，
#: 不需要它们；也不含与 CLI 无关的变量。已运行的 Terminal 不继承 `open` 传的 env，所以必须显式 export。
_TERMINAL_ENV_NAMES: tuple[str, ...] = (
    "PATH",
    "HOME",
    "CLAUDE_CONFIG_DIR",
    "CODEX_HOME",
    "XDG_CONFIG_HOME",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
    "NO_PROXY",
    "http_proxy",
    "https_proxy",
    "all_proxy",
    "no_proxy",
    "NODE_EXTRA_CA_CERTS",
    "SSL_CERT_FILE",
    "LANG",
    "LC_ALL",
)


def _terminal_env_exports(env: dict) -> str:
    """env 里属于 `_TERMINAL_ENV_NAMES` 的变量 -> `export NAME=<quoted>` 逐行（值一律 shlex.quote）。"""
    return "".join(
        f"export {name}={shlex.quote(str(env[name]))}\n"
        for name in _TERMINAL_ENV_NAMES
        if env.get(name) is not None
    )


#: 兜底命令里**不带**的闭集成员：用户自己的登录 shell 里本来就有（且通常就是同一个值）；
#: 其余（CLAUDE_CONFIG_DIR / CODEX_HOME / 代理 / CA …）在 Tavotto 的 spawn_env 里才有，普通 shell 里没有。
_MANUAL_ENV_SKIP = frozenset({"PATH", "HOME", "LANG", "LC_ALL"})


def _manual_command(argv: list[str], env: dict) -> str:
    """用户在普通 shell 里手动运行的登录命令。POSIX 前缀 `env NAME=<值> …`，让它认证的是 Tavotto 就绪检查
    探测的那份配置、走同一条网络（同一份 `_TERMINAL_ENV_NAMES` 闭集，**不含密钥**）。Windows 分支永远是
    新开控制台（不会走到兜底），`set X=v && …` 又无法安全转义，所以只给 argv 本身。"""
    if ai_agents._is_windows():
        return subprocess.list2cmdline(argv)
    pairs = [
        f"{name}={env[name]}"
        for name in _TERMINAL_ENV_NAMES
        if name not in _MANUAL_ENV_SKIP and env.get(name) is not None
    ]
    return shlex.join(["env", *pairs, *argv]) if pairs else shlex.join(argv)


def _open_in_terminal(argv: list[str], env: dict) -> bool:
    """在用户的系统终端里跑 argv。**只打开终端并运行这一条命令**——不发任何全局按键，
    不用 System Events。→ 终端是否打开了；找不到终端返回 False（调用方给出手动命令）。"""
    if ai_agents._is_windows():
        # 新开一个控制台窗口，直接运行（不经 cmd.exe 中转：路径里的 & % ^ 不会被吃掉）
        # stdin=None 是刻意的：新控制台给子进程它自己的输入（登录要交互）；Windows 上 close_fds 默认 True，
        # sidecar 的「父进程死亡信号」管道不会被继承
        subprocess.Popen(argv, env=env, stdin=None, creationflags=CREATE_NEW_CONSOLE)
        return True
    script = _terminal_env_exports(env) + f"{_shell_quote(argv)}\n"
    if sys.platform == "darwin":
        # `.command` 文件交给 Terminal 打开：不需要「自动化」授权弹窗，也不需要 osascript。
        # 脚本第一行删掉自己；放在 data_dir 下（不往包目录写任何东西）
        d = config.data_dir() / "cache" / "login_terminal"
        d.mkdir(parents=True, exist_ok=True)
        path = d / f"login-{uuid.uuid4().hex[:8]}.command"
        path.write_text('#!/bin/sh\nrm -f "$0"\n' + script, encoding="utf-8")
        path.chmod(0o700)
        out = subprocess.run(
            ["open", "-a", "Terminal", str(path)],
            capture_output=True,
            timeout=10,
            stdin=subprocess.DEVNULL,
            creationflags=CREATE_NO_WINDOW,
        )
        if out.returncode != 0:
            path.unlink(missing_ok=True)
            raise OSError(f"open -a Terminal exit {out.returncode}")
        return True
    for exe, flag in _LINUX_TERMINALS:
        found = shutil.which(exe)
        if found:
            keep = script + "printf '\\n'; read -r _\n"  # 命令跑完留住窗口，让用户看到结果
            subprocess.Popen(
                [found, *flag, "sh", "-c", keep],
                env=env,
                stdin=subprocess.DEVNULL,  # 终端模拟器自带 pty；不外传 sidecar 的 stdin
                creationflags=CREATE_NO_WINDOW,
            )
            return True
    return False


def start_login(agent_id: str) -> dict:
    """启动该 Agent 的**官方登录命令**。

    * background：`Popen` 后立即返回；同一 Agent 同时只允许一个（再点返回 already_running）；
      超过 `LOGIN_TIMEOUT_S` 由守护线程结束它自己起的这一个进程；
    * terminal：只负责在系统终端里打开这条命令，之后由用户回来点「我已登录」。
    命令只来自适配器的 `login_spec()`；完成后的判定仍只有就绪检查（`codex login status` /
    `claude auth status`）。通用层没有任何 `if agent == ...`。
    """
    agent = require_agent(agent_id)
    spec, argv, env = _login_argv(agent)
    command = " ".join([agent.command_names[0], *spec.argv_suffix])
    # 手动兜底命令用已解析的真实 argv（自定义路径 / npm 全局目录下 command_names[0] 可能不在 PATH 上）
    manual = _manual_command(argv, env)
    if spec.mode == "terminal":
        try:
            opened = _open_in_terminal(argv, env)
        except (OSError, subprocess.SubprocessError) as exc:
            LOG.warning("login terminal %s failed: %s", agent_id, exc)
            raise AgentError("ai_agent_login_failed", {"agent": agent_id}) from exc
        if not opened:
            # 找不到终端：明确告诉用户自己在终端里运行哪条命令
            return {
                "started": False,
                "mode": spec.mode,
                "reason": "terminal_unavailable",
                "command": manual,
            }
        return {"started": True, "mode": spec.mode, "command": command}
    with _LOGIN_LOCK:
        st = _LOGINS.get(agent_id)
        if st and st["proc"].poll() is None:
            return {"started": False, "mode": spec.mode, "already_running": True}
        try:
            proc = subprocess.Popen(
                argv,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE if spec.url_hosts else subprocess.DEVNULL,
                stderr=subprocess.STDOUT if spec.url_hosts else subprocess.DEVNULL,
                creationflags=CREATE_NO_WINDOW,
            )
        except OSError as exc:
            LOG.warning("login %s spawn failed: %s", agent_id, exc)
            raise AgentError("ai_agent_login_failed", {"agent": agent_id}) from exc
        _LOGINS[agent_id] = {"proc": proc, "started": time.time()}
        if spec.url_hosts and proc.stdout is not None:
            threading.Thread(
                target=_watch_login_output,
                args=(proc.stdout, _LOGINS[agent_id], spec.url_hosts),
                daemon=True,
                name=f"ai-login-out-{agent_id}",
            ).start()

    def reap() -> None:
        try:
            proc.wait(timeout=LOGIN_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            _end_login_proc(proc, 5)
        finally:
            LOG.info("login %s finished (exit %s)", agent_id, proc.returncode)
            with _LOGIN_LOCK:
                if _LOGINS.get(agent_id, {}).get("proc") is proc:
                    del _LOGINS[agent_id]
            invalidate_capabilities()

    threading.Thread(target=reap, daemon=True, name=f"ai-login-{agent_id}").start()
    return {"started": True, "mode": spec.mode}


# ---------------------------------------------------------------------------
# 命令构造与输出分类（全部委托给适配器）
# ---------------------------------------------------------------------------
def _cmd(
    agent_id: str,
    prompt: str,
    cwd: str,
    model: str | None = None,
    effort: str | None = None,
    endpoint: dict | None = None,
    target: str | None = None,
    task: str = "figure_edit",
    output: str | None = None,
    resume_output_sha256: str = "",
    checks_used: int = 0,
    check_ipc: bool = False,
    convert_mcp: ai_agents.ConvertMcp | None = None,
    convert_task: bool = False,
    convert_unsandboxed: bool = False,
    read_dirs: tuple[str, ...] = (),
    max_spend_micro: int | None = None,
) -> tuple[list[str], dict[str, str]]:
    """→ (命令行, 需要追加到环境的变量)。第三方接口全部走这两样注入，
    绝不改写用户自己的 ~/.claude 或 ~/.codex 配置。

    内置执行器（`agent.internal`）没有 CLI 可解析：命令是 Tavotto 自己的 `agent-run` 子命令，`target` = 目标脚本（相对 `cwd`），
    密钥只在返回的环境变量里。"""
    agent = require_agent(agent_id)
    if agent.internal:
        extra_args, extra_env = ai_providers.spawn_overrides(agent_id, endpoint, model, effort)
        if (
            not extra_args
        ):  # 记录不可用（没 Key / 没型号 / 地址不合规）：不起一个注定 `auth` 失败的进程
            raise AgentError("ai_agent_not_usable", {"agent": agent_id})
        spec = agent.build_command(
            ai_agents.RunContext(
                argv=[],
                prompt=prompt,
                cwd=cwd,
                target=target,
                task=task,
                output=output,
                resume_output_sha256=resume_output_sha256,
                checks_used=checks_used,
                check_ipc=check_ipc,
                max_spend_micro=max_spend_micro,
                model=model,
                endpoint_args=list(extra_args),
                endpoint_env=dict(extra_env),
            )
        )
        return list(spec.argv), dict(spec.env)
    res = ai_agents.resolve(agent)
    if res.argv is None:
        raise AgentError("ai_agent_not_installed", {"agent": agent_id})
    extra_args, extra_env = ai_providers.spawn_overrides(agent_id, endpoint, model)
    spec = agent.build_command(
        ai_agents.RunContext(
            argv=list(res.argv),
            prompt=prompt,
            cwd=cwd,
            model=model,
            effort=effort,
            endpoint_args=list(extra_args),
            endpoint_env=dict(extra_env),
            convert_mcp=convert_mcp,
            convert_task=convert_task,
            convert_unsandboxed=convert_unsandboxed,
            read_dirs=read_dirs,
        )
    )
    return list(spec.argv), dict(spec.env)


def _convert_write_grant(agent: str, sid: str, cand):
    """转换会话里由 Tavotto 代写目标文件（`convertwrite`）：适配器声明支持（`convert_write_tool`）才开。
    → (`ConvertMcp` 或 None, 令牌或 "")。令牌只放进子进程环境（调用方），不进 argv、不进日志。"""
    adapter = ai_agents.get_agent(agent)
    if adapter is None or not adapter.convert_write_tool or cand is None:
        return None, ""
    if not hasattr(cand, "target") or not hasattr(cand, "extras"):
        return None, ""
    grant = convertwrite.open_grant(sid, cand.target, cand.extras)
    mcp = ai_agents.ConvertMcp(
        command=[
            *ai_agents.tavotto_launcher(),
            "fix-mcp",
            "--url",
            convertwrite.callback_url(),
            "--convert-id",
            sid,
        ],
        name=convertwrite.CONVERT_SERVER_NAME,
        token_env=convertwrite.CONVERT_TOKEN_ENV,
        tool_timeout_s=120,
    )
    return mcp, grant.token


def _mark_write_tool(agent: str, cand) -> None:
    """提示词要不要讲 Tavotto 的代写工具：由适配器声明（`prompt_for` 读 `cand.extras["write_tool"]`）。"""
    adapter = ai_agents.get_agent(agent)
    cand.extras["write_tool"] = bool(adapter is not None and adapter.convert_write_tool)


def fix_cli_agent() -> str | None:
    """AI 修复会话（ADR 0149 D3）能用的 CLI：第一个「可派活」且适配器支持修复命令的编码 Agent。
    只看能力缓存（`agent_caps`），不重新探测；没有 = None。"""
    for agent in ai_agents.agents():
        if type(agent).build_fix_command is ai_agents.AgentDefinition.build_fix_command:
            continue  # 适配器没覆写 = 不支持
        info = agent_caps(agent.id)
        if info and info.get("usable"):
            return agent.id
    return None


def fix_cli_command(
    agent_id: str, ctx: ai_agents.FixRunContext
) -> tuple[list[str], dict[str, str]]:
    """→ (命令行, 需要追加到环境的变量)。与 `_cmd` 同一套：CLI 启动 argv 取自探测结果，第三方接口（若用户给这个 Agent 选了）
    照常注入，**不改写用户自己的 ~/.claude 或 ~/.codex**。`ctx.argv` / `endpoint_*` 由这里填。"""
    agent = require_agent(agent_id)
    res = ai_agents.resolve(agent)
    if res.argv is None:
        raise AgentError("ai_agent_not_installed", {"agent": agent_id})
    rec = ai_providers.resolve(agent_id)
    model = None
    if rec:
        model = str(rec.get("default_model") or "").strip() or next(
            iter(rec.get("models") or []), None
        )
    extra_args, extra_env = ai_providers.spawn_overrides(agent_id, rec, model)
    spec = agent.build_fix_command(
        replace(
            ctx,
            argv=list(res.argv),
            endpoint_args=list(extra_args),
            endpoint_env=dict(extra_env),
            model=model if (extra_args or extra_env) else None,
        )
    )
    if spec is None:
        raise AgentError("ai_agent_not_usable", {"agent": agent_id})
    return list(spec.argv), dict(spec.env)


class _SilenceWatch:
    """一次 CLI 进程的「无输出」看门狗（只观察，不碰进程）。`touch()` 在每读到 stdout 一行时调；后台线程每 `STALL_POLL_S` 看一次：
    静默达 `STALL_AFTER_S` 发一次 `ai.stalled{stalled: true, idle_s}`，之后再有输出发一次 `{stalled: false}` 复位。
    状态只放在这个对象里，不进会话字典（会话字典的字段会进响应）。`complete` 置位线程即退出。"""

    def __init__(self, sid: str, emit, complete: threading.Event, clock=time.monotonic) -> None:
        self._sid = sid
        self._emit = emit
        self._complete = complete
        self._clock = clock
        # 状态翻转与推送在同一把锁里：否则后台线程判定「卡住」后、推送前恰好来了输出，`stalled:false`
        # 会先于 `stalled:true` 到前端，界面停在「没动静」
        self._lock = threading.Lock()
        self._last = clock()
        self._stalled = False

    def touch(self) -> None:
        with self._lock:
            self._last = self._clock()
            if self._stalled:
                self._stalled = False
                self._publish({"stalled": False, "idle_s": 0})

    def _publish(self, payload: dict) -> None:
        try:
            self._emit("ai.stalled", {"session": self._sid, **payload})
        except Exception:  # noqa: BLE001 — 看门狗不能因事件通道出错而影响会话
            LOG.exception("推送 ai.stalled 失败（session %s）", self._sid)

    def check(self) -> None:
        """看一次：静默达阈值且还没提示过就提示。后台线程每 `STALL_POLL_S` 调一次；测试直接调。"""
        with self._lock:
            idle = self._clock() - self._last
            if idle >= STALL_AFTER_S and not self._stalled:
                self._stalled = True
                self._publish({"stalled": True, "idle_s": int(idle)})

    def _run(self) -> None:
        while not self._complete.wait(STALL_POLL_S):
            self.check()

    def start(self) -> None:
        threading.Thread(target=self._run, daemon=True, name=f"ai-silence-{self._sid}").start()


def _classify(agent_id: str, line: str, st: dict) -> list[tuple[str, str]]:
    """把 CLI 原始输出分类为事件列表。kind：
      delta    — 当前回答的流式增量（只走 SSE，不进 transcript）
      message  — 一段完整回答（终结当前流式气泡）
      thinking / action — 过程（前端默认折叠）
    st 是每会话的解析状态（codex 增量去重用）。"""
    agent = ai_agents.get_agent(agent_id)
    return agent.classify_event(line, st) if agent else []


def _build_prompt(
    script: str, user_prompt: str, context: dict | None, figures_dir: str | None = None
) -> str:
    """给编程助手的规范化提示词。

    硬性约束单独成段、编号列出：Tavotto 的参数化编辑靠拦截 matplotlib 的
    savefig 才成立，助手一旦改用 PIL / plotly / 手写 SVG 等其他方式出图，
    整条 live-figure 链路（manifest / override / 导出）全部失效——这必须是
    对助手的硬性要求，而不是含在叙述里的默认假设。
    图库细节（如 paper_style.py）按实际存在与否动态给出，不硬编码任何
    具体图库的私有规范。"""
    from . import ai_prompt_pack  # 文字在 Prompt Pack 里（ADR 0138 Phase 6）；V1 与原来逐字节相同

    return ai_prompt_pack.figure_edit_prompt(
        ai_prompt_pack.DEFAULT,
        script=script,
        user_prompt=user_prompt,
        context=context,
        shared_style=bool(figures_dir and (Path(figures_dir) / "paper_style.py").is_file()),
    )


def _endpoint_backed(agent_id: str, endpoint_id: str | None) -> bool:
    """显式指定的接口会不会真的接管这次调用（`spawn_overrides` 真产出了注入）。"""
    if not endpoint_id:
        return False
    rec = ai_providers.resolve(agent_id, endpoint_id)
    args, env = ai_providers.spawn_overrides(agent_id, rec)
    return bool(args or env)


def _attach_attachments(sid: str, cand, ids, files=None) -> tuple[str, tuple[str, ...], int]:
    """把用户附的文件放进这次任务的工作目录 → (提示词里追加的一段, CLI 需要额外放行读取的目录, 文件数)。

    有候选工作区（TAF / 内置执行器）：文件在 `<候选>/_attachments/`，提示词给相对路径（Agent 的 cwd 就是候选）；
    没有（外部 CLI 原地改）：文件在数据目录的会话目录里，提示词给绝对路径、Claude 另加 `--add-dir`。**两条都不写用户项目目录。**
    暂存里找不到的文件静默跳过，一个都没有就等于没附。
    `files`（修改方案，`plan_only`）：已经留在方案私有目录里的文件——**复制**进候选的 `_attachments/`（原件不动、下一轮还能再取），不走暂存。"""
    if not ids and not files:
        return "", (), 0
    from . import ai_prompt_pack

    if cand is not None:
        dest = Path(cand.dir) / ai_attachments.ATTACHMENTS_DIRNAME
        placed = (
            ai_attachments.place(list(files), dest)
            if files
            else ai_attachments.materialize(ids, dest)
        )
        shown = [f"{ai_attachments.ATTACHMENTS_DIRNAME}/{x['name']}" for x in placed]
        dirs: tuple[str, ...] = ()
    else:
        ai_attachments.prune_sessions()
        dest = ai_attachments.session_dir(sid)
        placed = (
            ai_attachments.place(list(files), dest)
            if files
            else ai_attachments.materialize(ids, dest)
        )
        shown = [str(dest / x["name"]) for x in placed]
        dirs = (str(dest),) if placed else ()
    if not placed:
        return "", (), 0
    images = [p for p, x in zip(shown, placed) if x["kind"] == "image"]
    files = [p for p, x in zip(shown, placed) if x["kind"] != "image"]
    return ai_prompt_pack.attachments_note(images, files), dirs, len(placed)


def _siwc_preflight(rec: dict | None) -> AgentError | None:
    """SIWC 连接起跑前：要一个够一次任务用的令牌（不够新就刷新）。→ 拒绝的 `AgentError` 或 None（可以起跑）。
    令牌本身不在这里留：spawn 时 `ai_providers.siwc_overrides` 再取一次（那时已够新，不联网）。"""
    from . import siwc_auth, siwc_login, siwc_store

    if rec is None:
        st = siwc_store.public_status()
        if st.get("signed_in") and not st.get("plan_usage_enabled"):
            return AgentError("ai_siwc_plan_disabled")
        return AgentError("ai_endpoint_needs_login", {"endpoint": "ChatGPT"})
    try:
        siwc_login.provider().access_token(min_valid_s=siwc_auth.MIN_VALID_S)
    except siwc_auth.PlanUsageDisabled:
        return AgentError("ai_siwc_plan_disabled")
    except siwc_auth.NeedsLogin:
        return AgentError("ai_endpoint_needs_login", {"endpoint": "ChatGPT"})
    except siwc_auth.TokenUnavailable:
        return AgentError("ai_siwc_token_unavailable")
    return None


def _siwc_after_runner_error(endpoint: dict | None, runner_error: str) -> None:
    """SIWC 会话里 runner 报 `agent_auth`（服务端拒了这个访问令牌）：下次先刷新。不清凭据——刷新报终态错误才要求重新登录（ADR 0201 §三）。"""
    if ai_providers.is_siwc(endpoint) and runner_error == "agent_auth":
        from . import siwc_login

        siwc_login.provider().mark_rejected("http_401")


def run(
    agent: str,
    script: str,
    user_prompt: str,
    figures_dir: str,
    context: dict | None = None,
    on_event=None,
    model: str | None = None,
    effort: str | None = None,
    endpoint_id: str | None = None,
    on_changed=None,
    client_request_id: str | None = None,
    task_hooks: dict | None = None,
    convert: dict | None = None,
    attachments: list[str] | None = None,
    plan_only: bool = False,
    plan_start: bytes | None = None,
    attachment_files: list[Path] | None = None,
    card_owner: str | None = None,
) -> str:
    """启动一次 AI 修改任务，返回 session id（编排见 `_run`）。

    **选了「Tavotto Agent」（`endpoint_id == hosted_ai.PROVIDER_ID`，内置 AI，ADR 0200）时在这里先开一个网关任务**：联网一次、放在脚本锁 / 请求锁
    **之外**（同账号登录令牌的刷新，不卡住别的请求）；开不成不在这里抛——结果带进 `_run`，由它在去重查找**之后**抛 `ai_hosted_unavailable`
    （已受理请求的重发仍得到既有会话，ADR 0132）。任务在会话收尾（`_pump` 的 finally，任何结局）时关；会话没起来就退出的每一条路在这里关。
    选自己的 Key / 订阅登录的人一个字节都不经过这段。"""
    lease = None
    if agent == ai_agents.BUILTIN_ID and endpoint_id == hosted_ai.PROVIDER_ID:
        try:
            known = client_request_id and find_request(
                str(Path(figures_dir).resolve()), client_request_id
            )
        except Exception:  # noqa: BLE001 — 只是省一次联网的预判；读不到就当没登记过（`_run` 里去重才是权威）
            known = None
        if not known:  # 已受理的重发不再开新任务（`_run` 里去重会直接返回既有会话）
            lease = hosted_ai.lease("convert" if convert is not None else "figure_edit")
    try:
        return _run(
            agent,
            script,
            user_prompt,
            figures_dir,
            context=context,
            on_event=on_event,
            model=model,
            effort=effort,
            endpoint_id=endpoint_id,
            on_changed=on_changed,
            client_request_id=client_request_id,
            task_hooks=task_hooks,
            convert=convert,
            attachments=attachments,
            plan_only=plan_only,
            plan_start=plan_start,
            attachment_files=attachment_files,
            card_owner=card_owner,
            hosted=lease,
        )
    except BaseException:
        if lease is not None:
            lease.close()
        raise


def _run(
    agent: str,
    script: str,
    user_prompt: str,
    figures_dir: str,
    context: dict | None = None,
    on_event=None,
    model: str | None = None,
    effort: str | None = None,
    endpoint_id: str | None = None,
    on_changed=None,
    client_request_id: str | None = None,
    task_hooks: dict | None = None,
    convert: dict | None = None,
    attachments: list[str] | None = None,
    plan_only: bool = False,
    plan_start: bytes | None = None,
    attachment_files: list[Path] | None = None,
    hosted: hosted_ai.Lease | None = None,
    card_owner: str | None = None,
) -> str:
    """启动一次 AI 修改任务，返回 session id。

    `plan_only`（ADR 0206 PR 6，修改方案卡的脚本修改）：对**所有**连接强制走候选工作区（cwd = 候选目录），过了提交前检查也**不写**
    用户脚本——候选字节留在 `cand.extras["plan_bytes"]`，由方案端点取走（`plan_outcome`）；收尾时核「越界」：目标脚本被原地改了就按
    起跑快照还原，别的文件被改只报告不动（`_plan_guard`）。

    `plan_start`（只配 `plan_only`；脚本方案的批注重改，ADR 0206 修订 2026-11-28）：候选里的目标脚本以这份字节为起点（上一版的候选），
    不是磁盘上的脚本。`cand.base_bytes` 仍是起跑时磁盘上的字节——越界核对、「原项目没被动」都照它比，含义不变。

    事件经 on_event(name, data) 回调。

    **先过 `require_usable`**：未知 / 未安装 / 被用户关掉的 Agent 在这里就被
    拒绝。只靠前端隐藏是不够的——这个端点可以被直接调。

    `on_changed(script)`：文件**真的变了**之后、`ai.done` 发出**之前**调一次
    （app 层接的是统一刷新，ADR 0025）。本模块不 import app、不知道刷新长什么
    样——注入而不是回头 import，边界与 `project_refresh.RefreshSink` 相同。
    它的结局进 `ai.done.refresh` 与历史库的 `refresh` 列，见 `refresh_outcome()`。

    `task_hooks`（只在 TAF 开关打开时用）：`{"before": () -> {stem: manifest} | None, "retire": () -> None, "after": () -> {stem: manifest}}`，
    app 注入的渲染层事实（改前取自已经 build 的 worker、改后取自前端本来就要做的那次重渲染），同样是注入而不是回头 import。

    `convert`（ADR 0143「生成可编辑版本」）：`{"library": str, "original_rel": str | None}`。给了它，这次运行是
    `convert_to_editable` 任务：Agent 在候选工作区里**新建**一份 Matplotlib 版脚本，`script` 只读（字节不动）；过了检查的
    候选留存待采用（`ai_convert.adopt`），本函数从不写项目文件。此时 `task_hooks` 只用 `runner`（校验运行）。**不看** TAF
    实验开关（该任务默认开，逃生口是 `ai_convert.enabled()`）。

    `attachments`（ADR 0175）：用户在输入框里附的文件的暂存 id（`ai_attachments.stage` 给的）。给了就把文件移进这次任务的工作目录
    （候选里的 `_attachments/`，旧路径是数据目录里的会话目录——绝不进用户项目），提示词末尾追加一段说明；不给时一切逐字节不变。
    只对改图任务有效，转换任务忽略。
    `attachment_files`（ADR 0243 §七 28，只配 `plan_only`）：修改方案私有目录里留着的参考图原件；每一轮都**复制**一份进这次候选的 `_attachments/`，
    原件不动——接力各轮、追加、重改拿到的是同一组文件。与 `attachments` 不同时给。

    `client_request_id`：前端点发送时生成的 UUID。同 (项目, id) 已登记过就抛 `DuplicateRequest`、
    **不 spawn**——「任何操作都不得让同一条 AI 修改被无意执行两次」。去重先于忙检查：
    重发一条已经在跑的请求得到的是既有会话，不是 409。同脚本上另一个会话还在跑（不同请求）
    则 409 `ai_script_busy`——后端不能只靠前端的 `runningHere` 挡并发。
    """
    try:
        require_usable(agent)
    except AgentError as exc:
        # 被选中的连接自带凭据（第三方 Key / 账号登录令牌注入）时，CLI 自己有没有官方登录与这次运行无关
        if exc.code != "ai_agent_needs_auth" or not _endpoint_backed(agent, endpoint_id):
            raise
    # 账号登录的接口：令牌剩余不足 10 分钟就在 spawn **之前**刷新并写回。刷新要联网（最多数次 30 s），
    # 所以放在脚本锁 / 请求锁**之外**做，不卡住别的请求；刷不动的结论先记下，等去重查找之后再抛——
    # 已受理请求的重发仍得到既有会话（ADR 0132，去重先于其他可变判断）
    needs_login: dict | None = None
    siwc_refused: AgentError | None = None
    pre_chosen = ai_providers.resolve(agent, endpoint_id)
    if agent == ai_agents.BUILTIN_ID and endpoint_id == ai_providers.SIWC_CONNECTION_ID:
        # Sign in with ChatGPT（ADR 0209 §四）：同样在锁外先要一个够一次任务用的令牌（可能联网刷新）；结论等去重之后再抛
        siwc_refused = _siwc_preflight(pre_chosen)
    elif pre_chosen is not None and pre_chosen.get("auth") == "oauth":
        try:
            ai_oauth.ensure_fresh(pre_chosen)
        except ai_oauth.NeedsLogin:
            needs_login = {"endpoint": pre_chosen.get("label") or pre_chosen.get("id") or ""}
    elif pre_chosen is not None:
        # 第三方 Key 接口的地址少写了 `/v1`（TVD-J5QG）：spawn 之前核一次、确认了就改正写回。每个地址只联网一次，同样放在锁外；
        # 下面重新 `resolve` 拿到的就是改正后的记录
        ai_providers.ensure_api_root(pre_chosen)
    script_path = Path(figures_dir) / script
    project_key = str(Path(figures_dir).resolve())
    # 内置执行器**一律**走候选工作区 + 提交前检查 + 事务写回（与 TAF 实验开关无关）：它不是用户装的 CLI，
    # 没有理由拿到真实项目路径；候选建不起来就整条拒绝（见下），绝不退回原地修改
    taf = _taf_enabled() or agent == ai_agents.BUILTIN_ID or plan_only
    # 从「脚本在不在」到登记进 SESSIONS 整段持脚本锁：改写 / 复原的事务要么在这之前落地（这里快照的
    # 就是改后的脚本），要么在这之后看到 running 的会话而让路
    with script_guard(script_path), _REQUEST_LOCK:
        if client_request_id:
            known = find_request(project_key, client_request_id)
            if known is not None:
                if known["status"] == REQUEST_SUPERSEDED:
                    raise AgentError("ai_request_superseded")
                raise DuplicateRequest(known["session"])
        # 被选中的第三方接口是 Codex 已不再支持的旧协议：spawn 之前就拒绝（判据只在
        # `ai_providers.incompatibility`）。**放在去重之后**：已受理请求的重发得到既有会话，
        # 不能因为事后接口变了而变成 409（ADR 0132，去重先于其他可变判断）
        chosen = ai_providers.resolve(agent, endpoint_id)
        if chosen is not None and ai_providers.incompatibility(chosen):
            raise AgentError(
                "ai_endpoint_incompatible",
                {"endpoint": chosen.get("label") or chosen.get("id") or ""},
            )
        if (
            chosen is not None
            and agent != ai_agents.BUILTIN_ID
            and ai_providers.builtin_only(chosen)
        ):
            # Chat Completions 的连接 Codex 不认：显式指到它也绝不起 CLI（注入是空的，CLI 会悄悄改用官方登录）
            raise AgentError("ai_agent_not_usable", {"agent": agent})
        if needs_login is not None:
            raise AgentError("ai_endpoint_needs_login", needs_login)
        if siwc_refused is not None:
            raise siwc_refused
        if hosted_ai.is_hosted(chosen):
            # Tavotto Agent：开任务失败（额度 / 每日上限 / 未授权 / 熔断 / 网络）= 一个安静的、带闭集码的结果（ADR 0200 §八），
            # 前端据此给「改用我自己的 key」/「X 号再试」两条路；放在去重之后，已受理请求的重发不受影响
            if (
                hosted is None
            ):  # 去重那一刻刚好翻了面（登记被删）：没有这次的任务，按网络不通处理，不带着空密钥去 spawn
                raise AgentError("ai_hosted_unavailable", {"reason": "network", "retry_at": None})
            if hosted.error is not None:
                raise AgentError("ai_hosted_unavailable", hosted.error.public())
        if agent == ai_agents.BUILTIN_ID:
            # 内置执行器必须显式指到一条内置循环能用的连接（没有「当前选中」这回事）
            if ai_providers.builtin_conn(chosen, model) is None:
                raise AgentError("ai_agent_not_usable", {"agent": agent})
        if not script_path.is_file():
            raise RuntimeError(f"脚本不存在: {script}")
        busy_sid = busy_session(script_path)
        if busy_sid is not None:
            # `session`：正在占着这份脚本的那次会话——前端据此接上它，而不是只能告诉用户「等一下」
            raise AgentError("ai_script_busy", {"script": script, "session": busy_sid})
        sid = uuid.uuid4().hex[:12]
        SNAP_DIR.mkdir(parents=True, exist_ok=True)
        _prune_snapshots()
        # 快照名只取文件名：`script` 是相对项目根的登记路径，可以带子目录
        # （`a/b/fig.py`），整串拼进来会在 SNAP_DIR 下隐式要求一串不存在的父目录，
        # copy2 当场 FileNotFoundError（#502）。sid 已保证唯一；回滚只认 sidecar
        # 里记的 `snapshot` 绝对路径，`_prune_snapshots` 按 `{sid}*` 收，都不依赖这里带路径。
        snap = SNAP_DIR / f"{sid}__{script_path.name}"
        shutil.copy2(script_path, snap)
        # sidecar：进程重启后 revert 仍可从磁盘找回（SESSIONS 只在内存）
        (SNAP_DIR / f"{sid}.json").write_text(
            json.dumps(
                {
                    "id": sid,
                    "agent": agent,
                    "script": script,
                    "script_path": str(script_path),
                    # 回滚要判「resolve 之后还在不在项目内」，得知道根在哪。
                    # 与 `ai_history.record_start` 的 project 同一个表达式。
                    "project": str(Path(figures_dir).resolve()),
                    "snapshot": str(snap),
                    "prompt": user_prompt,
                    "started": time.time(),
                    "model": model,
                    "effort": effort,
                    **(
                        {
                            "kind": "convert",
                            "source_language": convert.get("source_language") or "python",
                        }
                        if convert is not None
                        else {}
                    ),
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        cand = envelope = None
        convert_prompt = None
        #: 续跑后的一次修正（`correct_convert`）：候选是 `run_resume` 手里**已有**的那个，不是本会话建的——
        #: 本会话任何失败路径都不许删它（它的去留归 `run_resume`），所以下面清理一律用 `own`
        resumed = (convert or {}).get("resume")
        if resumed is not None:
            from . import ai_convert

            try:
                ai_convert.ensure_registered()
                cand = resumed["cand"]
                _mark_write_tool(agent, cand)
                convert_prompt = ai_convert.prompt_for(cand) + "\n\n" + resumed["note"]
                envelope = ai_convert.envelope_for(
                    agent=agent,
                    project_key=project_key,
                    cand=cand,
                    prompt=user_prompt,
                    rid=client_request_id,
                    correction_round=True,
                )
                problems = ai_convert.ADAPTER.validate(envelope)
                if problems:
                    raise RuntimeError(f"转换任务契约不合格: {','.join(problems)}")
            except BaseException:
                _drop_attempt_files(sid, snap)
                raise
        elif convert is not None:
            # 转换任务：候选 = 原脚本只读副本 + 将被新建的那一个文件；原脚本此后一个字节也不会被本会话改写
            from . import ai_convert

            try:
                ai_convert.ensure_registered()
                original_rel = convert.get("original_rel")
                original_path = None
                if original_rel:
                    got = projectenv.contained_path(figures_dir, original_rel)
                    original_path = Path(got) if got else None
                    if original_path is None:
                        original_rel = None
                cand = ai_convert.create_candidate(
                    sid,
                    script_path,
                    Path(figures_dir),
                    script,
                    library=convert.get("library") or None,
                    source_language=str(convert.get("source_language") or "python"),
                    original_path=original_path,
                    original_rel=original_rel,
                    reference_files=convert.get("reference_files") or (),
                )
                cand.extras.update(task_hooks or {})
                # 续跑后若要修正，要用与这次完全相同的连接（`_hold_meta` 把它存进候选 meta）
                cand.extras["ai"] = {
                    "agent": agent,
                    "model": model,
                    "effort": effort,
                    "endpoint_id": endpoint_id,
                }
                _mark_write_tool(agent, cand)
                convert_prompt = ai_convert.prompt_for(cand)
                envelope = ai_convert.envelope_for(
                    agent=agent,
                    project_key=project_key,
                    cand=cand,
                    prompt=user_prompt,
                    rid=client_request_id,
                )
                problems = ai_convert.ADAPTER.validate(envelope)
                if problems:
                    raise RuntimeError(f"转换任务契约不合格: {','.join(problems)}")
            except BaseException:
                _drop_attempt_files(sid, snap, cand)
                raise
        elif taf:
            # TAF：Agent 在候选工作区里改副本，过了提交前检查才写回（`ai_figure_edit` 模块说明）。候选建不起来就整条
            # 拒绝（还没 spawn、没登记），不静默退回原地修改——开关打开时用户要的就是隔离
            from . import ai_convert, ai_figure_edit

            try:
                ai_figure_edit.ensure_registered()
                cand = ai_figure_edit.create_candidate(sid, script_path, Path(figures_dir), script)
                if plan_only and plan_start is not None:
                    # 批注重改：Agent 从上一版候选接着改（候选副本，不是用户脚本）
                    cand.target.write_bytes(plan_start)
                    cand.extras["plan_start_bytes"] = plan_start
                cand.extras.update(task_hooks or {})
                # Bridge owns the dependency between conversion validation and
                # figure editing; the adapter itself must not import conversion.
                cand.extras["dependency_validation"] = ai_convert.run_validation
                cand.extras["dependency_installed_stopped"] = ai_convert.DEPS_INSTALLED_STOPPED
                # 目标范围（`figureverify.changes_outside_target`）：缺省按整张图（没选中东西 = 没有可核的范围）
                _ctx = context or {}
                cand.extras["target"] = {
                    "stem": _ctx.get("stem"),
                    "gid": _ctx.get("gid"),
                    "scope": _ctx.get("scope")
                    if _ctx.get("scope") in ("element", "axes")
                    else "figure",
                }
                envelope = ai_figure_edit.envelope_for(
                    agent=agent,
                    project_key=project_key,
                    script_rel=script,
                    prompt=user_prompt,
                    rid=client_request_id,
                    base_sha256=cand.base_sha256,
                )
                # 契约在 spawn 之前就验完：进程起来之后 `begin_registered` 不能再因为契约不合格而抛
                problems = ai_figure_edit.ADAPTER.validate(envelope)
                if problems:
                    raise RuntimeError(f"改图任务契约不合格: {','.join(problems)}")
            except BaseException:
                _drop_attempt_files(sid, snap, cand)
                raise
        own = cand if resumed is None else None  # 清理 / 收尾时才可以删的候选
        agent_cwd = str(cand.dir) if cand is not None else figures_dir
        if convert_prompt is not None:
            prompt = convert_prompt
        else:
            prompt = _build_prompt(
                cand.target_name if cand is not None else script, user_prompt, context, figures_dir
            )
            if cand is not None:
                prompt += "\n\n" + ai_figure_edit.prompt_note(cand)
            # 科学图形准则（docs/sciviz/）：只给改图，转换任务（ADR 0143）不加
            from . import ai_prompt_pack

            # 指令提到字体 / 字号才附（其余指令的提示词与冻结基准逐字一致）
            if fontuniform.mentions_font(user_prompt):
                prompt += "\n\n" + ai_prompt_pack.font_literals_note()
            prompt += "\n\n" + ai_prompt_pack.sciviz_note()
        # 用户附的参考图（ADR 0175）：不附图时这一段一行都不执行
        ref_note, ref_dirs, attachment_count = _attach_attachments(
            sid, cand if convert is None else None, attachments, attachment_files
        )
        if ref_note:
            prompt += "\n\n" + ref_note
        stderr_log = open(SNAP_DIR / f"{sid}.stderr.log", "wb", buffering=0)
        # Tavotto Agent：换上这次任务的通行证与网关下发的上限（`_respawn` 的修正轮复用同一个 `endpoint`，也就是同一个任务）
        endpoint = (hosted.record() if hosted is not None else None) or ai_providers.resolve(
            agent, endpoint_id
        )
        builtin = agent == ai_agents.BUILTIN_ID
        # 内置执行器要知道目标脚本（写权限收窄到它）；提示词走 stdin 不进 argv。两家 CLI 的调用形状一个字节不变
        # 转换任务（ADR 0143）：Agent 读候选里的原脚本副本、新建 `<原名>_matplotlib.py`；`check` 经 stdin/stdout 回调本进程的校验流水
        builtin_convert = builtin and convert is not None
        #: 内置执行器的 `check` IPC（stdin 第一行是 `{"prompt":…}`、stdin 保持打开）：转换恒有；改图要有候选工作区（TAF）才有——
        #: 没有候选就没有“提交前同一套检查”可调，不装 check（工具返回 not_available，与旧行为一致）
        builtin_ipc = builtin and (convert is not None or cand is not None)
        if builtin_convert:
            cmd_kw = {
                "target": Path(script).name,
                "task": "convert_to_editable",
                "output": cand.target_name,
                # 续跑后的修正：候选文件已经在，内置执行器要接着改它（与 `_respawn` 同一做法）
                **(
                    {"resume_output_sha256": hashlib.sha256(cand.new_bytes or b"").hexdigest()}
                    if resumed is not None and cand.new_bytes is not None
                    else {}
                ),
            }
        else:
            cmd_kw = {"target": cand.target_name if cand is not None else script} if builtin else {}
            if builtin_ipc:
                cmd_kw["check_ipc"] = True
        spend_cap = _spend_cap(task_hooks, endpoint) if builtin else None
        if spend_cap is not None:
            cmd_kw["max_spend_micro"] = spend_cap

        od_task = "convert_to_editable" if builtin_convert else "figure_edit"
        #: 按需取工具（ADR 0248 §三）：每个 runner 进程一份状态（修正轮重起 runner = 重新开始，runner 那边也是新的）
        od_context = agenttools_ondemand.Context(
            project=str(figures_dir),
            open_layout_host=(task_hooks or {}).get("layout_host"),
            writable=not plan_only,
            vision=not ai_attachments.known_text_only(model or (endpoint or {}).get("model")),
            script=script,
            project_id=str((context or {}).get("project_id") or ""),
            figure=dict((context or {}).get("figure") or {}),
            retire=(task_hooks or {}).get("retire"),
            settings_changed=(task_hooks or {}).get("settings_changed"),
        )
        od_context.stem = str((context or {}).get("stem") or "")
        od_context.save_outward = lambda items: ai_history.set_outward(sid, items)
        if on_event is not None:
            od_context.ui = lambda event, data: on_event(event, {"session": sid, **data})
        if attachment_count and convert is None:
            # 参考图复刻只认这次任务里用户附的文件（放进哪里见 `_attach_attachments`）
            folder = (
                Path(cand.dir) / ai_attachments.ATTACHMENTS_DIRNAME
                if cand is not None
                else ai_attachments.session_dir(sid)
            )
            if folder.is_dir():
                od_context.attachments = tuple(
                    f for f in sorted(folder.iterdir()) if f.is_file() and not f.is_symlink()
                )
        od_state: dict = {"session": agenttools_ondemand.Session(od_task, context=od_context)}

        def stdin_for(text: str) -> str | None:
            if not builtin:
                return None
            if not builtin_ipc:
                return text
            od_state["session"] = agenttools_ondemand.Session(od_task, context=od_context)
            first: dict = {"prompt": text}
            groups = agenttools_ondemand.blurbs_for(od_task, od_context)
            if groups:  # 没有可取的组就不带这个字段：runner 不装 more_tools，默认工具说明不变
                first["more_tools"] = groups
            return json.dumps(first) + "\n"

        stdin_text = stdin_for(prompt)
        # 转换会话：目标文件由 Tavotto 经 MCP 工具代写（Codex，所有平台；`convertwrite.py`）。令牌只进子进程环境
        convert_mcp, convert_token = (
            _convert_write_grant(agent, sid, cand) if convert is not None else (None, "")
        )
        if convert_mcp is not None:
            cmd_kw["convert_mcp"] = convert_mcp
        if convert is not None:
            # 是否转换任务与设置值**显式**传给适配器（它不读全局配置）；是否真生效（仅 Windows）由适配器判
            cmd_kw["convert_task"] = True
            cmd_kw["convert_unsandboxed"] = config.convert_unsandboxed_windows()
        if ref_dirs:
            cmd_kw["read_dirs"] = ref_dirs
        cmd, extra_env = _cmd(
            agent, prompt, agent_cwd, model=model, effort=effort, endpoint=endpoint, **cmd_kw
        )
        # 提示词按**值**从日志里摘掉（它在命令行里的位置各家不同：codex 在末尾、
        # claude 在 `-p` 后面）。按 agent 写死下标那种做法，加第三个 Agent 时
        # 会静默把用户的提示词整条写进日志。
        LOG.info(
            "AI 任务命令: %s（接口: %s）",
            " ".join("<prompt>" if part == prompt else part for part in cmd),
            endpoint["label"] if endpoint else "CLI 默认",
        )
        # cmd[0] 是 CLI 可执行（或 node），末尾是提示词——PATH 增强按 cmd[0] 算
        env = _spawn_env(cmd[0], extra_env)
        if convert_token:
            env[convertwrite.CONVERT_TOKEN_ENV] = convert_token
        # **先把幂等记录写进库、再启动进程**：写库失败（SQLite 被锁 / 满 / 损坏）就根本不 spawn，
        # 调用方拿到的是「明确没执行」。反过来先 spawn 再写库，写库一抛，CLI 已经在改脚本、前端却当它
        # 被拒绝而换新 id 重试——同一条修改执行两次（Codex #1098）。
        ctx = context or {}
        ensure_owner_loop()  # 行写下的那一刻就有心跳在跟（别的进程据此判属主死活、并把取消意图交给它）
        try:
            started = ai_history.record_start(
                {
                    "id": sid,
                    "project": project_key,
                    "canvas": ctx.get("canvas"),
                    "panel": ctx.get("stem"),
                    "element": ctx.get("gid"),
                    "provider": agent,
                    "model": model,
                    "effort": effort,
                    "scope": ctx.get("scope"),
                    "target": ctx.get("target"),
                    "script": script,
                    "prompt": user_prompt,
                    "snapshot_path": str(snap),
                    "client_request_id": client_request_id,
                    "attachment_count": attachment_count,
                    # 修改方案的脚本修改（PR 6）：历史库照记（审计），带标；历史列表与对账接口不列它
                    **({"plan_only": True} if plan_only else {}),
                    **(
                        {
                            "task_type": envelope.task_type,
                            "phase": "executing",
                            "envelope": envelope.to_dict(include_intent=False),
                            "parent_task_id": envelope.parent_task_id,
                        }
                        if envelope is not None
                        else {}
                    ),
                }
            )
        except ai_history.ScriptBusy:
            # 另一个服务进程里同一脚本上有属主还活着的 running 会话（进程内的 `script_busy` 看不到它）
            stderr_log.close()
            _drop_attempt_files(sid, snap, own)
            raise AgentError("ai_script_busy", {"script": script}) from None
        except BaseException:
            # record_start 抛了（SQLite 锁住 / 磁盘满）：什么都没登记、也不 spawn——为这次尝试备好的快照 / sidecar / 日志
            # 一并清掉，不留半成品去挤占 `_prune_snapshots` 的保留名额
            stderr_log.close()
            _drop_attempt_files(sid, snap, own)
            raise
        if isinstance(started, tuple) and not started[0] and started[1] == ai_history.SUPERSEDED:
            # 并发里被新指令取代的 rid：不 spawn（与上面的快速路径同一个结局）
            stderr_log.close()
            _drop_attempt_files(sid, snap, own)
            raise AgentError("ai_request_superseded")
        if isinstance(started, tuple) and not started[0]:
            # 别的调用者（可能是另一个共用数据目录的 Tavotto 进程）已经原子预留了这个 (项目, 请求 id)：
            # 不 spawn，清掉这次为它准备的快照 / sidecar / 日志，按去重语义回既有会话
            stderr_log.close()
            _drop_attempt_files(sid, snap, own)
            raise DuplicateRequest(started[1])
        # 执行追踪（ADR 0151）：账本原子预留成功之后才开——重复请求走上面的去重，不会生出第二份执行，也就没有第二份 Trace
        trace = exectrace.begin(
            "ai_task",
            task_ref=sid,
            session_ref=client_request_id,
            scope=exectrace.scope_for(project_key),
        )
        trace.point("accept", "phase", exectrace.STATUS_OK, attributes={"agent": agent})
        task_run = None
        try:
            if envelope is not None:
                # **spawn 之前**挂进 Task Core 的运行表（#1232）：它若抛，登记行与「开始」一起失败、同一处收成终态，不留
                # 一条永远 running 的行，也没有已起来却没人管的进程。会话进 SESSIONS 之前运行表里已有它，
                # `cancel()` 能看到会话时一定也能取消这个任务。
                from . import ai_tasks

                task_run = ai_tasks.begin_registered(sid, envelope, clock=_task_clock(sid))
                od_context.cancelled = task_run.cancel_event.is_set
                if builtin_ipc:
                    # 内置执行器的 `check` 在 spawn 之后、消费它的输出期间就会跑校验（早于编排器的 `_render` 挂取消标记）：
                    # 会话的取消标记要在 spawn 前就挂到候选上，取消才会中止校验的 worker 与依赖安装
                    cand.extras["cancel"] = task_run.cancel_event
            proc = _popen(cmd, agent_cwd, env, stderr_log, stdin_text, builtin_ipc)
            _SPAWN_MARK.started = True  # 进程已经起来了：此后任何异常都不能再清账本行
        except BaseException as exc:
            # 记录已落库而进程没起来：标成失败，不是删掉——「查询」要查得到它，且明确是没执行
            stderr_log.close()
            if task_run is not None:
                ai_tasks.discard_registered(sid)
            trace.finish(exectrace.STATUS_FAILED, error_code="agent_spawn_failed")
            ai_history.record_end_or_defer(
                sid,
                functools.partial(
                    ai_history.record_end,
                    sid,
                    "failed",
                    error=str(exc),
                    ended_ms=int(time.time() * 1000),
                ),
            )
            _ledger_write(  # 窗口里到的取消意图随终态收尾，不悬挂
                "取消结果", sid, functools.partial(ai_history.record_cancel_result, sid, "failed")
            )
            if own is not None:
                _remove_cand(own)
            raise
        sess = {
            "id": sid,
            "agent": agent,
            "script": script,
            "prompt": user_prompt,
            "script_path": str(script_path),
            "status": "running",
            "transcript": [],
            "diff": "",
            "changed": False,
            "refresh": {"status": "pending"},
            "model": model,
            "effort": effort,
            "snapshot": str(snap),
            "project": str(Path(figures_dir).resolve()),
            "proc": proc,
            #: 按需取工具的上下文（量子图的临时 worker / 目录在它里面；`_finish_session` 收掉）
            "od_context": od_context,
            #: 谁能回答本任务的确认卡（发起任务的页面登录，`app._card_login`）；None = 这条路不出卡
            "card_owner": card_owner,
            "card_project": od_context.project_id,
            #: 观察到进程（连同进程组）确实退出之后才置位；之前 `script_busy` 一律算忙
            "exited": threading.Event(),
            "started": time.time(),
            "client_request_id": client_request_id,
            #: `_pump` 收尾（changed / diff / refresh 都确定、已落库）之后才为 True；会话详情据此告诉前端「这是不是终态快照」
            "final": False,
            #: 执行追踪（只观察；`SESSION_INTERNAL_KEYS`，不进任何响应）。终局在 `_finish_session` 冻结
            "trace": trace,
            #: 本会话的内置 AI 结算（执行器 usage 事件里的 `charged_micro` 累计；`SESSION_INTERNAL_KEYS`，只给 `plan_outcome`）
            "spend": {
                "micro": 0,
                "unknown": False,
                "request_budget_micro": (
                    hosted.grant.request_budget_micro
                    if hosted is not None and hosted.grant
                    else None
                ),
            },
        }
        if convert is not None:
            sess["kind"] = "convert"
        if attachment_count:
            sess["attachment_count"] = (
                attachment_count  # 对外只给张数（`SESSION_DTO_KEYS`）；图片本身不进会话 / 历史
            )
        if task_run is not None:
            #: 对外：任务类型与结局摘要（收尾时补全）；对内：候选与 Task Core 的运行对象（`SESSION_INTERNAL_KEYS`）
            sess["task"] = {"task_type": envelope.task_type, "outcome": None}
            sess["taf"] = {
                "cand": cand,
                "run": task_run,
                **({"plan_only": True} if plan_only else {}),
            }
            task_run.trace = trace
        SESSIONS[sid] = sess
    # `record_start` 提交之后、上一行之前，别的进程可能已经写了取消意图（tick 看到会话不在内存里就不消费它）：入内存后立刻补一次，
    # 不等下一个 tick。用户已被告知"取消已接受"，任务不能因为这个窗口跑完
    try:
        _execute_cancel_intent(sid)
    except Exception:  # noqa: BLE001 — 进程已起来，这里不能让 run() 抛；下一个 tick 仍会再试
        LOG.exception("入内存后检查取消意图失败（session %s）", sid)
    emit = on_event or (lambda *_: None)

    log_state = {"log": stderr_log, "start": 0}
    convert_checks = 0

    def _answer_check() -> None:
        """内置执行器的 `check`：跑 ADR 0143 的校验流水（`run_validation`，候选工作区里），把结论写回它的 stdin。"""
        from . import ai_convert, ai_figure_edit
        from .agent_runner.tools import CONVERT_MAX_CHECKS

        nonlocal convert_checks
        evidence = []
        try:
            if builtin_convert:
                if convert_checks >= CONVERT_MAX_CHECKS:
                    ok, report = False, "check_budget"
                else:
                    convert_checks += 1
                    ok, report = ai_convert.agent_check(cand, evidence=evidence)
            else:
                ok, report = ai_figure_edit.agent_check(
                    cand, ai_convert.run_validation, data_change_allowed=bool(plan_only)
                )
        except Exception:  # noqa: BLE001 - 校验流水自身出错：告诉 Agent 不通过，不拖垮会话
            LOG.exception("内置执行器的 check 回调出错（session %s）", sid)
            ok, report = False, "check_failed"
        reply = (
            json.dumps(
                {"ok": ok, "report": report, "images": [img.as_dict() for img in evidence]},
                ensure_ascii=True,
            )
            + "\n"
        )
        try:
            pipe = sess["proc"].stdin
            pipe.write(reply)
            pipe.flush()
        except (OSError, ValueError, AttributeError):
            pass  # 子进程已经退出

    def _answer_tool_request(msg: dict, run_span) -> None:
        """内置执行器的 `tool_request`（ADR 0248 §四）：按目录与档位判断能不能给，写回一行 `tool_reply`。
        对外 / 写用户环境档的动作要确认卡（`_confirm`）；没有页面登录可认的任务、只读任务 = 一律不执行。"""
        before = agentconfirm.waited(sid)
        reply, facts = agenttools_ondemand.handle(
            od_state["session"],
            msg,
            confirm=None
            if plan_only or sess["card_owner"] is None
            else functools.partial(_confirm_card, sess, emit),
        )
        waited = agentconfirm.waited(sid) - before
        if waited > 0:
            reply["waited_s"] = round(waited, 1)  # 执行器据此把等待从自己的时限里扣掉
        trace_attrs = {
            k: v for k, v in (("tool", facts["tool"]), ("tool_group", facts["group"])) if v
        }
        try:
            trace.event("tool_requested", span_id=run_span, attributes=trace_attrs)
            trace.event(
                "tool_returned",
                span_id=run_span,
                attributes={**trace_attrs, "exit_ok": bool(reply.get("ok"))},
            )
        except Exception:  # noqa: BLE001 —— 观察失败不影响会话
            pass
        try:
            pipe = sess["proc"].stdin
            pipe.write(json.dumps(reply, ensure_ascii=True) + "\n")
            pipe.flush()
        except (OSError, ValueError, AttributeError):
            pass  # 子进程已经退出

    # 改图助手的任务清单（只给改图：转换有自己的三步、修改方案卡的脚本修改有自己的阶段）
    edit_stage: _EditStage | None = None
    if (
        convert is None
        and not plan_only
        and (envelope is None or envelope.task_type == "figure_edit")
    ):
        try:
            if cand is not None:
                edit_stage = _EditStage(sess, emit, cand.target, cand.base_bytes)
            else:
                edit_stage = _EditStage(sess, emit, script_path, snap.read_bytes())
        except Exception:  # noqa: BLE001 —— 进度提示建不起来就不给，会话照常
            edit_stage = None

    agent_runs = [0]

    def _reap_attempt(*, abort: bool) -> None:
        if sess["exited"].is_set():
            return
        current = sess["proc"]
        if abort:
            _terminate(sess)
        _await_exit(sess)
        # The session stays available for undo. Do not keep the prompt/check
        # pipe and stdout alive with it. Other users of _await_exit still have
        # separate reader threads at that point and own their own streams.
        for stream in (getattr(current, "stdin", None), getattr(current, "stdout", None)):
            if stream is not None:
                try:
                    stream.close()
                except (OSError, ValueError, AttributeError):
                    pass  # broken pipe after cancellation or a non-file test double

    def _consume():
        if sess["exited"].is_set():
            return  # cancelled before _respawn started another attempt
        try:
            _consume_attempt()
        finally:
            # Task Core may catch a delivery/decoding error and discard the
            # candidate without propagating it to _pump. Reap before it can.
            _reap_attempt(abort=True)

    def _consume_attempt():
        # `endpoint_backed`：这次是不是真的走第三方接口（判据问注入方自己，与 `_agent_caps` 同一条）——适配器据此决定
        # 某些失败码算不算数（Codex 的 404：官方登录下是「CLI 太旧不认识型号」，第三方接口下多半是地址错）
        st: dict = {
            "endpoint_backed": bool(endpoint)
            and any(ai_providers.spawn_overrides(agent, endpoint, model))
        }
        sess.pop("runner_error", None)
        sess.pop("runner_detail", None)
        sess.pop("failure_category", None)
        proc = sess["proc"]
        complete = threading.Event()
        agent_runs[0] += 1
        # 一次 CLI 进程 = 一个 agent_run（修正轮是 attempt 递增的兄弟）。第三方 CLI 的内部步骤看不见：只记外层区间 + opaque
        run_span = trace.start_span(
            "agent_run",
            "agent",
            attempt=agent_runs[0],
            attributes={"agent": agent, "opaque": agent != ai_agents.BUILTIN_ID},
        )
        # 第三方 CLI 的运行事实（只有数字 / 闭集码）：与 `_classify` 读同一条 stdout，进 agent_run span 与会话结束日志
        run_facts = (
            None if agent == ai_agents.BUILTIN_ID else _run_facts(agent, agent_cwd, cand, script)
        )
        # 进行中的累计器给会话详情判“长时间静默的生成”（`get()` → `task.activity`）；结束后摘掉
        sess["cli_live"] = run_facts

        def expire():
            # A silent process (or one holding a partial line) never reaches a
            # timeout check inside the stdout iterator. Watch independently.
            if complete.is_set() or sess["proc"] is not proc or sess["status"] != "running":
                return
            # 等用户确认的时间不算任务时限（卡自己另有上限）
            left = limit_s + agentconfirm.waited(sid) - (time.time() - sess["started"])
            if agentconfirm.waiting(sid) or left > 0.5:
                _arm(max(left, 1.0))
                return
            sess["status"] = "timeout"
            _terminate(sess)

        def _arm(seconds: float) -> None:
            timers[:] = [threading.Timer(seconds, expire)]
            timers[0].daemon = True
            timers[0].start()

        # 转换任务按源脚本规模放宽（`ai_convert.convert_timeout_s`，envelope_for 写进候选）；其它任务仍是基线
        limit_s = TIMEOUT_S + int(getattr(cand, "extras", {}).get("timeout_extra_s") or 0)
        timers: list[threading.Timer] = []
        _arm(max(0.0, limit_s - (time.time() - sess["started"])))
        silence = _SilenceWatch(sid, emit, complete, clock=_task_clock(sid))
        silence.start()
        try:
            for line in proc.stdout:
                silence.touch()
                if edit_stage is not None:
                    edit_stage.poll()
                line = line.rstrip("\n")
                if not line.strip():
                    continue
                if builtin_ipc and '"check_request"' in line:
                    _answer_check()
                    continue
                if builtin_ipc and '"tool_request"' in line:
                    request = _parse_tool_request(line)
                    if request is not None:
                        _answer_tool_request(request, run_span)
                        continue
                if agent == ai_agents.BUILTIN_ID:
                    _trace_runner_event(trace, run_span, line, model, endpoint)
                    _note_spend(sess, line, endpoint)
                elif run_facts is not None:
                    run_facts.observe(line)
                for kind, text in _classify(agent, line, st):
                    if not text:
                        continue
                    if kind != "delta":  # delta only streams; transcript keeps final text
                        sess["transcript"].append({"kind": kind, "text": text})
                    emit("ai.delta", {"session": sid, "kind": kind, "text": text})
            _reap_attempt(abort=False)
            if edit_stage is not None:
                edit_stage.exited()
            if (
                agent == ai_agents.BUILTIN_ID
                and endpoint
                and not ai_providers.is_siwc(
                    endpoint
                )  # SIWC 不换协议、不降字段：没有可落盘的自救回报
                and st.get("runner_report")
            ):
                # 进程已退出：把 runner 的自救回报（换协议 / 长度字段 / 被剥字段）落进记录，下次直接用；失败不影响会话
                try:
                    ai_providers.apply_runtime_report(
                        str(endpoint.get("id") or ""),
                        model=str(model or endpoint.get("default_model") or ""),
                        report=st["runner_report"],
                        base_url=str(endpoint.get("base_url") or ""),
                    )
                    invalidate_capabilities()
                except Exception:  # noqa: BLE001
                    LOG.warning("runner 自救回报落盘失败", exc_info=True)
            if st.get("runner_error"):  # 内置执行器与 Codex / Claude 适配器都可能写
                sess["runner_error"] = st["runner_error"]
                sess["runner_detail"] = st.get("runner_detail")
                _siwc_after_runner_error(endpoint, st["runner_error"])
        finally:
            complete.set()
            timers[0].cancel()
            log_state["log"].close()
            if agent != ai_agents.BUILTIN_ID and proc.returncode:
                try:
                    with (SNAP_DIR / f"{sid}.stderr.log").open(
                        encoding="utf-8", errors="replace"
                    ) as err:
                        err.seek(0, os.SEEK_END)
                        end = err.tell()
                        err.seek(max(log_state["start"], end - 65536))
                        sess["failure_category"] = cli_failure.consume(err)
                except (OSError, ValueError):
                    sess["failure_category"] = "other"
            sess.pop("cli_live", None)
            snapshot = None
            if run_facts is not None:
                try:
                    snapshot = run_facts.snapshot(_is_relay(endpoint))
                    if (
                        convert_mcp is not None
                    ):  # Tavotto 代写目标的工具是否成功写过（权威事实在 `convertwrite`，不看事件）
                        snapshot["target_tool_ok"] = convertwrite.ok(sid)
                    snapshot["sandbox_mode"] = ai_agents.sandbox_mode_of(cmd)
                    sess.setdefault("cli_runs", []).append(snapshot)
                    if cand is not None and hasattr(cand, "extras"):
                        # 写入被拒的失败码要读它（`ai_convert.write_denied`）：提交前检查在进程结束之后才跑
                        cand.extras["run_facts"] = ai_agents.merge_run_facts(sess["cli_runs"])
                except Exception:  # noqa: BLE001 —— 事实采集不影响会话
                    snapshot = None
            _trace_agent_exit(trace, run_span, sess, proc, snapshot)

    def _respawn(note: str) -> None:
        """TAF 有界修正：在同一个候选目录里、带着原提示词 + 修正指令再起一次 CLI（Phase 4，`ai_tasks._admit_correction`
        已准入并记了账）。与首次 spawn 同一套参数（`_popen`）；会话的 `proc` 换成新进程，`exited` 先清——之后取消要等
        **这个**进程退出，`script_busy` 才放行。

        取消与换进程的竞争：`cancel` 先在任务上置取消、再 `_terminate(sess["proc"])`。新进程登记进会话之后再复查一次取消，
        两边总有一边看到对方：要么 `cancel` 杀的就是新进程，要么这里看到取消标记自己杀掉。"""
        if task_run.cancelled():
            return  # 已取消，wait 跳过已收尾的上一轮，由编排器按取消收尾
        # 界面的「正在自动修正」：会话详情（刷新后接回）读 `task.phase`，在线的标签页收 `ai.task`
        sess["task"] = {**sess["task"], "phase": "correcting"}
        if edit_stage is not None:
            edit_stage.correcting()
        emit(
            "ai.task",
            {"session": sid, "task_type": sess["task"]["task_type"], "phase": "correcting"},
        )
        if task_run.cancelled():
            return  # the progress callback may itself switch projects or cancel
        again = prompt + "\n\n" + note
        correction_kw = dict(cmd_kw)
        if correction_kw.get("max_spend_micro") is not None:
            # 修正轮是同一个任务的新进程：上限是整任务的，这里只给剩下的（花费未知 = 不再放行）
            sp = sess["spend"]
            correction_kw["max_spend_micro"] = (
                0 if sp["unknown"] else max(0, int(spend_cap or 0) - int(sp["micro"]))
            )
        if builtin_convert:
            correction_kw.update(
                resume_output_sha256=(
                    hashlib.sha256(cand.new_bytes).hexdigest() if cand.new_bytes is not None else ""
                ),
                checks_used=convert_checks,
            )
            again += "\n继续修正现有候选文件，先读取它；此前已用的 check 次数不会重置。"
        cmd2, extra2 = _cmd(
            agent, again, agent_cwd, model=model, effort=effort, endpoint=endpoint, **correction_kw
        )
        LOG.info(
            "AI 任务修正命令: %s", " ".join("<prompt>" if part == again else part for part in cmd2)
        )
        env2 = {
            **_spawn_env(cmd2[0], extra2),
            **({convertwrite.CONVERT_TOKEN_ENV: convert_token} if convert_token else {}),
        }
        stdin2 = stdin_for(again)
        if task_run.cancelled():
            return  # discovery and environment preparation can outlast a cancellation
        log_state["log"] = open(SNAP_DIR / f"{sid}.stderr.log", "ab", buffering=0)
        log_state["start"] = log_state["log"].tell()
        sess["exited"].clear()
        try:
            sess["proc"] = _popen(
                cmd2,
                agent_cwd,
                env2,
                log_state["log"],
                stdin2,
                builtin_ipc,
            )
        except BaseException:
            sess["exited"].set()  # 没起来：没有要等的进程
            log_state["log"].close()
            raise
        if task_run.cancelled():
            _terminate(sess)

    def _pump():
        task = None
        try:
            if task_run is None:
                _consume()
            else:
                task = _drive_task(sess, task_run, cand, _consume, on_changed, script, _respawn)
            if task is not None and sess["taf"].get("plan_only"):
                sess["taf"]["overreach"] = _plan_guard(cand, snap)
            # 「这次 AI 改完的那一版」：回滚只认它（STATE-09）。在 `ai.done` 之前记下，
            # 前端收到完成事件后立刻点回滚也有据可查；sidecar 一并记，重启后照样认。
            dependency_edit = (
                task is not None
                and cand is not None
                and (
                    cand.extras.get("missing_dependency_check")
                    or cand.extras.get("dependency_validated_sha256")
                )
            )
            if dependency_edit:
                # During dependency planning another process may edit the
                # project. Only bytes this task committed belong to the AI.
                result_bytes = cand.new_bytes if cand.committed else cand.base_bytes
                assert result_bytes is not None
                _record_after(sess, result_bytes)
                new_text = result_bytes.decode("utf-8", errors="replace")
                old_text = cand.base_bytes.decode("utf-8", errors="replace")
            else:
                _record_after(sess, script_path.read_bytes())
                new_text = script_path.read_text(encoding="utf-8", errors="replace")
                old_text = snap.read_text(encoding="utf-8", errors="replace")
            sess["changed"] = new_text != old_text
            sess["diff"] = "".join(
                difflib.unified_diff(
                    old_text.splitlines(keepends=True),
                    new_text.splitlines(keepends=True),
                    fromfile=f"{script} (修改前)",
                    tofile=f"{script} (修改后)",
                    n=3,
                )
            )
            if task is not None:
                _settle_task(sess, task)
            elif sess["status"] == "running":
                sess["status"] = "done" if proc.returncode == 0 else "failed"
                # 没走 TAF 时失败码也要随终态出去（适配器从结构化字段归出来的 `runner_error`）：否则 CLI 的
                # 凭据失效 / 额度 / 型号用不了到了失败卡上只剩一个「失败」，主按钮也对不上
                if (
                    sess["status"] == "failed"
                    and sess.get("runner_error")
                    and not sess.get("error")
                ):
                    sess["error"] = sess["runner_error"]
            # 从这里到终态之间 status 已经定了、界面还显示进行中：这段里点「停止」= 放弃收尾的事（建议卡），不改结局
            sess["finishing"] = threading.Event()
            # 文件变了就接统一刷新——**不看 status**：CLI 超时 / 非零退出但文件
            # 已经改了，磁盘上的事实就是改了，watcher 迟早也会看到它。刷新在
            # `ai.done` 之前做完，前端收到那条事件时后端的注册表已经是新的。
            # TAF 提交时已经刷新过（`BridgeExecutor.commit`），用那一次的结局，不刷两遍
            if task is not None and cand.committed:
                sess["refresh"] = cand.refresh or {"status": REFRESH_NOT_WIRED}
            else:
                sess["refresh"] = refresh_outcome(on_changed, script, sess["changed"])
            _finish_on_demand(sess)
            LOG.info(
                "AI 会话结束: %s %s status=%s changed=%s refresh=%s exit=%s runner=%s runner_detail=%s "
                "unmet=%s unmet_reasons=%s stderr_bytes=%s stderr_codes=%s "
                "cli_events=%s cli_cmds=%s cli_cmds_failed=%s cli_cmds_declined=%s cli_cmds_open=%s "
                "cli_file_changes=%s cli_files_in=%s cli_files_out=%s cli_target_touched=%s cli_target_on_disk=%s cli_target_bytes=%s "
                "cli_errors=%s cli_turns_failed=%s cli_last_event=%s cli_last_item=%s "
                "cli_first_event_ms=%s cli_max_gap_ms=%s cli_idle_end_ms=%s endpoint=%s cli_target_tool_ok=%s sandbox_mode=%s cli_fail_status=%s",
                agent,
                script,
                sess["status"],
                sess["changed"],
                sess["refresh"]["status"],
                *_end_facts(sess, sess.get("proc") or proc, sid, agent == ai_agents.BUILTIN_ID),
                *_cli_log_facts(sess),
            )
            # changed / diff / refresh 此刻才全部确定：`final` 之前的快照（包括 cancel 之后立刻变成 cancelled 的）不是终态
            _finish_session(sess, task_result=task["task_result"] if task else None)
            emit(
                "ai.done",
                {
                    "session": sid,
                    "status": sess["status"],
                    "changed": sess["changed"],
                    "diff": sess["diff"],
                    "script": script,
                    "refresh": sess["refresh"],
                    "rev": sess.get("rev"),
                    # 失败码随终态一起推（TVD-VSNF）：前端只靠这条事件收尾，缺了它「AI 没跑起来」会被说成「没通过写回前检查」
                    **({"error": sess["error"]} if sess.get("error") else {}),
                    **(
                        {"task": dict(sess["task"])}
                        if task is not None or (sess.get("task") or {}).get("outward")
                        else {}
                    ),
                },
            )
        except Exception as exc:  # noqa: BLE001
            _reap_attempt(abort=True)
            sess["status"] = "failed"
            sess["changed"] = False
            sess["diff"] = ""
            sess["refresh"] = sess.get("refresh") or {"status": "skipped"}
            _finish_session(sess, error=str(exc))
            emit(
                "ai.done",
                {
                    "session": sid,
                    "status": "failed",
                    "changed": False,
                    "diff": "",
                    "error": str(exc),
                    "script": script,
                    "refresh": sess["refresh"],
                    "rev": sess.get("rev"),
                    **(
                        {"task": dict(sess["task"])}
                        if any((sess.get("task") or {}).get(k) for k in _SIDE_EFFECTS)
                        else {}
                    ),
                },
            )
        finally:
            if cand is not None:
                _release_cand(cand)
            if hosted is not None:
                hosted.close()  # 内置 AI 任务：任何结局（完成 / 失败 / 取消 / 超时）都在这里关，网关立即记账

    threading.Thread(target=_pump, daemon=True, name=f"ai-{sid}").start()
    return sid


def correct_convert(cand, note: str, project: str, cancel: threading.Event) -> dict:
    """转换候选在「装完依赖后的续跑」里校验没过、而失败属于可修正的闭集（`ai_convert.run_resume`）：跟原转换会话同一个连接
    （Agent / 模型 / 强度 / 接口，`cand.extras["ai"]`，缺则取历史库那一行）再起**一次**会话，在**同一个候选**上带着修正指令改，
    走 Task Core（执行 → 提交前检查 → 提交 / 丢弃），预算只有这一轮（`envelope_for(correction_round=True)`）。
    阻塞到会话终态；`cancel`（续跑的取消标记）置位 = 取消这个会话（先问 Task Core、再杀进程组，与用户在界面点停止同一条路）。
    起不来（Agent 不可用 / 脚本忙 / 登记失败）抛 `AgentError` / `RuntimeError`，由调用方保留原失败。
    回 `{"session": sid, "status": 会话终态, "outcome": 任务结局 | None}`；候选的去留（ready / hold / 失败）看 `cand` 本身。"""
    conn = dict(cand.extras.get("ai") or {})
    row = ai_history.get(cand.sid) or {}
    agent = conn.get("agent") or row.get("provider")
    if not agent:
        raise RuntimeError("原转换会话的连接已不可考")
    sid = run(
        str(agent),
        cand.script_rel,
        str(row.get("prompt") or ""),
        project,
        model=conn.get("model", row.get("model")) or None,
        effort=conn.get("effort", row.get("effort")) or None,
        endpoint_id=conn.get("endpoint_id"),
        convert={"resume": {"cand": cand, "note": note}},
    )
    asked = False
    while True:
        sess = SESSIONS.get(sid)
        if sess is None or sess.get("final"):
            break
        if cancel.is_set() and not asked:
            asked = (
                cancel_detailed(sid, project)["ok"] or asked
            )  # 已进入提交则不被接受：照常等它收尾
        time.sleep(CORRECTION_POLL_S)
    sess = sess or {}
    return {
        "session": sid,
        "status": sess.get("status"),
        "outcome": (sess.get("task") or {}).get("outcome"),
    }


#: `correct_convert` 等会话终态的轮询间隔（秒）
CORRECTION_POLL_S = 0.05


def _drive_task(sess: dict, task_run, cand, consume, on_changed, script: str, respawn=None) -> dict:
    """TAF 改图：把这次 CLI 运行交给 Task Core 推进（执行 → 提交前检查 → 提交 → 提交后检查），回 `drive_registered` 的结果。"""
    from . import ai_figure_edit, ai_tasks

    consumed: list[bool] = []

    def wait() -> None:
        consumed.append(True)
        consume()
        if sess["taf"].get("plan_only") and (
            not task_run.cancelled() or sess["taf"].get("keep_partial")
        ):
            # （`keep_partial`：被新一代替代而取消的旧代次，ADR 0243 §六 24——取消了也要收下这份半成品交给新一代）
            # 每次 Agent 进程退出都记下它留在候选里的字节（ADR 0243 §四 13）：额度 / 轮数用完、截断、非零退出时编排器随后会
            # 丢弃候选目录，这份字节是脚本方案接力的起点；首次执行与有界修正共用这个 wait，两条路都覆盖
            _capture_plan_partial(cand)
        if sess["status"] == "timeout":
            raise ai_tasks.TaskError("timeout", "agent")
        if task_run.cancelled() or sess["status"] in ("cancelled", "interrupted"):
            # 取消已经挂在任务上（`cancel` / `interrupt_all` 先问 Task Core、再杀进程），编排器随即丢弃候选。先看任务的取消标记
            # 再看退出码：Windows 上被杀的进程退出码非零，且这一刻 `cancel` 可能还没来得及把会话改成 cancelled
            return
        if sess["proc"].returncode != 0:
            raise ai_tasks.TaskError(
                sess.get("runner_error") or "agent_exit_nonzero", str(sess["proc"].returncode)
            )

    from . import ai_convert

    if isinstance(cand, ai_convert.ConvertCandidate):
        executor = ai_convert.ConvertExecutor(
            sess["agent"],
            cand,
            wait=wait,
            refresh=lambda: {"status": REFRESH_SKIPPED},  # 没写用户文件，没有可刷新的
            respawn=respawn,
            transcript=lambda: sess["transcript"],  # Agent 停下说明（needs_input 标记）从这里读
        )
    elif sess["taf"].get("plan_only"):
        executor = ai_figure_edit.PlanOnlyExecutor(
            sess["agent"],
            cand,
            wait=wait,
            refresh=lambda: {"status": REFRESH_SKIPPED},
            respawn=respawn,
        )
    else:
        executor = ai_figure_edit.BridgeExecutor(
            sess["agent"],
            cand,
            wait=wait,
            refresh=lambda: refresh_outcome(on_changed, script, True),
            respawn=respawn,
        )
    try:
        return ai_tasks.drive_registered(task_run, executor)
    finally:
        if not consumed:
            # 起跑前就被取消 / 超时：编排器没调 execute。进程（已被 `_terminate`）照样要读空输出、等到退出——否则
            # `exited` 永远不置位，`script_busy` 把这份脚本一直判成忙
            consume()


def discard_held_figure_edit(sid: str, project: str) -> None:
    from . import ai_figure_edit

    with _REQUEST_LOCK:
        sess = SESSIONS.get(sid)
        cand = ((sess or {}).get("taf") or {}).get("cand")
        if (
            sess is None
            or sess.get("project") != str(Path(project).resolve())
            or not isinstance(cand, ai_figure_edit.Candidate)
            or not isinstance(cand.hold, dict)
            or cand.extras.get("resume_sid")
        ):
            raise AgentError("ai_candidate_unavailable")
        cand.hold = None
        _remove_cand(cand)


def resume_figure_edit(
    sid: str, project: str, confirmed_impact: str, *, resolve, on_changed, on_event
) -> str:
    """Continue a held edit without running the model again.

    A fresh history row reserves the script across processes, and the usual
    task gate owns cancellation, verification, commit and the final snapshot.
    """
    from . import ai_convert, ai_figure_edit, ai_tasks

    project = str(Path(project).resolve())
    prior = SESSIONS.get(sid)
    cand = ((prior or {}).get("taf") or {}).get("cand")
    if (
        prior is None
        or prior.get("project") != project
        or not isinstance(cand, ai_figure_edit.Candidate)
    ):
        raise AgentError("ai_candidate_unavailable")
    # Same order as run(): the script lock precedes _REQUEST_LOCK.
    with script_guard(cand.script_path), _REQUEST_LOCK:
        if SESSIONS.get(sid) is not prior or not prior.get("final"):
            raise AgentError("ai_candidate_unavailable")
        previous = cand.extras.get("resume_refs", {}).get(sid)
        if previous:
            return previous
        if not isinstance(cand.hold, dict) or cand.extras.get("resume_sid"):
            raise AgentError("ai_candidate_unavailable")
        observed = cand.extras.get("missing_dependency_check") or {}
        precheck = ai_figure_edit.ADAPTER._precommit(cand)
        if (
            not cand.target.is_file()
            or cand.target.is_symlink()
            or _sha256(cand.target.read_bytes()) != observed.get("sha256")
            or cand.script_path.read_bytes() != cand.base_bytes
            or not ai_tasks.precommit_admits(precheck)
        ):
            raise AgentError("ai_candidate_changed")
        busy = busy_session(cand.script_path)
        if busy:
            raise AgentError("ai_script_busy", {"script": cand.script_rel, "session": busy})
        new_sid = uuid.uuid4().hex[:12]
        SNAP_DIR.mkdir(parents=True, exist_ok=True)
        snap = SNAP_DIR / f"{new_sid}__{cand.script_path.name}"
        snap.write_bytes(cand.base_bytes)
        side = SNAP_DIR / f"{new_sid}.json"
        side.write_text(
            json.dumps(
                {
                    "id": new_sid,
                    "agent": prior["agent"],
                    "script": cand.script_rel,
                    "script_path": str(cand.script_path),
                    "project": project,
                    "snapshot": str(snap),
                    # A failed or interrupted resume must not revert a later
                    # user edit; until commit the only known version is base.
                    "after_sha256": cand.base_sha256,
                    "prompt": prior.get("prompt") or "",
                    "started": time.time(),
                    "model": prior.get("model"),
                    "effort": prior.get("effort"),
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        envelope = replace(prior["taf"]["run"].envelope, client_request_id=None)
        registered = False
        try:
            context = prior.get("context") or {}
            ensure_owner_loop()
            ai_history.record_start(
                {
                    "id": new_sid,
                    "project": project,
                    "canvas": context.get("canvas"),
                    "panel": context.get("stem"),
                    "element": context.get("gid"),
                    "scope": context.get("scope"),
                    "target": context.get("target"),
                    "provider": prior["agent"],
                    "script": cand.script_rel,
                    "prompt": prior.get("prompt") or "",
                    "model": prior.get("model"),
                    "effort": prior.get("effort"),
                    "snapshot_path": str(snap),
                    "task_type": ai_figure_edit.TASK_TYPE,
                    "parent_task_id": sid,
                    "envelope": envelope.to_dict(include_intent=False),
                }
            )
            registered = True
            task_run = ai_tasks.begin_registered(new_sid, envelope, clock=_task_clock(new_sid))
        except BaseException:
            if registered:
                ai_history.record_end_or_defer(
                    new_sid,
                    functools.partial(
                        ai_history.record_end,
                        new_sid,
                        "failed",
                        error="resume_start_failed",
                        ended_ms=int(time.time() * 1000),
                    ),
                )
            _drop_attempt_files(new_sid, snap)
            raise
        trace = exectrace.begin("ai_task", task_ref=new_sid, scope=exectrace.scope_for(project))
        task_run.trace = trace
        sess = {
            "id": new_sid,
            "agent": prior["agent"],
            "model": prior.get("model"),
            "effort": prior.get("effort"),
            "context": prior.get("context"),
            "script": cand.script_rel,
            "prompt": prior.get("prompt") or "",
            "script_path": str(cand.script_path),
            "project": project,
            "status": "running",
            "transcript": [],
            "diff": "",
            "changed": False,
            "refresh": {"status": "pending"},
            "snapshot": str(snap),
            "after_sha256": cand.base_sha256,
            "started": time.time(),
            "final": False,
            "exited": threading.Event(),
            "trace": trace,
            "taf": {"cand": cand, "run": task_run},
            "task": {"task_type": ai_figure_edit.TASK_TYPE, "outcome": None},
        }
        SESSIONS[new_sid] = sess
        cand.extras["resume_sid"] = new_sid
        cand.extras.setdefault("resume_refs", {})[sid] = new_sid

    # A different process may have accepted cancellation during registration.
    # Consume it before the new task can reach its commit gate.
    try:
        _execute_cancel_intent(new_sid)
    except Exception:  # noqa: BLE001 - the owner loop will retry the intent
        LOG.exception("续跑启动时检查取消意图失败（session %s）", new_sid)

    def wait_for_dependencies():
        old_card = cand.hold or {}
        expected_sha = (cand.extras.get("missing_dependency_check") or {}).get("sha256")
        cand.hold = None
        cand.extras["cancel"] = task_run.cancel_event
        cand.extras["runtime_modules"] = list(old_card.get("runtime_modules") or ())
        cand.extras["deps"] = lambda root, rel, cancel, **kw: resolve(
            root, rel, confirmed_impact=confirmed_impact, cancel=cancel, **kw
        )
        try:
            result = ai_convert.run_validation(cand, cand.extras["runner"])
        finally:
            cand.extras.pop("deps", None)
        if task_run.cancelled():
            if result.get("status") == ai_convert.DEPS_INSTALLED_STOPPED:
                # The environment changed before cancellation won. Preserve
                # the candidate and let the user explicitly continue.
                cand.hold = {**old_card, "notice": "dependency_installed_late"}
                raise ai_tasks.NeedsInput(
                    "", reason_code="dependency_decision", data=dict(cand.hold)
                )
            return
        if cand.hold is not None:
            raise ai_tasks.NeedsInput("", reason_code="dependency_decision", data=dict(cand.hold))
        if result.get("status") != "ok":
            raise ai_tasks.TaskError(str(result.get("code") or "candidate_validation_failed"))
        if (
            getattr(cand.extras["runner"], "requires_source_identity", False)
            and result.get("source_sha256") != expected_sha
        ):
            raise ai_tasks.TaskError("candidate_changed_since_validation")
        if cand.target.is_symlink() or _sha256(cand.target.read_bytes()) != expected_sha:
            raise ai_tasks.TaskError("candidate_changed_since_validation")
        checked, _ = ai_figure_edit.agent_check(cand, lambda *_: result)
        if not checked or cand.new_bytes is None or _sha256(cand.new_bytes) != expected_sha:
            raise ai_tasks.TaskError("candidate_validation_failed")
        cand.extras["dependency_validated_sha256"] = expected_sha

    executor = ai_figure_edit.BridgeExecutor(
        sess["agent"],
        cand,
        wait=wait_for_dependencies,
        refresh=lambda: refresh_outcome(on_changed, cand.script_rel, True),
    )

    def pump():
        try:
            task = ai_tasks.drive_registered(task_run, executor)
            if cand.committed:
                # The committed candidate is the version this task wrote;
                # rereading here could attribute a later external edit to AI.
                current = cand.new_bytes
                assert current is not None
                _record_after(sess, current)
                old = cand.base_bytes.decode("utf-8", errors="replace")
                new = current.decode("utf-8", errors="replace")
                sess["changed"] = old != new
                sess["diff"] = "".join(
                    difflib.unified_diff(
                        old.splitlines(keepends=True),
                        new.splitlines(keepends=True),
                        fromfile=f"{cand.script_rel} (修改前)",
                        tofile=f"{cand.script_rel} (修改后)",
                        n=3,
                    )
                )
            if (
                task["outcome"] == "needs_input"
                and (cand.hold or {}).get("notice") == "dependency_installed_late"
            ):
                sess["status"] = (
                    "running"  # the completed install takes precedence over the late stop
                )
            _settle_task(sess, task)
            sess["refresh"] = cand.refresh or {"status": REFRESH_SKIPPED}
            with _REQUEST_LOCK:
                if cand.extras.get("resume_sid") == new_sid:
                    cand.extras.pop("resume_sid", None)
            _finish_session(sess, task_result=task["task_result"])
            on_event(
                "ai.done",
                {
                    "session": new_sid,
                    "status": sess["status"],
                    "changed": sess["changed"],
                    "diff": sess["diff"],
                    "script": cand.script_rel,
                    "refresh": sess["refresh"],
                    "task": dict(sess["task"]),
                    "rev": sess.get("rev"),
                    **({"error": sess["error"]} if sess.get("error") else {}),
                },
            )
        except Exception as exc:  # noqa: BLE001
            if not sess.get("final"):
                # The write may already have committed; never report it as
                # unchanged merely because a later notification failed.
                sess.update(
                    status="done" if cand.committed else "failed",
                    changed=bool(cand.committed),
                    refresh=cand.refresh or {"status": REFRESH_SKIPPED},
                )
                _finish_session(sess, error=type(exc).__name__)
        finally:
            with _REQUEST_LOCK:
                if cand.extras.get("resume_sid") == new_sid:
                    cand.extras.pop("resume_sid", None)
                _release_cand(cand)
                sess["exited"].set()

    try:
        threading.Thread(target=pump, name=f"ai-resume-{new_sid}", daemon=True).start()
    except BaseException:
        ai_tasks.discard_registered(new_sid)
        with _REQUEST_LOCK:
            cand.extras.pop("resume_sid", None)
            cand.extras.get("resume_refs", {}).pop(sid, None)
            sess.update(
                status="failed", changed=False, diff="", refresh={"status": REFRESH_SKIPPED}
            )
            _finish_session(sess, error="resume_start_failed")
            sess["exited"].set()
        raise
    return new_sid


def _settle_task(sess: dict, task: dict) -> None:
    """按任务结局定会话 status，并把结局摘要挂到会话上（`ai.done.task` / 详情的 `task`）。

    已提交 → `done`（结局可能是 partial / failed：脚本确实改了，回滚入口照旧）；没提交时取消 / 超时 / 失败各归其位。
    取消一旦被接受就不会提交（`ai_tasks.cancel` 与进入提交同一把门），所以不会出现「cancelled 却已改」。"""
    if (
        task["outcome"] == "needs_input"
        and (sess["taf"]["cand"].hold or {}).get("notice") == "dependency_installed_late"
    ):
        sess["status"] = "running"  # completed installation wins over the late stop
    if sess["taf"]["cand"].committed:
        sess["status"] = "done"
    elif sess["status"] == "running":
        if task["outcome"] == "cancelled":
            sess["status"] = "cancelled"
        elif task["timed_out"] or task["error"] == "timeout":
            sess["status"] = "timeout"
        else:
            sess["status"] = "failed" if task["outcome"] == "failed" else "done"
    if task["error"] and sess["status"] != "done":
        sess["error"] = task["error"]
    verification = task["task_result"]["verification"]
    renamed = _renamed_of(verification)
    sess["task"] = {
        **{k: v for k, v in sess["task"].items() if k != "phase"},  # 终态没有进行中的阶段
        "outcome": task["outcome"],
        "unmet": verification["unmet"],
        "explain": verification["explain"],
        # 自动修正了几轮（有界修正，Phase 4）：界面据此说「自动修正过一次」
        "corrections": int((task["task_result"].get("budget_used") or {}).get("corrections") or 0),
        # 数据没动、只是显式 label 变了的元素（ADR 0083 §五）：前端据此让画布上已有的编辑跟着换身份；没有改名就没有这个键
        **({"renamed": renamed} if renamed else {}),
    }
    # 跟进建议（闭集，只有两段已画在图上的 label 文字）：现在只有「图例里也写着同一段文字」一种，只改图任务有
    from . import ai_figure_edit

    cand = sess["taf"]["cand"]
    if isinstance(cand, ai_figure_edit.Candidate):
        suggestions = ai_figure_edit.legend_label_suggestions(cand, task["outcome"])
        if suggestions:
            sess["task"]["suggestions"] = suggestions


def _renamed_of(verification: dict | None) -> list[dict]:
    from . import ai_figure_edit

    return ai_figure_edit.renamed_from_verification(verification)


def _restored_task(hist: dict | None) -> dict:
    """后端重启后的会话详情没有内存里的 `task`，但改名（`task.renamed`）是撤销这次修改时要反向改回身份的依据：从历史库存着的验证段
    重建。只在确有改名时给一个最小的 `task`（类型 + 结局 + `renamed`），其余情形与重启前后端一样不带 `task`。"""
    renamed = _renamed_of((hist or {}).get("verification"))
    side = {k: hist[k] for k in _SIDE_EFFECTS if (hist or {}).get(k)}
    if not renamed and not side:
        return {}
    return {
        "task": {
            "task_type": hist.get("task_type"),
            "outcome": hist.get("outcome"),
            **({"renamed": renamed} if renamed else {}),
            **side,
        }
    }


#: `ai.done.refresh.status` 的闭集。前端与历史页按它分支，别再加自由文本。
REFRESH_SKIPPED = "skipped"  # 文件没变，没有刷新的必要
REFRESH_NOT_WIRED = "not_wired"  # 调用方没接 on_changed（纯引擎侧 / 测试）
REFRESH_OK = "ok"
REFRESH_FAILED = "failed"


def refresh_outcome(on_changed, script: str, changed: bool) -> dict:
    """AI 改完文件之后接统一刷新，把结局压成一份**只有枚举与布尔**的摘要。

    边界要说清：代码改动成功与刷新成功是两件事。刷新失败不能把前者伪装成
    「全部成功」（前端会把 `failed` 单独说出来），也不能反过来把 AI 会话记成
    失败——文件确实改了，watcher 下一轮还会再试。摘要里**不带**任何脚本名、
    路径与 diff 内容：那些各有各的字段。
    """
    if not changed:
        return {"status": REFRESH_SKIPPED}
    if on_changed is None:
        return {"status": REFRESH_NOT_WIRED}
    try:
        result = on_changed(script) or {}
    except Exception as exc:  # noqa: BLE001 — 刷新失败不许弄丢 AI 会话的结局
        code = getattr(exc, "code", None) or "refresh_failed"
        LOG.warning("AI 修改后的统一刷新失败（%s）", code)
        return {"status": REFRESH_FAILED, "code": str(code)}
    reg = result.get("registry") or {}
    assets = result.get("assets") or {}
    return {
        "status": REFRESH_OK,
        "registry_changed": bool(
            reg.get("added_scripts") or reg.get("removed_scripts") or reg.get("changed_scripts")
        ),
        "assets_changed": bool(
            assets.get("added") or assets.get("removed") or assets.get("changed")
        ),
        "published": list(result.get("published") or []),
    }


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _record_after(sess: dict, data: bytes) -> None:
    """记下会话结束时 AI 留在磁盘上的那一版（只记摘要）：内存会话与 sidecar 各一份。

    sidecar 写不进去不影响会话结局——内存那份仍在，只是重启后这个会话退回
    「不知道」一档（见 `_refuse_stale_revert()`）。
    """
    digest = _sha256(data)
    sess["after_sha256"] = digest
    side = SNAP_DIR / f"{sess['id']}.json"
    try:
        meta = json.loads(side.read_text(encoding="utf-8"))
        meta["after_sha256"] = digest
        side.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    except (OSError, ValueError) as exc:
        LOG.warning("AI 会话结束版本未能写进 sidecar（%s）: %s", sess["id"], exc)


def _load_sidecar(sid: str) -> dict | None:
    p = SNAP_DIR / f"{sid}.json"
    if not p.is_file():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return None


def _project_root(sess: dict) -> str:
    """这次会话的项目根。

    `run()` 起会话时就记了一份。**老 sidecar（本改动之前写的）没有这个字段**，
    而超龄快照才会被 `_prune_snapshots()` 清掉——升级之后回滚一个升级前的会话
    是真实路径，所以要有兜底：`script_path` 由 `Path(figures_dir) / script`
    拼出来（见 `run()`），把 `script` 的层数剥掉就回到根。
    """
    recorded = sess.get("project")
    if recorded:
        return str(recorded)
    script_path = Path(sess["script_path"])
    try:
        return str(script_path.parents[len(Path(sess["script"]).parts) - 1])
    except (IndexError, KeyError):
        return str(script_path.parent)


def revert(sid: str) -> dict:
    """恢复快照（回滚 AI 修改）。watcher 会自动作废渲染会话。
    进程重启后 SESSIONS 丢失也没关系——从磁盘 sidecar 找回。

    **写的是用户自己写的源文件，所以这一步必须原子。** 这里原本是
    `shutil.copy2(snap, script_path)`：它先把用户的 `.py` 用 `"wb"` 打开
    （= 当场清空），再流式写回去。中途任何一次失败（磁盘满、进程被杀、
    I/O 错误）留下的是一个**截断的用户脚本**，而好的那一份此刻已经没了——
    与 R-01 的「另存为直接 `write_text`」是同一个形状，只是发生在回滚这条路上
    （ADR 0023 §1）。改走 `atomicio.write_bytes()`：先写同目录临时文件、fsync、
    再 `os.replace` 顶上去，任何一步失败都清掉临时文件而**原文件一个字节不变**。
    「文档类落盘只有一份实现」是 ADR 0023 的裁决，所以这里不另写一份 tmp+replace。

    **符号链接必须先落地再写。** `copy2` 是**穿过**链接写的（它 `open(dst,"wb")`，
    内核跟着链接走到真文件）；`os.replace` 不是——它把**链接本身**换成一个普通
    文件，真正的源文件仍带着 AI 的改动，而端点会报「回滚成功」。那等于把
    「非原子地写对对象」换成「原子地写错对象」，比原来的缺陷更坏。所以写之前
    先 `projectenv.contained_path()`：它 realpath 之后再按前缀钉回项目内，
    **回的就是拿去写的那条路径**（判过的与用的是同一个，不给结论外溢的机会）。

    落地之后**必须重判一次边界**：链接可以指到项目外（`fig1.py -> ~/x.py`），
    而写回这条路只该碰用户交给 Tavotto 的那棵树——同一条判据在
    `app.py` 的试运行端点上已经是 `script_path_outside_project`，这里复用它。
    （`contained_file()` 不能用：它**故意不** realpath 文件本身，那是为
    `venv/bin/python` 这种合法的外指链接留的口子，正是这里要挡的东西。）

    两处**刻意**与 `copy2` 不同，都不是疏忽：

    * **不还原 mtime。** `copy2` 会把脚本的 mtime 一并倒回 AI 改之前，而
      watcher 的判据正是 `(size, mtime_ns)`（ADR 0026 §2a）。倒回一个更旧的
      时间戳意味着「回滚」这件事有可能对 watcher 完全隐形——恰好是本函数
      文档第一句承诺会发生的事。落盘时间取「现在」，签名必然与已登记的不同。
    * **权限位照抄快照**（= AI 改之前那份）。`os.replace` 换上来的是临时文件的
      inode，它的模式来自 umask，用户脚本上的可执行位/私有位会被悄悄改掉。
      chmod 放在替换之后是权限窗口最小的可行位置——atomicio 是唯一权威，
      不给它加一个 mode 参数。失败不影响回滚成立（Windows 上它近乎空操作）。
    """
    sess = SESSIONS.get(sid) or _load_sidecar(sid)
    if sess is None:
        raise RuntimeError("会话不存在（快照也未找到）")
    if sess.get("kind") == "convert":
        # 转换会话从不改原脚本：没有可回滚的东西（回滚会重写用户脚本，哪怕字节相同也不该发生）
        raise AgentError("ai_revert_not_applicable")
    snap = Path(sess["snapshot"])
    if not snap.is_file():
        raise RuntimeError("快照文件已丢失，无法回滚")
    try:
        data = snap.read_bytes()  # 先整份读进来：读不出来时用户的脚本还没被碰过
        mode = stat.S_IMODE(snap.stat().st_mode)
    except OSError as exc:
        raise RuntimeError(f"快照读不出来，无法回滚：{exc}") from exc
    target = projectenv.contained_path(_project_root(sess), sess["script_path"])
    if target is None:
        raise AgentError("script_path_outside_project", {"script": sess["script"]})
    script_path = Path(target)  # 已 realpath：脚本是符号链接时写的是它指向的真文件
    # 「是不是 AI 那一版」判到写回整段持脚本锁：中间插进一次确认过的改写 / 复原的话，判过的结论
    # 在写的那一刻已经不成立，快照会盖掉用户较新的版本（Codex 评 #730 P1）
    with script_guard(script_path):
        _refuse_stale_revert(sess, script_path, data)
        scriptlock.write_script(script_path, data)  # 失败抛 AtomicWriteError（app.py 已有映射）
        try:
            os.chmod(script_path, mode)
        except OSError as exc:  # 权限没跟上，不该让一次成功的回滚显示为失败
            LOG.warning("回滚后未能还原权限位（%s）: %s", sess["script"], exc)
    LOG.info("AI 修改已回滚: %s（session %s）", sess["script"], sid)
    if sid in SESSIONS:
        SESSIONS[sid]["status"] = "reverted"
    # 这次修改改过名的元素（ADR 0083 §五）：前端据此把画布 override 的身份从新名字改回旧名字（与 `ai.done.task.renamed` 同形状）。
    # 取自历史库存着的验证段，所以后端重启后、从历史列表里撤销，都拿得到
    renamed = _renamed_of((ai_history.get(sid) or {}).get("verification"))
    _ledger_write("回滚状态", sid, lambda: ai_history.update_status(sid, "reverted"))
    return {"ok": True, "script": sess["script"], **({"renamed": renamed} if renamed else {})}


def _refuse_stale_revert(sess: dict, script_path: Path, snapshot: bytes) -> None:
    """回滚是一次**带版本的写**（QA STATE-09）：只回滚「这次 AI 改完的那一版」。

    对照物是会话结束时记下的 `after_sha256`（`_record_after`）。脚本此刻不是那一版
    ——AI 之后人工又改过、另一次 AI 会话又改过、或文件被删了——用快照盖上去就是静默
    丢掉后来的改动，所以拒绝：`ai_revert_conflict`（HTTP 409），用户脚本一个字节不动。
    不做「合并」：Tavotto 不替用户决定哪份改动该留。

    两档放行，都不会丢任何东西：

    * 脚本已经等于快照（重复点回滚）——写不写结果都一样。
    * **没有记录**（会话结束前后端就重启了的 `interrupted` 会话、本改动之前的老
      sidecar）——判不出之后有没有别的改动。「不知道」是独立一档，不并进「冲突」：
      那是用户撤掉一次中断的 AI 改动的唯一出口，保持原来的行为。

    判与写在调用方持有的 `script_guard` 里（`revert`）：Tavotto 自己的写（改写 / 复原 / 另一次回滚）插不进来；
    Tavotto 之外的编辑器写入仍有毫秒级窗口（与 watcher 同一类竞态）。
    """
    expected = sess.get("after_sha256")
    if not expected:
        return
    try:
        current = script_path.read_bytes()
    except OSError:
        current = None  # 删掉 / 读不出也是「之后变过」，不拿快照去填
    if current is not None and (current == snapshot or _sha256(current) == expected):
        return
    LOG.info("AI 回滚被拒：%s 在这次 AI 修改之后又变过（session %s）", sess["script"], sess["id"])
    raise AgentError("ai_revert_conflict", {"script": sess["script"]})


def revertible_edit(project_root: str, script: str) -> dict | None:
    """这份脚本此刻是不是「最近一次改过它的 AI 会话留下的那一版」，且那次修改能原样撤销（TVD-H1M5）。

    是 → `{"session": 会话 id, "started_ms": 那次修改开始的时刻}`；否则 None。主语是**此刻磁盘上的这份脚本**：

    * 最近一次改过它的会话（`ai_history.latest_change_to`）正常结束（`done`）——已撤销 / 中断 / 失败的不算，也不退回去找更早的；
    * 不是转换会话（转换从不改原脚本，`revert` 对它是 `ai_revert_not_applicable`）；
    * 快照还在，且记过会话结束版本（`after_sha256`），脚本字节此刻正好等于它——与 `_refuse_stale_revert` 同一条判据：
      之后人工又改过、另一次修改又改过、没有记录（判不出），一律不算。这样失败卡上的「撤销」永远不会撞上 `ai_revert_conflict`。

    只读：查一次库、读一次 sidecar、读一次脚本求摘要；任何一步读不出都回 None（只少一个建议，不影响失败卡的其余出路）。"""
    key = str(Path(project_root).resolve())
    row = ai_history.latest_change_to(key, script)
    if row is None or row.get("status") != "done":
        return None
    sid = str(row["id"])
    sess = SESSIONS.get(sid) or _load_sidecar(sid)
    if not isinstance(sess, dict) or sess.get("kind") == "convert":
        return None
    expected = sess.get("after_sha256")
    snap = sess.get("snapshot")
    if not expected or not snap or not Path(snap).is_file():
        return None
    target = projectenv.contained_path(project_root, str(Path(project_root) / script))
    if target is None:
        return None
    try:
        current = Path(target).read_bytes()
    except OSError:
        return None
    if _sha256(current) != expected:
        return None
    return {"session": sid, "started_ms": int(row.get("started_ms") or 0)}


#: 会话详情（`GET /api/ai/sessions/<sid>`）对外给的字段——**显式白名单**，每个值都必须能 `json.dumps`。
#: 内存里的会话 dict 带着不可序列化的内部对象（`proc` 子进程、`exited` 的 `threading.Event`），用黑名单排除会在下一次有人
#: 往会话里加字段时再炸一次（曾经只排除了 `proc`，`exited` 让本进程正在运行的会话详情一律 500）。
SESSION_DTO_KEYS: tuple[str, ...] = (
    "id",
    "agent",
    "provider",
    "script",
    "prompt",
    "status",
    "final",
    "changed",
    "diff",
    "transcript",
    "refresh",
    "model",
    "effort",
    "scope",
    "target",
    "started",
    "started_ms",
    "ended_ms",
    "error",
    "client_request_id",
    "revert_available",
    "pinned",
    "note",
    "task",
    "cancel_requested",
    "rev",
    "attachment_count",
    "stage",
)
#: **终态字段清单**：会话结束时一起确定、落进历史库的那一组。服务重启后「sidecar 合并历史」的路径用它整体覆盖 sidecar，
#: 不再逐个字段抄（漏抄一个就会出现「final 为 true 但 error 是空」这类分叉）。新增终态字段时只改这里。
SESSION_TERMINAL_FIELDS: tuple[str, ...] = (
    "status",
    "transcript",
    "diff",
    "changed",
    "refresh",
    "error",
    "ended_ms",
)

#: 会话 dict 里**有意不对外**的内部字段（含不可序列化的）。`tests/test_ai_idempotency.py` 钉住：会话 dict 的每个键
#: 必须落在 DTO 白名单或这里——新加字段时必须表态，不会悄悄漏进响应、也不会悄悄让详情 500。
SESSION_INTERNAL_KEYS: frozenset[str] = frozenset(
    {
        "proc",
        "exited",
        "script_path",
        "snapshot",
        "project",
        "context",
        "owner_pid",
        "taf",
        "trace",
        "spend",
        "od_context",
        "card_owner",
        "card_project",
        "declined_cards",
        "finishing",
        "cli_runs",
        "cli_live",
    }
)


#: 状态本身就是确定终态的会话：之后不会再有结果补进来（`interrupted` 由 `interrupt_all` / 启动清理写，进程已经没了）。
#: `cancelled` **不在其中**：`cancel` 之后 `_pump` 还会补 changed / diff / refresh，要看 `ended_ms` 是否已写。
FINAL_STATUSES: frozenset[str] = frozenset({"done", "failed", "timeout", "interrupted"})


def _history_final(hist: dict) -> bool:
    """历史库里这一行是不是终态：写了 `ended_ms`（`record_end` / 启动清理才写）就是；否则看状态。
    `cancel` 与 `interrupt_all`（/api/shutdown）都只改 status、不写 ended_ms——那一刻进程组可能还在退出、changed / diff / refresh
    还没算出来；若这行的属主（另一个共用数据目录的服务进程）还活着，它的 `_pump` 之后才会收尾，此刻不是终态（与
    `OPEN_SESSION_SQL` 同一个概念）。属主已不在（关机后进程没了 / 未知 / 就是本进程的旧实例）则不会再有结果：终态，
    不能因此永远 `final: false`。"""
    if hist.get("ended_ms") is not None:
        return True
    if hist.get("status") in ("cancelled", "interrupted"):
        return not ai_history.row_owner_alive(hist)
    return hist.get("status") in FINAL_STATUSES


def _session_dto(raw: dict) -> dict:
    """把会话 dict（内存里的 / sidecar 合并历史的 / 历史行）收成可序列化的对外形状：只取白名单里有的键。"""
    out = {k: raw[k] for k in SESSION_DTO_KEYS if k in raw}
    if isinstance(out.get("transcript"), list):
        out["transcript"] = [dict(t) for t in out["transcript"]]  # 拷一份：pump 线程还在往里追加
    return out


#: 事件流静默超过这么久、且模型此刻在生成（不是在等命令），转换进度行改说“正在生成较长的文件…”
LONG_WRITE_IDLE_MS = 45_000


def _live_activity(live: dict) -> str | None:
    """进行中的转换会话此刻的活动（闭集：`writing_long` 或 None）。判据只用 `CliRunFacts` 的结构化事实
    （`ai_agents.CliRunFacts.generating_silent`），不匹配任何自由文本；事件一来静默清零，下一次轮询自然恢复。"""
    if live.get("kind") != "convert" or live.get("status") != "running":
        return None
    facts = live.get("cli_live")
    try:
        if facts is not None and facts.generating_silent(LONG_WRITE_IDLE_MS):
            return "writing_long"
    except Exception:  # noqa: BLE001 —— 判不出就当没有
        pass
    return None


#: 改图助手改脚本那条路的任务清单（用户 2026-11-26）：读脚本 → 改脚本 → 出图核对，闭集
EDIT_STEPS: tuple[str, ...] = ("read", "edit", "verify")
#: 「改脚本」靠比对目标文件判：每个输出行最多每这么久读一次
_EDIT_PROBE_S = 1.0


class _EditStage:
    """改图会话走到哪一步 `{step: read|edit|verify, round}`，只前进；变了就记进会话（`stage`，进会话详情）并推 `ai.stage`。

    判据只用文件事实，不读模型输出、不靠 Agent 的计划工具：目标脚本（TAF / 内置执行器是候选里那一份）与开始时的字节不同 =
    改脚本；Agent 进程退出 = 出图核对（提交前检查 / 刷新出图）；TAF 有界修正又起进程 = 回到改脚本、第几轮 +1，已打的勾不收回。
    事件流里的 `file_change` 看不见用 shell 写成的改动（`CliRunFacts` 说明），所以不用它。永不抛。"""

    def __init__(self, sess: dict, emit, target: Path, base: bytes | None):
        self._sess, self._emit, self._target, self._base = sess, emit, target, base
        self._next = 0.0
        self.step, self.round = "read", 1
        self._publish()

    def _publish(self) -> None:
        stage = {"step": self.step, "round": self.round}
        self._sess["stage"] = stage
        try:
            self._emit("ai.stage", {"session": self._sess["id"], "stage": dict(stage)})
        except Exception:  # noqa: BLE001 —— 进度提示失败不影响会话
            pass

    def _to(self, step: str, rnd: int) -> None:
        if (rnd, EDIT_STEPS.index(step)) > (self.round, EDIT_STEPS.index(self.step)):
            self.step, self.round = step, rnd
            self._publish()

    def poll(self, now: float | None = None) -> None:
        if self.step != "read":
            return
        now = time.monotonic() if now is None else now
        if now < self._next:
            return
        self._next = now + _EDIT_PROBE_S
        try:
            if self._base is not None and self._target.read_bytes() != self._base:
                self._to("edit", self.round)
        except OSError:
            pass

    def exited(self) -> None:
        self.poll(float("inf"))
        self._to("verify", self.round)

    def correcting(self) -> None:
        self._to("edit", self.round + 1)


#: 生成可编辑版本的任务清单（用户 2026-11-25 拍板）：三步，闭集
CONVERT_STEPS: tuple[str, ...] = ("read", "write", "verify")
_VERIFY_PHASES = frozenset({"verifying", "ready_to_commit", "committing"})


def _convert_stage(live: dict) -> dict | None:
    """进行中的转换会话走到哪一步 `{step: read|write|verify, round}`（界面的任务清单「读懂原脚本 → 写 Python 版本 → 运行校验」）。

    判据只用结构化事实，不读模型输出：编排器进了提交前 / 后的校验阶段（`TaskRun.phase`）= 运行校验；否则候选里的新脚本
    已经有内容 = 写 Python 版本，还没有 = 读懂原脚本。内置执行器写到一半自己要的 `check` **不算**运行校验（用户裁决：它还在写，
    清单不来回跳）。第几轮 = 1 + 已记账的自动修正次数：校验没过、系统让 AI 修正时回到「写」、轮次 +1，已打的勾不收回。
    不是进行中的转换会话 = None。"""
    if live.get("kind") != "convert" or live.get("status") != "running":
        return None
    taf = live.get("taf") or {}
    run, cand = taf.get("run"), taf.get("cand")
    if run is None:
        return None
    try:
        rnd = 1 + int(run.used.get("corrections", 0))
        if run.phase in _VERIFY_PHASES:
            step = "verify"
        else:
            target = getattr(cand, "target", None)
            written = (
                target is not None
                and not target.is_symlink()
                and target.is_file()
                and target.stat().st_size > 0
            )
            step = "write" if written else "read"
    except Exception:  # noqa: BLE001 —— 判不出就不给，界面回到第一步
        return None
    return {"step": step, "round": rnd}


def get(sid: str) -> dict | None:
    sess = SESSIONS.get(sid)
    if sess is not None:
        live = dict(sess)  # 先浅拷：pump 线程随时在改
        snap = live.get("snapshot")
        live["revert_available"] = (
            bool(snap) and Path(snap).is_file() and live.get("kind") != "convert"
        )
        activity = _live_activity(live)
        if activity is not None and isinstance(live.get("task"), dict):
            live["task"] = {**live["task"], "activity": activity}
        stage = _convert_stage(live)
        if stage is not None and isinstance(live.get("task"), dict):
            live["task"] = {**live["task"], "stage": stage}
        return _session_dto(live)
    side = _load_sidecar(sid)
    # 后端已重启：以 SQLite 历史为准（启动时 running 已被标为 interrupted）
    hist = ai_history.get(sid)
    if hist is not None and hist.get("ended_ms") is None:
        # 属主进程已死的 open 行在读路径上收尾（不再只在启动时）：否则永远 final:false
        # （cancelled / interrupted 行只补 ended_ms、返回 0，所以不看回值，一律重读）
        ai_history.reap_dead_owners(hist.get("project"))
        hist = ai_history.get(sid) or hist
    if side is None:
        # 改前快照（sidecar）已被 `_prune_snapshots()` 按份数清掉、历史库那一行还在：照样回历史里的终态与
        # `refresh` 结局，不回 404——404 会被前端当成「没有详情」，凭摘要收尾、丢掉「改成了但项目没刷新」的警告（Codex #1098）
        if hist is None:
            return None
        return _session_dto(
            {
                **hist,
                "final": _history_final(hist),
                "cancel_requested": bool(hist.get("cancel_requested_ms")),
                "note": "改前快照已清理，记录来自历史库",
                **_restored_task(hist),
            }
        )
    if hist is not None:
        return _session_dto(
            {
                **side,
                # 终态字段**整体**以历史库为准（同一份清单，不逐个抄——逐个抄漏过 `error`：失败的会话 final 为 true 却没有原因）
                **{k: hist.get(k) for k in SESSION_TERMINAL_FIELDS if k in hist},
                "final": _history_final(hist),
                "cancel_requested": bool(hist.get("cancel_requested_ms")),
                "revert_available": hist.get("revert_available"),
                "note": "后端已重启，记录来自历史库",
                **_restored_task(hist),
            }
        )
    return _session_dto(
        {
            **side,
            "status": "interrupted",
            "transcript": [],
            "diff": "",
            "changed": None,
            "final": True,  # 后端已重启，没有进程会再产出结果了
            # 进程随上一个后端一起没了：这是终态。`interrupted` 与 `cancelled` 一样要带 `ended_ms` 才算终态（前端 `snapshotIsFinal`）
            "ended_ms": side.get("ended_ms") or int(time.time() * 1000),
            "note": "后端已重启，仅可回滚",
        }
    )


#: 增量对账（`GET /api/ai/sessions/changes`）里每个会话给的字段：判终态 + 建只读占位的摘要列。**不含**转录 / diff / refresh——
#: 终态详情仍是 `get()` 一份（不另造第二个 DTO 权威）。`final` 与会话详情同一个判据（`_history_final`；本进程内存里的会话认它自己的 `final`）
CHANGE_DTO_KEYS: tuple[str, ...] = (
    "id",
    "rev",
    "status",
    "final",
    "phase",
    "outcome",
    "changed",
    "error",
    "started_ms",
    "ended_ms",
    "client_request_id",
    "provider",
    "scope",
    "target",
    "script",
    "prompt",
    "cancel_requested",
)


def changes(project: str, since: int) -> dict:
    """`project` 里版本号 > `since` 的会话的精简快照（#1115）：`{head, more, sessions}`。`head` 是客户端下一次的水位。
    先收尾属主已死的 open 行（它们的结局也是"变化"，且别的窗口只能从这里看到）。"""
    ai_history.reap_dead_owners(project)
    page = ai_history.changes_since(project, since)
    out = []
    for row in page["rows"]:
        live = SESSIONS.get(row["id"])
        # 本进程内存里的会话认它自己的 `final`（磁盘上本进程 pid 的行，`row_owner_alive` 一律当属主已死）
        final = bool(live.get("final")) if live is not None else _history_final(row)
        raw = {
            **row,
            "final": final,
            "changed": bool(row["changed"]),
            "cancel_requested": bool(row["cancel_requested_ms"]),
        }
        out.append({k: raw[k] for k in CHANGE_DTO_KEYS})
    return {"head": page["head"], "more": page["more"], "sessions": out}


def _cancel_local(sid: str) -> bool:
    """本进程内存里的会话：先问 TAF（`ai_tasks.cancel` 是「进入提交后不接受取消」的唯一权威），再终止进程组。"""
    sess = SESSIONS.get(sid)
    if sess and not sess.get("final") and sess.get("finishing") is not None:
        sess["finishing"].set()
        return True
    if sess and sess["status"] == "running":
        if "taf" in sess:
            from . import ai_tasks

            if not ai_tasks.cancel(sid):
                return False  # 已经在提交（或已收尾）：取消未被接受，候选照常提交，状态不改
        sess.get("trace", exectrace.NullTrace()).event("cancel_requested")
        # 先定状态再终止：进程一死收尾线程就按这里的值定终态，反过来它会读到 running、记成 failed
        sess["status"] = "cancelled"  # 界面立刻显示取消；脚本仍算忙，直到 `_await_exit` 观察到退出
        _terminate(sess)
        _ledger_write(
            "取消状态", sid, lambda: ai_history.update_status(sid, "cancelled"), retry=False
        )
        return True
    return False


#: `cancel_detailed` 的 `mode`：取消已在本进程执行 / 已把意图交给属主进程（它在 `OWNER_TICK_S` 内执行）
CANCEL_LOCAL = "local"
CANCEL_OWNER = "owner"


def cancel_detailed(sid: str, project: str | None = None) -> dict:
    """取消一个会话。回 `{"ok": bool, "mode"?: "local"|"owner", "reason"?: str}`（`ok:false` 带 `reason`，闭集见 `ai_history.request_cancel`
    加 `not_found` / `refused_committing`）。`project` 给了就必须与会话所属项目一致，不一致一律当 `not_found`（不泄露存在与否）。

    - 会话在本进程内存里：照旧 `_cancel_local`，`mode: "local"`（取消已生效）。
    - 不在（别的服务进程里的会话，#1113）：为它写持久取消意图，`mode: "owner"`——**只是已转交属主**，属主在下一个 tick
      （≤ `OWNER_TICK_S`）里走它自己的 `_cancel_local`；终态以会话详情的 `final` 为准。属主已死 → 就地收尾，不写意图。
    """
    sess = SESSIONS.get(sid)
    if sess is not None:
        if project is not None and sess.get("project") != project:
            return {"ok": False, "reason": "not_found"}
        if _cancel_local(sid):
            return {"ok": True, "mode": CANCEL_LOCAL}
        return {
            "ok": False,
            "reason": "refused_committing"
            if "taf" in sess and sess["status"] == "running"
            else "not_running",
        }
    if project is None:
        return {
            "ok": False,
            "reason": "not_found",
        }  # 跨进程取消必须带项目：没有项目就没有授权的主语
    result = ai_history.request_cancel(sid, project)
    if result == "requested":
        return {"ok": True, "mode": CANCEL_OWNER}
    return {"ok": False, "reason": result}


def keep_partial_on_cancel(sid: str) -> bool:
    """方案任务（`plan_only`）被取消时仍收下 Agent 留在候选里的半成品（ADR 0243 §六 24：被替代的旧代次把半成品交给新一代）。
    要在 `cancel` **之前**调；不是进程内的方案会话 → False。普通取消（用户点停止 / 放弃方案）不设它，取消照旧不收半成品。"""
    taf = (SESSIONS.get(sid) or {}).get("taf")
    if not isinstance(taf, dict) or not taf.get("plan_only"):
        return False
    taf["keep_partial"] = True
    return True


def cancel(sid: str, project: str | None = None) -> bool:
    """`cancel_detailed` 的布尔形（旧调用方）：取消已生效或已转交属主都算 True。"""
    return bool(cancel_detailed(sid, project)["ok"])


#: 属主进程的心跳 + 取消意图轮询间隔（秒）。取消的最坏延迟≈这个值；`ai_history.OWNER_BEAT_STALE_MS` 是它的 15 倍
OWNER_TICK_S = 2.0
_OWNER_LOOP_LOCK = threading.Lock()
_OWNER_LOOP: threading.Thread | None = None
_OWNER_STOP = threading.Event()


def _owner_tick() -> list[str]:
    """一次心跳 + 执行别的进程为本进程会话写下的取消意图。只执行 token 匹配本进程的意图（`ai_history.owner_tick` 已按 token 过滤）；
    执行走进程内同一条 `_cancel_local`，结果记 `cancel_result`。回值：这一 tick 处理的 sid。"""
    done = []
    ticked = ai_history.owner_tick()
    ai_history.flush_unrecorded_ends()  # 在心跳之后：补记要等锁，不能排在续心跳前面
    for sid in ticked:
        if sid not in SESSIONS:
            # 本进程登记的 running 行、还没进内存（`record_start` 之后、`SESSIONS[sid] = …` 之前隔着 Popen / Task Core 登记）：
            # **不消费意图**——`run()` 放进内存后会立刻再查一次。行若已是终态，`owner_tick` 本来就不会回它
            continue
        if _execute_cancel_intent(sid):
            done.append(sid)
    return done


#: 执行意图的互斥：心跳线程的 tick 与 `run()` 入内存后的那次检查是同一件事的两个入口，不能对同一条意图各取消一次
#: （重复取消虽然幂等，但第二次的 `_cancel_local` 返回 False，会把结果误记成 refused）。锁序：`_REQUEST_LOCK` → 本锁，本锁内不再拿 `_REQUEST_LOCK`。
#: **本锁内不执行取消**（`_cancel_local` 会 spawn 子进程 / 等待，Windows 的 `taskkill` 就是一次 Popen）——持锁只做"重查 + 标记执行中"，
#: 取消在锁外做；"执行中"的集合挡住重入与并发的第二个入口
_INTENT_LOCK = threading.Lock()
_INTENT_RUNNING: set[str] = set()


def _execute_cancel_intent(sid: str) -> bool:
    """会话在本进程内存里时，执行别的进程写下的待执行取消意图（走进程内同一条 `_cancel_local`），结果记 `cancel_result`。
    持锁重查"意图仍待执行且没人在执行"——另一个入口可能刚做完 / 正在做。回值：这次确实由本调用执行了。"""
    with _INTENT_LOCK:
        if sid in _INTENT_RUNNING or sid not in SESSIONS or not ai_history.pending_cancel(sid):
            return False
        _INTENT_RUNNING.add(sid)
    try:
        result = "ok" if _cancel_local(sid) else "refused_committing"
        _ledger_write("取消结果", sid, lambda: ai_history.record_cancel_result(sid, result))
    finally:
        with _INTENT_LOCK:
            _INTENT_RUNNING.discard(sid)
    return True


def _owner_loop() -> None:
    while not _OWNER_STOP.wait(OWNER_TICK_S):
        try:
            _owner_tick()
        except Exception:  # 心跳线程不能死：库暂时锁住 / 磁盘满，下个 tick 再来
            LOG.exception("AI 属主心跳 / 取消意图轮询失败")


def _wake_for_deferred_end() -> None:
    ensure_owner_loop()


ai_history.on_end_deferred = (
    _wake_for_deferred_end  # 数据出图任务（`ai_tasks.run_task`）不经 `run()`，也要有人补记
)


def ensure_owner_loop() -> None:
    """起（幂等）属主心跳线程。`run()` 在登记会话**之前**调：行写下的那一刻就有心跳在跟。"""
    global _OWNER_LOOP
    with _OWNER_LOOP_LOCK:
        if _OWNER_LOOP is not None and _OWNER_LOOP.is_alive():
            return
        _OWNER_STOP.clear()
        _OWNER_LOOP = threading.Thread(target=_owner_loop, daemon=True, name="ai-owner-loop")
        _OWNER_LOOP.start()


def stop_owner_loop(timeout: float = 5.0) -> None:
    """停心跳线程（测试 / 收尾用）。"""
    global _OWNER_LOOP
    with _OWNER_LOOP_LOCK:
        t, _OWNER_LOOP = _OWNER_LOOP, None
        _OWNER_STOP.set()
    if t is not None:
        t.join(timeout)


def interrupt_all() -> int:
    """项目切换 / 进程收尾前：终止所有运行中的会话并标记为已中断。
    快照仍在磁盘上，revert 入口保持可用。"""
    n = 0
    ledger_busy = False  # 一次锁忙之后不再写：退出软件时的等待不随会话数累加
    for sess in SESSIONS.values():
        if sess.get("finishing") is not None:
            sess["finishing"].set()
        if sess["status"] == "running":
            if "taf" in sess:
                from . import ai_tasks

                if not ai_tasks.cancel(sess["id"]):
                    # 已进入提交（或已收尾）：取消未被接受，任务照常写完并由泵线程按真实结局收尾——
                    # 不终止、不改 status、不更新历史库、不计数（与 `cancel` 同一口径）
                    continue
            sess["status"] = "interrupted"  # 同 `_cancel_local`：收尾线程要先看得到意图
            _terminate(sess)
            if not ledger_busy:
                failed = _ledger_write(
                    "中断状态",
                    sess["id"],
                    functools.partial(ai_history.update_status, sess["id"], "interrupted"),
                    retry=False,
                )
                ledger_busy = failed is not None and ai_history.is_busy(failed)
            n += 1
    return n


# ---------------------------------------------------------------- 修改方案的脚本修改（ADR 0206 PR 6）
PLAN_OVERREACH_FILES_MAX = 5


def _plan_guard(cand, snap: Path) -> dict:
    """方案任务收尾的越界核对（R-03 兜底，外部 CLI 不遵守 cwd 只能事后检出）。

    * 目标脚本在运行期间变了：**分不清是用户在编辑器里保存、还是 Agent 直接改的**，所以一律当冲突——**不自动还原**（还原会冲掉用户的合法保存，
      且违反「覆盖前先备份」）。只把「此刻的字节」`current_bytes` 与「起跑快照」`snapshot_bytes` 交给方案端点，由它两处备份后告诉用户，
      用户点了「恢复到开始前的版本」才经 `scriptbackup.replace(expect_before=此刻摘要)` 还原；
    * 项目里别的文件被改 → 只列名（≤ 5 个，其余只报个数）、**不动**（`files`，已按名字排序）。
    回 `{"touched": bool, "target_changed": bool, "files": [...], "total": int, "current_bytes", "snapshot_bytes"}`；没越界 `touched` 为假。"""
    from . import ai_figure_edit

    out: dict = {"touched": False, "target_changed": False, "files": [], "total": 0}
    try:
        seen = cand.script_path.read_bytes()
    except OSError:
        seen = None
    changed = ai_figure_edit.fingerprint_changes(
        cand.project_before,
        ai_figure_edit.project_fingerprint(
            cand.project_root, exclude=ai_figure_edit._own_files(cand.script_rel)
        ),
    )
    others = sorted(changed or [])
    out["files"], out["total"] = others[:PLAN_OVERREACH_FILES_MAX], len(others)
    if seen != cand.base_bytes:
        out["touched"] = out["target_changed"] = True
        out["current_bytes"] = seen
        try:
            out["snapshot_bytes"] = snap.read_bytes()
        except OSError:
            out["snapshot_bytes"] = cand.base_bytes
    if others:
        out["touched"] = True
    return out


#: 半成品字节的上限：与 `changeplan.SCRIPT_MAX_BYTES`（方案能装下的脚本大小）同值；超过的方案端点本来也出不了卡
PLAN_PARTIAL_MAX_BYTES = 1024 * 1024


def _capture_plan_partial(cand) -> None:
    """把候选里目标脚本此刻的字节记进 `cand.extras["plan_partial_bytes"]`（只覆盖、不清空：读不到就留上一次的）。

    只认候选目录里的**普通文件**：链接（Agent 可能把目标换成指向别处的链接）、目录、超过上限的一律不收；POSIX 上用 `O_NOFOLLOW`
    打开并对打开的句柄 `fstat`，判断与读取之间换不成链接。与起跑时的字节相同的不收（没有半成品）。这份字节**只是接力的起点**，
    方案端点仍要做完整的候选与越界核对才用；不写用户脚本、不出卡。"""
    from . import ai_figure_edit

    if not isinstance(cand, ai_figure_edit.Candidate):
        return
    path = cand.target
    try:
        if Path(os.path.realpath(path.parent)) != Path(os.path.realpath(cand.dir)):
            return
        if not stat.S_ISREG(os.lstat(path).st_mode):
            return
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0))
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode) or st.st_size > PLAN_PARTIAL_MAX_BYTES:
                return
            with os.fdopen(fd, "rb", closefd=False) as fh:
                data = fh.read(PLAN_PARTIAL_MAX_BYTES + 1)
        finally:
            os.close(fd)
    except OSError:
        return
    if len(data) > PLAN_PARTIAL_MAX_BYTES or data == cand.base_bytes:
        return
    cand.extras["plan_partial_bytes"] = data


def plan_outcome(sid: str, project: str) -> dict | None:
    """方案任务的结局（会话终态之后才有；没有 / 别的项目的 → None）：`{status, error, outcome, unmet, new_bytes, partial_bytes, base_bytes, overreach}`。"""
    sess = SESSIONS.get(sid)
    if sess is None or sess.get("project") != str(Path(project).resolve()) or not sess.get("final"):
        return None
    taf = sess.get("taf") or {}
    cand = taf.get("cand")
    if cand is None or not taf.get("plan_only"):
        return None
    task = sess.get("task") or {}
    # Agent 最后说的话（最后一串连续的正文）：没改脚本时由方案端点带回卡上
    tail: list[str] = []
    for item in reversed(list(sess.get("transcript") or [])):
        if item.get("kind") == "message":
            tail.insert(0, str(item.get("text") or ""))
        elif tail:
            break
    return {
        "reply": "\n\n".join(tail).strip(),
        "status": sess["status"],
        "error": sess.get("error"),
        "outcome": task.get("outcome"),
        "unmet": task.get("unmet") or [],
        "new_bytes": cand.extras.get("plan_bytes"),
        # Agent 最后一次退出时留在候选里的字节（`_capture_plan_partial`）：失败时也有，只作接力起点（ADR 0243 §四 13）
        "partial_bytes": cand.extras.get("plan_partial_bytes"),
        "base_bytes": cand.base_bytes,
        "base_sha256": cand.base_sha256,
        "overreach": taf.get("overreach") or {},
        # 内置 AI 的结算（ADR 0243 §五）：本会话各轮网关结算之和（微元）/ 有没有哪一轮没回结算 / 网关给的请求预算（没有 lease = None）
        "spent_micro": (sess.get("spend") or {}).get("micro", 0),
        "spent_unknown": bool((sess.get("spend") or {}).get("unknown", False)),
        "request_budget_micro": (sess.get("spend") or {}).get("request_budget_micro"),
    }
