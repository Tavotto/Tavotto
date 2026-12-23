"""宿主里的 AI 修复（ADR 0248 第 2 期）：把修复工具箱开放给 Codex / Claude Code 等宿主插件里的 Agent。

**不另写第二套**：会话就是 `fixsession.FixSessions` 里的一条（`host=True`：没有模型、没有 CLI、没有工作线程，每次宿主调用就是一步），
工具就是 `fixtools.REGISTRY`，执行就是 `fixtools.run_tool`——档位、快照、审计、读取范围、项目作用域都是桌面那一份。本模块只补
宿主这一侧缺的三件事：

* **起会话**：与 `POST /api/ai/fix` 同一套校验（脚本只认项目内相对路径）、同一份准备会话（`prepsession`）给出解释器与报告；
* **两步确认**（ADR 0248 §五）：宿主没有 Tavotto 的卡片。`tier` 为 `user_env` / `listed` 的动作与任何要弹「批准」卡的动作，
  第一次调用**不执行**，只回预览 + `next: ask_user`；用户点头后用同一份 `tool` + `arguments` 带 `explicit_confirm=true` 再调才执行。
  确认绑定「预览过的那一份（工具 + 参数）」、一次性、会过期：没预览过就带 `explicit_confirm` 一样只回预览；
* **问用户**：`ask_user` 的选择题与 `propose_fix` 的方案不阻塞，落成 `next: ask_user` 交回宿主（`pick_file` / `prepare_diagnostics` /
  `convert_script` 宿主里不给，见 `fixtools.base.HOST_WITHHELD`）。

会话放在**调用方自己的进程里**（MCP 服务进程）：桌面 sidecar 只发布 scoped 只读 token（ADR 0008 修订），宿主进程拿不到能 POST 的凭据，
所以「委托给运行中的 Tavotto」做不到；`prepsession` / `fixsession` 都是引擎里的纯模块，进程内就能跑。后果（写进细则）：桌面看不见这个会话，
`SESSIONS.active()` 的单槽只在本进程内有效。

没有应用侧的「验证运行」：`application_runner` 为空，所以 `finish(fixed)` 不要求验证，回包里写明「未验证」，由宿主重新 `tavotto_open_figure` 判断。
纯标准库之外只依赖引擎里的纯模块；不 import Flask / app。
"""

from __future__ import annotations

import atexit
import hashlib
import json
import os
import threading
import time
from collections import OrderedDict
from pathlib import Path

from . import envfilelock, fixsession, fixtools, prepsession
from .fixtools import snapshots as fixsnapshots
from .fixtools.base import HOST_WITHHELD, offered

#: R 源后缀（小写比较）：它们不能进 Python 修复会话
R_SOURCE_SUFFIXES = frozenset({".r", ".rmd", ".rnw"})
#: 能起 R 修复会话的后缀。桥按这个名字判断装着的引擎会不会（旧引擎没有 → 仍回 `fix_r_unsupported`）
R_REPAIR_SUFFIX = ".r"
#: 预览（两步确认的第一步）最多留几份、留多久：宿主在等用户回话，久了作废重新预览
MAX_PREVIEWS = 16
PREVIEW_TTL = 1800.0
#: 给宿主的单次工具结果上限（字符）：工具自己已有读取上限，这里是整个回包的兜底
RESULT_CHARS = 24000
#: 宿主桥捕获用的错误类型（会话不存在 / 已结束 / 忙 / 脚本不在项目内）
FixError = fixsession.FixError

#: 需要先预览、用户点头才执行的档（ADR 0248 §五）
GATED_TIERS = frozenset({"user_env", "listed"})

CODE_CONFIRM = "fix_confirmation_required"
CODE_QUESTION = "fix_user_question"
#: 这个环境正被另一个会话 / 进程改（`pool.mutating_environment` 的进程内租约或 `envfilelock` 的跨进程锁）：一个字节没动
CODE_ENV_BUSY = "env_busy"
#: 两步确认第一步的状态值（宿主按它判断「还没执行」）
STATUS_CONFIRM = "needs_confirmation"
STATUS_QUESTION = "needs_user_answer"

#: 宿主里不给的三个工具各自「走得通的另一条路」：(回包说法, 交给用户的话)。
#: convert_script 的出路是第 3 期的 `tavotto_convert`；prepare_diagnostics 由第 11 期补齐；pick_file 宿主没有文件选择框，改由用户说出路径
WITHHELD_ROUTES: dict[str, tuple[str, str]] = {
    "convert_script": (
        "宿主里的修复会话不做「重建为可编辑图」，这一步没有执行；改用 tavotto_convert 工具。",
        "要把这个脚本转成可编辑的 Matplotlib 版本，我会改用 tavotto_convert：先生成新脚本并给你看对照，你同意后才新建，原脚本不动。要转吗？",
    ),
    "prepare_diagnostics": (
        "宿主里的修复会话不发送诊断包，这一步没有执行；请用户在 Tavotto 里操作。",
        "要附诊断给作者：请在 Tavotto 里点「联系作者」并附上诊断。",
    ),
    "pick_file": (
        "宿主里没有文件选择框，这一步没有执行；请用户直接说出文件路径。",
        "请告诉我这个文件在电脑上的完整路径（我会只读它，不会改动）。",
    ),
}

#: 预览里给用户看的一句话（要先点头的工具）；认不出的工具用通用句，参数原样列出
GATE_NOTES: dict[str, str] = {
    "install_packages": "往当前项目用的 Python 环境里安装这些包",
    "select_environment": "把这个项目改用另一个 Python 环境运行",
    "run_command": "在你的电脑上运行这条命令",
    "install_system_component": "下载并安装一个系统组件（安装时系统会再请你确认）",
}


class _State:
    """一个宿主会话的两步确认状态（只在本进程内存）。"""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        #: digest -> (tool, 过期时刻)
        self.previews: OrderedDict[str, tuple[str, float]] = OrderedDict()
        #: 这一次调用里 `ctx.ask` 收到的、还没交给宿主的卡片
        self.card: dict | None = None

    def add(self, digest: str, tool: str) -> None:
        now = time.monotonic()
        with self.lock:
            for k in [k for k, (_t, exp) in self.previews.items() if exp <= now]:
                del self.previews[k]
            self.previews[digest] = (tool, now + PREVIEW_TTL)
            self.previews.move_to_end(digest)
            while len(self.previews) > MAX_PREVIEWS:
                self.previews.popitem(last=False)

    def consume(self, digest: str) -> bool:
        """预览过的那一份、没过期 → True 并作废（一次性）。"""
        now = time.monotonic()
        with self.lock:
            found = self.previews.pop(digest, None)
        return found is not None and found[1] > now

    def put_card(self, card: dict) -> None:
        with self.lock:
            self.card = card

    def take_card(self) -> dict | None:
        with self.lock:
            card, self.card = self.card, None
        return card


_STATES: dict[str, _State] = {}
_STATES_LOCK = threading.Lock()
#: fix_id -> 项目 id（会话的 scope）：宿主只带 `fix_id`；有界，老的先丢（会话登记表自己也只留 `KEEP_SESSIONS` 个）
_SCOPES: OrderedDict[str, str] = OrderedDict()
_SCOPES_MAX = 32
_ATEXIT = {"registered": False}


def _state(fix_id: str) -> _State:
    with _STATES_LOCK:
        return _STATES.setdefault(fix_id, _State())


def _drop(fix_id: str) -> None:
    with _STATES_LOCK:
        _STATES.pop(fix_id, None)


def reset_for_tests() -> None:
    envfilelock.DEFAULT_WAIT = True  # `start` 会改成 False（MCP 进程）；测试之间不串
    fixsession.SESSIONS.reset_for_tests()
    with _STATES_LOCK:
        _STATES.clear()
        _SCOPES.clear()


def _find(fix_id: object):
    """按 `fix_id` 找本进程里的宿主会话；不是本进程开的 / 已被淘汰 / 不是宿主会话 → `fix_not_found`。"""
    with _STATES_LOCK:
        scope = _SCOPES.get(fix_id) if isinstance(fix_id, str) else None
    if scope is None:
        raise fixsession.FixError("fix_not_found", 404)
    s = fixsession.SESSIONS.session(fix_id, scope)
    if not s.host:
        raise fixsession.FixError("fix_not_found", 404)
    return s


def shutdown() -> None:
    """进程退出前把还没收尾的宿主会话取消并收尾（放环境租约、清候选代）；不抛。"""
    with _STATES_LOCK:
        ids = list(_SCOPES.items())
    for fix_id, scope in ids:
        try:
            s = fixsession.SESSIONS.session(fix_id, scope)
            if s.host and s.state != fixsession.STATE_FINISHED:
                s.cancel.set()
                fixsession.SESSIONS.settle(s, "cancelled")
        except Exception:  # noqa: BLE001 - 退出路径上不能再抛
            pass


def digest_of(tool: str, arguments: dict) -> str:
    """两步确认绑定的那一份：工具名 + 参数（规范化 JSON）。参数一个字不同就是另一份。"""
    raw = json.dumps(
        {"tool": tool, "arguments": arguments}, sort_keys=True, ensure_ascii=False, default=str
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


# --------------------------------------------------------------------------- 起会话
def environment_of(sess) -> dict:
    """修复会话上下文里能从准备会话拿到的环境事实：当前解释器所在的前缀（读取范围要带上它）与「当前在用的环境」。
    桌面的 `app._fix_session_env` 与宿主共用这一份（同源）。"""
    from . import convertdeps

    out: dict = {}
    # The public environment payload deliberately omits absolute paths.
    py = getattr(sess.plan, "interpreter", None)
    if isinstance(py, str) and py:
        prefix = convertdeps._prefix_of(py)
        if prefix.is_dir():
            out["env_prefixes"] = [prefix]
        # 当前在用的环境（含内置 runtime）要让 `list_environments` 列得出来，否则 AI 只能在外部 Python 里选，
        # 而应用验证只认会话选中的那一个（TVD-QMJV）
        source = (getattr(sess.plan, "environment", None) or {}).get("source")
        bundled = source == "bundled"
        out["current_environment"] = {
            "python": py,
            "source": source if isinstance(source, str) else "",
            "label": "Tavotto built-in Python" if bundled else prefix.name,
        }
    return out


def _script_in_project(root: Path, script: object) -> Path | None:
    """脚本只认项目内的相对路径（与 `/api/ai/fix` 同一道校验：绝对路径、`..`、符号链接逃逸都拒）。"""
    if not isinstance(script, str) or not script or "\x00" in script or os.path.isabs(script):
        return None
    root_real = os.path.realpath(root)
    cand = os.path.realpath(os.path.join(root, script))
    try:
        if os.path.commonpath([root_real, cand]) != root_real:
            return None
    except ValueError:  # Windows 跨盘符
        return None
    return Path(cand)


def r_session_inputs(
    raw_rscript: str | None, library: str | None, error: object
) -> tuple[dict, dict]:
    """R 修复会话的 `(r_runtime, 运行报告)`：桌面 `POST /api/ai/fix/r` 与宿主共用这一份（同源）。

    `error` 是「用 R 运行」失败的 `{code, message, params}`；只有 R 环境类的码与它允许的参数透给模型。"""
    from . import nativeggplot, nativeggplot_setup, runcodes

    try:
        rscript = nativeggplot.resolve_rscript(raw_rscript or None)
    except runcodes.RunError:
        # 找不到 / 不是 Rscript：照样起会话（多半就是要修这个），工具调用时如实报 `interpreter_not_executable`
        rscript = raw_rscript if raw_rscript and os.path.isabs(raw_rscript) else None
    facts: dict = {}
    try:
        nativeggplot.check_library(library)
    except ValueError:
        # 选的包库没了 / 不是目录：多半正是这次失败的原因；不带进会话（不让工具碰它），只告诉模型
        library, facts["chosen_library_unusable"] = None, True
    error = error if isinstance(error, dict) else {}
    allowed = dict(nativeggplot_setup.R_ENVIRONMENT_FAILURES)
    code = error.get("code") if error.get("code") in allowed else None
    params = error.get("params") if isinstance(error.get("params"), dict) else {}
    message = error.get("message") if isinstance(error.get("message"), str) else ""
    report_error = {
        **({"code": code} if code else {}),
        **({"message": message[:2000]} if message else {}),
        **(
            {
                "params": {
                    k: params[k][:200] for k in allowed[code] if isinstance(params.get(k), str)
                }
            }
            if code
            else {}
        ),
    }
    report = {
        "phase": "failed",
        "kind": "native_r",
        **({"outcome": {"code": code}} if code else {}),
        **({"error": report_error} if report_error else {}),
        **({"facts": facts} if facts else {}),
    }
    # 失败点名的包（`packages` 逗号分隔 / `package`）进自检名单，名字过 CRAN 名正则
    named = report_error.get("params") or {}
    raw = ",".join(named[k] for k in ("packages", "package") if isinstance(named.get(k), str))
    good = [
        n
        for n in (p.strip() for p in raw.split(","))
        if nativeggplot_setup.PACKAGE_NAME.fullmatch(n)
    ]
    packages = list(dict.fromkeys(good))[: nativeggplot_setup.MAX_PACKAGES]
    return {"rscript": rscript, "library": library, "packages": packages}, report


def _start_r(
    root: Path, script_path: Path, project_id: str, hooks: dict | None, locale: object
) -> dict:
    """宿主里的 R 修复会话：与桌面同一套 `ctx.r_runtime`。插件不运行 R 脚本，手里没有那次运行失败的记录，如实说没有。"""
    from . import rruntime

    if not script_path.is_file():
        raise fixsession.FixError("fix_script_outside_project", 400)
    # 与桌面同一个键：真实路径相对项目根的 POSIX 写法
    rel = Path(os.path.relpath(script_path, os.path.realpath(root))).as_posix()
    saved = rruntime.remembered(root, rel) or {}
    runtime, _ = r_session_inputs(saved.get("rscript"), saved.get("library"), None)
    facts = {
        "desktop_failure_report": "none: the editor plugin does not run R scripts and has no record of a "
        "failed run. Do not guess what failed; run run_r_selftest, and ask the user what Tavotto showed."
    }
    if saved.get("library") and runtime["library"] is None:
        facts["remembered_library_unusable"] = True
    report = {"phase": "no_failure_report", "kind": "native_r", "facts": facts}
    return _open(
        root,
        script_path,
        project_id,
        locale,
        script=rel,
        prep_session_id=f"r:{rel}",
        report=lambda: report,
        ctx_kwargs={"r_runtime": runtime, "host": True, "read_unrestricted": True, **(hooks or {})},
    )


def start(
    *,
    project_root: str | os.PathLike,
    script: str,
    project_id: str,
    entry: str = "",
    failure: dict | None = None,
    hooks: dict | None = None,
    locale: object = None,
) -> dict:
    """起一个宿主修复会话，回公开状态（含 `fix_id`）。`failure`：宿主这边最近一次打开失败的 `{code, error}`（已脱敏），
    并进 `read_run_report` 的报告里。`hooks`：桥注入的 `on_*_changed` 与可替换的执行器（测试用）。"""
    envfilelock.DEFAULT_WAIT = False  # 这是 MCP 进程：本进程里别的取环境锁的路径同样不排队
    root = Path(project_root)
    script_path = _script_in_project(root, script)
    if script_path is None:
        raise fixsession.FixError("fix_script_outside_project", 400)
    if script_path.suffix.lower() == R_REPAIR_SUFFIX:
        return _start_r(root, script_path, project_id, hooks, locale)
    if script_path.suffix.lower() in R_SOURCE_SUFFIXES:
        # R 源不能进 Python 修复会话（那套工具会把它当 Python 试跑、装 pip 包）
        raise fixsession.FixError("fix_r_unsupported", 400)
    _replace_active()
    target = {"kind": prepsession.TARGET_SCRIPT, "script": script}
    if entry:
        target["entry"] = entry
    sess, _ = prepsession.SESSIONS.check(
        project_id=project_id, project_root=str(root), target=target
    )

    def report() -> dict | None:
        base = prepsession.SESSIONS.report(sess)
        if failure:
            base = {**base, **{k: v for k, v in failure.items() if k in ("code", "error")}}
            lost = failure.get("missing_input")
            if isinstance(lost, dict):
                # 宿主这边打开失败时 worker 实际读不到的那一串（含动态路径）：落成与桌面同形的 `input_location` 需求，
                # `link_data_file` / `read_run_report` 都从这里取；这一份比静态扫描出来的更具体，所以换掉旧的
                reqs = [
                    r
                    for r in base.get("requirements") or []
                    if not (isinstance(r, dict) and r.get("kind") == "input_location")
                ]
                reqs.append(
                    {
                        "id": "data",
                        "kind": "input_location",
                        "origin": "last_attempt",
                        "code": "missing_input",
                        "blocking": False,
                        "payload": dict(lost),
                    }
                )
                base = {**base, "requirements": reqs}
        return base

    return _open(
        root,
        script_path,
        project_id,
        locale,
        script=script,
        prep_session_id=sess.session_id,
        report=report,
        ctx_kwargs={
            **environment_of(sess),
            "host": True,
            "read_unrestricted": True,
            **(hooks or {}),
        },
    )


def _replace_active() -> None:
    """上一次宿主修复没收尾（宿主放弃了它）：本进程只有一个宿主在驱动，新的取代旧的，别让旧的占着单槽。"""
    cur = fixsession.SESSIONS.active()
    if cur is not None and cur.host:
        try:
            end(cur.id)
        except fixsession.FixError:
            pass


def _open(
    root: Path,
    script_path: Path,
    project_id: str,
    locale: object,
    *,
    script: str,
    prep_session_id: str,
    report,
    ctx_kwargs: dict,
) -> dict:
    """登记一个宿主会话（Python 与 R 共用）。"""
    _replace_active()
    holder: dict = {}

    def on_finish() -> None:
        s = holder.get("s")
        if s is not None:
            _drop(s.id)

    s = fixsession.SESSIONS.start(
        scope=project_id,
        prep_session_id=prep_session_id,
        script=script,
        project_root=root,
        host=True,
        ask=_ask,
        report=report,
        audit=fixsession.AuditLog(),
        script_path=script_path if script_path.is_file() else None,
        locale=locale,
        on_finish=on_finish,
        ctx_kwargs=ctx_kwargs,
    )
    holder["s"] = s
    _state(s.id)
    with _STATES_LOCK:
        _SCOPES[s.id] = project_id
        while len(_SCOPES) > _SCOPES_MAX:
            _SCOPES.popitem(last=False)
    if not _ATEXIT["registered"]:
        _ATEXIT["registered"] = True
        atexit.register(shutdown)
    return start_reply(public(s), s)


# --------------------------------------------------------------------------- 问 / 批准
def _ask(s, card: dict) -> dict:
    """宿主里的 `ctx.ask`：**不阻塞、不默认同意**。

    * `done`（`finish` 工具交结论）：与桌面同一份记录；
    * `approve`：这一次调用已被用户点过头（`ctx.host_confirmed`）才答 yes，否则把卡片存下来、答 no（工具回 `needs_approval`，
      什么都没做；本模块随后把存下的卡片落成预览）；
    * 其余（`choice`）：存下来、答 cancelled，由本模块落成 `next: ask_user`。"""
    kind = card.get("kind")
    if kind == "done":
        return fixsession.SESSIONS._ask(s, card, fixsession.NO_REDACTION)
    if kind == "approve":
        if getattr(s.ctx, "host_confirmed", False):
            return {"answer": "yes"}
        _state(s.id).put_card(card)
        return {"answer": "no"}
    if kind == "choice":
        _state(s.id).put_card(card)
        return {"answer": "cancelled"}
    return {"answer": "cancelled"}


# --------------------------------------------------------------------------- 回包
def public(s) -> dict:
    """会话的公开状态（给宿主）：没有令牌、没有卡片、没有绝对路径之外的东西。"""
    pub = fixsession.FixSessions.public(s)
    out = {
        "fix_id": s.id,
        "state": pub["state"],
        "script": pub["script"],
        "outcome": pub["outcome"],
        "summary": pub["summary"],
        "reason": pub["reason"],
        "steps": pub["steps"],
        "stage": pub["stage"],
    }
    if pub.get("run_argv") is not None:
        out["run_argv"] = pub["run_argv"]
    return out


def tool_index(s) -> list[dict]:
    """本会话给宿主的工具：名字、档位、一句话（完整说明与参数结构用 `describe`）。"""
    rows = []
    for t in fixtools.tools_for(s.ctx):
        if t.name in HOST_WITHHELD:
            continue
        first = t.description.split(". ")[0].strip().rstrip(".")
        rows.append({"name": t.name, "tier": t.tier, "about": first[:160]})
    return rows


def describe(s, names: list[str]) -> list[dict]:
    out = []
    for name in names:
        t = fixtools.REGISTRY.get(name)
        if t is None or not offered(name, s.ctx):
            continue
        out.append(
            {
                "name": t.name,
                "tier": t.tier,
                "description": t.description,
                "input_schema": t.schema,
            }
        )
    return out


def _clip(text: str) -> str:
    return text if len(text) <= RESULT_CHARS else text[:RESULT_CHARS] + "\n[truncated]"


def _clip_args(arguments: dict) -> dict:
    out = {}
    for k, v in arguments.items():
        raw = json.dumps(v, ensure_ascii=False, default=str)
        out[k] = v if len(raw) <= 600 else raw[:600] + "…"
    return out


def _confirm_reply(
    s,
    tool: str,
    arguments: dict,
    *,
    summary: str,
    card: dict | None,
    note: str = "",
    question: str = "",
) -> dict:
    tier = fixtools.REGISTRY[tool].tier
    preview: dict = {"tool": tool, "tier": tier, "summary": summary}
    if card:
        for key in ("details", "packages", "reads", "not_read"):
            if card.get(key):
                preview[key] = card[key]
    reply = {
        "ok": True,
        "status": STATUS_CONFIRM,
        "code": CODE_CONFIRM,
        "fix_id": s.id,
        "executed": False,
        "preview": preview,
        "arguments": _clip_args(arguments),
        "next": {
            "action": "ask_user",
            "question": question or f"要让 Tavotto 这样做吗？{summary}",
            "options": ["同意，照这样做", "不同意"],
        },
        "confirm_with": {
            "mode": "tool",
            "fix_id": s.id,
            "tool": tool,
            "arguments": arguments,
            "explicit_confirm": True,
        },
        "how": "用户同意后，用完全相同的 tool 与 arguments 再调一次并带 explicit_confirm=true 才会执行；"
        "参数改了一个字就要重新预览。用户不同意就换一个办法或结束，不要替用户点头。",
    }
    if note:
        reply["note"] = note
    return reply


def _question_reply(s, card: dict) -> dict:
    options = [
        {"id": o.get("id"), "label": o.get("label")}
        for o in card.get("options") or ()
        if isinstance(o, dict)
    ]
    return {
        "ok": True,
        "status": STATUS_QUESTION,
        "code": CODE_QUESTION,
        "fix_id": s.id,
        "executed": False,
        "next": {
            "action": "ask_user",
            "question": str(card.get("summary") or ""),
            "options": [o["label"] for o in options if o.get("label")],
            **({"allow_other": True} if card.get("allow_other") else {}),
        },
        "options": options,
        "how": "把问题原样交给用户，按用户的回答继续（需要时把选中的值放进后面工具的参数里）；不要替用户选。",
    }


#: R 修复收尾给用户的话（维护者批准原文，Desk 卡 c-9610aa48cb）：只有自检通过才走得到（`finish` 的 `fixed` 只认它）
R_FINISH_TEXT = (
    "R 环境检查通过，但 {script} 还没有重新运行。请在 Tavotto 中点「用 R 运行」；"
    "成功后点「允许 MCP 编辑」，AI 编辑器就能继续修改这张图。"
)
#: 更换 R 之前的确认（同一张卡的原文，分行）：整段就是问句，前面不加套话
R_RUNTIME_QUESTION = (
    "为了让 {script} 正常运行，建议更换 Tavotto 使用的 R。\n"
    "换成：{rscript}\n"
    "R 包位置：{library}\n"
    "只更改 Tavotto 的设置，不影响您电脑上的 R。更换后，请在 Tavotto 中重新点「用 R 运行」。\n"
    "是否更换？"
)


def _script_name(s) -> str:
    return os.path.basename(fixsnapshots.script_rel(s.ctx) or "")


def _r_runtime_question(s, card: dict) -> str:
    return R_RUNTIME_QUESTION.format(
        script=_script_name(s),
        rscript=card.get("rscript"),
        library=card.get("library") or "R 的默认位置",
    )


def call(
    fix_id: str,
    tool: object,
    arguments: object,
    *,
    explicit_confirm: bool = False,
) -> dict:
    """宿主调用一个修复工具。两步确认见模块说明；其余原样 `run_tool`。"""
    s = _find(fix_id)
    if s.state == fixsession.STATE_FINISHED or s.cancel.is_set() or s.settling:
        raise fixsession.FixError("fix_session_ended", 409)
    reg = fixtools.REGISTRY.get(tool) if isinstance(tool, str) else None
    if reg is not None and reg.name in WITHHELD_ROUTES and not offered(reg.name, s.ctx):
        return {
            "ok": False,
            "code": "tool_unavailable",
            "fix_id": s.id,
            "tool": reg.name,
            "executed": False,
            "error": WITHHELD_ROUTES[reg.name][0],
            "next": {"action": "ask_user", "question": WITHHELD_ROUTES[reg.name][1]},
        }
    if reg is None or not offered(reg.name, s.ctx):
        return {
            "ok": False,
            "code": "tool_unavailable",
            "fix_id": s.id,
            "error": "这个工具在宿主里的修复会话不可用。可用的见 mode=start 回的 tools。",
        }
    if not isinstance(arguments, dict):
        return {
            "ok": False,
            "code": "bad_arguments",
            "fix_id": s.id,
            "error": "arguments 必须是对象。",
        }
    st = _state(s.id)
    digest = digest_of(reg.name, arguments)
    confirmed = bool(explicit_confirm) and st.consume(digest)
    if reg.tier in GATED_TIERS and not confirmed:
        st.add(digest, reg.name)
        note = (
            "没有找到对应的预览（已过期、参数不同或没预览过），所以这次没有执行，请按预览重新确认。"
            if explicit_confirm
            else ""
        )
        return _confirm_reply(
            s,
            reg.name,
            arguments,
            summary=GATE_NOTES.get(reg.name, "执行这个会改动你电脑或联网的步骤"),
            card=None,
            note=note,
        )
    st.take_card()  # 丢掉上一次调用残留的（理论上没有）
    try:
        # 宿主的一次调用不能挂十分钟：别的进程握着环境锁时不排队，直接回 `env_busy`（桌面那边才排队等）
        with envfilelock.wait_policy(wait=False, cancel=s.cancel):
            out = fixsession.SESSIONS.call_tool(
                s.id, s.token, reg.name, arguments, confirmed=confirmed
            )
    except fixsession.FixError as exc:
        if exc.code == "fix_tool_forbidden":
            raise fixsession.FixError("fix_session_ended", 409) from exc
        raise
    if s.finished.is_set() and s.state != fixsession.STATE_FINISHED:
        fixsession.SESSIONS.settle(s)
    card = st.take_card()
    if card is not None and card.get("kind") == "approve":
        # 工具回的是「用户没同意」之类（`_ask` 对没预览过的批准卡一律答 no）：把存下的卡片落成预览，用户点头后同一份再调
        st.add(digest, reg.name)
        summary = str(card.get("summary") or "")
        question = ""
        if card.get("template") == "r_runtime":
            summary = question = _r_runtime_question(s, card)
        return _confirm_reply(s, reg.name, arguments, summary=summary, card=card, question=question)
    if card is not None and card.get("kind") == "choice":
        return _question_reply(s, card)
    if s.last_code == CODE_ENV_BUSY:
        return _busy_reply(s, reg.name)
    reply = {
        "ok": not out.get("is_error"),
        "fix_id": s.id,
        "tool": reg.name,
        "result": _clip(str(out.get("content") or "")),
        "state": public(s),
    }
    if s.last_code:
        reply["code"] = s.last_code
    if reg.name == "finish" and s.outcome == fixsession.OUTCOME_FIXED:
        reply["verified"] = False
        if s.ctx.r_runtime is not None:
            # 正文只放给用户的话；给 AI 的下一步单放结构化字段（用户做完那两步之后才调）
            reply["result"] = R_FINISH_TEXT.format(script=_script_name(s))
            reply["after_user"] = {"tool": "tavotto_open_figure"}
        else:
            reply["next_step"] = (
                "没有经过 Tavotto 的验证运行：请用 tavotto_open_figure 重新打开这张图，确认问题真的消失了再告诉用户。"
            )
    return reply


def _busy_reply(s, tool: str) -> dict:
    """环境正被别处改（桌面里的修复 / 另一个宿主会话 / 依赖准备）：没改动，把「等一等再试」交给用户，不让模型循环重试。"""
    return {
        "ok": False,
        "code": CODE_ENV_BUSY,
        "fix_id": s.id,
        "tool": tool,
        "executed": False,
        "error": "这个环境此刻正在被另一处修复使用，这一步没有改动任何东西。",
        "next": {
            "action": "ask_user",
            "question": "Tavotto 里正在修这个环境，等它完成后再试？",
            "options": ["等它完成后再试", "先不改环境"],
        },
        "state": public(s),
    }


def status(fix_id: str, *, describe_tools: list[str] | None = None) -> dict:
    s = _find(fix_id)
    out = {"ok": True, **public(s)}
    if describe_tools:
        out["tools"] = describe(s, [n for n in describe_tools if isinstance(n, str)])
    return out


def end(fix_id: str) -> dict:
    """结束会话：已经由 `finish` 工具收尾的原样返回；否则取消（outcome=cancelled）并收尾。"""
    s = _find(fix_id)
    if s.state != fixsession.STATE_FINISHED:
        s.cancel.set()
        fixsession.SESSIONS.settle(s, "cancelled")
    return {"ok": True, **public(s)}


R_START_HOW = (
    "这是 R 脚本：只查这台电脑的 R 环境、改 Tavotto 为它记住的 Rscript / 包库，插件不运行脚本。这里没有那次运行失败的记录："
    "先调 run_r_selftest（或 read_r_environment），再问用户 Tavotto 里显示了什么。缺包请用户自己安装；"
    "不要自己装包、不要运行或修改脚本。收尾调工具 finish，或用 mode=finish 放弃。"
)


def start_reply(s_public: dict, s) -> dict:
    if s.ctx.r_runtime is not None:
        return {
            "ok": True,
            **s_public,
            "r_repair": True,
            "tools": tool_index(s),
            "how": R_START_HOW,
        }
    return {
        "ok": True,
        **s_public,
        "tools": tool_index(s),
        "how": (
            "用 mode=tool 调这些修复工具（先 read_run_report 看失败原因）；会改环境或联网的动作要先预览、用户同意后带 "
            "explicit_confirm=true 再调；需要某个工具的参数结构时用 mode=status 的 describe。收尾调工具 finish，"
            "或用 mode=finish 放弃。不要自己 pip install、也不要改用户的脚本。"
        ),
    }


__all__ = [
    "FixError",
    "GATED_TIERS",
    "STATUS_CONFIRM",
    "STATUS_QUESTION",
    "call",
    "describe",
    "digest_of",
    "end",
    "environment_of",
    "public",
    "shutdown",
    "start",
    "start_reply",
    "status",
    "tool_index",
]
