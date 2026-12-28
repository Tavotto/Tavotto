"""就地识别横纵含义相同的比较图。传出的是短号分组，不含轴标题或数据范围。"""

from __future__ import annotations

from unicodedata import normalize

from . import interference, layoutdemand, layoutframe, quicklayoutfig as fig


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


def identify(a, manifest, sizes, demand):
    if not demand.comparison or not demand.readouts or not 2 <= len(a.mains) <= 12:
        return ()
    view = layoutframe.data_view(manifest)
    if not view:
        return ()
    text = {
        e["gid"]: _label(e)
        for e in manifest.get("elements") or ()
        if e.get("role") == "axis_label" and "gid" in e
    }
    groups = {}
    comparable = {}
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
        frame = (xscale, dx, yscale, dy)
        x, y = text.get(gid + ".xlabel", ""), text.get(gid + ".ylabel", "")
        kind = marks or tuple(bool(v) for v in plot)
        images = "image" in marks if marks else plot[-1]
        if x and y:
            key = (frame, x, y, bool(images))
        else:
            key = (frame, x, y, kind, demand.comparison[gid] <= 2)
        fixed = round(width / height, 3) if m.equal else None
        groups.setdefault(key, []).append((gid, fixed))
        # 首选完整的横纵含义。没有直接同伴的同类图，还可按相同的坐标范围、
        # 量纲与读数档合组。不能跨轴方向、变换或密图和简单参照合组。
        level = demand.comparison[gid]
        family = kind, frame, _unit(x), _unit(y), x0, x1, y0, y1, (level <= 2, level >= 4)
        comparable.setdefault(family, []).append((gid, fixed))
    order = {g: i for i, g in enumerate(demand.readouts)}

    def sequence(g):
        kind = next((i for i, v in enumerate(demand.readouts[g]) if v), 4)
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
