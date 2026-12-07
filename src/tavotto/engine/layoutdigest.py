"""画布摘要：把「一张画布上有哪几张图、各在哪、各是什么图」写成给模型 / Agent 读的文字事实（ADR 0235 §四）。

**纯函数**：输入是画布 dict（前端给的内存画布，或插件从磁盘读的排版）、范围、可选的出版规范与网格记忆；
本模块不调模型、不读盘、不起 worker。桌面端点、插件工具与离线评测共用它，所以评测不需要任何进程。

字段只取隐私说明（`docs/privacy.md`「Arranging several figures」）列出的几类：图在画布上的位置与大小、项目相对文件名、
画法的归纳（图型 / 轴标题与范围 / 曲线与图例名 / 有无图例与色条）、页面尺寸、期刊栏宽。**数据值、脚本、脚本路径、项目文件、
显示名、画布上的文字、刻度文字一律不进摘要**（`_clean_panel` 先把面板收窄到白名单键，之后的代码只读白名单）。

短号与 `layoutannotate._figure_panels` 同一套：画布上**不隐藏**的子图按文档顺序 P1、P2…（桌面与插件两边一致，有看护）。
"""

from __future__ import annotations

import re
import statistics

#: 面板对象进摘要之前先收窄到这些键（其余的——名字、组名、脚本、文字——一律丢）
PANEL_KEYS = (
    "id",
    "type",
    "x",
    "y",
    "w",
    "h",
    "rotation",
    "flipH",
    "flipV",
    "crop",
    "hidden",
    "fileId",
    "fileKind",
    "overrides",
    "figureSnapshot",
    "figureOrigin",
    "source",
)

MAX_FILE_CHARS = 120
#: 一份摘要里最多完整描述多少张图；其余只给外框 / 轴标题 / 序号（ADR 0235 §四）
MAX_FULL_FIGURES = 12

_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f  ]")


def _num(v: object) -> bool:
    return (
        isinstance(v, (int, float))
        and not isinstance(v, bool)
        and v == v
        and abs(v) != float("inf")
    )


def clean_text(text: object, limit: int) -> str:
    """文字去控制字符、压空白、截断（外来文本不原样进摘要）。"""
    if not isinstance(text, str):
        return ""
    return " ".join(_CONTROL.sub(" ", text).split())[:limit]


def clean_panel(obj: dict) -> dict:
    """面板对象 → 只留白名单键的副本（不改入参）。"""
    return {k: obj[k] for k in PANEL_KEYS if k in obj}


def figure_panels(canvas: dict) -> list[dict]:
    """画布上不隐藏的子图（文档顺序）：短号 P1… 的依据，与 `layoutannotate._figure_panels` 逐条同判。"""
    return [
        o
        for o in canvas.get("objects") or []
        if isinstance(o, dict) and o.get("type") == "panel" and not o.get("hidden")
    ]


def refs_of(canvas: dict) -> dict[str, str]:
    """短号 → 子图对象 id（P1…）。"""
    return {f"P{i}": str(o.get("id")) for i, o in enumerate(figure_panels(canvas), start=1)}


def _r(v: float) -> float:
    return round(float(v), 1)


def _box(p: dict) -> list[float]:
    return [_r(p.get("x", 0)), _r(p.get("y", 0)), _r(p.get("w", 0)), _r(p.get("h", 0))]


def gap_mm(boxes: list[list[float]]) -> float | None:
    """相邻两张图外框间距的中位数（mm）：每张图向右、向下各取最近的、与它在另一维上有重叠的邻居。没有邻居 = None。"""
    gaps: list[float] = []
    for i, a in enumerate(boxes):
        ax, ay, aw, ah = a
        right = down = None
        for j, b in enumerate(boxes):
            if i == j:
                continue
            bx, by, bw, bh = b
            if min(ay + ah, by + bh) - max(ay, by) > 0 and bx >= ax + aw - 0.05:
                d = bx - (ax + aw)
                right = d if right is None or d < right else right
            if min(ax + aw, bx + bw) - max(ax, bx) > 0 and by >= ay + ah - 0.05:
                d = by - (ay + ah)
                down = d if down is None or d < down else down
        gaps += [d for d in (right, down) if d is not None and d >= 0]
    return _r(statistics.median(gaps)) if gaps else None


def column_widths(standard: dict | None) -> dict:
    """出版规范块里的单栏 / 双栏宽（mm）。没有 = 空。"""
    rules = (standard or {}).get("rules") or {}
    out: dict = {}
    for key, name in (("single_column_width_mm", "single"), ("double_column_width_mm", "double")):
        v = rules.get(key)
        if _num(v) and v > 0:
            out[name] = _r(v)
    return out


def clean_grid(grid: object, ids: set[str]) -> dict | None:
    """一键排版的网格记忆（前端只在仍有效时才给）→ `{rows, cols, cells: {面板 id: [行, 列]}}`；形状不对 / 引用画布上没有的图 = None。"""
    if not isinstance(grid, dict):
        return None
    rows, cols, cells = grid.get("rows"), grid.get("cols"), grid.get("cells")
    if not (isinstance(rows, int) and isinstance(cols, int) and 0 < rows <= 20 and 0 < cols <= 20):
        return None
    if not isinstance(cells, dict) or not cells or len(cells) > 100:
        return None
    out: dict[str, list[int]] = {}
    for pid, rc in cells.items():
        if (
            not isinstance(pid, str)
            or pid not in ids
            or not isinstance(rc, (list, tuple))
            or len(rc) != 2
            or not all(isinstance(n, int) and not isinstance(n, bool) and 0 <= n < 20 for n in rc)
        ):
            return None
        out[pid] = [int(rc[0]), int(rc[1])]
    return {"rows": rows, "cols": cols, "cells": out}


def build(
    canvas: dict,
    *,
    scope: list[str],
    standard: dict | None = None,
    grid: object = None,
) -> dict:
    """画布 → 摘要（见模块说明与 ADR 0235 §四）。`scope` 是要排 / 要改的子图对象 id。

    只含几何层的事实（第 1 期）；画法的归纳（图型、轴、系列）由 `with_scene` 在量过子图之后并进来。"""
    panels = [clean_panel(o) for o in figure_panels(canvas)]
    page = canvas.get("page") or {}
    out_page: dict = {"w_mm": _r(page.get("w", 0)), "h_mm": _r(page.get("h", 0))}
    if _num(page.get("margin")) and page["margin"] > 0:
        out_page["margin_mm"] = _r(page["margin"])
    cols = column_widths(standard)
    if cols:
        out_page["column_mm"] = cols
    boxes = [_box(p) for p in panels]
    gap = gap_mm(boxes)
    if gap is not None:
        out_page["gap_mm"] = gap
    in_scope = set(scope)
    cell_of: dict[str, list[int]] = {}
    memo = clean_grid(grid, {str(p.get("id")) for p in panels})
    if memo:
        cell_of = memo["cells"]
    figures = []
    for i, (p, box) in enumerate(zip(panels, boxes, strict=True), start=1):
        pid = str(p.get("id"))
        fig: dict = {
            "ref": f"P{i}",
            "file": clean_text(p.get("fileId"), MAX_FILE_CHARS),
            "box_mm": box,
            "size_mm": [box[2], box[3]],
            "in_scope": pid in in_scope,
        }
        if p.get("rotation") in (90, 180, 270):
            fig["rotated"] = int(p["rotation"])
        if p.get("fileKind") == "raster":
            fig["raster"] = True
        if p.get("figureSnapshot") or p.get("figureOrigin"):
            fig["frozen"] = True
        if pid in cell_of:
            fig["cell"] = cell_of[pid]
        figures.append(fig)
    out: dict = {"page": out_page, "figures": figures}
    if memo:
        out["grid"] = {"rows": memo["rows"], "cols": memo["cols"]}
    return out
