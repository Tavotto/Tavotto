"""自检没过的受管环境候选代（ADR 0221 §四）：修复会话里「先留着，用用户的脚本验过、用户点头再采用」。

叶子模块（纯标准库，不 import engine 里别的模块）：只存**这一次修复会话**的候选登记簿，不碰磁盘、不碰 manifest、
不拿租约——那些归 `deprepair`（候选代的建立 / 保留 / 采用 / 清理都在它的换代租约里做）。

* 一条候选 = 某项目受管环境里某一代、由某个修复会话（`owner` = `fix:<会话 id>`）在它自己发起的换代里留下的。
  代在 manifest 里仍是 `incomplete`（`incomplete_reason` 仍是 `REASON_SELFTEST_FAILED`），只多一个 `candidate_after_selftest` 标记；
  active 不动、不进 worker 池、别的项目选不到（代目录按项目分）。
* 只在内存：进程没了登记簿就没了，`envlease` 的保留租约同样没了，下一次 `retire_unused` 照旧把这一代清掉。
* 超过 `TTL_S`（2 小时）视为过期：`deprepair._generation_in_use` 不再认它的保留租约，`verify` / `adopt` 拒绝。
* 不适用的失败阶段（解释器根本起不来 / 超时）没有东西可验，不留候选（`APPLICABLE_STAGES` 之外一律不留，默认拒绝）。
"""

from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass, field

#: 候选在 manifest 代记录里的标记字段（`managedenv.activate` 采用时摘掉）
MANIFEST_MARK = "candidate_after_selftest"
MANIFEST_MARK_AT = "candidate_at"
#: 候选保留的上限：修复会话收尾时即清；会话悬着不收尾也不超过这个
TTL_S = 2 * 3600
#: 能留候选的自检失败阶段（`deprepair.SELFTEST_STAGES` 的子集）：
#: `error_reply` = worker 回了结构化错误（FTH9 形，守卫拦自己的输出）、`no_reply` = 起来了但没回话。
#: `spawn_failed` / `launcher_unavailable`（解释器根本起不来）与 `timeout` 不在其中——用户脚本也跑不起来，没有东西可验
APPLICABLE_STAGES = frozenset({"error_reply", "no_reply"})

#: 工具给模型的闭集拒绝码
NOT_A_CANDIDATE = "not_a_candidate"
CANDIDATE_EXPIRED = "candidate_expired"
CANDIDATE_NOT_APPLICABLE = "candidate_not_applicable"
CANDIDATE_STALE = "candidate_stale"


@dataclass
class Candidate:
    project: str
    generation: str
    python: str
    owner: str
    #: 建这一代时 active 的那一代（采用时 active 变过 = 候选已过时，不采用）
    active_at_creation: str | None
    #: 自检失败的闭集形状（`envdiag._selftest` 的投影；不含原文）
    failure: dict | None
    #: 采用时记账用：`_GenerationJob.record`（import 名 / 发行包 / 规格 / 凭什么装）及换代的几个旁路字段
    record: tuple = ()
    replace_ledger: bool = False
    reason: str = ""
    label: str = ""
    script: str = ""
    base_runtime: str = ""
    requested: tuple = ()
    created_at: float = field(default_factory=time.time)

    def expired(self, now: float | None = None) -> bool:
        return (now if now is not None else time.time()) - self.created_at > TTL_S


_lock = threading.Lock()
#: (项目, 代号) → 候选
_candidates: dict[tuple[str, str], Candidate] = {}


def _norm(python: str) -> str:
    return os.path.normcase(os.path.normpath(os.path.abspath(str(python))))


def add(cand: Candidate) -> None:
    with _lock:
        _candidates[(cand.project, cand.generation)] = cand


def get(project: str, generation: str) -> Candidate | None:
    with _lock:
        return _candidates.get((str(project), generation))


def find_by_python(python: str, owner: str | None = None) -> Candidate | None:
    """这个解释器是不是某条候选（`owner` 给了就只认这个会话的）。"""
    key = _norm(python)
    with _lock:
        for cand in _candidates.values():
            if _norm(cand.python) == key and (owner is None or cand.owner == owner):
                return cand
    return None


def for_owner(owner: str) -> list[Candidate]:
    """这个会话的全部候选，新的在前。"""
    with _lock:
        rows = [c for c in _candidates.values() if c.owner == owner]
    return sorted(rows, key=lambda c: c.created_at, reverse=True)


def is_candidate_python(python: str) -> bool:
    return find_by_python(python) is not None


def is_expired_python(python: str) -> bool:
    """这个解释器是不是一条**已过期**的候选（`deprepair._generation_in_use` 据此不再认它的保留租约）。"""
    cand = find_by_python(python)
    return cand is not None and cand.expired()


def remove(project: str, generation: str) -> Candidate | None:
    with _lock:
        return _candidates.pop((str(project), generation), None)


def release_owner(owner: str) -> list[Candidate]:
    """摘掉这个会话的全部候选并回它们（调用方负责放租约、清目录）。"""
    with _lock:
        gone = [k for k, c in _candidates.items() if c.owner == owner]
        return [_candidates.pop(k) for k in gone]


def reset_for_tests() -> None:
    with _lock:
        _candidates.clear()
