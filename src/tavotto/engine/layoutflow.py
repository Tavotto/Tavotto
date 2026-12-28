"""判定哪些组图可以换行、分栏。用实绘坐标复核组件提出的自由布局。"""

from __future__ import annotations

from dataclasses import dataclass, replace
from itertools import pairwise
from math import hypot

from . import layoutframe, layoutlinks, layoutpeers, quicklayoutfig as fig

CAP_COMPARE = "layout_flow_comparisons"
TOL_MM = 0.05


@dataclass
class Trial:
    """只有组件实际换过布局，才允许在同一宽度从原稿重试一次。"""

    source: Source | None = None


def _order(rows):
    return [m.gid for row in rows for col in row for m in col]


def _spread(values, tolerance=TOL_MM):
    values = list(values)
    return max(values) - min(values) > tolerance


def _split(mains):
    """按实测的上沿和下沿还原两层。两张图不必在全页同一高度分隔。"""
    if not mains:
        return None
    top = min(m.plot[1] for m in mains)
    bottom = max(m.plot[3] for m in mains)
    rows = [[], []]
    for m in mains:
        first = abs(m.plot[1] - top) <= TOL_MM
        last = abs(m.plot[3] - bottom) <= TOL_MM
        if first == last:
            return None
        rows[int(last)].append(m)
    upper, lower = rows
    if len(upper) != len(lower) or not 2 <= len(upper) <= 5:
        return None
    for row in rows:
        row.sort(key=lambda m: m.plot[0])
        if any(a.plot[2] >= b.plot[0] for a, b in zip(row, row[1:])):
            return None
    if _spread(r[0].plot[0] for r in rows) or _spread(r[-1].plot[2] for r in rows):
        return None
    for i, (a, b) in enumerate(zip(upper, lower, strict=True)):
        if a.plot[3] >= b.plot[1]:
            return None
        if i:
            c, d = upper[i - 1], lower[i - 1]
            # 相邻两列之间必须有完整的竖分隔，或两排在同一高度分隔。
            vertical = abs(a.plot[0] - b.plot[0]) <= TOL_MM and abs(c.plot[2] - d.plot[2]) <= TOL_MM
            horizontal = (
                abs(a.plot[3] - c.plot[3]) <= TOL_MM and abs(b.plot[1] - d.plot[1]) <= TOL_MM
            )
            if not (vertical or horizontal):
                return None
    return rows


def _position(rows, actual, canvas):
    """允许按列续读。只有现加的画布序号才允许一对相邻图交换。"""
    source = [gid for row in rows for gid in row]
    order = [m.gid for row in actual for m in row]
    if len(rows) != 2 or len(rows[0]) != len(actual[0]) or sorted(order) != sorted(source):
        return False
    if source == order:
        return True
    if not _spread(m.plot[3] for m in actual[0]) and not _spread(m.plot[1] for m in actual[1]):
        return False
    if source[::2] + source[1::2] == order:
        # 列读必须确有上下对应的栏，不能把普通行读随意解释为列读。
        return all(
            abs(a.plot[d] - b.plot[d]) <= TOL_MM
            for a, b in zip(*actual, strict=True)
            for d in (0, 2)
        )
    if not canvas:
        return False
    diff = [i for i, (a, b) in enumerate(zip(source, order, strict=True)) if a != b]
    if len(diff) != 2:
        return False
    i, j = diff
    n = len(rows[0])
    return j - i == n or (j - i == 1 and i // n == j // n)


def labels_match(tiers, canvas):
    """画布序号按新位置逐行分配，每个必须跟着对应轴的左上角。"""
    axes = [m for row in tiers for m in row]
    if len(canvas) != len(axes):
        return False
    for m, (x, y) in zip(axes, canvas, strict=True):
        if min(axes, key=lambda o: hypot(o.ink[0] - x, o.ink[1] - y)) is not m:
            return False
        if x >= m.plot[2] or y >= m.plot[1]:
            return False
    return True


def _simple(a, links=None):
    return (
        2 <= len(a.mains) <= 12
        and a.label_mode in ("canvas", "attached")
        and not (a.locked or a.shared or a.edge_legends or a.obstacles)
        and (links is not None or not (a.colorbars or a.insets or any(m.twins for m in a.mains)))
        and not any(m.projected or m.row_peers or m.col_peers for m in a.mains)
        and all(a.group_of.get(m.gid) == m.gid for m in a.mains)
    )


@dataclass(frozen=True)
class Source:
    rows: list[list[str]]
    view: dict
    sizes: dict
    needs: dict
    labels: str
    peers: tuple = ()
    links: layoutlinks.Links | None = None
    slots: dict | None = None

    def request(self, refs):
        return [[refs[gid] for gid in row] for row in self.rows]

    def permits_pairs(self, a):
        if len(self.rows) != 2 or not 2 <= len(self.rows[0]) <= 5:
            return False
        if self.labels == "canvas":
            return True
        letters = sorted(a.attached, key=lambda lab: lab.letter)
        return [lab.group for lab in letters] == [g for row in self.rows for g in row]

    def tiers(self, a):
        if self.labels != a.label_mode:
            return None
        rows = _split(a.mains)
        if rows and self.permits_pairs(a) and _position(self.rows, rows, self.labels == "canvas"):
            return rows
        return None

    def measure(self, a, manifest, *, paired=False, matched=False, columns=False):
        """不采用求解器自报的网格。实测首尾齐边，每列内共用宽度，保持原来的阅读顺序。"""
        if (
            not _simple(a, self.links)
            or (self.links is not None and not self.links.validate(a, manifest))
            or a.label_mode != self.labels
            or layoutframe.data_view(manifest) != self.view
        ):
            return None
        if paired:
            tiers = self.tiers(a)
            if not tiers:
                return None
            rows = [[[m] for m in row] for row in tiers]
        else:
            if columns:
                tiers = layoutpeers.columns(a.mains, TOL_MM)
                if not matched or not tiers:
                    return None
                rows = [[[m] for m in line] for line in tiers]
            else:
                rows = fig.layout_of(a.mains)
            if matched and not layoutpeers.same_size(a.mains, self.peers, TOL_MM):
                return None
            if _order(rows) != [g for line in self.rows for g in line]:
                if not (
                    matched
                    and self.labels == "canvas"
                    and layoutpeers.gathered(self.rows, rows, self.peers)
                ):
                    return None
        if not self.links and any(
            e.get("layout_shared_scale") for e in manifest.get("elements") or []
        ):
            return None
        if _spread(r[0][0].plot[0] for r in rows) or _spread(r[-1][0].plot[2] for r in rows):
            return None
        classes = {}
        for index, row in enumerate(rows):
            if not (paired or columns) and (
                _spread(c[0].plot[1] for c in row) or _spread(c[-1].plot[3] for c in row)
            ):
                if not (
                    matched
                    and len(rows) > 1
                    and layoutpeers.row_edges(row, last=index == len(rows) - 1, tol=TOL_MM)
                ):
                    return None
            for col in row:
                if _spread(m.plot[0] for m in col) or _spread(m.plot[2] for m in col):
                    return None
                for m in col:
                    classes[m.gid] = index
        return classes if self.readable(a, matched=matched) else None

    def readable(self, a, *, locked_pair=False, matched=False):
        """用当前净轴框和原稿核对形变、短边及重点图的面积。"""
        levels = dict(self.needs)
        if matched:
            for group in self.peers:
                level = max(levels[g] for g in group)
                for g in group:
                    levels[g] = level
        main, guide = [], []
        for m in a.mains:
            x, y, right, bottom = m.plot
            w, h = right - x, bottom - y
            sw, sh = self.sizes[m.gid]
            if min(w, h) < 8.0 or min(sw, sh) <= 0:
                return False
            ratio = w * sh / (h * sw)
            if max(ratio, 1 / ratio) > (1.002 if m.equal else 1.755):
                return False
            if levels[m.gid] >= 4:
                main.append(w * h)
            elif levels[m.gid] <= 2:
                guide.append(w * h)
        if not guide or not main or min(main) >= (1.01 if matched else 1.045) * max(guide):
            return True
        # 整页中同尺寸的定比标尺和像场可共边。其余主轴仍须比简图大，
        # 不能把整个原网格等分然后当作做过主次优化。
        if not locked_pair or sum(main) < 1.15 * max(guide) * len(main):
            return False
        matched = []
        small = []
        for m in a.mains:
            w, h = m.plot[2] - m.plot[0], m.plot[3] - m.plot[1]
            level = self.needs[m.gid]
            if level <= 2 and w * h * 1.045 > min(main):
                if not m.equal:
                    return False
                matched.append((w, h))
            if level >= 4 and w * h < 1.045 * max(guide):
                if not m.equal or w * h < max(guide) * 0.999:
                    return False
                small.append((w, h))
        return all(
            any(abs(w - u) < 0.01 and abs(h - v) < 0.01 for u, v in matched) for w, h in small
        )


def centered_spans(a, manifest):
    """居中轴标题的两端会随轴缩短而伸出。只在共边求解时提供两个方向的净长下限。"""
    plots = {m.gid: m.plot for m in a.mains}
    spans = {}
    bounds = {g: list(p) for g, p in plots.items()}
    for el in manifest.get("elements") or ():
        key = el.get("gid")
        if el.get("role") not in fig.INK_ROLES or not isinstance(key, str):
            continue
        gid = fig._owner(key)
        if gid not in plots or not (box := fig._rect(el.get("bbox"), a.size)):
            continue
        plot = plots[gid]
        for d, name in enumerate((".xlabel", ".ylabel")):
            if key == gid + name and abs(box[d] + box[d + 2] - plot[d] - plot[d + 2]) < 0.04:
                spans.setdefault(gid, [0.0, 0.0])[d] = box[d + 2] - box[d]
            else:
                edge = bounds[gid]
                edge[d] = min(edge[d], box[d])
                edge[d + 2] = max(edge[d + 2], box[d + 2])
    for gid, size in spans.items():
        plot, edge = plots[gid], bounds[gid]
        for d in (0, 1):
            spare = min(plot[d] - edge[d], edge[d + 2] - plot[d + 2])
            size[d] = round(max(0.0, size[d] - 2 * spare), 3)
    return {g: v for g, v in spans.items() if max(v) > 8.0}


def original(a, manifest, boxes, sizes, needs, *, flexible=False, comparing=False, links=None):
    """原脚本必须是等格的、彼此独立的组图。自定宽窄列、共享轴和手排顺序均保留。"""
    locked = any(m.equal for m in a.mains)
    if not _simple(a, links) or not (locked or flexible):
        return None
    names = {m.gid for m in a.mains}
    if (
        sizes.keys() != names
        or needs.keys() != names
        or (not comparing and (min(needs.values()) > 2 or max(needs.values()) < 4))
    ):
        return None
    if not links and any(e.get("layout_shared_scale") for e in manifest.get("elements") or []):
        return None
    original = a.mains
    if boxes:
        if "figure" not in boxes or not names.issubset(boxes):
            return None
        original = []
        h = boxes["figure"][3]
        for m in a.mains:
            x, y, w, v = boxes[m.gid]
            original.append(replace(m, plot=[x, h - y - v, x + w, h - y]))
    slots = {}
    if links and links.slots:
        original, slots = links.grid(original)
    rows = fig.layout_of(original)
    if (
        not rows
        or (not comparing and (len(rows) < 2 or len(rows[0]) < 2))
        or any(len(row) != len(rows[0]) or any(len(c) != 1 for c in row) for row in rows)
    ):
        return None
    # 比中心而不是左上角，兼容等比轴在原格内居中。
    for lines, d in ((rows, 1), (zip(*rows, strict=True), 0)):
        for line in lines:
            if _spread(((c[0].plot[d] + c[0].plot[d + 2]) / 2 for c in line), 0.25):
                return None
    if not locked:
        # 只有可复核的等宽、等高、等间距原稿才允许改变普通轴的分栏。
        # 手排的宽主图和分组之间特意留出的较大间隔均不改动。
        for d, line in ((0, rows[0]), (1, [r[0] for r in rows])):
            if _spread((slots.get(g, size)[d] for g, size in sizes.items()), 0.25):
                return None
            starts = [col[0].plot[d] for col in line]
            if len(starts) > 1 and _spread(
                (right - left for left, right in pairwise(starts)), 0.25
            ):
                return None
    view = layoutframe.data_view(manifest)
    if not view:
        return None
    return Source(
        [[c[0].gid for c in row] for row in rows],
        view,
        sizes,
        needs,
        a.label_mode,
        links=links,
        slots=slots or None,
    )


def source(a, manifest, boxes, sizes, needs, *, flexible=False, peers=(), links=None):
    result = original(
        a, manifest, boxes, sizes, needs, flexible=flexible, comparing=bool(peers), links=links
    )
    if not result:
        return None
    if peers:
        result = replace(result, peers=peers)
    if [g for row in result.rows for g in row] != _order(fig.layout_of(a.mains)):
        # 已有的手工顺序不能当成新原稿。只有可复核的两层分栏才可以继续。
        if not boxes or not (
            result.measure(a, manifest, paired=True)
            or (
                peers
                and (
                    result.measure(a, manifest, matched=True)
                    or result.measure(a, manifest, matched=True, columns=True)
                )
            )
        ):
            return None
    return result
