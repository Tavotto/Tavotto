"""「从数据到图」结果的匿名统计出口（ADR 0231 三期）：三个出处各发一条 `data_figure_result`，别处不发。

* A 采用提交的结局（`app._data_figure_commit_run`，跳过 `deduped` 的重发）→ `commit`；
* B 整理会话第一轮落到 `failed` / `cancelled`（`ai_data_prepare_session._finish_round`）→ `prepare`，同一会话同一状态只发一次；
* C 这张表落定为画不出（`ai_data_propose._note_feedback` 的 `nothing`）→ `nothing`，同一进程里同一张表只发**第一次**；`ask` 与 `candidates` 不发。

**与诊断包那份内存记录完全分开**（`datafigfeedback`，受开关 `ai.data_figure.feedback` 控制）：事件只受遥测同意与 `TAVOTTO_NO_TELEMETRY` 管，
所以这里不读那个开关、也不读那份记录；C 的「每表第一次」用本模块自己的小表（表标识哈希 → 已计过，LRU 有界，只在内存、不出内存）。
开关关着时诊断包里没有数据出图一节、数据页没有反馈入口，事件照发。

没同意 / 同意的是旧版本 / 硬开关时一个字节都不发——且**连属性都不算**（先问 `telemetry.enabled()`）；引导舞台副本项目不发；
三个出口都不抛、不阻塞（`telemetry.capture` 本身不阻塞，这里再包一层 `try`）。
**不在这里 import `ai_data_propose` / `ai_data_prepare_session`**（它们 import 本模块），只收它们交来的数值与闭集码。
"""

from __future__ import annotations

import logging
import threading
from collections import OrderedDict

from . import datafigfeedback as feedback, datafigtelemetry as dft, onboardingstage, telemetry

LOG = logging.getLogger(__name__)

EVENT = "data_figure_result"
#: C 的「已计过」表与 B 的「已发过」表的容量（超出挤掉最早的；被挤出后同一张表会再计一次）
MAX_SEEN = 256

_LOCK = threading.Lock()
_NOTHING_SEEN: "OrderedDict[tuple[str, str], None]" = OrderedDict()
_PREPARE_SEEN: "OrderedDict[tuple[str, str, str], None]" = OrderedDict()


def reset_for_tests() -> None:
    with _LOCK:
        _NOTHING_SEEN.clear()
        _PREPARE_SEEN.clear()


def _active(project: str) -> bool:
    """这个项目此刻要不要发：已同意（当前版本）且没被硬开关关掉，且不是引导舞台副本。"""
    return telemetry.enabled() and not onboardingstage.is_stage_path(project)


def _claim(seen: OrderedDict, key: tuple) -> bool:
    """第一次见到这个键 = True（并记下）；之后 False。"""
    with _LOCK:
        if key in seen:
            seen.move_to_end(key)
            return False
        seen[key] = None
        while len(seen) > MAX_SEEN:
            seen.popitem(last=False)
        return True


def commit(project: str, sess, item, out: dict, committed: bool, values) -> None:
    """A：一次非去重的采用提交走到结局。`values` 是提交读到的表摘要（只取分档）。"""
    try:
        if not _active(project):
            return
        verdict = str(out.get("data_check") or "")
        outcome = (
            "not_drawn" if not committed else ("mismatch" if verdict == "mismatch" else "drawn")
        )
        family, mark = dft.kinds_of(getattr(item, "recipe", None))
        order = list(sess.items)
        prepared = getattr(sess, "prepared", None)
        telemetry.capture(
            EVENT,
            dft.properties(
                outcome=outcome,
                data_check=verdict if committed else "none",
                reason="" if committed else str(out.get("reason_code") or ""),
                source="prepared" if prepared is not None else "direct",
                shape=feedback.shape_of(values),
                family=family,
                mark=mark,
                candidates=len(order),
                chosen_rank=order.index(item.id) if item.id in order else 0,
                merged=getattr(sess, "merge", None) is not None,
                large=bool(getattr(sess, "large", False)),
                rounds=getattr(prepared, "rounds", 0) if prepared is not None else 0,
            ),
        )
    except Exception:  # noqa: BLE001 - 统计绝不影响采用的结果
        LOG.debug("data_figure_result (commit) failed", exc_info=True)


def prepare(project: str, session: str, state: str, reason: str, rounds: int) -> None:
    """B：整理会话第一轮落到失败 / 取消。`session` 只作内存里「发过没有」的键，不出内存。"""
    try:
        if state not in ("prepare_failed", "prepare_cancelled") or not _active(project):
            return
        if not _claim(_PREPARE_SEEN, (project, str(session), state)):
            return
        telemetry.capture(
            EVENT,
            dft.properties(
                outcome=state,
                reason=reason if reason in dft.PREPARE_REASONS else "internal",
                source="prepared",
                shape=None,
                rounds=rounds,
            ),
        )
    except Exception:  # noqa: BLE001
        LOG.debug("data_figure_result (prepare) failed", exc_info=True)


def nothing(
    project: str, key: str, response: dict, values, *, prepared: bool, merged: bool, rounds: int
) -> None:
    """C：这张表得到 `nothing`。`key` 是表标识哈希（`ai_data_propose.feedback_key_of`），只作内存里的键。只发第一次。"""
    try:
        if response.get("kind") != "nothing" or not _active(project):
            return
        if not _claim(_NOTHING_SEEN, (project, key)):
            return
        reasons = response.get("reasons")
        telemetry.capture(
            EVENT,
            dft.properties(
                outcome="nothing",
                reason=str(reasons[0]) if isinstance(reasons, list) and reasons else "",
                source="prepared" if prepared else "direct",
                shape=feedback.shape_of(values),
                merged=merged,
                large=bool(getattr(values, "large", None) is not None),
                rounds=rounds if prepared else 0,
            ),
        )
    except Exception:  # noqa: BLE001
        LOG.debug("data_figure_result (nothing) failed", exc_info=True)
