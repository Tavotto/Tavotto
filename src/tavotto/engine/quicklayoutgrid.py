"""一键排版格子版的宿主侧（ADR 0199 2026-12-29 修订）：向组件如实报绘图区、把候选真渲染出来并核验。

流程分两步，都**只算不写**：

1. `list_candidates`：渲染各图一次（按需等比缩小、按规范修），量出绘图区交给组件（`grid: true`），拿回至多几个候选的几何。
2. `preview`：把其中一个候选落成各图覆盖、真渲染、按实测边距重问组件直到放得下，核验通过才交给前端。

权益判断沿用 `quicklayout.licensed()`，本模块不另登记调用点。任务（`Job`）只存在内存里，不持有任何 worker：
每次请求由路由现建渲染闭包。
"""

from __future__ import annotations

import json
import logging
import math
import shutil
import tempfile
import threading
import time
import uuid
from contextlib import AbstractContextManager
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import layoutframe, patchspec, prohost, quicklayout, quicklayoutfig
from .quicklayout import Panel, QuickLayoutError

LOG = logging.getLogger("tavotto.quicklayout")

CAP_GRID = "layout_grid"
CMD = "quick_layout.plan"
#: 组件认的操作闭集
OPS = frozenset({"panel.place", "figure.size", "axes.position", "label.place", "axes.aspect"})
NAME_CODES = frozenset({"columns", "rows", "one_row", "composite_right", "fill", "grouped"})
MAX_CANDIDATES = 4
#: 实测边距比报给组件的多出这么多（mm）就带着实测值重问
MARGIN_TOL_MM = 0.3
#: 一个候选最多重问几次
MAX_REASK = 3
SAME_LAYOUT = 0.03  # 图的位置大小都差不到这个比例 = 同一个版面
#: 序号与同一行的字之间至少留这么多；相邻图的字与字之间至少留 `TEXT_APART_MM`
LABEL_CLEAR_MM, TEXT_APART_MM = 0.5, 2.0
ABOVE_SLACK_MM = 0.5  # 上方图例比绘图区宽出这么多以内不算宽
# 上方图例要排进两行时收紧到的间距（字号的倍数）
KEEP_FONT_PT = 12.0
FOLD_AT_WIDTH_MM, FOLD_BELOW_MM = 150.0, 22.0  # 双栏宽下最小一格窄于此才折行
TICK_GAP_MM = 0.3
MIN_FONT_PT = 5.0
BAR_GAP_MM, BAR_SIZE_MM = (1.5, 2.5), (2.5, 3.5)
LEGEND_TIGHTER = {"handlelength": 0.8, "handletextpad": 0.3, "columnspacing": 0.5}
TIGHTER_GAIN_MM = 4.0  # 收紧一档大致能省出的宽度
LEGEND_TITLE_MM = 1.0  # 图例框下沿到标题框上沿（无边框图例框内留白归零），字与字约 1.5 mm
LEGEND_TIGHT = {"handlelength": 1.0, "handletextpad": 0.4, "columnspacing": 0.8}
TEXT_ROLES = frozenset({"ticklabel", "axis_label", "title", "text", "legend"})
LABEL_AVOIDS = TEXT_ROLES | {"axes", "axes3d"}
#: 图例超出绘图区两侧这么多（mm）才当「轴外图例」报
OUTSIDE_MIN_MM = 1.0
#: 组件画板四周固定留 1.5 mm，文字外沿再在画板内：页边欠缺按它判
PAD_MM = 1.5
JOB_TTL_S = 600.0
MAX_JOBS = 4
_SIDES = ("right", "left", "top", "bottom")


def available() -> bool:
    """有授权、组件装着且声明了格子版。任何一项不满足都是 `False`，前端照旧走原来的按钮。"""
    if not quicklayout.licensed():
        return False
    try:
        return CAP_GRID in prohost.caps(quicklayout.FEATURE)
    except prohost.ProUnavailable:
        return False


def _ask(solver: Callable | None, payload: dict) -> dict:
    try:
        got = (
            solver(payload)
            if solver is not None
            else prohost.call(CMD, payload, feature=quicklayout.FEATURE)
        )
    except prohost.ProUnavailable as exc:
        raise QuickLayoutError("unavailable", exc.code) from None
    if not isinstance(got, dict) or not isinstance(got.get("candidates"), list):
        raise QuickLayoutError("invalid_plan", "no candidates")
    return got


# ---------------------------------------------------------------------------
# 量一张图
# ---------------------------------------------------------------------------
def _rect(e: dict, size) -> list[float] | None:
    r = quicklayoutfig._rect(e.get("bbox"), size)  # noqa: SLF001 — 同一套换算
    return None if r is None else list(r)


def _union(rects: list) -> list[float]:
    return [
        min(r[0] for r in rects),
        min(r[1] for r in rects),
        max(r[2] for r in rects),
        max(r[3] for r in rects),
    ]


def _margins(plot: list, ink: list) -> list[float]:
    return [
        round(max(0.0, plot[0] - ink[0]), 2),
        round(max(0.0, plot[1] - ink[1]), 2),
        round(max(0.0, ink[2] - plot[2]), 2),
        round(max(0.0, ink[3] - plot[3]), 2),
    ]


_KIND_ORDER = ("image", "heatmap", "bar", "scatter", "line")


def _kind(manifest: dict, gids: set[str]) -> str:
    """轴里画的是什么（组件只拿它聚拢同类、认图像类）。"""
    found = set()
    for e in manifest.get("elements") or []:
        gid, role = str(e.get("gid")), e.get("role")
        if gid.partition(".")[0] not in gids or "." not in gid:
            continue
        if role in ("image", "scatter"):
            found.add(role)
        elif role == "bar_series":
            found.add("bar")
        elif role in ("line", "errorbar", "linecoll", "stem_series"):
            found.add("line")
        elif role == "collection" and any(f.get("prop") == "cmap" for f in e.get("editable") or []):
            found.add("heatmap")
    return next((k for k in _KIND_ORDER if k in found), "other")


def _broken_axes(a: quicklayoutfig.Analysis, by_gid: dict) -> bool:
    """断轴：两个相邻轴相对的两条边框都被藏起来。"""

    def hidden(gid: str, side: str) -> bool:
        return quicklayoutfig._editable(by_gid[gid], f"spine_{side}") is False  # noqa: SLF001

    for p in a.mains:
        for q in a.mains:
            if p is q:
                continue
            if p.plot[3] <= q.plot[1] and hidden(p.gid, "bottom") and hidden(q.gid, "top"):
                return True
            if p.plot[2] <= q.plot[0] and hidden(p.gid, "right") and hidden(q.gid, "left"):
                return True
    return False


def _leans_on_neighbour(a: quicklayoutfig.Analysis, by_gid: dict) -> bool:
    """共享坐标的组图要靠原来的相对位置才读得懂：上下叠着的，或右边那个没有自己的纵轴刻度字。"""
    mains = [m for m in a.mains if by_gid[m.gid].get("layout_shared_scale")]

    def numbered(gid: str) -> bool:
        return any(g.startswith(f"{gid}.yticklabels") for g in by_gid)

    for p in mains:
        for q in mains:
            if p is q:
                continue
            if p.plot[3] <= q.plot[1] and p.plot[0] < q.plot[2] and q.plot[0] < p.plot[2]:
                return True
            if p.plot[2] <= q.plot[0] and not numbered(q.gid):
                return True
    return False


def _projected(m, by_gid: dict) -> bool:
    return bool(m.projected or (by_gid[m.gid].get("layout_shape") or {}).get("projected"))


def _split_reason(manifest: dict, a: quicklayoutfig.Analysis, by_gid: dict) -> str:
    """这张图能不能拆成各个绘图区。空串 = 能；否则是整块处理的原因（没把握一律整块）。"""
    if not a.mains:
        return "no_axes"
    if any(e.get("role") == "axes3d" for e in by_gid.values()):
        return "projection"
    if a.locked:
        return "locked_axes"
    if a.obstacles:
        return "figure_element"
    if a.shared:
        return "shared_text"
    if any(len(c.hosts) != 1 for c in a.colorbars):
        return "shared_colorbar"
    if len(a.mains) > 1 and any(_projected(m, by_gid) for m in a.mains):
        return "projection"
    if any(not by_gid[gid].get("inset_of") for gid, _r, _h in a.insets):
        return "placed_inset"
    if _broken_axes(a, by_gid):
        return "broken_axes"
    if _leans_on_neighbour(a, by_gid):
        return "shared_axes"
    return ""


def region_members(manifest: dict) -> list[str]:
    """整张图只有一个主绘图区、却不能按普通单轴拆的三种（插图、断轴、单个三维）：回跟着主区一起落位的
    各轴 gid（第一个代表这个绘图区）。别的情况回空，照旧判整块或拆开。"""
    try:
        a = quicklayoutfig.analyze(manifest)
    except ValueError:
        return []
    by_gid = {e["gid"]: e for e in manifest.get("elements") or [] if e.get("gid")}
    if not a.mains or a.obstacles or a.shared or a.colorbars:
        return []
    mains = [m.gid for m in a.mains]
    insets = [gid for gid, *_rest in a.insets]
    if any(e.get("role") == "axes3d" for e in by_gid.values()):
        return mains if len(mains) == 1 and not insets else []
    if a.locked:
        return []
    if len(a.mains) == 2 and _broken_axes(a, by_gid):
        return mains + insets
    if len(a.mains) != 1:
        return []
    host = a.mains[0].plot
    loose = [(gid, r) for gid, r, _h in a.insets if not by_gid[gid].get("inset_of")]
    inside = all(
        host[0] <= (r[0] + r[2]) / 2 <= host[2] and host[1] <= (r[1] + r[3]) / 2 <= host[3]
        for _gid, r in loose
    )
    return mains + a.mains[0].twins + insets if loose and inside else []


# 三维图里不算「画出来的内容」的图元：标题、图例按边距算
_NOT_CONTENT = frozenset({"figure", "axes3d", "title", "legend", "legend_text"})


def _content(manifest: dict, gid: str, size) -> list[float] | None:
    """三维图实际画出内容的外框（mm）：轴框四周大片空白不算。"""
    rects = [
        r
        for e in manifest.get("elements") or []
        if e.get("role") not in _NOT_CONTENT
        if str(e.get("gid")).partition(".")[0] == gid
        if (r := _rect(e, size)) is not None
    ]
    return _union(rects) if rects else None


def _region(manifest: dict, by_gid: dict, members: list[str], size) -> list[float] | None:
    """一组轴的主绘图区（mm）：三维 = 画出内容的外框；其余 = 主轴外框的并集。"""
    if by_gid.get(members[0], {}).get("role") == "axes3d":
        return _content(manifest, members[0], size)
    rects = [r for gid in members if gid in by_gid if (r := _rect(by_gid[gid], size)) is not None]
    return _union(rects) if rects else None


def _shared_bar(a: quicklayoutfig.Analysis, by_gid: dict, width_mm: float | None):
    """整组共用一根色条、色条在整组右侧或下方、各格同大：这种组图能拆开折行。回那根色条，否则 None。"""
    if len(a.mains) < 2 or len(a.colorbars) != 1:
        return None
    if a.locked or a.obstacles or a.shared or a.insets or _broken_axes(a, by_gid):
        return None
    if any(e.get("role") == "axes3d" for e in by_gid.values()):
        return None
    if any(_projected(m, by_gid) or m.twins for m in a.mains):
        return None
    bar = a.colorbars[0]
    if sorted(bar.hosts) != sorted(m.gid for m in a.mains):
        return None
    widths = [m.plot[2] - m.plot[0] for m in a.mains]
    heights = [m.plot[3] - m.plot[1] for m in a.mains]
    if max(widths) - min(widths) > 0.5 or max(heights) - min(heights) > 0.5:
        return None
    # 整组缩到双栏宽时每格还看得清：保持原样整块摆，只有挤到看不清的才折行
    if width_mm is not None and min(widths) * FOLD_AT_WIDTH_MM / width_mm >= FOLD_BELOW_MM:
        return None
    edge = 2 if bar.vertical else 3  # 右缘 / 下缘
    if bar.rect[edge - 2] < max(m.plot[edge] for m in a.mains) - 0.5:
        return None
    # 折行后每一格要能自己读出横坐标（藏掉的刻度打不开）
    own = [any(g.startswith(f"{m.gid}.xticklabels") for g in by_gid) for m in a.mains]
    if not (all(own) or not any(own)):
        return None
    # 共用纵轴的组图折行后要补纵轴名称：名称只能照着那一格自己的标题造
    bare = [m.gid for m in a.mains if _no_ylabels(by_gid, m.gid)]
    named = any(f"{m.gid}.ylabel" in by_gid for m in a.mains)
    if bare and named and any(f"{g}.title" not in by_gid for g in bare):
        return None
    return bar


def _no_ylabels(by_gid: dict, owner: str) -> bool:
    return not any(g.startswith(f"{owner}.yticklabels") for g in by_gid)


def _within(value: float, low: float, high: float) -> float:
    return round(min(max(value, low), high), 2)


def _bar_spec(bar, mains) -> dict:
    """组件据此在组图外沿留位：间距、条宽、刻度与标题伸出条外的量（mm）。"""
    edge = 2 if bar.vertical else 3
    return {
        "at": "right" if bar.vertical else "bottom",
        # 原图拉得很宽时间隔、条宽跟着走样：收进单图色条的常见范围
        "gap_mm": _within(bar.rect[edge - 2] - max(m.plot[edge] for m in mains), *BAR_GAP_MM),
        "size_mm": _within(bar.rect[edge] - bar.rect[edge - 2], *BAR_SIZE_MM),
        "text_mm": round(max(0.0, bar.ink[edge] - bar.rect[edge]) + quicklayout.FRAME_PAD_MM, 2),
    }


@dataclass
class PlotFacts:
    gid: str  # 空 = 整块（整张图）
    entry: dict  # 发给组件的字段（不含 ref）
    attached: list[tuple[str, dict]] = field(default_factory=list)  # (gid, 组件字段)
    bars: list[tuple[str, dict]] = field(default_factory=list)  # 整组共用的色条（只记在第一个上）


def _tiles(a: quicklayoutfig.Analysis) -> dict:
    """整块的图：`inner` = 最小那个主子图绘图区占整张图宽、高的比例；多子图另报按几行几列占格。"""
    if not a.mains:
        return {}
    width, height = a.size
    out = {
        "inner": [
            round(min(1.0, min(m.plot[2] - m.plot[0] for m in a.mains) / width), 4),
            round(min(1.0, min(m.plot[3] - m.plot[1] for m in a.mains) / height), 4),
        ]
    }
    if len(a.mains) > 1:
        rows = quicklayoutfig.layout_of(a.mains)
        out["tiles"] = [min(8, len(rows)), min(8, max(len(row) for row in rows))]
    return out


def split_reason(manifest: dict) -> str:
    """这张图为什么得整块走（空串 = 能拆开）。"""
    try:
        a = quicklayoutfig.analyze(manifest)
    except ValueError:
        return "no_axes"
    by_gid = {e["gid"]: e for e in manifest.get("elements") or [] if e.get("gid")}
    return _split_reason(manifest, a, by_gid)


def _artwork(manifest: dict, gids: set[str], plot: list[float], size) -> list[float]:
    """绘图区连同图例以外的字占的框（刻度、轴名、标题）：图例在这个宽度里排不会撑大这张图。"""
    return _union(
        [plot]
        + [
            r
            for e in manifest.get("elements") or []
            if e.get("role") in quicklayoutfig.INK_ROLES - {"legend"}
            if str(e.get("gid")).partition(".")[0] in gids
            if (r := _rect(e, size)) is not None
        ]
    )


def _legends_above(p: Panel, label_pt: float = 8.0) -> None:
    """轴外右 / 左侧与上方的图例一律放到绘图区上方横排，不超过两行优先：先按原间距在绘图区宽内取最多列；
    排不进两行再收紧条目间距、放宽到轴名那么宽。轴内的、下方的、用户自己挪过的不动。"""
    try:
        a = quicklayoutfig.analyze(p.manifest or {})
    except ValueError:
        return
    for m in a.mains:
        gid = f"{m.gid}.legend"
        el = quicklayout._legend_el(p.manifest, gid)  # noqa: SLF001
        props = {f.get("prop") for f in (el or {}).get("editable") or []}
        if not {"loc", "loc_anchor", "ncol"} <= props or any(
            x.get("gid") == gid and x.get("prop") in quicklayout.POS_PROPS for x in p.base
        ):
            continue

        def rect(gid=gid):
            found = quicklayout._legend_el(p.manifest, gid)  # noqa: SLF001
            return _rect(found, p.size_mm)

        def plot(owner=m.gid):
            return _rect(quicklayout._legend_el(p.manifest, owner), p.size_mm)  # noqa: SLF001

        now, box = rect(), plot()
        if now is None or box is None:
            continue
        middle = (now[0] + now[2]) / 2
        level = now[1] < box[3] and now[3] > box[1]
        beside = level and not box[0] <= middle <= box[2]
        if not (beside or (now[1] + now[3]) / 2 < box[1]):
            continue
        over = quicklayout._above_title(p.manifest, gid)  # noqa: SLF001
        up = over if over is not None else quicklayout.LEGEND_OUTSIDE_ANCHOR[1]
        entries = quicklayout._legend_entries(p.manifest, gid)  # noqa: SLF001
        mine = {x.get("prop") for x in p.base if x.get("gid") == gid}
        tight = {k: v for k, v in LEGEND_TIGHT.items() if k in props - mine}
        frame = quicklayoutfig._editable(el, "frameon")  # noqa: SLF001
        if frame is False and "borderpad" in props - mine:  # 没有边框时框内留白只是白白隔开标题
            p.patches = quicklayout._upsert(p.patches, gid, "borderpad", 0.0)  # noqa: SLF001
            quicklayout._render(p, p.patches)  # noqa: SLF001

        def place(columns: int, spacing: dict, wide: bool, gid=gid, up=up, m=m, mine=mine):
            """按这一种排法重画；回 (图例框, 放得进的左右边)。"""
            box = plot()
            side = _artwork(p.manifest, {m.gid, *m.twins}, box, p.size_mm) if wide else box
            # 放宽时对着整幅字的中线居中：纵轴名那一侧比另一侧宽
            x = ((side[0] + side[2]) / 2 - box[0]) / (box[2] - box[0])
            patches = [
                q
                for q in p.patches
                if not (q.get("gid") == gid and q.get("prop") in LEGEND_TIGHT.keys() - mine)
            ]
            patches = quicklayout._with_pos(  # noqa: SLF001
                patches,
                gid,
                [
                    {"gid": gid, "prop": "loc", "value": "lower center"},
                    {"gid": gid, "prop": "loc_anchor", "value": [round(x, 4), up]},
                ],
            )
            patches = quicklayout._upsert(patches, gid, "ncol", columns)  # noqa: SLF001
            for prop, value in spacing.items():
                patches = quicklayout._upsert(patches, gid, prop, value)  # noqa: SLF001
            if patches != p.patches:
                p.patches = patches
                quicklayout._render(p, patches)  # noqa: SLF001
            return rect(), side

        def widest(spacing: dict, wide: bool, place=place, entries=entries) -> int:
            for columns in range(entries, 0, -1):
                got, side = place(columns, spacing, wide)
                if got is None or got[2] - got[0] <= side[2] - side[0] + ABOVE_SLACK_MM:
                    return columns
            return 1

        best = (widest({}, False), {}, False)
        if tight and entries > 2 * best[0]:
            other = widest(tight, True)
            if other > best[0]:
                best = (other, tight, True)
        place(*best)
        _settle_legend(p, gid, m, titled=over is not None, label_pt=label_pt)


def _settle_legend(p: Panel, gid: str, m, *, titled: bool, label_pt: float) -> None:
    """放好的上方图例再收一下：横向让出序号的位置（让得开时），纵向贴近标题（字与字约 1.5 mm）。"""
    for attempt in range(3):  # 挪过去之后轴高可能变了，按现在的量再对一次
        el = quicklayout._legend_el(p.manifest, gid)  # noqa: SLF001
        ax = quicklayout._legend_el(p.manifest, m.gid)  # noqa: SLF001
        now = next((q["value"] for q in p.patches if q["gid"] == gid and q["prop"] == "loc_anchor"), None)  # fmt: skip
        got, plot = _rect(el, p.size_mm), _rect(ax, p.size_mm)
        if now is None or got is None or plot is None:
            return
        art = _artwork(p.manifest, {m.gid, *m.twins}, plot, p.size_mm)
        x, y = float(now[0]), float(now[1])
        short = art[0] + layoutframe.label_size(label_pt)[0] + 2 * LABEL_CLEAR_MM - got[0]
        if short > 0 and got[2] + short <= art[2] + ABOVE_SLACK_MM:
            x += short / (plot[2] - plot[0])
        elif short > 0 and attempt == 0:  # 差一点就让得开：条目再收紧一档试一次
            props = {f.get("prop") for f in el.get("editable") or []}
            mine = {q.get("prop") for q in p.base if q.get("gid") == gid}
            tighter = {k: v for k, v in LEGEND_TIGHTER.items() if k in props - mine}
            if got[2] + short - (art[2] + ABOVE_SLACK_MM) <= TIGHTER_GAIN_MM:
                for prop, value in tighter.items():
                    p.patches = quicklayout._upsert(p.patches, gid, prop, value)  # noqa: SLF001
                quicklayout._render(p, p.patches)  # noqa: SLF001
                continue
        title = quicklayout._title_box(p.manifest, gid) if titled else None  # noqa: SLF001
        if title is not None:  # y 向下为正；锚点的高度向上为正
            y -= (title[1] * p.size_mm[1] - LEGEND_TITLE_MM - got[3]) / (plot[3] - plot[1])
        if abs(x - now[0]) < 1e-3 and abs(y - now[1]) < 1e-3:
            return
        p.patches = quicklayout._upsert(p.patches, gid, "loc_anchor", [round(x, 4), round(y, 4)])  # noqa: SLF001
        quicklayout._render(p, p.patches)  # noqa: SLF001


def _same_type(patches: list, gid: str, model: dict | None) -> list:
    """让 `gid` 的字与 `model` 那个元素一样（字体、字号、颜色、粗斜）。"""
    for prop in ("fontsize", "fontfamily", "color", "weight", "style"):
        value = quicklayoutfig._editable(model or {}, prop)  # noqa: SLF001
        if value not in (None, ""):
            patches = quicklayout._upsert(patches, gid, prop, value)  # noqa: SLF001
    return patches


def _shared_labels(p: Panel, original: dict, mains: list[str]) -> None:
    """共用纵轴的组图折行后：每行最左一格要有纵轴刻度与名称，不在最左的格子不要。"""
    was = {e["gid"]: e for e in original.get("elements") or [] if e.get("gid")}
    bare = {g for g in mains if _no_ylabels(was, g)}
    if not bare or len(bare) == len(mains):
        return
    now = {e["gid"]: e for e in (p.manifest or {}).get("elements") or [] if e.get("gid")}
    rects = {g: _rect(now.get(g) or {}, p.size_mm) for g in mains}
    if any(r is None for r in rects.values()):
        return
    first = {g for g, r in rects.items() if not any(o[0] < r[0] - 1.0 and abs(o[1] - r[1]) < 1.0 for o in rects.values())}  # fmt: skip
    source = next((g for g in mains if f"{g}.ylabel" in was), None)
    patches = p.patches
    for gid in mains:
        if (gid in first) == (gid not in bare):
            continue  # 本来就对
        patches = quicklayout._upsert(patches, f"{gid}.yticks", "visible", gid in first)  # noqa: SLF001
        if gid in first:  # 藏着的刻度没吃到规范修正：字照着有字的那一格
            model = next((now.get(f"{g}.yticks") for g in mains if g not in bare), None)
            patches = _same_type(patches, f"{gid}.yticks", model)
        if gid not in first and f"{gid}.ylabel" in was:
            patches = quicklayout._upsert(patches, f"{gid}.ylabel", "visible", False)  # noqa: SLF001
    named = source is not None
    copies = {}
    for gid in sorted(first & bare) if named else ():
        copies[gid] = f"{gid}.copy_qlylabel"
        label = now.get(f"{source}.ylabel") or was[f"{source}.ylabel"]
        value = {
            "src": f"{gid}.title",
            "text": str(quicklayoutfig._editable(label, "text") or ""),  # noqa: SLF001
            "at": [-0.3, 0.5],
        }
        patches = quicklayout._upsert(patches, copies[gid], "copy_of", value)  # noqa: SLF001
        patches = quicklayout._upsert(patches, copies[gid], "rotation", 90.0)  # noqa: SLF001
        patches = _same_type(patches, copies[gid], label)
    p.patches = patches
    quicklayout._render(p, patches)  # noqa: SLF001
    for _ in range(2):  # 对准第一格的纵轴名称：同样的水平偏移、同样上下居中
        now = {e["gid"]: e for e in p.manifest.get("elements") or [] if e.get("gid")}
        model = _rect(now.get(f"{source}.ylabel") or {}, p.size_mm)
        home = _rect(now.get(source) or {}, p.size_mm)
        patches = p.patches
        for gid, copy in copies.items():
            got, plot = _rect(now.get(copy) or {}, p.size_mm), _rect(now.get(gid) or {}, p.size_mm)
            if model is None or home is None or got is None or plot is None:
                return
            dx = (model[0] + model[2]) / 2 - home[0] - ((got[0] + got[2]) / 2 - plot[0])
            dy = (plot[1] + plot[3]) / 2 - (got[1] + got[3]) / 2  # 向下为正
            value = next(q["value"] for q in patches if q["gid"] == copy and q["prop"] == "copy_of")
            x, y = value["at"]
            at = [round(x + dx / (plot[2] - plot[0]), 4), round(y - dy / (plot[3] - plot[1]), 4)]
            if at != value["at"]:
                patches = quicklayout._upsert(patches, copy, "copy_of", {**value, "at": at})  # noqa: SLF001
        if patches == p.patches:
            return
        p.patches = patches
        quicklayout._render(p, patches)  # noqa: SLF001


def _keeps_fonts(manifest: dict) -> bool:
    """会拆开重摆的组图、字号又是常见大小的：图有多宽与排出来多宽无关，不跟着整图缩小，同页字号才一致。"""
    try:
        a = quicklayoutfig.analyze(manifest)
    except ValueError:
        return False
    by_gid = {e["gid"]: e for e in manifest.get("elements") or [] if e.get("gid")}
    if len(a.mains) < 2 or (
        _shared_bar(a, by_gid, float(manifest["size_mm"][0])) is None
        and _split_reason(manifest, a, by_gid)
    ):
        return False
    sizes = sorted(
        float(v)
        for e in manifest.get("elements") or []
        if e.get("role") in ("title", "axis_label", "ticks")
        if (v := quicklayoutfig._editable(e, "fontsize"))  # noqa: SLF001
    )
    return bool(sizes) and sizes[len(sizes) // 2] <= KEEP_FONT_PT


def _crowded_axis(manifest: dict, size) -> tuple[str, str] | None:
    """同一根轴上相邻两个刻度字贴在一起：回 (子图 gid, x|y)。"""
    groups: dict[tuple[str, str], list] = {}
    # 极坐标、三维的刻度字沿圆周 / 斜轴排，按一条直线比会误判
    round_axes = {
        e["gid"]
        for e in manifest.get("elements") or []
        if e.get("role") == "axes3d" or (e.get("layout_shape") or {}).get("projected")
    }
    for e in manifest.get("elements") or []:
        owner, _, tail = str(e.get("gid")).partition(".")
        if (
            owner not in round_axes
            and tail[1:].startswith("ticklabels_")
            and (r := _rect(e, size)) is not None
        ):
            groups.setdefault((owner, tail[0]), []).append(r)
    for (owner, axis), rects in groups.items():
        i = 0 if axis == "x" else 1
        ordered = sorted(rects, key=lambda r: r[i])
        if any(b[i] - a[i + 2] < TICK_GAP_MM for a, b in zip(ordered, ordered[1:])):
            return owner, axis
    return None


def _spread_ticks(p: Panel) -> None:
    """窄图上刻度字叠成一串：隔一个留一个。"""
    for _ in range(3):
        found = _crowded_axis(p.manifest or {}, p.size_mm)
        if found is None:
            return
        owner, axis = found
        by_gid = {e["gid"]: e for e in p.manifest.get("elements") or [] if e.get("gid")}
        ticks = by_gid.get(f"{owner}.{axis}ticks")
        values = quicklayoutfig._editable(ticks or {}, "major_values")  # noqa: SLF001
        limits = quicklayoutfig._editable(by_gid.get(owner) or {}, f"{axis}lim")  # noqa: SLF001
        if not isinstance(values, list) or not isinstance(limits, (list, tuple)):
            return
        lo, hi = sorted(float(v) for v in limits)
        slack = (hi - lo) * 1e-6
        shown = sorted(v for v in values if lo - slack <= v <= hi + slack)
        if len(shown) < 3:
            return
        # 隔一个留一个；再少就只留首尾两个
        rest = shown[::2] if len(shown) > 3 else [shown[0], shown[-1]]
        gid = f"{owner}.{axis}ticks"
        patches = quicklayout._upsert(p.patches, gid, "major_mode", "fixed")  # noqa: SLF001
        p.patches = quicklayout._upsert(patches, gid, "major_values", rest)  # noqa: SLF001
        quicklayout._render(p, p.patches)  # noqa: SLF001


def _integer_ticks(p: Panel, original: dict) -> None:
    """原来全是整数的刻度（行号、计数），改尺寸后自动换出小数的，改回整数。"""

    def shown(manifest: dict, owner: str, axis: str) -> list[float] | None:
        by_gid = {e["gid"]: e for e in manifest.get("elements") or [] if e.get("gid")}
        values = quicklayoutfig._editable(by_gid.get(f"{owner}.{axis}ticks") or {}, "major_values")  # noqa: SLF001
        limits = quicklayoutfig._editable(by_gid.get(owner) or {}, f"{axis}lim")  # noqa: SLF001
        if not isinstance(values, list) or not isinstance(limits, (list, tuple)):
            return None
        lo, hi = sorted(float(v) for v in limits)
        slack = (hi - lo) * 1e-6
        return sorted(float(v) for v in values if lo - slack <= float(v) <= hi + slack)

    owners = [e["gid"] for e in (p.manifest or {}).get("elements") or [] if e.get("role") == "axes"]
    for owner in owners:
        for axis in "xy":
            was, now = shown(original, owner, axis), shown(p.manifest, owner, axis)
            if not was or not now or len(was) < 2:
                continue
            if any(v % 1 for v in was) or not any(v % 1 for v in now):
                continue
            every = math.ceil(len(was) / len(now))
            gid = f"{owner}.{axis}ticks"
            patches = quicklayout._upsert(p.patches, gid, "major_mode", "fixed")  # noqa: SLF001
            p.patches = quicklayout._upsert(patches, gid, "major_values", was[::every])  # noqa: SLF001
            quicklayout._render(p, p.patches)  # noqa: SLF001


def _meets(a, b) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _title_row(elements: list, gids: set[str], left: float, size, label_pt: float) -> dict:
    """有标题的绘图区：序号放在墨迹左缘、与标题同一行起头撞不撞得上这张图自己的字。"""
    titles = [
        r
        for e in elements
        if e.get("role") == "title" and e["gid"].partition(".")[0] in gids
        if (r := _rect(e, size)) is not None
    ]
    if not titles:
        return {}
    lw, lh = layoutframe.label_size(label_pt)
    top = min(r[1] for r in titles)
    mark = [left, top, left + lw + LABEL_CLEAR_MM, top + lh]
    hit = any(
        _meets(mark, r)
        for e in elements
        if e.get("role") in TEXT_ROLES
        if (r := _rect(e, size)) is not None
    )
    return {"label_blocked": True} if hit else {"label_inline": True}


def _beside_plot(ink, bar, plot, vertical: bool) -> list[float]:
    """色条落位后跟绘图区一样长：长向只留它的字比色条本身多出来的那点（原图里比绘图区长的部分不算）。"""
    i, j = (1, 3) if vertical else (0, 2)
    out = list(ink)
    out[i] = plot[i] - max(0.0, bar[i] - ink[i])
    out[j] = plot[j] + max(0.0, ink[j] - bar[j])
    return out


def measure(
    manifest: dict,
    user_aspects: set[str] | frozenset = frozenset(),
    *,
    whole: bool = False,
    label_pt: float = 8.0,
    members: list[str] | None = None,
    split: bool = False,
) -> list[PlotFacts]:
    """一张图的绘图区事实（mm）。`user_aspects` = 用户自己写过比例覆盖（非 auto）的轴 gid；
    `whole` = 原图已经判过要整块走；`members` = 原图判出的「一个主绘图区带几个轴」（`region_members`）。"""
    size = tuple(float(v) for v in manifest["size_mm"])
    try:
        a = quicklayoutfig.analyze(manifest)
    except ValueError:
        a = None
    elements = [e for e in manifest.get("elements") or [] if isinstance(e, dict) and e.get("gid")]
    by_gid = {e["gid"]: e for e in elements}
    together = None
    if members and a is not None and all(g in by_gid for g in members):
        together = _region(manifest, by_gid, members, size)
    bar = None
    if a is not None and together is None:
        bar = _shared_bar(a, by_gid, None if split else size[0])
    # 排过版的组图不再重判拆不拆：折行后按整块量，各格变大的边距就看不见了
    split = (
        split and a is not None and (bar is not None or all(len(c.hosts) == 1 for c in a.colorbars))
    )
    if a is None or (
        together is None
        and bar is None
        and not split
        and (whole or _split_reason(manifest, a, by_gid))
    ):
        ratio = round(size[0] / size[1], 5)
        return [
            PlotFacts(
                gid="",
                entry={
                    **(_tiles(a) if a is not None else {}),
                    "kind": "other",
                    "margins": [0.0, 0.0, 0.0, 0.0],
                    "aspect": ratio,
                    "image": None,
                    "explicit": True,
                    "block": True,
                    "cell": [0, 0],
                },
            )
        ]
    cells = {}
    for r, row in enumerate(quicklayoutfig.layout_of(a.mains)):
        for c, column in enumerate(row):
            for m in column:
                cells[m.gid] = (r, c)
    labels_of: dict[str, list] = {}
    for lab in a.labels:
        labels_of.setdefault(lab.group, []).append(list(lab.rect))
    out = []
    mains = sorted(a.mains, key=lambda q: (cells[q.gid], q.plot[1], q.plot[0]))
    if together is not None:
        mains, cells = [next(q for q in a.mains if q.gid == members[0])], {members[0]: (0, 0)}
    for m in mains:
        gids = {m.gid, *m.twins} | set(members if together is not None else ())
        plot = list(together if together is not None else m.plot)
        inks, legends = [plot], []
        above = 0.0
        for e in elements:
            head, _, rest = e["gid"].partition(".")
            roles = quicklayoutfig.INK_ROLES
            if together is not None:  # 组里其余的轴（数据图元的框不裁剪，不能算）
                roles = roles | {"axes"}
            if head not in gids or e.get("role") not in roles or (not rest and together is None):
                continue
            if (r := _rect(e, size)) is None:
                continue
            (legends if e["role"] == "legend" else inks).append(r)
        inks += labels_of.get(m.gid, [])
        beside, topped = [], False
        artwork = _union(inks)
        for r in legends:
            level = r[1] < plot[3] and r[3] > plot[1]
            centre = (r[0] + r[2]) / 2
            if level and not plot[0] <= centre <= plot[2]:
                beside.append(r)
            elif level:
                inks.append(r)
            else:  # 图例在上 / 下方：只占上下的地方，比绘图区宽出来的部分缩放后会重排
                if (r[1] + r[3]) / 2 < plot[1]:
                    topped = True
                    out_of = max(artwork[0] - r[0], r[2] - artwork[2])
                    if out_of > ABOVE_SLACK_MM and r[2] - r[0] > plot[2] - plot[0] + ABOVE_SLACK_MM:
                        above = max(above, r[2] - r[0])
                x = _union(inks)
                inks.append([max(r[0], x[0]), r[1], min(r[2], x[2]), r[3]])
        legends = beside
        attached, spec = [], []
        for cb in a.colorbars:
            if cb.hosts != [m.gid]:
                continue
            r = list(cb.rect)
            if cb.vertical:
                at = "right" if (r[0] + r[2]) / 2 >= (plot[0] + plot[2]) / 2 else "left"
                gap = r[0] - plot[2] if at == "right" else plot[0] - r[2]
                thick = r[2] - r[0]
            else:
                at = "bottom" if (r[1] + r[3]) / 2 >= (plot[1] + plot[3]) / 2 else "top"
                gap = r[1] - plot[3] if at == "bottom" else plot[1] - r[3]
                thick = r[3] - r[1]
            spec.append(
                (
                    cb.gid,
                    {"at": at, "gap_mm": round(max(0.0, gap), 2), "size_mm": round(thick, 2)},
                )
            )
            attached.append(_beside_plot(list(cb.ink), r, plot, cb.vertical))
        if together is None:
            twins = [t for t in m.twins if by_gid[t].get("resizable") is not False]
            spec += [(t, {"at": "same"}) for t in twins]
        base = _union(inks + attached)
        outside = None
        if legends:
            box = _union(legends)
            over = {"left": base[0] - box[0], "right": box[2] - base[2]}
            side = max(over, key=over.get)
            if over[side] > OUTSIDE_MIN_MM:
                outside = {"side": side, "w": round(over[side], 2)}
                # 轴外那一侧单独报宽度，其余三边仍计进边距
                box[0 if side == "left" else 2] = base[0 if side == "left" else 2]
            base = _union([base, box])
        shape = by_gid[m.gid].get("layout_shape") or {}
        current = quicklayoutfig._editable(by_gid[m.gid], "aspect")  # noqa: SLF001
        locked = current not in (None, "auto") or bool(shape.get("box"))
        image = shape.get("image")
        if together is not None and by_gid[m.gid].get("role") != "axes3d":
            locked, image = False, None  # 插图 / 断轴：主区跟同行一样大，里面按比例跟着走
        if _projected(m, by_gid) or by_gid[m.gid].get("role") == "axes3d":  # 圆就是圆，立方就是立方
            locked, shape = True, {**shape, "explicit": True}
        if locked and shape.get("datalim") and not image:
            locked = False  # 框本来就能任意形状
        w, h = plot[2] - plot[0], plot[3] - plot[1]
        entry = {
            "kind": _kind(manifest, gids),
            # 组件的画板 = 绘图区 + 边距：边距另含画板边上的一丝留白，文字不贴边
            "margins": [round(v + quicklayout.FRAME_PAD_MM, 2) for v in _margins(plot, base)],
            "aspect": round(w / h, 5) if locked and h > 0 else None,
            "image": image,
            "explicit": bool(locked and (shape.get("explicit", True) or gids & set(user_aspects))),
            "block": False,
            "cell": list(cells[m.gid]),
        }
        if (
            _projected(m, by_gid) or by_gid[m.gid].get("role") == "axes3d"
        ):  # 组件据此不把整页拉成正方形
            entry["projected"] = True
        if outside:
            entry["outside"] = outside
        if above:
            entry["above"] = {"w": round(above, 2)}
        row = _title_row(elements, gids, base[0], size, label_pt)
        if topped:  # 上方有图例：序号放到行顶；图例左边让得开时与图例第一行同一行
            found = by_gid.get(f"{m.gid}.legend")
            legend = None if found is None else _rect(found, size)
            art = _artwork(manifest, {m.gid, *m.twins}, plot, size)
            room = art[0] + layoutframe.label_size(label_pt)[0] + LABEL_CLEAR_MM
            row = (
                {"label_inline": True} if legend and legend[0] >= room else {"label_blocked": True}
            )
        entry |= row
        if topped:
            entry["legend_above"] = True
        out.append(PlotFacts(gid=m.gid, entry=entry, attached=spec))
    if bar is not None:
        out[0].bars = [(bar.gid, _bar_spec(bar, a.mains))]
    _rescue_weak(out, by_gid)
    return out


def _rescue_weak(plots: list[PlotFacts], by_gid: dict) -> None:
    """只因「没有刻度数字」判成照片的格子（共享轴）：同色表的其余图像格都是数据图时，跟着算数据图。"""
    shapes = {p.gid: by_gid[p.gid].get("layout_shape") or {} for p in plots}
    for p in plots:
        mine = shapes[p.gid]
        if not mine.get("weak"):
            continue
        others = [s for g, s in shapes.items() if g != p.gid and s.get("cmap") == mine.get("cmap")]
        if others and all(s.get("image") == "data" for s in others):
            p.entry["image"] = "data"


# ---------------------------------------------------------------------------
# 排版加的 `axes.aspect=auto` 的来源
# ---------------------------------------------------------------------------
def split_layout_aspects(patches: list, layout_gids: list) -> tuple[list, set[str]]:
    """去掉上一次排版加的 `aspect=auto`。返回 `(剩下的覆盖, 用户自己定过比例的轴)`。

    只有「记在排版名下**且**值仍是 auto」的才算排版的；用户改过值就是用户的。"""
    mine = {g for g in layout_gids if isinstance(g, str)}
    kept, users = [], set()
    for x in patches:
        if x.get("prop") == "aspect":
            if x.get("gid") in mine and x.get("value") == "auto":
                continue
            if x.get("value") not in (None, "auto"):
                users.add(str(x.get("gid")))
        kept.append(x)
    return kept, users


# ---------------------------------------------------------------------------
# 任务
# ---------------------------------------------------------------------------
@dataclass
class Prepared:
    """一张图量好之后的起点（不持有 worker）。"""

    key: str
    rel_id: str
    base: list  # 文档里的覆盖（回滚用的是它，不在这里）
    box: list[float]
    start: list  # 候选从这份覆盖出发
    manifest: dict
    svg: str | None
    had: dict
    original: dict
    plots: list[PlotFacts]
    numbered: bool
    specfix_ok: bool | None
    raster: bool = False  # 整块只移动与等比缩放：不起 worker、不写覆盖
    aspects: list = field(default_factory=list)  # 这种图原有的 layout_aspects，原样带回
    members: list = field(default_factory=list)  # 一个主绘图区带几个轴（`region_members`）


@dataclass
class Job:
    id: str
    project: object
    workdir: str
    prepared: list[Prepared] = field(default_factory=list)  # 按阅读顺序
    payload: dict = field(default_factory=dict)
    candidates: list[dict] = field(default_factory=list)
    options: dict = field(default_factory=dict)
    cache: dict = field(default_factory=dict)
    spec_changes: set = field(default_factory=set)
    used: set = field(default_factory=set)
    titles: dict = field(default_factory=dict)  # 认定为序号的单图标题 {面板: gid}
    fixed: list = field(default_factory=list)
    shown: dict = field(default_factory=dict)  # 已交给前端的候选 id → (版式, 各图的框)
    cancelled: threading.Event = field(default_factory=threading.Event)
    lock: threading.Lock = field(default_factory=threading.Lock)
    touched: float = field(default_factory=time.monotonic)

    def check_cancelled(self) -> None:
        if self.cancelled.is_set():
            raise QuickLayoutError("cancelled")


_JOBS: dict[str, Job] = {}
_JOBS_LOCK = threading.Lock()


def _discard(job: Job) -> None:
    job.cancelled.set()
    shutil.rmtree(job.workdir, ignore_errors=True)


def open_job(project: object) -> Job:
    """开一个新任务；同一项目的旧任务作废，过期与超额的一并清掉。"""
    job = Job(uuid.uuid4().hex, project, tempfile.mkdtemp(prefix="tavotto-grid-"))
    now = time.monotonic()
    with _JOBS_LOCK:
        stale = [j for j in _JOBS.values() if j.project == project or now - j.touched > JOB_TTL_S]
        for j in stale:
            _JOBS.pop(j.id, None)
        while len(_JOBS) >= MAX_JOBS:
            stale.append(_JOBS.pop(min(_JOBS.values(), key=lambda j: j.touched).id))
        _JOBS[job.id] = job
    for j in stale:
        _discard(j)
    return job


def get_job(job_id: str, project: object) -> Job:
    with _JOBS_LOCK:
        job = _JOBS.get(job_id)
        if job is None or job.project != project or time.monotonic() - job.touched > JOB_TTL_S:
            raise QuickLayoutError("expired")
        job.touched = time.monotonic()
        return job


def has_job(project: object) -> bool:
    with _JOBS_LOCK:
        return any(j.project == project for j in _JOBS.values())


def close_job(job_id: str, project: object) -> bool:
    """关掉本项目的这个任务；回「真关掉了没有」（已经换了新任务、过期清掉的回 False）。"""
    with _JOBS_LOCK:
        job = _JOBS.get(job_id)
        if job is None or job.project != project:
            return False
        _JOBS.pop(job_id)
    _discard(job)
    return True


def _cached_render(job: Job, p: Panel) -> None:
    """同一张图同一份覆盖在一个任务里只渲染一次；取消在两次渲染之间生效。"""
    raw = p.render

    def render(patches: list) -> dict:
        job.check_cancelled()
        key = (p.rel_id, patchspec.patch_hash(patches))
        if (hit := job.cache.get(key)) is not None:
            return deepcopy(hit)
        resp = dict(raw(patches))
        # 画布 SVG 下一次渲染就被覆盖：判字形重叠要读它，复制一份
        if (svg := resp.get("svg_path")) is not None:
            try:
                copy = Path(job.workdir) / f"{uuid.uuid4().hex}.svg"
                shutil.copyfile(svg, copy)
                resp["svg_path"] = str(copy)
            except OSError:
                resp["svg_path"] = None
        if not resp.get("warnings"):
            job.cache[key] = deepcopy(resp)
        return resp

    p.render = render


# ---------------------------------------------------------------------------
# 位图：整块照片
# ---------------------------------------------------------------------------
def _raster_manifest(w: float, h: float) -> dict:
    """位图没有清单：整张就是墨迹，供排号与验收复用同一套。"""
    full = [0.0, 0.0, 1.0, 1.0]
    figure = {"gid": "figure", "role": "figure", "bbox": full, "ink_bbox": full}
    return {"size_mm": [w, h], "elements": [figure]}


def _no_render(_patches: list) -> dict:
    raise QuickLayoutError("invalid_plan", "bitmap cannot be re-rendered")


def _raster(item: dict) -> Prepared:
    """整块只移动与等比缩放的图：位图，或画布上旋转 / 翻转 / 裁剪过的图（`box` = 看得见的外框）。覆盖原样带回。"""
    key, rel_id, box = item["key"], item["id"], item["box"]
    patches = list(item.get("patches") or [])
    w, h = float(box[2]), float(box[3])
    if not (math.isfinite(w) and math.isfinite(h) and w > 0 and h > 0):
        raise QuickLayoutError("invalid_plan", "bad bitmap box")
    entry = {
        "kind": "image",
        "margins": [0.0, 0.0, 0.0, 0.0],
        "aspect": round(w / h, 5),
        "image": "photo",
        "explicit": True,
        "block": True,
        "cell": [0, 0],
    }
    if item.get("rigid_script"):  # 不是位图文件：是图，不是照片，组件按图的规则放大缩小
        entry["rigid"] = True
        entry |= _rigid_facts(item.get("manifest"), item.get("view"), w, h)
    manifest = _raster_manifest(w, h)
    return Prepared(
        key, rel_id, patches, list(box), patches, manifest, None, {}, manifest,
        [PlotFacts("", entry)], bool(item.get("letters")), None, raster=True,
        aspects=list(item.get("layout_aspects") or []),
    )  # fmt: skip


def _rigid_facts(manifest: dict | None, view, width: float, height: float) -> dict:
    """旋转 / 翻转 / 裁剪过的脚本图：`min_w_mm` = 看得见的外框缩到多宽时最小字刚好 5 pt；`inner` = 最小
    绘图区占可见外框的比例。`view` = 画布上的取景 `{rotation, crop}`；缺哪样读不出就不报哪样。"""
    if not manifest or not isinstance(view, dict):
        return {}
    try:
        a = quicklayoutfig.analyze(manifest)
        turned = int(round(float(view.get("rotation") or 0) / 90)) % 2 == 1
        crop = view.get("crop") or {"x": 0, "y": 0, "w": 1, "h": 1}
        cx, cy, cw, ch = (float(crop[k]) for k in ("x", "y", "w", "h"))
        size = [float(v) for v in manifest["size_mm"]]
        if not (cw > 0 and ch > 0 and size[0] > 0 and size[1] > 0 and width > 0):
            return {}
    except (ValueError, KeyError, TypeError):
        return {}
    out = {}
    # 整图在页面上的宽度：可见框（转过的先换回未转时的方向）除以裁剪比例
    content = height if turned else width
    fonts = [
        float(v)
        for e in manifest.get("elements") or []
        if e.get("role") in (*TEXT_ROLES, "ticks", "legend")
        if (v := quicklayoutfig._editable(e, "fontsize"))  # noqa: SLF001
    ]
    if fonts and content > 0:
        shown = content / cw / size[0]
        out["min_w_mm"] = round(width * MIN_FONT_PT / (min(fonts) * shown), 2)
    seen = []
    for m in a.mains:
        x0, y0, x1, y1 = (v / size[i % 2] for i, v in enumerate(m.plot))
        w = min(x1, cx + cw) - max(x0, cx)
        h = min(y1, cy + ch) - max(y0, cy)
        if w > 0 and h > 0:
            seen.append((w / cw, h / ch))
    if seen:
        inner = [round(min(1.0, min(v[i] for v in seen)), 4) for i in (0, 1)]
        out["inner"] = inner[::-1] if turned else inner
    return out


# ---------------------------------------------------------------------------
# 第一步：列候选
# ---------------------------------------------------------------------------
def list_candidates(
    job: Job,
    panels: list[Panel],
    fixed: list[dict],
    *,
    page: dict,
    target: str,
    gap_mm: float,
    profile: dict,
    fix_spec: bool = True,
    match_axis_text: bool = False,
    columns: int | None = None,
    canvas: str = "fit",
    options: dict | None = None,
    layout_aspects: dict[str, list] | None = None,
    taken: set[int] | None = None,
    rasters: list[dict] | None = None,
    page_labels: list[dict] | None = None,
    label_pt: float = 8.0,
    solver: Callable[[dict], dict] | None = None,
    parallel: bool = False,
    bind: Callable[[], AbstractContextManager] | None = None,
) -> dict:
    """`parallel` = 按图并行量（各图只动自己的 Panel 与热态，结果与逐张量相同；`bind` 见 `quicklayout._each`）。
    只在这几张图的会话能同时活着时开（`pool.reserve_sessions`）。
    `rasters` = `[{key, id, box}]`，参加排版的位图。返回 `{ok: True, job, candidates, ignored_options, reason}`；失败抛 `QuickLayoutError`。"""
    if not quicklayout.licensed():
        raise QuickLayoutError("not_licensed")
    if target not in quicklayout.TARGETS or not (0 <= gap_mm <= 20) or not math.isfinite(gap_mm):
        raise QuickLayoutError("invalid_plan", "bad options")
    if canvas not in quicklayout.CANVAS_MODES or (
        columns is not None and not (1 <= columns <= quicklayout.MAX_COLUMNS)
    ):
        raise QuickLayoutError("invalid_plan", "bad options")
    options = options or {}
    bitmaps = {r["key"]: _raster(r) for r in rasters or []}
    # 整块搬动的图自带的序号改不了：那几个字母就此占住，别的图跳过
    taken = set(taken or ()) | {int(n) for r in rasters or [] for n in r.get("letters") or []}
    boxes = {p.key: list(p.box) for p in panels}
    boxes |= {key: pre.box for key, pre in bitmaps.items()}
    reading = quicklayout._canvas_order(boxes)  # noqa: SLF001
    order = reading[0] if reading else list(boxes)
    by_key = {p.key: p for p in panels}
    ordered = [by_key[k] for k in order if k in by_key]
    widths = {
        name: round(quicklayout.target_width(profile, name, page), 3)
        for name in ("single", "double", "page")
    }
    fit_width = float(page["w"]) if canvas == "keep" else widths.get(target, widths["double"])
    aspects = layout_aspects or {}
    font_targets: dict = {}

    def each(fn: Callable[[Panel], object]) -> list:
        if not parallel:
            return [fn(p) for p in ordered]

        def guarded(p: Panel):
            try:
                return True, fn(p)
            except BaseException as exc:  # noqa: BLE001 — 按阅读顺序抛第一张的，与逐张量报同一张
                return False, exc

        got = quicklayout._each(ordered, guarded, bind)  # noqa: SLF001
        for p, (ok, value) in zip(ordered, got, strict=True):
            if not ok:
                value.quicklayout_key = p.key
                raise value
        return [value for _ok, value in got]

    def read(p: Panel) -> dict:
        p.legacy = False
        _cached_render(job, p)
        base, users = split_layout_aspects(p.base, aspects.get(p.key) or [])
        p.patches = base
        quicklayout._render(p, p.patches)  # noqa: SLF001
        state = {
            "had": quicklayout._clashes(p.manifest),  # noqa: SLF001
            "original": p.manifest,
            "users": users,
        }
        if not _keeps_fonts(p.manifest):
            quicklayout._downscale(p, fit_width)  # noqa: SLF001
        return state

    states: dict[str, dict] = {p.key: state for p, state in zip(ordered, each(read), strict=True)}
    if fix_spec and match_axis_text:
        font_targets = quicklayout._match_axis_fonts(ordered, profile)  # noqa: SLF001
    # 单图标题里的序号要整批合起来认（判据唯一出处 `quicklayout._batch_titles`），只判这一次
    originals = {key: states[key]["original"] for key in states}
    originals |= {key: pre.manifest for key, pre in bitmaps.items()}
    job.titles = quicklayout._batch_titles(  # noqa: SLF001
        originals,
        boxes,
        [f["box"] for f in fixed],
        page_labels or [],
        set(taken),
    )

    def prepare(p: Panel) -> Prepared:
        state = states[p.key]
        # 拆不拆按脚本原图判：规范修正会把断轴藏掉的边框画回来
        reason = split_reason(state["original"])
        members = region_members(state["original"])

        def fix(p=p, state=state, reason=reason):
            before = {(x.get("gid"), x.get("prop")): x.get("value") for x in p.patches}
            quicklayout._spec_with_fonts(  # noqa: SLF001
                p, profile, font_targets.get(p.key) or {}, state["had"]
            )
            for x in p.patches:
                k = (x.get("gid"), x.get("prop"))
                if k not in before or before[k] != x.get("value"):
                    category = quicklayout.SPEC_CATEGORY.get(str(x.get("prop")))
                    job.spec_changes.add(category or "other")
            if reason == "broken_axes":
                kept = [
                    x
                    for x in p.patches
                    if not str(x.get("prop")).startswith("spine_")
                    or (x.get("gid"), x.get("prop")) in before
                ]
                if len(kept) != len(p.patches):  # 补回边框会抹掉断口
                    p.patches = kept
                    quicklayout._render(p, kept)  # noqa: SLF001

        if fix_spec:
            fix()
        if members or not reason:
            _legends_above(p, label_pt)
            # 图例原样比图还宽时自动布局把轴压扁，规范修正整张回退；横排之后再修一次
            if fix_spec and p.specfix_ok is False:
                fix()
        return Prepared(
            key=p.key,
            rel_id=p.rel_id,
            base=list(p.base),
            box=list(p.box),
            start=list(p.patches),
            manifest=p.manifest,
            svg=p.svg_path,
            had=state["had"],
            original=state["original"],
            plots=measure(
                p.manifest,
                state["users"],
                whole=bool(reason),
                label_pt=label_pt,
                members=members,
            ),
            members=members,
            numbered=quicklayout._has_own_labels(p.manifest, job.titles.get(p.key)),  # noqa: SLF001
            specfix_ok=p.specfix_ok,
        )

    prepared = each(prepare)
    scripted = {pre.key: pre for pre in prepared}
    prepared = [scripted.get(key) or bitmaps[key] for key in order]
    job.prepared = prepared
    job.fixed = [dict(f) for f in fixed]
    job.used = set(taken)
    job.options = {
        "canvas": canvas,
        "page": dict(page),
        "profile": profile,
        "gap_mm": gap_mm,
        "label_pt": label_pt,
    }
    job.payload = {
        "grid": True,
        "options": {
            "width": target,
            "canvas": canvas,
            "gap_mm": float(gap_mm),
            "columns": columns,
            "same_size": options.get("same_size") is not False,
            "group_adjacent": options.get("group_adjacent") is not False,
            "inner_reorder": options.get("inner_reorder") is not False,
            "widths_mm": widths,
            "padding_mm": float(page.get("margin") or 0.0) or quicklayout.DEFAULT_PADDING_MM,
            "max_h_mm": quicklayout._page_height_limit(profile, fit_width),  # noqa: SLF001
        },
        **({"page": {"w": float(page["w"]), "h": float(page["h"])}} if canvas == "keep" else {}),
        "panels": [
            {
                "ref": f"o{i + 1}",
                "numbered": pre.numbered,
                "plots": [
                    {
                        "ref": f"a{j + 1}",
                        **plot.entry,
                        **(
                            {"natural": [round(float(v), 2) for v in pre.original["size_mm"]]}
                            if plot.entry["block"]
                            else {}
                        ),
                        **(
                            {
                                "attached": [
                                    {"ref": f"a{j + 1}.{k + 1}", **spec}
                                    for k, (_gid, spec) in enumerate(plot.attached)
                                ]
                            }
                            if plot.attached
                            else {}
                        ),
                    }
                    for j, plot in enumerate(pre.plots)
                ],
                **(
                    {
                        "shared_bars": [
                            {"ref": f"b{k + 1}", **spec}
                            for k, (_gid, spec) in enumerate(pre.plots[0].bars)
                        ]
                    }
                    if pre.plots[0].bars
                    else {}
                ),
            }
            for i, pre in enumerate(prepared)
        ],
    }
    if sum(len(pre.plots) for pre in prepared) < 2:
        raise QuickLayoutError("too_few")
    got = _ask(solver, job.payload)
    job.candidates = [_summary(c, job) for c in got["candidates"][:MAX_CANDIDATES]]
    reason = got.get("reason")
    if reason not in (None, "no_fit", "no_fit_width"):
        raise QuickLayoutError("invalid_plan", "bad reason")
    ignored = got.get("ignored_options")
    return {
        "ok": True,
        "job": job.id,
        "candidates": [_public(c) for c in job.candidates],
        "ignored_options": [
            o
            for o in (ignored if isinstance(ignored, list) else [])
            if o in ("same_size", "group_adjacent", "inner_reorder")
        ],
        "reason": reason,
    }


def _number(v, low: float, high: float) -> float:
    if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v):
        raise QuickLayoutError("invalid_plan", "not a number")
    if not low <= v <= high:
        raise QuickLayoutError("invalid_plan", "out of range")
    return float(v)


def _summary(c: object, job: Job) -> dict:
    if not isinstance(c, dict) or c.get("name_code") not in NAME_CODES:
        raise QuickLayoutError("invalid_plan", "bad candidate")
    refs = [p["ref"] for p in job.payload["panels"]]
    order = c.get("order")
    if (
        not isinstance(c.get("id"), str)
        or not isinstance(order, list)
        or sorted(order) != sorted(refs)
    ):
        raise QuickLayoutError("invalid_plan", "bad order")
    page = c.get("page")
    if not isinstance(page, dict):
        raise QuickLayoutError("invalid_plan", "bad page")
    top = quicklayout.MAX_PAGE_MM
    return {
        "id": c["id"],
        "name_code": c["name_code"],
        "recommended": c.get("recommended") is True,
        "renumber": c.get("renumber") is True,
        "page": {"w": _number(page.get("w"), 1, top), "h": _number(page.get("h"), 1, top)},
        "columns": int(_number(c.get("columns"), 1, 40)),
        "rows": int(_number(c.get("rows"), 1, 80)),
        "blank": _number(c.get("blank"), 0, 1),
        "order": list(order),
        "ops": c.get("ops"),
        "layout": c.get("layout") if isinstance(c.get("layout"), dict) else None,
    }


def _public(c: dict) -> dict:
    return {k: v for k, v in c.items() if k not in ("ops", "order", "layout")}


# ---------------------------------------------------------------------------
# 第二步：一个候选
# ---------------------------------------------------------------------------
def _moves_with_block(e: dict, pos) -> bool:
    return (
        e.get("role") in ("axes", "axes3d")
        and not e.get("inset_of")
        and e.get("resizable") is not False
        and isinstance(pos, (list, tuple))
        and len(pos) == 4
    )


def _block_positions(manifest: dict, x: float, y: float, w: float, h: float) -> dict:
    """整块的图不拆内部：各轴随整张图一起缩进组件给的那一格（画板里还要留序号与文字的地方）。"""
    out = {}
    for e in manifest.get("elements") or []:
        pos = quicklayoutfig._editable(e, "position")  # noqa: SLF001
        if not _moves_with_block(e, pos):
            continue
        px, py, pw, ph = (float(v) for v in pos)
        out[e["gid"]] = [
            round(x + px * w, 4),
            round(1.0 - y - h + py * h, 4),
            round(pw * w, 4),
            round(ph * h, 4),
        ]
    return out


def _overflow(manifest: dict, content: list) -> list[float]:
    """整块的图有文字伸出组件给的内容矩形（或画板边）时，四边各差多少 mm（l, t, r, b）。"""
    w, h = manifest["size_mm"]
    ink = quicklayout._ink(manifest)  # noqa: SLF001
    # 整图墨迹框会漏字（matplotlib 3.10 的三维轴名就不在里面），文字逐个并进来
    text = [
        [r[0] / w, r[1] / h, r[2] / w, r[3] / h]
        for e in manifest.get("elements") or []
        if e.get("role") in TEXT_ROLES
        if (r := _rect(e, [w, h])) is not None
    ]
    x0, y0, x1, y1 = _union([ink, *text])
    x, y, cw, ch = content
    pad = quicklayout.FRAME_PAD_MM
    return [
        round(max(0.0, bound - ink), 2)
        for bound, ink in (
            (max(pad, x * w), x0 * w),
            (max(pad, y * h), y0 * h),
            (max(pad, (1 - x - cw) * w), (1 - x1) * w),
            (max(pad, (1 - y - ch) * h), (1 - y1) * h),
        )
    ]


def _fit_block(p: Panel, content: list) -> None:
    """整块的图缩小后文字不缩：伸出去的那几边，把各轴一起往里收同样多。图幅不动。"""
    for _ in range(MAX_REASK):
        over = _overflow(p.manifest, content)
        if all(v <= MARGIN_TOL_MM for v in over):
            return
        w, h = p.manifest["size_mm"]
        x, y, cw, ch = content
        left, top, right, bottom = over
        # 相对内容矩形收：矩形内各轴按比例挪进缩小后的那一块
        inner_w, inner_h = 1 - (left + right) / (cw * w), 1 - (top + bottom) / (ch * h)
        if inner_w < 0.3 or inner_h < 0.3:
            return  # 收到这一步图已经没法看，留给核验拒掉
        patches = p.patches
        for e in p.manifest.get("elements") or []:
            pos = quicklayoutfig._editable(e, "position")  # noqa: SLF001
            if not _moves_with_block(e, pos):
                continue
            px, py, pw, ph = (float(v) for v in pos)
            left0, top0 = x + left / w, y + top / h
            new = [
                left0 + (px - x) * inner_w,
                1.0 - (top0 + (1.0 - py - ph - y) * inner_h) - ph * inner_h,
                pw * inner_w,
                ph * inner_h,
            ]
            patches = quicklayout._upsert(  # noqa: SLF001
                patches, e["gid"], "position", [round(v, 4) for v in new]
            )
        if patches == p.patches:
            return
        p.patches = patches
        quicklayout._render(p, patches)  # noqa: SLF001


def _apply(candidate: dict, job: Job, payload: dict, panels: dict[str, Panel]) -> tuple[list, dict]:
    """校验并落成各图覆盖与摆放。任何一条不合规整份作废。返回 `(序号位置, {ref: 加了 auto 的 gid}, {ref: 整块内容框}, {ref: 成组主区的目标框})`。"""
    ops = candidate.get("ops")
    if not isinstance(ops, list):
        raise QuickLayoutError("invalid_plan", "ops not a list")
    plots: dict[str, dict[str, tuple[str, dict | None]]] = {}
    for pre, sent in zip(job.prepared, payload["panels"], strict=True):
        table = {}
        for plot, entry in zip(pre.plots, sent["plots"], strict=True):
            table[entry["ref"]] = (plot.gid, entry)
            for (gid, _spec), a in zip(plot.attached, entry.get("attached") or [], strict=True):
                table[a["ref"]] = (gid, None)
        shared = sent.get("shared_bars") or []
        for (gid, _spec), b in zip(pre.plots[0].bars, shared, strict=True):
            table[b["ref"]] = (gid, None)
        plots[sent["ref"]] = table
    bitmaps = {
        sent["ref"] for pre, sent in zip(job.prepared, payload["panels"], strict=True) if pre.raster
    }
    staged = {
        ref: {"box": None, "size": None, "pos": {}, "auto": [], "content": None} for ref in panels
    }
    groups = {
        sent["ref"]: ([pre.plots[0].gid], pre.members)
        for pre, sent in zip(job.prepared, payload["panels"], strict=True)
        if pre.members and not pre.raster
    }
    labels = []
    top = quicklayout.MAX_PAGE_MM
    for op in ops:
        if not isinstance(op, dict) or op.get("op") not in OPS or op.get("ref") not in panels:
            raise QuickLayoutError("invalid_plan", "unknown op")
        ref, kind = op["ref"], op["op"]
        if kind == "panel.place":
            staged[ref]["box"] = [
                _number(op.get("x"), -0.01, top),
                _number(op.get("y"), -0.01, top),
                _number(op.get("w"), 1, top),
                _number(op.get("h"), 1, top),
            ]
        elif kind == "figure.size":
            staged[ref]["size"] = [
                round(_number(op.get("w"), 5, 1000), 3),
                round(_number(op.get("h"), 5, 1000), 3),
            ]
        elif kind == "label.place":
            labels.append(
                {
                    "ref": ref,
                    "x": round(_number(op.get("x"), 0, top), 3),
                    "y": round(_number(op.get("y"), 0, top), 3),
                }
            )
        else:
            found = plots[ref].get(op.get("element_ref"))
            if found is None:
                raise QuickLayoutError("invalid_plan", "unknown element")
            gid, entry = found
            together = groups.get(ref)
            if kind == "axes.aspect":
                if (
                    op.get("value") != "auto"
                    or entry is None
                    or entry["block"]
                    or entry["aspect"] is None
                ):
                    raise QuickLayoutError("invalid_plan", "bad aspect")
                staged[ref]["auto"].append(gid)
                continue
            x, y = _number(op.get("x"), -0.5, 1.5), _number(op.get("y"), -0.5, 1.5)
            w, h = _number(op.get("w"), 1e-4, 1.5), _number(op.get("h"), 1e-4, 1.5)
            if gid and together and together[0][0] == gid:
                members, size = together[1], [float(v) for v in panels[ref].manifest["size_mm"]]
                staged[ref]["region"] = (members, [x, y, w, h])
                staged[ref]["pos"] = _group_positions(
                    panels[ref].manifest, members, size, [x, y, w, h]
                )
            elif gid:
                staged[ref]["pos"][gid] = [
                    round(x, 4),
                    round(1.0 - y - h, 4),
                    round(w, 4),
                    round(h, 4),
                ]
            else:  # 整块：给的是整张图内容在画板里的矩形，各轴一起缩进去
                staged[ref]["content"] = [x, y, w, h]
                staged[ref]["pos"] = _block_positions(panels[ref].manifest, x, y, w, h)
    for pre, sent in zip(job.prepared, payload["panels"], strict=True):
        if any(gid not in staged[sent["ref"]]["pos"] for gid, _spec in pre.plots[0].bars):
            raise QuickLayoutError("invalid_plan", "shared bar not placed")
    added = {}
    for ref, s in staged.items():
        p = panels[ref]
        if ref in bitmaps:
            if s["box"] is None or s["auto"]:
                raise QuickLayoutError("invalid_plan", "panel not placed")
            x, y, w, h = s["box"]
            if s["content"]:  # 画板里留给序号与边距的地方，位图本身放不下：对象框 = 内容矩形
                cx, cy, cw, ch = s["content"]
                x, y, w, h = x + cx * w, y + cy * h, cw * w, ch * h
                s["box"], s["content"] = [round(v, 4) for v in (x, y, w, h)], None
            if abs(w / h * p.box[3] / p.box[2] - 1) > 0.005:
                raise QuickLayoutError("invalid_plan", "bitmap aspect changed")
            p.box, p.size_mm, p.manifest = s["box"], [w, h], _raster_manifest(w, h)
            added[ref] = list(next(pre.aspects for pre in job.prepared if pre.key == p.key))
            continue
        if s["box"] is None or s["size"] is None:
            raise QuickLayoutError("invalid_plan", "panel not placed")
        p.box = s["box"]
        quicklayout._carry_texts(p, s["size"], s["pos"])  # noqa: SLF001
        p.patches = quicklayout._upsert(p.patches, "figure", "size_mm", s["size"])  # noqa: SLF001
        for gid in s["auto"]:
            p.patches = quicklayout._upsert(p.patches, gid, "aspect", "auto")  # noqa: SLF001
        for gid, pos in s["pos"].items():
            p.patches = quicklayout._upsert(p.patches, gid, "position", pos)  # noqa: SLF001
        added[ref] = s["auto"]
    contents = {ref: s["content"] for ref, s in staged.items() if s["content"]}
    regions = {ref: s["region"][1] for ref, s in staged.items() if s.get("region")}
    return labels, added, contents, regions


def _moved(rect: list[float], old: list[float], new: list[float]) -> list[float]:
    """`old` 矩形挪到 `new` 时，`rect` 跟着到哪（都是 x, y, w, h，左上原点的图幅比例）。"""
    sx, sy = new[2] / old[2], new[3] / old[3]
    return [
        new[0] + (rect[0] - old[0]) * sx,
        new[1] + (rect[1] - old[1]) * sy,
        rect[2] * sx,
        rect[3] * sy,
    ]


def _group_positions(
    manifest: dict, members: list[str], size, target: list[float]
) -> dict[str, list[float]]:
    """组里各轴按「现在的主绘图区 → 目标矩形」的同一仿射写 `position`。`target` 左上原点的图幅比例。"""
    by_gid = {e["gid"]: e for e in manifest.get("elements") or [] if e.get("gid")}
    region = _region(manifest, by_gid, members, size)
    if region is None:
        raise QuickLayoutError("render_failed", "region lost")
    w, h = size
    old = [region[0] / w, region[1] / h, (region[2] - region[0]) / w, (region[3] - region[1]) / h]
    out = {}
    for gid in members:
        e = by_gid.get(gid) or {}
        pos = quicklayoutfig._editable(e, "position")  # noqa: SLF001
        if e.get("resizable") is False or not isinstance(pos, (list, tuple)) or len(pos) != 4:
            continue
        x, y, pw, ph = (float(v) for v in pos)
        nx, ny, nw, nh = _moved([x, 1.0 - y - ph, pw, ph], old, target)
        out[gid] = [round(nx, 4), round(1.0 - ny - nh, 4), round(nw, 4), round(nh, 4)]
    return out


def _fit_content(p: Panel, members: list[str], target: list[float]) -> None:
    """三维图缩放后刻度字不缩，画出的内容跟目标框有出入：按实测再对几次。"""
    for _ in range(MAX_REASK):
        w, h = (float(v) for v in p.manifest["size_mm"])
        by_gid = {e["gid"]: e for e in p.manifest.get("elements") or [] if e.get("gid")}
        box = _region(p.manifest, by_gid, members, [w, h])
        want = [target[0] * w, target[1] * h, (target[0] + target[2]) * w]
        want.append((target[1] + target[3]) * h)
        if box is None or max(abs(a - b) for a, b in zip(box, want, strict=True)) <= 0.25:
            return
        patches = p.patches
        for gid, pos in _group_positions(p.manifest, members, [w, h], target).items():
            patches = quicklayout._upsert(patches, gid, "position", pos)  # noqa: SLF001
        if patches == p.patches:
            return
        p.patches = patches
        quicklayout._render(p, patches)  # noqa: SLF001


def _avoided(p: Panel) -> list[list[float]]:
    """这张图里序号不许压的框（页面上）。三维轴的外框大半是空白，按画出内容的外框算。"""
    out = _parts(p, LABEL_AVOIDS - {"axes3d"})
    for e in (p.manifest or {}).get("elements") or []:
        if e.get("role") != "axes3d":
            continue
        if (r := _content(p.manifest, e["gid"], p.size_mm)) is not None:
            out.append([p.box[0] + r[0], p.box[1] + r[1], p.box[0] + r[2], p.box[1] + r[3]])
    return out


def _tick_clash(manifest: dict, size, apart: float) -> tuple[str, str, bool] | None:
    """同一张图里两根不同的轴，刻度数字挤在一起（断轴两半的端点刻度常见）。回 `(先一根轴, 后一根轴, 是否横轴)`：
    先 = 左 / 上。叠在一起的轴（孪生、插图与宿主）不算。"""
    by_gid = {e["gid"]: e for e in manifest.get("elements") or [] if e.get("gid")}
    marks = []
    for gid, e in by_gid.items():
        if e.get("role") != "ticklabel" or (r := _rect(e, size)) is None:
            continue
        head, _, rest = gid.partition(".")
        axes = by_gid.get(head) or {}
        if axes.get("role") == "axes" and (box := _rect(axes, size)) is not None:
            marks.append((head, rest.startswith("x"), r, box))
    for i, (a, ax, ra, pa) in enumerate(marks):
        for b, bx, rb, pb in marks[i + 1 :]:
            if a == b or ax != bx or _meets(pa, pb):
                continue
            gap = max(ra[0] - rb[2], rb[0] - ra[2], ra[1] - rb[3], rb[1] - ra[3])
            if gap < apart:
                k = 0 if ax else 1
                first = ra[k] + ra[k + 2] <= rb[k] + rb[k + 2]
                return (a, b, ax) if first else (b, a, ax)
    return None


def _thin_ticks(p: Panel) -> None:
    """挤在一起的端点刻度去掉一个（先去左 / 上那根轴靠缝的那个，还挤就去另一根的）。
    只改主刻度落在哪几个值上，一次覆盖，可随整次排版撤销。"""
    for attempt in range(4):
        found = _tick_clash(p.manifest or {}, p.size_mm, LABEL_CLEAR_MM)
        if found is None:
            return
        first, second, horizontal = found
        axis = "x" if horizontal else "y"
        by_gid = {e["gid"]: e for e in p.manifest.get("elements") or [] if e.get("gid")}
        owner = first if attempt % 2 == 0 else second
        ticks = by_gid.get(f"{owner}.{axis}ticks")
        values = quicklayoutfig._editable(ticks or {}, "major_values")  # noqa: SLF001
        limits = quicklayoutfig._editable(by_gid.get(owner) or {}, f"{axis}lim")  # noqa: SLF001
        if not isinstance(values, list) or not isinstance(limits, (list, tuple)):
            return
        lo, hi = sorted(float(v) for v in limits)
        slack = (hi - lo) * 1e-6
        shown = sorted(v for v in values if lo - slack <= v <= hi + slack)
        if len(shown) < 2:  # 只剩一个刻度就没法读了，留给验收
            continue
        # 左边那根去右端、右边那根去左端；上面那根去下端、下面那根去上端（屏幕向下是值变小）
        low_end = (owner == second) if horizontal else (owner == first)
        if float(limits[0]) > float(limits[1]):
            low_end = not low_end
        rest = shown[1:] if low_end else shown[:-1]
        if len(shown) == 2:  # 只有两个时靠缝的那个换成两者的中点，仍能读出尺度
            middle = (shown[0] + shown[1]) / 2
            if not any(v % 1 for v in shown):  # 整数刻度的中点也取整数
                middle = float(math.floor(middle))
            rest = sorted({*rest, round(middle, 6)})
        shown = rest
        gid = f"{owner}.{axis}ticks"
        patches = quicklayout._upsert(p.patches, gid, "major_mode", "fixed")  # noqa: SLF001
        p.patches = quicklayout._upsert(patches, gid, "major_values", shown)  # noqa: SLF001
        quicklayout._render(p, p.patches)  # noqa: SLF001


def _short(payload: dict, panels: dict[str, Panel], job: Job) -> dict | None:
    """按这一版的实测边距改大请求里的边距；都放得下回 `None`。"""
    out, worse = deepcopy(payload), False
    for pre, sent in zip(job.prepared, out["panels"], strict=True):
        got = {
            f.gid: f
            for f in measure(
                panels[sent["ref"]].manifest or {},
                label_pt=job.options["label_pt"],
                members=pre.members,
                split=len(pre.plots) > 1,
            )
        }
        if pre.plots[0].gid:  # 非整块：按量法收进去的东西（上下图例的横向部分）仍可能伸出画板
            over = _overflow(panels[sent["ref"]].manifest, [0.0, 0.0, 1.0, 1.0])
            if any(v > MARGIN_TOL_MM for v in over):
                for entry in sent["plots"]:
                    entry["margins"] = [
                        round(m + v, 2) for m, v in zip(entry["margins"], over, strict=True)
                    ]
                worse = True
        fresh = got.get(pre.plots[0].gid)
        for bar, (_gid, now_bar) in zip(
            sent.get("shared_bars") or [], fresh.bars if fresh else [], strict=False
        ):
            if now_bar["text_mm"] > bar["text_mm"] + MARGIN_TOL_MM:
                bar["text_mm"] = now_bar["text_mm"]
                worse = True
        for plot, entry in zip(pre.plots, sent["plots"], strict=True):
            if not plot.gid or (now := got.get(plot.gid)) is None:
                continue
            margins = now.entry["margins"]
            if any(m > w + MARGIN_TOL_MM for m, w in zip(margins, entry["margins"], strict=True)):
                entry["margins"] = [max(m, w) for m, w in zip(margins, entry["margins"])]
                worse = True
            # 尺寸变了、标题行放不下序号了：改回另占一行（只往保守方向改）
            if now.entry.get("label_blocked") and entry.pop("label_inline", False):
                entry["label_blocked"] = True
                worse = True
            if now.entry.get("legend_above") and not entry.get("legend_above"):
                entry["legend_above"] = True
                worse = True
            above = now.entry.get("above")
            if above and above["w"] > (entry.get("above") or {}).get("w", 0) + MARGIN_TOL_MM:
                entry["above"] = above
                worse = True
            outside = now.entry.get("outside")
            if outside and outside["w"] > (entry.get("outside") or {}).get("w", 0) + MARGIN_TOL_MM:
                entry["outside"] = outside
                worse = True
    return out if worse else None


# ---------------------------------------------------------------------------
# 退回原排法的门槛（只给带 `grid` 的请求）
# ---------------------------------------------------------------------------
MIN_PLOT_MM = 18.0
# 这些字和字不许相压（图例盒里的条目字不逐个比）
_READ_ROLES = frozenset({"ticklabel", "axis_label", "title", "text", "legend"})


def _pressed(manifest: dict, size) -> set[tuple[str, str]]:
    """这张图里相压超过 `LABEL_CLEAR_MM` 的两处字。"""
    texts = [
        (e["gid"], r)
        for e in manifest.get("elements") or []
        if e.get("role") in _READ_ROLES
        if (r := _rect(e, size)) is not None
    ]
    out = set()
    for i, (a, u) in enumerate(texts):
        for b, v in texts[i + 1 :]:
            if max(u[0] - v[2], v[0] - u[2], u[1] - v[3], v[1] - u[3]) < -LABEL_CLEAR_MM:
                out.add((a, b))
    return out


def remember_first(render, key: str, into: dict):
    """包一层渲染函数，记下每张图第一次画出来的清单（= 排版前的样子）。"""

    def wrapped(patches):
        got = render(patches)
        into.setdefault(key, got.get("manifest") or {})
        return got

    return wrapped


def unreadable(panels: list[Panel], originals: dict[str, dict]) -> list[str]:
    """排出来的版面看不了的图（字相压、字被裁、绘图区太矮）。回这些图的 key；空 = 可以给用户。
    原图里本来就相压的那一对不算。"""
    bad, boxes = [], []
    for p in panels:
        manifest = p.manifest or {}
        if not manifest.get("elements"):
            continue
        w, h = (float(v) for v in manifest["size_mm"])
        before = originals.get(p.key) or {}
        had = _pressed(before, before["size_mm"]) if before.get("elements") else set()
        texts = [
            r
            for e in manifest["elements"]
            if e.get("role") in _READ_ROLES
            if (r := _rect(e, [w, h])) is not None
        ]
        cut = any(
            min(r[0], r[1], w - r[2], h - r[3]) < -LABEL_CLEAR_MM for r in texts
        )  # 伸出画板 = 被裁
        short = any(
            e.get("role") == "axes"
            and not e.get("is_colorbar")
            and not e.get("inset_of")
            and (r := _rect(e, [w, h])) is not None
            # 细长条是色条一类，不按绘图区算
            and r[3] - r[1] < MIN_PLOT_MM
            and r[2] - r[0] < 8 * (r[3] - r[1])
            for e in manifest["elements"]
        )
        if cut or short or _pressed(manifest, [w, h]) - had:
            bad.append(p.key)
        boxes.append(
            (
                p.key,
                [
                    [p.box[0] + r[0], p.box[1] + r[1], p.box[0] + r[2], p.box[1] + r[3]]
                    for r in texts
                ],
            )
        )
    for i, (a, mine) in enumerate(boxes):
        for b, other in boxes[i + 1 :]:
            if any(_meets(u, v) for u in mine for v in other):
                bad += [a, b]
    return list(dict.fromkeys(bad))


def _parts(p: Panel, roles: frozenset) -> list[list[float]]:
    """这张图里这几类图元在页面上的框。"""
    out = []
    for e in (p.manifest or {}).get("elements") or []:
        if e.get("role") in roles and (r := _rect(e, p.size_mm)) is not None:
            out.append([p.box[0] + r[0], p.box[1] + r[1], p.box[0] + r[2], p.box[1] + r[3]])
    return out


def verify(
    panels: list[Panel],
    had: dict[str, dict],
    labels: list[dict],
    label_pt: float,
    page: dict,
    bitmaps: set[str] | frozenset = frozenset(),
    gap_mm: float = 3.0,
) -> list[dict]:
    """格子版的验收：重叠、越界、序号（画布上一眼看得出的那几样）。返回没过的条目。"""
    bad: list[dict] = []
    inks = []
    for p in panels:
        if abs(p.box[2] - p.size_mm[0]) > 0.05 or abs(p.box[3] - p.size_mm[1]) > 0.05:
            bad.append({"metric": "scale", "ref": p.key})
        ink = quicklayout._ink(p.manifest or {})  # noqa: SLF001
        w, h = p.size_mm
        edge = min(ink[0] * w, ink[1] * h, (1 - ink[2]) * w, (1 - ink[3]) * h)
        if p.key not in bitmaps and edge < quicklayout.EDGE_MIN_MM - quicklayout.EDGE_TOL_MM:
            bad.append({"metric": "edge", "ref": p.key, "mm": round(edge, 3)})
        inks.append((p, quicklayout._page_rect(p, ink)))  # noqa: SLF001
        if p.key in bitmaps:
            continue
        if quicklayout._new_overlaps(p, had[p.key]):  # noqa: SLF001
            bad.append({"metric": "clash", "ref": p.key})
        for it in quicklayout.legend_issues(p.manifest):
            bad.append({"metric": "legend_overlap", "ref": p.key, "kind": it["kind"]})
    lw, lh = layoutframe.label_size(label_pt)
    marks = [[x["x"], x["y"], x["x"] + lw, x["y"] + lh] for x in labels]
    rects = [r for _p, r in inks] + marks
    tol = quicklayout.EDGE_TOL_MM
    if rects and (
        min(r[0] for r in rects) < -tol
        or min(r[1] for r in rects) < -tol
        or max(r[2] for r in rects) > page["w"] + tol
        or max(r[3] for r in rects) > page["h"] + tol
    ):
        bad.append({"metric": "page_edge"})

    def cross(a, b) -> bool:
        return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]

    for i, (pa, a) in enumerate(inks):
        for pb, b in inks[i + 1 :]:
            if cross(a, b):
                bad.append({"metric": "overlap", "refs": [pa.key, pb.key]})
    for p, _a in inks:
        if p.key not in bitmaps and _tick_clash(p.manifest or {}, p.size_mm, -LABEL_CLEAR_MM):
            bad.append({"metric": "tick_clash", "ref": p.key})
    # 序号对自己那张图逐个图元比（和标题同一行时一定落在整图墨迹框里），对别的图按整框
    for x, mark in zip(labels, marks, strict=True):
        for p, a in inks:
            own = x["key"] == p.key and p.key not in bitmaps
            if any(cross(mark, r) for r in (_avoided(p) if own else [a])):
                bad.append({"metric": "label_overlap", "refs": [x["key"], p.key]})
    # 相邻两张图的字与字之间至少留 `TEXT_APART_MM`
    apart = min(TEXT_APART_MM, gap_mm) - tol
    texts = [(p, [a] if p.key in bitmaps else _parts(p, TEXT_ROLES)) for p, a in inks]
    for i, (pa, a) in enumerate(texts):
        for pb, b in texts[i + 1 :]:
            if any(
                max(u[0] - v[2], v[0] - u[2], u[1] - v[3], v[1] - u[3]) < apart
                for u in a
                for v in b
            ):
                bad.append({"metric": "crowding", "refs": [pa.key, pb.key]})
    return bad


def _same_size(p: Panel, before: dict) -> bool:
    return all(
        abs(a - b) <= quicklayout.SAME_MM for a, b in zip(p.size_mm, before["size_mm"], strict=True)
    )


def preview(
    job: Job,
    candidate_id: str,
    renders: dict[str, Callable],
    *,
    solver: Callable[[dict], dict] | None = None,
    bind: Callable[[], AbstractContextManager] | None = None,
) -> dict:
    """把一个候选真渲染出来并核验。`renders` = `{面板 key: 渲染闭包}`。返回与 `/plan` 成功回包同形的结果。
    各图并行画（`bind` 见 `quicklayout._each`）。"""
    if not quicklayout.licensed():
        raise QuickLayoutError("not_licensed")
    with job.lock:
        job.check_cancelled()
        chosen = next((c for c in job.candidates if c["id"] == candidate_id), None)
        if chosen is None:
            raise QuickLayoutError("expired", "no such candidate")
        payload, candidate = job.payload, chosen
        blocks = {
            pre.key: sent["ref"]
            for pre, sent in zip(job.prepared, job.payload["panels"], strict=True)
            if not pre.plots[0].gid and not pre.raster
        }
        crowded: dict[str, int] = {}
        while True:
            panels, labels, added, contents, payload, candidate = _draw(
                job, payload, candidate, renders, solver, bind
            )
            try:
                if _stray_gap(candidate, payload):
                    raise QuickLayoutError("not_converged", "gap")
                out = _finish(job, candidate, payload, panels, labels, added)
                out["candidate"]["id"] = chosen["id"]
                out["candidate"]["recommended"] = chosen["recommended"]
                _once(job, chosen["id"], candidate, out["result"]["panels"])
                return out
            except QuickLayoutError as exc:
                # 整块图缩小后撞字：只让它多占地方（跨两列，再不行按原大小独占一行），不拖垮整批
                more = [k for k in exc.refs if k in blocks and crowded.get(blocks[k], 0) < 2]
                if not more:
                    raise
                for key in more:
                    crowded[blocks[key]] = crowded.get(blocks[key], 0) + 1
                payload = deepcopy(payload)
                payload["options"].pop("keep", None)  # 撞字重问可以换列
                payload["options"]["columns"] = chosen["columns"]
                for sent in payload["panels"]:
                    if sent["ref"] in crowded:
                        sent["plots"][0]["crowded"] = crowded[sent["ref"]]
                got = _ask(solver, payload)
                if not got["candidates"]:
                    raise exc
                candidate = _summary(got["candidates"][0], job)


def _once(job: Job, candidate_id: str, candidate: dict, placed: list[dict]) -> None:
    """同一排法只给一次：行列分配相同、且每张图的位置大小都差不到 `SAME_LAYOUT` 才算同一个。"""
    layout = candidate["layout"] or {"id": candidate_id}
    key = json.dumps([layout.get(k) for k in ("id", "order", "columns", "side", "rows")])
    boxes = {p["key"]: p["box"] for p in placed}
    for other, (seen, then) in job.shown.items():
        if other != candidate_id and seen == key and _near(boxes, then):
            raise QuickLayoutError("not_converged", "duplicate")
    job.shown[candidate_id] = (key, boxes)


def _near(a: dict, b: dict) -> bool:
    return all(
        abs(x - y) <= SAME_LAYOUT * max(box[2 + i % 2], 1.0)
        for name, box in a.items()
        for i, (x, y) in enumerate(zip(box, b[name], strict=True))
    )


def _stray_gap(candidate: dict, payload: dict) -> bool:
    """最后一道保险：全是单图时空格只许在最后一行行尾。组图、宽图例、撞字放大的情形不查。"""
    layout = candidate["layout"]
    if layout is None or layout.get("side"):
        return False
    for sent in payload["panels"]:
        plots = sent["plots"]
        if len(plots) != 1 or any(plots[0].get(k) for k in ("tiles", "outside", "crowded")):
            return False
    rows, columns = layout.get("rows") or [], layout.get("columns")
    for i, row in enumerate(rows):
        filled = sorted((c, k) for _ref, _plot, c, k in row)
        end = 0
        for c, k in filled:
            if c != end:
                return True
            end += k
        if i < len(rows) - 1 and end != columns:
            return True
    return False


def _draw(job, payload, candidate, renders, solver, bind=None):
    """把一版几何落到各图并真渲染；实测边距比报出去的大就重问（至多 `MAX_REASK` 次）。"""
    # 重问只加大边距，格子只会更紧：上一轮挪到轴外的图例，这一轮先试轴外，省掉轴内八次真渲染
    outside: dict[str, set[str]] = {}
    for attempt in range(MAX_REASK + 1):
        panels = {}
        for pre, sent in zip(job.prepared, job.payload["panels"], strict=True):
            render = _no_render if pre.raster else renders[pre.key]
            p = Panel(pre.key, pre.rel_id, list(pre.base), list(pre.box), render)
            if not pre.raster:
                _cached_render(job, p)
            p.patches, p.manifest, p.svg_path = list(pre.start), pre.manifest, pre.svg
            p.size_mm = [float(v) for v in pre.manifest["size_mm"]]
            p.specfix_ok = pre.specfix_ok
            panels[sent["ref"]] = p
        labels, added, contents, regions = _apply(candidate, job, payload, panels)
        pres = {sent["ref"]: pre for pre, sent in zip(job.prepared, payload["panels"], strict=True)}
        refs = {id(p): ref for ref, p in panels.items()}

        def draw(p: Panel) -> None:
            ref = refs[id(p)]
            pre = pres[ref]
            quicklayout._render(p, p.patches)  # noqa: SLF001
            quicklayout._fix_legends(p, grow=True, outside_first=outside.get(ref, set()))  # noqa: SLF001
            outside[ref] = {
                e["gid"]
                for e in (p.manifest or {}).get("elements") or []
                if e.get("role") == "legend" and quicklayout._anchored(p.patches, e["gid"])  # noqa: SLF001
            }
            if pre.plots[0].gid:
                if pre.plots[0].bars:
                    _shared_labels(p, pre.original, [f.gid for f in pre.plots])
                if pre.members and ref in regions:
                    _fit_content(p, pre.members, regions[ref])
                _legends_above(p, job.options["label_pt"])  # 绘图区定了宽，列数按它重排
            else:
                _integer_ticks(p, pre.original)
                _spread_ticks(p)
                _thin_ticks(p)  # 换上的刻度字可能更宽，要赶在收边之前
                _fit_block(p, contents.get(ref) or [0.0, 0.0, 1.0, 1.0])
            _integer_ticks(p, pre.original)
            _spread_ticks(p)
            _thin_ticks(p)

        # 每张图只动自己的 Panel 与自己的热态，按图并行；图例试位一张图就要十几次真渲染
        quicklayout._each(  # noqa: SLF001
            [panels[ref] for ref, pre in pres.items() if not pre.raster], draw, bind
        )
        if attempt == MAX_REASK or (more := _short(payload, panels, job)) is None:
            break  # 次数用尽时放不放得下由验收说了算（零点几毫米的漂移不算放不下）
        keep = candidate["layout"]  # 只改边距，行列分配不许变；没有这个字段的组件按同名同行列认
        more["options"].pop("keep", None)
        if keep is not None:
            more["options"]["keep"] = keep
        found = [
            c
            for c in _ask(solver, more)["candidates"]
            if (c.get("columns"), c.get("rows")) == (candidate["columns"], candidate["rows"])
            and (keep is not None or c.get("name_code") == candidate["name_code"])
        ]
        if not found:
            raise QuickLayoutError("not_converged", "margins")
        payload, candidate = more, _summary(found[0], job)
    return panels, labels, added, contents, payload, candidate


def _finish(job, candidate, payload, panels, labels, added) -> dict:
    opts = job.options
    label_pt = opts["label_pt"]  # 量、摆、验一个字号：与列候选时同一个
    keys = {sent["ref"]: pre.key for pre, sent in zip(job.prepared, payload["panels"], strict=True)}
    had = {pre.key: pre.had for pre in job.prepared}
    ordered = [panels[ref] for ref in candidate["order"]]
    bitmaps = {pre.key for pre in job.prepared if pre.raster}
    for p in (p for p in ordered if p.key not in bitmaps):
        quicklayout._lift_bar_labels(p, had[p.key])  # noqa: SLF001
    rank = {keys[ref]: i for i, ref in enumerate(candidate["order"])}
    labels = sorted(
        ({"key": keys[x["ref"]], "x": x["x"], "y": x["y"]} for x in labels),
        key=lambda x: rank[x["key"]],
    )
    numbers = quicklayout._number_page(  # noqa: SLF001
        ordered, labels, {"cells": rank}, job.used, job.titles
    )
    for p in (p for p in ordered if p.key not in bitmaps):
        quicklayout._clear_letters(p, had[p.key])  # noqa: SLF001
    canvas, page = opts["canvas"], opts["page"]
    page_out = (
        {"w": round(float(page["w"]), 3), "h": round(float(page["h"]), 3)}
        if canvas == "keep"
        else {"w": candidate["page"]["w"], "h": candidate["page"]["h"]}
    )
    # 固定不动的东西不许被盖住：整版一起往下让
    down = quicklayout._clear_of(  # noqa: SLF001
        [p.box for p in ordered], [f["box"] for f in job.fixed], float(opts["gap_mm"])
    )
    if down and canvas == "keep":
        raise QuickLayoutError("figure_obstacle", "fixed boxes")
    if down:
        for p in ordered:
            p.box = [p.box[0], round(p.box[1] + down, 4), *p.box[2:]]
        labels = [{**x, "y": round(x["y"] + down, 3)} for x in labels]
    if canvas != "keep" and job.fixed:
        low = max(f["box"][1] + f["box"][3] for f in job.fixed)
        page_out["h"] = round(max(page_out["h"] + down, low + PAD_MM), 3)
    elif down:
        page_out["h"] = round(page_out["h"] + down, 3)
    bad = verify(ordered, had, labels, label_pt, page_out, bitmaps, float(opts["gap_mm"]))
    if bad:
        refs = tuple(
            dict.fromkeys(k for b in bad for k in [b.get("ref"), *(b.get("refs") or [])] if k)
        )
        if any(b["metric"] == "legend_overlap" for b in bad):
            raise QuickLayoutError("not_converged", "legend_overlap", refs, why="legend_overlap")
        if canvas == "keep":
            raise QuickLayoutError(
                "page_too_small", ",".join(sorted({b["metric"] for b in bad})), refs
            )
        raise QuickLayoutError("not_converged", ",".join(sorted({b["metric"] for b in bad})), refs)
    originals = {pre.key: pre.original for pre in job.prepared}
    notes = [{"code": "spec_not_fixed", "ref": p.key} for p in ordered if p.specfix_ok is False]
    return {
        "ok": True,
        "candidate": {**_public(candidate), "page": page_out},
        "result": {
            "ok": True,
            "page": page_out,
            **quicklayout._height_advice(page_out, opts["profile"], canvas),  # noqa: SLF001
            **quicklayout._small_plot_advice(ordered),  # noqa: SLF001
            "panels": [
                {
                    "key": p.key,
                    "patches": p.patches,
                    "box": [round(v, 3) for v in p.box],
                    "layout_aspects": added[ref],
                    **({"index": numbers[p.key]} if p.key in numbers else {}),
                }
                for ref, p in ((r, panels[r]) for r in candidate["order"])
            ],
            "labels": [{**x, **({"index": numbers[x["key"]]} if numbers else {})} for x in labels],
            "notes": notes,
            "grid": None,
            "spec_changes": sorted(job.spec_changes),
            "unchanged": all(
                _same_size(p, originals[p.key])
                if p.key in bitmaps
                else quicklayout._looks_same(p, originals[p.key])  # noqa: SLF001
                for p in ordered
            ),
        },
    }
