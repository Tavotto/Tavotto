"""整页比较时按原脚本和原主轴核对身份。内容、轴名和数据范围只留在宿主。"""

from __future__ import annotations

from dataclasses import dataclass, replace

from . import (
    interference,
    layoutassembly,
    layoutdemand,
    layoutflow,
    layoutpeers,
    quicklayoutfig as fig,
)

CAP = "layout_page_comparisons"
MAX_AXES = 12
TOL = layoutflow.TOL_MM


def identify(records):
    """每幅图有自己的轴编号空间，比较时不能把所有 axes_0 当成一张图。"""
    rows = []
    counts, marks, patterns, levels = {}, {}, {}, {}
    for ref, (a, manifest, sizes, demand) in records.items():
        for g, key, family, fixed in layoutpeers.facts(a, manifest, sizes, demand):
            rows.append(((ref, g), key, family, fixed))
        for local, page in (
            (demand.readouts, counts),
            (demand.marks, marks),
            (demand.patterns, patterns),
            (demand.comparison, levels),
        ):
            page.update({(ref, g): value for g, value in local.items()})
    if not 2 <= len(counts) <= MAX_AXES or len(counts) != len(levels):
        return None
    groups = layoutpeers.matching(rows, counts)
    if not any(len({ref for ref, g in group}) > 1 for group in groups):
        return None
    hints = layoutdemand.Demand(readouts=counts, patterns=patterns, marks=marks)
    near = layoutpeers.neighbors(groups, hints)
    # 同组不能既被要求宽高相同，又被要求相互拉开面积。按最难读的成员保护整组。
    codes = {}
    for group in groups:
        level = max(levels[k] for k in group)
        for k in group:
            levels[k] = level
            if len(group) > 2 and k in patterns:
                codes[k] = patterns[k]
    return Comparison(groups, near, codes, levels, layoutpeers.signal_groups(groups, rows, counts))


def _rows(a):
    rows = fig.layout_of(a.mains)
    if not rows or any(len(c) != 1 for r in rows for c in r):
        return None
    return [[c[0].gid for c in row] for row in rows]


def _flat(rows):
    return [g for line in rows for g in line]


@dataclass(frozen=True)
class Comparison:
    groups: tuple
    neighbors: tuple
    patterns: dict
    levels: dict
    signals: tuple = ()

    def fields(self, trials, measured):
        short = {(ref, g): key for ref, p in trials.items() for key, g in p.gid_of.items()}

        def refs(groups):
            return [[[ref, short[ref, g]] for ref, g in group] for group in groups]

        for p in measured:
            ref = p["ref"]
            for item in p["assembly"]["axes"]:
                key = ref, trials[ref].gid_of[item["ref"]]
                if key in self.patterns:
                    item["comparison_profile"] = list(self.patterns[key])
        return {
            "match_sets": refs(self.groups),
            **({"match_neighbors": refs(self.neighbors)} if self.neighbors else {}),
            **({"match_signals": refs(self.signals)} if self.signals else {}),
        }

    def margins(self, analyses):
        # 各稿共享一条刻度外沿时，只能预留同组中实测到的最大装饰宽度。
        sizes = {}
        for ref, a in analyses.items():
            if not a:
                return None
            for m in a.mains:
                sizes[ref, m.gid] = tuple(abs(x - y) for x, y in zip(m.plot, m.ink, strict=True))
        for group in self.groups:
            if not all(k in sizes for k in group):
                return None
            envelope = tuple(map(max, zip(*(sizes[k] for k in group), strict=True)))
            for k in group:
                sizes[k] = envelope
        return sizes

    def checked(self, ref, source, a):
        rows = _rows(a)
        if not rows or a.label_mode != source.flow.labels:
            return False
        if source.titles and any(len(r) != len(rows[0]) for r in rows):
            return False
        original = _flat(source.rows)
        actual = _flat(rows)
        if actual != original:
            if source.titles:
                return False
            common = {g for group in self.groups for p, g in group if p == ref}
            if [g for g in original if g not in common] != [g for g in actual if g not in common]:
                return False
        flow = replace(source.flow, needs={g: self.levels[ref, g] for g in original})
        return flow.readable(a, matched=True)

    def _paired_strip(self, ref, a, rows, trials, plots, gap, inner, frame, limit, label_h):
        """相邻稿件与组图共用格缝。图号只在纵向留位置。"""
        if (len(rows) > 1 and any(len(r) != 1 for r in rows)) or len(_flat(rows)) < 2:
            return False
        d = int(len(rows) > 1)
        other_edges = (1 - d, 3 - d)
        space = max(gap, 2 * frame) - 2 * frame + (label_h + 0.65 if d else 0)
        members = {key: group for group in self.groups for key in group}
        axis = {m.gid: m for m in a.mains}
        keys = [(ref, g) for g in _flat(rows)]
        for (_, first), (_, second) in zip(keys, keys[1:]):
            left, right = axis[first], axis[second]
            if (
                right.ink[d] - left.ink[d + 2] < inner - fig.GAP_TOL_MM
                or right.plot[d] - left.plot[d + 2] > limit[d]
                or max(abs(left.plot[e] - right.plot[e]) for e in other_edges) > TOL
            ):
                return False

        # 完整的一排相邻稿件才能作证。每份可以是散图或一整列，但必须与本排直接相邻。
        def corresponding(key):
            for other in members.get(key, ()):
                if other[0] == ref:
                    continue
                extent = fig._union([box for (owner, _), box in plots.items() if owner == other[0]])
                if not all(
                    abs(plots[key][e] - rect[e]) <= TOL
                    for rect in (plots[other], extent)
                    for e in (d, d + 2)
                ):
                    continue
                lo, hi = sorted((plots[key], plots[other]), key=lambda rect: rect[1 - d])
                edge = 3 - d if plots[other] is lo else 1 - d
                if abs(plots[other][edge] - extent[edge]) > TOL:
                    continue
                # 多份横稿叠放时，外侧的整排散图仍然可以解释内排的缝。
                # 沿这一列逐个核对，不允许跳过异组图、借道别列或跨越空行。
                lane = [
                    k
                    for k in members[key]
                    if lo[1 - d] <= plots[k][1 - d] <= hi[1 - d]
                    and all(abs(plots[k][e] - plots[key][e]) <= TOL for e in (d, d + 2))
                ]
                if layoutpeers._connected(plots, lane, limit=limit):
                    yield other

        for start in corresponding(keys[0]):
            edge = plots[start][1 - d]
            previous = trials[start[0]].box
            for key in keys[1:]:
                found = next(
                    (o for o in corresponding(key) if abs(plots[o][1 - d] - edge) <= TOL), None
                )
                if not found:
                    break
                new = trials[found[0]].box
                if abs(new[d] - previous[d] - previous[d + 2] - space) > TOL:
                    break
                previous = new
            else:
                return True
        return False

    def _columns(self, ref, line, trials, plots, margins, gap, inner, frame, label_h):
        """两份横稿上下挨在一起时，每道共用列缝都必须能由两边实测的外沿解释。"""
        keys = [(ref, g) for g in line]
        if len(keys) < 2:
            return False

        def level(row):
            return all(abs(plots[k][d] - plots[row[0]][d]) <= TOL for k in row for d in (1, 3))

        def gutter(u, v):
            return margins[u][2] + inner + margins[v][0]

        if not level(keys):
            return False
        space = max(gap, 2 * frame) - 2 * frame + label_h + 0.65
        for other in trials:
            if other == ref:
                continue
            p, q = sorted((trials[ref].box, trials[other].box), key=lambda v: v[1])
            if abs(q[1] - p[1] - p[3] - space) > TOL:
                continue
            row = sorted((k for k in plots if k[0] == other), key=lambda k: plots[k][0])
            if len(row) != len(keys) or not level(row):
                continue
            pairs = list(zip(keys, row, strict=True))
            # 两排也可能各自与旁边的一列比较。整排共边、逐缝有据即可；
            # 哪些图必须相邻和等大由 verified 按整页的坐标另行检查。
            if any(abs(plots[u][d] - plots[v][d]) > TOL for u, v in pairs for d in (0, 2)):
                continue
            if all(
                abs(plots[b][0] - plots[a][2] - max(gutter(a, b), gutter(c, d))) <= TOL
                for (a, c), (b, d) in zip(pairs, pairs[1:])
            ):
                return True
        return False

    def _crossed(self, ref, a, rows, trials, plots, margins, gap, inner, frame, limit, label_h):
        """相邻两排可以跨列。量整排两端和每处切口，共用中缝必须有相邻稿的实测文字作证。"""

        def aligned(lines):
            return self._paired_strip(
                ref, a, lines, trials, plots, gap, inner, frame, limit, label_h
            )

        if aligned(rows):
            return True
        if a.attached:
            return False
        if len(rows) == 1:
            return self._columns(ref, rows[0], trials, plots, margins, gap, inner, frame, label_h)
        if len(rows) != 2:
            return False
        axis = {m.gid: m for m in a.mains}
        bands = []
        for line in rows:
            members = [axis[g] for g in line]
            if not layoutassembly._fits(members, inner) and not aligned([line]):
                return False
            bands.append(fig._union([plots[ref, g] for g in line]))
        upper, lower = bands
        if any(abs(upper[e] - lower[e]) > TOL for e in (0, 2)):
            return False
        space = lower[1] - upper[3]
        need = (
            max(margins[ref, g][3] for g in rows[0])
            + max(margins[ref, g][1] for g in rows[1])
            + inner
        )
        if space < need - fig.GAP_TOL_MM:
            return False
        if space <= need + TOL:
            return True
        # 对齐的是同一条横缝，上下两端都要在同一份相邻稿里量到。
        for other in trials:
            if other == ref:
                continue
            left = [
                key
                for key, (_, _, _, end) in plots.items()
                if key[0] == other and abs(end - upper[3]) <= TOL
            ]
            right = [
                key
                for key, (_, start, _, _) in plots.items()
                if key[0] == other and abs(start - lower[1]) <= TOL
            ]
            if not left or not right:
                continue
            required = max(margins[k][3] for k in left) + max(margins[k][1] for k in right) + inner
            if abs(space - required) > TOL:
                continue
            for group in self.groups:
                if any(k in left for k in group) and any((ref, g) in group for g in rows[0]):
                    return True
        return False

    def verified(self, trials, sources, gap, inner, frame, label_h):
        """复点和新排版用同一验收。测量带面板平移量的物理位置，不以连号代替邻接。"""
        analyses = {ref: sources[ref].analyze(p.manifest) for ref, p in trials.items()}
        margins = self.margins(analyses)
        if not margins or margins.keys() != self.levels.keys():
            return False
        envelope = tuple(map(max, zip(*margins.values(), strict=True)))
        limit = tuple(
            max(gap, 2 * frame) + envelope[d] + envelope[d + 2] + (label_h + 0.65 if d else 0) + TOL
            for d in range(2)
        )
        plots = {
            (ref, m.gid): tuple(v + trials[ref].box[d % 2] for d, v in enumerate(m.plot))
            for ref, a in analyses.items()
            for m in a.mains
        }
        for ref, a in analyses.items():
            rows = _rows(a)
            if not rows:
                return False
            decorated = []
            for m in a.mains:
                key = ref, m.gid
                ink = [v + (-1 if d < 2 else 1) * margins[key][d] for d, v in enumerate(m.plot)]
                decorated.append(replace(m, ink=ink))
            if sources[ref].flow and not (
                self.checked(ref, sources[ref], a)
                and (
                    layoutassembly.sliced(replace(a, mains=decorated), rows, inner)
                    or self._crossed(
                        ref,
                        replace(a, mains=decorated),
                        rows,
                        trials,
                        plots,
                        margins,
                        gap,
                        inner,
                        frame,
                        limit,
                        label_h,
                    )
                )
            ):
                return False
        # 各面板内侧还需让开最长的刻度、标题、图号。拒绝在两张图中间留空行。
        limit = tuple(v + max(0, inner - max(gap, 2 * frame)) + TOL for v in limit)
        areas = {}
        for k, (x, y, r, b) in plots.items():
            areas[k] = (r - x) * (b - y)
        dense = [v for k, v in areas.items() if self.levels[k] >= 4]
        sparse = [v for k, v in areas.items() if self.levels[k] <= 2]
        if dense and sparse and min(dense) < max(sparse) * 1.01:
            return False
        for group in self.groups:
            dims = [(plots[k][2] - plots[k][0], plots[k][3] - plots[k][1]) for k in group]
            if any(max(v) - min(v) > TOL for v in zip(*dims, strict=True)):
                return False
            if not layoutpeers._connected(plots, group, limit=limit):
                return False
        return True


class TickHistory:
    """自动刻度往返跳档时给短边一个实测上界。一次正常增减不应影响最优解。"""

    def __init__(self):
        self.previous = {}
        self.limits = {}

    def update(self, panels):
        from math import ceil, floor

        for panel in panels:
            w, h = panel["size_mm"]
            plots = {el["ref"]: (w * el["bbox"][2], h * el["bbox"][3]) for el in panel["elements"]}
            for ax in panel["assembly"]["axes"]:
                key = panel["ref"], ax["ref"]
                bounds = self.limits.get(key, [0.0, 0.0]).copy()
                for d, length in enumerate(plots[ax["ref"]]):
                    space = ax["minimum_mm"][d]
                    margin = ax.get("margin_mm", (0.0,) * 4)
                    # 自动刻度变多，单个刻度不一定更挤。纵轴上的负号可能只改变左边距。
                    extent = margin[1 - d] + margin[3 - d]
                    now = length, space, extent
                    prev = self.previous.get((key, d), ())
                    if len(prev) == 2:
                        first, before = prev
                        (lo, small, narrow), (hi, large, wide) = sorted((before, now))
                        pitch = large - small > max(1.0, 0.10 * small) and abs(
                            first[1] - space
                        ) < 0.25 * (large - small)
                        edge = abs(wide - narrow) > 1.0 and abs(first[2] - extent) < 0.10
                        # 短轴的刻度精度跳档时，旁边的文字可能一次增减好几毫米。
                        # 自身只允许小幅变化，两次同档还须落回更窄的长度范围。
                        step = min(2.0, lo * (0.10 if edge else 0.08))
                        if (
                            not bounds[d]
                            and abs(first[0] - length) <= min(2.0, lo * 0.08)
                            and (pitch or edge)
                            and 0.03 < hi - lo <= step
                            and lo >= 8.05
                            and lo > max(small, large) + (0.03 if edge else 0.4)
                        ):
                            # 自动刻度的转折点会随首次字号略偏。以整毫米退到较短的一侧，
                            # 最多退 1 mm，仍须满足全部刻度、比例与最小轴长。
                            # 离实测下限已不足 1 mm 时，取刚刚画得下的长度并向上
                            # 取一个测量分度。不能用取整后的上限把最小轴长截掉。
                            bounds[d] = (
                                ceil(lo * 50) / 50
                                if edge and lo - max(small, large) < 1.0
                                else floor(lo + 0.005)
                            )
                    self.previous[key, d] = (*prev[-1:], now)
                if any(bounds):
                    self.limits[key] = bounds
                    ax["stable_plot_mm"] = bounds


def across_axes(issues, source):
    """只让可以由下一轮共边调整消除的跨轴碰字进入试排，图内碰字不延迟处理。"""
    if not (issues and source and source.flow):
        return False
    followers = source.links.children if source.links else {}
    for kind, gids in issues:
        if kind != interference.CHECK_TEXT_OVERLAP or len(gids) != 2:
            return False
        a, b = (interference.owner_axes(g) for g in gids)
        left, right = followers.get(a, a), followers.get(b, b)
        if left == right or left not in source.sizes or right not in source.sizes:
            return False
    return True


def same_measurement(before, after):
    """连续重画的外沿恰好在向上取整的边界上摆动时，允许最多一个测量分度。

    只有已重复的两帧才调用。保留后续的真间距、重叠、净轴长与对照检查。
    """
    if len(before) != len(after):
        return False
    for old, new in zip(before, after, strict=True):
        if old.keys() != new.keys() or old != dict(new, axes=old["axes"]):
            return False
        if len(old["axes"]) != len(new["axes"]):
            return False
        for a, b in zip(old["axes"], new["axes"], strict=True):
            if a != dict(b, margin_mm=a["margin_mm"], minimum_mm=a["minimum_mm"]):
                return False
            for key in ("margin_mm", "minimum_mm"):
                if any(abs(x - y) > 0.02001 for x, y in zip(a[key], b[key], strict=True)):
                    return False
    return True
