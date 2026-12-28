"""提前量出随轴移动的左标题。横向尺寸均为毫米，不传递文字内容。"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import pairwise

from . import layoutframe, quicklayoutfig as fig


@dataclass(frozen=True)
class Titles:
    bounds: dict[str, list[float]]
    preferred: float
    tight_minimum: float


def measure(
    a: fig.Analysis,
    manifest: dict,
    gap: float,
    pad: float,
    source_rows: list[list[str]] | None = None,
    *,
    paired: bool = False,
    flexible: bool = False,
) -> Titles | None:
    if (
        a.label_mode != "attached"
        or a.shared
        or a.edge_legends
        or a.colorbars
        or a.obstacles
        or a.locked
        or a.insets
        or not 2 <= len(a.mains) <= 25
        or not (flexible or any(m.equal for m in a.mains))
        or all(m.equal for m in a.mains)
        or len(a.attached) != len(a.mains)
        or any(m.plot[2] <= m.plot[0] or m.plot[3] <= m.plot[1] for m in a.mains)
        or any(m.twins or m.projected or m.row_peers or m.col_peers for m in a.mains)
    ):
        return None
    by_gid = {m.gid: m for m in a.mains}
    rows = fig.layout_of(a.mains)
    if source_rows:
        # 只按原稿算整齐网格的最低占宽。刻度和字宽仍量这一帧。
        # 换过行或在一列里叠放后，当前坐标已不再是等格。
        if paired and (
            [t.group for t in sorted(a.attached, key=lambda t: t.letter)]
            != [g for line in source_rows for g in line]
        ):
            return None
        if not paired and [m.gid for row in rows for col in row for m in col] != [
            g for line in source_rows for g in line
        ]:
            return None
        rows = [[[by_gid[g]] for g in line] for line in source_rows]
    n = len(rows[0])
    if n < 2 or any(len(row) != n or any(len(c) != 1 for c in row) for row in rows):
        return None
    labels = {lab.group: lab for lab in a.attached}
    if by_gid.keys() != labels.keys() or any(
        lab.gid != gid + ".title_left" or abs(lab.rect[0] - by_gid[gid].plot[0]) > 0.03
        for gid, lab in labels.items()
    ):
        return None
    right = {g: m.plot[2] for g, m in by_gid.items()}
    left = {g: m.plot[0] for g, m in by_gid.items()}
    ticks = {g: [] for g in by_gid}
    centers = {g: 0.0 for g in by_gid}
    for e in manifest.get("elements") or []:
        gid = e.get("gid")
        if not isinstance(gid, str):
            continue
        g = fig._owner(gid)
        if g not in by_gid or e.get("role") not in fig.INK_ROLES or gid == labels[g].gid:
            continue
        box = fig._rect(e.get("bbox"), a.size)
        if box is None:
            continue
        if (
            gid == g + ".xlabel"
            and abs(box[0] + box[2] - by_gid[g].plot[0] - by_gid[g].plot[2]) < 0.04
        ):
            centers[g] = box[2] - box[0]
        else:
            right[g] = max(right[g], box[2])
        default = e.get("auto_labelpad_pt") == layoutframe.DEFAULT_PAD_PT
        saving = layoutframe.PAD_SAVING_MM if gid == g + ".ylabel" and default else 0.0
        left[g] = min(left[g], box[0] + saving)
        if gid.startswith(g + ".xticklabels_"):
            ticks[g].append(box)
    bounds = {}
    for g, m in by_gid.items():
        width = m.plot[2] - m.plot[0]
        tick_width = 0.0
        for p, q in pairwise(sorted(ticks[g], key=lambda box: box[0] + box[2])):
            dist, need = fig.tick_distances(p, q, 0)
            if dist > 0.01:
                tick_width = max(tick_width, width * need / dist)
        bounds[g] = [
            round(labels[g].rect[2] - m.plot[0], 4),
            round(right[g] - m.plot[2], 4),
            round(tick_width, 4),
            round(centers[g], 4),
        ]

    # 判断何时值得收紧默认间距。优先给图轴留 8 mm 的短边，保留
    # 0.05 mm 给坐标写回。连 5 mm 都留不到时不额外改标题试排。
    def occupied(m, side):
        t, r, ticks, center = bounds[m.gid]
        w = max(ticks, side)
        if m.equal:
            w = max(w, side * (m.plot[2] - m.plot[0]) / (m.plot[3] - m.plot[1]))
        return max(t, r + w, (w + center) / 2)

    preferred = tight = 2 * pad + gap * (n - 1)
    for col in zip(*rows, strict=True):
        members = [cell[0] for cell in col]
        preferred += max(m.plot[0] - m.ink[0] for m in members) + max(
            occupied(m, 8.05) for m in members
        )
        tight += max(m.plot[0] - left[m.gid] for m in members) + max(
            occupied(m, 5.05) for m in members
        )
    return Titles(bounds, preferred, tight)
