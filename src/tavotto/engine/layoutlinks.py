"""只让归属可复核的附属轴随主轴移动，求解器不能单独摆放它们。"""

from __future__ import annotations

from dataclasses import dataclass, replace

from . import layoutframe, quicklayoutfig as fig


def _frame(el, size):
    box = fig._rect(el.get("bbox"), size)
    return box if box and box[0] < box[2] and box[1] < box[3] else None


def _equal(left, right):
    return max(abs(a - b) for a, b in zip(left, right, strict=True)) <= 0.05


def _shared(el):
    return (el.get("autoscale") or {}).get("peers") or {}


def _twin(el, peer):
    """同框本身没有语义。只接受共用单一坐标、互认、没有第三方的双轴。"""
    if not el.get("layout_shared_scale"):
        return None
    for axis, other in (("x", "y"), ("y", "x")):
        related = _shared(el)
        if related.get(axis) == [peer] and not related.get(other):
            return axis
    return None


@dataclass(frozen=True)
class Links:
    # 原稿位置用来复核局部放大图和色条的相对位置。原始图里所有轴限另由 data_view 核对。
    original: fig.Analysis
    twins: tuple
    insets: tuple
    bars: tuple
    slots: dict

    @property
    def children(self):
        return {g: owner for g, owner, _ in (*self.twins, *self.insets)}

    @property
    def placed(self):
        # 使用 locator 的子轴既不发给组件，也不覆写位置。
        return {g for g, _, _ in (*self.twins, *self.bars)}

    def validate(self, a, manifest):
        now = capture(a, manifest)
        if not now or (self.twins, self.insets, self.bars) != (now.twins, now.insets, now.bars):
            return False
        old = {m.gid: m.plot for m in self.original.mains}
        current = {m.gid: m.plot for m in a.mains}
        if current.keys() != old.keys():
            return False
        insets = {g: r for g, r, _ in a.insets}
        for g, rect, host in self.original.insets:
            if not _equal(fig.map_inset(rect, old[host], current[host]), insets[g]):
                return False
        if self.bars:
            expected, _ = fig.follow(self.original, current)
            if any(not _equal(expected[bar.gid], bar.rect) for bar in a.colorbars):
                return False
        return True

    def grid(self, original):
        """只在恢复原稿分格时合并色条占位。形变、面积、邻接仍按净绘图区。"""
        slots = {}
        axes = []
        for m in original:
            axis = fig._rect(self.slots.get(m.gid), (1.0, 1.0))
            axes.append(m)
            if not axis or m.equal:
                continue
            u, v, right, bottom = axis
            if not (
                0 <= u <= right - 0.6 and 0 <= v <= bottom - 0.6 and max(right, bottom) <= 1.000001
            ):
                continue
            x, y, r, b = m.plot
            w, h = r - x, b - y
            dx, dy = w / (right - u), h / (bottom - v)
            slot = [x - u * dx, y - v * dy, x + (1 - u) * dx, y + (1 - v) * dy]
            for _, owner, direction in self.bars:
                if owner != m.gid:
                    continue
                d = int(direction == "horizontal")
                other = 1 - d
                # 宿主原框必须贴住原格的三条边。手调位置不借色条重解释。
                if (
                    any(abs(slot[j] - m.plot[j]) > 0.05 for j in (other, other + 2))
                    or min(abs(slot[j] - m.plot[j]) for j in (d, d + 2)) > 0.05
                ):
                    continue
                span = slot[d + 2] - slot[d]
                if not 0.6 * span <= (w, h)[d] < span - 0.05:
                    continue
                slots[m.gid] = [round(slot[i + 2] - slot[i], 4) for i in (0, 1)]
                axes[-1] = replace(m, plot=slot)
        return axes, slots

    def keep_locators(self, patches, base):
        """规范修边时可能把所有轴都写成定点。只去掉本轮新写的局部放大轴位置。"""
        anchors = {g for g, _, _ in self.insets}
        anchors.difference_update(p.get("gid") for p in base if p.get("prop") == "position")
        if not anchors:
            return patches
        return [p for p in patches if p.get("prop") != "position" or p.get("gid") not in anchors]

    def attached(self, sizes, pos):
        """已通过主轴身份检查后，用相同的落位规则计算附轴，保留整页的精度。"""
        w, h = sizes
        new = {
            g: (x * w, (1 - y - b) * h, (x + a) * w, (1 - y) * h) for g, (x, y, a, b) in pos.items()
        }
        boxes, _ = fig.follow(self.original, new)
        return {g: fig.position_value(r, sizes, digits=6) for g, r in boxes.items()}


def capture(a, manifest):
    if not (a.insets or a.colorbars or any(m.twins for m in a.mains)):
        return None
    if (
        a.locked
        or a.shared
        or a.edge_legends
        or a.obstacles
        or a.labels
        or not a.mains
        or any(m.projected for m in a.mains)
    ):
        return None
    elements = manifest.get("elements") or []
    axes = [e for e in elements if e.get("role") in fig.AXES_ROLES]
    by = {}
    for e in axes:
        g = e.get("gid")
        if (
            not isinstance(g, str)
            or not g
            or g in by
            or e.get("role") != "axes"
            or e.get("position_locked")
            or e.get("resizable") is not True
            or not _frame(e, a.size)
        ):
            return None
        by[g] = e
    main = {m.gid: m for m in a.mains}
    if len(main) != len(a.mains) or not main.keys() <= by.keys():
        return None
    twins = []
    for g, m in main.items():
        if not m.twins:
            continue
        if len(m.twins) != 1 or m.twins[0] not in by:
            return None
        child = m.twins[0]
        d = _twin(by[g], child)
        if not d or _twin(by[child], g) != d or not _equal(_frame(by[child], a.size), m.plot):
            return None
        if m.equal or fig.equal_aspect(by[child]):
            return None
        twins.append((child, g, d))
    shared = {g for c, h, _ in twins for g in (c, h)}
    for g, el in by.items():
        if g not in shared and (el.get("layout_shared_scale") or any(_shared(el).values())):
            return None
    insets = []
    for g, rect, owner in a.insets:
        if owner not in main or g not in by or by[g].get("inset_of") != owner:
            return None
        x, y, r, b = main[owner].plot
        if rect[0] < x or rect[1] < y or rect[2] > r or rect[3] > b or fig.equal_aspect(by[g]):
            return None
        insets.append((g, owner, "inset"))
    # 色条位置与颜色是两个对象。只有二者都明确绑定在一个主轴上才能重排。
    cbs = [e for e in elements if e.get("role") == "colorbar"]
    if len(cbs) != len(a.colorbars):
        return None
    bars = []
    for cb in a.colorbars:
        if len(cb.hosts) != 1 or cb.hosts[0] not in main or cb.gid not in by:
            return None
        owner = cb.hosts[0]
        el = next((e for e in cbs if e.get("gid") == cb.gid + ".colorbar"), None)
        direction = "vertical" if cb.vertical else "horizontal"
        if (
            not el
            or not by[cb.gid].get("is_colorbar")
            or by[cb.gid].get("parent_gid") != owner
            or el.get("host_gid") != owner
            or el.get("owner_gids") != [owner]
            or fig._editable(el, "orientation") != direction
        ):
            return None
        d = int(not cb.vertical)
        p = main[owner].plot
        if cb.rect[d] < p[d + 2] and cb.rect[d + 2] > p[d]:
            return None
        bars.append((cb.gid, owner, direction))
    accounted = [*main, *(g for g, owner, _ in (*twins, *insets, *bars))]
    if len(accounted) != len(by) or set(accounted) != by.keys():
        return None
    slots = {owner: by[g].get("layout_parent_in_slot") for g, owner, _ in bars}
    return Links(a, tuple(twins), tuple(insets), tuple(bars), slots)


def measured(manifest):
    """初次和每次重绘都重新读取关联。另行保留原始几何用于验证。"""
    try:
        a = fig.analyze(manifest)
    except ValueError:
        return None, None
    links = capture(a, manifest)
    if not links:
        return None, None
    if links.bars:
        a = replace(a, mains=[replace(m, ink=fig.deco_ink(a, m)) for m in a.mains])
    return a, links


def page(manifest):
    a = layoutframe.independent_axes(manifest)
    if a and not a.colorbars:
        return a, None
    return measured(manifest)
