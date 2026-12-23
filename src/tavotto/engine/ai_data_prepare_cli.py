"""「让 AI 整理这份数据」经**订阅登录的 CLI**（Codex / Claude Code）跑一轮（ADR 0215 修订 2026-12-07 第二节；第三期的实现）。纯标准库，Flask 父进程 import。

**做法**：与「AI 修复」「转换」同一个先例——CLI 经 stdio MCP 服务（`tavotto fix-mcp --prepare-id`，`fixmcp.py`）回调本进程；工具是 `agent_runner.prepare_tools.DataPrepareToolset`
**现成的那一套**（读数据窗口 / 抽样、写 `prepare.py`、试跑、检查、问用户、完成），在本进程里、同一个候选目录上、同一批父进程回调（`trial.run_python` 的写入绊线 / 禁起进程 /
系统沙盒 / 断网 / 读白名单）执行。**CLI 自己不读、不写、不跑任何东西**：Codex 只读沙盒（`--sandbox read-only`）；Claude 不给自带工具（`--tools ""`）、权限只放行本服务的 MCP 工具。
工作目录是新建的空目录，不是项目、不是候选。所以「只写工作区」不靠 CLI 的沙盒：写入只发生在父进程里，判据只有 `prepare_tools` 的 `_resolve` 一处，三个平台一样。

**接缝**：本模块只替换 `ai_data_prepare.PrepareExecutor` 的 `agent` 回调里那一步（内置循环 `loop.run` ↔ 起一个 CLI 等它做完）；候选、检查、`ready` 的判据、状态机、预算累计、
轨迹、取消都是原来那一份（`ai_data_prepare_session`）。`done` 事件的形状与结局码的闭集与内置循环相同。

**一轮的生命周期**：开一枚 scoped token（一轮一枚）→ 起 CLI（提示词走 stdin，令牌只在子进程环境）→ 每个 MCP 调用在 `tool_lock` 里串行执行 → `finish` / `ask_user`
通过的那一次调用**在同一把锁里**把本轮关门（`completed`），之后迟到的调用一律拒（否则迟到的 `edit_file` 会改掉已核过的字节）→ 给 CLI 一小段时间自己退出，到点结束**自己起的**
那个进程（`ai_bridge._terminate`：进程组 / `taskkill /T`，绝不按名字杀）→ 等在途工具退出 → 令牌失效。取消 / 超时 / 工具调用超次数同走这一条收尾。

**管不到的**（如实）：模型的轮数与 token 在 CLI 里看不见——只有墙钟、工具层上限（试跑次数 / check 次数 / 数据原文累计量 / 脚本输出累计量）和每轮 `MAX_TOOL_CALLS` 次工具调用有效；
用量里 token 记 0（`usage_reported` 假）。Codex 自带命令行的**读**不受只读沙盒限制（CLI 的行为，不是 Tavotto 的保证）。
"""

from __future__ import annotations

import logging
import secrets
import shutil
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from . import ai_agents, cli_failure, convertwrite, fixmcp
from .agent_runner import loop as agent_loop, prepare_tools
from .agent_runner.tools import BadEnvelope, RunEnvelope, Tool
from .agent_runner.wires import ToolCall

LOG = logging.getLogger(__name__)

SERVER_NAME = fixmcp.PREPARE_SERVER_NAME
ENV_TOKEN = fixmcp.PREPARE_TOKEN_ENV
#: 一轮里最多接受多少次工具调用（CLI 里没有「轮数」可限；超了 = `budget`，后面的调用一律拒）
MAX_TOOL_CALLS = 150
#: 本轮完成（`finish` / `ask_user` 通过）之后给 CLI 自己退出的时间，到点结束它
FINISH_GRACE = 20.0
#: 轮询 CLI 进程的间隔（测试可改小）
POLL_S = 0.1
#: 等在途工具退出的第一档上限；到点记警告并继续等（候选目录不能在工具还在用的时候被删）
TOOL_DRAIN = 120.0

#: CLI 非零退出时，stderr 的内容无关分类 → 整理会话的结局码（`ai_data_prepare_session.AGENT_REASONS` 的子集）
_STDERR_REASON = {"auth": "auth", "network": "network"}

CLI_ADDENDUM = """\

You are running inside a command-line AI agent, but you have NO shell, no file access and no web of your own in this task: \
the only tools you can use are the ones Tavotto lists to you (list_dir, read_file, sample_file, look_table, create_file, append_file, \
edit_file, run_python, check, ask_user, finish; your client may show them with a prefix such as mcp__tavotto_prepare__). \
Use only these. Do not try to read, write or run anything any other way. A round ends only when you call finish (or ask_user); \
text alone does not finish it.
"""


class Forbidden(Exception):
    """令牌 / 会话不对，或这一轮已经结束。调用方一律回同一个 403（不泄漏哪一项错了）。"""


class LaunchError(Exception):
    """CLI 起不来（没装 / 适配器不支持 / 进程没起来）。`code` 是闭集短码，只进日志。"""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass
class Launch:
    argv: list[str]
    env: dict[str, str]
    cwd: str
    stdin: str


@dataclass
class _Run:
    sid: str
    token: str
    by_name: dict[str, Tool]
    emit: Callable[[dict], None]
    cancel: threading.Event
    deadline: float
    tool_lock: threading.Lock = field(default_factory=threading.Lock)
    closed: threading.Event = field(default_factory=threading.Event)
    #: `finish` / `ask_user` 通过了：这一轮关门，之后的调用一律拒。只在 `tool_lock` 里置位
    completed: bool = False
    over_budget: bool = False
    calls: int = 0
    listed: bool = False


_LOCK = threading.Lock()
_RUNS: dict[str, _Run] = {}


def callback_url() -> str:
    """回环地址（与转换端点同一个记下的端口）。"""
    return convertwrite.callback_url()


def _same(a: str, b: object) -> bool:
    return isinstance(b, str) and secrets.compare_digest(a.encode(), b.encode())


# --------------------------------------------------------------------------- 回调（MCP 服务打回来的两个端点）
def _authorized(sid: object, token: object) -> _Run:
    with _LOCK:
        run = _RUNS.get(sid) if isinstance(sid, str) else None
    if (
        run is None
        or not run.token
        or not _same(run.token, token)
        or run.closed.is_set()
        or run.cancel.is_set()
    ):
        raise Forbidden
    return run


def token_valid(sid: object, token: object) -> bool:
    """会话认证 guard 的 scoped token 检查（`security.py`）。"""
    try:
        _authorized(sid, token)
    except Forbidden:
        return False
    return True


def tool_list(sid: object, token: object) -> list[dict]:
    """MCP `tools/list`：这一轮工具集的名字 / 描述 / schema（不含档位）。"""
    run = _authorized(sid, token)
    run.listed = True
    return [
        {"name": t.name, "description": t.description, "inputSchema": t.schema}
        for t in run.by_name.values()
    ]


def _refuse(text: str) -> dict:
    return {"content": text, "is_error": True}


def call_tool(sid: object, token: object, name: object, args: object) -> dict:
    """MCP `tools/call`：在本进程里执行（`loop._execute`：与内置循环同一个错误包装）。串行；**本轮已完成 / 已取消 / 已关 / 超时 / 超次数后一律拒**。"""
    run = _authorized(sid, token)
    if not isinstance(name, str):
        return _refuse("Unknown tool.")
    with run.tool_lock:
        if run.closed.is_set() or run.cancel.is_set():
            return _refuse("This round has ended.")
        if run.completed:
            return _refuse("This round is already finished. Do not call any more tools; stop now.")
        if time.monotonic() >= run.deadline:
            run.over_budget = True
            return _refuse("The time limit of this task was reached. Stop now.")
        if run.calls >= MAX_TOOL_CALLS:
            run.over_budget = True
            return _refuse("The tool-call limit of this round was reached. Stop now.")
        run.calls += 1
        call = ToolCall(f"mcp-{run.calls}", name, args if isinstance(args, dict) else None)
        r = agent_loop._execute(run.by_name, call)
        try:
            run.emit(
                {
                    "type": "tool",
                    "name": name if name in run.by_name else "unknown",
                    "ok": not r.is_error,
                    "summary": r.summary,
                }
            )
        except Exception:  # noqa: BLE001 - 进度丢了不影响任务
            pass
        if run.cancel.is_set():
            return _refuse("This round has been cancelled.")
        if r.completed and not r.is_error:
            if time.monotonic() >= run.deadline:
                run.over_budget = True
                return _refuse("The time limit of this task was reached. Stop now.")
            if r.completion_text:
                try:
                    run.emit({"type": "text", "text": r.completion_text})
                except Exception:  # noqa: BLE001
                    pass
            run.completed = True
        return {"content": r.content, "is_error": bool(r.is_error)}


# --------------------------------------------------------------------------- 起 CLI
def default_launcher(
    conn: dict, *, sid: str, token: str, cwd: str, prompt: str, mcp_name: str = SERVER_NAME
) -> Launch:
    """订阅连接 `conn`（`{"kind": "cli", "agent", "model", "conn_id"}`）→ 起 CLI 的命令。**不经 `fix_cli_command`**：它会按用户给这个 Agent 选的第三方接口改写命令，
    订阅连接就是订阅，不换目的地。"""
    agent = ai_agents.get_agent(str(conn.get("agent") or ""))
    model = str(conn.get("model") or "").strip()
    if agent is None or not model:
        raise LaunchError("unsupported")
    res = ai_agents.resolve(agent, probe_readiness=False)
    if res.argv is None:
        raise LaunchError("not_installed")
    # 延迟 import：`fixsession` 很重，只在真要起 CLI 时才要
    from . import fixsession

    spec = agent.build_prepare_command(
        ai_agents.PrepareRunContext(
            argv=list(res.argv),
            cwd=cwd,
            mcp_command=[*fixsession.mcp_launcher(), "--url", callback_url(), "--prepare-id", sid],
            mcp_name=mcp_name,
            token_env=ENV_TOKEN,
            tool_timeout_s=fixsession.CLI_TOOL_TIMEOUT_S,
            model=model,
        )
    )
    if spec is None:
        raise LaunchError("unsupported")
    env = ai_agents.spawn_env(res.path, {**spec.env, ENV_TOKEN: token})
    return Launch(argv=list(spec.argv), env=env, cwd=cwd, stdin=prompt)


Launcher = Callable[..., Launch]


def _done(ok: bool, reason: str, **extra) -> dict:
    return {
        "type": "done",
        "ok": ok,
        "reason": reason,
        "detail": "",
        "turns": 0,
        "changed": False,
        "usage": {"input_tokens": 0, "output_tokens": 0, "cached_input_tokens": 0},
        "usage_reported": False,
        "wire_used": "cli",
        **extra,
    }


def run_round(
    *,
    sid: str,
    conn: dict,
    envelope: RunEnvelope,
    emit: Callable[[dict], None],
    cancel: threading.Event,
    max_seconds: float,
    launcher: Launcher | None = None,
    toolset=None,
    addendum: str = CLI_ADDENDUM,
    mcp_name: str = SERVER_NAME,
) -> dict:
    """跑一轮；**必发恰好一条 `done`（也作为返回值），从不抛**。`envelope.hooks` 是 `PrepareHooks`（父进程回调与来源登记）。

    `toolset` / `addendum` / `mcp_name`：助手的「从数据出图」（`ai_data_chat`，ADR 0236 §三）借同一条订阅 CLI 通道跑它自己的工具集——
    回调端点、令牌、`fix-mcp --prepare-id` 模式、适配器的 `build_prepare_command`（不给 CLI 自带工具、只放行这一个 MCP 服务）都是这一份，
    只换工具集、提示词与 MCP 服务在 CLI 里的名字。不给 = 整理数据（逐字不变）。"""
    from . import ai_bridge

    def finish(event: dict) -> dict:
        try:
            emit(event)
        except Exception:  # noqa: BLE001
            pass
        return event

    toolset = toolset if toolset is not None else prepare_tools.DataPrepareToolset()
    try:
        tools = toolset.tools(envelope)
        first = toolset.first_message(envelope)
        system = toolset.system_prompt(envelope)
    except BadEnvelope as exc:
        return finish(_done(False, "internal", detail=exc.code))
    except Exception:  # noqa: BLE001
        return finish(_done(False, "internal"))
    prompt = system + addendum + "\n" + first

    token = secrets.token_urlsafe(32)
    t0 = time.monotonic()
    run = _Run(
        sid=sid,
        token=token,
        by_name={t.name: t for t in tools},
        emit=emit,
        cancel=cancel,
        deadline=t0 + max_seconds,
    )
    workdir = tempfile.mkdtemp(
        prefix="tavotto-prepare-cli-"
    )  # 空目录：CLI 自己的工作区里什么都没有
    sess: dict = {"exited": threading.Event()}
    code: int | None = None
    stderr_cat = ["other"]
    said = [""]
    reason = "internal"
    try:
        try:
            launch = (launcher or default_launcher)(
                conn,
                sid=sid,
                token=token,
                cwd=workdir,
                prompt=prompt,
                # 整理数据的调用逐字不变（只有换了名字的工具集才带这一项）
                **({} if mcp_name == SERVER_NAME else {"mcp_name": mcp_name}),
            )
            with _LOCK:
                _RUNS[sid] = run
            proc = ai_bridge._popen(
                launch.argv, launch.cwd, launch.env, subprocess.PIPE, stdin_text=launch.stdin
            )
        except LaunchError as exc:
            LOG.warning("data prepare cli not started (%s)", exc.code)
            return finish(_done(False, "internal", detail=exc.code))
        except Exception as exc:  # noqa: BLE001 - 起不来：只记类型名（路径可能在消息里）
            LOG.warning("data prepare cli failed to start (%s)", type(exc).__name__)
            return finish(_done(False, "internal", detail="launch"))
        sess["proc"] = proc

        # 助手的「从数据出图」（换了名字的工具集）有自己的收尾规矩，不取
        agent = (
            ai_agents.get_agent(str(conn.get("agent") or "")) if mcp_name == SERVER_NAME else None
        )

        def drain_stdout() -> None:
            # 结构化输出不当结论、不入日志；不读会把管道写满。只在内存里留最后一段话：没交卷就结束时它是唯一的交代
            try:
                for raw in proc.stdout:
                    if agent is None:
                        continue
                    line = raw if isinstance(raw, str) else raw.decode("utf-8", "replace")
                    text = agent.prepare_said(line)
                    if text is not None:
                        said[0] = text.strip()
            except (OSError, ValueError):
                pass

        def drain_stderr() -> None:
            stderr_cat[0] = cli_failure.consume(proc.stderr)

        threads = [
            threading.Thread(target=drain_stdout, daemon=True),
            threading.Thread(target=drain_stderr, daemon=True),
        ]
        for th in threads:
            th.start()
        reason = ""
        finish_seen: float | None = None
        while proc.poll() is None:
            now = time.monotonic()
            if cancel.is_set():
                reason = "cancelled"
                break
            if run.completed:
                finish_seen = finish_seen or now
                if now - finish_seen > FINISH_GRACE:
                    break
            if run.over_budget or now >= run.deadline:
                reason = "budget"
                break
            time.sleep(POLL_S)
        # 先关门：之后任何调用都拒；在途的那一个由下面等它退出
        run.closed.set()
        code = proc.poll()
        if code is None:
            ai_bridge._terminate(sess)
        ai_bridge._await_exit(sess)
        for th in threads:
            th.join(timeout=2)
    finally:
        # 在途工具退出之前不返回、不删候选：`call_tool` 持着 `tool_lock` 跑
        run.closed.set()
        if run.tool_lock.acquire(timeout=TOOL_DRAIN):
            run.tool_lock.release()
        else:
            LOG.warning("data prepare cli: a tool call is still running after %ss", TOOL_DRAIN)
            run.tool_lock.acquire()
            run.tool_lock.release()
        with _LOCK:
            if _RUNS.get(sid) is run:
                del _RUNS[sid]
        try:
            shutil.rmtree(workdir)
        except OSError:
            LOG.warning("data prepare cli: scratch directory could not be removed")

    elapsed = int((time.monotonic() - t0) * 1000)
    if (
        cancel.is_set()
    ):  # 用户取消为准：连同已完成的这一轮一起不要（与内置循环、`_finish_round` 一致）
        return finish(_done(False, "cancelled", elapsed_ms=elapsed))
    if run.completed:
        return finish(_done(True, "completed", elapsed_ms=elapsed))
    if reason == "budget" or run.over_budget:
        return finish(_done(False, "budget", elapsed_ms=elapsed))
    if (code or 0) != 0:
        out = _STDERR_REASON.get(stderr_cat[0], "internal")
        LOG.warning("data prepare cli exited with an error (category %s)", stderr_cat[0])
        return finish(_done(False, out, detail=f"cli_exit_{stderr_cat[0]}", elapsed_ms=elapsed))
    if not run.listed and not run.calls:
        LOG.warning("data prepare cli exited before Tavotto's tools reached it")
        return finish(_done(False, "internal", detail="cli_no_tools", elapsed_ms=elapsed))
    # CLI 正常退出但没有 finish / ask_user：与内置循环里「模型只回了文字」同一处理（成功结束，之后由 `cand.checked` 判）；
    # 那段文字也与内置循环一样发出去（是不是在问用户由 `ai_data_prepare_session._agent_via` 判）
    if said[0]:
        try:
            emit({"type": "text", "text": said[0]})
        except Exception:  # noqa: BLE001 - 丢了不影响结局
            pass
    return finish(_done(True, "completed", detail="cli_no_finish", elapsed_ms=elapsed))


def reset_for_tests() -> None:
    with _LOCK:
        for run in _RUNS.values():
            run.closed.set()
        _RUNS.clear()


__all__ = [
    "CLI_ADDENDUM",
    "ENV_TOKEN",
    "FINISH_GRACE",
    "MAX_TOOL_CALLS",
    "SERVER_NAME",
    "Forbidden",
    "Launch",
    "LaunchError",
    "call_tool",
    "default_launcher",
    "reset_for_tests",
    "run_round",
    "token_valid",
    "tool_list",
]
