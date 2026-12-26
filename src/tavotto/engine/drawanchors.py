"""把机理图里过密的路径换成可直接拖动的三次曲线。输入和容差均为页面毫米。

只在模型新画的路径上用。先固定端点、尖角、两轴极值、直线与曲线交界，再在各段内试合并。
合并必须逐小段核对整条曲线，不是只量输入锚点。不能确认时保留原段，绝不放宽容差凑数量。
"""

from __future__ import annotations

import math
from bisect import bisect_left, bisect_right

from ..rendercore.geometry import KAPPA
from . import pathquality

XY = tuple[float, float]
Curve = tuple[XY, XY, XY, XY]

# 小于现有极值检测半阈值，也小于原生形状辨认的 0.05 mm。
MAX_ERROR_MM = 0.04
_TINY = 1e-8
_TURN = math.cos(math.radians(pathquality.CORNER_DEG))


def _at(p: XY, v: XY, scale: float) -> XY:
    return p[0] + scale * v[0], p[1] + scale * v[1]


def _diff(p: XY, q: XY) -> XY:
    return p[0] - q[0], p[1] - q[1]


def _unit(v: XY) -> XY:
    length = math.hypot(*v) or 1.0
    return v[0] / length, v[1] / length


def _dot(u: XY, v: XY) -> float:
    return u[0] * v[0] + u[1] * v[1]


def _lerp(a: XY, b: XY, t: float) -> XY:
    return a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t


def _value(curve: Curve, t: float) -> tuple[XY, XY]:
    """de Casteljau 的倒数两层恰好给出曲线上一点和该点导数的三分之一。"""
    a, b, c, d = curve
    ab, bc, cd = _lerp(a, b, t), _lerp(b, c, t), _lerp(c, d, t)
    u, v = _lerp(ab, bc, t), _lerp(bc, cd, t)
    return _lerp(u, v, t), _diff(v, u)


def _straight(curve: Curve) -> bool:
    a, b, c, d = curve
    return math.dist(a, b) < _TINY and math.dist(c, d) < _TINY


def _within(source: list[Curve], candidate: Curve, times: list[float], limit: float) -> bool:
    """用凸包给误差设上界。新曲线在每个参数小区间仍是三次，端点和导数确定四控制点。

    差曲线的控制点是对应控制点之差；范数的最大值界住整段偏移。区间无缝、参数单调，
    所以反方向同样成立。直线先改用匀速参数，只有时间分配变了。
    """
    if times[0] != 0 or times[-1] != 1 or any(not math.isfinite(v) for p in candidate for v in p):
        return False
    p, tangent = _value(candidate, 0)
    if math.dist(p, source[0][0]) > limit:
        return False
    for i, (a, b, c, d) in enumerate(source):
        span = times[i + 1] - times[i]
        if not span > 0:
            return False
        q, outgoing = _value(candidate, times[i + 1])
        if _straight((a, b, c, d)):
            b, c = _lerp(a, d, 1 / 3), _lerp(a, d, 2 / 3)
        if (
            math.dist(q, d) > limit
            or math.dist(_at(p, tangent, span), b) > limit
            or math.dist(_at(q, outgoing, -span), c) > limit
        ):
            return False
        p, tangent = q, outgoing
    return True


def _times(lengths: list[float]) -> list[float]:
    total = sum(lengths)
    out = [0.0]
    for x in lengths[:-1]:
        out.append(out[-1] + x / total)
    return [*out, 1.0]


def _rejoin(curves: list[Curve], limit: float) -> Curve | None:
    """同一三次曲线被切成了很多段。切点手柄的比值就是相邻参数跨度的比值。"""
    weights = [1.0]
    for left, right in zip(curves, curves[1:]):
        a, b = math.dist(*left[2:]), math.dist(*right[:2])
        if min(a, b) < _TINY:
            return None
        ratio = weights[-1] * b / a
        if not 1e-6 < ratio < 1e6:
            return None
        weights.append(ratio)
    ts = _times(weights)
    p, a = curves[0][:2]
    b, q = curves[-1][2:]
    if not 0 < ts[1] or ts[-2] >= 1:
        return None
    candidate = (p, _lerp(p, a, 1 / ts[1]), _lerp(q, b, 1 / (1 - ts[-2])), q)
    return candidate if _within(curves, candidate, ts, limit) else None


def _solve(pts: list[XY], u: XY, v: XY, ts: list[float]) -> Curve | None:
    """固定两端与切向，只解两个手柄长度。病态或反向的结果交给短一些的区间。"""
    a, b = pts[0], pts[-1]
    xx = xy = yy = rx = ry = 0.0
    uv = _dot(u, v)
    for i in range(1, len(pts) - 1):
        t = ts[i]
        s = 1 - t
        x, y = 3 * s * s * t, -3 * t * t * s
        r = _diff(pts[i], _lerp(a, b, t * t * (3 - 2 * t)))
        xx += x * x
        xy += x * y * uv
        yy += y * y
        rx += x * _dot(u, r)
        ry += y * _dot(v, r)
    det = xx * yy - xy * xy
    if det < 1e-10:
        return None
    left, right = (rx * yy - ry * xy) / det, (ry * xx - rx * xy) / det
    chord = math.dist(a, b)
    if min(left, right) <= 0 or max(left, right) > chord:
        return None
    return a, _at(a, u, left), _at(b, v, -right), b


def _project(pts: list[XY], curve: Curve, ts: list[float]) -> list[float]:
    """把每个输入点的残差投到局部切向，更新参数。相邻点不能交换次序。"""
    out = [0.0]
    for i, t in enumerate(ts[1:-1], 1):
        p, v = _value(curve, t)
        dv = _dot(v, v)
        shift = _dot(_diff(pts[i], p), v) / (3 * dv) if dv > _TINY else 0.0
        out.append(t + max((ts[i - 1] - t) * 0.45, min((ts[i + 1] - t) * 0.45, shift)))
    return [*out, 1.0]


def _fit(curves: list[Curve], u: XY, v: XY, limit: float) -> Curve | None:
    if not _straight(curves[0]):
        return _rejoin(curves, limit)
    pts = [c[0] for c in curves] + [curves[-1][-1]]
    ts = _times([math.dist(c[0], c[-1]) for c in curves])
    a, b = pts[0], pts[-1]
    if math.dist(a, b) < pathquality.EPS_MM:
        return None
    # 直边不生手柄。位置用同一套分段界限检查，避免逐个删点累积漂移。
    if _within(curves, (a, _lerp(a, b, 1 / 3), _lerp(a, b, 2 / 3), b), ts, limit):
        return (a, a, b, b)
    # 两端分别在水平和竖直极值的四分之一椭圆，先试画布的标准控制点。
    if abs(_dot(u, v)) < 1e-6 and abs(u[0] * u[1]) < 1e-6:
        span = _diff(b, a)
        oval = (a, _at(a, u, KAPPA * _dot(u, span)), _at(b, v, -KAPPA * _dot(v, span)), b)
        # 扁椭圆的弧长与角度比例相差大，归一化半轴后以角度作初值。
        major, minor = _dot(u, span), _dot(v, span)
        if min(major, minor) > _TINY:
            params = [
                2 / math.pi * math.atan2(_dot(_diff(p, a), u) / major, _dot(_diff(b, p), v) / minor)
                for p in pts
            ]
            params[0], params[-1] = 0.0, 1.0
            if all(x < y for x, y in zip(params, params[1:])):
                for _ in range(3):
                    params = _project(pts, oval, params)
                if _within(curves, oval, params, limit):
                    return oval
    for _ in range(12):
        candidate = _solve(pts, u, v, ts)
        if candidate is None:
            return None
        ts = _project(pts, candidate, ts)
        if _within(curves, candidate, ts, limit):
            return candidate
    return None


def _oval(curves: list[Curve], limit: float) -> list[Curve] | None:
    """不从轴端起笔的密采样椭圆。以真正的四个轴端分段，另保留原来的起笔点。

    用包围框猜半轴，不因为点列接近椭圆就替换。按极角把原折线切成同样的段，
    每一小段连同两端都要通过 _within。角点、回退、一圈以上以及不满足容差的走普通路径。
    """
    if len(curves) < 4 * pathquality.ANCHOR_BASE or not all(_straight(c) for c in curves):
        return None
    pts = [c[0] for c in curves]
    xs, ys = zip(*pts)
    rx, ry = (max(xs) - min(xs)) / 2, (max(ys) - min(ys)) / 2
    if min(rx, ry) <= MAX_ERROR_MM:
        return None
    cx, cy = min(xs) + rx, min(ys) + ry
    unit = [((x - cx) / rx, (y - cy) / ry) for x, y in pts]
    if any(abs(math.hypot(x, y) - 1) * min(rx, ry) > limit for x, y in unit):
        return None
    for i, p in enumerate(pts):
        u = _unit(_diff(p, pts[i - 1]))
        v = _unit(_diff(pts[(i + 1) % len(pts)], p))
        if _dot(u, v) < _TURN:
            return None

    first = math.atan2(unit[0][1], unit[0][0])
    direction = 1 if unit[0][0] * unit[1][1] > unit[0][1] * unit[1][0] else -1

    def phase(angle: float) -> float:
        return ((angle - first) * direction) % math.tau

    # 以起笔点为原点的展开角。禁止重排输入来通过检查。
    angles = [phase(math.atan2(y, x)) for x, y in unit] + [math.tau]
    if any(not 0 < b - a < math.pi / 2 for a, b in zip(angles, angles[1:])):
        return None
    pts.append(pts[0])

    def cut(a: float) -> XY:
        # 在线段上插点只用于逐段核对，绝不把这些检查点交给画布。
        k = bisect_left(angles, a)
        if angles[k] == a:
            return pts[k]
        return _lerp(pts[k - 1], pts[k], (a - angles[k - 1]) / (angles[k] - angles[k - 1]))

    axes = sorted(phase(k * math.pi / 2) for k in range(4))
    marks = [0.0, *(a for a in axes if _TINY < a < math.tau - _TINY), math.tau]

    def at(a: float) -> tuple[XY, XY]:
        angle = first + direction * a
        x, y = math.cos(angle), math.sin(angle)
        site = pts[0] if a in (0.0, math.tau) else (cx + x * rx, cy + y * ry)
        return site, (-direction * y * rx, direction * x * ry)

    result = []
    for lo, hi in zip(marks, marks[1:]):
        a, u = at(lo)
        b, v = at(hi)
        if math.dist(a, b) < pathquality.EPS_MM:
            return None
        scale = 4 * math.tan((hi - lo) / 4) / 3
        arc = (a, _at(a, u, scale), _at(b, v, -scale), b)
        i, j = bisect_right(angles, lo), bisect_left(angles, hi)
        samples = [cut(lo), *pts[i:j], cut(hi)]
        ts = [0.0, *((t - lo) / (hi - lo) for t in angles[i:j]), 1.0]
        for _ in range(3):
            ts = _project(samples, arc, ts)
        edges = [(p, p, q, q) for p, q in zip(samples, samples[1:])]
        if not _within(edges, arc, ts, limit):
            return None
        result.append(arc)
    return result


def _boundaries(curves: list[Curve], closed: bool) -> tuple[list[int], dict[int, XY]]:
    """角点和极值不删。光滑连接的两段共用切线，左右采样不等距时用对侧弦长作权重。"""
    pivots = [0]
    tangent = {}
    for i in range(0 if closed else 1, len(curves)):
        left, right = curves[i - 1], curves[i]
        a, p, c = left[0], right[0], right[3]
        previous = left[2] if math.dist(p, left[2]) > _TINY else a
        following = right[1] if math.dist(p, right[1]) > _TINY else c
        u, v = _unit(_diff(p, previous)), _unit(_diff(following, p))
        corner = _dot(u, v) < _TURN or _straight(left) != _straight(right)
        # 折线看相邻锚点，三次曲线看真实切向。最近的采样点不一定是峰顶。
        # 若拐点在两锚点之间，重接后由 with_extrema 在导数为零的位置补点。
        extremum = [
            u[k] * v[k] < 0 or (u[k] * v[k] == 0 and (p[k] - a[k]) * (c[k] - p[k]) < 0)
            for k in (0, 1)
        ]
        if i and (corner or any(extremum)):
            pivots.append(i)
        if not corner:
            t = _lerp(u, v, math.dist(a, p) / (math.dist(a, p) + math.dist(p, c)))
            if any(extremum):
                t = tuple(0.0 if extremum[k] else t[k] for k in range(2))
            if math.hypot(*t) > _TINY:
                tangent[i] = _unit(t)
    if 0 in tangent:
        tangent[len(curves)] = tangent[0]
    return [*pivots, len(curves)], tangent


def _seam(left: Curve, right: Curve) -> float:
    """两段若是同一三次曲线的切片，用外端手柄还原后应能找回切点和内侧两只手柄。"""
    a, b = math.dist(*left[2:]), math.dist(*right[:2])
    if min(a, b) < _TINY:
        return math.inf
    t = a / (a + b)
    if not 0 < t < 1:
        return math.inf
    start, end = left[0], right[3]
    candidate = (start, _lerp(start, left[1], 1 / t), _lerp(end, right[2], 1 / (1 - t)), end)
    p, v = _value(candidate, t)
    return max(
        math.dist(p, left[3]),
        math.dist(_at(p, v, -t), left[2]),
        math.dist(_at(p, v, 1 - t), right[1]),
    )


def _split(curves: list[Curve], first: int, end: int) -> int:
    mid = (first + end) // 2
    if _straight(curves[first]) or end - first <= 2:
        return mid
    # 失败时先在最不像同一条曲线的接缝处分开。两边各留至少 1/5，限制最坏深度。
    # 这只决定在哪里再试，不用于接受拟合。每次仍由 _within 核对全部原始子段。
    margin = (end - first + 4) // 5
    return max(
        range(first + margin, end - margin + 1),
        key=lambda i: (_seam(curves[i - 1], curves[i]), -abs(i - mid)),
    )


def _pieces(curves: list[Curve], closed: bool, limit: float) -> list[Curve]:
    pivots, tangents = _boundaries(curves, closed)
    result = []
    # 同一层各区间互不重叠。每层用时至多线性，切分深度为对数级。
    todo = list(zip(pivots, pivots[1:]))[::-1]
    while todo:
        first, end = todo.pop()
        if end - first == 1 or (end - first == 2 and _straight(curves[first])):
            result.extend(curves[first:end])
            continue
        a, b = curves[first][0], curves[first][3]
        c, d = curves[end - 1][0], curves[end - 1][3]
        u = tangents.get(first) or _unit(_diff(b, a))
        v = tangents.get(end) or _unit(_diff(d, c))
        made = _fit(curves[first:end], u, v, limit)
        if made is not None:
            result.append(made)
        else:
            mid = _split(curves, first, end)
            todo.extend([(mid, end), (first, mid)])
    return result


def deviation_limit(sub: dict) -> float:
    """密集闭合轮廓还要按自己的尺寸限误差。小颗粒的棱角不能因为能塞进 0.04 mm 就抹掉。

    取包围框中心到最远锚点作为尺寸半径，最多允许半径的 0.3%。对圆与椭圆，转动图形时
    这个半径比包围框长边稳定。未达到拟合门槛的短路径和开曲线沿用原有上界。
    """
    if not sub["closed"] or len(sub["nodes"]) <= pathquality.ANCHOR_BASE:
        return MAX_ERROR_MM
    pts = [n["p"] for n in sub["nodes"]]
    xs, ys = zip(*pts)
    center = ((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2)
    radius = max(math.dist(center, p) for p in pts)
    return min(MAX_ERROR_MM, 0.003 * radius)


def compact(sub: dict, limit: float) -> dict | None:
    """只有锚点确实减少才换。保留起笔位置、方向、开闭与复合路径的子路径边界。"""
    nodes, closed = sub["nodes"], sub["closed"]
    if len(nodes) <= pathquality.ANCHOR_BASE:
        return None
    curves = [
        (a["p"], a["out"], b["in"], b["p"])
        for a, b in zip(nodes, [*nodes[1:], nodes[0]] if closed else nodes[1:])
    ]
    if any(math.dist(c[0], c[3]) < pathquality.EPS_MM for c in curves):
        return None
    pieces = (_oval(curves, limit) if closed else None) or _pieces(curves, closed, limit)
    if len(pieces) >= len(curves) or (closed and len(pieces) < 3):
        return None
    out = [{"p": pieces[0][0], "in": nodes[0]["in"], "out": pieces[0][1]}]
    for i, (_, _, handle, p) in enumerate(pieces):
        if i == len(pieces) - 1 and closed:
            out[0]["in"] = handle
        else:
            after = pieces[i + 1][1] if i + 1 < len(pieces) else nodes[-1]["out"]
            out.append({"p": p, "in": handle, "out": after})
    return {"closed": closed, "nodes": out}
