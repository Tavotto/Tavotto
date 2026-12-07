"""排版意图的结构与核对（ADR 0235 §五；ADR 0199 §十三 的 `order` / `compare` / `emphasis` 加必填的 `rationale`）。

**纯函数、无副作用**：模型（或插件里的 Agent）只给意图——谁先谁后、谁和谁比、谁是主结果、为什么——**不给坐标**；求解器（第 3 期起）
只落实通过核对的意图。核对规则的唯一出处就是这里（桌面、插件、离线评测共用）：

* `order`：范围内每张图**恰好出现一次**（给了就必须给全）；
* `compare`：每组 ≥ 2 张、各组**不相交**、成员都在范围内；
* `emphasis`：范围内的一张（可缺省 / null）；
* `rationale`：必填、非空字符串（≤ `MAX_RATIONALE_CHARS`）；
* 引用必须在范围内，形状不对的一律不收。

**任一条不过，整份意图丢弃**（不部分采纳：部分采纳的意图和用户读到的理由对不上），退回「按位置排」并给一个闭集原因码说明。
"""

from __future__ import annotations

MAX_RATIONALE_CHARS = 200
MAX_COMPARE_GROUPS = 8

#: 丢弃原因（闭集；前端 / 插件据此说一句话，不回显模型的原文）
REASONS = (
    "intent_bad_shape",
    "intent_unknown_ref",
    "intent_order_incomplete",
    "intent_compare_invalid",
    "intent_emphasis_invalid",
    "intent_no_rationale",
)


def _clean_text(value: object, limit: int) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join("".join(c if c.isprintable() else " " for c in value).split())[:limit]


def check(intent: object, scope: list[str] | tuple[str, ...]) -> tuple[dict | None, str | None]:
    """意图 + 范围内的短号（`["P1", "P2", …]`）→ `(规整后的意图, None)`；不过 → `(None, 原因码)`。

    规整：`order` 缺省 = 不指定（空列表）；`compare` 缺省 = 空；`emphasis` 缺省 = None。**三项都空也算合法**（只有理由）——
    没有可落实的东西，求解时就是「按位置排」。"""
    if intent is None:
        return None, None
    if not isinstance(intent, dict):
        return None, "intent_bad_shape"
    known = set(scope)
    allowed = {"order", "compare", "emphasis", "rationale"}
    if set(intent) - allowed:
        return None, "intent_bad_shape"
    rationale = _clean_text(intent.get("rationale"), MAX_RATIONALE_CHARS)
    if "rationale" in intent and not isinstance(intent["rationale"], str):
        return None, "intent_bad_shape"
    order = intent.get("order", [])
    compare = intent.get("compare", [])
    emphasis = intent.get("emphasis")
    if not isinstance(order, list) or not isinstance(compare, list):
        return None, "intent_bad_shape"
    if not all(isinstance(x, str) for x in order):
        return None, "intent_bad_shape"
    if not all(isinstance(g, list) and all(isinstance(x, str) for x in g) for g in compare):
        return None, "intent_bad_shape"
    if emphasis is not None and not isinstance(emphasis, str):
        return None, "intent_bad_shape"
    if any(r not in known for r in [*order, *(x for g in compare for x in g)]):
        return None, "intent_unknown_ref"
    if emphasis is not None and emphasis not in known:
        return None, "intent_emphasis_invalid"
    if order and sorted(order) != sorted(known):
        return None, "intent_order_incomplete"  # 缺了 / 重复了 / 多了
    if len(compare) > MAX_COMPARE_GROUPS:
        return None, "intent_compare_invalid"
    members = [x for g in compare for x in g]
    if any(len(g) < 2 or len(set(g)) != len(g) for g in compare) or len(members) != len(
        set(members)
    ):
        return None, "intent_compare_invalid"
    if not rationale:
        return None, "intent_no_rationale"
    return (
        {
            "order": list(order),
            "compare": [list(g) for g in compare],
            "emphasis": emphasis,
            "rationale": rationale,
        },
        None,
    )
