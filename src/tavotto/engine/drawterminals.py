"""原生连线上的端点。只读作者画出的几何，不从颜色、线型或文字推断科学含义。"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from . import drawclean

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
        seen.points.extend(ends)
        start, end = (obj.get(f"head{side}") or "none" for side in ("Start", "End"))
        if start == end == "none":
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
