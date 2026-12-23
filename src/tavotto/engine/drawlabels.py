"""给示意图里压着东西的文字另找空处（ADR 0223 修订 2026-12-23）。

只看画面上每样东西实际占的地方，不管它是什么。坐标是页面毫米、y 向下；纯标准库。"""

from __future__ import annotations

import math

#: 离目标由近到远试这几档（mm）；到 `LEAD_MM` 以外要加一条引线
STEPS = (0.8, 2.0, 4.0, 7.0, 11.0, 16.0)
LEAD_MM = 4.5
#: 比这还短的引线只是一个小黑点，不画（mm）
STUB_MM = 1.6
#: 文字四周留的空（mm）
PAD = 0.4

#: `taken` 里权重到这个数的是文字
WORDS = 4.0

Box = list[float]


def overlap(a: Box, b: Box) -> float:
    w = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
    h = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
    return w * h if w > 0 and h > 0 else 0.0


def apart(a: Box, b: Box) -> float:
    dx = max(a[0] - b[0] - b[2], b[0] - a[0] - a[2], 0.0)
    dy = max(a[1] - b[1] - b[3], b[1] - a[1] - a[3], 0.0)
    return math.hypot(dx, dy)


def solid(o: dict) -> list[Box]:
    """一个对象占的地方：填色的、文字是外框；只有线条的沿线取一串小方块（外框里大片是空的）。"""
    x, y, w, h = o["x"], o["y"], o["w"], o["h"]
    if o["type"] == "arrow":
        a, b = (
            (x + o[k].get("rx", 0.0) * w, y + o[k].get("ry", 0.0) * h) for k in ("start", "end")
        )
        return _dots([a, b])
    if o["type"] == "path" and o.get("fill") in (None, "none"):
        out: list[Box] = []
        for sub in o.get("subpaths") or []:
            nodes = sub.get("nodes") or []
            pairs = list(zip(nodes, nodes[1:]))
            if sub.get("closed") and len(nodes) > 1:
                pairs.append((nodes[-1], nodes[0]))
            for m, n in pairs:
                p, q = m["p"], n["p"]
                c, d = m.get("out") or p, n.get("in") or q
                line = []
                for k in range(9):
                    t = k / 8
                    u = 1 - t
                    line.append(
                        tuple(
                            (x, y)[i]
                            + (w, h)[i]
                            * (
                                u**3 * p[i]
                                + 3 * u * u * t * c[i]
                                + 3 * u * t * t * d[i]
                                + t**3 * q[i]
                            )
                            for i in (0, 1)
                        )
                    )
                out += _dots(line)
        return out
    if o["type"] == "shape" and o.get("fill") in (None, "none"):
        if not o.get("strokePt") or o.get("stroke") is False:
            return []
        c = [(x, y), (x + w, y), (x + w, y + h), (x, y + h), (x, y)]
        return _dots(c)
    return [[x, y, w, h]]


def _dots(line: list) -> list[Box]:
    out = []
    for a, b in zip(line, line[1:]):
        n = max(1, math.ceil(math.dist(a, b)))
        for k in range(n + 1):
            out.append(
                [a[0] + (b[0] - a[0]) * k / n - 0.4, a[1] + (b[1] - a[1]) * k / n - 0.4, 0.8, 0.8]
            )
    return out


def holds(a: Box, b: Box) -> bool:
    return (
        a[0] <= b[0] + 0.1
        and a[1] <= b[1] + 0.1
        and a[0] + a[2] >= b[0] + b[2] - 0.1
        and a[1] + a[3] >= b[1] + b[3] - 0.1
    )


def unclear(word: Box, own: Box, others: list[Box]) -> bool:
    """这个名字读者会不会认错主人：离别的东西比离自己的还近（或一样近）。两者都在里面的大背景不算。"""
    if holds(own, word):
        return False
    d = apart(word, own)
    return any(apart(word, r) <= d + 0.3 for r in others if not (holds(r, word) and holds(r, own)))


def lead(box: Box, near: Box) -> tuple[list[float], list[float]]:
    """引线的两头：`(文字框上的一点, 目标上的一点)`。"""
    c = [box[k] + box[k + 2] / 2 for k in (0, 1)]
    tip = [min(max(c[k], near[k]), near[k] + near[k + 2]) for k in (0, 1)]
    return [min(max(tip[k], box[k]), box[k] + box[k + 2]) for k in (0, 1)], tip


def seat(
    targets: list[Box],
    sizes: list[tuple[float, float]],
    taken: list[tuple[Box, float]],
    area: Box,
    inside: bool = False,
    rivals: list[Box] | tuple = (),
) -> tuple[Box, int, Box, float]:
    """→ `(文字框, 用第几种折行, 贴着的目标, 离多远)`。`taken` 是 `(占的地方, 权重)`；`inside` = 目标里面放得下时可以写在里面；
    `rivals` 是别的、也可能被当成主人的东西：离它们比离目标还近的位置尽量不用。"""
    best: tuple | None = None
    words = [r for r, k in taken if k >= WORDS]
    for n, (w, h) in enumerate(sizes):
        for order, b in enumerate(targets):
            spots = []
            if inside and w + 2 <= b[2] and h + 1 <= b[3]:
                spots.append((0.0, b[0] + (b[2] - w) / 2, b[1] + (b[3] - h) / 2))
            for gap in STEPS:
                left, mid, right = b[0], b[0] + (b[2] - w) / 2, b[0] + b[2] - w
                top, half, low = b[1], b[1] + (b[3] - h) / 2, b[1] + b[3] - h
                for y in (b[1] - gap - h, b[1] + b[3] + gap):
                    spots += [(gap, x, y) for x in (mid, left, right)]
                for x in (b[0] + b[2] + gap, b[0] - gap - w):
                    spots += [(gap, x, y) for y in (half, top, low)]
            for rank, (gap, x, y) in enumerate(spots):
                box = [x - PAD, y - PAD, w + 2 * PAD, h + 2 * PAD]
                out = box[2] * box[3] - overlap(box, area)
                hit = sum(overlap(box, r) * k for r, k in taken)
                if gap == 0.0:  # 写在目标里面：目标自己不算挡着
                    hit -= overlap(box, b)
                score = 5 * out + max(hit, 0.0) + 0.25 * gap + 0.3 * order + 0.01 * (rank % 12)
                if any(apart(box, r) < apart(box, b) + 0.5 for r in rivals):
                    score += 3.0
                if gap > LEAD_MM and any(
                    overlap(d, r) for d in _dots(list(lead([x, y, w, h], b))) for r in words
                ):  # 引线会从别的字上划过去
                    score += 4.0
                if gap > LEAD_MM:  # 引线穿过的东西越多越难认
                    line = _dots(list(lead([x, y, w, h], b)))
                    score += 0.2 * sum(
                        any(k >= 1.0 and overlap(d, r) for r, k in taken)
                        for d in line
                        if not overlap(d, b)
                    )
                if best is None or score < best[0] - 1e-9:
                    best = (score, [x, y, w, h], n, b, gap)
    assert best is not None
    return best[1:]
