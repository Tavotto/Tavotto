"""有固定列角色的专业图（ADR 0178 修订 2026-12-23）：气泡、事件栅格、蜂群、信号堆叠、山脊、雷达、桑基、网络、饼、三维曲线。

三部分：

* **几何**（`SPECIAL_FUNCTIONS`，运行时函数）：把表变成要画的线、点、线段、多边形。父进程算期望值与生成的脚本调用同一份源码，所以画出来的每个顶点都核得了；
* **认表**（`readings`）：按列名与取值判断一张表是哪几种，认不准就不认；
* **写脚本**（`render`）与**期望指纹**（`expected`）。

每个几何函数都返回 `{"shapes": [...], ...}`，一个 shape 是 `{"k", "name", "color", "xy"}`：`line` 折线、`points` 散点（可带 `c`）、`segs` 每两点一段、
`poly` 一个多边形、`line3` 三维折线。
"""

from __future__ import annotations

import math
import re

from . import ai_data_figure as adf
from .ai_data_figure import parse_cell


# =========================================================================== 几何（内嵌进公共模块）
def special_columns(header, rows, cols):
    """按列取出：数值列是浮点数，其余是去掉首尾空白的文字；`None` 的位置还是 `None`。"""
    out = []
    for c in cols:
        if c is None:
            out.append(None)
            continue
        i = header.index(c)
        cells = [r[i].strip() for r in rows]
        parsed = [parse_cell(v) for v in cells]
        numeric = all(k == "numeric" for k, _v in parsed)
        out.append([v for _k, v in parsed] if numeric else cells)
    return out


def bubble_shapes(header, rows, cols):
    """气泡：面积与第三个量成正比（半径按平方根）。`legend` 是最小、中间、最大三个实际取值与各自的面积。"""
    xs, ys, sizes, groups = special_columns(header, rows, cols)
    top = max(sizes)
    names = list(dict.fromkeys(groups)) if groups else [""]
    shapes = []
    for gi, g in enumerate(names):
        idx = [i for i in range(len(xs)) if not groups or groups[i] == g]
        shapes.append(
            {
                "k": "points",
                "name": g,
                "color": gi,
                "xy": [(xs[i], ys[i]) for i in idx],
                "s": [260.0 * sizes[i] / top for i in idx],
            }
        )
    order = sorted(set(sizes))
    picked = list(dict.fromkeys([order[0], order[len(order) // 2], order[-1]]))
    return {
        "shapes": shapes,
        "names": [n for n in names if n],
        "legend": [(v, 260.0 * v / top) for v in picked],
    }


def raster_shapes(header, rows, cols):
    """事件栅格：每次试验一行、每个事件一条短竖线；同一条件的试验排在一起。时间那一格空着的行是没有事件的试验：留一行空的。"""
    at = header.index(cols[0])
    times = [parse_cell(r[at])[1] if r[at].strip() else None for r in rows]
    _times, trials, groups = special_columns(header, rows, cols)
    trials = [str(t) for t in trials]
    names = list(dict.fromkeys(groups)) if groups else [""]
    shapes, blocks, row = [], [], 0
    for gi, g in enumerate(names):
        mine = [i for i in range(len(times)) if not groups or groups[i] == g]
        order = {t: k for k, t in enumerate(dict.fromkeys(trials[i] for i in mine))}
        xy = []
        for i in mine:
            if times[i] is not None:
                y = row + order[trials[i]]
                xy += [(times[i], y - 0.4), (times[i], y + 0.4)]
        shapes.append({"k": "segs", "name": g, "color": gi, "xy": xy})
        blocks.append((g, row, row + len(order)))
        row += len(order)
    return {"shapes": shapes, "blocks": blocks, "rows": row}


def swarm_shapes(header, rows, cols):
    """蜂群：每个特征一行（表里的先后）、横轴是贡献值；同一处的点上下错开。颜色是特征值在**这个特征自己**的最小到最大之间的位置（0–1）。"""
    features, values, colors = special_columns(header, rows, cols)
    names = list(dict.fromkeys(features))
    lo, hi = min(values), max(values)
    step = (hi - lo) / 90 or 1.0
    shapes = []
    for k, name in enumerate(names):
        idx = [i for i in range(len(values)) if features[i] == name]
        seen = {}
        slots = []
        for i in idx:
            b = round((values[i] - lo) / step)
            n = seen.get(b, 0)
            seen[b] = n + 1
            slots.append((n + 1) // 2 * (1 if n % 2 else -1))
        room = 0.4 / max(4, max(abs(n) for n in slots))
        shape = {
            "k": "points",
            "name": name,
            "color": 0,
            "xy": [(values[i], k + n * room) for i, n in zip(idx, slots)],
        }
        if colors:
            mine = [colors[i] for i in idx]
            a, z = min(mine), max(mine)
            shape["c"] = [(v - a) / (z - a) if z > a else 0.5 for v in mine]
        shapes.append(shape)
    return {"shapes": shapes, "names": names}


def nice_step(v):
    """不小于 `v` 的 1 / 2 / 5 × 10ⁿ。"""
    base = 10.0 ** math.floor(math.log10(v))
    return next(m * base for m in (1, 2, 5, 10) if m * base >= v * (1 - 1e-9))


def stack_shapes(header, rows, cols, ridge=False):
    """信号堆叠 / 山脊：每个通道（条件）一条线，依次错开同样的距离，第一条在最上面。只平移、不缩放；`step` 是错开的距离。"""
    xs, names_of, ys = special_columns(header, rows, cols)
    names = list(dict.fromkeys(names_of))
    lines = {}
    for x, n, y in zip(xs, names_of, ys):
        lines.setdefault(n, []).append((x, y))
    if ridge:
        step = 0.6 * max(max(y for _x, y in pts) for pts in lines.values())
        middle = {n: 0.0 for n in names}
    else:
        spans = sorted(max(y for _x, y in p) - min(y for _x, y in p) for p in lines.values())
        step = nice_step(0.7 * spans[len(spans) // 2])
        middle = {n: sorted(y for _x, y in lines[n])[len(lines[n]) // 2] for n in names}
    shapes = []
    for k, n in enumerate(names):
        base = (len(names) - 1 - k) * step
        shapes.append(
            {
                "k": "line",
                "name": n,
                "color": k,
                "base": base,
                "xy": [(x, y - middle[n] + base) for x, y in lines[n]],
            }
        )
    return {"shapes": shapes, "names": names, "step": step}


def offset_shapes(header, rows, cols):
    """几条谱线上下错开：每条减去自己的最小值再抬高同样的距离，第一列在最上面。只平移、不缩放；`bar` 是比例尺的长度。"""
    xs, *ys = special_columns(header, rows, cols)
    names = list(cols[1:])
    step = 1.08 * max(max(y) - min(y) for y in ys)
    shapes = []
    for k, (n, y) in enumerate(zip(names, ys)):
        base, low = (len(names) - 1 - k) * step, min(y)
        shapes.append(
            {
                "k": "line",
                "name": n,
                "color": k,
                "base": base,
                "at": base - low + sorted(y)[len(y) // 2],  # 名字对着谱线平的那一段
                "xy": [(a, b - low + base) for a, b in zip(xs, y)],
            }
        )
    return {"shapes": shapes, "names": names, "bar": nice_step(0.3 * step)}


def radar_shapes(header, rows, cols):
    """雷达：每个指标一个方向（从正上方起顺时针），每个系列一条闭合的线；所有指标共用同一个从 0 起的刻度，不各自归一化。"""
    metrics, *series = special_columns(header, rows, cols)
    n = len(metrics)
    angles = [2 * math.pi * i / n for i in range(n)]
    shapes = [
        {
            "k": "line",
            "name": name,
            "color": k,
            "xy": [*zip(angles, vals), (2 * math.pi, vals[0])],
        }
        for k, (name, vals) in enumerate(zip(cols[1:], series))
    ]
    return {"shapes": shapes, "angles": angles, "metrics": metrics, "names": list(cols[1:])}


def flow_layers(links):
    """有向无环的流：每个结点在第几层（离源头最远的那条路）；有环 = None。`links` 是 `[(源, 目标, 量)…]`。"""
    nodes = list(dict.fromkeys(n for a, b, _v in links for n in (a, b)))
    layer = {n: 0 for n in nodes}
    for _round in range(len(nodes)):
        moved = False
        for a, b, _v in links:
            if layer[b] < layer[a] + 1:
                layer[b] = layer[a] + 1
                moved = True
        if not moved:
            return layer
    return None


def sankey_shapes(header, rows, cols):
    """桑基：结点按层从左到右、层内按表里的先后；结点的高与每条流的宽都和量成正比，同一把尺子。"""
    links = list(zip(*special_columns(header, rows, cols)))
    layer = flow_layers(links)
    nodes = list(layer)
    size = {
        n: max(sum(v for a, _b, v in links if a == n), sum(v for _a, b, v in links if b == n))
        for n in nodes
    }
    columns = [[n for n in nodes if layer[n] == k] for k in range(max(layer.values()) + 1)]
    tall = max(sum(size[n] for n in c) for c in columns)
    gap = 0.06 * tall
    high = max(sum(size[n] for n in c) + gap * (len(c) - 1) for c in columns)
    top, wide = {}, 0.06
    for c in columns:
        y = high - (high - sum(size[n] for n in c) - gap * (len(c) - 1)) / 2
        for n in c:
            top[n] = y
            y -= size[n] + gap
    colors = {n: i for c in columns for i, n in enumerate(c)}
    left = {n: top[n] for n in nodes}
    right = {n: top[n] for n in nodes}
    shapes = []
    rank = {n: i for i, n in enumerate(nodes)}
    starts, ends = {}, {}
    for i in sorted(range(len(links)), key=lambda i: (rank[links[i][0]], rank[links[i][1]])):
        a, _b, v = links[i]
        starts[i] = right[a]
        right[a] -= v
    for i in sorted(range(len(links)), key=lambda i: (rank[links[i][1]], rank[links[i][0]])):
        _a, b, v = links[i]
        ends[i] = left[b]
        left[b] -= v
    for i, (a, b, v) in enumerate(links):
        x0, x1 = layer[a] + wide, layer[b] - wide
        ts = [t / 24 for t in range(25)]
        ease = [t * t * (3 - 2 * t) for t in ts]
        upper = [
            (x0 + (x1 - x0) * t, starts[i] + (ends[i] - starts[i]) * e) for t, e in zip(ts, ease)
        ]
        lower = [(x, y - v) for x, y in reversed(upper)]
        shapes.append(
            {
                "k": "poly",
                "name": f"{a} → {b}",
                "color": colors[a],
                "xy": upper + lower,
                "alpha": 0.35,
            }
        )
    for n in nodes:
        x, y, h = layer[n], top[n], size[n]
        box = [(x - wide, y), (x + wide, y), (x + wide, y - h), (x - wide, y - h)]
        shapes.append({"k": "poly", "name": n, "color": colors[n], "xy": box, "alpha": 1.0})
    last = len(columns) - 1
    marks = [(n, layer[n], top[n] - size[n] / 2, layer[n] == last and last > 0) for n in nodes]
    return {"shapes": shapes, "marks": marks, "layers": len(columns), "high": high, "wide": wide}


def network_shapes(header, rows, cols):
    """环形网络：结点等距排在圆上（同组相邻、顺时针），每条连线向圆心弯，一来一回的两条各弯向一侧；线宽与权重的绝对值成正比，正负分色。每个分格各画自己的连线，结点位置相同。"""
    panel_of, sources, targets, weights, signs, sgroups, tgroups = special_columns(
        header, rows, cols
    )
    group = {}
    for col, gcol in ((sources, sgroups), (targets, tgroups)):
        for i, n in enumerate(col):
            group.setdefault(n, gcol[i] if gcol else "")
    kinds = list(dict.fromkeys(group.values()))
    nodes = [n for g in kinds for n in group if group[n] == g]
    at = {}
    for i, n in enumerate(nodes):
        t = math.pi / 2 - 2 * math.pi * i / len(nodes)
        at[n] = (math.cos(t), math.sin(t))
    panels = list(dict.fromkeys(panel_of)) if panel_of else [""]
    top = max(abs(w) for w in weights)
    minus = [w < 0 for w in weights]
    for i, v in enumerate(signs or []):
        minus[i] = minus[i] or (
            v.lower().startswith(("neg", "-", "\u2212", "负")) if isinstance(v, str) else v < 0
        )
    out = []
    drawn = set(zip(panel_of or [""] * len(sources), sources, targets))
    for p in panels:
        lines = []
        for i, (a, b) in enumerate(zip(sources, targets)):
            if panel_of and panel_of[i] != p:
                continue
            (x0, y0), (x1, y1) = at[a], at[b]
            cx, cy = 0.2 * (x0 + x1) / 2, 0.2 * (y0 + y1) / 2
            if (p, b, a) in drawn:  # 不错开的话两条走同一条弧，后画的盖住先画的
                far = math.hypot(x1 - x0, y1 - y0)
                bend = min(0.14, 0.25 * far) / far
                cx, cy = cx + bend * (y0 - y1), cy + bend * (x1 - x0)
            pts = []
            for k in range(3, 38):
                t = k / 40
                u = 1 - t
                pts.append(
                    (
                        u * u * x0 + 2 * u * t * cx + t * t * x1,
                        u * u * y0 + 2 * u * t * cy + t * t * y1,
                    )
                )
            lines.append(
                {
                    "k": "line",
                    "name": f"{a} → {b}",
                    "color": 1 if minus[i] else 0,
                    "panel": p,
                    "xy": pts,
                    "w": 0.5 + 2.5 * abs(weights[i]) / top,
                }
            )
        out += lines
    used = [(name, c) for name, c in (("+", 0), ("\u2212", 1)) if any(s["color"] == c for s in out)]
    return {
        "shapes": out,
        "panels": panels,
        "nodes": [(n, *at[n]) for n in nodes],
        "signs": used,
    }


def pie_shapes(header, rows, cols):
    """饼：从正上方起顺时针、按表里的先后；`marks` 是每一块的名字、百分比与标注位置。"""
    names, values = special_columns(header, rows, cols)
    total = sum(values)
    shapes, marks, done = [], [], 0.0
    for k, (n, v) in enumerate(zip(names, values)):
        a, b = done / total, (done + v) / total
        done += v
        turns = [a + (b - a) * i / 60 for i in range(61)]
        arc = [(math.sin(2 * math.pi * t), math.cos(2 * math.pi * t)) for t in turns]
        shapes.append({"k": "poly", "name": n, "color": k, "xy": [(0.0, 0.0), *arc], "alpha": 1.0})
        mid = math.pi * (a + b)
        marks.append((n, 100 * v / total, math.sin(mid), math.cos(mid)))
    return {"shapes": shapes, "marks": marks}


def curves3_shapes(header, rows, cols):
    """三维里一排平行的曲线：每个系列固定在自己的位置上（`cols` = 横轴、位置、竖轴、系列）。"""
    xs, at, zs, names_of = special_columns(header, rows, cols)
    names = list(dict.fromkeys(names_of))
    shapes = [
        {
            "k": "line3",
            "name": n,
            "color": k,
            "xy": [(x, p, z) for x, p, z, m in zip(xs, at, zs, names_of) if m == n],
        }
        for k, n in enumerate(names)
    ]
    return {"shapes": shapes, "names": names}


def ridges3_shapes(header, rows, cols):
    """立体山脊：每个条件一条密度曲线，排在它自己的位置上（`cols` = 横轴、位置、密度、条件、第二列密度、定位点；后两样可以没有）。
    第二列密度画虚线；定位点是表里给的，落在底面上。"""
    x, at, y, name_of, y2, focal = cols
    xs, places, ys, names_of = special_columns(header, rows, (x, at, y, name_of))
    names = list(dict.fromkeys(names_of))
    shapes = []
    for style, c in (("-", y), ("--", y2)):
        if c is None:
            continue
        zs = ys if c == y else special_columns(header, rows, (c,))[0]
        for k, n in enumerate(names):
            xyz = [(a, p, z) for a, p, z, m in zip(xs, places, zs, names_of) if m == n]
            shapes.append(
                {"k": "line3", "name": n, "panel": c, "color": k, "dash": style, "xy": xyz}
            )
    if focal is not None:
        i = header.index(focal)
        for k, n in enumerate(names):  # 一个条件一个图元：填了几个定位点都在里面
            spots = [
                (parse_cell(r[i])[1], p, 0.0)
                for r, p, m in zip(rows, places, names_of)
                if m == n and r[i].strip()
            ]
            if spots:
                shapes.append(
                    {"k": "line3", "name": n, "panel": focal, "color": k, "dash": "", "xy": spots}
                )
    return {"shapes": shapes, "names": names, "at": sorted(set(places))}


def ring_piece(a, b, inner, outer):
    """环上从 `a` 到 `b`（占整圈的比例，正上方起顺时针）的一块。"""
    turns = [2 * math.pi * (a + (b - a) * i / 60) for i in range(61)]
    return [(outer * math.sin(t), outer * math.cos(t)) for t in turns] + [
        (inner * math.sin(t), inner * math.cos(t)) for t in reversed(turns)
    ]


def shap_shapes(header, rows, cols):
    """SHAP 组合图：左格每个特征的 mean |SHAP|、右格蜂群，两格都按它从大到小排；有分组列时再加一个环：每组占合计的比例。
    `ax` 是画在第几格。"""
    feature, value, color, group = cols
    features, values = special_columns(header, rows, (feature, value))
    sums = {}
    for f, v in zip(features, values):
        n, t = sums.get(f, (0, 0.0))
        sums[f] = (n + 1, t + abs(v))
    mean = {f: t / n for f, (n, t) in sums.items()}
    names = sorted(mean, key=lambda f: -mean[f])
    rank = {f: k for k, f in enumerate(names)}
    order = sorted(range(len(rows)), key=lambda i: rank[features[i]])
    swarm = swarm_shapes(header, [rows[i] for i in order], (feature, value, color))["shapes"]
    group_of = {}
    if group is not None:
        group_of = dict(zip(features, special_columns(header, rows, (group,))[0]))
    groups = list(dict.fromkeys(group_of[f] for f in names)) if group_of else []
    shapes = []
    for k, f in enumerate(names):
        box = [(0.0, k - 0.36), (mean[f], k - 0.36), (mean[f], k + 0.36), (0.0, k + 0.36)]
        c = groups.index(group_of[f]) if groups else 0
        shapes.append({"k": "poly", "ax": 0, "name": f, "color": c, "alpha": 1.0, "xy": box})
    shapes += [{**sh, "ax": 1} for sh in swarm]
    total = sum(mean.values()) or 1.0
    shares, done = [], 0.0
    for c, g in enumerate(groups):
        mine = [f for f in names if group_of[f] == g]
        share = sum(mean[f] for f in mine) / total
        piece = ring_piece(done, done + share, 0.6, 1.0)
        shapes.append({"k": "poly", "ax": 2, "name": g, "color": c, "alpha": 1.0, "xy": piece})
        done += share
        shares.append((g, 100 * share))
    return {"shapes": shapes, "names": names, "groups": shares, "top": max(mean.values())}


def volcano_shapes(header, rows, cols):
    """火山图：`cols` = 对数差异倍数、分类列（可没有）、一列或几列显著性。显著性列名里没有 log 的是 P 值，取负对数；几列显著性
    是按分类拆开的同一个量，每行只填一列。颜色只来自表里的分类，说「不显著」的那一类画灰色、垫在最下面。"""
    fc, group, *ps = cols
    xs, kinds = special_columns(header, rows, (fc, group))
    at = [header.index(p) for p in ps]
    shapes, names = {}, []
    for i, r in enumerate(rows):
        j = next(k for k, c in enumerate(at) if r[c].strip())
        v = parse_cell(r[at[j]])[1]
        y = v if "log" in ps[j].lower() else -math.log10(v)
        name = ps[j].rpartition(" · ")[0] if len(ps) > 1 else (kinds[i] if group else "")
        shapes.setdefault(name, []).append((xs[i], y))
    quiet = ("ns", "n.s.", "none", "no", "no change", "unchanged", "stable", "non-significant")
    quiet += (
        "not significant",
        "nonsignificant",
        "not sig",
        "notsig",
        "不显著",
        "无差异",
        "无变化",
    )

    def dull(n):  # 「q > 0.01」也是不显著
        t = n.strip().lower()
        return t in quiet or (t[:1] in ("p", "q", "f") and (">" in t or "≥" in t) and "<" not in t)

    names = sorted(shapes, key=lambda n: not dull(n))
    out, k = [], 0
    for n in names:
        grey = dull(n)
        out.append({"k": "points", "name": n, "color": None if grey else k, "xy": shapes[n]})
        k += not grey
    return {"shapes": out, "names": names}


def tauc_shapes(header, rows, cols):
    """Tauc 图：光子能量对 Tauc 值，表里给了拟合线、带隙就一起画（都不替用户算）；有波长与吸光度时左边再画一格吸收光谱。空着的格子跳过。"""
    wave, absorb, energy, value, fit, gap = cols

    def cells(c):
        i = header.index(c)
        return [parse_cell(r[i])[1] if r[i].strip() else None for r in rows]

    def line(name, a, b, ax):
        xy = [(p, q) for p, q in zip(cells(a), cells(b)) if p is not None and q is not None]
        return {"k": "line", "name": name, "color": ax, "ax": ax, "xy": xy}

    shapes = [line(absorb, wave, absorb, 0)] if wave is not None else []
    last = len(shapes)
    shapes.append(line(value, energy, value, last))
    if fit is not None:
        shapes.append({**line(fit, energy, fit, last), "fit": True})
    given = [v for v in cells(gap) if v is not None] if gap is not None else []
    return {"shapes": shapes, "gap": given[0] if given else None}


SPECIAL_FUNCTIONS = (
    special_columns,
    bubble_shapes,
    raster_shapes,
    swarm_shapes,
    nice_step,
    stack_shapes,
    offset_shapes,
    radar_shapes,
    flow_layers,
    sankey_shapes,
    network_shapes,
    pie_shapes,
    curves3_shapes,
    ridges3_shapes,
    ring_piece,
    shap_shapes,
    tauc_shapes,
    volcano_shapes,
)


# =========================================================================== 认表
def _named(pattern: str) -> re.Pattern:
    return re.compile(rf"^(?:{pattern})(?:\s*[\(（\[].*)?$", re.I)


_SIZE = _named(
    r"(?:sample|bubble|group|marker)[\s_]*size|size|n|count|counts|样本量|样本数|人数|例数|数量|气泡大小"
)
_TRIAL = _named(
    r"trial(?:[\s_]*(?:id|no|number))?|sweep|neuron|unit|cell(?:[\s_]*id)?|试次|试验|神经元|细胞"
)
_TIME = _named(r"(?:spike|event)?[\s_]*times?|latency|时间|发放时间|事件时间|时刻")
#: 气泡的横轴叫这些名字 = 随时间变化，该画折线，不是气泡
_ALONG = _named(
    r"times?|hours?|days?|weeks?|months?|years?|dates?|visits?|cycles?|时间|小时|天数?|日期|周|月份?|年份?|访视|循环"
)
_FEATURE = _named(r"features?|variables?|predictors?|特征|变量")
_SHAP = _named(r"shap(?:[\s_]*values?)?|shap[\s_]*值")
_FEATURE_VALUE = _named(r"feature[\s_]*values?|特征值|特征取值")
_CHANNEL = _named(r"channels?|electrodes?|leads?|通道|电极|导联")
_DENSITY = re.compile(r"densit(?:y|ies)|密度", re.I)
_METRIC = _named(r"metrics?|dimensions?|indicators?|criteri(?:on|a)|指标|维度|能力")
_SOURCE = _named(r"source|from|源|来源|起点")
_TARGET = _named(r"target|to|目标|去向|终点")
_FLOW = _named(r"value|flow|amount|count|counts|n|流量|数量|人数|值")
_WEIGHT = _named(r"weight|strength|correlation|coefficient|权重|强度|相关系数|系数")
_SIGN = _named(r"sign|direction|正负|方向")
_SOURCE_GROUP = _named(r"source[\s_]*(?:group|type)|源分组")
_TARGET_GROUP = _named(r"target[\s_]*(?:group|type)|目标分组")
_PANEL = _named(r"panel|period|network|分格|时期|网络")
_EDGE_ROLES = (_PANEL, _SIGN, _SOURCE_GROUP, _TARGET_GROUP)
#: 「画在哪个位置」的列：三维曲线只有这样的名字才给
_POSITION = re.compile(r"position|condition|depth|distance|位置|深度|距离", re.I)

_FEATURE_GROUP = _named(
    r"feature[\s_]*(?:group|categor(?:y|ies)|type)s?|group|category|特征(?:分组|类别|类型)|分组|类别"
)
_FOCAL = _named(r"foc(?:al|us)(?:[\s_]*(?:x|point|position))?|定位点|焦点")
_WAVE = _named(r"wavelength|wave[\s_]*length|λ|波长")
_ABSORB = _named(r"absorbance|absorption|abs\.?|吸光度|吸收(?:值|强度)?")
_PHOTON = _named(r"photon[\s_]*energy|energy|h[νv]|光子能量|能量")
_TAUC = re.compile(r"tauc|[(（]\s*[αa]\s*h\s*[νv]\s*[)）]", re.I)
_FIT = re.compile(r"fit|linear|tangent|拟合|切线", re.I)
_GAP = _named(r"(?:optical[\s_]*)?band[\s_]*gap|e[\s_]?g|(?:光学)?带隙|禁带宽度")

#: 谱图的横轴：只有这样的名字才给「错开」（时间、剂量的几条曲线要比高低，错开反而比不了）
_SPECTRUM = re.compile(
    r"2[\s_\-]*(?:theta|θ)|diffraction[\s_]*angle|衍射角|wave[\s_]*(?:number|length)|波数|波长|raman[\s_]*shift|拉曼(?:位移|频移)"
    r"|binding[\s_]*energ|结合能|chemical[\s_]*shift|化学位移",
    re.I,
)

_LOG_FC = re.compile(
    r"^(?:avg[\s_]*|mean[\s_]*)?log[\s_]*2?[\s_]*[(（]?[\s_]*(?:fold[\s_\-]*change|fc)\b", re.I
)
_LOG_P = re.compile(
    r"log[\s_]*(?:10)?[\s_(（]*(?:p|q|fdr|adj)(?![a-z]*(?:h|rotein|eptide))"
    r"|log[\s_]*10[\s_]*[(（][^()（）]*\bp[\s_.\-]*val(?:ue)?\b",  # `-Log10 (Student's T-test p-value)`
    re.I,
)
_P_ADJ = _named(
    r"p[\s_.\-]*(?:val(?:ue)?[\s_.\-]*)?adj(?:usted)?|adj(?:usted)?[\s_.\-]*p(?:[\s_.\-]*val(?:ue)?)?|fdr|q[\s_.\-]*val(?:ue)?|校正后?[\s_]*p[\s_]*值"
)
_P_RAW = _named(r"p[\s_.\-]*val(?:ue)?|p|p[\s_]*值")
_DE_CLASS = _named(
    r"sig(?:nificance|nificant)?|regulat(?:ion|ed)|(?:diff[\s_]*)?expressed|change|direction|status|class|group|显著性|上下调|调控|类别|分组"
)

SPECIALS = (
    "bubble",
    "event_raster",
    "beeswarm",
    "signal_stack",
    "ridgeline",
    "radar",
    "sankey",
    "network",
    "pie",
    "curves_3d",
    "ridges_3d",
    "shap_dashboard",
    "tauc",
    "offset_lines",
    "volcano",
)
#: 只作备选、排在最后的：同一张表有更好比较的画法
ALTERNATIVE_ONLY = frozenset({"pie", "offset_lines"})
#: 其余画法也讲得通、留在后面的
KEEP_OTHERS = frozenset({"signal_stack"})


def readings(
    s: adf.DataSummary | None, *, error_columns, peak_fit_columns
) -> list[tuple[str, tuple]]:
    """这张表能画成哪几种专业图 → `[(哪一种, 列…)]`，先认的在前；认不准 = 空。列名写明角色是必要条件，用到的列都不许缺格。
    `error_columns` 与 `peak_fit_columns` 由配方模块传进来（本模块不引用配方 / 模板：它们引用本模块，反过来引用就成环）。"""
    if s is None or s.large is not None or len(s.rows) < 2:
        return []
    kind = {c: s.per_column[c].kind for c in s.columns}
    n = len(s.rows)
    num = [c for c in s.columns if kind[c] == "numeric" and s.per_column[c].numeric == n]
    text = [
        c
        for c in s.columns
        if kind[c] == "text" and all(r[s.columns.index(c)].strip() for r in s.rows)
    ]

    def one(pattern, among):
        found = [c for c in among if pattern.match(c.strip())]
        return found[0] if len(found) == 1 else None

    def col(c):
        (out,) = special_columns(s.columns, s.rows, (c,))
        return out

    def whole(*used):
        """用到的列就是全部列（多出来的列我们没法交代）。"""
        return set(used) - {None} == set(s.columns)

    out: list[tuple[str, tuple]] = []

    # 火山图：别的列（基因名、平均表达量）用不上也照给
    volcano = _volcano_columns(s, num, text, col)
    if volcano:
        return [("volcano", volcano)]

    # 桑基 / 网络
    a, b = one(_SOURCE, text), one(_TARGET, text)
    if a and b:
        flow, weight = one(_FLOW, num), one(_WEIGHT, num)
        if flow and whole(a, b, flow) and n <= 80:
            links = list(zip(col(a), col(b), col(flow)))
            if (
                all(v > 0 for *_ab, v in links)
                and len({(p, q) for p, q, _v in links}) == n
                and flow_layers(links) is not None
                and len({x for p, q, _v in links for x in (p, q)}) <= 40
            ):
                out.append(("sankey", (a, b, flow)))
        elif weight and n <= 100:
            panel, sign = one(_PANEL, text), one(_SIGN, [*text, *num])
            sg, tg = one(_SOURCE_GROUP, text), one(_TARGET_GROUP, text)
            nodes = {*col(a), *col(b)}
            edges = list(zip(col(panel) if panel else [""] * n, col(a), col(b)))
            if (
                3 <= len(nodes) <= 30
                and len(set(edges)) == n
                and all(p != q for _g, p, q in edges)
                and (panel is None or len(set(col(panel))) <= 3)
                and any(col(weight))
                # 名字写明了分格 / 正负 / 分组的列必须真用上：缺格、重名都不能当它不存在
                and {c for c in s.columns if any(r.match(c.strip()) for r in _EDGE_ROLES)}
                <= {panel, sign, sg, tg, a, b, weight}
                and (sign is None or _signs_read(col(sign), col(weight)))
            ):
                out.append(("network", (panel, a, b, weight, sign, sg, tg)))
        return out

    # 蜂群
    feature, shap = one(_FEATURE, text), one(_SHAP, num)
    if feature and shap:
        names = col(feature)
        value = one(_FEATURE_VALUE, num)
        dropped = any(_FEATURE_VALUE.match(c.strip()) and c != value for c in s.columns)
        if 2 <= len(set(names)) <= 30 and n >= 5 * len(set(names)) and n <= 6000 and not dropped:
            out.append(("beeswarm", (feature, shap, value)))
            told = [c for c in s.columns if c != feature and _FEATURE_GROUP.match(c.strip())]
            g = one(_FEATURE_GROUP, [c for c in text if c != feature])
            good = g and 2 <= len(set(col(g))) <= 5 and _fixed(col(g), names)
            if any(col(shap)) and (not told or told == [g] and good):  # 写了分组却用不上：不给
                out.append(("shap_dashboard", (feature, shap, value, g)))
        return out

    # Tauc 图：能量、Tauc 值（、拟合、带隙）与波长、吸光度常是两段不一样长的列，允许空格子，但成对的两列要空在一起
    tauc = _tauc_columns(s)
    if tauc:
        return [("tauc", tauc)]

    # 事件栅格：除了时间没有别的数值列，而且多数试次里不止一个事件
    at = one(_TIME, [c for c in s.columns if kind[c] == "numeric"])
    blank = [not r[s.columns.index(at)].strip() for r in s.rows] if at else []
    time = at if at and s.per_column[at].numeric + sum(blank) == n else None
    trial = one(_TRIAL, [*text, *num])
    if time and trial and time != trial:
        rest = [c for c in s.columns if c not in (time, trial)]
        trials = [str(v) for v, empty in zip(col(trial), blank) if not empty]
        counts = [trials.count(t) for t in dict.fromkeys(trials)] if n <= 20000 else []
        if (
            len(rest) <= 1
            and all(c in text and len(set(col(c))) <= 6 for c in rest)
            and 3 <= len(counts) <= 200
            and sum(k > 1 for k in counts) * 2 > len(counts)
        ):
            return [("event_raster", (time, trial, rest[0] if rest else None))]

    # 信号堆叠 / 山脊：一列横轴、一列名字、一列值
    if len(text) == 1 and len(num) >= 2:
        names = col(text[0])
        levels = list(dict.fromkeys(names))
        channel = _CHANNEL.match(text[0].strip())
        dense = [c for c in num if _DENSITY.search(c)]
        if channel and len(s.columns) == 3 and 4 <= len(levels) <= 24:
            x, y = num
            if _rises(col(x), names) and all(_spread(col(y), names, k) for k in levels):
                out.append(("signal_stack", (x, text[0], y)))
        elif len(dense) == 1 and len(s.columns) == 3 and 3 <= len(levels) <= 12:
            (x,) = (c for c in num if c != dense[0])
            if _rises(col(x), names) and min(col(dense[0])) >= 0:
                out.append(("ridgeline", (x, text[0], dense[0])))
        elif 1 <= len(dense) <= 2 and 3 <= len(levels) <= 12:  # 有位置列（、第二列密度、定位点）
            fixed = [c for c in num if c not in dense and _fixed(col(c), names)]
            xs = [c for c in num if c not in dense and c not in fixed]
            extra = [c for c in s.columns if c not in (text[0], *xs, *fixed, *dense)]
            focal = one(_FOCAL, extra)
            if (
                len(xs) == len(fixed) == 1
                and _rises(col(xs[0]), names)
                and len(set(col(fixed[0]))) == len(levels)
                and min(v for c in dense for v in col(c)) >= 0
                and (not extra or extra == [focal] and _numbers_in(s, focal))
            ):
                second = dense[1] if len(dense) == 2 else None
                out.append(("ridges_3d", (xs[0], fixed[0], dense[0], text[0], second, focal)))
        elif len(num) == 3 and len(s.columns) == 4 and 2 <= len(levels) <= 8:
            fixed = [c for c in num if _POSITION.search(c) and _fixed(col(c), names)]
            if len(fixed) == 1 and n >= 10 * len(levels):
                x, z = (c for c in num if c != fixed[0])
                places = {k: p for k, p in zip(names, col(fixed[0]))}
                if len(set(places.values())) == len(levels):
                    out.append(("curves_3d", (x, fixed[0], z, text[0])))

    # 雷达：指标列点名，几个系列同一个量级、都不为负
    metric = one(_METRIC, text)
    if metric and len(text) == 1 and whole(metric, *num) and 3 <= n <= 12 and 1 <= len(num) <= 6:
        vals = [v for c in num for v in col(c)]
        if (
            min(vals) >= 0
            and max(vals) > 0
            and max(vals) <= 20 * (sorted(vals)[len(vals) // 2] or math.inf)
            and len(set(col(metric))) == n
        ):
            out.append(("radar", (metric, *num)))

    # 气泡：两个数值轴之外的那一列叫「样本量 / 大小」
    size = one(_SIZE, num)
    if size and len(num) == 3 and len(text) <= 1 and whole(*num, *text) and 3 <= n <= 500:
        x, y = (c for c in num if c != size)
        axes_ok = not _ALONG.match(x.strip()) and not {x, y} & set(error_columns(s))
        group = text[0] if text else None
        few = group is None or 2 <= len(set(col(group))) <= 8 and n >= 2 * len(set(col(group)))
        if min(col(size)) > 0 and len(set(col(size))) > 1 and few and axes_ok:
            out.append(("bubble", (x, y, size, group)))

    # 谱线错开：只作备选；第一列是谱图的横轴，其余 2–8 列是同一个量
    if _is_spectra(s, num, error_columns=error_columns, peak_fit_columns=peak_fit_columns):
        out.append(("offset_lines", tuple(s.columns)))

    # 饼：只作备选；几个部分、都为正
    if len(text) == 1 and len(num) == 1 and len(s.columns) == 2 and 2 <= n <= 6:
        vals = col(num[0])
        if min(vals) > 0 and len(set(col(text[0]))) == n and _is_whole(num[0], vals):
            out.append(("pie", (text[0], num[0])))
    return out


def _volcano_columns(s, num, text, col) -> tuple | None:
    """差异分析表 → `(对数差异倍数, 分类列 | None, 显著性列…)`；认不准 = None。差异倍数要有正有负；显著性优先用负对数，其次校正后的 P 值，
    再次原始 P 值（都要在 (0, 1] 内，出现 0 就取不了对数）；同一个量按分类拆成几列时，每行恰好填一列。至少 20 行。"""
    fcs = [c for c in num if _LOG_FC.match(c.strip())]
    if len(fcs) != 1 or len(s.rows) < 20 or not min(col(fcs[0])) < 0 < max(col(fcs[0])):
        return None
    fc = fcs[0]
    logs = [c for c in s.columns if c != fc and _LOG_P.search(c)]
    told = [c for c in text if _DE_CLASS.match(c.strip()) and 2 <= len(set(col(c))) <= 5]
    group = told[0] if len(told) == 1 else None
    if len(logs) == 1:
        good = logs[0] in num and min(col(logs[0])) >= 0 < max(col(logs[0]))
        return (fc, group, logs[0]) if good else None
    if 2 <= len(logs) <= 5:
        parts = [adf.layer_of(c) for c in logs]
        if None in parts or len({p[1] for p in parts}) != 1 or group:
            return None
        at = [s.columns.index(c) for c in logs]
        if any(sum(bool(r[i].strip()) for i in at) != 1 for r in s.rows):
            return None
        vals = [_numbers_in(s, c) for c in logs]
        if any(not v or min(v.values()) < 0 for v in vals):
            return None
        return (fc, None, *logs)
    if logs:
        return None
    for pattern in (_P_ADJ, _P_RAW):
        found = [c for c in num if pattern.match(c.strip())]
        if len(found) == 1 and 0 < min(col(found[0])) and max(col(found[0])) <= 1:
            return (fc, group, found[0])
    return None


def _signs_read(signs, weights) -> bool:
    """正负列每一格都读得懂（±1，或以正 / 负、pos / neg、+ / − 开头的字），且不与权重自己的负号打架。"""
    for v, w in zip(signs, weights):
        if isinstance(v, str):
            positive = v.lower().startswith(("pos", "+", "正"))
            if not positive and not v.lower().startswith(("neg", "-", "\u2212", "负")):
                return False
        elif v in (1, -1):
            positive = v > 0
        else:
            return False
        if positive and w < 0:
            return False
    return True


def _is_spectra(s, num, *, error_columns, peak_fit_columns) -> bool:
    """第一列是谱图的横轴、逐行单调，其余 2–8 列写着同一个量与单位。拟合、误差、分峰、Tauc 这些有自己画法的列都不算。"""
    from . import ai_data_conventions as conventions  # noqa: PLC0415

    x, *ys = s.columns
    if not (2 <= len(ys) <= 8 and len(s.rows) >= 30 and num == list(s.columns)):
        return False
    if not _SPECTRUM.search(x) or conventions.shared_quantity(ys) is None:
        return False
    if (
        len({adf.column_unit(c, s) for c in ys}) != 1
    ):  # 单位行里写的单位也算：mV 和 V 不能放在同一把比例尺下
        return False
    if conventions.fit_pairs(ys) or conventions.not_curves(x, ys) or error_columns(s):
        return False
    if peak_fit_columns(s) is not None:
        return False
    xs, *cols = special_columns(s.columns, s.rows, tuple(s.columns))
    if not (all(a < b for a, b in zip(xs, xs[1:])) or all(a > b for a, b in zip(xs, xs[1:]))):
        return False
    spans = [max(c) - min(c) for c in cols]
    return min(spans) > 0.05 * max(spans)  # 错开后仍看得出起伏


def _is_whole(name: str, vals: list[float]) -> bool:
    """这几个数加起来是一个整体：合计 100 或 1。"""
    total = sum(vals)
    return abs(total - 100) <= 0.5 or abs(total - 1) <= 0.005


def _numbers_in(s, c) -> dict[int, float] | None:
    """这一列非空的格子：行号 → 数；有一格不是数、或一格都没有 = None。"""
    i = s.columns.index(c)
    cells = {k: parse_cell(r[i]) for k, r in enumerate(s.rows) if r[i].strip()}
    if not cells or any(kind != "numeric" for kind, _v in cells.values()):
        return None
    return {k: v for k, (_kind, v) in cells.items()}


def _tauc_columns(s) -> tuple | None:
    """→ `(波长, 吸光度, 光子能量, Tauc 值, 拟合, 带隙)`；没有的是 None，认不准整个是 None。"""
    roles: dict[str, str] = {}
    for c in s.columns:
        name = c.strip()
        role = (
            ("fit" if _FIT.search(name) else "value")
            if _TAUC.search(name)
            else next(
                (
                    k
                    for k, p in (
                        ("gap", _GAP),
                        ("wave", _WAVE),
                        ("absorb", _ABSORB),
                        ("energy", _PHOTON),
                    )
                    if p.match(name)
                ),
                None,
            )
        )
        if role is None or role in roles:  # 多出来的列、同一个角色两列：没法交代
            return None
        roles[role] = c
    if "energy" not in roles or "value" not in roles or ("wave" in roles) != ("absorb" in roles):
        return None
    cells = {k: _numbers_in(s, c) for k, c in roles.items()}
    if any(v is None for v in cells.values()):
        return None
    pairs = [("energy", "value")] + ([("wave", "absorb")] if "wave" in roles else [])
    for a, b in pairs:
        along = list(cells[a].values())
        steps = {p < q for p, q in zip(along, along[1:])}
        if set(cells[a]) != set(cells[b]) or len(along) < 5 or len(steps) != 1:
            return None
        if len(set(along)) != len(along):
            return None
    if "fit" in roles and (len(cells["fit"]) < 2 or not set(cells["fit"]) <= set(cells["energy"])):
        return None
    if "gap" in roles and len(set(cells["gap"].values())) != 1:
        return None
    return tuple(roles.get(k) for k in ("wave", "absorb", "energy", "value", "fit", "gap"))


def _rises(xs, names) -> bool:
    """每个名字各自的那几行里，横轴一路变大。"""
    last: dict = {}
    for x, n in zip(xs, names):
        if n in last and x <= last[n]:
            return False
        last[n] = x
    return True


def _fixed(vals, names) -> bool:
    """每个名字里这一列只有一个取值。"""
    seen: dict = {}
    return all(seen.setdefault(n, v) == v for v, n in zip(vals, names))


def _spread(ys, names, name) -> bool:
    mine = [y for y, n in zip(ys, names) if n == name]
    return len(mine) >= 10 and max(mine) > min(mine)


# =========================================================================== 写脚本
_TITLES = {
    "bubble": "气泡图",
    "event_raster": "事件栅格图",
    "beeswarm": "蜂群图",
    "signal_stack": "信号堆叠图",
    "ridgeline": "山脊图",
    "radar": "雷达图",
    "sankey": "桑基图",
    "network": "环形网络图",
    "pie": "饼图",
    "curves_3d": "三维曲线图",
    "ridges_3d": "立体山脊图",
    "shap_dashboard": "SHAP 组合图",
    "tauc": "Tauc 图",
    "offset_lines": "谱线错开图",
    "volcano": "火山图",
}
_CALLS = {
    "bubble": "bubble_shapes(header, rows, COLS)",
    "event_raster": "raster_shapes(header, rows, COLS)",
    "beeswarm": "swarm_shapes(header, rows, COLS)",
    "signal_stack": "stack_shapes(header, rows, COLS)",
    "ridgeline": "stack_shapes(header, rows, COLS, ridge=True)",
    "radar": "radar_shapes(header, rows, COLS)",
    "sankey": "sankey_shapes(header, rows, COLS)",
    "network": "network_shapes(header, rows, COLS)",
    "pie": "pie_shapes(header, rows, COLS)",
    "curves_3d": "curves3_shapes(header, rows, COLS)",
    "ridges_3d": "ridges3_shapes(header, rows, COLS)",
    "shap_dashboard": "shap_shapes(header, rows, COLS)",
    "tauc": "tauc_shapes(header, rows, COLS)",
    "offset_lines": "offset_shapes(header, rows, COLS)",
    "volcano": "volcano_shapes(header, rows, COLS)",
}
_NEEDS = {
    "event_raster": "LineCollection",
    "sankey": "PolyCollection",
    "pie": "PolyCollection",
    "shap_dashboard": "PolyCollection",
}


def shapes_of(kind: str, header, rows, cols) -> dict:
    """父进程里算同一份几何（期望指纹）。"""
    name, _, tail = _CALLS[kind].partition("(")
    fn = next(f for f in SPECIAL_FUNCTIONS if f.__name__ == name)
    return fn(header, rows, cols, **({"ridge": True} if "ridge=True" in tail else {}))


def expected(values, recipe, *, tpl) -> list[dict]:
    """`tpl`：模板模块自己（脚本的公共片段在那里），由它调用时传进来。"""
    out = []
    seen: dict[str, int] = {}
    found = shapes_of(recipe.special, values.columns, values.rows, recipe.special_cols)["shapes"]
    for sh in found:
        xy = list(sh["xy"])
        if sh["k"] == "poly":  # PolyCollection 的路径会把第一个顶点补在末尾
            xy.append(xy[0])
        part = {"line": "xy", "points": "offsets", "line3": "xyz"}.get(sh["k"], "paths")
        label = tpl.make_label(recipe.special, sh["name"], sh.get("panel", ""))
        flat = [float(v) for p in xy for v in p]
        entry = tpl._entry(
            label, part, flat, (len(xy), len(xy[0]) if xy else 2)
        )  # 整组都没有事件 = 0 段
        prefix = {"poly": "fill", "segs": "linecoll"}.get(sh["k"])
        if (
            prefix
        ):  # 填充与线组在清单里没有 label：按每一格里画的先后认（这几种图的那一格里只有这一类集合）
            where = f"axes_{sh.get('ax', 0)}.{prefix}"
            entry["gid"] = f"{where}_{seen.setdefault(where, 0)}"
            seen[where] += 1
        out.append(entry)
        if sh.get("c"):
            out.append(tpl._entry(label, "array", list(sh["c"]), (len(sh["c"]),)))
    return out


def expected_names(values, recipe) -> list[dict]:
    """写着名字的那根轴：哪个位置是哪个名字（`ai_data_template._expected_axes`）。图上改写过名字的（瀑布图去掉共同前缀）不列。"""
    kind = recipe.special
    d = shapes_of(kind, values.columns, values.rows, recipe.special_cols)
    axis = "y"
    if kind == "event_raster":
        at = [((a + b - 1) / 2, g) for g, a, b in d["blocks"]] if recipe.special_cols[2] else []
    elif kind in ("beeswarm", "shap_dashboard"):
        at = list(enumerate(d["names"]))
    elif kind == "signal_stack":
        at = [(s["base"], name) for s, name in zip(d["shapes"], d["names"])]
    elif kind == "radar":
        axis, at = "x", list(zip(d["angles"], d["metrics"]))
    else:
        at = []
    return [{"axes": 0, "axis": axis, "names": at}] if at else []


def _split_sample(name: str) -> str:
    """受期刊限宽、样品名过长时的备选。只在空格或连字符处折行，不拆数学式。"""
    if "\n" in name:
        return name
    cuts = [
        m.start()
        for m in re.finditer(r"(?<=\S)[ -](?=\S)", name)
        if name[: m.start()].count("$") % 2 == 0
    ]
    if not cuts:
        return name
    split = min(cuts, key=lambda i: abs(len(name) - 2 * i))
    return name[: split + 1].rstrip() + "\n" + name[split + 1 :]


def render(entry, recipe, data_rel, stem, style, *, tpl) -> str:
    """`tpl` 同 `expected`。"""
    kind, cols = recipe.special, recipe.special_cols
    is_xlsx = tpl._is_xlsx(entry)
    lw = style["line_widths_pt"]
    small = style["min_font_pt"]

    def axis(c):
        return adf.axis_label(c, entry.summary)

    L = tpl._header(entry, recipe, data_rel, _TITLES[kind], is_xlsx)
    if is_xlsx:
        L.append(f"SHEET = {recipe.sheet!r}")
    L += [f"COLS = {cols!r}", f"PALETTE = {tpl.palette_of(recipe)!r}", "", "", "def main():"]
    main_at = len(L)
    if kind == "radar":
        L += ["    import math", "", "    from matplotlib.ticker import MaxNLocator", ""]
    if kind in ("beeswarm", "shap_dashboard") and cols[2]:
        L += ["    from matplotlib.colors import LinearSegmentedColormap", ""]
    if kind in _NEEDS:
        L += [f"    from matplotlib.collections import {_NEEDS[kind]}", ""]
    L += tpl._read_lines(recipe, tpl._reader_expr(entry, is_xlsx))
    L.append(f"    d = {_CALLS[kind]}")
    L += tpl._rc_lines(style, False)
    size = tpl._figsize(style, "1")
    label = f"make_label({kind!r}, s['name'], s.get('panel', ''))"
    each = ["    for s in d['shapes']:", "        color = PALETTE[s['color'] % len(PALETTE)]"]
    low_high = [
        "    low_high = LinearSegmentedColormap.from_list(  # 两端在白底上都看得清，色觉障碍也分得开",
        "        'low_high', [PALETTE[0], '#8C7A8C', PALETTE[1]]",
        "    )",
    ]
    one = [f"    fig, ax = plt.subplots(figsize={size})"]
    if kind == "bubble":
        L += [
            *one,
            *each,
            "        ax.scatter(*zip(*s['xy']), s=s['s'], color=color, alpha=0.55, linewidths=0.6,",
            f"                   edgecolors='white', label={label})",
            "    ax.margins(0.12)",
            f"    ax.set_xlabel({axis(cols[0])!r})",
            f"    ax.set_ylabel({axis(cols[1])!r})",
            "    # 图例：圆的面积对应的数值",
            "    handles = [",
            "        ax.scatter([], [], s=a, color='0.6', linewidths=0, label=f'{v:g}') for v, a in d['legend']",
            "    ]",
            "    handles += [",
            "        plt.Line2D([], [], linestyle='', marker='o', markersize=4, color=PALETTE[i % len(PALETTE)], label=n)",
            "        for i, n in enumerate(d['names'])",
            "    ]",
            f"    ax.legend(handles=handles, title={axis(cols[2])!r}, title_fontsize={small!r},",
            "              loc='center left', bbox_to_anchor=(1.02, 0.5), labelspacing=1.4)",
        ]
    elif kind == "event_raster":
        L += [
            *one,
            *each,
            "        segs = [s['xy'][i : i + 2] for i in range(0, len(s['xy']), 2)]",
            f"        ax.add_collection(LineCollection(segs, colors=[color], linewidths={lw[0]!r}, label={label}))",
            "    ax.autoscale_view()",
            "    ax.set_ylim(d['rows'] + 0.2, -1.2)  # 第一次试验在最上面",
            "    lo, hi = ax.get_xlim()",
            "    if lo < 0 < hi:",
            f"        ax.axvline(0, color='0.6', linewidth={lw[0]!r}, linestyle='--', zorder=0, label='_zero')",
            "    for _g, a, _b in d['blocks'][1:]:",
            f"        ax.axhline(a - 0.5, color='0.6', linewidth={lw[0]!r}, label='_block')",
            f"    ax.set_xlabel({axis(cols[0])!r})",
        ]
        if cols[2]:
            L += [
                "    ax.set_yticks([(a + b - 1) / 2 for _g, a, b in d['blocks']])",
                "    ax.set_yticklabels([f'{g}\\n(n = {b - a})' for g, a, b in d['blocks']])",
                "    ax.tick_params(axis='y', length=0)",
            ]
        else:
            L.append(f"    ax.set_ylabel({axis(cols[1])!r})")
    elif kind == "beeswarm":
        L += [
            f"    w, h = {size}",
            "    fig, ax = plt.subplots(figsize=(w, max(h, 0.5 + 0.24 * len(d['names']))))",
            f"    ax.axvline(0, color='0.5', linewidth={lw[0]!r}, zorder=0, label='_zero')",
            *(
                [
                    *low_high,
                ]
                if cols[2]
                else []
            ),
            *each,
            *(
                [
                    "        art = ax.scatter(*zip(*s['xy']), c=s['c'], cmap=low_high, vmin=0, vmax=1, s=5, linewidths=0,",
                    f"                         label={label})",
                ]
                if cols[2]
                else [
                    f"        ax.scatter(*zip(*s['xy']), color=color, s=5, linewidths=0, label={label})"
                ]
            ),
            "    ax.set_yticks(range(len(d['names'])))",
            "    ax.set_yticklabels(d['names'])",
            "    ax.tick_params(axis='y', length=0)",
            "    ax.set_ylim(len(d['names']) - 0.4, -0.6)  # 第一个特征在最上面",
            f"    ax.set_xlabel({axis(cols[1])!r})",
        ]
        if cols[2]:
            L += [
                "    bar = fig.colorbar(art, ax=ax, ticks=[0, 1], aspect=30, pad=0.03)",
                "    bar.ax.set_yticklabels(['Low', 'High'])  # 每个特征各自从最小到最大",
                f"    bar.set_label({axis(cols[2])!r})",
            ]
    elif kind in ("signal_stack", "ridgeline"):
        ridge = kind == "ridgeline"
        written = re.search(r"\(([^()]+)\)\s*$", axis(cols[2]))  # 比例尺旁边写幅值的单位
        unit = written[1] if written else ""
        L += [
            f"    w, h = {size}",
            "    fig, ax = plt.subplots(figsize=(w, max(h, 0.6 + 0.28 * len(d['names']))))",
            *each,
        ]
        if ridge:
            L += [
                "        xs, ys = zip(*s['xy'])",
                "        front = 2 + s['color']  # 下面的一条压在上面的一条前面",
                "        ax.fill_between(xs, [s['base']] * len(xs), ys, color=color, alpha=0.85, linewidth=0,",
                "                        zorder=front, label='_ridge')",
                f"        ax.plot(xs, ys, color=color, linewidth={lw[0]!r}, zorder=front, label={label})",
            ]
        else:
            L.append(
                f"        ax.plot(*zip(*s['xy']), color=PALETTE[0], linewidth={lw[0]!r}, label={label})"
            )
        L += [
            "    ax.set_yticks([s['base'] for s in d['shapes']])",
            "    ax.set_yticklabels(d['names'])",
            "    ax.tick_params(axis='y', length=0)",
            f"    ax.set_xlabel({axis(cols[0])!r})",
        ]
        if not ridge:
            L += [
                "    # 右侧的比例尺：每条线只平移、没有缩放",
                "    end = ax.get_yaxis_transform()",
                f"    ax.plot([1.03, 1.03], [0, d['step']], transform=end, color='black', linewidth={lw[-1]!r}, clip_on=False, label='_scale')",
                f"    ax.text(1.05, d['step'] / 2, f'{{d[\"step\"]:g}} ' + {unit!r}, transform=end,",
                f"            va='center', fontsize={small!r})",
            ]
    elif kind == "offset_lines":
        from . import ai_data_conventions as conventions  # noqa: PLC0415

        title, short = conventions.shared_quantity(cols[1:])
        short = [
            tpl.series_label(c, n, entry.summary) for c, n in zip(cols[1:], short, strict=True)
        ]
        written = re.search(r"\(([^()]+)\)\s*$", title)  # 比例尺旁边写幅值的单位
        unit = (
            written[1] if written else adf.column_unit(cols[1], entry.summary) or ""
        )  # 单位可能写在单位行里
        order = conventions.ordered_series(cols[1:])  # 同一个条件的几个水平：由深到浅
        shades = [conventions.ramp(len(order))[k] for k in order] if order else None
        wide = min(style["width_double_mm"], style.get("max_width_mm", style["width_double_mm"]))
        wrapped = [_split_sample(name) for name in short]
        L += [
            f"    w, h = {size}",
            "    fig, ax = plt.subplots(figsize=(w, max(h, 0.6 + 0.42 * len(d['names']))))",
            *([f"    shades = {shades!r}  # 按大小由深到浅"] if shades else []),
            each[0],
            "        color = shades[s['color']]" if shades else each[1],
            f"        ax.plot(*zip(*s['xy']), color=color, linewidth={lw[min(1, len(lw) - 1)]!r}, label={label})",
            "    ax.margins(x=0, y=0.07)",
            *(
                ["    ax.invert_xaxis()  # 这种谱图的横轴按惯例从大到小"]
                if conventions.reversed_x(cols[0], cols[1:])
                else []
            ),
            "    # 每条线各有自己的零点：纵轴不写数字，只写是哪一条；右侧的比例尺给出幅值",
            "    ax.set_yticks([s['at'] for s in d['shapes']])",
            f"    ax.set_yticklabels({short!r})",
            "    ax.tick_params(axis='y', length=0)",
            f"    ax.set_xlabel({tpl.typeset_units(axis(cols[0]), entry.summary)!r})",
            f"    ax.set_ylabel({re.sub(r' *[(][^()]*[)]$', '', title)!r})",
            "    end = ax.get_yaxis_transform()",
            f"    ax.plot([1.03, 1.03], [0, d['bar']], transform=end, color='black', linewidth={lw[-1]!r}, clip_on=False, label='_scale')",
            f"    ax.annotate((f'{{d[\"bar\"]:g}} ' + {unit!r}).strip(), (1.03, d['bar'] / 2), xycoords=end,",
            "                xytext=(3, 0), textcoords='offset points', annotation_clip=False,",
            f"                va='center', fontsize={small!r})",
            "    # 按实测的样品名宽度留出绘图区；超过栏宽才折行，不删字",
            "    fig.draw_without_rendering()",
            "    widths = [t.get_window_extent().width for t in ax.get_yticklabels()]",
            f"    if max(widths) > 0.32 * fig.bbox.width and w < {wide / tpl._MM!r}:",
            f"        fig.set_figwidth({wide / tpl._MM!r})",
            "    if max(widths) > 0.32 * fig.bbox.width:",
            "        ax.set_yticklabels([b if width > 0.32 * fig.bbox.width else a",
            f"                            for a, b, width in zip({short!r}, {wrapped!r}, widths)])",
        ]
    elif kind == "volcano":
        p = cols[2]
        if len(cols) > 3:
            p = adf.layer_of(p)[1]
        y = axis(p) if "log" in p.lower() else f"−log10({p})"
        L += [
            *one,
            "    size = 7 if sum(len(s['xy']) for s in d['shapes']) <= 500 else 4  # 点多时画小一些",
            each[0],
            "        color = '0.72' if s['color'] is None else PALETTE[s['color'] % len(PALETTE)]",
            f"        ax.scatter(*zip(*s['xy']), color=color, s=size, alpha=0.65, linewidths=0, label={label})",
            f"    ax.axvline(0, color='0.6', linewidth={lw[0]!r}, linestyle='--', zorder=0, label='_zero')",
            "    top = max(y for s in d['shapes'] for _x, y in s['xy'])",
            "    ax.set_ylim(-0.03 * top, 1.05 * top)  # 贴着 0 的点不被下框切掉",
            f"    ax.set_xlabel({axis(cols[0])!r})",
            f"    ax.set_ylabel({y!r})",
            "    if len(d['names']) > 1:",
            "        ax.legend(handles=[",
            "            plt.Line2D([], [], linestyle='', marker='o', markersize=3, label=s['name'],",
            "                       color='0.72' if s['color'] is None else PALETTE[s['color'] % len(PALETTE)])",
            "            for s in d['shapes']",
            "        ], loc='lower center', bbox_to_anchor=(0.5, 1.01), ncols=3, columnspacing=1.2, handletextpad=0.2)",
        ]
    elif kind == "radar":
        L += [
            f"    w, h = {size}",
            "    fig, ax = plt.subplots(figsize=(w, w), subplot_kw={'projection': 'polar'})",
            "    ax.set_theta_zero_location('N')",
            "    ax.set_theta_direction(-1)",
            *each,
            f"        ax.plot(*zip(*s['xy']), color=color, linewidth={lw[min(1, len(lw) - 1)]!r}, marker='o', markersize=3, label={label})",
            "    ax.set_ylim(0, 1.08 * ax.get_ylim()[1])  # 最大的点不压外圈",
            "    ax.yaxis.set_major_locator(MaxNLocator(4, prune='lower'))",
            "    ax.set_rlabel_position(180 / len(d['angles']))  # 刻度数字放在两个方向之间",
            "    ax.set_xticks(d['angles'])",
            "    ax.set_xticklabels(d['metrics'])",
            "    ax.tick_params(axis='x', pad=4)",
            "    for t, a in zip(ax.get_xticklabels(), d['angles']):  # 左右两侧的名字朝外对齐，不压圆",
            "        t.set_ha('center' if abs(math.sin(a)) < 0.2 else ('left' if a < math.pi else 'right'))",
            f"    ax.tick_params(axis='y', labelsize={small!r}, labelcolor='0.4')",
            "    for t in ax.get_yticklabels():  # 垫白底：不与网格线、数据线叠在一起",
            "        t.set_bbox({'facecolor': 'white', 'edgecolor': 'none', 'pad': 0.5, 'alpha': 0.8})",
            f"    ax.grid(color='0.85', linewidth={lw[0]!r})",
            "    if len(d['names']) > 1:",
            "        ax.legend(",
            "            handles=[plt.Line2D([], [], color=PALETTE[i % len(PALETTE)], marker='o', markersize=3, label=n)",
            "                     for i, n in enumerate(d['names'])],",
            "            loc='upper center', bbox_to_anchor=(0.5, -0.1), ncols=3)",
        ]
    elif kind == "sankey":
        L += [
            f"    w, h = {tpl._figsize(style, '2' if len(cols) else '1')}",
            "    fig, ax = plt.subplots(figsize=(w, h))",
            *each,
            "        ax.add_collection(PolyCollection([s['xy']], facecolors=[color], edgecolors='none',",
            f"                                         alpha=s['alpha'], label={label}))",
            "    for name, x, y, _last in d['marks']:",
            "        side = d['wide'] + 0.03  # 第一层的名字写在左边，其余写在右边",
            "        ax.text(x - side if x == 0 else x + side, y, name, va='center', ha='right' if x == 0 else 'left')",
            "    ax.set_xlim(-0.1, d['layers'] - 0.9)",
            "    ax.set_ylim(-0.02 * d['high'], 1.02 * d['high'])",
            "    ax.axis('off')",
        ]
    elif kind == "network":
        L += [
            f"    w, h = {size}",
            "    n = len(d['panels'])",
            "    fig, axes = plt.subplots(1, n, figsize=(w if n == 1 else 2 * w, 0.9 * w), squeeze=False)",
            "    for p, ax in zip(d['panels'], axes[0]):",
            "        for s in d['shapes']:",
            "            if s['panel'] != p:",
            "                continue",
            "            color = PALETTE[s['color']]",
            f"            ax.plot(*zip(*s['xy']), color=color, linewidth=s['w'], alpha=0.75, solid_capstyle='butt', label={label})",
            "            ax.annotate('', xy=s['xy'][-1], xytext=s['xy'][-4],",
            "                        arrowprops={'arrowstyle': '-|>', 'color': color, 'linewidth': 0.5, 'mutation_scale': 12})",
            "        for name, x, y in d['nodes']:",
            "            ax.plot([x], [y], marker='o', markersize=8, color='0.35', label='_node')",
            "            ax.text(1.12 * x, 1.12 * y, name,",
            "                    va='center' if abs(x) > 0.2 else ('bottom' if y > 0 else 'top'),",
            "                    ha='center' if abs(x) < 0.2 else ('left' if x > 0 else 'right'))",
            "        ax.set(xlim=(-1.55, 1.55), ylim=(-1.25, 1.25), aspect='equal')",
            "        ax.axis('off')",
            "        if p:",
            "            ax.set_title(p)",
            "    if len(d['signs']) > 1:",
            "        fig.legend(handles=[",
            f"            plt.Line2D([], [], color=PALETTE[c], linewidth=2, label={axis(cols[3])!r} + f' {{n}}')",
            "            for n, c in d['signs']",
            "        ], loc='lower center', ncols=2)",
        ]
    elif kind == "pie":
        L += [
            f"    w, h = {size}",
            "    fig, ax = plt.subplots(figsize=(w, h))",
            *each,
            "        ax.add_collection(PolyCollection([s['xy']], facecolors=[color], edgecolors='white',",
            f"                                         linewidths={lw[0]!r}, label={label}))",
            "    for name, share, x, y in d['marks']:",
            "        ax.text(1.08 * x, 1.08 * y, f'{name}\\n{share:.3g}%',",
            "                va='center' if abs(y) < 0.5 else ('bottom' if y > 0 else 'top'),",
            "                ha='center' if abs(x) < 0.2 else ('left' if x > 0 else 'right'))",
            "    ax.set(xlim=(-1.6, 1.6), ylim=(-1.25, 1.25), aspect='equal')",
            "    ax.axis('off')",
        ]
    elif kind == "tauc":
        eg = re.search(r"\(([^()]+)\)\s*$", axis(cols[5])) if cols[5] else None
        two = cols[0] is not None
        mid = lw[min(1, len(lw) - 1)]
        L += [
            f"    w, h = {tpl._figsize(style, '2' if two else '1')}",
            f"    fig, axes = plt.subplots(1, {2 if two else 1}, figsize=(w, {'0.42 * w' if two else 'h'}), squeeze=False)",
            "    axes = axes[0]",
            *each,
            "        if s.get('fit'):  # 表里给的拟合线",
            f"            axes[s['ax']].plot(*zip(*s['xy']), color='black', linestyle='--', linewidth={mid!r}, zorder=3, label={label})",
            "        else:",
            f"            axes[s['ax']].plot(*zip(*s['xy']), color=color, linewidth={mid!r}, marker='o', markersize=3, label={label})",
        ]
        if two:
            L += [
                f"    axes[0].set_xlabel({axis(cols[0])!r})",
                f"    axes[0].set_ylabel({axis(cols[1])!r})",
            ]
        L += [
            f"    axes[-1].set_xlabel({axis(cols[2])!r})",
            f"    axes[-1].set_ylabel({axis(cols[3])!r})",
        ]
        L.append(
            f"    axes[-1].axhline(0, color='0.6', linewidth={lw[0]!r}, zorder=0, label='_zero')"
        )
        if cols[5]:
            unit = f" {eg[1]}" if eg else ""
            L += [
                f"    axes[-1].text(0.05, 0.93, f\"$E_\\\\mathrm{{{{g}}}}$ = {{d['gap']:g}}\" + {unit!r}, transform=axes[-1].transAxes, va='top')",
            ]
    elif kind == "shap_dashboard":
        ring = cols[3] is not None
        pick = "s['color']" if ring else "0"
        L += [
            f"    w, h = {tpl._figsize(style, '2')}",
            "    GROUPS = ['#009E73', '#CC79A7', '#8B6F47', '#7A7A7A', '#B7C63F']  # 避开特征取值低与高的蓝、橙",
            "    n = len(d['names'])",
            f"    fig, axes = plt.subplots(1, {3 if ring else 2}, figsize=(w, max(0.36 * w, 0.6 + 0.22 * n)),",
            f"                             width_ratios={[1, 1.6, 0.9] if ring else [1, 1.7]!r})",
            *(low_high if cols[2] else []),
            f"    axes[1].axvline(0, color='0.5', linewidth={lw[0]!r}, zorder=0, label='_zero')",
            "    for s in d['shapes']:",
            "        ax = axes[s['ax']]",
            f"        color = GROUPS[{pick}]",
            "        if s['k'] == 'poly':",
            "            ax.add_collection(PolyCollection([s['xy']], facecolors=[color], alpha=s['alpha'],",
            f"                                             edgecolors='white', linewidths={lw[0]!r}, label={label}))",
            "        else:",
            *(
                [
                    "            art = ax.scatter(*zip(*s['xy']), c=s['c'], cmap=low_high, vmin=0, vmax=1, s=4, linewidths=0,",
                    f"                             label={label})",
                ]
                if cols[2]
                else [
                    f"            ax.scatter(*zip(*s['xy']), color=PALETTE[0], s=4, linewidths=0, label={label})"
                ]
            ),
            "    for ax in axes[:2]:",
            "        ax.set_yticks(range(n))",
            "        ax.set_ylim(n - 0.4, -0.6)  # 最重要的特征在最上面",
            "        ax.tick_params(axis='y', length=0)",
            f"        ax.grid(axis='y', color='0.92', linewidth={lw[0]!r})  # 两格对着看的行线",
            "        ax.set_axisbelow(True)",
            "    axes[0].set_yticklabels(d['names'])",
            "    axes[1].set_yticklabels([])",
            "    axes[0].set_xlim(0, 1.1 * d['top'])",
            f"    axes[0].set_xlabel({('Mean |' + axis(cols[1]) + '|')!r})",
            f"    axes[1].set_xlabel({axis(cols[1])!r})",
        ]
        if ring:
            L += [
                "    axes[2].set(xlim=(-1.05, 1.05), ylim=(-1.05, 1.05), aspect='equal')",
                "    axes[2].axis('off')",
                "    axes[2].legend(handles=[  # 每组占全部特征 mean |SHAP| 合计的比例",
                "        Patch(facecolor=GROUPS[i], label=f'{g} {share:.1f}%') for i, (g, share) in enumerate(d['groups'])",
                "    ], loc='upper center', bbox_to_anchor=(0.5, 0.0))",
            ]
        if cols[2]:
            L += [
                "    bar = fig.colorbar(art, ax=axes[1], ticks=[0, 1], aspect=30, pad=0.03)",
                "    bar.ax.set_yticklabels(['Low', 'High'])  # 每个特征各自从最小到最大",
                f"    bar.set_label({axis(cols[2])!r}, labelpad=-14)",
            ]
    elif kind == "ridges_3d":
        height = axis(cols[2])
        if cols[4] is not None:  # 两列密度共用竖轴：单位相同才写
            units = {
                (re.findall(r"\(([^()]+)\)\s*$", axis(c)) or [""])[0] for c in (cols[2], cols[4])
            }
            word = "Density" if height.isascii() else "密度"
            height = f"{word} ({units.pop()})" if len(units) == 1 and "" not in units else word
        mid = lw[min(1, len(lw) - 1)]
        L += [
            f"    w, h = {size}",
            "    fig, ax = plt.subplots(figsize=(1.35 * w, 1.15 * w), subplot_kw={'projection': '3d'})",
            *each,
            "        if s['dash']:",
            f"            ax.plot(*zip(*s['xy']), color=color, linestyle=s['dash'], linewidth={mid!r}, label={label})",
            "        else:  # 表里给的定位点，落在底面上",
            f"            ax.plot(*zip(*s['xy']), color=color, linestyle='', marker='o', markersize=4, label={label})",
            f"    ax.set_xlabel({axis(cols[0])!r})",
            f"    ax.set_ylabel({axis(cols[1])!r})",
            f"    ax.set_zlabel({height!r})",
            "    if len(d['at']) <= 6:",
            "        ax.set_yticks(d['at'])  # 只标有曲线的位置",
            "    ax.set_zlim(bottom=0)",
            "    ax.locator_params(axis='x', nbins=5)",
            "    ax.view_init(elev=24, azim=-60)",
            "    ax.set_box_aspect((1, 1.35, 0.85), zoom=0.82)",
            "    handles = [plt.Line2D([], [], color=PALETTE[i % len(PALETTE)], label=n) for i, n in enumerate(d['names'])]",
        ]
        if cols[4] is not None:
            L += [
                "    handles += [",
                f"        plt.Line2D([], [], color='0.3', linestyle='-', label={axis(cols[2])!r}),",
                f"        plt.Line2D([], [], color='0.3', linestyle='--', label={axis(cols[4])!r}),",
                "    ]",
            ]
        if cols[5] is not None:
            L.append(
                f"    handles.append(plt.Line2D([], [], color='0.3', linestyle='', marker='o', markersize=4, label={axis(cols[5])!r}))"
            )
        L.append(
            "    ax.legend(handles=handles, loc='upper center', bbox_to_anchor=(0.5, 1.08), ncols=2)"
        )
    else:  # curves_3d
        L += [
            f"    w, h = {size}",
            "    fig, ax = plt.subplots(figsize=(1.25 * w, 1.1 * w), subplot_kw={'projection': '3d'})",
            *each,
            f"        ax.plot(*zip(*s['xy']), color=color, linewidth={lw[min(1, len(lw) - 1)]!r}, label={label})",
            f"    ax.set_xlabel({axis(cols[0])!r})",
            f"    ax.set_ylabel({axis(cols[1])!r})",
            f"    ax.set_zlabel({axis(cols[2])!r})",
            "    at = sorted({s['xy'][0][1] for s in d['shapes']})",
            "    if len(at) <= 6:",
            "        ax.set_yticks(at)  # 只标有曲线的位置",
            "    ax.view_init(elev=22, azim=-55)",
            "    ax.set_box_aspect(None, zoom=0.82)",
            "    if len(d['names']) > 1:",
            "        ax.legend(handles=[",
            "            plt.Line2D([], [], color=PALETTE[i % len(PALETTE)], label=n) for i, n in enumerate(d['names'])",
            "        ])",
        ]
    L += tpl._footer(recipe, style)
    L += tpl._tail(stem)
    return "\n".join(L[:main_at] + tpl._via_runtime(L[main_at:]))
