"""读不成的表：列出几种表头读法，打分挑一种（ADR 0247 修订 2026-12-25「候选读法」）。

只在原来的读法全部失败之后才问，读得成的表不经过这里。不认具体写法，只看通用的几件事：下面各列的类型稳不稳、上面几行能不能给每一列起名字；
数值列的数一个都不许落在表头里或表头以上。结果与 `ai_data_figure.xlsx_layers` 同一个形状（第一层行号、层数、列名、删掉的列），父进程定一次、脚本照抄。

本模块不引用 `ai_data_figure`（那边引用它）：格子是不是数由调用方传进来。"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

#: 表头最多几层；表头上面最多跳过几行（标题、图号、说明）
MAX_DEPTH = 3
MAX_SKIP = 8
#: 最左边没有名字的标签列最多几列
MAX_LABELS = 3
#: 一列里的非空格至少这么大比例是数，才算数值列
NUMERIC_SHARE = 0.8
#: 最好的一种低于这个分数、或与意思不同的次好一种差不到这么多 = 说不准，不读
MIN_SCORE = 0.75
MIN_MARGIN = 0.05


@dataclass(frozen=True)
class Reading:
    """一种读法。`start` / `depth` 是记录下标（不是工作表行号）；`names` 是留下的各列的名字，`drop` 是整列为空的列。"""

    start: int
    depth: int
    names: tuple[str, ...]
    drop: tuple[int, ...]
    score: float


def _share(part: int, whole: int) -> float:
    return part / whole if whole else 0.0


def _spread(row: list[str], spans: Sequence[tuple[int, int]], drop: frozenset[int]) -> list[str]:
    """组名铺满它横向合并的那几格。"""
    out = list(row)
    for c1, c2 in spans:
        if c1 < len(row) and row[c1]:
            for j in range(c1 + 1, min(c2, len(row) - 1) + 1):
                if j not in drop:
                    out[j] = out[j] or row[c1]
    return out


def _carry(row: list[str], below: list[str], drop: frozenset[int]) -> list[str]:
    """没有合并信息的上一层：空着的格子接左边的组名，要求下一层这一格与组名那一格都有名字；只有一格有字的是标题，不接。"""
    out = list(row)
    if sum(1 for c in row if c) < 2:
        return out
    anchor: int | None = None
    for j, cell in enumerate(row):
        if j in drop or not below[j]:
            anchor = None
        elif cell:
            anchor = j
        elif anchor is not None:
            out[j] = row[anchor]
    return out


def _read(rows, spans, start, depth, is_num, sep) -> Reading | None:
    head, body = rows[start : start + depth], rows[start + depth :]
    width = len(rows[0])
    drop = frozenset(j for j in range(width) if not any(r[j] for r in head + body))
    cols = [j for j in range(width) if j not in drop]
    cells = {j: [r[j] for r in body if r[j]] for j in cols}
    if len(body) < 2 or any(not cells[j] for j in cols):
        return None  # 有名字没有数据的列：多半是说明，不替用户丢
    share = {j: _share(sum(map(is_num, cells[j])), len(cells[j])) for j in cols}
    values = [j for j in cols if share[j] >= NUMERIC_SHARE]
    if not values:
        return None
    layers = [_spread(r, spans.get(start + i, ()), drop) for i, r in enumerate(head)]
    for i in range(depth - 1):
        if not spans.get(start + i):
            layers[i] = _carry(layers[i], layers[-1], drop)
    names: list[str] = []
    for j in cols:
        parts: list[str] = []
        for layer in layers:
            if layer[j] and (not parts or parts[-1] != layer[j]):
                parts.append(layer[j])
        names.append(sep.join(parts))
    # 没有名字的只许是最左边连着的几列标签（`n = 1`、`sub01`）：每行都写着字；没有名字的数值列、或别处空着 = 不猜
    blank = [i for i, n in enumerate(names) if not n]
    if blank != list(range(len(blank))) or len(blank) > MAX_LABELS:
        return None
    if any(share[cols[i]] > 0 or len(cells[cols[i]]) < len(body) for i in blank):
        return None
    for i in blank:
        names[i] = f"col{i + 1}"
    if len(set(names)) != len(names):
        return None
    # 硬约束，不参与打分：数值列的表头里、表头以上都不许有数。那是被吞掉的观测（纯数字的剂量 / 年份表头由原来的读法管）
    if any(r[j] and is_num(r[j]) for r in rows[: start + depth] for j in values):
        return None
    # 特征都在 0–1 之间，越大越好
    first = body[0]
    steady = sum(share[j] for j in values) / len(values)
    opens = _share(sum(1 for j in values if first[j] and is_num(first[j])), len(values))
    # 每一层都在给列起名字：整行只有一格、又没有铺开的是标题
    naming = [x for x in layers if len(values) == 1 or sum(1 for j in values if x[j]) >= 2]
    score = (2 * steady + opens + _share(len(naming), depth)) / 4
    return Reading(start, depth, tuple(names), tuple(sorted(drop)), score)


def candidates(
    rows: Sequence[Sequence[str]],
    spans: dict[int, list[tuple[int, int]]],
    is_num: Callable[[str], bool],
    sep: str,
    *,
    start: int | None = None,
) -> list[Reading]:
    """各种读法，好的在前。`rows` 是去掉全空行之后的格子（文字），`spans` 是各条记录横向合并的列范围；`start` 给了 = 只看从这一条起的。"""
    width = max((len(r) for r in rows), default=0)
    grid = [[c.strip() for c in r] + [""] * (width - len(r)) for r in rows]
    if len(grid) < 3 or width < 2:
        return []
    starts = range(min(MAX_SKIP + 1, len(grid) - 2)) if start is None else (start,)
    found = [
        got
        for s in starts
        for d in range(1, MAX_DEPTH + 1)
        if s + d < len(grid) and (got := _read(grid, spans, s, d, is_num, sep)) is not None
    ]
    return sorted(found, key=lambda r: (-r.score, r.start, r.depth))


def best(found: Sequence[Reading]) -> Reading | None:
    """够好、而且明显好过**数据从别处开始**的读法，才用它；只差标题算不算一层的几种，取表头层数多的那种（名字更全）。"""
    if not found or found[0].score < MIN_SCORE:
        return None
    top = found[0]
    body = top.start + top.depth
    rivals = [r for r in found if r.start + r.depth != body]
    if rivals and top.score - rivals[0].score < MIN_MARGIN:
        return None
    same = [r for r in found if r.start + r.depth == body and top.score - r.score < 1e-9]
    return max(same, key=lambda r: r.depth)
