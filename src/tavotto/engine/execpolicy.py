"""执行策略与统一重试闸门（V2 PR1，ADR 0127）。

一个用户发起的「运行」可以有多次真实执行尝试（今天只有一种合法的第二次：safe 被自己的守卫拦下后，同一会话里
改用桌面拥有的 native 再跑一次）。本模块是这件事的**唯一裁决处**，纯逻辑、纯标准库，不起进程、不读脚本：

* `ExecutionPolicy`：用户对「执行语义能不能自动改」的显式偏好，项目设置键 `execution_policy`（写法同 `workdir`）。
  缺省 `compatible`（允许按执行证据回退）；`safe_only` = 用户明确只要 safe，任何证据都只显示、不回退。
  运维开关 `TAVOTTO_EXECUTION_FALLBACK=0`（环境变量优先，其次全局设置 `worker.execution_fallback`，写法同
  `TAVOTTO_ENV_ADOPTION`）整个关掉回退。
* 根因（cause）不另造枚举：它就是已有的稳定错误码；`cause_of()` 只把码归到少数几类，`blocked` 是**唯一**允许回退的一类
  （safe 的守卫自己拦下了关键文件操作，换成保留文件语义的执行才有意义；缺包 / 参数 / 路径 / 脚本自己的异常换执行语义不会变好）。
* `AttemptRecord` / `AttemptLedger`：一次运行（run）里每次真实尝试的公开事实——解释器身份摘要、执行语义、启动上下文摘要、
  原因码、与上一次相比变了什么（闭集）。**不含** argv 原文、env 值、路径、脚本内容。
* `RetryGuard`：没有新根因就不许同一份执行身份再来一次；safe→native 单向、一次运行至多一次；取消 / 过期计划不触发额外执行。

CLI（`tavotto run`）与 MCP 路径不 import 本模块（看护：`tests/test_execution_policy.py`）。
"""

from __future__ import annotations

import dataclasses
import hashlib
import os
import threading
import time
from collections.abc import Iterable
from pathlib import Path

from . import config, pool

SETTINGS_KEY = "execution_policy"
#: 浏览器模式「允许并运行」记住的授权（ADR 0127 修订 2026-12-18）：`{项目相对脚本路径: {"revision", "schema", "granted_at"}}`。
#: 与 `execution_policy` 分开存（`set_mode` 整段覆盖前者、`fixtools/snapshots` 整段还原前者，混在一起会让撤销被还原复活）；
#: 撤销入口与 `safe_only` 同——`set_mode` / `forget` 都清它。
GRANTS_KEY = "native_script_grants"
#: 记录形状 / 含义变了就升：旧记录自然失效（不迁移）。
GRANT_SCHEMA = 1

MODE_COMPATIBLE = "compatible"
MODE_SAFE_ONLY = "safe_only"
MODES = (MODE_COMPATIBLE, MODE_SAFE_ONLY)
DEFAULT_MODE = MODE_COMPATIBLE

#: 运维开关：`0` / `false` / `off` / `no` = 整个关掉执行回退（环境变量优先，其次全局设置 `worker.execution_fallback`）。
FALLBACK_ENV = "TAVOTTO_EXECUTION_FALLBACK"
_OFF = frozenset({"0", "false", "off", "no"})

ERROR_MODE_INVALID = "execution_policy_invalid"
ERROR_CODES = (ERROR_MODE_INVALID,)

# ---------------------------------------------------------------- 执行语义（与 execspec.PROFILE_* 同值，纯逻辑不 import 它）
PROFILE_SAFE = "safe"
PROFILE_NATIVE = "native"

# ---------------------------------------------------------------- 根因分类（归类已有错误码，不造新码）
CAUSE_BLOCKED = "blocked"  # safe 的守卫拦下关键文件操作：唯一允许回退的一类
CAUSE_CANCELLED = "cancelled"
CAUSE_STALE = "stale"
CAUSE_OTHER = "other"
CAUSES = (CAUSE_BLOCKED, CAUSE_CANCELLED, CAUSE_STALE, CAUSE_OTHER)

#: 属于 `blocked` 的稳定码。目前只有 worker 的 `safe_file_operation_blocked`（savefig 衍生的 FileNotFoundError 也用同一个码）。
BLOCKED_CODES = frozenset({pool.FILE_OPERATION_BLOCKED_CODE})
_CANCEL_CODE = "cancelled"
_STALE_CODE = "preparation_plan_stale"

# ---------------------------------------------------------------- 不回退 / 不重试的理由（闭集；诊断与测试都读它）
REASON_OK = ""
REASON_PROJECT_REOPENED = (
    "project_reopened"  # 运行开始之后项目关闭又重开过（代次变了）：关闭前的运行不起新进程
)
REASON_SUPERSEDED = (
    "superseded"  # 已有更新的同脚本重跑取代了这次运行：回退会结束新一次的 native，不接
)
REASON_NOT_DESKTOP = (
    "not_desktop_initiated"  # 不是桌面用户主动发起的运行（浏览器 / API 客户端 / 无认证）
)
REASON_DISABLED = "fallback_disabled"  # 运维开关关了
REASON_SAFE_ONLY = "policy_safe_only"  # 用户明确只要 safe
REASON_NOT_BLOCKED = "not_blocked"  # 原因不是 safe 自己的限制：换语义不会变好
REASON_CANCELLED = "cancelled"  # 取消发生在回退之前
REASON_STALE = "plan_stale"  # 检查那一刻的世界变了（源码 / 解释器 / 授权）
REASON_ALREADY_FELL_BACK = "already_fell_back"  # 一次运行至多一次
REASON_NATIVE_TO_SAFE = "native_to_safe"  # 单向：native 之后不回 safe
REASON_NO_NEW_ROOT_CAUSE = "no_new_root_cause"  # 同一份执行身份、同一个根因：不重复
REASON_NOT_RUNNABLE = "not_runnable"  # native 计划本身还有要用户答的事 / 不是脚本目标
REASON_INTERPRETER_CHANGED = "interpreter_changed"  # native 计划解出的解释器不是 safe 当时那一个
REASON_PLAN_UNAVAILABLE = "plan_unavailable"  # native 计划算不出来
REASON_LAUNCH_FAILED = "launch_failed"  # 交给执行线程时失败
REASON_ATTEMPT_CAP = "attempt_cap"  # 这次运行的真实执行次数已到上限（换入口 + native 回退合计）
REASONS = (
    REASON_PROJECT_REOPENED,
    REASON_SUPERSEDED,
    REASON_NOT_DESKTOP,
    REASON_DISABLED,
    REASON_SAFE_ONLY,
    REASON_NOT_BLOCKED,
    REASON_CANCELLED,
    REASON_STALE,
    REASON_ALREADY_FELL_BACK,
    REASON_NATIVE_TO_SAFE,
    REASON_NO_NEW_ROOT_CAUSE,
    REASON_NOT_RUNNABLE,
    REASON_INTERPRETER_CHANGED,
    REASON_PLAN_UNAVAILABLE,
    REASON_LAUNCH_FAILED,
    REASON_ATTEMPT_CAP,
)

# ---------------------------------------------------------------- 「与上次相比变了什么」（执行三维，闭集）
CHANGED_PROFILE = "profile"
CHANGED_INTERPRETER = "interpreter"
CHANGED_LAUNCH = "launch_context"
CHANGED_DIMENSIONS = (CHANGED_PROFILE, CHANGED_INTERPRETER, CHANGED_LAUNCH)

# 尝试的结局（闭集）
OUTCOME_PENDING = "pending"
OUTCOME_SUCCEEDED = "succeeded"
OUTCOME_FAILED = "failed"
OUTCOME_BLOCKED = "blocked"
OUTCOME_CANCELLED = "cancelled"
OUTCOMES = (OUTCOME_PENDING, OUTCOME_SUCCEEDED, OUTCOME_FAILED, OUTCOME_BLOCKED, OUTCOME_CANCELLED)

#: 一次用户发起的运行里真实执行尝试的总上限（ADR 0127 修订 2026-10-30）：首次 safe + 至多一次 safe 换入口 +
#: 至多一次 native 回退 = 3。脚本最多被执行 3 次，沿用 D1「外部副作用会重复」的说明。
MAX_ATTEMPTS_PER_RUN = 3

#: 账本容量（所有 run 合计）。
MAX_RECORDS = 16

#: 账本里非执行尝试的条目种类：换 Python 版本（`engine/pyversionfix.py`，ADR 0114 修订 2026-10-23）。
#: 它不是一次「执行」——不占回退预算、不参与 `current()` / `count()`——只是同一次运行里发生过的一件事，
#: 报告里要看得见「换成了 Python 3.12」。执行尝试的条目没有 `kind` 键（老形状不变）。
KIND_PYTHON_CHANGED = "python_changed"


# ---------------------------------------------------------------- 策略
def fallback_enabled() -> bool:
    """运维开关此刻是不是允许回退：`TAVOTTO_EXECUTION_FALLBACK` 优先，其次全局设置，都没写 = 允许。"""
    raw = os.environ.get(FALLBACK_ENV, "").strip().lower()
    if raw:
        return raw not in _OFF
    stored = str((config.load().get("worker") or {}).get("execution_fallback") or "")
    return stored.strip().lower() not in _OFF


def _stored(root: str | Path) -> dict | None:
    stored = (config.project_settings(str(Path(root))) or {}).get(SETTINGS_KEY)
    return stored if isinstance(stored, dict) else None


def mode_for(root: str | Path) -> str:
    """这个项目的执行策略。没写过、写坏了（不是合法取值）都按默认 `compatible`。"""
    stored = _stored(root)
    mode = stored.get("mode") if stored else None
    return mode if mode in MODES else DEFAULT_MODE


def decided(root: str | Path) -> bool:
    stored = _stored(root)
    return bool(stored) and stored.get("mode") in MODES


def set_mode(root: str | Path, mode: str) -> dict:
    """记住这个项目的执行策略（项目级，不写全局）。**同时清掉记住的「允许并运行」**：
    用户换了运行方式 = 重新表态，切到 `safe_only` 再切回 `compatible` 不会让旧授权悄悄复活。"""
    if mode not in MODES:
        raise ValueError(f"execution policy 非法: {mode!r}（可选 {MODES}）")
    config.set_project_settings(str(Path(root)), {SETTINGS_KEY: {"mode": mode}, GRANTS_KEY: None})
    return state(root)


def forget(root: str | Path) -> None:
    config.set_project_settings(str(Path(root)), {SETTINGS_KEY: None, GRANTS_KEY: None})


# ---------------------------------------------------------------- 记住的「允许并运行」（浏览器模式，项目 × 脚本）
def _grants(root: str | Path) -> dict:
    raw = (config.project_settings(str(Path(root))) or {}).get(GRANTS_KEY)
    return raw if isinstance(raw, dict) else {}


def grant_held(root: str | Path, script: str | None, revision: str | None) -> bool:
    """这个项目里这个脚本、**这一份字节**（`script_revision`，含启动脚本字节）之前被用户在页面上点过「允许并运行」吗。
    每次判定都重读设置（不缓存）：规划期间的撤销也挡得住。脚本换了名 / 字节变了 / schema 变了都是没有。"""
    if not script or not revision:
        return False
    entry = _grants(root).get(script)
    return (
        isinstance(entry, dict)
        and entry.get("schema") == GRANT_SCHEMA
        and entry.get("revision") == revision
    )


def remember_grant(root: str | Path, script: str | None, revision: str | None) -> bool:
    """记下用户的一次页面确认：只由 `prepsession._claim_confirm_native`（核过页面 cookie + 一次性 token、native 尝试已接上）调。
    写不进去不影响这次运行；回是否写成。"""
    if not script or not revision:
        return False

    def patch(settings: dict) -> dict:
        raw = settings.get(GRANTS_KEY)
        grants = dict(raw) if isinstance(raw, dict) else {}
        grants[script] = {"schema": GRANT_SCHEMA, "revision": revision, "granted_at": time.time()}
        return {GRANTS_KEY: grants}

    try:
        # 读-改-写在 config 的同一把锁里：与 `set_mode` / `forget` / 撤销交错时，被清掉的记录不会被写回
        config.update_project_settings(str(Path(root)), patch)
    except OSError:
        return False
    return True


def forget_grants(root: str | Path, script: str | None = None) -> int:
    """撤销记住的授权：给了脚本撤一条，没给全撤。返回撤了几条。读-改-写在 config 的同一把锁里。"""
    removed = 0

    def patch(settings: dict) -> dict:
        nonlocal removed
        raw = settings.get(GRANTS_KEY)
        grants = dict(raw) if isinstance(raw, dict) else {}
        if script:
            removed = 1 if grants.pop(script, None) is not None else 0
        else:
            removed, grants = len(grants), {}
        return {GRANTS_KEY: grants or None}

    config.update_project_settings(str(Path(root)), patch)
    return removed


def grants_listing(root: str | Path) -> list[dict]:
    """记住了哪些脚本（只含脚本路径与时间，不含字节摘要）。"""
    return [
        {"script": k, "granted_at": v.get("granted_at")}
        for k, v in sorted(_grants(root).items())
        if isinstance(v, dict)
    ]


def state(root: str | Path) -> dict:
    return {
        "mode": mode_for(root),
        "decided": decided(root),
        "default": DEFAULT_MODE,
        "modes": list(MODES),
        "fallback_enabled": fallback_enabled(),
    }


# ---------------------------------------------------------------- 根因
def cause_of(code: str | None) -> str:
    """稳定错误码 → 根因类别。只认已有的码，其余一律 `other`（不回退）。"""
    code = str(code or "")
    if code in BLOCKED_CODES:
        return CAUSE_BLOCKED
    if code == _CANCEL_CODE:
        return CAUSE_CANCELLED
    if code == _STALE_CODE:
        return CAUSE_STALE
    return CAUSE_OTHER


def may_fall_back(cause_or_code: str | None) -> bool:
    """这个原因允许换执行语义再试吗：只有 `blocked`（safe 自己的限制）为真。接受类别或稳定码。"""
    value = str(cause_or_code or "")
    return (value if value in CAUSES else cause_of(value)) == CAUSE_BLOCKED


# ---------------------------------------------------------------- 身份摘要（不含路径 / argv / env 值）
def digest(*parts: object) -> str:
    """若干私有事实的短摘要（12 位十六进制）：用于比较「是不是同一份」，不可还原。"""
    h = hashlib.sha256()
    for part in parts:
        h.update(repr(part).encode("utf-8", "replace"))
        h.update(b"\0")
    return h.hexdigest()[:12]


@dataclasses.dataclass(frozen=True)
class SpecKey:
    """一次尝试的执行身份（三维，D3）：执行语义 · 解释器摘要 · 启动上下文摘要。"""

    profile: str
    interpreter: str
    launch: str

    def public(self) -> dict:
        return {"profile": self.profile, "interpreter": self.interpreter, "launch": self.launch}


def changed_between(prev: SpecKey | None, nxt: SpecKey) -> tuple[str, ...]:
    """相对上一次，三维里哪几维变了（闭集，按固定顺序）。没有上一次 = 空。"""
    if prev is None:
        return ()
    out = []
    if prev.profile != nxt.profile:
        out.append(CHANGED_PROFILE)
    if prev.interpreter != nxt.interpreter:
        out.append(CHANGED_INTERPRETER)
    if prev.launch != nxt.launch:
        out.append(CHANGED_LAUNCH)
    return tuple(out)


# ---------------------------------------------------------------- 账本
@dataclasses.dataclass
class AttemptRecord:
    run: int
    seq: int  # 在本次 run 里的序号，从 1 起
    attempt_id: str
    spec: SpecKey
    #: 触发这次尝试的原因（上一次尝试的稳定错误码）；第一次尝试为空
    cause: str = ""
    #: 与上一次相比变了什么；第一次为空
    changed: tuple[str, ...] = ()
    outcome: str = OUTCOME_PENDING
    #: 本次尝试自己的收场码（失败 / 拦截时的稳定错误码）
    code: str = ""
    #: 本次本可回退（原因是 blocked）却没有回退的理由（`REASONS` 里的闭集码）；空 = 不适用 / 已回退
    declined: str = ""
    #: 账本内的先后序（与换版本条目共用一条时间线；不对外）
    tick: int = 0

    def public(self) -> dict:
        return {
            "run": self.run,
            "seq": self.seq,
            "attempt_id": self.attempt_id,
            **self.spec.public(),
            "cause": self.cause,
            "changed": list(self.changed),
            "outcome": self.outcome,
            "code": self.code,
            "declined": self.declined,
        }


class AttemptLedger:
    """一个会话里所有真实执行尝试的有界账本；按 run（一次用户发起的运行动作）分组，线程安全。"""

    def __init__(self, max_records: int = MAX_RECORDS) -> None:
        self._lock = threading.Lock()
        self._max = max_records
        self._records: list[AttemptRecord] = []
        self._run = 0
        self._tick = 0
        #: 非执行条目（换 Python 版本）：有界，与 `_records` 按 tick 合并成一条时间线
        self._changes: list[dict] = []

    def begin_run(self) -> int:
        """一次新的用户发起的运行：预算与「已经回退过」都从头算。"""
        with self._lock:
            self._run += 1
            return self._run

    @property
    def run(self) -> int:
        with self._lock:
            return self._run

    def record(self, attempt_id: str, spec: SpecKey, *, cause: str = "") -> AttemptRecord:
        with self._lock:
            mine = [r for r in self._records if r.run == self._run]
            prev = mine[-1] if mine else None
            rec = AttemptRecord(
                run=self._run,
                seq=len(mine) + 1,
                attempt_id=attempt_id,
                spec=spec,
                cause=cause if prev is not None else "",
                changed=changed_between(prev.spec if prev else None, spec),
                tick=self._next_tick(),
            )
            self._records.append(rec)
            del self._records[: -self._max]
            return dataclasses.replace(rec)

    def _next_tick(self) -> int:
        self._tick += 1
        return self._tick

    def note_python_change(
        self,
        *,
        from_version: str,
        to_version: str,
        base: str,
        download_bytes: int,
        outcome: str,
        code: str = "",
    ) -> None:
        """记一条「自动换 Python 版本」（只有主.次版本号、基础来源类别、下载字节、结局与稳定码；没有路径）。
        同一次运行（run）至多一条在进行；`outcome` 在 `OUTCOMES` 里（pending → succeeded / failed / cancelled）。"""
        if outcome not in OUTCOMES:
            raise ValueError(f"尝试结局不在闭集里: {outcome!r}")
        with self._lock:
            # 同一 run 里已有一条 pending 的就原地改写（进行中 → 终局），不堆条目
            for entry in reversed(self._changes):
                if entry["run"] == self._run and entry["outcome"] == OUTCOME_PENDING:
                    entry.update(outcome=outcome, code=str(code or ""))
                    return
            self._changes.append(
                {
                    "kind": KIND_PYTHON_CHANGED,
                    "run": self._run,
                    "from": str(from_version or ""),
                    "to": str(to_version or ""),
                    "base": str(base or ""),
                    "download_bytes": int(download_bytes or 0),
                    "outcome": outcome,
                    "code": str(code or ""),
                    "tick": self._next_tick(),
                }
            )
            del self._changes[: -self._max]

    def python_changes(self) -> list[dict]:
        """这次 run 里的换版本条目（公开形态）。"""
        with self._lock:
            return [
                {k: v for k, v in e.items() if k != "tick"}
                for e in self._changes
                if e["run"] == self._run
            ]

    def close(self, attempt_id: str, outcome: str, code: str = "") -> None:
        if outcome not in OUTCOMES:
            raise ValueError(f"尝试结局不在闭集里: {outcome!r}")
        with self._lock:
            for rec in reversed(self._records):
                if rec.attempt_id == attempt_id:
                    rec.outcome, rec.code = outcome, str(code or "")
                    return

    def decline(self, attempt_id: str, reason: str) -> None:
        """记下这次尝试**没有**回退的理由（闭集）。"""
        if reason not in REASONS:
            raise ValueError(f"回退理由不在闭集里: {reason!r}")
        with self._lock:
            for rec in reversed(self._records):
                if rec.attempt_id == attempt_id:
                    rec.declined = reason
                    return

    def discard(self, attempt_id: str) -> None:
        """撤回一条尚未真正交出去的尝试（认领后启动失败）。"""
        with self._lock:
            self._records = [r for r in self._records if r.attempt_id != attempt_id]

    def current(self) -> list[AttemptRecord]:
        """当前这次 run 的尝试（副本，按序）。"""
        with self._lock:
            return [dataclasses.replace(r) for r in self._records if r.run == self._run]

    def history(self) -> list[dict]:
        """全部（有界）条目的公开投影，按发生先后：执行尝试 + 换 Python 版本（后者带 `kind`）。"""
        with self._lock:
            merged = [(r.tick, r.public()) for r in self._records] + [
                (e["tick"], {k: v for k, v in e.items() if k != "tick"}) for e in self._changes
            ]
            return [item for _tick, item in sorted(merged, key=lambda x: x[0])]

    def count(self) -> int:
        """当前 run 里真实尝试的次数。"""
        return len(self.current())


# ---------------------------------------------------------------- 闸门
@dataclasses.dataclass(frozen=True)
class Decision:
    ok: bool
    reason: str = REASON_OK

    def __bool__(self) -> bool:
        return self.ok


class RetryGuard:
    """「这一次真重试放不放行」的唯一判据。"""

    @staticmethod
    def admit(ledger: AttemptLedger, nxt: SpecKey, cause_code: str) -> Decision:
        """通用的重试检查（与回退策略无关）：

        * native 之后不再回 safe（单向）；
        * 一次 run 里执行语义最多变一次（safe→native 至多一次）；
        * 同一份执行身份、同一个根因已经试过 → 没有新根因，不重复。
        """
        seen = ledger.current()
        if len(seen) >= MAX_ATTEMPTS_PER_RUN:
            return Decision(False, REASON_ATTEMPT_CAP)
        if seen and seen[-1].spec.profile == PROFILE_NATIVE and nxt.profile != PROFILE_NATIVE:
            return Decision(False, REASON_NATIVE_TO_SAFE)
        if nxt.profile == PROFILE_NATIVE and any(r.spec.profile == PROFILE_NATIVE for r in seen):
            return Decision(False, REASON_ALREADY_FELL_BACK)
        for rec in seen:
            if rec.spec == nxt and (rec.code or cause_code) == cause_code:
                return Decision(False, REASON_NO_NEW_ROOT_CAUSE)
        return Decision(True)


def decide_fallback(
    *,
    mode: str,
    enabled: bool,
    ledger: AttemptLedger,
    cause_code: str,
    nxt: SpecKey,
    cancelled: bool = False,
    stale: bool = False,
    desktop_initiated: bool = False,
    user_confirmed: bool = False,
    mcp_initiated: bool = False,
) -> Decision:
    """safe 尝试以 `cause_code` 收场之后，要不要立刻用 `nxt`（native）再来一次。纯函数（读账本快照）。

    顺序即优先级：先看是不是桌面用户主动发起的（调用方须传服务端验证过的事实，默认 False），再看用户 / 运维有没有关掉，再看有没有被取消 / 过期，再看原因本身该不该回退，最后过通用闸门。

    `user_confirmed`（ADR 0127 修订 2026-10-30）：浏览器模式里用户在失败卡上点了「允许并运行」——调用方（prepsession）
    只在服务端核到「会话 cookie 认证 + 一次性确认 token 对得上」之后才传 True。它**只**顶替第一道来源判据，
    其余（开关 / 策略 / 取消 / 过期 / 原因 / 账本闸门）一道不少：「只用安全运行」与运维开关照样否决，
    与桌面回退共用同一本账，所以一次运行里 native 回退至多一次。

    `mcp_initiated`（ADR 0127 修订 2026-11-17）：MCP 桥在**自己的进程里**打开图（`tavotto_open_figure` / 会话恢复），由桥的代码传入，
    不来自请求体、不经 HTTP。同样**只**顶替第一道来源判据，其余闸门一道不少。"""
    if not (desktop_initiated or user_confirmed or mcp_initiated):
        return Decision(
            False, REASON_NOT_DESKTOP
        )  # D1 只授权桌面用户主动发起的运行：默认 fail closed
    if not enabled:
        return Decision(False, REASON_DISABLED)
    if mode == MODE_SAFE_ONLY:
        return Decision(False, REASON_SAFE_ONLY)
    if cancelled:
        return Decision(False, REASON_CANCELLED)
    if stale:
        return Decision(False, REASON_STALE)
    if not may_fall_back(cause_code):
        return Decision(False, REASON_NOT_BLOCKED)
    if nxt.profile != PROFILE_NATIVE:
        return Decision(False, REASON_NATIVE_TO_SAFE)
    return RetryGuard.admit(ledger, nxt, cause_code)


def public_history(records: Iterable[AttemptRecord]) -> list[dict]:
    return [r.public() for r in records]
