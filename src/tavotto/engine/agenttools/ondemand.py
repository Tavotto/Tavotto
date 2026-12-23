"""内置 Agent「按需取工具」的父进程一侧（ADR 0248 §三 / §四；纯标准库）。

子进程 runner（改图、转成可编辑）不 import 引擎，也不执行目录里的引擎工具：它经 stdout 发 `tool_request`，
父进程（`ai_bridge`）在这里判断能不能给、执行、再经 stdin 回 `tool_reply`。这条通道与 `check_request` 并列，
同一条管子、同一个「runner 发一行、阻塞等一行」的节奏（同一时刻最多一个在途请求）。

**谁说了算**：目录（`catalog.on_demand_specs(task)`）是唯一的清单——模型只能取目录里登记为 `on_demand` 的工具；
runner 发来的名字、组、参数一律当不可信输入，在这里核一遍（组在不在目录、工具是否已加载、参数合不合 schema）。

**档位不因按需取而降低**（ADR §五）：`listed` / `user_env` / `outward` 三档每次调用都要用户在确认卡上点头，
**没有「本会话不再问」**——加载一个组只是让模型看得到它的工具说明，不授予任何执行权。工具用 `card` 给出冻结好的卡
（`Confirm`），`confirm` 回调负责挂卡、等点击、同意了才执行。没接 `confirm`、或这一档的工具给不出卡 =
一律 `confirmation_required`，不执行。参数里没有任何能代替点击的位。

组随第 13 期逐个登记（目录里标 `on_demand`，实现在同包的 `*tools.py`，本模块末尾 import 它们完成登记）。
任务没有可取的组（或开关关着）时 runner 不装 `more_tools`，默认工具说明一个字节都不增加。
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from ..agent_runner import media
from . import catalog as C

LOG = logging.getLogger(__name__)
META_TOOL = "more_tools"

#: 这三档的动作每次都要用户点头（与 `fixtools` 的 `listed` / `user_env` / `outward` 同义）
CONFIRM_TIERS = frozenset({"listed", "user_env", "outward"})

#: 一个会话里最多处理的请求数（防模型空转刷 IPC）；`more_tools` 的 list / load 也算
MAX_REQUESTS = 200
#: 任务收尾时做记下的事（渲染建议卡）最多等这么久；到点放弃那件事，任务照常结束
FINISH_TIMEOUT_S = 30.0
#: 回给 runner 的内容上限（字符）；超出截断并带 `truncated`
MAX_CONTENT_CHARS = 60_000
MAX_ARGS_BYTES = 64 * 1024

_NAME = re.compile(r"[a-z][a-z0-9_]{0,63}")
_GROUP = re.compile(r"[a-z][a-z0-9_]{0,31}")

#: 每个**可按需取的组**给模型的一句话说明（英文，模型可见；不是界面文案）。组随第 13 期登记时在这里加一行；
#: `tests/test_agent_ondemand.py` 核：目录里每个 on_demand 的组都有一句，且不长。
GROUP_BLURBS: dict[str, str] = {
    "journal": "Journal figure requirements: look up journals and read sourced facts (read-only).",
    "layout": "The project's multi-panel layout: read it, annotate or edit canvas objects (plan, then apply), arrange panels, screenshot, check, export to files.",
    "suggest": 'Extra optional changes you noticed, as a card after the task. "What can be improved" or "apply your suggestions" is the app\'s own card, not this.',
    "run_settings": "This script's run arguments, stdin answers and environment variables: plan, apply, undo. Setting variables asks the user first.",
    "review": "External review of this figure: create or update the review link and reply to reviewers (each asks the user first), read comments, mark them resolved.",
    "reference": "Replicate a reference image the user attached to this task, onto the layout.",
}

#: 一句话说明的上限（字符）：`more_tools` 的列表要便宜
MAX_BLURB_CHARS = 160


@dataclass
class Context:
    """一次内置任务里按需取工具能用的东西（父进程给；runner 碰不到）。`open_layout_host` 由应用注入（量子图要渲染引擎）。"""

    project: str = ""
    open_layout_host: Callable[[], object] | None = None
    #: False = 这个任务只许读（修改方案卡的脚本修改）
    writable: bool = True
    #: False = 型号确定看不了图：只给文字
    vision: bool = True
    cancelled: Callable[[], bool] = lambda: False
    closed: bool = False
    #: 本任务写进排版文件、且没撤掉的次数（终态据此说「改了排版」）
    layout_writes: int = 0
    #: 本任务的脚本（相对项目根）与发起时的那张图 `{id, fileId, overrides}`；没有 = 运行设置 / 建议两组不列
    script: str = ""
    project_id: str = ""
    figure: dict = field(default_factory=dict)
    #: 任务里动过运行设置（写或撤销；终态要刷新一次）
    run_settings_dirty: bool = False
    #: 本任务对运行设置的净改动（撤销记录的 token）：写了没撤、或撤掉了更早指令写的；终态据此说「修改了运行参数」
    run_writes: set = field(default_factory=set)
    #: `run_writes` 里写环境变量的那几次（终态单独说「设置了环境变量」）
    env_writes: set = field(default_factory=set)
    #: 本任务经确认卡做成了的对外动作与写环境变量（`review_shared` / `review_updated` / `reply_sent` / `env_set`，按发生顺序、不重复）
    outward: list = field(default_factory=list)
    #: `outward` 一变就落历史库：任务还没收尾应用就退出了，重启后仍说得出已经发过什么
    save_outward: Callable[[list], object] | None = None
    retire: Callable[[], object] | None = None
    #: 终态时告诉画布这个脚本的运行设置变了（`run_settings_dirty` 时调一次）
    settings_changed: Callable[[], object] | None = None
    #: 记下、等脚本改动落定后再做的事（建议卡）
    suggestions: list = field(default_factory=list)
    on_finish: list = field(default_factory=list)
    #: 收尾的事被放弃了（超时 / 用户点了停止）：它不许再落任何东西。落盘前在 `commit_lock` 里核
    abandoned: bool = False
    commit_lock: threading.Lock = field(default_factory=threading.Lock)
    on_abandon: list = field(default_factory=list)
    #: 用户在这次任务里附给助手的文件（参考图只能从这里取）
    attachments: tuple = ()
    #: 本任务导出过的文件事实（终态据此告诉用户导出了什么、在哪里）
    exports: list = field(default_factory=list)
    #: 引擎认图的 stem（审阅链接按它认图）
    stem: str = ""
    #: 请界面做一件事（不带任何写入）：`ui(事件名, 数据)`
    ui: Callable[[str, dict], None] | None = None
    #: 本任务挂上的参考图 [(账本键, reference_id)]：任务结束清掉
    references: list = field(default_factory=list)
    _host: object = None
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def host(self):
        with self._lock:
            if self.closed or self.open_layout_host is None:
                raise RuntimeError("layout host unavailable")
            if self._host is None:
                self._host = self.open_layout_host()
            return self._host

    def run_settings_written(self, token: str) -> None:
        self.run_writes.add(token)
        self._retire()

    def did(self, fact: str) -> None:
        """一个对外动作**确实做成了**；拒绝 / 超时 / 失败 / 结果未知都不许调。"""
        if fact not in self.outward:
            self.outward.append(fact)
            self._save_outward()

    def _save_outward(self) -> None:
        if self.save_outward is not None:
            try:
                self.save_outward(list(self.outward))
            except Exception:  # noqa: BLE001 —— 记不下历史不许让已经做成的动作报失败（模型会重做）
                LOG.warning("对外动作没能记进历史", exc_info=True)

    def run_settings_undone(self, token: str) -> None:
        # 本任务写的又撤掉 = 没改；撤掉的是更早指令写的 = 这一轮改了设置
        self.run_writes ^= {token}
        # 本任务写的环境变量又都撤掉了：不再说「设置了环境变量」
        if "env_set" in self.outward and not self.run_writes & self.env_writes:
            self.outward.remove("env_set")
            self._save_outward()
        self._retire()

    def _retire(self) -> None:
        """运行设置动过：退役这个脚本的热会话，下一次渲染按新设置跑。"""
        self.run_settings_dirty = True
        if self.retire is not None:
            try:
                self.retire()
            except Exception:  # noqa: BLE001 —— 退役不了不回滚写入：会话按运行配置分键，下次仍按新设置
                LOG.warning("运行设置写入后退役会话失败", exc_info=True)

    def finish(self, stopped: threading.Event | None = None) -> None:
        """任务成功收尾时做记下的事。哪一件失败都不影响任务结局；超过 `FINISH_TIMEOUT_S` 或 `stopped` 置位就放弃、立即返回。"""
        pending, self.on_finish = self.on_finish, []
        if not pending:
            return

        def work() -> None:
            for action in pending:
                if self.abandoned:
                    return
                try:
                    action()
                except Exception:  # noqa: BLE001
                    LOG.warning("按需取工具的收尾动作失败", exc_info=True)

        worker = threading.Thread(target=work, daemon=True, name="ai-on-demand-finish")
        deadline = time.monotonic() + FINISH_TIMEOUT_S
        worker.start()
        while worker.is_alive():
            if (stopped is not None and stopped.is_set()) or time.monotonic() >= deadline:
                self._abandon()
                return
            worker.join(0.05)

    def _abandon(self) -> None:
        with self.commit_lock:
            self.abandoned = True
        LOG.warning("放弃按需取工具的收尾动作（超时或用户停止）")
        # 收掉它占着的 worker。放在另一条线程：关停本身卡住也不许拖住任务终态
        for release in self.on_abandon:
            threading.Thread(target=release, daemon=True, name="ai-on-demand-release").start()

    def close(self) -> None:
        with self._lock:
            host, self._host, self.closed = self._host, None, True
            references, self.references = self.references, []
            self.attachments = ()
        if references:
            from .. import drawingsession as ds

            for key, reference_id in references:
                # 别的任务换上了自己的参考图就不动它
                if (ds.reference_view(key) or {}).get("reference_id") == reference_id:
                    ds.clear_reference(key)
        if host is not None:
            host.close()


class Refused(Exception):
    """工具在出卡之前就知道做不了：按这个码回给模型。"""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


@dataclass
class Confirm:
    """一张要用户点头的卡 + 点了之后做什么。`card` 是 `agentconfirm.Card`；`execute(card)` 回 `(ok, content, code)`，
    只用建卡时冻结下来的东西（与 `card` 上出好的画面），并自己核对内容在等待中有没有变。
    `refused` = 超时 / 拒绝时说给模型的一句「什么都没发生」。"""

    card: object
    execute: Callable[[object], tuple]
    nothing: str = "Nothing was sent."


@dataclass(frozen=True)
class OnDemandTool:
    """一个按需取工具的运行时定义。`key` 必须是目录里 `on_demand=True` 的内置 key；档位 / 组 / 任务以目录为准。

    `run(args) -> (ok, content, code[, images])`：引擎侧实现（父进程里跑，见 ADR §四）；`needs_context` 时是 `run(args, context)`。
    `images` 是 `media.Image.as_dict()` 列表。
    """

    key: str
    description: str
    #: dict，或首次读取时才生成它的无参函数（长说明在引擎模块里时用，避免 import 期引它们）
    schema: dict | Callable[[], dict]
    run: Callable[..., tuple]
    #: 功能开关 / 本次任务能不能用：False = 这个工具不在任何组里（组空了整组不列）
    available: Callable[[Context | None], bool] = lambda _context: True
    needs_context: bool = False
    #: `card(args, context) -> Confirm | None`：None = 这次调用不需要确认（确认档的工具给 None 仍按拒绝处理）
    card: Callable[..., Confirm | None] | None = None

    def json_schema(self) -> dict:
        return self.schema() if callable(self.schema) else self.schema


_REGISTRY: dict[str, OnDemandTool] = {}


def register(tool: OnDemandTool) -> None:
    spec = C.BY_KEY.get(tool.key)
    if spec is None or not spec.on_demand or spec.route != C.BUILTIN:
        raise ValueError(f"not an on-demand builtin catalog entry: {tool.key!r}")
    _REGISTRY[tool.key] = tool


def registered() -> dict[str, OnDemandTool]:
    return dict(_REGISTRY)


def _catalog_specs(task: str, context: Context | None) -> list[C.ToolSpec]:
    return [
        s
        for s in C.on_demand_specs(task)
        if s.key in _REGISTRY and _REGISTRY[s.key].available(context)
    ]


def groups_for(task: str, context: Context | None = None) -> dict[str, list[C.ToolSpec]]:
    """任务能按需取的组 → 组内工具（目录有登记、运行时也有实现的才算）。"""
    out: dict[str, list[C.ToolSpec]] = {}
    for s in _catalog_specs(task, context):
        out.setdefault(s.group, []).append(s)
    return out


def blurbs_for(task: str, context: Context | None = None) -> dict[str, str]:
    """交给 runner 的「组 → 一句话」。空 = 这个任务没有可取的组，runner 不装 `more_tools`。"""
    return {g: GROUP_BLURBS.get(g, "")[:MAX_BLURB_CHARS] for g in groups_for(task, context)}


# --------------------------------------------------------------------------- 参数校验（父进程做一次，与宿主同一份 schema）
_TYPES = {
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "array": lambda v: isinstance(v, list),
    "object": lambda v: isinstance(v, dict),
}


def validate_args(schema: dict, args: object) -> bool:
    """schema 的最小子集：顶层 object、`required`、各属性的 `type` / `enum`、**不认识的键一律拒绝**。"""
    if not isinstance(args, dict):
        return False
    props = schema.get("properties", {})
    if any(k not in props for k in args):
        return False
    if any(k not in args for k in schema.get("required", [])):
        return False
    for k, v in args.items():
        spec = props[k]
        t = spec.get("type")
        if t in _TYPES and not _TYPES[t](v):
            return False
        if "enum" in spec and v not in spec["enum"]:
            return False
    return True


# --------------------------------------------------------------------------- 一次内置任务里的状态
@dataclass
class Session:
    """一个 runner 进程的按需取状态：已加载的组、请求计数。进程换了（修正轮重起 runner）就换新的——runner 那边也是新的。"""

    task: str
    loaded: set[str] = field(default_factory=set)
    requests: int = 0
    context: Context | None = None


def _reply(msg_id: str, ok: bool, content: str = "", code: str = "", **extra) -> dict:
    out = {"type": "tool_reply", "id": msg_id, "ok": ok, "content": content[:MAX_CONTENT_CHARS]}
    if code:
        out["code"] = code
    if len(content) > MAX_CONTENT_CHARS:
        out["truncated"] = True
    out.update(extra)
    return out


def _tool_def(spec: C.ToolSpec) -> dict:
    t = _REGISTRY[spec.key]
    return {
        "name": spec.wire_name,
        "description": t.description,
        "schema": t.json_schema(),
        "tier": spec.tier,
    }


def _by_wire_name(session: Session) -> dict[str, C.ToolSpec]:
    return {s.wire_name: s for g in groups_for(session.task, session.context).values() for s in g}


def handle(
    session: Session,
    msg: object,
    *,
    confirm: Callable[[Confirm], tuple] | None = None,
) -> tuple[dict, dict]:
    """处理 runner 的一条 `tool_request`，返回 `(reply, facts)`。

    `facts` 只有闭集信息（`tool` / `group` / `outcome`），给执行追踪用，不含参数与内容。从不抛。
    """
    facts: dict = {"tool": "", "group": "", "outcome": "refused"}
    try:
        return _handle(session, msg, confirm, facts)
    except Exception:  # noqa: BLE001 —— 引擎侧实现的缺陷不拖垮会话：回一个稳定短码
        facts["outcome"] = "failed"
        mid = msg.get("id") if isinstance(msg, dict) else ""
        return _reply(str(mid or ""), False, "The tool failed unexpectedly.", "tool_crashed"), facts


def _handle(session: Session, msg: object, confirm, facts: dict) -> tuple[dict, dict]:
    if not isinstance(msg, dict):
        return _reply("", False, "Malformed request.", "bad_request"), facts
    mid = msg.get("id")
    mid = mid if isinstance(mid, str) and 0 < len(mid) <= 64 else ""
    name, mode, args = msg.get("name"), msg.get("mode"), msg.get("args")
    if not mid or not isinstance(name, str) or not isinstance(mode, str):
        return _reply(mid, False, "Malformed request.", "bad_request"), facts
    session.requests += 1
    if session.requests > MAX_REQUESTS:
        return _reply(mid, False, "Too many requests in this task.", "too_many_requests"), facts
    args = {} if args is None else args
    if not isinstance(args, dict) or len(json.dumps(args, ensure_ascii=False)) > MAX_ARGS_BYTES:
        return _reply(mid, False, "Arguments must be a small JSON object.", "bad_arguments"), facts

    if name == META_TOOL:
        facts["tool"] = META_TOOL
        return _more_tools(session, mid, mode, args, facts), facts

    spec = _by_wire_name(session).get(name) if _NAME.fullmatch(name) else None
    if spec is None or mode != "call":
        return _reply(mid, False, "Unknown tool.", "unknown_tool"), facts
    facts["tool"], facts["group"] = spec.wire_name, spec.group
    if spec.group not in session.loaded:
        # 没加载就调：不替模型悄悄加载（加载是模型看见说明之后的明确一步）
        return (
            _reply(
                mid, False, "This tool's group is not loaded. Call more_tools first.", "not_loaded"
            ),
            facts,
        )
    tool = _REGISTRY[spec.key]
    if not validate_args(tool.json_schema(), args):
        return _reply(mid, False, "Arguments do not match the tool schema.", "bad_arguments"), facts
    try:
        card = tool.card(args, session.context) if tool.card is not None else None
    except Refused as exc:
        facts["outcome"] = "failed"
        return _reply(mid, False, exc.message, exc.code), facts
    if card is None and spec.tier not in CONFIRM_TIERS:
        out = tool.run(args, session.context) if tool.needs_context else tool.run(args)
    elif card is None or confirm is None:
        # 每次都问、不记「本会话不再问」；没有卡可挂 = 不执行
        return (
            _reply(
                mid, False, "This action needs the user's confirmation.", "confirmation_required"
            ),
            facts,
        )
    else:
        out = confirm(card)
    ok, content, code, images = out if len(out) == 4 else (*out, [])
    facts["outcome"] = "ok" if ok else "failed"
    extra = {}
    # 图片只回给声明收得下的 runner（`tool_request.images`）：旧 runner 的行长上限装不下，会把管子读错位
    if images and msg.get("images") is True:
        kept = [img.as_dict() for img in media.from_wire(images)]
        if kept:
            extra["images"] = kept
    return _reply(
        mid, bool(ok), str(content), "" if ok else str(code or "tool_failed"), **extra
    ), facts


def _more_tools(session: Session, mid: str, mode: str, args: dict, facts: dict) -> dict:
    groups = groups_for(session.task, session.context)
    if mode == "list":
        facts["outcome"] = "ok"
        blurbs = blurbs_for(session.task, session.context)
        listing = [
            {"group": g, "summary": blurbs.get(g, ""), "loaded": g in session.loaded}
            for g in sorted(groups)
        ]
        return _reply(mid, True, json.dumps(listing, ensure_ascii=False))
    if mode == "load":
        group = args.get("group")
        if not isinstance(group, str) or not _GROUP.fullmatch(group) or group not in groups:
            return _reply(mid, False, "Unknown tool group. Use mode=list.", "unknown_group")
        facts["group"] = group
        session.loaded.add(group)
        facts["outcome"] = "ok"
        defs = [_tool_def(s) for s in groups[group]]
        names = ", ".join(d["name"] for d in defs)
        return _reply(
            mid,
            True,
            f"Loaded group {group}: {names}. These tools are available from your next turn.",
            tools=defs,
        )
    return _reply(mid, False, "mode must be list or load.", "bad_arguments")
