"""那句话里「明说了什么」的判定（不引用别的 `ai_data_*` 模块：`ai_data_recipe` 与 `ai_data_purpose` 都从这里取，避免两者互相 import）。

否定与「是否」：同一分句里、这个词之前带「不用 / 不要 / 没必要 / 是否 / not / without……」的不算明说。
"""

from __future__ import annotations

import re

_SAID_NOT = re.compile(
    r"不(?:用|要|想|需|必|看|画)|没(?:有|必要)|(?<!分)别(?:看|画|用)|勿|无[需须]|是否|\b(?:no|not|without)\b|n['’]t\b",
    re.I,
)
_CLAUSE = re.compile(r"[，,。.;；!！?？\n]")


#: 「看占比」的明说（ADR 0178 修订 2026-12-15，维护者裁决）：只在话里出现这些词时，才把计数换算成占比画（`ai_data_recipe.share_default`）。
#: 不是 `PURPOSES` 里的一项（不加界面选项），只给规则当闸门。
_SAID_SHARE = re.compile(
    r"占比|所占|比例|构成|组成|\bproportions?\b|\bshares?\b|\bfractions?\b|\bcompositions?\b",
    re.I,
)


def said_share(hint: str | None) -> bool:
    """那句话里明说要看占比 / 构成（否定与「是否」的判法同 `said_purpose`）。"""
    if not isinstance(hint, str):
        return False
    for m in _SAID_SHARE.finditer(hint):
        before = _CLAUSE.split(hint[: m.start()])[-1]
        if not _SAID_NOT.search(before):
            return True
    return False


#: 「画热图」的明说（ADR 0178 修订 2026-12-15，维护者裁决）：只决定热图这张备选排不排第一（`ai_data_recipe._with_heatmap`），不是看图目的。
_SAID_HEATMAP = re.compile(r"热图|热力图|heat[\s-]{0,3}maps?|矩阵|\bmatri(?:x|ces)\b", re.I)


def said_heatmap(hint: str | None) -> bool:
    """那句话里明说要热图 / 矩阵（否定与「是否」的判法同 `said_share`）。"""
    if not isinstance(hint, str):
        return False
    for m in _SAID_HEATMAP.finditer(hint):
        before = _CLAUSE.split(hint[: m.start()])[-1]
        if not _SAID_NOT.search(before):
            return True
    return False
