"""助手输入框「这句话去哪」的模型判断（ADR 0236 §三，入口并进输入框；用户 2026-12-09：「方案一不明确的时候就用方案二」）。纯标准库，Flask 父进程 import。

输入框有两个去处：改当前选中的（图 / 矢量对象 / 画布）与「从数据出图」。**规则说得清的不问模型**（前端 `lib/dataMention.ts` 与 `AiPanel`）：
没有目标 = 从数据出图；`@` 选了数据文件 = 从数据出图；没点名数据文件 = 改当前的；附了参考图 / 文件 = 改当前的。界面上没有去处控件（判过的那一轮结果后面一句可一键转到另一边，前端 `RerouteHint`）。
只有两种情形说不清，才走这里问一次模型：

* 选着目标、正文里**写出了**数据文件名（没用 `@`），比如「改成读 data/b.csv」与「用 growth.csv 画三组的比较」；
* 「从数据出图」的 AI 正在等回答、而用户选着目标打了一句话：是在回答那个问题，还是在改当前的。

模型通道：`ai_structured.call_structured`（单轮、无工具、只回 `{"route": "edit" | "data"}`），连接与「从数据出图」同一套解析
（`ai_data_prepare_session.resolve_connection`，含数据页选的「用哪个 AI / 不用 AI」），网关任务档 `data_roles`。
**永不抛到调用方**：任何失败（没有连接、超时、订阅 CLI 不支持单轮调用、回复不合格）都回规则结果 `fallback`（`via="rule"`），界面照常发出去。

**给模型的只有**：用户这句话、点到的数据文件名、当前图的脚本文件名与它读的数据文件名（`databinding.relative_path_literals`，只取路径字面量）、
等回答时 AI 问的那句话。没有单元格的值、没有脚本正文。不写日志正文、不落盘。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from . import ai_data_prepare_session as prep, ai_structured, databinding, figcapture

ROUTES = ("edit", "data")
#: 判断的总时限：自己的 Key / 内置 AI 一次小请求够了；订阅登录要起一个 CLI 进程，给宽一些。超时 = 规则结果
TIMEOUT_S = 12.0
CLI_TIMEOUT_S = 40.0
#: 与助手输入框 / 数据对话同一个上限（`ai_data_chat.TEXT_MAX_CHARS`）
TEXT_MAX_CHARS = 2000
QUESTION_MAX_CHARS = 600
MAX_FILES = 8
PATH_MAX_CHARS = 300
#: 只读脚本开头这么多字节找路径字面量（脚本再大也只是判个去处）
SCRIPT_READ_MAX = 256 * 1024
MAX_READS = 8
#: 网关任务档（`hosted_ai.KINDS` 闭集里的一项，与「从数据出图」同一档）
HOSTED_KIND = "data_roles"

LIMITS = ai_structured.Limits(
    max_input_chars=8_000, max_output_tokens=800, timeout_s=TIMEOUT_S, max_retries=1
)
CLI_LIMITS = ai_structured.Limits(
    max_input_chars=8_000, max_output_tokens=800, timeout_s=CLI_TIMEOUT_S, max_retries=1
)

SYSTEM = """\
You route one message typed in the assistant box of Tavotto, a desktop app for scientific figures.
The box has two destinations:
- "edit": change what the user has selected now (the open figure, or the selected objects on the canvas). \
This includes changing which data file the open figure reads, its style, labels, axes, colours or layout.
- "data": make a NEW figure from a data file in the project (the "figure from data" assistant), \
or answer the question that assistant asked.
Decide from the meaning of the message. Naming a data file alone does not mean "data": \
"change it to read data/b.csv" or "use b.csv instead" changes the open figure, so it is "edit". \
"plot growth.csv", "compare the three groups in b.csv", or a reply to the assistant's question are "data".
If a question from the data assistant is pending and the message reads like an answer to it, choose "data".
Reply with one JSON object only: {"route": "edit"} or {"route": "data"}."""


class RouteError(Exception):
    def __init__(self, code: str, status: int = 400):
        super().__init__(code)
        self.code = code
        self.status = status


@dataclass(frozen=True)
class Verdict:
    route: str
    #: `model` = 模型判的；`rule` = 模型没判成，用的是规则结果
    via: str
    #: 没判成的闭集原因（`ai_structured.REASONS`）；判成了 = ""
    reason: str = ""

    def public(self) -> dict:
        return {"route": self.route, "via": self.via, "reason": self.reason or None}


def _str(value: object, limit: int, *, required: bool = False) -> str | None:
    if value is None or value == "":
        if required:
            raise RouteError("data_route_input_invalid")
        return None
    if not isinstance(value, str) or len(value) > limit:
        raise RouteError("data_route_input_invalid")
    text = value.strip()
    if required and not text:
        raise RouteError("data_route_input_invalid")
    return text or None


def parse_body(body: dict) -> dict:
    """请求体 → 规整后的参数；不合格 = `RouteError(data_route_input_invalid)`。"""
    files = body.get("files") or []
    if not isinstance(files, list) or len(files) > MAX_FILES:
        raise RouteError("data_route_input_invalid")
    fallback = body.get("fallback")
    if fallback not in ROUTES:
        raise RouteError("data_route_input_invalid")
    target = body.get("target") or "figure"
    if target not in ("figure", "selection"):
        raise RouteError("data_route_input_invalid")
    return {
        "text": _str(body.get("text"), TEXT_MAX_CHARS, required=True),
        "files": [f for f in (_str(x, PATH_MAX_CHARS) for x in files) if f],
        "script": _str(body.get("script"), PATH_MAX_CHARS),
        "question": _str(body.get("question"), QUESTION_MAX_CHARS),
        "target": target,
        "fallback": fallback,
    }


def figure_reads(project_root: Path, script: str | None) -> list[str]:
    """当前图的脚本读的数据文件（只是源码里的相对路径字面量）。脚本不在项目里 / 读不了 / 解析不了 = 空表，不报错。"""
    if not script:
        return []
    try:
        rel = figcapture.normalize_relative_script(script)
        # 先解析到真实路径、再要求它在项目根之内（`..`、符号链接跳出去的一律不读）
        root = os.path.realpath(str(project_root))
        path = os.path.realpath(os.path.join(root, rel))
        if not path.startswith(root + os.sep) or not os.path.isfile(path):
            return []
        with open(path, "rb") as fh:
            source = fh.read(SCRIPT_READ_MAX).decode("utf-8", errors="replace")
        return databinding.relative_path_literals(source)["reads"][:MAX_READS]
    except (OSError, ValueError):
        return []


def build_user(
    text: str,
    files: list[str],
    *,
    target: str,
    script: str | None,
    reads: list[str],
    question: str | None,
) -> str:
    lines = []
    if target == "figure" and script:
        lines.append(f"Open figure: script {os.path.basename(script)}")
        lines.append(
            "It reads: " + (", ".join(reads) if reads else "(no data file found in the script)")
        )
    else:
        lines.append("Selected: objects on the canvas (no figure script)")
    if files:
        lines.append("Data files named in the message: " + ", ".join(files))
    if question:
        lines.append(f"Pending question from the data assistant: {question}")
    lines.append("")
    lines.append("Message:")
    lines.append(text)
    return "\n".join(lines)


def validate(obj: dict) -> dict:
    route = obj.get("route") if isinstance(obj, dict) else None
    if route not in ROUTES:
        raise ValueError("route")
    return {"route": route}


def judge(project_root: Path, args: dict, *, call=None, conn_resolver=None) -> Verdict:
    """问一次模型这句话去哪。**永不抛**：失败回 `Verdict(args["fallback"], "rule", 原因)`。`call` / `conn_resolver` 只给测试注入。"""
    fallback = args["fallback"]
    try:
        # 不联网刷新（与「读懂数据」的 `auto` 一样）：这是请求线程里的同步调用，刷新不在时限里；令牌真过期了请求得到 `auth`，按规则发
        conn = (conn_resolver or (lambda: prep.resolve_connection(refresh=False)))()
        if conn is None:
            return Verdict(fallback, "rule", "no_connection")
        user = build_user(
            args["text"],
            args["files"],
            target=args["target"],
            script=args["script"],
            reads=figure_reads(project_root, args["script"]) if args["target"] == "figure" else [],
            question=args["question"],
        )
        cli = ai_structured.is_cli_conn(conn)
        res = (call or ai_structured.call_structured)(
            system=SYSTEM,
            user=user,
            validate=validate,
            limits=CLI_LIMITS if cli else LIMITS,
            conn=conn,
            effort="low",
            # 不带 `schema`：订阅 CLI 路径上严格 schema 未实测（`call_structured` 文档），闭集由 `validate` 把关
            kind=HOSTED_KIND,
        )
        if not res.ok or not res.value:
            return Verdict(fallback, "rule", res.reason or "transport")
        return Verdict(res.value["route"], "model")
    except Exception:  # noqa: BLE001 - 契约：永不抛；判不成就按规则发
        return Verdict(fallback, "rule", "transport")


__all__ = ["ROUTES", "RouteError", "Verdict", "build_user", "figure_reads", "judge", "parse_body"]
