"""内置改图助手的确认卡（ADR 0248 §五；纯标准库）：一张冻结的卡、一次用户点击、一次执行。

内置助手的对外动作（生成 / 更新审阅链接、回复审阅者）与写运行环境变量，工具调用时只**建卡**：卡上写的内容与之后执行的
是同一个对象。回答只来自界面的确认端点（`app.py`，只认发起任务的那个页面登录），工具参数里没有任何能代替它的东西。
超时、拒绝、任务取消或结束、内容在等待中变了——一律不执行。

卡只在内存里：刷新页面、切走项目再回来按会话号取回；应用退出即作废（任务进程也随之结束）。
每个任务同一时刻最多一张卡（工具请求本来就是一个一个处理的）。
"""

from __future__ import annotations

import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field

#: 一张卡最多等多久（不计入任务时限，但卡自己有上限）
TIMEOUT_S = 600.0
POLL_S = 0.2

APPROVED = "approved"
DECLINED = "declined"
EXPIRED = "timeout"
CANCELLED = "cancelled"
CHANGED = "changed"
FAILED = "failed"


@dataclass
class Card:
    """`view` = 卡片上写的字（标题里的名字、回复正文、变量名）；`private` = 只给发起登录看的部分（变量值）。

    `needs_preview`：分享卡要界面按此刻的画布交一份出图描述，引擎据此出图冻结；出好之前不能同意。"""

    kind: str  # share | update | reply | env
    view: dict
    private: dict = field(default_factory=dict)
    needs_preview: bool = False
    #: 分享卡：界面只许为这张图出预览（画布对象 id、素材 id、审阅目标）
    figure: dict = field(default_factory=dict)
    id: str = field(default_factory=lambda: "cf_" + secrets.token_urlsafe(12))
    session: str = ""
    project: str = ""
    owner: str | None = ""
    preview: bytes | None = None
    #: 出图结果与它对应的出图描述摘要（`reviewshare.Rendered` / `render_digest`）、线路
    frozen: object = None
    digest: str = ""
    line: str = ""
    outcome: str = ""
    failure: str = ""
    done: threading.Event = field(default_factory=threading.Event)

    def public(self, *, private: bool) -> dict:
        return {
            "id": self.id,
            "session": self.session,
            "kind": self.kind,
            "view": dict(self.view),
            **({"private": dict(self.private)} if private and self.private else {}),
            **({"figure": dict(self.figure)} if self.figure else {}),
            "preview": self.preview is not None,
            "needs_preview": self.needs_preview and self.preview is None,
        }


_LOCK = threading.Lock()
_CARDS: dict[str, Card] = {}  # 会话号 → 正在等的那一张
_WAITED: dict[str, float] = {}  # 会话号 → 已经等过的秒数
_SINCE: dict[str, float] = {}


def current(session: str) -> Card | None:
    with _LOCK:
        card = _CARDS.get(session)
        return card if card is not None and not card.done.is_set() else None


def waited(session: str) -> float:
    """这个任务花在等用户身上的总秒数（含正在等的这一段）：任务时限与无输出提示要扣掉它。"""
    with _LOCK:
        since = _SINCE.get(session)
        return _WAITED.get(session, 0.0) + (time.monotonic() - since if since is not None else 0.0)


def waiting(session: str) -> bool:
    return current(session) is not None


def finish(card: Card, outcome: str, failure: str = "") -> bool:
    """给卡定结局；只有第一个结局算数（两个标签页同时点、点击与超时撞上）。"""
    with _LOCK:
        if card.done.is_set():
            return False
        card.outcome, card.failure = outcome, failure
        card.done.set()
        return True


def ask(
    card: Card,
    *,
    alive: Callable[[], bool],
    notify: Callable[[Card], None],
    timeout: float | None = None,
) -> str:
    """挂出这张卡并一直等到有结局。`alive()` 变 False（任务取消 / 进程结束 / 超时）即按取消收场。"""
    with _LOCK:
        _CARDS[card.session] = card
        _SINCE[card.session] = started = time.monotonic()
    limit = TIMEOUT_S if timeout is None else timeout
    try:
        notify(card)
        while not card.done.wait(POLL_S):
            if not alive():
                finish(card, CANCELLED)
            elif time.monotonic() - started >= limit:
                finish(card, EXPIRED)
        # 同意之后、执行之前任务被取消：仍然不执行
        if card.outcome == APPROVED and not alive():
            card.outcome = CANCELLED
        return card.outcome
    finally:
        with _LOCK:
            _WAITED[card.session] = _WAITED.get(card.session, 0.0) + time.monotonic() - started
            _SINCE.pop(card.session, None)
            if _CARDS.get(card.session) is card:
                del _CARDS[card.session]
        try:
            notify(card)
        except Exception:  # noqa: BLE001 —— 通知界面收卡失败不影响结局
            pass


def forget(session: str) -> None:
    with _LOCK:
        _WAITED.pop(session, None)
