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


# ------------------------------------------------------------------ 第 3 期：意图 → 求解器的输入

#: 一次最多排几张（与后端的扇出上限同一个数；`MAX_COLUMNS` 以组件为准，这里只取较小的保守值）
MAX_ARRANGE_COLUMNS = 4
#: 求解器回的 `intent.reason` 与本模块的核对码合起来，界面只按这几类各说一句（闭集）
REASON_CLASSES = {
    "group_not_aligned": "group",
    "group_unknown_ref": "shape",
    "group_too_small": "shape",
    "group_overlap": "shape",
    "span_unknown_ref": "span",
    "span_bad": "span",
    "span_too_big": "span",
    "no_fit": "span",
    "bad_shape": "shape",
    "order_unknown_ref": "shape",
    "order_duplicate": "shape",
    "order_missing": "shape",
    "pro_outdated": "outdated",
}


def reason_class(reason: object) -> str:
    """原因码 → 界面说一句话用的类别：`group`（比较的几张排不到同一行 / 列）、`span`（主图跨格放不下）、`outdated`、`shape`（其余）。"""
    return REASON_CLASSES.get(reason, "shape") if isinstance(reason, str) else "shape"


def default_columns(n: int) -> int:
    """没有意图时按几列排（与组件 `_infer_cells` 的缺省思路一致：2 → 2、3 → 3、4 → 2、5–6 → 3、7–8 → 4）。"""
    return {1: 1, 2: 2, 3: 3, 4: 2, 5: 3, 6: 3}.get(n, MAX_ARRANGE_COLUMNS)


def _grouped(seq: list[str], compare: list[list[str]]) -> list[str]:
    """把每个比较组的成员在序列里挪到一起（组出现在它第一个成员的位置，组内保持 `seq` 里的先后）。"""
    out: list[str] = []
    placed: set[str] = set()
    where = {r: g for g in compare for r in g}
    for ref in seq:
        if ref in placed:
            continue
        group = where.get(ref)
        members = [r for r in seq if r in group] if group else [ref]
        out.extend(members)
        placed.update(members)
    return out


def tier1(
    intent: dict | None,
    scope: list[str],
    sizes: dict[str, tuple[float, float]],
    page_w: float,
) -> dict:
    """档 1（组件 pro_api = 1 或没有新能力时）：把意图翻成**目标骨架**——每张图一个按阅读顺序摆好的外框，再交给现有的
    `quicklayout.plan(columns)` 去「按位置认行列」。纯函数、无副作用。

    * `order` 给了就按它排，没给按 `scope` 的先后；比较组的成员排在一起，且尽量落在同一行（不够就加列，仍不行就放弃分组）；
    * `emphasis`（主图跨格）档 1 做不到，记进 `dropped`，界面说一句；
    * 返回 `{"order": [...], "columns": n, "boxes": {ref: [x, y, w, h]}, "dropped": ["emphasis" | "compare"]}`。"""
    intent = intent or {}
    seq = list(intent.get("order") or scope)
    compare = [list(g) for g in intent.get("compare") or []]
    dropped: list[str] = []
    n = len(seq)
    cols = default_columns(n)
    if compare:
        grouped = _grouped(seq, compare)
        placed = None
        for c in range(cols, min(n, MAX_ARRANGE_COLUMNS) + 1):
            if all(
                len({grouped.index(r) // c for r in g}) == 1 for g in compare if len(g) <= c
            ) and all(len(g) <= c for g in compare):
                placed = (grouped, c)
                break
        if placed is None:
            dropped.append("compare")
        else:
            seq, cols = placed
    if intent.get("emphasis"):
        dropped.append("emphasis")
    cols = max(1, min(cols, n))
    cell_w = float(page_w) / cols
    boxes: dict[str, list[float]] = {}
    y = 0.0
    for r0 in range(0, n, cols):
        row = seq[r0 : r0 + cols]
        row_h = max(sizes[ref][1] for ref in row)
        for c, ref in enumerate(row):
            w, h = sizes[ref]
            boxes[ref] = [round(c * cell_w, 3), round(y, 3), float(w), float(h)]
        y += row_h
    return {"order": seq, "columns": cols, "boxes": boxes, "dropped": dropped}


def sidecar_fields(intent: dict | None, n: int) -> dict:
    """档 2（组件 pro_api ≥ 2）：原样带 `order` / `groups` / `span`（面板用组件的短号 p1..pn，调用方已换好）。
    主图跨格只在 ≥ 3 张时给（两张没有「主次格」可言）：≤ 6 张占 1 × 2，更多占 2 × 2；放不下由组件回 `span_too_big` 等原因。"""
    if not intent:
        return {}
    out: dict = {}
    if intent.get("order"):
        out["order"] = list(intent["order"])
    if intent.get("compare"):
        out["groups"] = [list(g) for g in intent["compare"]]
    if intent.get("emphasis") and n >= 3:
        rows, cols = (1, 2) if n <= 6 else (2, 2)
        out["span"] = {"ref": intent["emphasis"], "rows": rows, "cols": cols}
    return out
