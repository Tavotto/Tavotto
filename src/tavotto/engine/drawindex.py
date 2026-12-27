"""绘图稿一次落图期间的两个索引。单位为页面毫米，序号始终是同一份输入的绘制顺序。

点的相邻范围只做初筛。精确的端点、倾角、颜色和形状判据仍由 drawclean 在原始位置核对。
图层按前后顺序建树，合并一个箭头后只更新受影响的范围。
"""

from __future__ import annotations

import math
from bisect import bisect_left, bisect_right, insort
from collections.abc import Callable, Iterable, Iterator

Point = tuple[float, float]
Box = tuple[float, float, float, float]


class Points:
    """横、纵各排一次序。选点少的方向取一段，再筛另一轴。行、列、斜向排列都可用。"""

    def __init__(self, points: Iterable[tuple[int, Point]]):
        rows = list(points)
        self.axes = tuple(sorted((p[axis], i, p[1 - axis]) for i, p in rows) for axis in (0, 1))

    def near(self, point: Point, radius: float) -> list[int]:
        """返回闭方框内的原图层序号。即使两端都在里面也按绘制顺序只返回一次。"""
        intervals = []
        for axis, rows in enumerate(self.axes):
            first = bisect_left(rows, (point[axis] - radius,))
            end = bisect_right(rows, (point[axis] + radius, math.inf))
            intervals.append((end - first, axis, first, end))
        _, axis, first, end = min(intervals)
        other = point[1 - axis]
        lo, hi = other - radius, other + radius
        return sorted({i for _, i, v in self.axes[axis][first:end] if lo <= v <= hi})

    def move(self, index: int, was: Point, now: Point) -> None:
        if was == now:
            return
        for axis, rows in enumerate(self.axes):
            entry = (was[axis], index, was[1 - axis])
            at = bisect_left(rows, entry)
            if at == len(rows) or rows[at] != entry:
                raise ValueError("missing indexed endpoint")
            rows.pop(at)
            insort(rows, (now[axis], index, now[1 - axis]))


def _union(a: Box | None, b: Box | None) -> Box | None:
    if a is None or b is None:
        return b if a is None else a
    return min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])


def _overlap(a: Box, b: Box) -> bool:
    # 和原来的 _apart([a, b], -0.01) 使用同一边界，擦到不足 0.01 mm 不算遮挡。
    return not (
        a[2] - 0.01 < b[0] or b[2] - 0.01 < a[0] or a[3] - 0.01 < b[1] or b[3] - 0.01 < a[1]
    )


class Layers:
    """只在第一次需要跨层接箭头时建立范围树。父格存连续一段图层的联合范围。"""

    def __init__(self, objects: list, extent: Callable[..., Box]):
        self.objects = objects
        self.extent = extent
        self.count = 1 << max(0, len(objects) - 1).bit_length()
        self.tree: list[Box | None] = []

    def _prepare(self):
        self.tree = [None] * (2 * self.count)
        for i, o in enumerate(self.objects):
            self.tree[self.count + i] = self.extent(o)
        for i in range(self.count - 1, 0, -1):
            self.tree[i] = _union(self.tree[2 * i], self.tree[2 * i + 1])

    def front_to_back(self, window: Box) -> Iterator:
        """审图按绘制顺序从上往下找。触边也要查，不采用接箭头时允许的擦边量。"""
        if not self.tree:
            self._prepare()
        todo = [1]
        while todo:
            i = todo.pop()
            b = self.tree[i]
            if (
                b is None
                or b[0] > window[2]
                or b[2] < window[0]
                or b[1] > window[3]
                or b[3] < window[1]
            ):
                continue
            if i >= self.count:
                yield self.objects[i - self.count]
            else:
                todo.extend((2 * i, 2 * i + 1))

    def changed(self, index: int) -> None:
        if not self.tree:
            return
        i = self.count + index
        self.tree[i] = self.extent(self.objects[index])
        while i > 1:
            i //= 2
            self.tree[i] = _union(self.tree[2 * i], self.tree[2 * i + 1])

    def blocked(self, head: int, shaft: int) -> bool:
        """画三角与画杆之间有没有盖到三角的对象？计算不含首尾图层的开区间。"""
        low, high = min(head, shaft) + 1, max(head, shaft)
        if low >= high:
            return False
        if not self.tree:
            self._prepare()
        target = self.tree[self.count + head]
        assert target is not None

        def any_hit(i: int, a: int, b: int) -> bool:
            if high <= a or low >= b:
                return False
            box = self.tree[i]
            if box is None or not _overlap(target, box):
                return False
            if b - a == 1:
                return True
            middle = (a + b) // 2
            return any_hit(i * 2, a, middle) or any_hit(i * 2 + 1, middle, b)

        return any_hit(1, 0, self.count)
