"""runner 一侧的「按需取工具」：`more_tools` 元工具与 `tool_request` / `tool_reply` 通道（ADR 0248 §三 / §四）。

runner 是纯标准库的子进程，不 import 引擎、不执行任何引擎工具：它只把模型的调用经 stdout 转成一行 `tool_request`，
阻塞读 stdin 回的一行 `tool_reply`（与 `check_request` 同一个节奏，同一时刻最多一个在途请求）。

* `more_tools(mode=list)`：本地答（组表由父进程在 stdin 第一行 `{"prompt":…, "more_tools": {组: 一句话}}` 给出，不发请求）；
* `more_tools(mode=load, group=…)`：发 `tool_request`，父进程回该组的工具定义；这里把它们变成代理 `Tool`，
  **下一轮起**进模型的工具清单（`loop._run` 每轮开头 `drain()`）；
* 代理工具被调用：发 `tool_request {mode: "call"}`，原样把父进程的结论还给模型。

runner 只认父进程回的定义里「形状合规」的（名字、说明、schema 大小有上限；不许与现有工具重名）。
没有可取的组 = 第一行没有 `more_tools` 字段 = 不装元工具，默认工具说明一个字节都不增加。
"""

from __future__ import annotations

import json
import re
import threading
from collections.abc import Callable

from .media import MAX_CHECK_BYTES, from_wire
from .tools import Tool
from .wires import ToolResult

META_TOOL = "more_tools"
MAX_TOOLS_PER_LOAD = 32
MAX_DESCRIPTION_CHARS = 4000
#: 一个工具 schema 的上限（`json.dumps` 默认转义后的字节：中文一字 6 字节；排版补丁词汇约 34 KB）
MAX_SCHEMA_BYTES = 48 * 1024
MAX_ARGS_BYTES = 64 * 1024
#: 一次请求最多认多少秒的等待（确认卡上限 600 s，留余量）
MAX_WAITED_S = 3600
#: 一次回复（一行）的字节上限：正文、工具定义与图片（图片另受 `media` 的张数 / 总量上限）
MAX_REPLY_BYTES = 1024 * 1024 + MAX_CHECK_BYTES * 4 // 3
_NAME = re.compile(r"[a-z][a-z0-9_]{0,63}")
_GROUP = re.compile(r"[a-z][a-z0-9_]{0,31}")
_TIERS = ("observe", "run", "tavotto", "listed", "user_env", "outward")

#: 元工具的说明：固定文本、与有多少组无关（组表经 `mode=list` 取），这就是默认工具说明里唯一多出来的那一份。
META_DESCRIPTION = (
    "Besides the tools you already have, Tavotto keeps further tool groups you can load on demand. "
    "mode=list returns the groups with one line each; mode=load with a group name makes that group's tools "
    "available from your next turn. Load a group only when the task needs it. Loading grants no extra "
    "permission: actions that affect things outside the project still ask the user every time."
)


def meta_schema() -> dict:
    return {
        "type": "object",
        "properties": {
            "mode": {"type": "string", "enum": ["list", "load"]},
            "group": {
                "type": "string",
                "description": "Group name from mode=list (mode=load only).",
            },
        },
        "required": ["mode"],
    }


class OnDemandClient:
    """一次 runner 运行里的按需取状态。`ask(msg) -> reply | None` 由 runner_cli 注入（写 stdout、读 stdin 一行）。"""

    def __init__(self, groups: dict[str, str], ask: Callable[[dict], dict | None]):
        self.groups = dict(groups)
        self._ask = ask
        self._pending: list[Tool] = []
        self._known: set[str] = set()
        self._seq = 0
        self._waited = 0.0
        self._lock = threading.Lock()

    # ---- 元工具
    def meta_tool(self) -> Tool:
        return Tool("more_tools", META_DESCRIPTION, meta_schema(), self._meta)

    def drain(self) -> list[Tool]:
        """上一轮加载到的工具（取走即清空）。循环在发下一次模型请求前调用。"""
        with self._lock:
            out, self._pending = self._pending, []
            return out

    def take_waited(self) -> float:
        """上一轮里父进程等用户确认花掉的秒数（取走即清零）：不算进本次运行的时限。"""
        with self._lock:
            out, self._waited = self._waited, 0.0
            return out

    # ---- 内部
    def _request(self, name: str, mode: str, args: dict) -> dict | None:
        with self._lock:
            self._seq += 1
            rid = f"r{self._seq}"
        reply = self._ask(
            {
                "type": "tool_request",
                "id": rid,
                "name": name,
                "mode": mode,
                "args": args,
                "images": True,  # 本 runner 收得下回复里的图片；父进程只给声明了的发
            }
        )
        if (
            not isinstance(reply, dict)
            or reply.get("type") != "tool_reply"
            or reply.get("id") != rid
        ):
            return None
        waited = reply.get("waited_s")
        if isinstance(waited, (int, float)) and 0 < waited <= MAX_WAITED_S:
            with self._lock:
                self._waited += float(waited)
        return reply

    @staticmethod
    def _result(name: str, ok: bool, content: str, code: str = "") -> ToolResult:
        return ToolResult(
            "",
            name,
            content,
            is_error=not ok,
            code="" if ok else (code or "tool_failed"),
            summary="ok" if ok else f"error: {code or 'tool_failed'}",
        )

    def _meta(self, args: dict) -> ToolResult:
        mode = args.get("mode")
        if mode == "list":
            listing = [{"group": g, "summary": s} for g, s in sorted(self.groups.items())]
            return self._result(META_TOOL, True, json.dumps(listing, ensure_ascii=False))
        if mode != "load" or not isinstance(args.get("group"), str):
            return self._result(
                META_TOOL, False, "mode must be list or load (with a group).", "bad_arguments"
            )
        group = args["group"]
        if not _GROUP.fullmatch(group) or group not in self.groups:
            return self._result(
                META_TOOL, False, "Unknown tool group. Use mode=list.", "unknown_group"
            )
        reply = self._request(META_TOOL, "load", {"group": group})
        if reply is None:
            return self._result(
                META_TOOL, False, "Tool loading is unavailable.", "tool_unavailable"
            )
        if reply.get("ok") is not True:
            return self._result(
                META_TOOL, False, str(reply.get("content") or ""), str(reply.get("code") or "")
            )
        added = self._adopt(reply.get("tools"))
        if added is None:
            return self._result(
                META_TOOL, False, "Tool loading is unavailable.", "tool_unavailable"
            )
        return self._result(META_TOOL, True, str(reply.get("content") or ""))

    def _adopt(self, defs: object) -> list[str] | None:
        """把父进程回的工具定义变成代理 Tool；任何一条形状不合规 = 整组不收（不半收）。"""
        if not isinstance(defs, list) or not defs or len(defs) > MAX_TOOLS_PER_LOAD:
            return None
        built: list[Tool] = []
        seen: set[str] = set()
        for d in defs:
            if not isinstance(d, dict):
                return None
            name, desc, schema, tier = (
                d.get("name"),
                d.get("description"),
                d.get("schema"),
                d.get("tier"),
            )
            if not (
                isinstance(name, str)
                and _NAME.fullmatch(name)
                and name != META_TOOL
                and isinstance(desc, str)
                and 0 < len(desc) <= MAX_DESCRIPTION_CHARS
                and isinstance(schema, dict)
                and schema.get("type") == "object"
                and len(json.dumps(schema)) <= MAX_SCHEMA_BYTES
                and tier in _TIERS
                and name not in seen
            ):
                return None
            seen.add(name)
            built.append(Tool(name, desc, schema, self._proxy(name), tier=tier))
        with self._lock:
            if seen & self._known:
                # 同一组重复 load：已经给过，不重复发定义（ADR：不重复发）
                return []
            self._known |= seen
            self._pending.extend(built)
        return sorted(seen)

    def _proxy(self, name: str) -> Callable[[dict], ToolResult]:
        def call(args: dict) -> ToolResult:
            if len(json.dumps(args, ensure_ascii=False)) > MAX_ARGS_BYTES:
                return self._result(name, False, "Arguments are too large.", "bad_arguments")
            reply = self._request(name, "call", args)
            if reply is None:
                return self._result(name, False, "This tool is unavailable.", "tool_unavailable")
            result = self._result(
                name,
                reply.get("ok") is True,
                str(reply.get("content") or ""),
                str(reply.get("code") or ""),
            )
            result.images = from_wire(reply.get("images"))
            return result

        return call
