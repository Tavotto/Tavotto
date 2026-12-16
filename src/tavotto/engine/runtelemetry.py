"""用户发起的脚本运行的一条匿名统计 `script_run_result`（CONSENT_VERSION 8）：词表、属性与一次运行的内存记录。

用途（ADR 0239 的基线）：用户发起的脚本运行里，有多少次被安全运行拦下、有多少次回退成原样运行、被拦的是哪一类文件操作、脚本执行了几次。

**出处只有一个：`engine/prepsession.SessionService._done_callback` 里「这次运行的最后一次尝试已落定」那一处**（Flask 父进程；worker 子进程对遥测一无所知）。
一次运行（`AttemptLedger.begin_run` 到下一次 `begin_run`）至多发一条，靠 `RunNote.emitted` 一次性标记去重；报告的派生函数（每次 GET 轮询都会跑）不碰它。
只有走到终态才发：`succeeded` / `failed` / `cancelled`；**等用户作答的中间态不发**——失败卡上正等用户点「允许并运行」时只记在 `RunNote.pending`，
用户确认后接上的那次尝试落定时发；用户一直没答，则在同一会话开始下一次运行时（`begin_run` 之前）按已有的失败终态补发一条。

出去的只有闭集枚举、布尔与有界整数（白名单没有 dict / list）：
* `outcome`：`succeeded` / `failed` / `cancelled`；`code`：失败码闭集（闭集外 `other`，没失败 `none`）；`declined`：没有回退的理由（`execpolicy.REASONS` 的闭集，没有 `none`）；
* `executions` / `native_runs`：这次运行的真实执行次数 / 其中 native 的次数（有界）；`fell_back`：这次运行里有尝试的「与上次相比变了什么」含执行语义；`asked_user`：问过用户（失败卡上的确认）；
* `blocked_*`：被拦下的是哪一类文件操作，摊平成布尔。来源是失败尝试的 `failure_fidelity`（worker 自报、经 `receipt.project_fidelity` 白名单投影过的闭集枚举 + 计数）：
  `blocked` / `intercepted` 行的 `kind`（savefig / write / delete / delete_dir / rename），以及 `signals` 行的 `via`（stat 等 = 探测、listing = 列目录）；
* `app_mode`：这次运行是桌面窗口发起（`desktop`）还是浏览器 / 其他客户端（`browser`）；`elapsed_bucket`：运行的耗时分档（第一次认领到终态，包含回退的第二次执行）。

**绝不包含**：文件名、路径、脚本与数据内容、报错原文、被拦操作的名字（只有类别）、会话 / 尝试 id。
本模块**不 import `telemetry` / flask / 任何会引到它们的模块**（`telemetry.py` 从这里取词表拼 `EVENTS`，反过来会成环）：发送由 `prepsession` 做。
"""

from __future__ import annotations

import dataclasses

EVENT = "script_run_result"

OUTCOMES = ("succeeded", "failed", "cancelled")
APP_MODES = ("desktop", "browser")

#: 失败码闭集（`none` = 没有失败；`other` = 闭集外）。来源：worker / 准备路径的稳定码（`pool.*_CODE`、`preparation`、`prepsession._finalize_failure_code`）
#: 与 `fixtelemetry.SHAPES` 里的失败形状码；`tests/test_runtelemetry.py` 对着 `pool` 的常量逐条对拍。
CODES = (
    "none",
    "other",
    "cancelled",
    "missing_dependency",
    "missing_input",
    "script_error",
    "script_exited",
    "script_needs_arguments",
    "script_entry_missing",
    "script_source_missing",
    "safe_file_operation_blocked",
    "write_outside_roots",
    "no_figures_captured",
    "no_figures_captured_silent",
    "worker_build_timeout",
    "output_folder_read_only",
    "interpreter_cache_denied",
    "explicit_python_unusable",
    "project_python_unusable",
    "engine_files_incomplete",
    "import_folder_unreadable",
    "import_folder_abi_mismatch",
    "image_format_mismatch",
    "module_blocked_by_os_policy",
    "registration_failed",
    "multiple_stem_conflict",
    "script_needs_input",
    "script_uses_gui_dialog",
    "script_is_library",
    "relative_import",
    "env_var_missing",
    "input_eof",
    "installed_import_fails",
)

#: 没有回退的理由闭集：与 `execpolicy.REASONS` 逐条相同（测试对拍），外加 `none`（没有这回事）与 `other`
DECLINED = (
    "none",
    "other",
    "project_reopened",
    "superseded",
    "not_desktop_initiated",
    "fallback_disabled",
    "policy_safe_only",
    "not_blocked",
    "cancelled",
    "plan_stale",
    "already_fell_back",
    "native_to_safe",
    "no_new_root_cause",
    "not_runnable",
    "interpreter_changed",
    "plan_unavailable",
    "launch_failed",
    "attempt_cap",
)

BLOCKED_CLASSES = ("savefig", "write", "delete", "rename", "probe", "listdir", "other")
BLOCKED_PROPS = tuple(f"blocked_{c}" for c in BLOCKED_CLASSES)

#: `figcapture.BlockedFileOps` 的 `kind` / `via` → 摊平后的类别（`tests/test_runtelemetry.py` 要求闭集里每一项都有归属）
KIND_CLASS = {
    "savefig": "savefig",
    "write": "write",
    "delete": "delete",
    "delete_dir": "delete",
    "rename": "rename",
}
VIA_CLASS = {
    "stat": "probe",
    "probe_failed": "probe",
    "listing": "listdir",
    "move_failed": "other",
    "rename_src": "rename",
}

ELAPSED_BUCKETS = ("lt_1s", "1_5s", "5_30s", "30_120s", "gt_120s")
COUNT_MAX = 20

CHANGED_PROFILE = "profile"  # `execpolicy.CHANGED_PROFILE`
PROFILE_NATIVE = "native"  # `execspec.PROFILE_NATIVE`


def elapsed_bucket(seconds) -> str:
    if not isinstance(seconds, (int, float)) or isinstance(seconds, bool) or seconds < 1:
        return "lt_1s"
    if seconds < 5:
        return "1_5s"
    if seconds < 30:
        return "5_30s"
    if seconds < 120:
        return "30_120s"
    return "gt_120s"


def _pick(value, allowed: tuple[str, ...], fallback: str) -> str:
    return value if isinstance(value, str) and value in allowed else fallback


def _clamp(n, maximum: int) -> int:
    if isinstance(n, bool) or not isinstance(n, int):
        return 0
    return max(0, min(n, maximum))


def blocked_classes(fidelity) -> set[str]:
    """失败尝试的 `failure_fidelity`（已经 `receipt.project_fidelity` 白名单投影）→ 被拦下的操作类别集合。

    只读闭集字段 `blocked` / `intercepted` 行的 `kind` 与 `signals` 行的 `via`，查不到归属的丢掉；
    被拦（`blocked` / `intercepted` 有行）却一个类别也没认出来时点亮 `other`。不抛。"""
    out: set[str] = set()
    try:
        if not isinstance(fidelity, dict):
            return out
        rows = 0
        for key in ("blocked", "intercepted"):
            seq = fidelity.get(key)
            for row in seq if isinstance(seq, list) else []:
                if not isinstance(row, dict):
                    continue
                rows += 1
                cls = KIND_CLASS.get(row.get("kind"))
                if cls:
                    out.add(cls)
        sigs = fidelity.get("signals")
        for row in sigs if isinstance(sigs, list) else []:
            if isinstance(row, dict):
                cls = VIA_CLASS.get(row.get("via"))
                if cls:
                    out.add(cls)
        if rows and not out:
            out.add("other")
    except Exception:  # noqa: BLE001 - 统计绝不影响运行
        return set()
    return out


@dataclasses.dataclass
class RunNote:
    """一次运行的内存记录（只活在会话里、不出内存）。`prepsession` 创建、补记与发送；本模块只有纯函数。"""

    run: int
    t0: float  # 单调时钟读数：这次运行第一次被认领
    desktop: bool = False
    asked: bool = False  # 问过用户（失败卡上的确认）
    blocked: set[str] = dataclasses.field(default_factory=set)
    #: 失败卡正等用户作答：终态已到、但还不发（用户确认会接上第二次尝试）
    pending: bool = False
    t_end: float | None = (
        None  # 停在等用户作答时终态到的那一刻（补发时用它算耗时，不把用户思考的时间算进去）
    )
    emitted: bool = False  # 一次性标记：这次运行已经发过（或已决定不发）

    def note_fidelity(self, fidelity) -> None:
        self.blocked |= blocked_classes(fidelity)


def properties(
    records: list[dict],
    note: RunNote,
    *,
    now: float,
) -> dict | None:
    """这次运行的账本记录（`AttemptRecord.public()` 的列表，按序）+ 内存记录 → 事件属性；还没走到终态（空 / 有尝试没落定）回 None。

    入参的每个值都先对着闭集过一遍（词表外 → `other` / 0 / False），所以不论上游传进什么，出去的只有枚举、布尔与有界整数。"""
    rows = [r for r in records if isinstance(r, dict)]
    if not rows or any(r.get("outcome") in (None, "pending") for r in rows):
        return None
    last = rows[-1]
    raw = last.get("outcome")
    outcome = "succeeded" if raw == "succeeded" else "cancelled" if raw == "cancelled" else "failed"
    code = "none"
    if outcome != "succeeded":
        code = _pick(
            last.get("code") or ("cancelled" if outcome == "cancelled" else "other"), CODES, "other"
        )
    declined = "none"
    for r in rows:
        d = r.get("declined")
        if d:
            declined = _pick(d, DECLINED, "other")
    changed_profile = any(
        isinstance(r.get("changed"), (list, tuple)) and CHANGED_PROFILE in r["changed"]
        for r in rows
    )
    props: dict = {
        "outcome": outcome,
        "executions": _clamp(len(rows), COUNT_MAX),
        "native_runs": _clamp(
            sum(1 for r in rows if r.get("profile") == PROFILE_NATIVE), COUNT_MAX
        ),
        "fell_back": changed_profile,
        "asked_user": bool(note.asked),
        "code": code,
        "declined": declined,
        "app_mode": "desktop" if note.desktop else "browser",
        "elapsed_bucket": elapsed_bucket(now - note.t0),
    }
    for cls in BLOCKED_CLASSES:
        props[f"blocked_{cls}"] = cls in note.blocked
    return props
