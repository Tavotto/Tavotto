"""组名下面那一行数字：是各组共用的水平（时间点、剂量），还是第一轮观测（ADR 0178 修订 2026-12-25 三）。

两组的首轮测量可以恰好相同，所以「各组写着同一串递增的数」只说明**可能**是水平。这里另看四条互相独立的证据；说不准就回 `unsure`，由用户指认，
不许悄悄删掉一轮观测，也不许把水平画成测量值。纯标准库，不引用 `ai_data_figure`（那边引用它）。"""

from __future__ import annotations

import math
import re
from collections.abc import Sequence

#: 组名里写明下面是时间 / 剂量 / 浓度 / 温度
_FACTOR = re.compile(
    r"[(（\[]\s*(?:h|hr|hrs|hours?|hpi|dpi|min|mins|minutes?|s|sec|seconds?|d|days?|wk|weeks?|months?|°c|℃|[nµμu]m|mm|[nµμu]?g/ml|mg/kg|[小]?时|分钟?|秒|[天周月年])\s*[)）\]]"
    r"|(?<![a-z])(?:time|dose|dosage|concentration|temperature|hours?|days?|weeks?)(?![a-z])|时间|剂量|浓度|温度",
    re.I,
)
#: 「mm」「nm」「um」是长度，多半是测量值自己的单位，不算水平
_LENGTH = re.compile(r"[(（\[]\s*(?:mm|nm|[uµμ]m)\s*[)）\]]")
#: 1-2-5、1-3-10 一类按倍数取的水平
_ROUND = (1.0, 2.0, 2.5, 3.0, 5.0)


def _ladder(levels: Sequence[float]) -> bool:
    """等差、等比，或 1-2-5 / 1-3-10 一类取整的水平。开头的 0（对照）不参与等比。少于三个数看不出规律。"""
    if len(levels) < 3:
        return False
    steps = [b - a for a, b in zip(levels, levels[1:])]
    if all(math.isclose(d, steps[0], rel_tol=1e-6) for d in steps):
        return True
    vals = [v for v in levels if v]
    if len(vals) < 3 or min(vals) < 0:
        return False
    ratios = [b / a for a, b in zip(vals, vals[1:])]
    if all(math.isclose(r, ratios[0], rel_tol=1e-6) for r in ratios):
        return True
    return all(
        any(
            math.isclose(v / 10 ** math.floor(math.log10(v) + 1e-9), m, rel_tol=1e-6)
            for m in _ROUND
        )
        for v in vals
    )


def judge(names: Sequence[str], levels: Sequence[float], body: Sequence[float]) -> str:
    """`header`（水平）/ `data`（第一轮观测）/ `unsure`。`names` 是组名，`levels` 是各组共有的那一串数，`body` 是它下面全部的数。

    证据：① 大半的数落在测量值的范围之外；② 组名写明了时间、剂量一类；③ 一边全是整数、另一边多是小数；④ 数取得有规律。
    ① 或 ② 至少有一条、合计两条以上才算水平；一条都没有就是观测；其余说不准。③ ④ 不能单独定：Excel 会去掉 `2.0` 的小数，观测也可能碰巧等差。"""
    if not body:
        return "unsure"
    low, high = min(body), max(body)
    real = [v for v in levels if v]
    outside = sum(1 for v in real if not low <= v <= high) * 2 > len(real)
    said = any(_FACTOR.search(n) and not _LENGTH.search(n) for n in names)
    whole = sum(1 for v in body if float(v).is_integer()) / len(body)
    if all(float(v).is_integer() for v in levels):
        written = whole < 0.5
    else:
        written = whole > 0.95
    total = sum((outside, said, written, _ladder(levels)))
    if (outside or said) and total >= 2:
        return "header"
    return "data" if total == 0 else "unsure"
