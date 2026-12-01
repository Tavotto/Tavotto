"""绘图会话账本（ADR 0223 §3.4 / §3.6）：每幅图最多多少轮方案、多少次写入、多少次截图——**引擎侧可核对的状态**，不靠提示词里的「请最多画 6 轮」。

- **谁的账**：按（项目目录, 排版名, 画布 id）记一份，一幅图一份账；只在**进程内存里**，不落盘、不进日志、不进诊断包；闲置超过 `IDLE_TTL_S` 自动作废（下次再来是新会话）。
- **怎么记**：`edit_plan` / `annotate_plan` 每次算 1 轮（**含失败的**，因为模型调用与渲染都花了）；`edit_apply` / `annotate_apply` 真写进去才算 1 次写入；`render` 单独记
  次数（不占轮数——「看」不该被惩罚——但每张截图都会发给用户连接的 AI，所以也有自己的上限，防止反复截图打转）。
- **超限**：`refuse` 抛 `BudgetExhausted`，带结构化回包 `drawing_budget_exhausted`（`kind` = rounds / writes / renders、一句人话原因、**下一步怎么做**）；
  不静默截断。已经写入过的那版就是交付版；还没写入过就走免费退路（只画示意图框 + 文字 + 箭头）。
- 常量 `ROUNDS_MAX` / `WRITES_MAX` / `RENDERS_MAX` 在这里**一处**定义（评测第 5 期按数据校准后改这里，不散落在提示词与工具说明里）。
纯标准库；时钟可注入（单测）。
"""

from __future__ import annotations

import secrets
import threading
import time
from dataclasses import dataclass

ROUNDS_MAX = 6  # 每幅图最多几轮方案（含失败的）
WRITES_MAX = 2  # 每幅图最多几次写入（每次都是整幅一步可撤销）
RENDERS_MAX = 12  # 每幅图最多几张截图（每张都会发给用户连接的 AI）
IDLE_TTL_S = 3600.0  # 闲置多久后账本作废
MAX_SESSIONS = 64  # 进程里同时记几幅图（最久没动的先丢）
#: 回包里提醒「收敛」的余量：只剩这么多（或更少）时，要求 Agent 只做最关键的一处改动或交付当前这一版
CONVERGE_AT = 1

#: 方案轮数用完、还没写入过时**额外放行恰好一次**的「退路方案」只许画这几类（示意图框 / 文字 / 箭头 / 连接线）
FALLBACK_KINDS = ("frame", "text", "arrow", "connector")

KINDS = ("rounds", "writes", "renders")
_LIMIT = {"rounds": ROUNDS_MAX, "writes": WRITES_MAX, "renders": RENDERS_MAX}

Key = tuple[str, str, str]


@dataclass
class _Ledger:
    session_id: str
    rounds: int = 0
    writes: int = 0
    renders: int = 0
    touched: float = 0.0
    fallback_used: bool = False


class BudgetExhausted(Exception):
    """某一项额度用完。`payload` 是回给 Agent 的结构化回包（工具层原样放进错误结果）。"""

    def __init__(self, kind: str, status: dict) -> None:
        super().__init__(kind)
        self.kind = kind
        self.status = status
        self.payload = payload(kind, status)


_lock = threading.Lock()
_ledgers: dict[Key, _Ledger] = {}
_now = time.monotonic  # 单测里换掉


def key_of(project: str, layout: str, canvas_id: str | None) -> Key:
    return (str(project), str(layout), canvas_id or "")


def reset(key: Key | None = None) -> None:
    """清账本（单测 / 用户明说「重来」）。不给 key = 全清。"""
    with _lock:
        if key is None:
            _ledgers.clear()
        else:
            _ledgers.pop(key, None)


def _get(key: Key, create: bool = True) -> _Ledger | None:
    t = _now()
    for k in [k for k, v in _ledgers.items() if t - v.touched > IDLE_TTL_S]:
        del _ledgers[k]
    led = _ledgers.get(key)
    if led is None and create:
        if len(_ledgers) >= MAX_SESSIONS:
            del _ledgers[min(_ledgers, key=lambda k: _ledgers[k].touched)]
        led = _ledgers[key] = _Ledger(session_id=secrets.token_hex(4))
    if led is not None:
        led.touched = t
    return led


def _status_of(led: _Ledger) -> dict:
    return {
        "drawing_session_id": led.session_id,
        "rounds_left": max(0, ROUNDS_MAX - led.rounds),
        "writes_left": max(0, WRITES_MAX - led.writes),
        "renders_left": max(0, RENDERS_MAX - led.renders),
        "written": led.writes > 0,
        "fallback_left": led.rounds >= ROUNDS_MAX and led.writes == 0 and not led.fallback_used,
    }


def status(key: Key) -> dict:
    """现在还剩多少（读也算「动过」，会续期；没有账本就建一份满额的）。"""
    with _lock:
        return _status_of(_get(key))  # type: ignore[arg-type]


def converge_hint(st: dict) -> str | None:
    """余量紧张时给 Agent 的一句话（人话；`None` = 不用提醒）。"""
    low = [
        name
        for name, left in (
            ("方案轮数", st["rounds_left"]),
            ("写入次数", st["writes_left"]),
            ("截图次数", st["renders_left"]),
        )
        if left <= CONVERGE_AT
    ]
    if not low:
        return None
    return (
        f"这幅图的{'、'.join(low)}快用完了（方案还剩 {st['rounds_left']} 轮、写入还剩 {st['writes_left']} 次、截图还剩 {st['renders_left']} 张）："
        "只做最关键的一处改动，或者直接交付当前这一版，不要再大改。"
    )


def refuse(key: Key, kind: str) -> dict:
    """出方案 / 写入 / 截图**之前**调：额度还有就回当前状态，用完抛 `BudgetExhausted`（不扣账）。"""
    if kind not in KINDS:
        raise ValueError(kind)
    with _lock:
        led = _get(key)
        assert led is not None
        used = {"rounds": led.rounds, "writes": led.writes, "renders": led.renders}[kind]
        if used >= _LIMIT[kind]:
            raise BudgetExhausted(kind, _status_of(led))
        return _status_of(led)


def charge(key: Key, kind: str) -> dict:
    """扣一次账，回扣之后的状态。方案：每次出方案前扣（含失败的）；写入：真写进去之后扣；截图：出图前扣。"""
    if kind not in KINDS:
        raise ValueError(kind)
    with _lock:
        led = _get(key)
        assert led is not None
        setattr(led, kind, getattr(led, kind) + 1)
        return _status_of(led)


def fallback_rejects(tool: str, payload: object) -> list[str]:
    """退路方案里不属于 `FALLBACK_KINDS` 的东西（点名）；空 = 合格。

    `tool` = `"annotate"`（条目列表）或 `"edit"`（补丁列表：只许 `add`，其中的条目都得是 `FALLBACK_KINDS`；改 / 删已有对象的补丁不许）。"""
    if not isinstance(payload, list) or not payload:
        return ["（空的方案）"]
    bad: list[str] = []

    def items(seq: object) -> None:
        for it in seq if isinstance(seq, list) else []:
            kind = it.get("kind") if isinstance(it, dict) else None
            if kind not in FALLBACK_KINDS:
                bad.append(str(kind))

    if tool == "annotate":
        items(payload)
    else:
        for op in payload:
            if not isinstance(op, dict) or op.get("op") != "add":
                bad.append(f"补丁 {op.get('op') if isinstance(op, dict) else op}")
            else:
                items(op.get("items"))
    return list(dict.fromkeys(bad))


def take_fallback(key: Key, tool: str, payload: object) -> list[str] | None:
    """轮数已用完、还没写入过、退路名额还在时，看这次方案能不能当「退路方案」。

    回 `None` = 不是退路场景或名额已用过（照常按额度拒绝）；回 `[]` = 合格，名额已记为用掉（**恰好一次**，方案失败也不补）；
    回非空列表 = 里面有不许的类型（名额**不**扣，调用方带着这些名字拒绝）。"""
    with _lock:
        led = _get(key)
        assert led is not None
        if led.rounds < ROUNDS_MAX or led.writes > 0 or led.fallback_used:
            return None
        bad = fallback_rejects(tool, payload)
        if not bad:
            led.fallback_used = True
        return bad


def payload(kind: str, st: dict) -> dict:
    """额度用完时回给 Agent 的结构化内容：原因（人话）+ 下一步怎么做（按有没有写入过分两路）。"""
    why = {
        "rounds": f"这幅图的方案已经出了 {ROUNDS_MAX} 轮，这一轮不再出了。",
        "writes": f"这幅图已经写入过 {WRITES_MAX} 次，不再写入了。",
        "renders": f"这幅图已经截过 {RENDERS_MAX} 张图（每张都会发给用户连接的 AI），不再截图了。",
    }[kind]
    if kind == "renders":
        nxt = (
            "别再截图了：凭已有的复述、核对结果和上一张图继续；该出方案 / 写入的照常做。"
            if not st["written"]
            else "别再截图了：已经写入的那版就是交付版，把它的复述和核对结果如实告诉用户。"
        )
    elif st["written"]:
        nxt = (
            "已经写入的那一版就是交付版：把它交给用户，如实说明哪里还不完美；"
            "对用户说「可以说『把 X 改成 Y』，或者在属性栏里调相关的参数」。不要再出方案 / 写入。"
        )
    else:
        nxt = (
            "还没有写入过任何东西：只剩**一次**退路方案——只能画示意图框、文字、箭头（不许图元 / 部件），再调一次方案工具出这个简化版"
            "（其它类型会被拒绝并点名，且不扣这一次）；核对通过后写入，并对用户说明这是简化版、可以手动摆图元。"
        )
    return {
        "code": "drawing_budget_exhausted",
        "kind": kind,
        "reason": why,
        "next_step": nxt,
        "drawing": st,
    }
