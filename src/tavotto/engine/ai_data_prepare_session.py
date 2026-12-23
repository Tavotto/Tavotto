"""「让 AI 整理这份数据」的会话层（ADR 0215 接线第 1 期·后端）：一次会话 = 一个线程里跑内置执行器的「模型 ↔ `data_prepare` 工具」循环，
候选 / 试跑 / 采用全部复用 `ai_data_prepare`（本模块不碰脚本执行、不写用户文件，只管会话表、状态、预算累计与清理）。纯标准库，Flask 父进程 import。

**为什么循环在本进程（不是 `agent_runner` 子进程）**：与修复会话同形（`fixsession`，ADR 0149 第 116 行「内置执行器的循环在本进程线程里跑」）。
这里的理由是**两个父进程回调**——`run_script` 与 `check` 要用 `fixtools.trial.run_python`（写入绊线 + 禁起进程 + 有就套系统沙盒 + 断网 + 读白名单）
和候选目录的账（输入 sha256、输出 sha256、同一输入两次字节相同），这些本来就只能在父进程里做；循环本身只是调模型与调工具。**模型写的代码**
一行也不在本进程里执行：它只经 `trial.run_python` 在受限子进程里跑。密钥只在内存（`HttpModel` 对象与 `Redactor`），不进事件 / 状态 / 日志。

**状态机**（`state`，闭集）：`running`（本轮在跑；`phase` ∈ reading / writing / running / checking / cancelling）→ `ready`（有一份通过检查的整理结果，可出图 / 可采用）
/ `failed`（`reason` 是稳定码）/ `cancelled` / `asking`（AI 经 `ask_user` 问了一句、在等回复，还没有可用结果；修订 2026-12-01）；
`ready` →（接着说）`running` → `ready`；`asking` / `failed` / `cancelled` →（回复 / 接着说，同一个会话里从头做新候选）`running`；`ready` →（采用）`adopted`。
**接着说**：同一个会话 id、同一个任务。上限（轮数 / token / 墙钟 / check 次数；试跑次数、数据原文累计量、脚本输出累计量也一并带进去）按**整个任务**累计、
不重置：第 N 轮的上限 = 总上限 − 前面各轮已用。墙钟 = 各轮实际运行时间之和（用户看结果的空闲不算）。不够再跑一轮 = `prepare_budget_exhausted`（在任何模型请求之前）。
新一轮在**新的候选目录**里做（放一份上一个候选 `prepare.py` 的原字节）：这一轮失败 / 取消 / 超限只删新目录，会话回到 `ready`，上一轮的可用结果原样保留
（`last_round` 记这一轮的结局）；成功才换过去并删旧目录。续跑期间 `ready` 的结果不对外（不能采用、`table_path` 回 None）。

**轮询只给闭集码与整数**：状态、阶段、轮次、各项预算的 `[已用, 上限]`、结果的行数 / 列数、是否在等回复、对话记录的版本号；不含文件内容、列名、路径、用户的话、模型的话、脚本输出。
**对话记录**（用户的话 / AI 做的每一步 / AI 的话，`transcript()`）与轮询分开：只在内存里，只回给带会话鉴权的同项目界面，不进日志 / 任务历史 / 遥测。
模型建议的画法（列名）与整理好的表的路径只经 `roles()` / `table_path()` 给后面接线的代码，不进轮询。
"""

from __future__ import annotations

import logging
import re
import secrets
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field, replace
from pathlib import Path

from . import (
    ai_agents,
    ai_connections,
    ai_data_aichoice as choice_mod,
    ai_data_figure,
    ai_data_prepare as dp,
    ai_data_prepare_cli as cli_mod,
    ai_providers,
    ai_tasks,
    config,
    datafigfeedback as feedback_mod,
    datafigsettle as settle_mod,
    datalink,
    discover,
    fixsession,
    hosted_ai,
    pool,
)
from .agent_runner import loop, prepare_tools
from .agent_runner.prepare_tools import normalize_label
from .agent_runner.redact import NO_REDACTION, Redactor
from .agent_runner.tools import RunEnvelope
from .agent_runner.wires import RunnerFailure

LOG = logging.getLogger(__name__)

#: 子开关（`ai.data_figure.prepare`，默认开、显式 `false` 才关；2026-12-04 起，见 ADR 0215 同日修订）：模型写的代码能不能执行必须有独立的闸，与数据出图总开关同时开才可用
#: （与在途 #2422 把总开关挪进去的 `ai.data_figure` 同一个命名空间）
SWITCH_SECTION, SWITCH_KEY = "data_figure", "prepare"

STATE_RUNNING = "running"
STATE_READY = "ready"
STATE_FAILED = "failed"
STATE_CANCELLED = "cancelled"
STATE_ADOPTED = "adopted"
#: AI 问了用户一句、在等回复，手里还没有一份可用的结果（ADR 0215 修订 2026-12-01）。已有结果时 AI 反问 = 仍是 `ready`，`question` 为真
STATE_ASKING = "asking"
STATES = (
    STATE_RUNNING,
    STATE_READY,
    STATE_FAILED,
    STATE_CANCELLED,
    STATE_ADOPTED,
    STATE_ASKING,
)
#: 没有可用结果、但可以在同一个会话里接着说的状态（回复 AI 的提问 / 失败或取消后换句话再来）：新一轮从头写脚本，上限照旧累计
_RESTARTABLE = (STATE_ASKING, STATE_FAILED, STATE_CANCELLED)
_TERMINAL = (STATE_FAILED, STATE_CANCELLED, STATE_ADOPTED)

#: `phase` 的闭集（按工具名归类；不带任何内容）。另有一个值 `cancelling`：用户已请求取消、本轮还没停下（取消 Event 已传给试跑，`trial.run_python(cancel=…)` 以超时同一条路径杀掉子进程；
#: 置位到线程收尾之间仍有一小段，见 `cancel()`）——轮询据此不再显示成「正在跑」
PHASE_OF = {
    "list_dir": "reading",
    "read_file": "reading",
    "sample_file": "reading",
    "look_table": "reading",
    "create_file": "writing",
    "append_file": "writing",
    "edit_file": "writing",
    "run_python": "running",
    "check": "checking",
    "finish": "checking",
}

#: 失败 / 结局 `reason` 的闭集
AGENT_REASONS = frozenset(
    {
        "max_turns",
        "budget",
        "tool_error_loop",
        "auth",
        "quota",
        "refused",
        "network",
        "internal",
        "cancelled",
    }
)
REASONS = AGENT_REASONS | {"timeout", "check_not_passed"}

#: 上限（初值取 ADR 0215 第五节；可被测试改小）。整个任务的总量
LIMITS = prepare_tools.PREPARE_LIMITS
MAX_RUNNING = 2
MAX_LIVE = 8  # 运行中 + 待采用的会话数上限
KEEP_TERMINAL = 8
#: 再跑一轮至少要剩多少，否则连一次 check 都做不完（check 全量那一遍至少要 `FULL_RUN_MIN_S` + 20 s 的墙钟，见 `Checker.check`）
MIN_ROUND_TURNS = 2
MIN_ROUND_TOKENS = 20_000
MIN_ROUND_SECONDS = dp.FULL_RUN_MIN_S + 20.0

INSTRUCTION_MAX_CHARS = 2000
DEFAULT_INSTRUCTION = (
    "Turn this data file into one tidy table that a researcher can plot "
    "(the table they would most likely want from this kind of file)."
)
#: 任务契约里的 `user_intent`：只是个占位。用户的话不进任务历史库（那是本机的明文库，会出现在诊断相关的读取里），只在内存里交给模型
TASK_INTENT = "data_prepare"
EARLIER_KEEP = 5
#: 对话记录（只在内存里，经带会话鉴权的 `transcript()` 给界面；**不进**轮询、日志、任务历史、遥测）的条数与每条 AI 文字的长度上限
TRANSCRIPT_MAX = 240
AI_TEXT_MAX = 4000
#: 对话记录里「步骤」的闭集（与 `phase` 同一组码）
STEP_CODES = ("reading", "writing", "running", "checking")
#: 工具之外读取项目文件的后缀：**不限**（`("",)` = 任何文件名）。数据准备的用处正是认不得的格式（`.lammpstrj` / `species.out` / 无扩展名的
#: `OUTCAR`），所以不能沿用 `ai_data_figure.TABLE_SUFFIXES`；遍历规则（隐藏 / 剪枝目录 / 不跟随链接 / 非普通文件）与 `凭据形状` 的拒绝（`ReadScope`）原样
SOURCE_SUFFIXES: tuple[str, ...] = ("",)

_SID = re.compile(r"[0-9a-f]{12}")
_RID = re.compile(r"[A-Za-z0-9_-]{8,64}")


class SessionError(Exception):
    """对外的稳定错误码（同 `ai_data_prepare.PrepareError`；两者在端点一并映射）。"""

    def __init__(self, code: str, status: int = 409):
        super().__init__(code)
        self.code = code
        self.status = status


# --------------------------------------------------------------------------- 开关与连接
def prepare_default() -> bool:
    """`ai.data_figure.prepare` 缺省时的值，**缺省值的唯一出处**。2026-12-04 起为 `True`（维护者拍板，ADR 0215 同日修订）；要关就显式设 `false`。"""
    return True


def prepare_enabled() -> bool:
    """子开关：`ai.data_figure.prepare` 是**显式布尔值**时以它为准；键不存在或不是布尔值（"false"、0、None 都不算）时取 `prepare_default()`
    （与 `ai_data_gate.enabled()` 同一口径）。不含总开关与连接条件——那两道由 `app._data_prepare_gate` / `_data_prepare_available` 另判。"""
    section = config.ai_settings().get(SWITCH_SECTION)
    if isinstance(section, dict) and isinstance(section.get(SWITCH_KEY), bool):
        return section[SWITCH_KEY]
    return prepare_default()


#: 内置 AI（Tavotto Agent）里这类任务的名字（网关按它记账、下发上限；`hosted_ai.KINDS`）
HOSTED_KIND = "data_prepare"


def _hosted_placeholder() -> dict | None:
    """「Tavotto Agent」占位连接（还没开网关任务、没有通行证）；此刻不可用 = None。只读本地，不联网。"""
    virtual = hosted_ai.virtual_record()
    return ai_providers.builtin_conn(virtual) if virtual is not None else None


def resolve_connection(*, refresh: bool) -> dict | None:
    """这次会用的连接：Key / 账号登录，内置 AI「Tavotto Agent」的占位（真发请求前由 `make_model` 开网关任务），或订阅登录
    （`sub:codex` / `sub:claude`，`kind == "cli"`，走 `ai_data_prepare_cli`；ADR 0215 修订 2026-12-07 第二节）。尊重「读懂数据」选的 AI（`ai_data_aichoice`）：
    关了 = 没有；指定了某个连接 = 只用那一个，用不了就是没有，**绝不换别家**；`auto` 与「读懂数据」同一顺序（内置 AI 可用时排第一，其次自己的 Key，
    ADR 0200 / 维护者 2026-11-21），`auto` 的顺序是内置 AI → 自己的 Key → 已登录的订阅（用户 2026-12-07，整理专用；「读懂数据」的 `auto` 仍不顺延，`ai_data_roles._auto_connection`）。
    订阅连接还要它的适配器支持整理的命令（`build_prepare_command`），不支持 = 没有。`refresh=True` 才联网刷新令牌（只在工作线程里调）。"""
    try:
        if ai_connections.builtin_forced() is False:
            return None
        pinned_mode, _cid = choice_mod.read_choice()

        def auto() -> dict | None:
            hosted = _hosted_placeholder()
            if hosted is not None:
                return hosted
            own = (
                fixsession.connection()
                if refresh
                else ai_connections.first_key_connection(refresh=False)
            )
            return own if own is not None else _first_subscription()

        conn = choice_mod.resolve(auto)
        if refresh and pinned_mode == "connection" and conn is not None:
            conn = choice_mod.refresh_key(conn)
        if conn is None:
            return None
        if conn.get("kind") == "cli" and not _cli_supported(conn):
            return None
        return conn
    except Exception:  # noqa: BLE001 - 探测失败 = 没有
        return None


def _first_subscription() -> dict | None:
    """`auto` 的最后一档：已登录的订阅（用户 2026-12-07「用订阅」，推翻 2026-12-02「B2」对整理的限制）。多份订阅时按连接视图 / 能力缓存里的现有顺序取第一个
    适配器支持整理的；没有 = None。"""
    for _cap, conn in choice_mod.cli_conns():
        if _cli_supported(conn):
            return conn
    return None


def _cli_supported(conn: dict) -> bool:
    """这条订阅连接的适配器能不能起「整理」的命令（覆写了 `build_prepare_command`）。"""
    agent = ai_agents.get_agent(str(conn.get("agent") or ""))
    return (
        agent is not None
        and type(agent).build_prepare_command is not ai_agents.AgentDefinition.build_prepare_command
        and bool(str(conn.get("model") or "").strip())
    )


def connection_kind(conn: dict | None) -> str | None:
    """连接种类（界面据它选隐私说明那一句）：内置 AI `hosted`、订阅登录 `cli`、自己的 Key / 账号登录 `key`、没有 `None`。种类只有这一处判。"""
    if conn is None:
        return None
    if conn.get("hosted") is True:
        return "hosted"
    return "cli" if conn.get("kind") == "cli" else "key"


def failed_connection_label(conn: dict | None) -> str:
    """登录失败时界面要写明的连接名（与「分析用的 AI」列表里的名字同一个来源）；`conn` 为 None（连接没解析出来）时取用户指定的那一个。
    内置 AI 不给名字：它没有 Key 可查、也没有登录可重来，界面用通用那一句。找不到 = 空串。永不抛。"""
    try:
        if conn is None:
            mode, cid = choice_mod.read_choice()
            cid = cid if mode == "connection" else None
        elif conn.get("hosted") is True:
            return ""
        else:
            cid = conn.get("conn_id") or conn.get("provider_id")
        if not cid or cid == hosted_ai.PROVIDER_ID:
            return ""
        found = next((o for o in choice_mod.options() if o["id"] == cid), None)
        return str(found["label"])[:80] if found else ""
    except Exception:  # noqa: BLE001 - 取不到名字就用通用那一句
        return ""


def pick_connection() -> dict | None:
    """起会话时只问「有没有」：不联网、不刷新令牌。"""
    return resolve_connection(refresh=False)


class UseSubscription(Exception):
    """`make_model()` 刷新令牌后解析到的是订阅登录（`auto` 下存着的账号登录刷不出令牌、顺延到了订阅）：不建模型，调用方改走 `_cli_agent`
    并用这里带回的那条连接——派发与建模型看的是同一次解析的结果（Codex #2652）。"""

    def __init__(self, conn: dict):
        super().__init__("subscription")
        self.conn = conn


class _Built(tuple):
    """`make_model()` 的返回：解包仍是 `(模型, Redactor)`；内置 AI 时多带这一轮的网关任务（`lease`，调用方必须在这一轮的每一条路上关）与它的上限（`limits`）。"""

    lease: hosted_ai.Lease | None
    limits: hosted_ai.TaskLimits | None
    #: 这一轮实际用的连接（失败时说清是哪一个、日志记种类用）
    conn: dict | None

    def __new__(cls, model, redactor, lease=None, conn=None):
        self = super().__new__(cls, (model, redactor))
        self.lease = lease
        self.conn = conn
        self.limits = lease.limits() if lease is not None else None
        return self


def _hosted_reason(err: hosted_ai.HostedError | None) -> str:
    """开网关任务失败码 → 整理会话的结局码（`AGENT_REASONS`，界面已有对应文案）：额度类（含服务端还没开这类任务）`quota`、未授权 `auth`、其余 `network`。
    与 `hosted_ai.structured_reason` 同一套归类，不另起一份。"""
    return {"quota": "quota", "auth": "auth"}.get(hosted_ai.structured_reason(err), "network")


def make_model(kind: str = HOSTED_KIND):
    """工作线程里真要开跑时：刷新令牌 + 建模型（返回 `(模型, Redactor)`，内置 AI 时是带 `lease` / `limits` 的 `_Built`）。拿不到连接 = `RunnerFailure("auth")`。

    选中的是内置 AI（占位）：开一个 `data_prepare` 网关任务，换上通行证与上限；开不成——`auto` 时按同一顺序静默退到自己的 Key、再到已登录的订阅
    （`UseSubscription`；2026-12-11 补上后一档：原先只登录了订阅的用户会看到「无法连接 AI」）；指定了内置 AI 时不换别家。其余 = 一个安静的失败码（额度 `quota` / 未授权 `auth` / 网络与网关故障 `network`），不卡住。"""
    conn = resolve_connection(refresh=True)
    if conn is None:
        raise RunnerFailure("auth", "no_connection")
    if conn.get("kind") == "cli":
        raise UseSubscription(conn)
    if not hosted_ai.needs_task(conn):
        return _Built(*fixsession.build_model(conn), conn=conn)
    lease = hosted_ai.lease(kind)
    if not lease.ok:
        auto = choice_mod.read_choice()[0] == "auto"
        own = fixsession.connection() if auto else None
        if own is None:
            sub = _first_subscription() if auto else None
            if sub is not None:
                raise UseSubscription(sub)
            reason = _hosted_reason(lease.error)
            raise RunnerFailure(
                reason, "hosted_" + (lease.error.code if lease.error else "unknown")
            )
        return _Built(*fixsession.build_model(own), conn=own)
    try:
        return _Built(*fixsession.build_model(lease.conn()), lease=lease, conn=conn)
    except BaseException:
        lease.close()  # 模型没建成：任务不能留着
        raise


def _capped(limits, lease_limits: hosted_ai.TaskLimits | None):
    """这一轮的预算再被网关下发的上限压一次（轮数 / 总 token / 单次输出取小；墙钟不变）。自己的 Key = 原样。"""
    if lease_limits is None:
        return limits
    return replace(
        limits,
        max_turns=min(limits.max_turns, lease_limits.max_turns),
        max_total_tokens=min(limits.max_total_tokens, lease_limits.max_total_tokens),
        max_output_tokens=min(limits.max_output_tokens, lease_limits.max_output_tokens),
    )


def default_python(project_root: Path) -> str:
    """整理脚本用的解释器：项目的解释器（`pool.resolve_worker_python`，只读决策、不发现不起子进程）。"""
    try:
        return str(pool.resolve_worker_python(str(project_root), discover=False)[0])
    except Exception:  # noqa: BLE001 - 失败的显式选择也是「没有可用解释器」，不静默换别的
        raise SessionError("prepare_python_unavailable", 409) from None


# --------------------------------------------------------------------------- 会话
@dataclass
class PrepareJob:
    sid: str
    scope: str  # 项目 id
    project_root: Path
    source_rel: str
    python: str
    state: str = STATE_RUNNING
    rid: str | None = None
    round: int = 1
    phase: str | None = None
    reason: str = ""
    #: 最近一次「接着说」那一轮的结局 `{ok, reason}`；没有接着说过 = None
    last_round: dict | None = None
    #: 当前可用的候选（`ready` 且 `stage` 过）；本轮在建的候选是 `work`
    cand: dp.PrepareCandidate | None = None
    work: dp.PrepareCandidate | None = None
    #: 用户的话（只在内存里，给模型 / 下一轮的「之前的请求」；不进轮询、日志、任务历史）
    instructions: list[str] = field(default_factory=list)
    #: 界面语言代码（`prepare_tools.PREPARE_LANGUAGES` 的键）；请求里的 `locale` 经 `normalize_language` 得来，认不出 = None。「接着说」沿用它（可被新的 `locale` 更新）
    language: str | None = None
    #: 整个任务的累计用量（已结束的各轮之和）
    used: dict = field(
        default_factory=lambda: {
            "turns": 0,
            "tokens": 0,
            "wall_s": 0.0,
            "runs_used": 0,
            "checks_run": 0,
            "source_bytes": 0,
            "run_chars": 0,
        }
    )
    #: 本轮进行中的计数（轮询用；本轮结束并入 `used`）
    live_turns: int = 0
    live_tokens: int = 0
    live_t0: float | None = None
    cancel_requested: bool = False
    adopting: bool = False
    #: 源文件所在的关联文件夹已经换掉 / 断开：`source_rel` 这个名字现在指向别的数据，会话对外当作不存在，收场后清掉
    detached: bool = False
    #: 采用之后（进程内、会话还在时）记下的「已落在项目里的那张表」：`{table, sha256, size, script, source_rel, roles, meta}`；
    #: 之后出备选直接读它（`ai_data_prepare_figure.resolve`），不必再跑一次 AI 整理。进程重启后没有（会话不在 = `prepare_not_found`）
    adopted_table: dict | None = None
    task_id: str | None = None
    seen_rids: set = field(default_factory=set)
    created: float = field(default_factory=time.time)
    ready_at: float | None = None
    thread: threading.Thread | None = None
    lock: threading.Lock = field(default_factory=threading.Lock)
    #: 本轮 `done` 事件与工具集的累计量（agent 回调填；`_finish_round` 取）
    round_done: dict = field(default_factory=dict)
    round_usage: dict = field(default_factory=dict)
    #: 本轮 AI 经 `ask_user` 问的那一句（没问 = ""）与它给的选项（开放题 = 空）
    round_asked: str = ""
    round_options: list = field(default_factory=list)
    #: 一次问几件事时的表单（ADR 0245 第三期，`[{label, options, initial}]`；没有 = 空）
    round_fields: list = field(default_factory=list)
    #: 对话记录（见 `TRANSCRIPT_MAX`）：`{kind: user|step|ai|end, round, …}`；`transcript_rev` 每改一次加一（轮询只带这个整数）
    transcript: list = field(default_factory=list)
    transcript_rev: int = 0
    #: AI 最近一轮是不是在等用户回复
    question: bool = False
    #: `instructions` 里前多少条已经被当前可用的脚本回答（「之前的请求」只列这些）；最近一次成功是第几轮
    answered: int = 0
    ok_round: int = 0


def _log(job: PrepareJob, item: dict) -> None:
    """往对话记录里记一条（调用方不必持锁：只有本轮的线程与起一轮的请求线程会写，二者不重叠；读的一方拿到的是拷贝）。"""
    with job.lock:
        t = job.transcript
        if item["kind"] == "step" and t and t[-1]["kind"] == "step":
            last = t[-1]
            if last["round"] == item["round"] and last["code"] == item["code"]:
                # 连着几次同一类动作（读了三段文件）并成一条，只加次数；有一次没成就记没成
                last["n"] += 1
                last["ok"] = last["ok"] and item["ok"]
                job.transcript_rev += 1
                return
        t.append(item)
        if len(t) > TRANSCRIPT_MAX:
            del t[: len(t) - TRANSCRIPT_MAX]
        job.transcript_rev += 1


def _same(a: str, b: object) -> bool:
    return isinstance(b, str) and secrets.compare_digest(a.encode(), b.encode())


class _SessionExecutor(dp.PrepareExecutor):
    """`PrepareExecutor` + 把任务号交给会话（取消经 `ai_tasks.cancel`，与「进入提交」互斥的那道门；不另置一个旁路 Event）。"""

    def __init__(self, job: PrepareJob, *a, **kw):
        super().__init__(*a, **kw)
        self._job = job

    def execute(self, run):
        job = self._job
        with job.lock:
            job.task_id = run.task_id
            wanted = job.cancel_requested
        if wanted:
            ai_tasks.cancel(run.task_id)
        return super().execute(run)


#: 起订阅 CLI 的构造器；`None` = `ai_data_prepare_cli.default_launcher`。只给测试（假 CLI）替换，生产里永远是 None
CLI_LAUNCHER = None


def _agent(job: PrepareJob, model, redactor: Redactor, limits):
    """进程内驱动 `data_prepare` 工具集的 `agent` 回调：与 `ai_data_prepare.inprocess_agent` 同一个循环，但带这次连接的密钥过滤器
    （写进 `prepare.py` 的内容含密钥就拒写；采用会把脚本放进用户项目）和进度事件。"""
    return _agent_via(
        job,
        redactor,
        limits,
        lambda envelope, emit, cancel: loop.run(
            model, prepare_tools.DataPrepareToolset(), envelope, emit, cancel
        ),
    )


def _cli_agent(job: PrepareJob, conn: dict, limits):
    """订阅登录的 `agent` 回调（`ai_data_prepare_cli`）：同一套工具、同一个候选与父进程回调，只是「模型」是一个起在空目录里的 CLI。
    没有密钥过滤器可带（登录凭据 Tavotto 不读不存），所以 `NO_REDACTION`；写进脚本的密钥形状仍由 `ConvertSession` 的 `secret_in_content` 与 `scrub` 兜。"""
    return _agent_via(
        job,
        NO_REDACTION,
        limits,
        lambda envelope, emit, cancel: cli_mod.run_round(
            sid=job.sid,
            conn=conn,
            envelope=envelope,
            emit=emit,
            cancel=cancel,
            max_seconds=limits.max_seconds,
            launcher=CLI_LAUNCHER,
        ),
    )


def _agent_via(job: PrepareJob, redactor: Redactor, limits, drive):
    """两种连接共用的 `agent` 回调骨架：进度事件、用量与「AI 问了一句」的收集都在这里；`drive(envelope, emit, cancel)` 只负责「谁来做这一轮」，必须发出一条 `done`。"""

    def run(cand, hooks, instruction, cancel):
        done: dict = {}
        last_said = [""]  # 最后一次工具调用之后说的话

        def emit(event: dict) -> None:
            try:
                kind = event.get("type")
                if kind == "tool":
                    last_said[0] = ""
                    code = PHASE_OF.get(str(event.get("name")))
                    job.phase = code or job.phase
                    if code in STEP_CODES:
                        _log(
                            job,
                            {
                                "kind": "step",
                                "round": job.round,
                                "code": code,
                                "ok": event.get("ok") is True,
                                "n": 1,
                            },
                        )
                elif kind == "text":
                    # AI 说的话：过一遍这次连接的密钥过滤器再留（与子进程执行器的发射器同一条规矩），只进内存里的对话记录
                    text = redactor.redact(str(event.get("text") or "")).strip()[:AI_TEXT_MAX]
                    if text:
                        last_said[0] = text
                        _log(job, {"kind": "ai", "round": job.round, "text": text, "role": "note"})
                elif kind == "usage":
                    job.live_turns = max(job.live_turns, int(event.get("turn") or 0))
                    job.live_tokens += int(event.get("input_tokens") or 0) + int(
                        event.get("output_tokens") or 0
                    )
                elif kind == "done":
                    done.update(event)
            except Exception:  # noqa: BLE001 - 进度丢了不影响任务
                pass

        hooks.language = (
            job.language
        )  # 界面语言代码（只有代码）：用户没写请求时模型按它写总结 / 提问
        hooks.no_request = instruction == DEFAULT_INSTRUCTION
        envelope = RunEnvelope(
            task_type=dp.TASK_TYPE,
            cwd=cand.dir,
            target="",
            instruction=instruction,
            limits=limits,
            redactor=redactor,
            hooks=hooks,
        )
        try:
            drive(envelope, emit, cancel)
        finally:
            usage = hooks.extras.get("usage")
            job.round_usage = usage() if callable(usage) else {}
            job.round_done = dict(done)
            asked = hooks.extras.get("asked")
            job.round_asked = asked if isinstance(asked, str) else ""
            if not job.round_asked and done.get("ok") and cand.checked is None:
                # 没调 `ask_user`、把问题写在了结束语里：用户看到的是同一句话，按同一件事处理
                job.round_asked = last_said[0] if _is_question(last_said[0]) else ""
            opts = hooks.extras.get("asked_options")
            job.round_options = (
                [redactor.redact(o) for o in opts if isinstance(o, str)]
                if isinstance(opts, list)
                else []
            )
            flds = hooks.extras.get("asked_fields")
            job.round_fields = (
                [dict(f) for f in flds if isinstance(f, dict)] if isinstance(flds, list) else []
            )
            if job.round_asked:
                # 问了用户 = 这一轮在等回复，不交结果：之前 `check` 通过过也不算（否则执行器会把那份候选收成 ready，问题被当成总结）
                cand.checked = None
        return done or {"type": "done", "ok": False, "reason": "internal"}

    return run


def _is_question(text: str) -> bool:
    """结束语里有没有在问用户：只认问号（半角 / 全角），不猜语气。"""
    return "?" in text or "？" in text


def _reason_of(out: dict) -> str:
    err = str(out.get("error") or "").split(":", 1)[0]
    if err.startswith("agent_"):
        r = err[len("agent_") :]
        return r if r in AGENT_REASONS else "internal"
    if err == "timeout":
        return "timeout"
    if err in ("prepare_not_checked", "precommit_not_verified"):
        return "check_not_passed"
    if out.get("outcome") == "cancelled":
        return "cancelled"
    return "internal"


class PrepareSessions:
    """会话登记表（进程内一份，见模块底部 `SESSIONS`）。"""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._by_id: OrderedDict[str, PrepareJob] = OrderedDict()
        #: 默认起后台线程；测试里置 False = 同步跑（照 `fixsession.start(background=False)`，不靠 sleep / 轮询断言）
        self.background = True

    # ---- 查 -----------------------------------------------------------------
    def _find(self, sid: object, scope: str) -> PrepareJob:
        with self._lock:
            self._sweep_locked()
            if isinstance(sid, str) and _SID.fullmatch(sid):
                for job in self._by_id.values():
                    if _same(job.sid, sid) and job.scope == scope and not job.detached:
                        return job
        raise SessionError("prepare_not_found", 404)

    def _sweep_locked(self) -> None:
        """待采用超过保留时间（同候选）或候选目录没了的会话：摘掉；终态的只留最近 `KEEP_TERMINAL` 个。"""
        now = time.time()
        for sid, job in list(self._by_id.items()):
            if job.detached and job.state != STATE_RUNNING and not job.adopting:
                self._drop_locked(sid)
            elif job.state == STATE_READY and not job.adopting:
                gone = job.cand is None or dp.candidate_table(job.cand.sid) is None
                if gone or (job.ready_at is not None and now - job.ready_at > dp.RETAIN_S):
                    self._drop_locked(sid)
            elif job.state == STATE_ASKING:  # 等回复也只等这么久（同待采用的保留时间）
                if job.ready_at is not None and now - job.ready_at > dp.RETAIN_S:
                    self._drop_locked(sid)
        terminal = [sid for sid, j in self._by_id.items() if j.state in _TERMINAL]
        for sid in terminal[: max(0, len(terminal) - KEEP_TERMINAL)]:
            self._drop_locked(sid)

    def _drop_locked(self, sid: str) -> None:
        job = self._by_id.pop(sid, None)
        if job is None:
            return
        for cand in (job.cand, job.work):
            if cand is not None:
                dp.remove_dir(cand.dir)

    def get(self, sid: object, scope: str) -> dict:
        return self.public(self._find(sid, scope))

    def find_live(self, scope: str, data: object) -> dict | None:
        """**只读**：本项目里、这份数据文件（`data` 与会话记下的数据标签逐字比对，不拿它拼路径、不碰文件系统）仍在内存里的会话的 `public()`；
        `running` / `ready` / `adopted` 里最新建的一个，没有 = None（失败 / 取消的会话不算：没有可接回的东西）。只按项目隔离地查会话表；进程重启后会话表是空的。
        **不碰文件系统、不做清理**（不调 `_sweep_locked`）：所以可能回一个候选其实已在磁盘上失效（过期 / 目录没了）的 `ready` 会话——可接受，
        调用方随后的 `get` / `propose` / `script` 会各自核、各自报 `prepare_not_found` / `prepare_candidate_changed`；清理留在 `start` / `get` 等原有的生命周期路径。"""
        label = normalize_label(data) if isinstance(data, str) else None
        if label is None:
            return None
        live = (STATE_RUNNING, STATE_READY, STATE_ADOPTED, STATE_ASKING)
        with (
            self._lock
        ):  # 不调 `_sweep_locked`：它会读 / 清理**所有项目**的候选目录；这里只按内存状态查
            mine = [
                j
                for j in self._by_id.values()
                if j.scope == scope and j.source_rel == label and j.state in live and not j.detached
            ]
            return (
                self.public(max(enumerate(mine), key=lambda t: (t[1].created, t[0]))[1])
                if mine
                else None
            )

    # ---- 起 -----------------------------------------------------------------
    def start(
        self,
        *,
        scope: str,
        project_root: Path,
        data_rel: object,
        instruction: object = None,
        client_request_id: object = None,
        model=None,
        redactor: Redactor = NO_REDACTION,
        python: str | None = None,
        background: bool | None = None,
        locale: object = None,
    ) -> PrepareJob:
        """起一次会话。`model` 只给测试（注入假模型，跳过连接解析）。错误一律 `SessionError` / `dp.PrepareError`（稳定码）。"""
        if not prepare_enabled():
            raise SessionError("prepare_disabled", 404)
        text = _instruction(instruction)
        rid = _request_id(client_request_id)
        root = Path(project_root)
        if rid is not None:
            # 先去重、后解析数据（同 `/api/ai/data-figure/*` 的惯例）：同一请求号重发回既有会话
            with self._lock:
                for job in self._by_id.values():
                    if job.scope == scope and job.rid == rid:
                        return job
        if model is None and pick_connection() is None:
            raise SessionError("prepare_no_connection", 409)
        label = _source_label(root, data_rel)
        py = python or default_python(root)
        job = PrepareJob(
            sid=secrets.token_hex(6),
            scope=scope,
            project_root=root,
            source_rel=label,
            python=py,
            rid=rid,
            instructions=[text],
            language=prepare_tools.normalize_language(locale),
        )
        with self._lock:
            self._sweep_locked()
            if rid is not None:  # 项目遍历期间可能有同请求号的并发重发先插进来了：回既有会话
                for known in self._by_id.values():
                    if known.scope == scope and known.rid == rid:
                        return known
            live = [
                j
                for j in self._by_id.values()
                if j.state in (STATE_RUNNING, STATE_READY, STATE_ASKING)
            ]
            running = [j for j in live if j.state == STATE_RUNNING]
            if len(running) >= MAX_RUNNING or len(live) >= MAX_LIVE:
                raise SessionError("prepare_busy", 409)
            if any(j.scope == scope and j.source_rel == label and not j.detached for j in running):
                raise SessionError("prepare_busy", 409)  # 同一份数据已经有一次在整理
            job.live_t0 = time.monotonic()
            self._by_id[job.sid] = job
        try:
            job.work = dp.create_candidate(root, label, py)
        except BaseException:
            with self._lock:
                self._by_id.pop(job.sid, None)
            raise
        _log(job, _user_item(job.round, text))
        self._launch(job, text, first=True, model=model, redactor=redactor, background=background)
        return job

    def _launch(self, job, text, *, first, model, redactor, background) -> None:
        def work() -> None:
            self._work(job, text, first, model, redactor)

        if self.background if background is None else background:
            job.thread = threading.Thread(target=work, name=f"prepare-{job.sid}", daemon=True)
            job.thread.start()
        else:
            work()

    # ---- 接着说 ---------------------------------------------------------------
    def continue_(
        self,
        sid: object,
        scope: str,
        instruction: object,
        client_request_id: object = None,
        *,
        model=None,
        redactor: Redactor = NO_REDACTION,
        background: bool | None = None,
        locale: object = None,
    ) -> PrepareJob:
        if not prepare_enabled():
            raise SessionError("prepare_disabled", 404)
        text = _instruction(instruction)
        rid = _request_id(client_request_id)
        job = self._find(sid, scope)
        language = prepare_tools.normalize_language(locale)
        if (
            language is not None
        ):  # 接着说时界面语言换了：以新的为准；没带 / 认不出就沿用会话起头记下的
            job.language = language
        with self._lock:
            if rid is not None and rid in job.seen_rids:
                return job  # 同一请求号重发：不再起第二轮
            fresh = job.state in _RESTARTABLE and job.cand is None
            if not fresh and (job.state != STATE_READY or job.adopting or job.cand is None):
                raise SessionError("prepare_not_ready", 409)
            if model is None and pick_connection() is None:
                raise SessionError("prepare_no_connection", 409)
            if not fresh and dp.candidate_table(job.cand.sid) is None:
                raise SessionError("prepare_not_found", 404)
            if remaining(job)["exhausted"]:
                raise SessionError("prepare_budget_exhausted", 409)
            running = [j for j in self._by_id.values() if j.state == STATE_RUNNING]
            if len(running) >= MAX_RUNNING:
                raise SessionError("prepare_busy", 409)
            if fresh and any(
                j.scope == job.scope and j.source_rel == job.source_rel and not j.detached
                for j in running
            ):
                raise SessionError("prepare_busy", 409)  # 同一份数据已经有另一次在整理
            before = (job.state, job.reason, job.question)
            if rid is not None:
                job.seen_rids.add(rid)
            job.state, job.phase, job.round = STATE_RUNNING, None, job.round + 1
            job.reason, job.question = "", False
            job.cancel_requested, job.task_id = False, None
            job.live_turns = job.live_tokens = 0
            job.live_t0 = time.monotonic()
            job.instructions.append(text)
            if fresh:
                self._by_id.move_to_end(job.sid)
        if fresh:
            # 没有可用的结果（回复 AI 的提问 / 失败或取消后接着说）：同一个会话里从头做一份新候选，像第一轮那样登记数据
            try:
                job.work = dp.create_candidate(job.project_root, job.source_rel, job.python)
            except BaseException:
                with self._lock:
                    job.state, job.reason, job.question = before
                    job.round -= 1
                    job.live_t0 = None
                    job.instructions.pop()
                    if rid is not None:
                        job.seen_rids.discard(rid)
                raise
        _log(job, _user_item(job.round, text))
        self._launch(job, text, first=fresh, model=model, redactor=redactor, background=background)
        return job

    # ---- 一轮 -----------------------------------------------------------------
    def _work(self, job: PrepareJob, text: str, first: bool, model, redactor) -> None:
        reason = "internal"
        ok = False
        cand: dp.PrepareCandidate | None = job.work if first else None
        lease: hosted_ai.Lease | None = (
            None  # 内置 AI：这一轮的网关任务，下面 finally 里关（任何结局）
        )
        cli_conn: dict | None = None
        used: dict | None = None  # 这一轮实际用的连接
        try:
            if model is None:
                picked = pick_connection()
                if picked is not None and picked.get("kind") == "cli":
                    # 订阅登录：不建模型、不开网关任务；指定的连接起不来就是失败的结局，**绝不退到内置 AI 或自己的 Key**
                    cli_conn = picked
            if model is None and cli_conn is None:
                try:
                    built = make_model()
                    model, redactor = built[0], built[1]
                    lease = getattr(built, "lease", None)
                    used = getattr(built, "conn", None)
                except UseSubscription as sub:
                    cli_conn = sub.conn  # 刷新后才知道要走订阅：按刷新后的这条派发，不拿它去建模型
                except RunnerFailure as exc:
                    reason = exc.reason if exc.reason in AGENT_REASONS else "internal"
                    raise _Stop from None
            used = cli_conn or used
            if job.cancel_requested:
                reason = "cancelled"
                raise _Stop
            rem = remaining(job)
            if rem["exhausted"]:
                reason = "budget"
                raise _Stop
            if not first:
                cand = job.work = dp.continue_candidate(job.cand)
            assert cand is not None
            limits = replace(
                LIMITS,
                max_turns=rem["turns"],
                max_total_tokens=rem["tokens"],
                max_seconds=rem["seconds"],
            )
            limits = _capped(limits, lease.limits() if lease is not None else None)
            dp.ensure_registered()
            resume = None if job.round == 1 else _resume_of(job)
            agent_fn = (
                _cli_agent(job, cli_conn, limits)
                if cli_conn is not None
                else _agent(job, model, redactor, limits)
            )
            executor = _SessionExecutor(job, cand, agent_fn, text, resume=resume)
            env = dp.envelope_for(cand, TASK_INTENT, wall_s=min(rem["seconds"], 3600.0))
            out = ai_tasks.run_task(env, executor)
            ok = out.get("outcome") == "completed" and cand.ready
            reason = "" if ok else _reason_of(out)
        except _Stop:
            pass
        except Exception as exc:  # noqa: BLE001 - 不抛出线程；日志只记异常类型（路径可能在消息里）
            LOG.warning("data prepare round crashed (%s)", type(exc).__name__)
            reason = "internal"
        finally:
            if lease is not None:
                lease.close()  # 幂等、永不抛；成功 / 失败 / 取消 / 超时都关
        self._finish_round(job, first, cand, ok, reason, used)

    def _finish_round(
        self, job, first: bool, cand, ok: bool, reason: str, used: dict | None = None
    ) -> None:
        # 名字只进对话记录（轮询仍然只有闭集码与整数）；在锁外取：要读配置
        conn_label = failed_connection_label(used) if not ok and reason == "auth" else ""
        # 本轮的用量并进整个任务（成败都算：已经花掉的就是花掉了）
        done, usage = job.round_done, job.round_usage
        job.round_done, job.round_usage = {}, {}
        tokens = 0
        if isinstance(done.get("usage"), dict):
            tokens = int(done["usage"].get("input_tokens") or 0) + int(
                done["usage"].get("output_tokens") or 0
            )
        wall = max(0.0, time.monotonic() - (job.live_t0 or time.monotonic()))
        drop: list[dp.PrepareCandidate] = []
        with self._lock:
            u = job.used
            u["turns"] += int(done.get("turns") or job.live_turns or 0)
            u["tokens"] += tokens or job.live_tokens
            u["wall_s"] += wall
            for k in ("runs_used", "checks_run", "source_bytes", "run_chars"):
                u[k] = max(u[k], int(usage.get(k) or 0))
            job.live_turns = job.live_tokens = 0
            job.live_t0 = None
            job.phase = None
            job.task_id = None
            job.work = None
            asked_text, job.round_asked = job.round_asked, ""
            asked_options, job.round_options = job.round_options, []
            asked_fields, job.round_fields = job.round_fields, []
            if ok and job.cancel_requested:
                # 取消先到、提交后到（`ai_tasks.cancel` 的门已关）：用户要的是取消，这一轮的结果不留
                ok, reason = False, "cancelled"
            if ok and cand is not None:
                if job.cand is not None:
                    drop.append(job.cand)
                job.cand, job.state, job.reason = cand, STATE_READY, ""
                job.ready_at = time.time()
                job.answered, job.ok_round = len(job.instructions), job.round
                if job.round > 1:
                    job.last_round = {"ok": True, "reason": ""}
                self._mark_last_ai(job, "summary")
            else:
                if cand is not None:
                    drop.append(cand)
                # 这一轮没有交出通过检查的表，但 AI 经 `ask_user` 问了一句：不是失败，是在等用户回复。
                # 没调 `ask_user`、但结束语里带着问句 = 同样在等回复（`_agent_via`）；只陈述、没问什么就停下仍是没做成（`check_not_passed`）
                asking = reason == "check_not_passed" and bool(asked_text)
                if asking:
                    self._mark_last_ai(job, "question", asked_options, asked_fields)
                    job.question = True
                    reason = "asked"
                if first and asking:
                    job.state, job.reason = STATE_ASKING, ""
                    job.ready_at = time.time()
                elif first:
                    job.state = STATE_CANCELLED if reason == "cancelled" else STATE_FAILED
                    job.reason = reason or "internal"
                    self._by_id.move_to_end(
                        job.sid
                    )  # 终态的会话按「结束先后」排队：清扫先摘最早结束的
                else:
                    job.state = STATE_READY  # 上一轮的可用结果原样保留
                    job.last_round = {"ok": False, "reason": reason or "internal"}
                    if not asking:
                        # 这一轮没成：脚本并没有回答这句话，下一轮不把它列成「已回答的请求」，也不进「对话到这里」
                        if len(job.instructions) > 1:
                            job.instructions.pop()
                        self._forget_user(job)
                if first and reason == "cancelled":
                    # 用户自己取消的那一句：下一轮不再提——既不进「对话到这里」，也不留在请求列表里（否则之后成功的一轮会把它算成「脚本已回答」）
                    self._forget_user(job)
                    if job.instructions:
                        job.instructions.pop()
            self._sweep_locked()
        _log(
            job,
            {
                "kind": "end",
                "round": job.round,
                "ok": bool(ok),
                "reason": "" if ok else reason,
                **({"connection": conn_label} if conn_label else {}),
            },
        )
        for c in drop:
            dp.remove_dir(c.dir)
        if first and job.state in (STATE_FAILED, STATE_CANCELLED):
            self._note_feedback(job)
        LOG.info(
            "data prepare session %s round %d -> %s reason=%s turns=%d conn=%s",
            job.sid,
            job.round,
            job.state,
            job.reason or (job.last_round or {}).get("reason", ""),
            job.used["turns"],
            connection_kind(used) or "none",  # 只记种类（hosted / key / cli），不记名字
        )

    @staticmethod
    def _note_feedback(job: PrepareJob) -> None:
        """整理没成 / 被取消：记进「最近一次出图尝试」（ADR 0231 一期；只有闭集状态码、原因码与轮数，对话与脚本一概不记）。"""
        try:
            feedback_mod.note_prepare(
                str(Path(job.project_root).resolve()),
                job.sid,
                state="prepare_cancelled" if job.state == STATE_CANCELLED else "prepare_failed",
                reason=job.reason if job.reason in REASONS else "internal",
                rounds=job.round,
            )
        except Exception:  # noqa: BLE001 - 记不下不影响会话
            LOG.debug("data feedback prepare record failed", exc_info=True)
        # 匿名统计（ADR 0231 三期出处 B）：与上面那份内存记录互相独立——只受遥测同意管，不读 `ai.data_figure.feedback`
        try:
            settle_mod.prepare(
                str(Path(job.project_root).resolve()),
                job.sid,
                "prepare_cancelled" if job.state == STATE_CANCELLED else "prepare_failed",
                job.reason if job.reason in REASONS else "internal",
                job.round,
            )
        except Exception:  # noqa: BLE001 - 统计不影响会话
            LOG.debug("data figure result event failed", exc_info=True)

    @staticmethod
    def _last_ai(job: PrepareJob) -> dict | None:
        for item in reversed(job.transcript):
            if item["round"] != job.round:
                break
            if item["kind"] == "ai":
                return item
        return None

    def _mark_last_ai(
        self, job: PrepareJob, role: str, options: list | None = None, fields: list | None = None
    ) -> None:
        with job.lock:
            item = self._last_ai(job)
            if item is not None:
                item["role"] = role
                if options:
                    item["options"] = list(
                        options
                    )  # 选择题：界面画成可点的选项；点了 = 把那句话当回复发出去
                if fields:
                    # 一次问几件事：界面画成「先问清」表单（ADR 0245 第三期），点「确定」= 把选好的值拼成一句当回复发出去
                    item["fields"] = [dict(f) for f in fields]
                job.transcript_rev += 1

    @staticmethod
    def _forget_user(job: PrepareJob) -> None:
        with job.lock:
            for item in reversed(job.transcript):
                if item["round"] != job.round:
                    break
                if item["kind"] == "user":
                    item["dropped"] = True

    def state_of(self, sid: object, scope: str) -> str:
        """会话此刻的状态码（只读；不在 / 别的项目 / 已过期 = `SessionError`）。供反馈附件只在失败 / 取消态给对话记录用。"""
        job = self._find(sid, scope)
        with job.lock:
            return job.state

    def transcript(self, sid: object, scope: str) -> dict:
        """对话记录（**只读**，只在内存里）：`{rev, items}`。`items` 每条 `{kind, round, …}`：
        `user`（`text` 用户的话；`default` 真 = 没写、用的默认要求）/ `step`（`code` ∈ `STEP_CODES`、`n` 次、`ok`）/
        `ai`（`text` AI 的话，已过密钥过滤；`role` ∈ note | question | summary；选择题的 question 另带 `options`：2–4 个短语；一次问几件事另带 `fields`：`[{label, options, initial}]`，ADR 0245 第三期）/ `end`（`ok`、`reason` 闭集码，`asked` = 在等回复）。
        与 `public()` 分开：轮询、日志、任务历史、遥测都不带这些文字；这里只回给带会话鉴权、同一个项目的界面。"""
        job = self._find(sid, scope)
        with job.lock:
            return {
                "rev": job.transcript_rev,
                "items": [
                    {k: v for k, v in item.items() if k != "dropped"} for item in job.transcript
                ],
            }

    # ---- 取消 / 弃用 / 采用 ---------------------------------------------------
    def cancel(self, sid: object, scope: str) -> dict:
        """请求取消本轮。第一轮 = 整个会话 `cancelled`、候选清掉；「接着说」的那一轮 = 只放弃这一轮，会话回到 `ready` 并保留上一轮的结果。
        不在跑的会话原样返回（要丢结果用 `discard`）。取消经 `ai_tasks.cancel`：循环在两轮模型请求之间停，在跑的试跑由 `trial.run_python(cancel=…)` 以超时同一条路径杀掉（`status: cancelled`，不当脚本失败喂回模型）。"""
        job = self._find(sid, scope)
        self._request_cancel(job)
        return self.public(job)

    @staticmethod
    def _request_cancel(job: PrepareJob) -> bool:
        """对一个会话发出取消请求（`cancel` 与 `cancel_scope` 共用）：不在跑 = 什么都不做、回 False。"""
        with job.lock:
            if job.state != STATE_RUNNING:
                return False
            job.cancel_requested = True
            task_id = job.task_id
        if task_id:
            ai_tasks.cancel(task_id)
        return True

    def cancel_scope(self, scope: str | None) -> int:
        """请求取消这个项目里**所有**在跑的会话；`scope=None` = 所有项目（子开关是应用级的：关掉后各项目的端点都回
        `prepare_disabled`，别的项目里在跑的整理同样没人能读、能停，所以关开关时一并取消）。回发出了几个取消请求。与 `cancel` 同一条路径（循环在两轮模型请求之间停、
        在跑的试跑被杀、候选目录删掉），只是不要会话号。不动已采用的结果与用户项目里的文件；不在跑的会话不碰。"""
        with self._lock:
            jobs = [j for j in self._by_id.values() if scope is None or j.scope == scope]
        return sum(1 for j in jobs if self._request_cancel(j))

    def detach_linked(self, scope: str) -> None:
        """这个项目的关联文件夹换了 / 断开了：源文件在 `@data/` 下的会话全部作废——同一个名字现在指向另一份数据，
        不能再被 `find_live` 接回、接着说或采用。在跑的请求取消，收场后由 `_sweep_locked` 清掉；已落进项目的文件不动。"""
        with self._lock:
            jobs = [
                j
                for j in self._by_id.values()
                if j.scope == scope and datalink.is_mounted(j.source_rel)
            ]
            for job in jobs:
                job.detached = True
        for job in jobs:
            self._request_cancel(job)
        with self._lock:
            self._sweep_locked()

    def discard(self, sid: object, scope: str) -> dict:
        job = self._find(sid, scope)
        with self._lock:
            if job.state == STATE_RUNNING or job.adopting:
                raise SessionError("prepare_busy", 409)
            self._drop_locked(job.sid)
        return {"discarded": True}

    def begin_use(self, sid: object, scope: str, project_root: Path) -> tuple[PrepareJob, str]:
        """拿到「采用」门（`adopting`）：只有 `ready` 且没有别的采用在进行才给；回 `(job, 候选 sid)`。必须成对调 `end_use`。
        与出图合并的采用（`ai_data_prepare_figure`）和单独采用共用这一道门：重复点击 / 并发提交只有一个能进。"""
        if not prepare_enabled():
            raise SessionError("prepare_disabled", 404)
        job = self._find(sid, scope)
        with self._lock:
            if job.state != STATE_READY or job.adopting or job.cand is None:
                raise SessionError("prepare_not_ready", 409)
            if Path(project_root).resolve() != job.project_root.resolve():
                raise SessionError("prepare_not_found", 404)
            job.adopting = True
            return job, job.cand.sid

    def end_use(self, job: PrepareJob, adopted: bool, record: dict | None = None) -> None:
        """放下 `begin_use` 的门。`adopted` 真 = 文件已落盘：会话进终态 `adopted`、候选目录收掉；假 = 原样回到 `ready`（可重试）。"""
        with self._lock:
            cand = job.cand
            if adopted:
                if record is not None and cand is not None:
                    job.adopted_table = {**record, "roles": dp.candidate_roles(cand.sid)}
                job.adopting, job.cand, job.state = False, None, STATE_ADOPTED
                if job.sid in self._by_id:
                    self._by_id.move_to_end(job.sid)
            else:
                job.adopting = False
        if adopted and cand is not None:
            dp.remove_dir(cand.dir)

    def adopt(self, sid: object, scope: str, project_root: Path) -> dict:
        """采用 = 调 `ai_data_prepare.adopt`（只新建、已存在就失败、写进 `<数据文件夹>/tavotto_figures/`）；与出图提交合并的版本见 `ai_data_prepare_figure`。
        同一会话只采用一次（`adopting` 门 + 终态 `adopted`）：重复点击不会再得到 `_2` 号的副本。"""
        job, cand_sid = self.begin_use(sid, scope, project_root)
        info: dict = {}
        roles = dp.candidate_roles(cand_sid)  # 采用会收掉候选目录：模型建议的画法要在这之前读
        # 期望值取自会话内存里核过的事实，不是磁盘上的 meta.json（issue #2452）
        expected = dp.expected_of(job.cand.checked if job.cand is not None else None)
        try:
            if expected is None:
                raise SessionError("prepare_not_ready", 409)
            out = dp.adopt(cand_sid, job.project_root, info=info, expected=expected)
        except BaseException:
            self.end_use(job, False)
            raise
        with self._lock:
            if job.cand is not None:
                job.adopted_table = {
                    "table": out["table"],
                    "sha256": info["table_sha256"],
                    "size": info["table_size"],
                    "script": out["script"],
                    "source_rel": info["meta"]["source"]["label"],
                    "roles": roles,
                    "meta": info["meta"],
                }
            job.adopting, job.cand, job.state = False, None, STATE_ADOPTED
            if job.sid in self._by_id:
                self._by_id.move_to_end(job.sid)
        return {**self.public(job), **out}

    # ---- 给后面接线的只读入口（仅 `ready`；续跑期间 / 采用中不对外）-----------------
    def table_path(self, sid: object, scope: str) -> Path | None:
        job = self._find(sid, scope)
        if job.state != STATE_READY or job.adopting or job.cand is None:
            return None
        return dp.candidate_table(job.cand.sid)

    def ready_info(self, sid: object, scope: str) -> tuple[str, Path] | None:
        """`ready` 且没人在采用时的 `(候选 sid, 项目根)`；别的状态 None；不在 / 别的项目抛 `prepare_not_found`。"""
        job = self._find(sid, scope)
        if job.state != STATE_READY or job.adopting or job.cand is None:
            return None
        return job.cand.sid, job.project_root

    def ready_expected(self, sid: object, scope: str) -> tuple[str, Path, dict] | None:
        """同 `ready_info`，另带会话内存里已核的事实（`dp.expected_of(cand.checked)`）：出备选 / 采用拿它当期望值，不信磁盘上的 `meta.json`（issue #2452）。"""
        job = self._find(sid, scope)
        if job.state != STATE_READY or job.adopting or job.cand is None:
            return None
        expected = dp.expected_of(job.cand.checked)
        if expected is None:
            return None
        return job.cand.sid, job.project_root, expected

    def ready_script(self, sid: object, scope: str) -> tuple[str, Path, str] | None:
        """`ready` 且没人在采用时的 `(候选 sid, 项目根, 会话内存里已核的 script_sha256)`（取自 `cand.checked`，不是磁盘上的 `meta.json`）；别的状态 None；不在 / 别的项目抛 `prepare_not_found`。"""
        job = self._find(sid, scope)
        if job.state != STATE_READY or job.adopting or job.cand is None:
            return None
        sha = (job.cand.checked or {}).get("script_sha256")
        return (job.cand.sid, job.project_root, sha) if isinstance(sha, str) else None

    def adopted_record(self, sid: object, scope: str) -> dict | None:
        """已采用的会话记下的「落在项目里的表」（副本）；没采用 / 没记（进程里没有）= None；不在 / 别的项目抛 `prepare_not_found`。"""
        job = self._find(sid, scope)
        if job.state != STATE_ADOPTED or job.adopted_table is None:
            return None
        return dict(job.adopted_table)

    def roles(self, sid: object, scope: str) -> dict:
        job = self._find(sid, scope)
        if job.state != STATE_READY or job.adopting or job.cand is None:
            return {}
        return dp.candidate_roles(job.cand.sid)

    def rounds(self, sid: object, scope: str) -> int:
        """这个整理会话已用的轮数（`job.round`，每起一轮加一、没起成的退回）：给「最近一次出图尝试」记录用，只有整数，不带任何内容。"""
        return max(0, int(self._find(sid, scope).round))

    # ---- 对外形状 -------------------------------------------------------------
    def public(self, job: PrepareJob) -> dict:
        rem = remaining(job)
        running = job.state == STATE_RUNNING
        facts = job.cand.checked if job.cand is not None else None
        out: dict = {
            "sid": job.sid,
            "state": job.state,
            "round": job.round,
            "phase": ("cancelling" if job.cancel_requested else job.phase) if running else None,
            "reason": job.reason,
            "last_round": dict(job.last_round) if job.last_round else None,
            "has_result": job.cand is not None,
            "question": bool(job.question) and not running,
            "transcript_rev": job.transcript_rev,
            "budget": {
                "turns": [rem["turns_used"], LIMITS.max_turns],
                "tokens": [rem["tokens_used"], LIMITS.max_total_tokens],
                "seconds": [int(rem["seconds_used"]), int(dp.WALL_S)],
                "checks": [job.used["checks_run"], prepare_tools.MAX_CHECKS],
            },
        }
        if job.state == STATE_READY and facts is not None:
            report = facts["report"]
            out["result"] = {
                "rows_in": int(report["rows_in"]),
                "rows_out": int(report["rows_out"]),
                "dropped_rows": sum(int(d["count"]) for d in report["dropped"]),
                "columns": len(facts["columns"]),
                "numeric_columns": int(facts["numeric_columns"]),
                "accounting": facts["accounting"],
                "determinism": facts["determinism"],
            }
        return out

    # ---- 收尾 -----------------------------------------------------------------
    def cancel_all(self) -> None:
        with self._lock:
            jobs = list(self._by_id.values())
        for job in jobs:
            if job.state == STATE_RUNNING:
                with job.lock:
                    job.cancel_requested = True
                    task_id = job.task_id
                if task_id:
                    ai_tasks.cancel(task_id)

    def reset_for_tests(self) -> None:
        self.cancel_all()
        for job in list(self._by_id.values()):
            if job.thread is not None:
                job.thread.join(timeout=10)
        with self._lock:
            for sid in list(self._by_id):
                self._drop_locked(sid)


class _Stop(Exception):
    """一轮在起跑前就收场（原因码已放进 `reason`）。"""


def remaining(job: PrepareJob) -> dict:
    """整个任务还剩多少（已结束的各轮 + 本轮进行中的）。`exhausted` = 再跑一轮连一次 check 都做不完。"""
    u = job.used
    turns_used = u["turns"] + job.live_turns
    tokens_used = u["tokens"] + job.live_tokens
    wall_live = (time.monotonic() - job.live_t0) if job.live_t0 is not None else 0.0
    seconds_used = u["wall_s"] + wall_live
    turns = LIMITS.max_turns - turns_used
    tokens = LIMITS.max_total_tokens - tokens_used
    seconds = dp.WALL_S - seconds_used
    return {
        "turns": turns,
        "tokens": tokens,
        "seconds": seconds,
        "turns_used": turns_used,
        "tokens_used": tokens_used,
        "seconds_used": seconds_used,
        "exhausted": (
            turns < MIN_ROUND_TURNS
            or tokens < MIN_ROUND_TOKENS
            or seconds < MIN_ROUND_SECONDS
            or u["checks_run"] >= prepare_tools.MAX_CHECKS
        ),
    }


def _user_item(round_no: int, text: str) -> dict:
    default = text == DEFAULT_INSTRUCTION
    return {"kind": "user", "round": round_no, "text": "" if default else text, "default": default}


def _dialogue_of(job: PrepareJob) -> list[dict]:
    """当前可用脚本之后、这一轮之前，双方说过的话（用户的请求与 AI 的提问）：给下一轮的首条消息。都已经发给过 / 来自同一个 AI。"""
    out: list[dict] = []
    with job.lock:
        for item in job.transcript:
            if item["round"] <= job.ok_round or item["round"] >= job.round or item.get("dropped"):
                continue
            if item["kind"] == "user":
                out.append({"who": "user", "text": item["text"] or DEFAULT_INSTRUCTION})
            elif item["kind"] == "ai" and item.get("role") == "question":
                said = {"who": "you", "text": item["text"]}
                if item.get("options"):
                    said["options"] = list(item["options"])
                if item.get("fields"):
                    said["fields"] = [dict(f) for f in item["fields"]]
                out.append(said)
    return out[-prepare_tools.DIALOGUE_KEEP :]


def _resume_of(job: PrepareJob) -> dict:
    """第二轮及以后带给工具集的东西。手里有通过检查的脚本 = 点名那一份字节；没有（上一轮是 AI 反问 / 没做成）= `script_sha256: None`，从头写。
    四个累计量两种情况都**不归零**（数据原文累计上限就是外发范围）。"""
    u = job.used
    has = job.cand is not None and job.cand.checked is not None
    earlier = [t[:INSTRUCTION_MAX_CHARS] for t in job.instructions[: job.answered]][-EARLIER_KEEP:]
    return {
        "script_sha256": job.cand.checked["script_sha256"] if has else None,
        "runs_used": u["runs_used"],
        "checks_run": u["checks_run"],
        "source_bytes": u["source_bytes"],
        "run_chars": u["run_chars"],
        "earlier": earlier if has else [],
        "dialogue": _dialogue_of(job),
    }


# --------------------------------------------------------------------------- 输入校验
def _instruction(value: object) -> str:
    if value is None:
        return DEFAULT_INSTRUCTION
    if not isinstance(value, str) or "\x00" in value or len(value) > INSTRUCTION_MAX_CHARS:
        raise SessionError("prepare_input_invalid", 400)
    return value.strip() or DEFAULT_INSTRUCTION


def _request_id(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not _RID.fullmatch(value):
        raise SessionError("prepare_input_invalid", 400)
    return value


def _source_label(root: Path, data_rel: object) -> str:
    """数据文件的项目相对路径：**只认发现遍历实际列出的项**（隐藏项 / 剪枝目录 / 链接 / 非普通文件 / `~$` 临时文件都落不进来），路径取自遍历结果、
    不拿请求里的字符串拼；后缀不限（`SOURCE_SUFFIXES`）。凭据形状的文件名 / 链接指向凭据的拒绝在 `dp.create_candidate`（`ReadScope`）。"""
    label = normalize_label(data_rel) if isinstance(data_rel, str) else None
    if not label:
        raise dp.PrepareError("prepare_source_invalid", 400)
    # 关联的外部数据文件夹（`@data/…`）：在它自己的根下遍历（同一套隐藏项 / 剪枝 / 链接 / 非普通文件规则），标签带回虚拟前缀
    walked = datalink.split(root, label)
    if walked is None:
        raise dp.PrepareError("prepare_source_invalid", 400)
    base, inner = walked
    prefix = f"{datalink.MOUNT}/" if datalink.is_mounted(label) else ""
    found, _truncated = discover.walk_files(
        base, SOURCE_SUFFIXES, scan_max=ai_data_figure.PROFILE_SCAN_MAX
    )
    rel = next(
        (f[0] for f in found if f[0] == inner and not Path(f[0]).name.startswith("~$")), None
    )
    if rel is None:
        raise dp.PrepareError("prepare_source_invalid", 400)
    return prefix + rel


SESSIONS = PrepareSessions()
