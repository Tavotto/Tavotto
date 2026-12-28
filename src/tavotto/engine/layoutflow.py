"""判定哪些组图可以换行、分栏。用实绘坐标复核组件提出的自由布局。"""

from __future__ import annotations

from dataclasses import dataclass, replace

from . import layoutframe, quicklayoutfig as fig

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


def _simple(a):
    return (
        3 <= len(a.mains) <= 12
        and a.label_mode in ("canvas", "attached")
        and not (a.locked or a.shared or a.edge_legends or a.obstacles or a.colorbars or a.insets)
        and not any(m.projected or m.twins or m.row_peers or m.col_peers for m in a.mains)
        and all(a.group_of.get(m.gid) == m.gid for m in a.mains)
    )


@dataclass(frozen=True)
class Source:
    rows: list[list[str]]
    view: dict
    sizes: dict
    needs: dict
    labels: str

    def request(self, refs):
        return [[refs[gid] for gid in row] for row in self.rows]

    def measure(self, a, manifest):
        """不采用求解器自报的网格。实测首尾齐边，每列内共用宽度，保持原来的阅读顺序。"""
        if (
            not _simple(a)
            or a.label_mode != self.labels
            or layoutframe.data_view(manifest) != self.view
        ):
            return None
        rows = fig.layout_of(a.mains)
        if _order(rows) != [g for line in self.rows for g in line]:
            return None
        if any(e.get("layout_shared_scale") for e in manifest.get("elements") or []):
            return None
        if _spread(r[0][0].plot[0] for r in rows) or _spread(r[-1][0].plot[2] for r in rows):
            return None
        classes = {}
        for index, row in enumerate(rows):
            if _spread(c[0].plot[1] for c in row) or _spread(c[-1].plot[3] for c in row):
                return None
            for col in row:
                if _spread(m.plot[0] for m in col) or _spread(m.plot[2] for m in col):
                    return None
                for m in col:
                    classes[m.gid] = index
        main, guide = [], []
        for m in a.mains:
            x, y, right, bottom = m.plot
            w, h = right - x, bottom - y
            sw, sh = self.sizes[m.gid]
            if min(w, h) < 8.0 or min(sw, sh) <= 0:
                return None
            ratio = w * sh / (h * sw)
            if max(ratio, 1 / ratio) > (1.002 if m.equal else 1.755):
                return None
            if self.needs[m.gid] >= 4:
                main.append(w * h)
            elif self.needs[m.gid] <= 2:
                guide.append(w * h)
        if min(main) < 1.045 * max(guide):
            return None
        return classes


def source(a, manifest, boxes, sizes, needs):
    """原脚本必须是等格的、彼此独立的组图。自定宽窄列、共享轴和手排顺序均保留。"""
    if not _simple(a) or not any(m.equal for m in a.mains):
        return None
    names = {m.gid for m in a.mains}
    if (
        sizes.keys() != names
        or needs.keys() != names
        or min(needs.values()) > 2
        or max(needs.values()) < 4
    ):
        return None
    if any(e.get("layout_shared_scale") for e in manifest.get("elements") or []):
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
    rows = fig.layout_of(original)
    if (
        len(rows) < 2
        or len(rows[0]) < 2
        or any(len(row) != len(rows[0]) or any(len(c) != 1 for c in row) for row in rows)
        or _order(rows) != _order(fig.layout_of(a.mains))
    ):
        return None
    # 比中心而不是左上角，兼容等比轴在原格内居中。
    for lines, d in ((rows, 1), (zip(*rows, strict=True), 0)):
        for line in lines:
            if _spread(((c[0].plot[d] + c[0].plot[d + 2]) / 2 for c in line), 0.25):
                return None
    view = layoutframe.data_view(manifest)
    if not view:
        return None
    return Source([[c[0].gid for c in row] for row in rows], view, sizes, needs, a.label_mode)
