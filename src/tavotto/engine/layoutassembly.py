"""多份独立脚本一起排。只在本地保留轴身份、数据视图和标题归属。"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from functools import cache
from itertools import pairwise

from . import layoutdemand, layoutflow, layoutfonts, layoutframe, layoutlinks, quicklayoutfig as fig

CAP = "layout_assembly"
CAP_SPACING = "layout_trace_spacing"
CAP_CORNER = "layout_end_corner"


def _length(v):
    # 归一化外框在往返毫米时偶有几个微米的浮动。向上留出不到 0.02 mm。
    return round(math.ceil((v - 0.001) * 50) / 50, 2)


def _limits(a, manifest, targets=None):
    """用相邻刻度估计最小轴长。字宽来自当前渲染，随轴居中、靠左的文字单独计。"""
    ticks = {(m.gid, d): [] for m in a.mains for d in (0, 1)}
    centers = {m.gid: [0.0, 0.0] for m in a.mains}
    starts = dict.fromkeys(centers, 0.0)
    mains = {m.gid: m for m in a.mains}
    # 居中轴题和随轴左标题的伸出量随轴长变化。只在相应维度计入最小轴长，
    # 不把它们在小图里多伸出来的那段再算进固定边距。
    fixed = {g: list(m.plot) for g, m in mains.items()}
    for e in manifest.get("elements") or ():
        name = e.get("gid") or ""
        if name in mains:
            for box in fig.offsets(e, a.size):
                fixed[name] = fig._union([fixed[name], box])
        g = fig._owner(name)
        if g not in mains or e.get("role") not in fig.INK_ROLES:
            continue
        r = fig._rect(e.get("bbox"), a.size)
        if not r:
            continue
        p = mains[g].plot
        left_title = name == g + ".title_left" and abs(r[0] - p[0]) < 0.04
        if left_title:
            starts[g] = r[2] - p[0]
        for d, axis in enumerate("xy"):
            if d == 0 and left_title:
                continue
            if name.startswith(f"{g}.{axis}ticklabels_"):
                ticks[g, d].append(r)
            elif name in (f"{g}.{axis}label", g + ".title" if not d else ""):
                if abs(r[d] + r[d + 2] - p[d] - p[d + 2]) < 0.05:
                    size = layoutfonts.planned_length(e, targets, r[d + 2] - r[d])
                    centers[g][d] = max(centers[g][d], size)
                    continue
            fixed[g][d] = min(fixed[g][d], r[d])
            fixed[g][d + 2] = max(fixed[g][d + 2], r[d + 2])
    for m in a.mains:
        g = m.gid
        if m.twins or any(g in bar.hosts for bar in a.colorbars):
            fixed[g] = fig._union([fixed[g], m.ink])
        margin = [abs(x - y) for x, y in zip(m.plot, fixed[g], strict=True)]
        minimum = [max(0.0, starts[g] - margin[2]), 0.0]
        for d in (0, 1):
            length = m.plot[d + 2] - m.plot[d]
            excess = min(margin[d], margin[d + 2])
            minimum[d] = max(minimum[d], centers[g][d] - 2 * excess)
            ordered = sorted(ticks[g, d], key=lambda r: r[d] + r[d + 2])
            for left, right in pairwise(ordered):
                dist, need = fig.tick_distances(left, right, d)
                if dist > 0.01:
                    minimum[d] = max(minimum[d], length * need / dist)
        yield g, [_length(v) for v in margin], [_length(v) for v in minimum]


def _titles(a, manifest):
    elements = {e["gid"]: e for e in manifest.get("elements", []) if e.get("gid")}
    return tuple(
        (lab.group, lab.gid, fig.renumber(str(fig._editable(elements[lab.gid], "text") or ""), 0))
        for lab in sorted(a.attached, key=lambda lab: lab.letter)
    )


def numbered_view(manifest):
    """独立的预编号组图。保留每个标题与主轴的绑定、字母、数据范围和内容。"""
    a = layoutframe.independent_axes(manifest)
    if (
        not a
        or a.shared
        or len(a.mains) < 4
        or not any(m.equal for m in a.mains)
        or a.label_mode != "attached"
        or len(a.attached) != len(a.mains)
        or {lab.group for lab in a.attached} != {m.gid for m in a.mains}
        or any(lab.gid != lab.group + ".title_left" for lab in a.attached)
        or any(e.get("layout_shared_scale") for e in manifest.get("elements") or [])
    ):
        return None
    view = layoutframe.data_view(manifest)
    if not view or view.keys() != {m.gid for m in a.mains}:
        return None
    order = tuple((lab.group, lab.letter) for lab in a.attached)
    return view, order, _titles(a, manifest), _data(manifest)


def _data(manifest):
    return {
        e["gid"]: e["data_fingerprint"]
        for e in manifest.get("elements", [])
        if "data_fingerprint" in e
    }


@dataclass(frozen=True)
class Source:
    rows: list[list[str]]
    view: dict
    sizes: dict
    needs: dict
    flow: layoutflow.Source | None
    titles: tuple
    data: dict
    fixed: dict
    readouts: dict
    spacing: dict = field(default_factory=dict)
    links: layoutlinks.Links | None = None

    def analyze(self, manifest):
        if self.links:
            return layoutlinks.measured(manifest)[0]
        return (
            layoutframe.movable_grid(manifest)
            if self.flow
            else layoutframe.independent_axes(manifest)
        )

    def request(self, manifest, refs, *, targets=None):
        """坐标与文字都以当前帧为准，原稿分组、数据视图和主次用首次测量。"""
        a = self.analyze(manifest)
        if not a or not self.matches(a, manifest) or set(refs) != self.sizes.keys():
            return None
        return {
            "rows": [[refs[g] for g in row] for row in self.rows],
            "numbered": bool(self.titles),
            "axes": [
                {
                    "ref": refs[g],
                    "source_plot_mm": self.sizes[g],
                    **(
                        {"source_slot_mm": self.flow.slots[g]}
                        if self.flow and self.flow.slots and g in self.flow.slots
                        else {}
                    ),
                    "equal_aspect": self.fixed[g],
                    "detail_level": self.needs[g],
                    "readouts": self.readouts[g],
                    **({"trace_spacing": list(self.spacing[g])} if g in self.spacing else {}),
                    "margin_mm": margin,
                    "minimum_mm": minimum,
                }
                for g, margin, minimum in _limits(a, manifest, targets)
            ],
        }

    def matches(self, a, manifest):
        return (
            not a.shared
            and not a.labels
            and (
                self.links.validate(a, manifest)
                if self.links
                else (
                    not a.colorbars
                    and not any(
                        e.get("layout_shared_scale") for e in manifest.get("elements") or ()
                    )
                )
            )
            and self.view == layoutframe.data_view(manifest)
            and self.titles == _titles(a, manifest)
            and self.data == _data(manifest)
            and self.fixed == {m.gid: m.equal for m in a.mains}
        )


def source(a, manifest, boxes, sizes, mains, gap, *, spacing=False, comparison=None, links=None):
    """只接收能从原稿恢复的独立网格和单幅。共享比例、插图、手排宽窄等保留原途径。"""
    demand = comparison or layoutdemand.measure(manifest, mains, readouts=True, spacing=spacing)
    if not demand.panel or not a.mains or demand.readouts.keys() != sizes.keys():
        return None
    view = layoutframe.data_view(manifest)
    extras = set(links.children) | {g + ".colorbar" for g, _, _ in links.bars} if links else set()
    if not view or view.keys() != sizes.keys() | extras:
        return None
    axes = a.mains
    fixed = {m.gid: m.equal for m in axes}
    flow = None
    if len(axes) == 1:
        rows, needs = [[axes[0].gid]], {axes[0].gid: demand.panel}
    elif comparison:
        flow = layoutflow.original(
            a, manifest, boxes, sizes, demand.comparison, flexible=True, comparing=True, links=links
        )
        if not flow:
            return None
        rows, needs = flow.rows, flow.needs
    else:
        flow = layoutflow.source(a, manifest, boxes, sizes, demand.axes)
        if not flow and boxes:
            flow = layoutflow.original(a, manifest, boxes, sizes, demand.axes)
            if flow and not (flow.readable(a, locked_pair=True) and sliced(a, flow.rows, gap)):
                return None
        if not flow:
            return None
        rows, needs = flow.rows, flow.needs
    if a.attached and (
        not flow
        or [lab.group for lab in sorted(a.attached, key=lambda lab: lab.letter)]
        != [g for row in rows for g in row]
        or any(lab.gid != lab.group + ".title_left" for lab in a.attached)
    ):
        return None
    if not all(len(v) == 2 and all(math.isfinite(x) and x > 0 for x in v) for v in sizes.values()):
        return None
    # 普通轴撑满原格，等比图可以只贴住一对边。明确的宽窄列不拆。
    slots = flow.slots if flow and flow.slots else {}
    dx, dy = map(max, zip(*(slots.get(g, s) for g, s in sizes.items()), strict=True))
    for m in axes:
        w, h = sizes[m.gid]
        u, v = slots.get(m.gid, (w, h))
        if not 0.28 <= w / h <= 3.55 or (max if m.equal else min)(u / dx, v / dy) < 0.98:
            return None
        if m.equal:
            ratio = (m.plot[2] - m.plot[0]) / (m.plot[3] - m.plot[1])
            if abs(ratio * h / w - 1) > 0.002:
                return None
    result = Source(
        rows,
        view,
        sizes,
        needs,
        flow,
        _titles(a, manifest),
        _data(manifest),
        fixed,
        demand.readouts,
        demand.spacing,
        links,
    )
    return result if result.matches(a, manifest) else None


def sliced(a, rows, gap):
    """从实绘轴框验证能否按原读序逐刀分开。每刀两端齐边，并量到整侧的文字外沿。"""
    by_gid = {m.gid: m for m in a.mains}
    if (
        not rows
        or not all(len(r) == len(rows[0]) for r in rows)
        or {g for line in rows for g in line} != by_gid.keys()
    ):
        return False
    order = [g for line in rows for g in line]
    if not order or len(order) != len(by_gid):
        return False
    if _fits([by_gid[g] for g in order], gap):
        return True
    columns = [g for column in zip(*rows, strict=True) for g in column]
    if columns == order:
        return False
    axes = [by_gid[g] for g in columns]
    if a.attached:
        rank = {g: i for i, g in enumerate(order)}
        for i, m in enumerate(axes):
            for n in axes[i + 1 :]:
                if rank[m.gid] > rank[n.gid] and (m.plot[2] > n.plot[0] or m.plot[1] < n.plot[3]):
                    return False
    return _fits(axes, gap)


def _fits(axes, gap):
    @cache
    def bounds(i, j):
        return (fig._union([m.plot for m in axes[i:j]]), fig._union([m.ink for m in axes[i:j]]))

    @cache
    def fits(i, j):
        if j - i == 1:
            return True
        for k in range(i + 1, j):
            p, u = bounds(i, k)
            q, v = bounds(k, j)
            for d in (0, 1):
                if v[d] - u[d + 2] < gap - fig.GAP_TOL_MM:
                    continue
                # 只为两边实际存在的文字留白。共边时最长的轴题未必挨着切口。
                trailing = max(m.ink[d + 2] - m.plot[d + 2] for m in axes[i:k])
                leading = max(m.plot[d] - m.ink[d] for m in axes[k:j])
                if q[d] - p[d + 2] > gap + trailing + leading + 0.05:
                    continue
                if max(abs(p[z] - q[z]) for z in (1 - d, 3 - d)) > layoutflow.TOL_MM:
                    continue
                if fits(i, k) and fits(k, j):
                    return True
        return False

    return fits(0, len(axes))


def checked(source, manifest, gap, pad, *, analysis=None, page=None, ref=None):
    """复核的是改完字号和序号后真正显示出来的那一帧。"""
    a = analysis or source.analyze(manifest)
    if not a or not source.matches(a, manifest):
        return False
    w, h = a.size
    for m in a.mains:
        x, y, right, bottom = m.ink
        if min(x, y, w - right, h - bottom) < pad - fig.EDGE_TOL_MM:
            return False
        if not source.flow:
            dx, dy = m.plot[2] - m.plot[0], m.plot[3] - m.plot[1]
            u, v = source.sizes[m.gid]
            if min(dx, dy) < 8.0 or max(dx * v / (dy * u), dy * u / (dx * v)) > (
                1.002 if m.equal else 1.755
            ):
                return False
    if page and source.flow:
        return page.checked(ref, source, a)
    if source.flow and (
        not source.flow.readable(a, locked_pair=True) or a.label_mode != source.flow.labels
    ):
        return False
    return sliced(a, source.rows, gap)


def filled(request, trials, sources, grid, gap, frame, label_h, *, page=None):
    """外框内只给对齐所需的最长刻度、标题与整图序号留出空间。"""
    bounds = [
        max(t["margin_mm"][d] for p in request for t in p["assembly"]["axes"]) + frame + 0.05
        for d in range(4)
    ]
    has_labels = any(not p["assembly"]["numbered"] for p in request)
    groups = _end_corner(grid)
    if groups:
        d = int(grid["spans"][groups[1]] == [2, 1])
    else:
        d = 0 if [1, 2] in grid.get("spans", {}).values() else 1
    plots = {}
    for p in request:
        ref = p["ref"]
        t = trials[ref]
        a = sources[ref].analyze(t.manifest) if page else layoutframe.independent_axes(t.manifest)
        if not a or not checked(
            sources[ref], t.manifest, gap, frame, analysis=a, page=page, ref=ref
        ):
            return False
        plots[ref] = [
            (
                m.plot[d] + t.box[d],
                m.plot[d + 2] + t.box[d],
                (m.plot[2] - m.plot[0]) * (m.plot[3] - m.plot[1]),
                sources[ref].needs[m.gid],
                m.plot[3 - d],
            )
            for m in a.mains
        ]
        x, y, r, b = fig._union([m.plot for m in a.mains])
        w, h = a.size
        reserve = label_h + 0.65 if has_labels and p["assembly"]["numbered"] else 0
        if any(v > limit for v, limit in zip((x, y - reserve, w - r, h - b), bounds, strict=True)):
            return False
    two = len(trials) == 2 and grid["rows"] == grid["cols"] == 2 and len(grid.get("spans", {})) == 1
    if groups or two:
        # 并排时共用上沿，叠放时共用左沿。散稿另一端必须对应组内实际分隔线。
        if groups:
            _, above, below = groups
            group, one = plots[above], plots[below]
        else:
            group, one = sorted(plots.values(), key=lambda row: -len(row))
        start, end, _, level, _ = one[0]
        far = max(v[4] for v in group)
        # 下方的短图只认邻近的下沿，右侧短图只认紧挨它的最后一列。
        ends = [v[1] for v in group if (d and not groups) or v[4] >= far - layoutflow.TOL_MM]
        if (
            ((groups or d == 0) and (level > 2 or len(group) > 10))
            or abs(start - min(v[0] for v in group)) > layoutflow.TOL_MM
            or min(abs(end - e) for e in ends) > layoutflow.TOL_MM
        ):
            return False
        # 对齐只看相邻组图，主次仍须跨三份稿件比较。
        main = [area for row in plots.values() for _, _, area, level, _ in row if level >= 4]
        refs = [area for row in plots.values() for _, _, area, level, _ in row if level <= 2]
        return (
            bool(main and refs) and min(main) >= max(refs) * 1.045 and max(main) <= 4.01 * min(main)
        )
    return True


def complete(ops, refs, sources):
    """整页联合方案必须一次覆盖每份图和它的全部主轴，不能混用上轮留下的操作。"""
    if not isinstance(ops, list):
        return False
    expected = set()
    for ref, p in refs.items():
        expected.add((ref, "panel.place", None))
        expected.add((ref, "figure.size", None))
        if not sources[ref].titles:
            expected.add((ref, "label.place", None))
        for short in p.gid_of:
            expected.add((ref, "axes.position", short))
    for op in ops:
        if not isinstance(op, dict):
            return False
        key = op.get("ref"), op.get("op"), op.get("element_ref")
        if any(v is not None and not isinstance(v, str) for v in key) or key not in expected:
            return False
        expected.remove(key)
    return not expected


def _end_corner(grid):
    """两份完整组图，末张短图接在第二份的下方或右侧。格线由 grid_ok 实测。"""
    cells = grid.get("cells", {})
    if len(cells) != 3:
        return None
    keys = sorted(cells, key=cells.get)
    second = [1, 2]
    if (grid["rows"], grid["cols"]) == (2, 3):
        expected = [[0, 0], [0, 1], [1, 1]]
        first = [2, 1]
    elif (grid["rows"], grid["cols"]) == (3, 2):
        first = [1, 2]
        if cells[keys[-1]] == [1, 1]:
            expected = [[0, 0], [1, 0], [1, 1]]
            second = [2, 1]
        else:
            expected = [[0, 0], [1, 0], [2, 0]]
    else:
        return None
    if [cells[k] for k in keys] != expected:
        return None
    if grid.get("spans") != {keys[0]: first, keys[1]: second}:
        return None
    return keys


def grid_ok(grid, refs, labels, gap, frame, label_pt, *, corner=False, filled_only=False):
    """从真实图框核对跨格与编号。仅紧邻组图的孤立散图可以留一个外角。"""
    if not isinstance(grid, dict):
        return False
    cells = grid.get("cells")
    spans = grid.get("spans", {})
    if not (
        isinstance(cells, dict)
        and cells.keys() == refs.keys()
        and isinstance(spans, dict)
        and spans.keys() <= refs.keys()
    ):
        return False
    for n, key in (("rows", "row_ratios"), ("cols", "col_ratios")):
        count, items = grid.get(n), grid.get(key)
        if not (
            type(count) is int
            and 1 <= count <= len(refs)
            and isinstance(items, list)
            and len(items) == count
            and all(type(u) in (int, float) and 0 < u <= 1 for u in items)
            and abs(sum(items) - 1) < 1e-5
        ):
            return False
    marks = {lab["ref"]: lab for lab in labels}
    lw, lh = layoutframe.label_size(label_pt)
    rects = {}
    for k, p in refs.items():
        x, y, w, h = p.box
        t = y + frame
        if k in marks:
            mark = marks[k]
            if (
                abs(mark["x"] - x - frame) > 0.01
                or mark["y"] + lh > t + 0.01
                or mark["y"] < t - lh - 2.0
                or w - 2 * frame < lw
            ):
                return False
            t = mark["y"]
        rects[k] = x + frame, t, x + w - frame, y + h - frame

    def edges(d, ratios):
        start = min(r[d] for r in rects.values())
        size = max(r[d + 2] for r in rects.values()) - start
        return [start + size * sum(ratios[:i]) for i in range(len(ratios) + 1)]

    xs = edges(0, grid["col_ratios"])
    ys = edges(1, grid["row_ratios"])
    half = max(gap, 2 * frame) / 2
    taken = set()
    for k, rect in rects.items():
        cell, span = cells[k], spans.get(k, [1, 1])
        if not all(
            isinstance(v, list) and len(v) == 2 and all(type(u) is int for u in v)
            for v in (cell, span)
        ):
            return False
        i, j = cell
        m, n = span
        if min(i, j) < 0 or min(m, n) < 1 or i + m > grid["rows"] or j + n > grid["cols"]:
            return False
        expected = (
            xs[j] + (half if j else 0),
            ys[i] + (half if i else 0),
            xs[j + n] - (half if j + n < grid["cols"] else 0),
            ys[i + m] - (half if i + m < grid["rows"] else 0),
        )
        if max(abs(a - b) for a, b in zip(expected, rect, strict=True)) > layoutflow.TOL_MM:
            return False
        slots = {(y, x) for y in range(i, i + m) for x in range(j, j + n)}
        if taken & slots:
            return False
        taken.update(slots)
    # 没有脚本内编号时，界面直接按数组次序编号。
    if list(marks) != sorted(marks, key=cells.__getitem__):
        return False
    if "per_row" in grid:
        counts = [sum(i == r for i, j in cells.values()) for r in range(grid["rows"])]
        value = grid["per_row"]
        if (
            value != counts
            or any(type(v) is not int for v in value)
            or any(m > 1 for m, n in spans.values())
        ):
            return False
    if len(taken) == grid["rows"] * grid["cols"]:
        return True
    if filled_only:
        return False
    if groups := _end_corner(grid):
        first, above, below = groups
        fraction = grid["row_ratios"][-1] * grid["col_ratios"][-1]
        return (
            corner
            and len(refs[first].gid_of) >= 2
            and 2 <= len(refs[above].gid_of) <= 10
            and len(refs[below].gid_of) == 1
            and fraction <= (1 / 12 if cells[below] == [2, 0] else 1 / 20)
        )
    if len(refs) == 2 and grid["rows"] == grid["cols"] == 2 and len(taken) == 3:
        group, one = sorted(refs, key=lambda k: -len(refs[k].gid_of))
        if len(refs[group].gid_of) < 2 or len(refs[one].gid_of) != 1:
            return False
        if spans.get(group) == [1, 2]:
            return (
                cells[group] == [0, 0]
                and cells[one] == [1, 0]
                and grid["row_ratios"][1] * grid["col_ratios"][1] <= 1 / 8
            )
        return (
            spans.get(group) == [2, 1]
            and all(i == 0 for i, j in cells.values())
            and grid["row_ratios"][1] * grid["col_ratios"][cells[one][1]] <= 1 / 6
        )
    return False


def compact(request, trials):
    """先只估计默认轴题间距缩小后的外沿。找不到候选不必重画，找到后再用实测值验收。"""
    changes = {}
    reduced = []
    for panel in request:
        p = trials[panel["ref"]]
        pad = layoutframe.label_padding(p.manifest, p.patches, horizontal=True, vertical=True)
        if not pad:
            reduced.append(panel)
            continue
        changes[p.key] = pad
        inner = panel["assembly"]
        axes = []
        for t in inner["axes"]:
            g = p.gid_of[t["ref"]]
            m = list(t["margin_mm"])
            for index, side in ((0, ".ylabel"), (3, ".xlabel")):
                if g + side in pad.labels:
                    m[index] = max(0.0, _length(m[index] - layoutframe.PAD_SAVING_MM))
            axes.append(dict(t, margin_mm=m))
        reduced.append(dict(panel, assembly=dict(inner, axes=axes)))
    return (reduced, changes) if changes else (None, {})
