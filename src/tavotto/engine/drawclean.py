"""从零画的整张图落到画布时，把路径整理成人手好改的样子（ADR 0223 修订 2026-12-23）。画面不变，只换表达：

1. 锚点数量与位置：去掉直线中间多余的锚点与重合的锚点；曲线凸出锚点之外的地方补一个锚点（切开，曲线一点不变）；
   两侧手柄成一条直线的锚点标成「平滑」，拖手柄时不折出尖角。
2. 一样东西一个对象：一条路径里几段不相连的线 / 几个分开的图形拆开；细小的纹理短线（一段不到 `MARK_MM`）仍合成一条。
3. 箭头是真箭头：线端接着的实心小三角换成这根线自己的箭头头，拖线端时头跟着走。箭头头只有三档大小，取最近的一档，
   尖端位置不变；差得太多的不换。
4. 圆角矩形换成原生矩形，圆角可以直接调。

纯函数，坐标是页面毫米，对象是 `svgimport` 的画布对象（未旋转）。"""

from __future__ import annotations

import math

from ..rendercore import geometry
from . import drawanchors, mechcheck, pathquality, scenecurves, vectorgeom

PT = 25.4 / 72
#: 偏离直线多少 mm 以内的锚点算多余
FLAT_MM = 0.005
#: 每段都短于它的多段路径是纹理，不拆
MARK_MM = 4.0
#: 实心三角与原生箭头头（长 4 倍线宽、半宽 1.7 倍线宽，三档大小）差多少还能换
HEAD_RATIO = (0.55, 1.35)
HEAD_ASPECT = (0.55, 1.3)
#: 原生箭头头宽 / 长
_NATIVE_ASPECT = 2 * 1.7 / 4.0


def _d(a, b) -> float:
    return math.dist(a, b)


def _straight(a: dict, b: dict) -> bool:
    return _d(a["out"], a["p"]) < 1e-6 and _d(b["in"], b["p"]) < 1e-6


# ------------------------------------------------------------------ 锚点
def _speck(a: dict, b: dict) -> bool:
    return all(_d(a["p"], q) < pathquality.EPS_MM for q in (a["out"], b["in"], b["p"]))


def _coalesced(sub: dict) -> dict:
    """先清掉重复的采样点，首尾重合仍从原来的位置起笔。带手柄的花瓣保留。"""
    source = sub["nodes"]
    closed = sub["closed"] or (
        len(source) > 3 and _d(source[0]["p"], source[-1]["p"]) < pathquality.EPS_MM
    )
    nodes: list[dict] = []
    for i, n in enumerate(source):
        if nodes and len(nodes) + len(source) - i > 2 and _speck(nodes[-1], n):
            nodes[-1]["out"] = n["out"]
        else:
            nodes.append(dict(n))
    while closed and len(nodes) > 2 and _speck(nodes[-1], nodes[0]):
        nodes[0]["in"] = nodes.pop()["in"]
    return {"closed": closed, "nodes": nodes}


def _trim_straight(sub: dict, *, keep_start: bool = False, tol: float = FLAT_MM) -> dict:
    """去掉直线中间多余的点。只处理 _coalesced 返回的副本。"""
    nodes, closed = sub["nodes"], sub["closed"]
    least = 3 if closed else 2
    # 即使首点位于一条直边中间，也可能标记虚线的起笔位置。
    i = 1 if keep_start else 0
    while len(nodes) > least and i < len(nodes):
        if not closed and i in (0, len(nodes) - 1):
            i += 1
            continue
        a, n, b = nodes[i - 1], nodes[i], nodes[(i + 1) % len(nodes)]
        if _straight(a, n) and _straight(n, b) and _between(a["p"], n["p"], b["p"], tol):
            nodes.pop(i)
            continue
        i += 1
    return {"closed": closed, "nodes": nodes}


def _between(a, p, b, tol: float) -> bool:
    ab = _d(a, b)
    if ab < pathquality.EPS_MM:
        return False
    ux, uy = (b[0] - a[0]) / ab, (b[1] - a[1]) / ab
    along = (p[0] - a[0]) * ux + (p[1] - a[1]) * uy
    off = abs((p[0] - a[0]) * uy - (p[1] - a[1]) * ux)
    return off <= tol and 0 <= along <= ab


#: 两侧手柄差不到这么多（弧度，10°）= 想画平滑；对齐后曲线挪动不超过 `_UNSEEN_MM` 才对齐
_NEARLY_SMOOTH = math.radians(10)
_UNSEEN_MM = 0.35
#: 弯箭头延长到尖上时，原来的弧线最多偏这么多
_ON_CURVE_MM = 0.1


def _mark_smooth(sub: dict) -> dict:
    """两侧手柄成一条直线的锚点 = 平滑点。"""
    for n in sub["nodes"]:
        a = (n["p"][0] - n["in"][0], n["p"][1] - n["in"][1])
        b = (n["out"][0] - n["p"][0], n["out"][1] - n["p"][1])
        la, lb = math.hypot(*a), math.hypot(*b)
        if la < pathquality.EPS_MM or lb < pathquality.EPS_MM:
            continue
        turn = math.degrees(math.atan2(a[0] * b[1] - a[1] * b[0], a[0] * b[0] + a[1] * b[1]))
        n["smooth"] = abs(turn) <= pathquality.SMOOTH_WARN_DEG
    return sub


def _line_up(sub: dict) -> dict:
    """看着平滑、两侧手柄却差几度的锚点：转到一条直线上。

    不转的话拖一侧手柄另一侧不跟着走，一改就折出尖角。短的一侧多转、长的少转，两侧手柄端移动一样多；
    差得多的是真拐角、曲线会挪得看得出来的，都不动。"""
    nodes = []
    for n in sub["nodes"]:
        a = (n["in"][0] - n["p"][0], n["in"][1] - n["p"][1])
        b = (n["out"][0] - n["p"][0], n["out"][1] - n["p"][1])
        la, lb = math.hypot(*a), math.hypot(*b)
        if min(la, lb) >= pathquality.EPS_MM:
            turn = math.atan2(b[0] * a[1] - b[1] * a[0], -(a[0] * b[0] + a[1] * b[1]))
            # 一段的两个手柄都挪 d 时，曲线最多挪 3t(1-t)·d ≤ 3/4 d
            moved = abs(turn) * la * lb / (la + lb) * 3 / 4
            if abs(turn) <= _NEARLY_SMOOTH and moved <= _UNSEEN_MM:
                ta, tb = turn * lb / (la + lb), -turn * la / (la + lb)
                n = {**n, "in": _turned(n["p"], a, ta), "out": _turned(n["p"], b, tb)}
        nodes.append(n)
    return {**sub, "nodes": nodes}


def _turned(p: tuple, v: tuple, t: float) -> tuple[float, float]:
    c, s = math.cos(t), math.sin(t)
    return (p[0] + v[0] * c - v[1] * s, p[1] + v[0] * s + v[1] * c)


def _anchors(sub: dict, *, keep_start: bool = False) -> dict:
    sub = _coalesced(sub)
    limit = drawanchors.deviation_limit(sub)
    if compacted := drawanchors.compact(sub, limit):
        # 已逐段核对过误差，不能再移动手柄。
        return _mark_smooth(scenecurves.with_extrema(compacted))
    # 拒绝拟合后，去多余直线节点也不能用比刚才更宽的容差。
    sub = _trim_straight(sub, keep_start=keep_start, tol=min(FLAT_MM, limit))
    return _mark_smooth(scenecurves.with_extrema(_line_up(sub)))


# ------------------------------------------------------------------ 拆开
def _box(sub: dict) -> tuple[float, float, float, float]:
    pts = scenecurves.flatten(sub)
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


def _apart(boxes: list[tuple], gap: float) -> bool:
    return all(
        a[2] + gap < b[0] or b[2] + gap < a[0] or a[3] + gap < b[1] or b[3] + gap < a[1]
        for i, a in enumerate(boxes)
        for b in boxes[i + 1 :]
    )


def _pieces(o: dict) -> tuple[list[dict], bool]:
    """暂时分开认箭头，顺便记录是否为多个小笔画组成的纹理。只换算一次。"""
    if (
        o.get("type") != "path"
        or len(o["subpaths"]) < 2
        or o.get("fillGradient")
        or o.get("strokeGradient")
    ):
        return [o], False
    subs = [s for s in vectorgeom.path_to_mm(o) if len(s["nodes"]) >= 2]
    if len(subs) < 2:
        return [o], False
    # 半透明的、有填充的可能围出孔。接触处不能拆。
    solid = all(o.get(k) in (None, 1) for k in ("opacity", "strokeOpacity", "fillOpacity"))
    boxes = [_box(s) for s in subs]
    if o.get("fill") or not solid:
        gap = 0.0 if o.get("stroke") is False else float(o["strokePt"]) * PT
        if not _apart(boxes, gap):
            return [o], False
    made = []
    for k, sub in enumerate(subs):
        part = vectorgeom.path_from_mm({**o, "id": f"{o['id']}_{k}"}, [sub])
        if part is None:
            return [o], False
        made.append(part)
    tiny = len(made) == len(o["subpaths"]) and all(
        max(b[2] - b[0], b[3] - b[1]) < MARK_MM for b in boxes
    )
    return made, tiny


# ------------------------------------------------------------------ 箭头
def _head(o: dict) -> tuple | None:
    """单个实心等腰三角 → `(底边中点, 长, 宽, 单位方向, 颜色)`。"""
    if o.get("type") != "path" or not o.get("fill") or o.get("fillGradient"):
        return None
    if o.get("stroke") is not False and o.get("color") != o["fill"]:
        return None
    subs = vectorgeom.path_to_mm(o)
    if len(subs) != 1:
        return None
    sub = _trim_straight(_coalesced({**subs[0], "closed": True}))
    n = sub["nodes"]
    if len(n) != 3 or not all(_straight(n[k], n[(k + 1) % 3]) for k in range(3)):
        return None
    p = [q["p"] for q in n]
    best = None
    for k in range(3):
        tip, b, c = p[k], p[(k + 1) % 3], p[(k + 2) % 3]
        s, t, wide = _d(tip, b), _d(tip, c), _d(b, c)
        mid = ((b[0] + c[0]) / 2, (b[1] + c[1]) / 2)
        long = _d(tip, mid)
        if long < 1e-3 or abs(s - t) > 0.06 * max(s, t):
            continue
        fit = abs(math.log(max(wide / long, 1e-6) / _NATIVE_ASPECT))
        if best is None or fit < best[0]:
            u = ((tip[0] - mid[0]) / long, (tip[1] - mid[1]) / long)
            best = (fit, (mid, long, wide, u, o["fill"], tip))
    return best[1] if best else None


def _line_ends(o: dict) -> list[tuple]:
    """开放的线的两端 → `(哪一端, 点, 朝外的单位方向)`。"""
    if o.get("type") == "arrow":
        a, b = (
            (o["x"] + o[k]["rx"] * o["w"], o["y"] + o[k]["ry"] * o["h"]) for k in ("start", "end")
        )
        back = [a, b]
    elif o.get("type") == "path" and not o.get("fill") and len(o["subpaths"]) == 1:
        sub = vectorgeom.path_to_mm(o)[0]
        if sub["closed"] or len(sub["nodes"]) < 2:
            return []
        back = scenecurves.flatten(sub)
    else:
        return []
    out = []
    for name, line in (("End", back), ("Start", back[::-1])):
        tip = line[-1]
        prev = next((q for q in reversed(line) if _d(q, tip) > 1e-3), None)
        if prev is not None:
            long = _d(prev, tip)
            out.append((name, tip, ((tip[0] - prev[0]) / long, (tip[1] - prev[1]) / long)))
    return out


def line_ends(o: dict) -> tuple | None:
    """一条线的 `(起点, 终点)`；闭合的、填色的不是线。"""
    at = {name: p for name, p, _out in _line_ends(o)}
    return (at["Start"], at["End"]) if len(at) == 2 else None


def _size(o: dict, long: float, wide: float) -> str | None:
    ratio = long / (4.0 * float(o["strokePt"]) * PT)
    aspect = wide / long / _NATIVE_ASPECT
    name, factor = min(
        geometry.HEAD_SIZE_FACTOR.items(), key=lambda kv: abs(math.log(ratio / kv[1]))
    )
    near = HEAD_RATIO[0] <= ratio / factor <= HEAD_RATIO[1]
    return name if near and HEAD_ASPECT[0] <= 1 / aspect <= HEAD_ASPECT[1] else None


# 与原来逐个细算的 141 个参数同序。权重只用于粗筛，不参与接纳或写回。
_TIP_SPANS = tuple(
    (t, (1 - t) ** 3, 3 * t * (1 - t) ** 2, 3 * t**2 * (1 - t), t**3)
    for t in (0.8 + k / 200 for k in range(141))
)


def _tip_candidates(curve: tuple, tip, trim: float):
    """曲线上试探点到尖端的距离，必须落在以回缩量为半径的薄环内。

    推出的向量长度是 trim，剩下误差不超过 _ON_CURVE_MM。由反三角不等式可排除环外的点。
    粗筛用多项式直接求值，细算保留原来的逐次插值。参数最远到 1.5，权重绝对值和 ≤ 8，
    按坐标量级留出浮点余量。接近边界的点仍走细算。
    """
    (ax, ay), (bx, by), (cx, cy), (dx, dy) = curve
    x, y = tip
    scale = max(1.0, abs(trim), abs(x), abs(y), *(abs(v) for p in curve for v in p))
    tol = _ON_CURVE_MM + 1e-9 * scale
    lo = max(0.0, abs(trim) - tol)
    hi = abs(trim) + tol
    lo2, hi2 = lo * lo, hi * hi
    for t, a, b, c, d in _TIP_SPANS:
        u = a * ax + b * bx + c * cx + d * dx - x
        v = a * ay + b * by + c * cy + d * dy - y
        if lo2 <= u * u + v * v <= hi2:
            yield t


def _run_on(curve: tuple, tip, trim: float) -> tuple | None:
    """一段弯的箭杆 + 尖端 `tip` → 新的两个手柄，尖端就是新的端点。到不了回 None。

    画的时候端点与手柄会一起沿切线缩回 `trim`（`geometry.path_segments`），所以先顺着原来的弯延长（或截短）到
    「离尖 `trim`」的地方，再把端点与手柄推出去 `trim`：**画出来的**弧线与原来重合，偏差不超过 `_ON_CURVE_MM`。"""

    def at(p, q, t):
        return (p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t)

    best = None
    for t in _tip_candidates(curve, tip, trim):
        a, b, c = (at(curve[i], curve[i + 1], t) for i in range(3))
        d, e = at(a, b, t), at(b, c, t)
        end = at(d, e, t)
        long = _d(d, end)
        if long < pathquality.EPS_MM:
            continue
        push = ((end[0] - d[0]) / long * trim, (end[1] - d[1]) / long * trim)
        off = (tip[0] - end[0] - push[0], tip[1] - end[1] - push[1])
        far = math.hypot(*off)
        if best is None or far < best[0]:
            best = (far, a, (d[0] + push[0] + off[0], d[1] + push[1] + off[1]))
    return best[1:] if best is not None and best[0] <= _ON_CURVE_MM else None


def _reach(o: dict, which: str, tip, size: str) -> dict | None:
    """线的这一端伸到三角的尖上（箭头头按尖端画，线自己会回缩）。"""
    if o["type"] == "arrow":
        ends = {
            k: (o["x"] + o[k]["rx"] * o["w"], o["y"] + o[k]["ry"] * o["h"])
            for k in ("start", "end")
        }
        ends[which.lower()] = tip
        (ax, ay), (bx, by) = ends["start"], ends["end"]
        x, y = min(ax, bx), min(ay, by)
        w, h = max(abs(ax - bx), 0.01), max(abs(ay - by), 0.01)
        at = {
            k: {"rx": round((q[0] - x) / w, 6), "ry": round((q[1] - y) / h, 6)}
            for k, q in ends.items()
        }
        return {**o, "x": round(x, 6), "y": round(y, 6), "w": round(w, 6), "h": round(h, 6), **at}
    trim = (
        4.0 * float(o["strokePt"]) * PT
        * geometry.HEAD_SIZE_FACTOR[size] * geometry.HEAD_TRIM["triangle"]
    )  # fmt: skip
    sub = vectorgeom.path_to_mm(o)[0]
    nodes = sub["nodes"]
    end, mate, near, far = (
        (nodes[-1], nodes[-2], "in", "out") if which == "End" else (nodes[0], nodes[1], "out", "in")
    )
    if _straight(*((mate, end) if which == "End" else (end, mate))):
        end["p"] = end[near] = end[far] = tip
    elif (longer := _run_on((mate["p"], mate[far], end[near], end["p"]), tip, trim)) is not None:
        mate[far], end[near] = longer
        end["p"] = end[far] = tip
    else:  # 顺着弯到不了尖上：接一小段直的，原来的弧线不动
        new = {"p": tip, "in": tip, "out": tip, "smooth": False}
        nodes.insert(len(nodes) if which == "End" else 0, new)
    return vectorgeom.path_from_mm(o, [sub])


def _extent(o: dict) -> tuple[float, float, float, float]:
    """画到的范围（mm，算上描边与已经接上的箭头头）。"""
    pad = (
        0.0
        if o.get("type") == "text" or o.get("stroke") is False
        else float(o.get("strokePt") or 0)
    )
    headed = any((o.get(f"head{w}") or "none") != "none" for w in ("Start", "End"))
    pad *= PT * (2.5 if headed else 0.5)
    return o["x"] - pad, o["y"] - pad, o["x"] + o["w"] + pad, o["y"] + o["h"] + pad


def _owner(o: dict) -> tuple:
    # 单层组在导入器里只写 groupId。多层组由整条祖先链决定。
    return tuple(o.get("groupPath") or ([o["groupId"]] if o.get("groupId") else []))


def _edged(heads: dict) -> set[int]:
    if len(heads) < 2:
        return set()
    from .drawindex import Points

    # 两个三角叠在一起是给箭头镶边：换成三档大小就对不齐了，两层都不动
    # 各从自己的半径找一次，任一侧足够大就把两者同时留下。
    centers = Points((i, h[0]) for i, h in heads.items())
    edged: set[int] = set()
    for i, a in heads.items():
        radius = 0.6 * a[1]
        for j in centers.near(a[0], radius):
            if i == j:
                continue
            b = heads[j]
            if _d(a[0], b[0]) < radius and a[3][0] * b[3][0] + a[3][1] * b[3][1] > 0.9:
                edged.update((i, j))
    return edged


def _join_heads(objs: list[dict]) -> list[dict]:
    """线端 + 实心三角 → 带箭头头的线。空间索引只筛候选，不改变最终的几何与图层判据。"""
    heads = {i: h for i, o in enumerate(objs) if (h := _head(o)) is not None}
    if not heads:
        return objs
    from .drawindex import Layers, Points

    rows: dict[tuple, list] = {}
    ends = {}
    for i, o in enumerate(objs):
        if (
            i in heads
            or o.get("strokeOpacity") not in (None, 1)
            or o.get("strokeGradient")
            or o.get("stroke") is False
            or not o.get("strokePt")
        ):
            continue
        if at := _line_ends(o):
            ends[i] = at
            candidates = rows.setdefault((_owner(o), o["color"]), [])
            candidates.extend((i, p) for _, p, _ in at)
    if not rows:
        return objs
    # 小图和每组只有一两根杆的图保留原排列直接核对，避免给单个对象维护索引。
    lines = {
        key: Points(points) for key, points in rows.items() if len(points) > 8 and len(heads) > 1
    }
    layers = Layers(objs, _extent)
    edged = _edged(heads)
    last = next(reversed(heads))
    gone: set[int] = set()
    for i, head in heads.items():
        o = objs[i]
        if i in edged or o.get("fillOpacity") not in (None, 1):
            continue
        mid, long, wide, u, color, tip = head
        key = _owner(o), color
        if key not in rows or not wide or o.get("strokeGradient"):
            continue
        index = lines.get(key)
        if index is None:
            candidates = dict.fromkeys(k for k, _ in rows[key])
        else:
            # 从底边中心到所有合法位置的上界，覆盖倾斜的头和侧向容差。
            radius = math.hypot(1.02 * long, 0.12 * wide) + 1e-8
            candidates = index.near(mid, radius)
        best = None
        for k in candidates:
            line = objs[k]
            if line.get("opacity") != o.get("opacity"):
                continue
            for which, at, out in ends[k]:
                if (line.get(f"head{which}") or "none") != "none":
                    continue
                dx, dy = at[0] - mid[0], at[1] - mid[1]
                along, off = dx * u[0] + dy * u[1], abs(dx * u[1] - dy * u[0])
                # 线端在底边附近到尖之间，横向不偏，方向差不到 15°
                if not (-0.25 * long <= along <= 1.02 * long) or off > 0.12 * wide:
                    continue
                if out[0] * u[0] + out[1] * u[1] < 0.966:
                    continue
                distance = off + abs(along)
                if best is not None and distance >= best[0]:
                    continue
                size = _size(line, long, wide)
                if size is not None and not layers.blocked(i, k):
                    best = (distance, k, which, size)
        if best is None:
            continue
        _far, k, which, size = best
        made = _reach(objs[k], which, tip, size)
        if made is None:
            continue
        made[f"head{which}"] = "triangle"
        if size != "medium":
            made[f"headSize{which}"] = size
        if made["type"] == "arrow":
            made["head"] = "end"
            made.setdefault("headStart", "none")
        objs[k] = made
        gone.add(i)
        if i == last:
            break
        # 一根杆可能两头都有箭头。接过一次以后，另一端的位置、切线和遮挡仍按当前图算。
        after = _line_ends(made)
        if index is not None:
            for (_, was, _), (_, now, _) in zip(ends[k], after):
                index.move(k, was, now)
        ends[k] = after
        layers.changed(k)
    return [o for i, o in enumerate(objs) if i not in gone]


# ------------------------------------------------------------------ 圆角矩形
def _rounded(o: dict) -> dict:
    """8 个锚点的圆角矩形 → 原生矩形 + 圆角半径；四角不一样大、不是圆弧的不动。"""
    if o.get("type") != "path" or o.get("fillRule") or len(o["subpaths"]) != 1:
        return o
    sub = vectorgeom.path_to_mm(o)[0]
    n = sub["nodes"]
    if not sub["closed"] or len(n) != 8:
        return o
    first = 0 if _straight(n[0], n[1]) else 1
    x0, y0, x1, y1 = o["x"], o["y"], o["x"] + o["w"], o["y"] + o["h"]
    if mechcheck.is_dashed(o):
        # geometry.rounded_rect_segments 的第一段是上边，从左上圆角的切点向右。
        start, following = n[0]["p"], n[1]["p"]
        if first or abs(start[1] - y0) > FLAT_MM or following[0] <= start[0]:
            return o
    radii = []
    for k in range(4):
        a, b, c = n[(first + 2 * k) % 8], n[(first + 2 * k + 1) % 8], n[(first + 2 * k + 2) % 8]
        if (
            not _straight(a, b)
            or min(abs(a["p"][0] - b["p"][0]), abs(a["p"][1] - b["p"][1])) > 0.02
        ):
            return o
        rx, ry = abs(b["p"][0] - c["p"][0]), abs(b["p"][1] - c["p"][1])
        corner = min(
            ((x, y) for x in (x0, x1) for y in (y0, y1)),
            key=lambda q: _d(q, b["p"]) + _d(q, c["p"]),
        )
        # 两个端点都落在边上，手柄指着角，长度是圆弧的
        for e, key in ((b, "out"), (c, "in")):
            r = _d(e["p"], corner)
            want = tuple(e["p"][i] + (corner[i] - e["p"][i]) * mechcheck._KAPPA for i in (0, 1))  # noqa: SLF001
            if abs(r - rx) > 0.05 or _d(e[key], want) > 0.05:
                return o
        radii += [rx, ry]
    if max(radii) - min(radii) > 0.05:
        return o
    made = mechcheck.as_shape(o, "rect")
    made.pop("lineJoin", None)  # 圆角处处相切，拐角样式画不出区别
    return {**made, "cornerRadius": round(sum(radii) / 8, 3)}


# ------------------------------------------------------------------ 总入口
def line_texture(obj: dict) -> bool:
    """交叉的电荷短线或并排的刻纹。每一笔隐式闭合后都严格没有面积。

    两锚点也能用手柄围出曲面。不用浮点容差，子路径里有一笔说不准就保留整个对象。
    """
    if obj.get("type") != "path" or len(obj.get("subpaths") or ()) < 2:
        return False
    for sub in obj["subpaths"]:
        nodes = sub["nodes"]
        if sub.get("closed") or len(nodes) != 2:
            return False
        a, b = nodes
        if a["p"] == b["p"] or a.get("out", a["p"]) != a["p"] or b.get("in", b["p"]) != b["p"]:
            return False
    return True


def fresh_stroke(obj: dict) -> dict:
    """新画笔画只带描边。先做完箭头配对和纹理归组，避免把正号拆成两个对象。

    SVG 缺省或继承的填充在直线组上看不出来，拖出手柄时却会多出一块黑色。
    普通导入、原对象回读和作者手动设的颜色不经过这里。
    """
    if (
        not obj.get("fill")
        or obj.get("fillGradient")
        or obj.get("clipMask")
        or obj.get("stroke") is False
        or obj.get("strokeOpacity") == 0
        or obj.get("opacity") == 0
        or not obj.get("color")
        or not obj.get("strokePt")
        or not line_texture(obj)
    ):
        return obj
    clean = {**obj, "fill": None}  # 原生路径必填，可为空
    clean.pop("fillOpacity", None)
    return clean


def _tidied(o: dict) -> dict:
    keep_start = mechcheck.is_dashed(o)
    subs = [_anchors(s, keep_start=keep_start) for s in vectorgeom.path_to_mm(o)]
    return vectorgeom.path_from_mm(o, subs) or o


def tidy_paths(objs: list[dict], budget: int) -> list[dict]:
    """→ 整理后的对象。`budget` = 一次最多落多少个对象：拆开会超出就不拆。"""

    # 锚点先整理好：接上箭头头以后再切曲线，画的时候缩回去的那一段就对不上原来的弯了。
    objs = [_tidied(o) if o.get("type") == "path" else o for o in objs]
    split = []
    textures = {}
    for o in objs:
        parts, tiny = _pieces(o)
        if tiny:
            textures[o["id"]] = o
        split.extend(mechcheck.as_native(p) for p in parts)
    done = _regroup(textures, _join_heads(split))
    if len(done) > budget:
        done = list(objs)
    return [_rounded(mechcheck.as_native(o)) if o.get("type") == "path" else o for o in done]


def _regroup(textures: dict[str, dict], after: list[dict]) -> list[dict]:
    """只还原所有笔画尚在、而且没当箭杆的纹理。每组只统计一次。"""
    if not textures:
        return after
    counts: dict[str, int] = {}
    headed: set[str] = set()
    for o in after:
        root = o["id"].rpartition("_")[0]
        if root not in textures or o["id"] in textures:
            continue
        counts[root] = counts.get(root, 0) + 1
        if any((o.get(f"head{w}") or "none") != "none" for w in ("Start", "End")):
            headed.add(root)
    keep = {k for k, n in counts.items() if k not in headed and n == len(textures[k]["subpaths"])}
    out, put = [], set()
    for o in after:
        root = o["id"].rpartition("_")[0]
        if root not in keep or o["id"] in textures:
            out.append(o)
        elif root not in put:
            put.add(root)
            out.append(textures[root])
    return out
