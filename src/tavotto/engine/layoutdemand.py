"""一键排版的可读空间估计。只读已量好的图，不打开源文件、不复画。

只比较能分开的图形、可见走势和读数，不推断论文的主结论。1 到 5 是粗档，
供自动选宽和比较同页的图使用，不是重要性评分。没有依据时保留原算法。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from . import interference


def _count(n, thresholds):
    return 1 + sum(n >= step for step in thresholds)


def _value(el, prop):
    return next((p.get("value") for p in el.get("editable") or () if p.get("prop") == prop), None)


def _hidden(el):
    if not interference.is_visible(el) or _value(el, "alpha") == 0:
        return True
    if el["role"] == "line":
        marker = _value(el, "marker")
        if marker in (None, "", "None", " ") or _value(el, "markersize") == 0:
            if _value(el, "linewidth") == 0 or _value(el, "linestyle") in ("", "None", " "):
                return True
    box, clip = el.get("bbox"), el.get("clip_bbox")
    # 水平线、竖线也可以有意义。只有整个范围在裁剪框外才算看不到。
    if box and clip:
        return any(box[i] > clip[i] + clip[i + 2] or box[i] + box[i + 2] < clip[i] for i in (0, 1))
    return False


def _segment(a, b, c, d):
    """线段落在单位方框内的水平、垂直路程之和。框外来回摆动不增加版面。"""
    if min(a, b, c, d) >= 0 and max(a, b, c, d) <= 1:
        return abs(c - a) + abs(d - b)
    start, end = 0.0, 1.0
    for x, y in ((a, c), (b, d)):
        if max(x, y) < 0 or min(x, y) > 1:
            return 0.0
        if x != y:
            t, u = -x / (y - x), (1 - x) / (y - x)
            start, end = max(start, min(t, u)), min(end, max(t, u))
    return max(0.0, end - start) * (abs(c - a) + abs(d - b))


def _curve(paths, box):
    """轴内相对路程。重采样的直线不增加路程，窄峰和反复振荡会增加。

    路径由清单提供，已化简。先裁到轴内，再累计两个方向的移动，断线不连起来。
    """
    x, y, w, h = box
    distance = 0.0
    budget = 384
    for path in paths[:32]:
        points = path.get("points") or ()
        prev = None
        if not points:
            continue
        step = max(1, math.ceil(len(points) / budget))
        for point in points[::step]:
            a, b = (point[0] - x) / w, (point[1] - y) / h
            if prev is not None:
                distance += _segment(*prev, a, b)
            prev = a, b
            budget -= 1
        if budget <= 0 or distance >= 25:
            break
    return _count(distance, (2.25, 5, 12, 25))


def _identity(el):
    # 同一变量在同一根轴上描多遍、重复描边，只算一个系列。指纹不离开宿主。
    if el["role"] == "line":
        paths = (el.get("geometry") or {}).get("paths") or ()
        if paths and len(paths) <= 16:
            strokes = [p.get("points") or () for p in paths]
            # 不同采样或极小的数值扰动也可能画成完全相同的线。只在能比较完整轨迹时
            # 按纸面形状合并，绝不根据相同的开头把后半段分开的曲线当成同一条。
            if all(strokes) and sum(map(len, strokes)) <= 128:
                return "stroke", tuple(
                    tuple((round(x, 4), round(y, 4)) for x, y in stroke) for stroke in strokes
                )
    parts = (el.get("data_fingerprint") or {}).get("parts") or {}
    keys = tuple((k, item.get("sha256")) for k, item in sorted(parts.items()) if item.get("sha256"))
    return el["role"], keys or el["gid"]


def _level(el, box):
    level = el.get("layout_detail")
    if type(level) is int and 1 <= level <= 5:
        return level
    role = el["role"]
    paths = (el.get("geometry") or {}).get("paths") or ()
    if role == "line":
        return _curve(paths, box) if paths else 1
    if role in ("bar_series", "errorbar", "stem_series"):
        # 误差棒的上下端帽不要算成三份独立的读数。
        n = len(paths)
        parts = (el.get("data_fingerprint") or {}).get("parts") or {}
        for key in ("points", "xy", "bars"):
            shape = (parts.get(key) or {}).get("shape") or ()
            if shape and type(shape[0]) is int:
                n = shape[0] // (2 if key == "bars" and role == "errorbar" else 1)
                break
        return _count(n, (5, 8, 12, 18))
    if role in ("image", "scatter"):
        # 旧清单只有数据大小，分不出纯色和纹理、重叠和分散；不要贸然缩成单栏。
        return 3
    return _count(len(paths), (3, 7, 14, 30))


@dataclass
class _Axis:
    box: list[float]
    series: set = field(default_factory=set)
    content: int = 0
    notes: int = 0
    key: int = 0

    def add(self, el, hidden):
        role = el.get("role")
        if role not in interference.DATA_ROLES and role not in ("legend_text", "text"):
            return
        if role == "bar" or _hidden(el):
            return
        if role in ("text", "legend_text") and not str(_value(el, "text") or "").strip():
            return
        if role == "legend_text":
            if interference.legend_of(el["gid"]) not in hidden:
                self.key += 1
            return
        if role == "text":
            self.notes += 1
            return
        if len(self.series) >= 10:
            return
        identity = _identity(el)
        if identity in self.series:
            return
        self.series.add(identity)
        self.content = max(self.content, _level(el, self.box))

    def level(self):
        if not self.series:
            return None
        return max(
            self.content,
            _count(len(self.series), (2, 3, 5, 9)),
            _count(self.key, (2, 4, 6, 9)),
            _count(self.notes, (2, 3, 5, 9)),
        )


@dataclass(frozen=True)
class Demand:
    panel: int | None = None
    axes: dict[str, int] = field(default_factory=dict)


def measure(manifest, mains):
    """同框的双轴和插图不重复计面积。共享坐标轴通常是比较组，保留图内的分栏。"""
    if not mains:
        return Demand()
    axes = {}
    shared = False
    for main in mains:
        box = main["bbox"]
        if len(box) != 4 or min(box[2:]) <= 0 or not interference.is_visible(main):
            return Demand()
        peers = (main.get("autoscale") or {}).get("peers") or {}
        if any(peers.values()) or main.get("position_locked"):
            shared = True
        axes[main["gid"]] = _Axis(box)
    elements = manifest.get("elements") or []
    hidden = interference.hidden_legends(elements)
    for el in elements:
        parent = interference.owner_axes(el.get("gid") or "")
        if parent in axes:
            axes[parent].add(el, hidden)
    levels = {gid: ax.level() for gid, ax in axes.items()}
    if not any(levels.values()):
        return Demand()
    # 多子图的每一格都要容下独立坐标和标注。比较图只影响整张图，不在组内抢占版面。
    count = len({tuple(round(v, 4) for v in ax.box) for ax in axes.values()})
    panel = max(_count(count, (2, 3, 4, 6)), max(x or 0 for x in levels.values()))
    if any(m.get("role") == "axes3d" for m in mains):
        panel = max(panel, 3)
        shared = True
    if shared or not all(levels.values()) or max(levels.values()) - min(levels.values()) < 2:
        return Demand(panel)
    return Demand(panel, levels)
