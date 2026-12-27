"""审图时查方向标记和连线在局部底色上是否看得见。只读已经落地的毫米几何。

给端型量整个包围框。线杆在回缩后沿弧长取样，不从包围框中心或色板推测位置。
只报告可定位的明显问题。无方向的排线、高光、结构轮廓不参与，也不重画端型。
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from typing import NamedTuple

from . import mechcheck, palettecolor, scenecurves, vectorgeom

Point = tuple[float, float]
Box = tuple[float, float, float, float]
# 由审图层序返回。None 表示被盖住，空元组表示底色不确定，其余为底色的上下界。
Backdrop = Callable[[int, Box], tuple[str, ...] | None]
_MARKS = ("triangle", "stealth", "open", "bar")
_HIDDEN = "被后画的图形遮住"
_FAINT = "和底色对比度过低"


class Notice(NamedTuple):
    """同一对象移动、重新分配 id 后，仍按可读名称链、端型位置和问题类型核对。"""

    index: int
    source: tuple[str, ...]
    part: str
    hidden: bool
    message: str


class _Mark(NamedTuple):
    label: str
    bounds: Box
    reason: str = ""


def _bounds(sub: dict, margin: float) -> Box:
    xs, ys = zip(*(node["p"] for node in sub["nodes"]))
    return min(xs) - margin, min(ys) - margin, max(xs) + margin, max(ys) + margin


def _marks(parts: dict, heads: tuple[str, str], half: float) -> Iterator[_Mark]:
    """stroke_parts 保留实际切向、端型大小档及旋转。开放子路径按终点、起点出帽。"""
    fills = iter(parts["head_fills"])
    strokes = iter(parts["head_strokes"])
    start, end = heads
    for sub in parts["strokes"]:
        if sub["closed"]:
            continue
        for side, kind in (("终点", end), ("起点", start)):
            if kind == "none":
                continue
            if kind in ("bar", "open"):
                bundle = next(strokes, None)
                if not bundle:
                    return
                bounds = _bounds(bundle[0][0], half)
            else:
                cap = next(fills, None)
                if not cap:
                    return
                bounds = _bounds(cap, 0)
            # 圆点、菱形也可能干扰别的箭头的底色，但不审它们自己的方向。
            label = side + ("端横线" if kind == "bar" else "箭头") if kind in _MARKS else ""
            yield _Mark(label, bounds)


def _samples(sub: dict, half: float) -> Iterator[Box]:
    """在一笔实线的中间取五处。保留线宽，避开过短的线和端型接缝。"""
    line = scenecurves.flatten(sub)
    length = scenecurves.line_length(line)
    if length < max(2, 10 * half):
        return
    passed = 0.0
    step = length / 5
    taken = 0
    for a, b in zip(line, line[1:]):
        width = math.dist(a, b)
        if not width:
            continue
        while taken < 5 and (target := step * (taken + 0.5)) <= passed + width:
            t = (target - passed) / width
            x, y = (p + (q - p) * t for p, q in zip(a, b))
            yield x - half, y - half, x + half, y + half
            taken += 1
        passed += width


def _mix(ink: str, plain: str, alpha: float) -> str | None:
    """只用于不透明的单色底。按默认 sRGB 合成，不把渐变底的端色当作实际落点。"""
    a, b = palettecolor.hex_to_rgb01(ink), palettecolor.hex_to_rgb01(plain)
    if a is None or b is None:
        return None
    return "#" + "".join(f"{round((x * alpha + y * (1 - alpha)) * 255):02x}" for x, y in zip(a, b))


@dataclass
class _Check:
    index: int
    ink: str
    alpha: float
    background: Backdrop
    threshold: float

    def at(self, box: Box) -> str | None:
        colors = self.background(self.index, box)
        if colors is None:
            return _HIDDEN
        if not colors:
            return None
        ink = self.ink
        if self.alpha < 1:
            if len(colors) != 1 or not (ink := _mix(ink, colors[0], self.alpha)):
                return None
        if all(
            palettecolor.hex_to_rgb01(color) is not None
            and palettecolor.contrast_ratio(ink, color) < self.threshold
            for color in colors
        ):
            return _FAINT
        return None

    def shaft(self, sub: dict, half: float) -> _Mark | None:
        if sub["closed"]:
            return None
        first = None
        center = None
        for i, region in enumerate(_samples(sub, half)):
            issue = self.at(region)
            if not issue or (first and first != issue):
                return None
            first = issue
            if i == 2:
                center = region
        return _Mark("线杆多处", center, first) if center and first else None


def _geometry(obj: dict) -> dict | None:
    path = vectorgeom.to_path_object(obj) if obj["type"] == "arrow" else obj
    if not path:
        return None
    # 虚线只审独立的端型。不展开可能很长的虚线，也不把间隔当成线段。
    return vectorgeom.stroke_parts({**path, "dash": "solid", "dashPattern": None})


class Trace(NamedTuple):
    caps: tuple[_Mark, ...]
    strokes: list[dict]
    half: float


def trace(obj: dict) -> Trace | None:
    """与画布同一套几何。供本线自查和相邻箭头查遮挡共用。"""
    if obj.get("type") not in ("arrow", "path") or obj.get("stroke") is False:
        return None
    heads = vectorgeom.arrow_heads(obj)
    if heads == ("none", "none") or obj.get("strokeOpacity") == 0 or not (parts := _geometry(obj)):
        return None
    half = max(0.05, float(obj["strokePt"])) * vectorgeom.MM_PER_PT / 2
    return Trace(tuple(_marks(parts, heads, half)), parts["strokes"], half)


def _problems(
    index: int, obj: dict, line: Trace, background: Backdrop, threshold: float
) -> Iterator[_Mark]:
    color = obj.get("color")
    if obj.get("strokeGradient") or palettecolor.hex_to_rgb01(color) is None:
        return
    alpha = math.prod(float(obj[k]) for k in ("strokeOpacity", "opacity") if obj.get(k) is not None)
    if alpha <= 0 or not any(cap.label for cap in line.caps):
        return
    proof = _Check(index, color, alpha, background, threshold)
    for cap in line.caps:
        if cap.label and (issue := proof.at(cap.bounds)):
            yield _Mark(cap.label, cap.bounds, issue)
    if not mechcheck.is_dashed(obj):
        for sub in line.strokes:
            if issue := proof.shaft(sub, line.half):
                yield issue


def _names(obj: dict) -> tuple[str, ...]:
    path = obj.get("groupPath") or ([obj["groupId"]] if obj.get("groupId") else [])
    if obj.get("groupId"):
        # 落图后的 groupPath 是内部 id，不显示、不用于跨版比较。
        path = [(obj.get("groupNames") or {}).get(key) for key in path]
    return tuple(name for name in (*path, obj.get("name")) if isinstance(name, str) and name)


def review(
    objects: Iterable[tuple[int, dict, Trace]], background: Backdrop, threshold: float
) -> list[Notice]:
    """保留两个端和杆的判定。每条线按遮挡优先、端型其次的顺序排列，供展示时取首条。"""
    notes = []
    for index, obj, line in objects:
        marks = _problems(index, obj, line, background, threshold)
        for mark in sorted(marks, key=lambda m: m.reason != _HIDDEN):
            names = _names(obj)
            x, y, right, bottom = mark.bounds
            where = f"({(x + right) / 2:.1f}, {(y + bottom) / 2:.1f}) mm"
            lead = f"「{names[-1][:50]}」" if names else ""
            text = f"{lead}{where} 附近的{mark.label}{mark.reason}"
            notes.append(Notice(index, names, mark.label, mark.reason == _HIDDEN, text))
    return notes
