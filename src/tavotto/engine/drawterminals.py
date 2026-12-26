"""原生连线上的端点。只读作者画出的几何，不从颜色、线型或文字推断科学含义。"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from . import drawclean, vectorgeom

# 比这短的单笔可能是模型自己画的 V 形尖端或端横线。
HEAD_MM = 8.0
_TIPS = frozenset(("triangle", "open", "stealth"))

Point = tuple[float, float]
Line = tuple[Point, Point]


@dataclass
class Terminals:
    """按落地位置记录。`directed` 和 `stopped` 均为 (尾, 有标记的一端)。

    同一编号可分段画，中间给标注让位。所有可用端点都参与邻近检查，
    但只有无歧义的图元才能拿来断言缺少某种标记。
    """

    directed: list[Line] = field(default_factory=list)
    double: list[Line] = field(default_factory=list)
    stopped: list[Line] = field(default_factory=list)
    points: list[Point] = field(default_factory=list)
    certain: bool = True


def _stop(shaft: Line, bar: Line) -> Line | None:
    """短横线要在长线一端居中、近似垂直。只认两条直线，不把拐角、穿越或弧线当 T。"""
    length, width = math.dist(*shaft), math.dist(*bar)
    if width < 1.0 or width > HEAD_MM or length < 2 * width:
        return None
    (x, y), (u, v) = shaft
    (a, b), (c, d) = bar
    # 与法向偏差不超过 10°。中心容差容纳绘制时的小数取舍，不及短横线的 1/8。
    if abs((x - u) * (a - c) + (y - v) * (b - d)) > 0.174 * length * width:
        return None
    mid = ((a + c) / 2, (b + d) / 2)
    for tail, tip in (shaft, shaft[::-1]):
        if math.dist(mid, tip) <= min(0.35, width / 8):
            return tail, tip
    return None


def _barb(nodes: list[dict]) -> tuple[bool | None, Point]:
    """折线末端那一小笔是不是半个箭头头（⇌ 常这样画）→ `(True 是 / None 拿不准 / False 不是, 尖)`。

    是：末段直、不超过 `HEAD_MM`、从折点往回斜 10°–60°，前面的线至少有它两倍长。直角拐弯是走线，不算。"""
    end, tip = nodes[-1]["p"], nodes[-2]["p"]
    back = math.dist(tip, end)
    if len(nodes) < 3 or not 0.5 <= back <= HEAD_MM:
        return False, end
    bent = tuple(nodes[-2].get("in") or tip)
    before = bent if math.dist(bent, tip) > 1e-3 else nodes[-3]["p"]
    run = math.dist(before, tip)
    if run <= 1e-3:
        return None, tip
    cos = sum((end[k] - tip[k]) * (before[k] - tip[k]) for k in (0, 1)) / (back * run)
    fold = math.degrees(math.acos(max(-1.0, min(1.0, cos))))
    if fold > 75:
        return False, end
    straight = all(
        math.dist(n.get(side) or n["p"], n["p"]) <= 1e-3
        for n, side in ((nodes[-2], "out"), (nodes[-1], "in"))
    )
    shaft = sum(math.dist(a["p"], b["p"]) for a, b in zip(nodes[:-1], nodes[1:-1]))
    # 别处还有折回的尖角 = 锯齿、波浪线之类，不认成箭头头
    sharp = any(
        (b["p"][0] - a["p"][0]) * (c["p"][0] - b["p"][0])
        + (b["p"][1] - a["p"][1]) * (c["p"][1] - b["p"][1])
        < -1e-6
        for a, b, c in zip(nodes[:-3], nodes[1:-2], nodes[2:-1])
    )
    sure = straight and not sharp and 10 <= fold <= 60 and shaft >= 2 * back
    return (True if sure else None), tip


def _reversed(nodes: list[dict]) -> list[dict]:
    return [
        {"p": n["p"], "in": n.get("out") or n["p"], "out": n.get("in") or n["p"]}
        for n in reversed(nodes)
    ]


def _half_arrow(obj: dict) -> tuple[bool | None, Line | None]:
    """一根单笔折线带不带半个箭头头 → `(True, (尾, 尖))`、`(None, None)` 拿不准、`(False, None)`。"""
    if obj.get("type") != "path":
        return False, None
    nodes = vectorgeom.path_to_mm(obj)[0]["nodes"]
    (at_end, tip), (at_start, other) = _barb(nodes), _barb(_reversed(nodes))
    if at_end is False and at_start is False:
        return False, None
    if at_end and at_start is False:
        return True, (tuple(nodes[0]["p"]), tuple(tip))
    if at_start and at_end is False:
        return True, (tuple(nodes[-1]["p"]), tuple(other))
    return None, None


def _hand_drawn(lines: list[tuple[dict, Line]]) -> Line | None:
    if len(lines) != 2:
        return None
    (a, shaft), (b, bar) = sorted(lines, key=lambda pair: -math.dist(*pair[1]))
    if a.get("type") != "arrow" or b.get("type") != "arrow":
        return None
    if a.get("color") != b.get("color") or b.get("dashPattern"):
        return None
    return _stop(shaft, bar)


def measure(objects: list[dict]) -> Terminals:
    """单向箭头、双尖、原生或手绘的端横线和无标记线。闭合路径、点、菱形保留未知。"""
    seen = Terminals()
    plain: list[tuple[dict, Line]] = []
    for obj in objects:
        if obj.get("type") == "text":
            continue
        ends = drawclean.line_ends(obj)
        if not ends or obj.get("strokeOpacity") == 0 or obj.get("opacity") == 0:
            seen.certain = False
            continue
        start, end = (obj.get(f"head{side}") or "none" for side in ("Start", "End"))
        half, arrow = _half_arrow(obj) if start == end == "none" else (False, None)
        seen.points.extend(arrow or ends)
        if half:
            seen.directed.append(arrow)
        elif half is None:
            seen.certain = False
        elif start == end == "none":
            plain.append((obj, ends))
        elif start in _TIPS and end in _TIPS:
            seen.double.append(ends)
        elif start != "none" and end != "none":
            seen.certain = False
        else:
            tail_tip = ends if end != "none" else ends[::-1]
            mark = end if end != "none" else start
            if mark in _TIPS:
                seen.directed.append(tail_tip)
            elif mark == "bar":
                seen.stopped.append(tail_tip)
            else:
                seen.certain = False

    if not seen.points:
        seen.certain = False
    if stop := _hand_drawn(plain):
        seen.stopped.append(stop)
    elif any(math.dist(*pair) <= HEAD_MM for _, pair in plain):
        seen.certain = False
    return seen
