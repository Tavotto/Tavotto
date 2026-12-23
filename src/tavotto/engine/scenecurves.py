"""`add` 的自由曲线与批量重复（ADR 0208 §一 / 0220 的补充）：纯几何，不碰文档、不认锚点。

* **自由曲线**：调用方只给曲线**经过的点**，手柄由这里算。平滑点的切线取过相邻三点的圆在该点的切线，手柄长按两端转角取圆弧的值——
  给圆上的点就还是圆，给波峰波谷就是平顺的波。拐角逐点标（`[x, y, "corner"]`）。曲线上凸出锚点的极值处自动补锚点
  （`pathquality` 判据 1），点给密了自动抽稀（判据 4）：落地的路径好改，不把描摹的点原样堆进去。
* **批量重复**：成片（行 × 列，可错行、可抖动）与沿线（沿一条线等距排，可随切线转）。抖动按条目名取伪随机数：同一份描述重算逐位一致。
"""

from __future__ import annotations

import math
import random

from . import pathquality
from .pathedit import insert_anchor

XY = tuple[float, float]
CORNER = "corner"
#: 沿线排列时每段三次曲线拍平成多少步
_WALK_STEPS = 32
#: 抽稀容差（mm）逐档放宽，直到锚点数够少
_THIN_MM = (0.05, 0.1, 0.2, 0.4, 0.8, 1.6)
_SAME = 0.02  # 比它更近的两个点算同一个
_LOPSIDED = 0.6  # 一段曲线两端转角差这么多（弧度）就不像圆弧，手柄要收着


def _dist(a: XY, b: XY) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _unit(a: XY, b: XY) -> XY:
    d = _dist(a, b) or 1.0
    return ((b[0] - a[0]) / d, (b[1] - a[1]) / d)


# ------------------------------------------------------------------ 自由曲线
def clean_points(pts: list[tuple[float, float, bool]], closed: bool) -> tuple[list, bool]:
    """去掉连着重复的点；首尾重合的不闭合曲线就是闭合曲线。"""
    out: list[tuple[float, float, bool]] = []
    for p in pts:
        if out and _dist(p[:2], out[-1][:2]) < _SAME:
            out[-1] = (*out[-1][:2], out[-1][2] or p[2])
        else:
            out.append(p)
    if len(out) > 3 and _dist(out[0][:2], out[-1][:2]) < _SAME:
        out[0] = (*out[0][:2], out[0][2] or out[-1][2])
        out.pop()
        closed = True
    return out, closed


def _tangent(a: XY, b: XY, c: XY) -> XY | None:
    """过 a、b、c 的圆在 b 点的切线（单位向量）；原路折返 = None（当拐角）。"""
    u, v = _unit(a, b), _unit(b, c)
    la, lc = _dist(a, b), _dist(b, c)
    t = (u[0] * lc + v[0] * la, u[1] * lc + v[1] * la)
    n = math.hypot(*t)
    return (t[0] / n, t[1] / n) if n > 1e-6 * (la + lc) else None


def _mirror(t: XY, a: XY, b: XY) -> XY:
    """弦 ab 一端的切线 → 另一端的切线（圆弧：关于弦对称）。"""
    u = _unit(a, b)
    k = 2 * (t[0] * u[0] + t[1] * u[1])
    return (k * u[0] - t[0], k * u[1] - t[1])


def _angle(t: XY, u: XY) -> float:
    return math.acos(max(-1.0, min(1.0, t[0] * u[0] + t[1] * u[1])))


def _flat_run(end: XY, at: XY, nxt: XY) -> bool:
    """不闭合曲线头尾的一段横平竖直、又比下一段长：那是一截直的（基线、管壁），不该为了接弯先翘起来。"""
    level = min(abs(at[0] - end[0]), abs(at[1] - end[1])) < _SAME
    return level and _dist(end, at) > 1.2 * _dist(at, nxt)


def _held(a: XY, b: XY, t: XY, k: float) -> float:
    """手柄收短到不越过另一端：又窄又高的峰，峰顶的手柄比半宽还长，两侧就会鼓成葫芦。"""
    for d, v in ((b[0] - a[0], t[0]), (b[1] - a[1], t[1])):
        if d * v > 0:
            k = min(k, d / v)
    return k


def _smooth(pts: list[tuple[float, float, bool]], closed: bool) -> dict:
    n = len(pts)
    p = [q[:2] for q in pts]
    tan: list[XY | None] = []
    for i in range(n):
        inner = closed or 0 < i < n - 1
        tan.append(_tangent(p[i - 1], p[i], p[(i + 1) % n]) if inner and not pts[i][2] else None)
    if not closed and n > 2:
        if tan[1] and _flat_run(p[0], p[1], p[2]):
            tan[1] = _unit(p[0], p[1])
        if tan[-2] and _flat_run(p[-1], p[-2], p[-3]):
            tan[-2] = _unit(p[-2], p[-1])
    nodes: list[dict] = [
        {"p": p[i], "in": p[i], "out": p[i], "smooth": tan[i] is not None} for i in range(n)
    ]
    for i in range(n if closed else n - 1):
        j = (i + 1) % n
        ta, tb = tan[i], tan[j]
        if ta is None and tb is None:
            continue  # 两端都是拐角：直线段
        a, b = p[i], p[j]
        ta = ta or _mirror(tb, a, b)  # type: ignore[arg-type]
        tb = tb or _mirror(ta, a, b)
        u = _unit(a, b)
        lean_a, lean_b = _angle(ta, u), _angle(tb, u)
        turn = lean_a + lean_b
        k = _dist(a, b) * min(1 / (3 * max(math.cos(turn / 4), 0.1) ** 2), 2 / 3)
        ka = kb = k
        if abs(lean_a - lean_b) > _LOPSIDED:  # 圆弧两端转角相等，不受影响
            ka = _held(a, b, ta, k)
            kb = _held(b, a, (-tb[0], -tb[1]), k)
        nodes[i]["out"] = (a[0] + ta[0] * ka, a[1] + ta[1] * ka)
        nodes[j]["in"] = (b[0] - tb[0] * kb, b[1] - tb[1] * kb)
    return {"closed": closed, "nodes": nodes}


def _extremum(p0: float, p1: float, p2: float, p3: float) -> list[float]:
    """一维三次曲线里凸出两端超过容差的极值点参数。"""
    a, b, c = -p0 + 3 * p1 - 3 * p2 + p3, 2 * (p0 - 2 * p1 + p2), p1 - p0
    if abs(a) < 1e-12:
        roots = [-c / b] if abs(b) > 1e-12 else []
    else:
        d = b * b - 4 * a * c
        roots = [(-b + s * math.sqrt(d)) / (2 * a) for s in (1, -1)] if d >= 0 else []
    lo, hi = min(p0, p3), max(p0, p3)
    out = []
    for t in roots:
        if 0.002 < t < 0.998:
            u = 1 - t
            v = u**3 * p0 + 3 * u * u * t * p1 + 3 * u * t * t * p2 + t**3 * p3
            if max(lo - v, v - hi) > pathquality.EXTREMUM_WARN_MM / 2:
                out.append(t)
    return out


def _with_extrema(sub: dict) -> dict:
    """曲线凸出锚点之外的地方补锚点（曲线一点不变）。"""
    i = 0
    guard = 8 * len(sub["nodes"])
    while guard and i < len(sub["nodes"]) - (0 if sub["closed"] else 1):
        guard -= 1
        a, b = sub["nodes"][i], sub["nodes"][(i + 1) % len(sub["nodes"])]
        ts = [t for k in (0, 1) for t in _extremum(a["p"][k], a["out"][k], b["in"][k], b["p"][k])]
        if ts:
            sub = insert_anchor([sub], 0, i, min(ts))[0]  # 切开后前半段可能又露出一个，再看一遍
        else:
            i += 1
    return sub


def _swings(vals: list[float], least: float) -> set[int]:
    """一串数里来回折返的位置（折返不到 `least` 的抖动不算）。"""
    out: set[int] = set()
    way, best = 0, 0
    for i, v in enumerate(vals):
        d = v - vals[best]
        if way * d > 0 or (way == 0 and abs(d) >= least):
            way, best = (1 if d > 0 else -1), i
        elif way * d <= -least:
            out.add(best)
            way, best = -way, i
    return out


def _off_line(p: XY, line: list[XY]) -> float:
    best = math.inf
    for a, b in zip(line, line[1:]):
        dx, dy = b[0] - a[0], b[1] - a[1]
        n = dx * dx + dy * dy
        t = max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / n)) if n else 0.0
        best = min(best, math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy))
    return best


def _thin(pts: list, closed: bool, tol: float, most: int) -> list:
    """点给密了：从拐角、首尾、峰谷起步，哪个点离平滑后的曲线最远（超过 `tol`）就补哪个；补到 `most` 个还不行也停。"""
    keep = {0} | {i for i, p in enumerate(pts) if p[2]}
    if not closed:
        keep.add(len(pts) - 1)
    for k in (0, 1):
        keep |= _swings([p[k] for p in pts], max(tol, pathquality.EXTREMUM_WARN_MM))
    while len(keep) < 3:  # 起步太少撑不起曲线：离已有的点最远的补上
        keep.add(
            max(range(len(pts)), key=lambda i: min(_dist(pts[i][:2], pts[j][:2]) for j in keep))
        )
    while len(keep) < most:
        line = flatten(_smooth([pts[i] for i in sorted(keep)], closed), 8)
        off = [0.0 if i in keep else _off_line(p[:2], line) for i, p in enumerate(pts)]
        far = max(range(len(pts)), key=off.__getitem__)
        if off[far] <= tol:
            break
        keep.add(far)
    return [pts[i] for i in sorted(keep)]


def build(pts: list[tuple[float, float, bool]], closed: bool) -> dict:
    """经过的点 `[(x, y, 是不是拐角)]`（mm）→ 一条子路径（mm，手柄齐全）。"""
    sub = _with_extrema(_smooth(pts, closed))
    for tol in _THIN_MM:
        if len(sub["nodes"]) <= pathquality.limit_of(sub):
            break
        fewer = _thin(pts, closed, tol, pathquality.limit_of(sub) + 1)
        sub = _with_extrema(_smooth(fewer, closed))
    return sub


def lean(sub: dict) -> dict:
    """去掉与锚点重合的手柄：直线段就写成直线段（落盘干净，也认得出原生矩形）。"""
    return {
        "closed": sub["closed"],
        "nodes": [
            {k: v for k, v in n.items() if k not in ("in", "out") or _dist(v, n["p"]) > 1e-9}
            for n in sub["nodes"]
        ],
    }


def bent(a: XY, b: XY, bend: float) -> dict:
    """a → b 的一段弧，`bend` = 拱高 / 弦长；正数往行进方向的左侧弯（从左到右画时向上）。"""
    u, d = _unit(a, b), _dist(a, b)
    mid = ((a[0] + b[0]) / 2 + u[1] * bend * d, (a[1] + b[1]) / 2 - u[0] * bend * d)
    return build([(*a, False), (*mid, False), (*b, False)], False)


# ------------------------------------------------------------------ 批量重复
def flatten(sub: dict, steps: int = _WALK_STEPS) -> list[XY]:
    """子路径（mm）→ 折线；闭合的带上收尾一段。"""
    nodes = sub["nodes"]
    if not nodes:
        return []
    out = [tuple(nodes[0]["p"])]
    for a, b in list(zip(nodes, nodes[1:])) + ([(nodes[-1], nodes[0])] if sub["closed"] else []):
        p0, p1, p2, p3 = a["p"], a["out"], b["in"], b["p"]
        if _dist(p0, p1) < 1e-9 and _dist(p2, p3) < 1e-9:
            out.append(tuple(p3))
            continue
        for s in range(1, steps + 1):
            t = s / steps
            u = 1 - t
            w = (u**3, 3 * u * u * t, 3 * u * t * t, t**3)
            out.append(
                tuple(w[0] * p0[k] + w[1] * p1[k] + w[2] * p2[k] + w[3] * p3[k] for k in (0, 1))
            )
    return out  # type: ignore[return-value]


def line_length(line: list[XY]) -> float:
    return sum(_dist(a, b) for a, b in zip(line, line[1:]))


def along(line: list[XY], closed: bool, count: int, side_mm: float) -> list[tuple[XY, float]]:
    """沿折线等距的 `count` 个位置 → `[(中心, 切线角度°)]`。开放的首尾各一个；`side_mm` 往法线方向挪：
    开放的线正数 = 行进方向左侧（从左到右画时向上），闭合的正数 = 外侧。"""
    total = line_length(line)
    if closed:
        at = [total * i / count for i in range(count)]
        area = sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(line, line[1:]))
        side_mm = side_mm if area > 0 else -side_mm  # y 朝下：面积为正 = 顺时针，左侧就是外侧
    else:
        at = [total / 2] if count == 1 else [total * i / (count - 1) for i in range(count)]
    out = []
    seg, done = 0, 0.0
    segs = [(a, b, _dist(a, b)) for a, b in zip(line, line[1:]) if _dist(a, b) > 1e-9]
    for s in at:
        while seg < len(segs) - 1 and done + segs[seg][2] < s:
            done += segs[seg][2]
            seg += 1
        a, b, d = segs[seg]
        t = min(1.0, (s - done) / d)
        u = _unit(a, b)
        x, y = a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t
        deg = math.degrees(math.atan2(u[1], u[0]))
        out.append(((x + u[1] * side_mm, y - u[0] * side_mm), deg))
    return out


def grid(cols: int, rows: int, pitch: XY, stagger: bool, jitter_mm: float, seed: str) -> list[XY]:
    """行 × 列的中心（以整片中心为原点，逐行从左到右）。"""
    rnd = random.Random(seed)
    shift = pitch[0] / 2 if stagger and rows > 1 else 0.0
    x0 = -((cols - 1) * pitch[0] + shift) / 2
    y0 = -(rows - 1) * pitch[1] / 2
    out = []
    for r in range(rows):
        for c in range(cols):
            dx, dy = (
                (rnd.uniform(-jitter_mm, jitter_mm), rnd.uniform(-jitter_mm, jitter_mm))
                if jitter_mm
                else (0.0, 0.0)
            )
            out.append((x0 + c * pitch[0] + (shift if r % 2 else 0.0) + dx, y0 + r * pitch[1] + dy))
    return out
