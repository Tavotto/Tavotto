"""就地识别横纵含义相同的比较图。传出的是短号分组，不含轴标题或数据范围。"""

from __future__ import annotations

from unicodedata import normalize

from . import interference, layoutdemand, layoutframe


def _label(el):
    value = layoutdemand._value(el, "text")
    if not isinstance(value, str) or not interference.is_visible(el):
        return ""
    # 单位区分大小写。保留上下标、正负号和数学标记。
    return " ".join(normalize("NFC", value).split())


def _compatible(items):
    # 普通轴可以随同一幅定比图，不能把两个不同的锁定比例拉成中间值。
    ratios = {v for _, v in items if v is not None}
    groups = {}
    for gid, fixed in items:
        key = fixed if len(ratios) > 1 else None
        groups.setdefault(key, []).append(gid)
    return [tuple(g) for g in groups.values() if len(g) > 1]


def _unit(value):
    """不翻译量纲。保留单位大小写，也区分未提供标签的坐标轴。"""
    for left, right in (("(", ")"), ("[", "]"), ("（", "）")):
        if value.endswith(right) and left in value:
            return value.rsplit(left, 1)[-1][:-1].strip()
    return None if value else ""


def facts(a, manifest, sizes, demand):
    """识别依据留在宿主。轴的短号在不同脚本之间会重复，由调用者指定作用域。"""
    if not demand.comparison or not demand.readouts:
        return
    view = layoutframe.data_view(manifest)
    if not view:
        return
    text = {
        e["gid"]: _label(e)
        for e in manifest.get("elements") or ()
        if e.get("role") == "axis_label" and "gid" in e
    }
    for m in a.mains:
        gid = m.gid
        if gid not in view or gid not in sizes:
            continue
        plot = demand.readouts.get(gid)
        marks = demand.marks.get(gid)
        if not plot or not (any(plot) or marks):
            continue
        width, height = sizes[gid]
        if min(width, height) <= 0:
            continue
        _, x0, x1, xscale, dx, y0, y1, yscale, dy = view[gid]
        # 两幅主轴同名的双轴图也要比较副轴，不能把压强与温度的曲线混成一对。
        twins = tuple(
            (text.get(k + ".xlabel", ""), text.get(k + ".ylabel", ""), *view[k][3:5], *view[k][-2:])
            for k in m.twins
            if k in view
        )
        if len(twins) != len(m.twins):
            continue
        frame = (xscale, dx, yscale, dy, twins)
        x, y = text.get(gid + ".xlabel", ""), text.get(gid + ".ylabel", "")
        kind = marks or tuple(bool(v) for v in plot)
        images = "image" in marks if marks else plot[-1]
        if x and y:
            key = (frame, x, y, bool(images))
        else:
            key = (frame, x, y, kind, demand.comparison[gid] <= 2)
        fixed = round(width / height, 3) if m.equal else None
        # 首选完整的横纵含义。没有直接同伴的同类图，还可按相同的坐标范围、
        # 量纲与读数档合组。不能跨轴方向、变换或密图和简单参照合组。
        level = demand.comparison[gid]
        family = kind, frame, _unit(x), _unit(y), x0, x1, y0, y1, (level <= 2, level >= 4)
        yield gid, key, family, fixed


def signal_groups(groups, records, readouts):
    """跨稿比较不同横轴上的同一纵轴量。只传关系，不传轴名、单位或坐标值。"""
    if len(groups) < 2 or not any(len(group) > 2 for group in groups):
        return ()
    owner = {g: i for i, group in enumerate(groups) for g in group}
    shared = {}
    for gid, key, _, _ in records:
        if gid not in owner or not readouts[gid][0]:
            continue
        frame, _, y, *_ = key
        if y:
            # 保留纵轴变换、方向和双轴语义。两组不能因此被算成等宽高的一组。
            shared.setdefault((y, *frame[2:]), []).append(gid)
    return tuple(tuple(g) for g in shared.values() if len({owner[i] for i in g}) > 1)


def identify(a, manifest, sizes, demand):
    if not 2 <= len(a.mains) <= 12:
        return ()
    return matching(facts(a, manifest, sizes, demand), demand.readouts)


def matching(records, readouts):
    groups = {}
    comparable = {}
    for gid, key, family, fixed in records:
        groups.setdefault(key, []).append((gid, fixed))
        comparable.setdefault(family, []).append((gid, fixed))
    order = {g: i for i, g in enumerate(readouts)}

    def sequence(g):
        kind = next((i for i, v in enumerate(readouts[g]) if v), 4)
        return kind, order[g]

    result = [
        tuple(sorted(family, key=sequence)) for g in groups.values() for family in _compatible(g)
    ]
    used = {gid for group in result for gid in group}
    for candidates in comparable.values():
        result.extend(_compatible([(g, r) for g, r in candidates if g not in used]))
    return tuple(result)


def same_size(mains, groups, tol):
    sides = {m.gid: (m.plot[2] - m.plot[0], m.plot[3] - m.plot[1]) for m in mains}
    return bool(groups) and all(
        all(g in sides for g in group)
        and all(
            max(values) - min(values) <= tol
            for values in zip(*(sides[g] for g in group), strict=True)
        )
        for group in groups
    )


def gathered(rows, actual, groups):
    """自动编号时，允许比较组连续排在一行、一列或相接的多行。"""
    order = [m.gid for r in actual for c in r for m in c]
    original = [g for row in rows for g in row]
    if len(order) != len(original) or set(order) != set(original):
        return False
    common = {i for g in groups for i in g}
    sole = [i for i in original if i not in common]

    # 只交换组内成员时，比较组和单张图占用的阅读位置没有变化。
    sibling = {v: g[0] for g in groups for v in g}
    if all(sibling.get(x, x) == sibling.get(y, y) for x, y in zip(order, original, strict=True)):
        return True
    if [i for i in order if i not in common] != sole:
        if any(len(r) != len(actual[0]) or any(len(c) != 1 for c in r) for r in actual):
            return False
        columns = [col[0].gid for line in zip(*actual, strict=True) for col in line]
        if [i for i in columns if i not in common] != sole:
            return False

    # 连号不代表相邻。上一排末端和下一排开头可能隔了一整页。
    rects = {m.gid: m.plot for row in actual for col in row for m in col}
    return all(_connected(rects, g) for g in groups)


def _connected(rects, group, *, limit=None):
    def adjacent(a, b):
        for axis in (0, 1):
            d = 1 - axis
            if max(abs(a[k] - b[k]) for k in (d, d + 2)) > 0.05:
                continue
            left, right = (a, b) if a[axis] < b[axis] else (b, a)
            separation = right[axis] - left[axis + 2]
            if separation <= 0 or (limit and separation > limit[axis]):
                continue
            if not any(
                left[axis + 2] < (p[axis] + p[axis + 2]) / 2 < right[axis]
                and p[d] < a[d + 2]
                and p[d + 2] > a[d]
                for p in rects.values()
            ):
                return True
        return False

    seen = {group[0]}
    frontier = [group[0]]
    while frontier:
        member = frontier.pop()
        for gid in group:
            if gid not in seen and adjacent(rects[gid], rects[member]):
                seen.add(gid)
                frontier.append(gid)
    return len(seen) == len(group)


def neighbors(groups, demand):
    """同一表达量内，还应把画法接近的成员放在一起。局部峰间距不用于跨量纲比较。"""

    def similar(a, b):
        ca, cb = demand.readouts[a], demand.readouts[b]
        if a in demand.patterns or b in demand.patterns:
            return False
        if a in demand.marks or b in demand.marks:
            return demand.marks.get(a) == demand.marks.get(b)
        if tuple(map(bool, ca)) != tuple(map(bool, cb)):
            return False
        # 无逐线轮廓时，仍能区分单曲线、少量曲线和多通道图。
        return min(ca[0], 5) == min(cb[0], 5)

    result = []
    for group in groups:
        if len(group) < 3:
            continue
        # 同量的点图和线图混排，恰好只有两张多曲线图时，两张互为
        # 唯一的同画法对照。无需以更细的轮廓决定它们与谁靠近。
        lines = [g for g in group if demand.readouts[g][0]]
        if len(lines) == 2 and all(g in demand.patterns for g in lines):
            result.append(tuple(lines))
        near = []
        for gid in group:
            for family in near:
                if all(similar(gid, m) for m in family):
                    family.append(gid)
                    break
            else:
                near.append([gid])
        result.extend(tuple(g) for g in near if 1 < len(g) < len(group))
    return tuple(result)


def row_edges(row, *, last, tol):
    """同组严格等大，允许定比图在内部一侧少占至多 1 mm。外轮廓必须对齐。"""
    if any(len(c) != 1 for c in row):
        return False
    plots = [c[0] for c in row]
    outer = [m.plot[3 if last else 1] for m in plots]
    if max(outer) - min(outer) > tol:
        return False
    full = max(m.plot[3] - m.plot[1] for m in plots)
    return all(full - (m.plot[3] - m.plot[1]) <= tol + (1.0 if m.equal else 0.0) for m in plots)


def columns(mains, tol):
    """分列时允许各栏的内分隔不同，仍须有横贯全页的共同读行。"""
    from . import quicklayoutfig as fig

    cells = fig._cluster(mains, 0, 2)
    if not 2 <= len(cells) <= 5 or len(cells[0]) < 2:
        return None
    for c in cells:
        c.sort(key=lambda m: m.plot[1])
        if (
            len(c) != len(cells[0])
            or any(max(m.plot[d] for m in c) - min(m.plot[d] for m in c) > tol for d in (0, 2))
            or any(a.plot[3] >= b.plot[1] for a, b in zip(c, c[1:]))
        ):
            return None
    if any(
        max(m.plot[2] for m in a) >= min(m.plot[0] for m in b) for a, b in zip(cells, cells[1:])
    ):
        return None
    tiers = [list(r) for r in zip(*cells, strict=True)]
    for row, d in ((tiers[0], 1), (tiers[-1], 3)):
        edges = [m.plot[d] for m in row]
        if max(edges) - min(edges) > tol:
            return None
    if any(max(m.plot[1] for m in r) + 1.95 > min(m.plot[3] for m in r) for r in tiers):
        return None
    return tiers


def related(groups, manifest, demand):
    """不同横轴上仍在测同一物理量。只提示靠近，不要求同尺寸。"""
    if len(groups) < 2 or not any(len(group) > 2 for group in groups):
        return ()
    view = layoutframe.data_view(manifest)
    if not view:
        return ()
    keys = {
        e["gid"]: _label(e)
        for e in manifest.get("elements") or ()
        if e.get("role") == "axis_label" and "gid" in e
    }
    shared = {}
    owner = {g: i for i, family in enumerate(groups) for g in family}
    for g in owner:
        if not (y := keys.get(g + ".ylabel")) or g not in view or not demand.readouts[g][0]:
            continue
        shared.setdefault((y, *view[g][-2:]), []).append(g)
    return tuple(tuple(v) for v in shared.values() if len({owner[g] for g in v}) > 1)
