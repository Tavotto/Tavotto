"""绘图会话账本（ADR 0223 §3.4 / §3.6）：每幅图最多多少轮方案、多少次写入、多少次截图——**引擎侧可核对的状态**，不靠提示词里的「请最多画 6 轮」。

- **谁的账**：按（项目目录, 排版名, 画布 id）记一份，一幅图一份账；只在**进程内存里**，不落盘、不进日志、不进诊断包；闲置超过 `IDLE_TTL_S` 自动作废（下次再来是新会话）。
- **怎么记**：`edit_plan` / `annotate_plan` 每次算 1 轮（**含失败的**，因为模型调用与渲染都花了）；`edit_apply` / `annotate_apply` 真写进去才算 1 次写入；`render` 单独记
  次数（不占轮数——「看」不该被惩罚——但每张截图都会发给用户连接的 AI，所以也有自己的上限，防止反复截图打转）。
- **超限**：`refuse` 抛 `BudgetExhausted`，带结构化回包 `drawing_budget_exhausted`（`kind` = rounds / writes / renders、一句人话原因、**下一步怎么做**）；
  不静默截断。已经写入过的那版就是交付版；还没写入过就走免费退路（只画示意图框 + 文字 + 箭头）。
- 常量 `ROUNDS_MAX` / `WRITES_MAX` / `RENDERS_MAX` 在这里**一处**定义（评测第 5 期按数据校准后改这里，不散落在提示词与工具说明里）。
- **最佳一版（§3.5）**：每次**成功核过**的方案（`ok`）在账本里留一份候选（只存方案的输入 / 摘要 / 核对结论，**不存截图**，最多 `MAX_CANDIDATES` 份，随会话过期丢弃）。
  方案轮数用完时，若还没写入过，拒绝回包里带 `best_version`——按「核对全过 > 相似度 > 轮次靠后」选出的那份（`pick_best`）；Agent 用**现有**的 `edit_apply` / `annotate_apply`
  写它（仍算写入、仍走基线修订号 + 服务端重解 + 核对，不开新写路径）。一次写入之后候选作废（基线已变）。
- **免费退路**：一份候选都没有（每一轮都没过核对）时，拒绝回包里给 `simplify` 出来的简化方案（只留示意图框 / 文字 / 箭头 / 连接线，由桥重新跑方案核对，过了才给）。
- **会话级「回到开始」**：每次真写入把 `undo_token` 记进链（`WRITES_MAX` 份）；`rewind` 工具由最新往最早逐个撤，撤销本身核「磁盘上还是那次写下的那一份」，不一致就停。
纯标准库；时钟可注入（单测）。
"""

from __future__ import annotations

import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field

ROUNDS_MAX = 6  # 每幅图最多几轮方案（含失败的）
WRITES_MAX = 2  # 每幅图最多几次写入（每次都是整幅一步可撤销）
RENDERS_MAX = 12  # 每幅图最多几张截图（每张都会发给用户连接的 AI）
IDLE_TTL_S = 3600.0  # 闲置多久后账本作废
MAX_SESSIONS = 64  # 进程里同时记几幅图（最久没动的先丢）
#: 回包里提醒「收敛」的余量：只剩这么多（或更少）时，要求 Agent 只做最关键的一处改动或交付当前这一版
CONVERGE_AT = 1
MAX_CANDIDATES = 6  # 最多留几份成功核过的方案（最差 / 最旧的先丢）
MAX_ATTEMPTS = 3  # 最多留几份最近的原始输入（给免费退路「简化」用，含没核过的）
#: 方案轮数用完、还没写入过时**额外放行恰好一次**的「退路方案」只许画这几类（示意图框 / 文字 / 箭头 / 连接线）；
#: 引擎替 Agent 削出的简化版（`simplify`）也只留这几类，也用这唯一一次名额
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
    candidates: list = field(default_factory=list)
    attempts: list = field(default_factory=list)
    chain: list = field(default_factory=list)
    reference: dict | None = None  # 参考图复刻（§四）：只在内存；`png` 是去过元数据的字节
    outline: dict | None = None  # Agent 写的结构清单（形状已核）
    used_pro: bool = False  # 本幅图写入过的条目里有没有高级版条目（glyph / graph）
    touched: set = field(
        default_factory=set
    )  # 挂着参考图期间写入动过的对象 id（核「保留配色是否落在这次复刻的框上」用）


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


# ---------------------------------------------------------------- 最佳一版 / 免费退路 / 会话级回退


def record_plan(key: Key, tool: str, payload: list, plan: dict) -> None:
    """一次方案出来之后记账：原始输入进 `attempts`（给「简化」用）；方案**核过**（`ok`）就再留一份候选。

    `tool` = `"edit"`（`edit_plan` / `edit_apply`，输入是 `ops`）或 `"annotate"`（`annotate_*`，输入是 `items`）；
    `payload` 是 Agent 传来的那份输入。只存在内存里，不存截图。"""
    with _lock:
        led = _get(key)
        assert led is not None
        if (
            simplify(tool, payload) is not None
        ):  # 只留削得出东西的输入（免费退路用）：乱写的几轮不挤掉真有内容的那次
            led.attempts.append({"tool": tool, "payload": payload})
            del led.attempts[:-MAX_ATTEMPTS]
        if not plan.get("ok") or not plan.get("echo_digest") or not plan.get("base_revision"):
            return  # 没核过 / 摘要或基线缺：写不进去，不当候选
        led.candidates.append(
            {
                "round": led.rounds,
                "tool": tool,
                "payload": payload,
                "base_revision": plan["base_revision"],
                "echo_digest": plan["echo_digest"],
                "echo": list(plan.get("echo") or [])[:12],
                "verified": not plan.get("unverified"),
                "similarity": plan.get("similarity"),  # 复刻（第 4 期）才有；现在没有就是 None
            }
        )
        if len(led.candidates) > MAX_CANDIDATES:
            led.candidates.remove(min(led.candidates, key=_rank))


def _rank(c: dict) -> tuple:
    """「核对全过 > 相似度 > 轮次靠后」。相似度缺失按 0（没有它就退化成前后两项）。"""
    return (
        bool(c["verified"]),
        c["similarity"] if isinstance(c["similarity"], int | float) else 0.0,
        c["round"],
    )


def pick_best(key: Key) -> dict | None:
    with _lock:
        led = _get(key, create=False)
        if led is None or not led.candidates:
            return None
        return dict(max(led.candidates, key=_rank))


def last_attempts(key: Key) -> list:
    with _lock:
        led = _get(key, create=False)
        return [dict(a) for a in led.attempts] if led is not None else []


def drop_candidates(key: Key) -> None:
    with _lock:
        led = _get(key, create=False)
        if led is not None:
            led.candidates.clear()


def record_write(
    key: Key,
    undo_token: str,
    revision_after: str | None = None,
    revision_before: str | None = None,
    used_pro: bool = False,
) -> None:
    """真写进去之后记：撤销令牌进链；候选作废（基线已经变了）。

    `revision_before` = 这次写入**之前**的修订号：回退时撤销备份读不到，只有「当前修订号正好等于它」才能正面证明这一步已经不在磁盘上了。"""
    with _lock:
        led = _get(key)
        assert led is not None
        led.chain.append(
            {"undo_token": undo_token, "revision": revision_after, "before": revision_before}
        )
        del led.chain[:-WRITES_MAX]
        led.candidates.clear()
        led.used_pro = led.used_pro or bool(used_pro)


def undo_chain(key: Key) -> list:
    """由最新往最早的撤销令牌（读，不改）。"""
    with _lock:
        led = _get(key, create=False)
        return [dict(c) for c in reversed(led.chain)] if led is not None else []


def forget_undone(key: Key, undo_token: str) -> dict:
    """某个令牌已经撤掉（或已不存在）：从链里去掉，并把写入次数还回去；回新状态。"""
    with _lock:
        led = _get(key)
        assert led is not None
        n = len(led.chain)
        led.chain = [c for c in led.chain if c["undo_token"] != undo_token]
        if len(led.chain) < n:
            led.writes = max(0, led.writes - 1)
        return _status_of(led)


def simplify(tool: str, payload: list) -> list | None:
    """免费退路：把一份输入削成「只有示意图框 / 文字 / 箭头 / 连接线」的版本（没有可留的就 `None`）。

    `annotate` 的输入是条目列表；`edit` 的输入是补丁列表，只留其中 `add` 补丁里属于 `FALLBACK_KINDS` 的条目（改 / 删已有对象的补丁整个丢掉）。
    被丢掉的条目若还被保留的条目当锚点引用，方案会在核对时点名失败——此时不给简化方案（由调用方判），绝不悄悄改锚。"""
    if not isinstance(payload, list):
        return None
    if tool == "annotate":
        kept = [it for it in payload if isinstance(it, dict) and it.get("kind") in FALLBACK_KINDS]
        return kept or None
    ops = []
    for op in payload:
        if not isinstance(op, dict) or op.get("op") != "add":
            continue
        items = [
            it
            for it in op.get("items") or []
            if isinstance(it, dict) and it.get("kind") in FALLBACK_KINDS
        ]
        if items:
            ops.append({**op, "items": items})
    return ops or None


def note_draft(verified: bool, echo: list) -> str:
    """交付时那一句话（Agent 照着对用户说；「哪里不完美」它自己最清楚，这里只给骨架和已知事实）。"""
    gap = "还有几项核对没能确认" if not verified else "有一两处和你想要的还不完全一样"
    return (
        f"这是我画出的最接近的一版：{gap}（请 Agent 写明具体是哪一处）。"
        "你可以说『把 X 改成 Y』，或者在属性栏里调相关的参数。"
    )


def best_next_step(best: dict | None) -> str:
    """方案轮数用完、还没写入过时，拒绝回包里的「下一步」：有最佳版 / 简化版就让 Agent 用现有 apply 写它；什么都没有就什么都不写。"""
    if best is None:
        return (
            "每一轮都没能通过核对，也没有能写的简化版：这次什么都不要写入（不留半成品）。"
            "对用户如实说明哪里卡住了，并说『可以说「把 X 改成 Y」，或者先在属性栏里手动摆一个』。"
        )
    tool = best["apply_tool"]
    what = (
        "最好的一版（核对已经过了）"
        if best["source"] == "candidate"
        else "一个简化版（只有示意图框、文字和箭头，核对已经过了）"
    )
    return (
        f"不要再出方案了。回包里的 best_version 是{what}：把它的 {'ops' if 'ops' in best else 'items'}、base_revision、echo_digest"
        f"原样交给 {tool} 写入（仍算一次写入、仍会重算重核），写完把 note_draft 那句话告诉用户，并补上具体哪一处还不对。"
    )


# ---------------------------------------------------------------- 参考图复刻（ADR 0223 §四）：参考图与结构清单只在这份账本的内存里


def set_reference(key: Key, ref: dict) -> dict:
    """记下这幅图的参考图（换一张就替换，结构清单作废——它是照旧图写的）。`ref["png"]` 只在内存，不落盘。回只读视图（不含图字节）。"""
    with _lock:
        led = _get(key)
        assert led is not None
        led.reference = {**ref, "reference_id": secrets.token_hex(4)}
        led.outline = None
        led.touched_objs = set()  # 换一张参考图 = 新的一单活，之前写入动过的对象不算它的
        return _reference_view(led)


def get_reference(key: Key) -> dict | None:
    """含图字节的完整记录（供对照图用）；没有参考图 `None`。"""
    with _lock:
        led = _get(key, create=False)
        return dict(led.reference) if led is not None and led.reference else None


def set_outline(key: Key, outline: dict) -> dict:
    with _lock:
        led = _get(key, create=False)
        if led is None or not led.reference:
            raise KeyError("no reference")
        led.outline = outline
        return _reference_view(led)


def get_outline(key: Key) -> dict | None:
    with _lock:
        led = _get(key, create=False)
        return dict(led.outline) if led is not None and led.outline else None


def clear_reference(key: Key) -> None:
    with _lock:
        led = _get(key, create=False)
        if led is not None:
            led.reference = None
            led.outline = None


MAX_TOUCHED = 2000


def note_touched(key: Key, ids: object) -> None:
    """挂着参考图时的每次真写入，记下它动过的对象 id（没有参考图 / 不是字符串的忽略）。"""
    with _lock:
        led = _get(key, create=False)
        if led is None or not led.reference or not isinstance(ids, list | tuple | set):
            return
        for i in ids:
            if isinstance(i, str) and len(led.touched_objs) < MAX_TOUCHED:
                led.touched_objs.add(i)


def touched_ids(key: Key) -> list[str]:
    with _lock:
        led = _get(key, create=False)
        return sorted(led.touched_objs) if led is not None else []


def used_pro(key: Key) -> bool:
    with _lock:
        led = _get(key, create=False)
        return bool(led.used_pro) if led is not None else False


def _reference_view(led: _Ledger) -> dict:
    ref = led.reference or {}
    return {
        "reference_id": ref.get("reference_id"),
        "width": ref.get("width"),
        "height": ref.get("height"),
        "source_kind": ref.get("source_kind"),
        "has_outline": led.outline is not None,
        **({"outline": led.outline} if led.outline is not None else {}),
    }


def reference_view(key: Key) -> dict | None:
    """每个绘图工具回包里带的参考图摘要（有结构清单就带清单，作为后续每轮的对照基准）；没有参考图 `None`（回包不出现这个键）。"""
    with _lock:
        led = _get(key, create=False)
        if led is None or not led.reference:
            return None
        return _reference_view(led)


# ---------------------------------------------------------------- 出方案之前的闸与「交付最好的一版」（插件与内置助手同一份）


def gate(
    key: Key, tool: str, payload: object, *, best: Callable[[], dict | None] | None = None
) -> bool:
    """出方案之前的额度闸：还有额度就过（`False`）；轮数用完且还没写入过时，**额外放行恰好一次**只含示意图框 / 文字 / 箭头的退路方案（`True`，不扣轮数）；
    其它情况抛 `BudgetExhausted`，`payload` 已补好最佳版本 / 被拒类型。"""
    try:
        refuse(key, "rounds")
        return False
    except BudgetExhausted:
        pass
    bad = take_fallback(key, tool, payload)
    if bad == []:
        return True
    try:
        refuse(key, "rounds")
    except BudgetExhausted as exc:
        pl = dict(exc.payload)
        bv = None
        if best is not None and not exc.status["written"]:
            try:
                bv = best()
            except Exception:  # noqa: BLE001 — 找最佳版本是尽力而为，不能把「额度用完」这条拒绝吞掉
                bv = None
        if bv is not None:
            pl["best_version"] = bv
            pl["next_step"] = best_next_step(bv)
            pl["drawing"] = status(key)  # 简化版会占掉退路名额：回包里的额度要是占用之后的
        elif not exc.status["written"] and not status(key)["fallback_left"]:
            pl["next_step"] = best_next_step(None)  # 退路名额也没了：什么都不要写
        if bad:
            pl["fallback_rejected"] = bad
            pl["reason"] += (
                f" 退路方案里有不许的内容：{'、'.join(bad)}（只能画示意图框、文字、箭头）。"
            )
        exc.payload = pl
        raise
    return False


def best_version(
    key: Key,
    tool: str,
    *,
    current_revision: Callable[[], str] | None,
    propose: Callable[[str, list], dict],
    apply_tool: dict,
) -> dict | None:
    """方案轮数用完时的「交付最好的一版」（ADR 0223 §3.5）：先看候选（核对全过 > 相似度 > 轮次靠后），基线修订号对不上了就作废；
    一份候选都没有就把最近一次输入削成示意图框 / 文字 / 箭头再核一遍（免费退路），核不过就不给。
    返回的都是**能直接交给调用方写入工具的**输入 + 摘要，写入仍由 apply 重算、重核。`apply_tool` = `{工具种类: 写入工具名, "field": {…}}`。"""
    cand = pick_best(key)
    if cand is not None and current_revision is not None:
        if current_revision() != cand["base_revision"]:
            drop_candidates(
                key
            )  # 排版在这期间被改过（用户 / 桌面）：这些候选的基线已经不是现在的图
            cand = None
    if cand is not None:
        return {
            "source": "candidate",
            "round": cand["round"],
            "verified": cand["verified"],
            "apply_tool": apply_tool[cand["tool"]],
            apply_tool["field"][cand["tool"]]: cand["payload"],
            "base_revision": cand["base_revision"],
            "echo_digest": cand["echo_digest"],
            "echo": cand["echo"],
            "note_draft": note_draft(cand["verified"], cand["echo"]),
        }
    for att in reversed(last_attempts(key)):
        simp = simplify(att["tool"], att["payload"])
        if simp is None:
            continue
        plan = propose(att["tool"], simp)
        if not plan.get("ok") or not plan.get("echo_digest"):
            continue  # 简化版也过不了核对（比如被丢的条目还被留下的当锚点）：不给，不悄悄改锚
        if take_fallback(key, att["tool"], simp) != []:
            return None  # 退路名额已经用过 / 不是退路场景：不再给（名额只有一个，引擎替 Agent 出简化版也算它）
        return {
            "source": "simplified",
            "verified": not plan.get("unverified"),
            "apply_tool": apply_tool[att["tool"]],
            apply_tool["field"][att["tool"]]: simp,
            "base_revision": plan["base_revision"],
            "echo_digest": plan["echo_digest"],
            "echo": list(plan.get("echo") or [])[:12],
            "note_draft": note_draft(False, []).replace(
                "最接近的一版", "简化版（只有示意图框、文字和箭头）"
            ),
        }
    return None
