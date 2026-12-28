"""助手面板的「从数据出图」会话（ADR 0236 §三，第 3b 期）。纯标准库，Flask 父进程 import。

一次会话 = 用户在助手里说的几句话 + 每句话一轮 `data_figure_chat` 工具集（`agent_runner/data_figure_tools.py`）。每轮的结局只有三种：

* ``handoff``：引擎按用户的话出得了画法 → 界面把表和横轴 / 纵轴 / 分组交给数据页的草稿状态，备选以卡片出在对话里（用户在卡片上选图、点确认题、新建；
  新建只有数据页那一处）；
* ``asking``：模型用 `ask_user` 问了一句（哪个文件 / 想比较什么），等用户回复；
* ``answered``：模型只回了话（比如「这个文件夹里没有表格」），用户可以接着说；

失败 / 取消另记。会话**不写任何文件**、不进 Task Core、不进历史库：只在内存里（进程重启即没），最多 `MAX_LIVE` 个。

**连接**与「让 AI 整理数据」同一套解析（`ai_data_prepare_session.pick_connection` / `make_model`，含用户在数据页选的「用哪个 AI / 不用 AI」）：
内置 AI（网关任务记在 `data_roles` 档：读列名、给列映射，与「读懂数据」同一类）→ 自己的 Key → 已登录的订阅。订阅登录借整理数据的 CLI 通道
（`ai_data_prepare_cli.run_round(toolset=…)`：同一个回调端点与一轮一枚的令牌），不另开 `fix-mcp` 模式。

**给模型的只有**：用户的话、之前几轮的问答、表名 / 工作表 / 行数 / 列名 / 列类型、画法的名字。没有单元格的值、没有缩略图（懒模式不渲染）。
"""

from __future__ import annotations

import logging
import re
import secrets
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path

from . import (
    ai_data_figure,
    ai_data_gate,
    ai_data_prepare_cli as cli_mod,
    ai_data_prepare_session as prep,
    ai_data_service as svc,
    hosted_ai,
)
from .agent_runner import data_figure_tools as dft, loop
from .agent_runner.redact import NO_REDACTION, Redactor
from .agent_runner.tools import RunEnvelope
from .agent_runner.wires import RunnerFailure

LOG = logging.getLogger(__name__)

STATE_RUNNING = "running"
STATE_HANDOFF = "handoff"
STATE_ASKING = "asking"
STATE_ANSWERED = "answered"
STATE_FAILED = "failed"
STATE_CANCELLED = "cancelled"
STATES = (STATE_RUNNING, STATE_HANDOFF, STATE_ASKING, STATE_ANSWERED, STATE_FAILED, STATE_CANCELLED)
#: 可以接着说的状态
_REPLYABLE = (STATE_HANDOFF, STATE_ASKING, STATE_ANSWERED, STATE_FAILED, STATE_CANCELLED)

#: 失败的结局码（界面按码出文案）：模型连接类沿用整理数据的那几个
REASONS = ("auth", "quota", "network", "budget", "internal", "no_options")

#: 内置 AI 的网关任务档（`hosted_ai.KINDS` 闭集里的一项，不新增：新增要网关一起改）
HOSTED_KIND = "data_roles"
#: 订阅 CLI 里这个 MCP 服务的名字（工具在 CLI 里显示成 `mcp__tavotto_data__propose_figures`）
CLI_SERVER_NAME = "tavotto_data"
CLI_ADDENDUM = """\

You are running inside a command-line AI agent, but you have NO shell, no file access and no web of your own in this task: \
the only tools you can use are the ones Tavotto lists to you (inspect_data, propose_figures, ask_user; your client may show \
them with a prefix such as mcp__tavotto_data__). Use only these. A round ends when propose_figures finds options or you \
call ask_user.
"""

MAX_RUNNING = 2
MAX_LIVE = 8
#: 一次会话最多几轮（每句话一轮）
MAX_ROUNDS = 6
#: 等回复 / 交接之后会话留多久
RETAIN_S = 30 * 60
#: 一句话的上限：与助手输入框同一个数（前端 `MAX_ASSISTANT_INSTRUCTION`），输入框收得下的这里都收（Codex #2676 P2）
TEXT_MAX_CHARS = 2000
AI_TEXT_MAX = 600
#: 拼进第一条消息的之前几轮问答（条数）
EARLIER_KEEP = 6

_SID = re.compile(r"[0-9a-f]{12}")
_RID = re.compile(r"[A-Za-z0-9_-]{8,64}")

#: 起订阅 CLI 的构造器；`None` = `ai_data_prepare_cli.default_launcher`。只给测试替换
CLI_LAUNCHER = None


class ChatError(Exception):
    def __init__(self, code: str, status: int = 409):
        super().__init__(code)
        self.code = code
        self.status = status


def enabled() -> bool:
    return ai_data_gate.enabled()


def availability() -> dict:
    """`{available, connection}`：开关开着且此刻有能用的连接（不联网、不刷新令牌）。`connection` ∈ `hosted` / `key` / `cli` / None。"""
    if not enabled():
        return {"available": False, "connection": None, "reason": "disabled"}
    conn = prep.pick_connection()
    if conn is None:
        return {"available": False, "connection": None, "reason": "no_connection"}
    return {"available": True, "connection": prep.connection_kind(conn), "reason": None}


@dataclass
class ChatJob:
    sid: str
    scope: str
    project_root: Path
    folder: str | None
    state: str = STATE_RUNNING
    reason: str = ""
    items: list[dict] = field(default_factory=list)
    agent_state: svc.AgentState = field(default_factory=svc.AgentState)
    connection: str | None = None
    rounds: int = 0
    rev: int = 0
    seen_rids: set[str] = field(default_factory=set)
    cancel: threading.Event = field(default_factory=threading.Event)
    updated: float = field(default_factory=time.time)
    thread: threading.Thread | None = None


def _text(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ChatError("data_chat_input_invalid", 400)
    text = value.strip()
    if len(text) > TEXT_MAX_CHARS:
        raise ChatError("data_chat_input_invalid", 400)
    return text


def _rid(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not _RID.fullmatch(value):
        raise ChatError("data_chat_input_invalid", 400)
    return value


def _folder(value: object) -> str | None:
    if value is None or value == "":
        return None
    if not isinstance(value, str) or len(value) > 1024:
        raise ChatError("data_chat_input_invalid", 400)
    return value


def _shown(job: ChatJob) -> list[dict]:
    """界面上的对话：AI 说的、用户点选带回来的中性名换回表里的原名。存着的那份（下一轮发给模型的历史）不动。"""
    adf = ai_data_figure
    back = adf.shown_names(job.agent_state.names.copy())
    out = []
    for item in job.items:
        item = dict(item)
        if "said" in item:  # 用户自己的话照原样显示
            item["text"] = item.pop("said")
        elif item["kind"] == "ai":
            for key in ("text", "options", "fields"):
                if key in item:
                    item[key] = adf.rename_text(item[key], back)
        out.append(item)
    return out


def _user_item(job: ChatJob, said: str) -> dict:
    """用户这次的话。`text` 进下一轮给模型的历史：界面上换回过的原名（点选项、照抄）换回中性名；`said` 是他看到的原话。"""
    adf = ai_data_figure
    names = job.agent_state.names.copy()
    back = adf.shown_names(names)
    text = adf.rename_text(said, {real: neutral for neutral, real in back.items()})
    return {"kind": "user", "text": text, **({"said": said} if text != said else {})}


def _first_message(job: ChatJob, listing: str) -> str:
    """父进程拼的第一条消息：之前的问答（最近几条）+ 用户这次的话 + 数据清单。"""
    earlier = job.items[:-1][-EARLIER_KEEP:]
    lines: list[str] = []
    if earlier:
        lines.append("Earlier in this conversation:")
        for it in earlier:
            who = "User" if it["kind"] == "user" else "You"
            line = f"- {who}: {it.get('text') or it.get('summary') or ''}"
            flds = it.get("fields")
            if isinstance(flds, list) and flds:
                # 一次问几件事的表单：选项与预选也带上，用户回「按默认」「都选第二个」才解得开
                line += (
                    " (form you offered: "
                    + "; ".join(
                        f"{f.get('label')}: "
                        + " | ".join(str(o) for o in f.get("options") or ())
                        + (f" [preselected: {f['initial']}]" if f.get("initial") else "")
                        for f in flds
                        if isinstance(f, dict)
                    )
                    + ")"
                )
            lines.append(line)
        lines.append("")
    lines.append("The user says:")
    lines.append(job.items[-1]["text"])
    lines.append("")
    where = job.folder or "(the project folder)"
    lines.append(f"Data files in {where} (names and column kinds only):")
    lines.append(listing)
    return ai_data_figure.mask_options("\n".join(lines))


class ChatSessions:
    """会话登记表（进程内一份，见模块底部 `SESSIONS`）。"""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._by_id: OrderedDict[str, ChatJob] = OrderedDict()
        #: 默认起后台线程；测试里置 False = 同步跑
        self.background = True

    # ---- 查 -----------------------------------------------------------------
    def _sweep_locked(self) -> None:
        now = time.time()
        for sid, job in list(self._by_id.items()):
            if job.state != STATE_RUNNING and now - job.updated > RETAIN_S:
                self._by_id.pop(sid, None)

    def _find(self, sid: object, scope: str) -> ChatJob:
        with self._lock:
            self._sweep_locked()
            if isinstance(sid, str) and _SID.fullmatch(sid):
                job = self._by_id.get(sid)
                if job is not None and job.scope == scope:
                    return job
        raise ChatError("data_chat_not_found", 404)

    def get(self, sid: object, scope: str) -> dict:
        return self.public(self._find(sid, scope))

    def public(self, job: ChatJob) -> dict:
        with self._lock:
            handoff = job.agent_state.handoff
            return {
                "id": job.sid,
                "state": job.state,
                "reason": job.reason or None,
                "connection": job.connection,
                "rounds": job.rounds,
                "max_rounds": MAX_ROUNDS,
                "rev": job.rev,
                "items": _shown(job),
                "handoff": handoff.public()
                if handoff is not None and job.state == STATE_HANDOFF
                else None,
            }

    # ---- 起 / 接着说 ----------------------------------------------------------
    def start(
        self,
        *,
        scope: str,
        project_root: Path,
        text: object,
        folder: object = None,
        client_request_id: object = None,
        model=None,
        redactor: Redactor = NO_REDACTION,
        background: bool | None = None,
    ) -> ChatJob:
        """起一次会话（第一轮随即开跑）。`model` 只给测试（注入假模型，跳过连接解析）。"""
        if not enabled():
            raise ChatError("data_chat_disabled", 404)
        said = _text(text)
        rid = _rid(client_request_id)
        where = _folder(folder)
        with self._lock:
            if rid is not None:
                for job in self._by_id.values():
                    if job.scope == scope and rid in job.seen_rids:
                        return job
        if model is None and prep.pick_connection() is None:
            raise ChatError("data_chat_no_connection", 409)
        job = ChatJob(
            sid=secrets.token_hex(6), scope=scope, project_root=Path(project_root), folder=where
        )
        job.agent_state.folder = where
        with self._lock:
            self._sweep_locked()
            live = [j for j in self._by_id.values() if j.state == STATE_RUNNING]
            if len(live) >= MAX_RUNNING:
                raise ChatError("data_chat_busy", 409)
            while len(self._by_id) >= MAX_LIVE:  # 最老的那个让位（只在内存里，没有要保住的结果）
                oldest = next((s for s, j in self._by_id.items() if j.state != STATE_RUNNING), None)
                if oldest is None:
                    raise ChatError("data_chat_busy", 409)
                self._by_id.pop(oldest)
            if rid is not None:
                job.seen_rids.add(rid)
            self._begin_round_locked(job, said)
            self._by_id[job.sid] = job
        self._launch(job, model, redactor, background)
        return job

    def reply(
        self,
        sid: object,
        scope: str,
        text: object,
        client_request_id: object = None,
        *,
        model=None,
        redactor: Redactor = NO_REDACTION,
        background: bool | None = None,
    ) -> ChatJob:
        """接着说（回答 AI 的问题，或换个说法）：再跑一轮，之前的问答带进第一条消息。"""
        if not enabled():
            raise ChatError("data_chat_disabled", 404)
        said = _text(text)
        rid = _rid(client_request_id)
        job = self._find(sid, scope)
        with self._lock:
            if rid is not None and rid in job.seen_rids:
                return job
            if job.state not in _REPLYABLE:
                raise ChatError("data_chat_not_waiting", 409)
            if job.rounds >= MAX_ROUNDS:
                raise ChatError("data_chat_rounds_exhausted", 409)
            if model is None and prep.pick_connection() is None:
                raise ChatError("data_chat_no_connection", 409)
            if sum(1 for j in self._by_id.values() if j.state == STATE_RUNNING) >= MAX_RUNNING:
                raise ChatError("data_chat_busy", 409)
            if rid is not None:
                job.seen_rids.add(rid)
            job.cancel = threading.Event()
            self._begin_round_locked(job, said)
            self._by_id.move_to_end(job.sid)
        self._launch(job, model, redactor, background)
        return job

    def cancel(self, sid: object, scope: str) -> dict:
        job = self._find(sid, scope)
        job.cancel.set()
        return self.public(job)

    def cancel_scope(self, scope: str | None) -> int:
        """换项目 / 关项目：这个项目（`None` = 全部）里在跑的都取消。"""
        n = 0
        with self._lock:
            for job in self._by_id.values():
                if (scope is None or job.scope == scope) and job.state == STATE_RUNNING:
                    job.cancel.set()
                    n += 1
        return n

    def _begin_round_locked(self, job: ChatJob, said: str) -> None:
        job.rounds += 1
        job.state, job.reason = STATE_RUNNING, ""
        job.agent_state.handoff = None
        job.items.append(_user_item(job, said))
        job.rev += 1
        job.updated = time.time()

    def _launch(self, job: ChatJob, model, redactor, background) -> None:
        def work() -> None:
            self._work(job, model, redactor)

        if self.background if background is None else background:
            job.thread = threading.Thread(target=work, name=f"data-chat-{job.sid}", daemon=True)
            job.thread.start()
        else:
            work()

    # ---- 一轮 -----------------------------------------------------------------
    def _work(self, job: ChatJob, model, redactor: Redactor) -> None:
        hooks = svc.agent_hooks(job.project_root, state=job.agent_state)
        texts: list[str] = []
        done: dict = {}
        lease: hosted_ai.Lease | None = None
        reason = "internal"
        cli_conn: dict | None = None

        def emit(event: dict) -> None:
            try:
                kind = event.get("type")
                if kind == "text":
                    t = str(event.get("text") or "").strip()
                    if t:
                        texts.append(t)
                elif kind == "done":
                    done.update(event)
            except Exception:  # noqa: BLE001 - 进度丢了不影响结果
                pass

        try:
            listing = svc.listing_text(job.project_root, job.folder, job.agent_state.names)
            if model is None:
                picked = prep.pick_connection()
                if picked is not None and picked.get("kind") == "cli":
                    cli_conn = picked  # 订阅登录：指定的连接起不来就是失败，绝不退到别的连接
            if model is None and cli_conn is None:
                try:
                    built = prep.make_model(HOSTED_KIND)
                    model, redactor = built[0], built[1]
                    lease = getattr(built, "lease", None)
                except prep.UseSubscription as sub:
                    cli_conn = sub.conn
                except RunnerFailure as exc:
                    reason = exc.reason if exc.reason in REASONS else "internal"
                    raise _Stop from None
            job.connection = (
                prep.connection_kind(cli_conn)
                if cli_conn is not None
                else (job.connection or ("hosted" if lease is not None else "key"))
            )
            limits = prep._capped(
                dft.DATA_FIGURE_LIMITS, lease.limits() if lease is not None else None
            )
            envelope = RunEnvelope(
                task_type=dft.TASK_TYPE,
                cwd=job.project_root,
                target="",
                instruction=_first_message(job, listing),
                limits=limits,
                redactor=redactor,
                hooks=hooks,
            )
            if job.cancel.is_set():
                reason = "cancelled"
                raise _Stop
            if cli_conn is not None:
                cli_mod.run_round(
                    sid=job.sid,
                    conn=cli_conn,
                    envelope=envelope,
                    emit=emit,
                    cancel=job.cancel,
                    max_seconds=limits.max_seconds,
                    launcher=CLI_LAUNCHER,
                    toolset=dft.DataFigureToolset(),
                    addendum=CLI_ADDENDUM,
                    mcp_name=CLI_SERVER_NAME,
                )
            else:
                res = loop.run(model, dft.DataFigureToolset(), envelope, emit, job.cancel)
                done.setdefault("ok", res.ok)
                done.setdefault("reason", res.reason)
            reason = "" if done.get("ok") else str(done.get("reason") or "internal")
        except _Stop:
            pass
        except Exception as exc:  # noqa: BLE001 - 不抛出线程；日志只记异常类型
            LOG.warning("data chat round crashed (%s)", type(exc).__name__)
            reason = "internal"
        finally:
            if lease is not None:
                lease.close()
        self._finish(job, hooks, texts, reason, redactor)

    def _finish(
        self, job: ChatJob, hooks, texts: list[str], reason: str, redactor: Redactor
    ) -> None:
        ended = hooks.extras.get("ended")
        with self._lock:
            job.updated = time.time()
            job.rev += 1
            if job.cancel.is_set():
                job.state, job.reason = STATE_CANCELLED, ""
                job.agent_state.handoff = None
                return
            if ended == "handoff" and job.agent_state.handoff is not None:
                job.state = STATE_HANDOFF
                h = job.agent_state.handoff
                job.items.append(
                    {
                        "kind": "handoff",
                        "file": {"path": h.path, "sheet": h.sheet},
                        "picks": dict(h.picks),
                    }
                )
                return
            if ended == "asked_user":
                question = str(hooks.extras.get("asked") or "")
                options = [o for o in hooks.extras.get("asked_options") or [] if isinstance(o, str)]
                fields = [f for f in hooks.extras.get("asked_fields") or [] if isinstance(f, dict)]
                job.state = STATE_ASKING
                item = {"kind": "ai", "text": question[:AI_TEXT_MAX], "options": options}
                if fields:
                    item["fields"] = fields  # 一次问几件事：「先问清」表单（ADR 0245 第三期）
                job.items.append(item)
                return
            if reason and reason != "completed":
                job.state = STATE_FAILED
                job.reason = reason if reason in REASONS else "internal"
                return
            note = redactor.redact(texts[-1]).strip()[:AI_TEXT_MAX] if texts else ""
            if not note:
                job.state, job.reason = STATE_FAILED, "no_options"
                return
            job.state = STATE_ANSWERED
            job.items.append({"kind": "ai", "text": note, "options": []})

    def reset_for_tests(self) -> None:
        with self._lock:
            for job in self._by_id.values():
                job.cancel.set()
            self._by_id.clear()
        self.background = True


class _Stop(Exception):
    pass


SESSIONS = ChatSessions()

__all__ = [
    "CLI_SERVER_NAME",
    "HOSTED_KIND",
    "MAX_ROUNDS",
    "SESSIONS",
    "ChatError",
    "ChatSessions",
    "availability",
    "enabled",
]
