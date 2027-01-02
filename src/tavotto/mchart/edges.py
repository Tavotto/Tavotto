"""双纵轴图（``yyaxis``）里正好压在绘图框边上的图元。

MATLAB 导出这种图时按“严格在范围内”取舍，边上的点画不画取决于换算的舍入误差：数据不变，只改图窗
大小或加个轴标题就会变（R2025a 实测）。画面照数据画全，核对时只免去这一种差别：我们有、来源页上
没有，而且正好压在边上。其余照旧逐个核。
"""

from __future__ import annotations

from . import paint

_ON = 0.06  # 算作“压在边上”的余量（pt）；导出页的坐标只有这个精度
_MARK = 40  # 记号的外框不会比这更大；再大的是网格与框线


def boxes(found: dict) -> list:
    """草稿里双纵轴的绘图框。"""
    hosts = {a["right_y_of"] for a in found["axes"] if "right_y_of" in a}
    return [
        (x, y, x + w, y + h)
        for a in found["axes"]
        if a["id"] in hosts
        for x, y, w, h in [a["rect"]]
    ]


def _edge_of(points, box):
    """各点都在同一条边上时返回 ``(方向, 边的位置)``。"""
    for d in (0, 1):
        for at in (box[d], box[d + 2]):
            if all(
                abs(p[d] - at) <= _ON and box[1 - d] - _ON <= p[1 - d] <= box[3 - d] + _ON
                for p in points
            ):
                return d, at
    return None


def _mark_on_edge(extent, areas) -> bool:
    """外框不大、中心压在边上，并且伸到框外：一枚记号。"""
    x0, y0, x1, y1 = extent
    if max(x1 - x0, y1 - y0) > _MARK:
        return False
    middle = ((x0 + x1) / 2, (y0 + y1) / 2)
    return any(
        (edge := _edge_of([middle], box))
        and min(extent[edge[0] + 2] - edge[1], edge[1] - extent[edge[0]]) > 0.3
        for box in areas
    )


def drop_unprinted(theirs: dict, ours: dict, areas: list) -> tuple[dict, int]:
    """``ours`` 去掉来源页上漏画的压边图元，和去掉了几处。"""
    if not areas:
        return ours, 0
    dropped, strokes = 0, []
    for stroke in ours["strokes"]:
        points = stroke["points"]
        printed = paint._Grid([o for o in theirs["strokes"] if paint._same_pen(stroke, o)])
        xs, ys = [p[0] for p in points], [p[1] for p in points]
        closed = len(points) > 3 and max(abs(a - b) for a, b in zip(points[0], points[-1])) < 0.05
        if closed and _mark_on_edge((min(xs), min(ys), max(xs), max(ys)), areas):
            if all(printed.covers(*p) for p in points):  # 同色的线或框会碰到一两点
                strokes.append(stroke)
            else:
                dropped += 1
            continue
        runs, run = [], [points[0]]
        for a, b in zip(points, points[1:]):
            middle = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
            if any(_edge_of([a, b], box) for box in areas) and not printed.covers(*middle):
                runs.append(run)
                run = [b]
            else:
                run.append(b)
        if not runs:
            strokes.append(stroke)
            continue
        dropped += len(runs)
        strokes += [dict(stroke, points=r) for r in [*runs, run] if len(r) > 1]
    fills = []
    for fill in ours["fills"]:
        if _mark_on_edge(fill["box"], areas) and not any(
            paint._near(fill["color"], f["color"]) and paint._box_close(fill["box"], f["box"])
            for f in theirs["fills"]
        ):
            dropped += 1
        else:
            fills.append(fill)
    return dict(ours, strokes=strokes, fills=fills), dropped
