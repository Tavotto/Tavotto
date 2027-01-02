"""叠放次序与裁剪：逐点比两页最终看得见的颜色，以及文字有没有被后画的色块盖住。

裁剪区先按其外接矩形裁掉几何（来源页不用裁剪区，我们的画面只用矩形的），之后两页同一种读法。
虚线按实线算：两页一视同仁，只影响空隙里看见什么。
同色半透明块彼此相交处只算一层（交叉处深浅对虚线起笔太敏感）；它们与不透明图元的先后照核。
"""

from __future__ import annotations

import math

from . import TOLERANCE_PT

_SLACK = 3  # 颜色分量
_STEP = 2.0  # 描边取样间距
_RIM = 0.15  # 两侧取样离描边外缘
_CELL = 8.0
_SHIFTS = [
    (dx * TOLERANCE_PT / 2, dy * TOLERANCE_PT / 2)
    for dx in range(-2, 3)
    for dy in range(-2, 3)
    if dx * dx + dy * dy <= 4
]


def clip_line(points: list, box: tuple) -> list:
    """折线落在矩形内的部分（可能断成几段）。"""
    x0, y0, x1, y1 = box
    runs: list = []
    for (ax, ay), (bx, by) in zip(points, points[1:]):
        dx, dy = bx - ax, by - ay
        low, high = 0.0, 1.0
        for p, q in ((-dx, ax - x0), (dx, x1 - ax), (-dy, ay - y0), (dy, y1 - ay)):
            if p == 0:
                if q < 0:
                    low, high = 1.0, 0.0
                    break
            elif p < 0:
                low = max(low, q / p)
            else:
                high = min(high, q / p)
        if low > high:
            continue
        start, end = (ax + low * dx, ay + low * dy), (ax + high * dx, ay + high * dy)
        if runs and math.dist(runs[-1][-1], start) < 1e-6:
            runs[-1].append(end)
        else:
            runs.append([start, end])
    return runs


def clip_area(points: list, box: tuple) -> list:
    """多边形落在矩形内的部分。"""
    x0, y0, x1, y1 = box
    for axis, limit, sign in ((0, x0, 1), (0, x1, -1), (1, y0, 1), (1, y1, -1)):
        kept: list = []
        for index, b in enumerate(points):
            a = points[index - 1]
            inside_a, inside_b = sign * (a[axis] - limit) >= 0, sign * (b[axis] - limit) >= 0
            if inside_a != inside_b:
                t = (limit - a[axis]) / (b[axis] - a[axis])
                kept.append((a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])))
            if inside_b:
                kept.append(b)
        points = kept
        if not points:
            break
    return points


def _inside(x, y, ring) -> bool:
    found = False
    for index, (bx, by) in enumerate(ring):
        ax, ay = ring[index - 1]
        if (ay > y) != (by > y) and x < ax + (y - ay) * (bx - ax) / (by - ay):
            found = not found
    return found


class _Page:
    def __init__(self, page):
        self.cells: dict = {}
        for ink in sorted([*page["strokes"], *page["fills"]], key=lambda i: i["z"]):
            xs, ys = [p[0] for p in ink["points"]], [p[1] for p in ink["points"]]
            grow = ink.get("width", 0) / 2
            for i in range(int((min(xs) - grow) // _CELL), int((max(xs) + grow) // _CELL) + 1):
                for j in range(int((min(ys) - grow) // _CELL), int((max(ys) + grow) // _CELL) + 1):
                    self.cells.setdefault((i, j), []).append(ink)

    def seen(self, x, y) -> tuple:
        """这一点最终看到的颜色（白纸上按次序叠）。"""
        color, last = (255.0, 255.0, 255.0), None
        for ink in self.cells.get((int(x // _CELL), int(y // _CELL)), ()):
            if "width" in ink:
                if box := ink.get("clip"):
                    if not (box[0] <= x <= box[2] and box[1] <= y <= box[3]):
                        continue
                reach = ink["width"] / 2 + 0.01
                if not any(
                    distance(x, y, p, q) <= reach for p, q in zip(ink["points"], ink["points"][1:])
                ):
                    continue
            elif not _inside(x, y, ink["points"]):
                continue
            alpha = ink["color"][3] / 255
            if alpha < 1 and ink["color"] == last:
                continue
            last = ink["color"]
            color = tuple(c * (1 - alpha) + n * alpha for c, n in zip(color, ink["color"]))
        return color


def distance(x, y, p, q) -> float:
    """点到线段的距离。"""
    dx, dy = q[0] - p[0], q[1] - p[1]
    length = dx * dx + dy * dy
    t = max(0.0, min(1.0, ((x - p[0]) * dx + (y - p[1]) * dy) / length)) if length else 0.0
    return math.hypot(x - p[0] - t * dx, y - p[1] - t * dy)


def _speck(fill) -> bool:
    """点线的一个点：比容差还小，取中心一处就够。"""
    spans = (max(v) - min(v) for v in zip(*fill["points"]))
    return max(spans) <= TOLERANCE_PT + 0.01


def _samples(page):
    for stroke in page["strokes"]:
        half = stroke["width"] / 2 - _RIM
        for p, q in zip(stroke["points"], stroke["points"][1:]):
            length = math.dist(p, q)
            count = max(int(length / _STEP), 1)
            for index in range(count):
                t = (index + 0.5) / count
                x, y = p[0] + t * (q[0] - p[0]), p[1] + t * (q[1] - p[1])
                yield x, y
                if half > _RIM and length:  # 线宽两侧露出多少也要核：边界上只画了半根时看得出
                    nx, ny = (p[1] - q[1]) / length * half, (q[0] - p[0]) / length * half
                    yield x + nx, y + ny
                    yield x - nx, y - ny
    yield from _crossings(page)
    for fill in page["fills"]:
        if _speck(fill):
            xs, ys = zip(*fill["points"])
            yield (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
            continue
        xs, ys = [p[0] for p in fill["points"]], [p[1] for p in fill["points"]]
        for i in range(1, 6):
            for j in range(1, 6):
                x = min(xs) + (max(xs) - min(xs)) * i / 6
                y = min(ys) + (max(ys) - min(ys)) * j / 6
                if _inside(x, y, fill["points"]):
                    yield x, y


def _crossings(page):
    """半透明块与每个不透明图元相交处各取一点：细线穿过网格时，等距取样会跨过去。"""
    veils = [f for f in page["fills"] if f["color"][3] < 255 and not _speck(f)]
    for veil in veils:
        x0, y0, x1, y1 = veil["box"]
        for stroke in page["strokes"]:
            for segment in zip(stroke["points"], stroke["points"][1:]):
                for (ax, ay), (bx, by) in clip_line(list(segment), veil["box"]):
                    yield (ax + bx) / 2, (ay + by) / 2
        for fill in page["fills"]:
            if fill["color"][3] < 255:
                continue
            left, low, right, high = fill["box"]
            left, low = max(left, x0), max(low, y0)
            right, high = min(right, x1), min(high, y1)
            if left < right and low < high:
                x, y = (left + right) / 2, (low + high) / 2
                if _inside(x, y, fill["points"]) and _inside(x, y, veil["points"]):
                    yield x, y


def differences(theirs: dict, ours: dict, limit: int = 20) -> list:
    """两页各取样、到对方页上容差范围内找同色；双向都查（上层看得见的那一侧会露馅）。"""
    a, b = _Page(theirs), _Page(ours)
    found: list = []
    for source, mine, other in ((theirs, a, b), (ours, b, a)):
        for x, y in _samples(source):
            want = mine.seen(x, y)
            if not any(
                all(abs(c - d) <= _SLACK for c, d in zip(want, other.seen(x + dx, y + dy)))
                for dx, dy in _SHIFTS
            ):
                found.append(dict(code="layer_mismatch", at=[round(x, 2), round(y, 2)]))
                if len(found) >= limit:
                    return found
    return found


def covered(text: dict, fills: list) -> bool:
    """文字中心是否被后画的实心色块盖住。"""
    x0, y0, x1, y1 = text["box"]
    x, y = (x0 + x1) / 2, (y0 + y1) / 2
    return any(
        f["z"] > text["z"] and f["color"][3] == 255 and _inside(x, y, f["points"]) for f in fills
    )
