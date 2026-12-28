"""一键排版的可读空间估计。只读已量好的图，不打开源文件、不复画。

只比较能分开的图形、可见走势和读数，不推断论文的主结论。1 到 5 是粗档，
供自动选宽和比较同页的图使用，不是重要性评分。没有依据时保留原算法。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from itertools import pairwise

from . import interference


def _count(n, thresholds):
    return 1 + sum(n >= step for step in thresholds)


def _value(el, prop):
    # 逐点样式不同时，色盘值只代表第一项，不能据此判定整组透明。
    return next(
        (
            p.get("value")
            for p in el.get("editable") or ()
            if p.get("prop") == prop and not p.get("mixed")
        ),
        None,
    )


def _hidden(el):
    if not interference.is_visible(el) or _value(el, "alpha") == 0:
        return True
    if el["role"] == "line":
        marker = _value(el, "marker")
        if (
            marker in (None, "", "None", " ")
            or _value(el, "markersize") == 0
            or (_value(el, "markerfacecolor") == "none" and _value(el, "markeredgecolor") == "none")
        ):
            if (
                _value(el, "linewidth") == 0
                or _value(el, "linestyle") in ("", "None", " ")
                or _value(el, "color") == "none"
            ):
                return True
    if el["role"] == "scatter" and _value(el, "facecolor") == "none":
        if _value(el, "linewidth") == 0 or _value(el, "edgecolor") == "none":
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


def _sample(points, budget):
    # 在整条曲线上均匀取相邻点对，保留两端。等步长跳过偶数个点会把
    # 峰谷交替的谱线恰好采成一条直线。清单通常已在预算内，直接复用。
    if len(points) <= budget:
        return points
    if budget < 4:
        return points[:budget]
    pairs = budget // 2
    starts = (i * (len(points) - 2) // (pairs - 1) for i in range(pairs))
    return (points[j] for start in starts for j in (start, start + 1))


def _curve(paths, box, *, outline=False):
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
        for point in _sample(points, budget):
            a, b = (point[0] - x) / w, (point[1] - y) / h
            if prev is not None:
                distance += _segment(*prev, a, b)
            prev = a, b
            budget -= 1
        if budget <= 0 or distance >= (50 if outline else 25):
            break
    # 填色区的边界绕回来，平滑带的上下沿不能当作两条独立曲线。
    if outline:
        distance *= 0.5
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


def _visible_count(role, parts, paths, n, box):
    """按重画后落到读数区的柱和区间计数。几何不全就沿用原估计。

    系列几何按成员顺序合并。茎和误差线在最后，前面可能还有连线、标记和端帽。
    横竖两个方向的不确定区间只要有一个可见，这个点就算一份。
    """
    if not paths or n < 5 or n > 500:
        return n
    if role in ("bar_series", "stem_series"):
        key = "bars" if role == "bar_series" else "xy"
        shape = (parts.get(key) or {}).get("shape") or ()
        if tuple(shape) != (n, 2):
            return n
    count = n
    if role == "errorbar":
        shape = (parts.get("bars") or {}).get("shape") or ()
        if (
            len(shape) != 2
            or shape[1] != 2
            or type(shape[0]) is not int
            or shape[0] not in (2 * n, 4 * n)
        ):
            return n
        count = shape[0] // 2
    if len(paths) < count or (role == "bar_series" and len(paths) != count):
        return n
    x, y, w, h = box
    seen = set()
    for i, path in enumerate(paths[-count:]):
        pts = path.get("points") or ()
        if role == "bar_series":
            if len(pts) != 4 or not path.get("closed"):
                return n
            a, b = pts[0]
            c, d = pts[2]
        else:
            if len(pts) != 2 or path.get("closed"):
                return n
            (a, b), (c, d) = pts
            if a != c and b != d:
                return n
        if max(a, c) >= x and min(a, c) <= x + w and max(b, d) >= y and min(b, d) <= y + h:
            seen.add(i % n)
            if len(seen) >= 18:
                return n
    return len(seen)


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
        return _count(_visible_count(role, parts, paths, n, box), (5, 8, 12, 18))
    if role in ("image", "scatter"):
        # 旧清单只有数据大小，分不出纯色和纹理、重叠和分散；不要贸然缩成单栏。
        return 3
    count = _count(len(paths), (3, 7, 14, 30))
    if role == "fill" and paths and count < 5:
        return max(count, _curve(paths, box, outline=True))
    return count


def _points(el, box):
    paths = (el.get("geometry") or {}).get("paths") or ()
    if len(paths) != 1:
        return []
    data = paths[0].get("points") or ()
    if not 2 <= len(data) <= 384:
        return []
    x, y, w, h = box

    # 轴左端、宽、路径顶点都保留五位图幅分数。最右一列相减会叠加三处
    # 取整误差，不能让贴边的置信带在改变图幅后变成轴外数据。
    def local(value, origin, span):
        d = value - origin
        if abs(d) <= 1.5e-5:
            return 0.0
        if abs(d - span) <= 1.5e-5:
            return 1.0
        return d / span

    return [(local(u, x, w), local(v, y, h)) for u, v in data]


def _close_turns(points):
    """折线的总路程可能很短，但两个挨着的窄峰需要横向空间。"""
    low = high = None
    direction = 0
    turns = []
    for x, y in points:
        if not (0 <= x <= 1 and 0 <= y <= 1):
            turns.clear()
            low = high = None
            direction = 0
            continue
        if low is None:
            low = high = (y, x)
            continue
        # 用轴高的 18% 作回差，避免把锯齿、平顶或重采样点当成新峰。
        if direction >= 0 and y > high[0]:
            high = y, x
        if direction <= 0 and y < low[0]:
            low = y, x
        if direction == 0:
            if high[0] - low[0] >= 0.18:
                direction = 1 if y == high[0] else -1
            continue
        if direction > 0 and high[0] - y >= 0.18:
            turns.append(high[1])
            low = y, x
            direction = -1
        elif direction < 0 and y - low[0] >= 0.18:
            turns.append(low[1])
            high = y, x
            direction = 1
        if len(turns) >= 3 and 0.01 <= turns[-1] - turns[-3] <= 0.20:
            return True
    return False


def _ribbon(points, band):
    """在弯曲信号上取五道剖面，找出随它延伸、确实要分辨上下沿的带。"""

    def cut(path, u):
        return [
            b + (u - a) * (d - b) / (c - a)
            for (a, b), (c, d) in pairwise(path)
            if min(a, c) <= u < max(a, c)
        ]

    a, b = points[0]
    c, d = points[-1]
    if not band or c - a < 0.4 or a < 0 or c > 1:
        return False
    if max(abs(y - b - (x - a) * (d - b) / (c - a)) for x, y in points) < 0.1:
        return False
    contour = band + [band[0]]
    count = 0
    for i in range(1, 6):
        x = a + (c - a) * i / 6
        line, edges = cut(points, x), cut(contour, x)
        if len(line) == 1 and len(edges) == 2:
            low, high = sorted(edges)
            # 排除大块底色和从折线直接涂到基准线的面积图。
            if 0 <= low < high <= 1 and high - low <= 0.32:
                count += low + 0.006 < line[0] < high - 0.006
    return count >= 4


def _fine_structure(series, box):
    lines = [el for el in series if el["role"] == "line"]
    if len(lines) != 1:
        return False
    points = _points(lines[0], box)
    if len(points) < 5:
        return False
    if points[0][0] > points[-1][0]:
        points.reverse()
    if any(c < a for (a, _), (c, _) in pairwise(points)):
        return False
    return _close_turns(points) or any(
        el["role"] == "fill" and _ribbon(points, _points(el, box)) for el in series
    )


@dataclass
class _Axis:
    box: list[float]
    series: dict = field(default_factory=dict)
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
        self.series[identity] = el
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
    readouts: dict[str, list[int]] = field(default_factory=dict)
    spacing: dict[str, tuple[int, int, int, int]] = field(default_factory=dict)
    patterns: dict[str, tuple[int, ...]] = field(default_factory=dict)
    comparison: dict[str, int] = field(default_factory=dict)
    # 误差棒、置信带等组合不能伪装成纯线图。只留本地类型，绝不复用为推理读数。
    marks: dict[str, tuple[str, ...]] = field(default_factory=dict)


def _trace_spacing(main, series, level, *, comparing=False):
    """用成员身份校验清单事实。只把纯折线轴的间距分档交给组件。"""
    facts = main.get("layout_traces")
    if (
        not isinstance(facts, dict)
        or (not comparing and level not in (4, 5))
        or not 1 <= len(series) <= 8
    ):
        return None
    lines = {v["gid"] for v in series if v["role"] == "line"}
    members, codes = facts.get("members"), facts.get("spacing")
    if (
        len(lines) != len(series)
        or not isinstance(members, list)
        or len(members) != len(lines)
        or not all(isinstance(k, str) for k in members)
        or set(members) != lines
        or not isinstance(codes, list)
        or len(codes) != 4
        or any(type(v) is not int for v in codes)
    ):
        return None
    along, between, stroke, travel = codes
    if (
        0 <= along <= 64
        and 0 <= between <= 64
        and bool(between) == (len(lines) > 1)
        and (along or between)
        and 1 <= stroke <= 80
        and 0 <= travel <= 64
    ):
        return along, between, stroke, travel
    return None


def measure(manifest, mains, *, readouts=False, spacing=False, comparing=False, links=None):
    """同框的双轴和插图不重复计面积。共享坐标轴通常是比较组，保留图内的分栏。"""
    if not mains:
        return Demand()
    axes = {}
    shared = False
    followers = links.children if links else {}
    for main in mains:
        if main["gid"] in followers:
            continue
        box = main["bbox"]
        if len(box) != 4 or min(box[2:]) <= 0 or not interference.is_visible(main):
            return Demand()
        peers = (main.get("autoscale") or {}).get("peers") or {}
        if (any(peers.values()) and main["gid"] not in followers.values()) or main.get(
            "position_locked"
        ):
            shared = True
        axes[main["gid"]] = _Axis(box)
    elements = manifest.get("elements") or []
    hidden = interference.hidden_legends(elements)
    for el in elements:
        parent = interference.owner_axes(el.get("gid") or "")
        parent = followers.get(parent, parent)
        if parent in axes:
            axes[parent].add(el, hidden)
    levels = {gid: ax.level() for gid, ax in axes.items()}
    for owner in followers.values():
        if levels.get(owner):
            # 副轴刻度或局部放大图仍需足够短边，不能按单线参照图处理。
            levels[owner] = max(3, levels[owner])
    if readouts and not shared:
        for gid, ax in axes.items():
            if levels[gid] and levels[gid] < 4 and _fine_structure(ax.series.values(), ax.box):
                levels[gid] = 4
    if not any(levels.values()):
        return Demand()
    # 多子图的每一格都要容下独立坐标和标注。比较图只影响整张图，不在组内抢占版面。
    count = len({tuple(round(v, 4) for v in ax.box) for ax in axes.values()})
    panel = max(_count(count, (2, 3, 4, 6)), max(x or 0 for x in levels.values()))
    if any(m.get("role") == "axes3d" for m in mains):
        panel = max(panel, 3)
        shared = True
    counts = {}
    measured = {}
    patterns = {}
    marks = {}
    if (readouts or comparing) and not shared and all(levels.values()):
        # 两种读数都使用上面已去重、排除不可见元素且截到十组的集合。
        known = ("line", "bar_series", "scatter", "image")
        for g, ax in axes.items():
            kinds = [el["role"] for el in ax.series.values()]
            if comparing and any(k not in known for k in kinds):
                marks[g] = tuple(sorted(set(kinds)))
            # 一条线和不确定度带不能被误认为只画了一条线。全零表示组合不明。
            counts[g] = (
                [kinds.count(role) for role in known]
                if all(k in known for k in kinds)
                else [0, 0, 0, 0]
            )
        if spacing:
            for main in mains:
                g = main["gid"]
                if g not in axes or g in followers.values():
                    continue
                if hint := _trace_spacing(
                    main, axes[g].series.values(), levels[g], comparing=comparing
                ):
                    if comparing:
                        profile = main["layout_traces"].get("profile")
                        if (
                            len(axes[g].series) >= 2
                            and isinstance(profile, list)
                            and len(profile) == 8
                            and all(type(x) is int and 0 <= x <= 32 for x in profile)
                        ):
                            patterns[g] = tuple(profile)
                    if levels[g] in (4, 5):
                        measured[g] = hint
    compare = levels if comparing and counts else {}
    if shared or not all(levels.values()) or max(levels.values()) - min(levels.values()) < 2:
        return Demand(
            panel,
            readouts=counts,
            spacing=measured,
            patterns=patterns,
            comparison=compare,
            marks=marks,
        )
    return Demand(panel, levels, counts, measured, patterns, compare, marks)
