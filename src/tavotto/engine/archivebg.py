"""存档 PDF 的「透明背景」：活 Figure 不在时，去掉存档图的页面底和图区底，不重跑脚本（#2863，用户 12-14 选 A）。

只去**能确认**是页面底 / 图区底的矩形：依据是同一份存档里配对的 SVG，但**子组顺序不是证据**——`ax.set_axis_off()`、
隐藏图区底的轴里，第一个 `patch_*` 可能是一根 `clip_on=False` 的柱子。所以：页面底要求矩形正好铺满整个页面；图区底要求
同一 `axes_*` 里有刻度标记 / 边框线的锚点，且**全部**落在这个矩形的边上（刻度、边框线必挨着真正的图区边界）。
证明不了（没有刻度也没有边框、锚点对不上、不是矩形如极坐标图区底）就**保留**，并计入「应摘」让调用方给提示。
PDF 里只摘掉**同一几何**、画在没有剪裁的图形状态下的那一次矩形填充（内容流改写在 `rendercore/pdfbgstrip`，经
`pdfbackend`；本模块纯标准库）；图里别的白色元素（白色柱、图例框、文字底……）一概保留。
任何一步对不上就如实少摘（返回摘掉几个、应摘几个），由调用方决定要不要给提示。
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET

from tavotto import pdfbackend

_SVG = "{http://www.w3.org/2000/svg}"
_TOL = 0.06  # pt：SVG / PDF 各自四舍五入的余量


def _rect_of_path(d: str) -> tuple[float, float, float, float] | None:
    """`M x y L x y L x y L x y z` 的轴对齐矩形 → (x0, y0, x1, y1)；别的形状 → None。"""
    toks = re.findall(r"[MLZz]|-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?", d or "")
    pts: list[tuple[float, float]] = []
    i = 0
    cmds = []
    while i < len(toks):
        t = toks[i]
        if t in "MLZz" and not re.match(r"-?\d", t):
            cmds.append(t.upper())
            if t.upper() in "ML":
                if i + 2 >= len(toks):
                    return None
                pts.append((float(toks[i + 1]), float(toks[i + 2])))
                i += 3
            else:
                i += 1
        else:
            return None
    return _axis_aligned_rect(pts, cmds)


def _axis_aligned_rect(pts, cmds=None):
    if cmds is not None and cmds[:1] != ["M"]:
        return None
    if len(pts) == 5 and pts[0] == pts[-1]:
        pts = pts[:4]
    if len(pts) != 4:
        return None
    xs = sorted({round(p[0], 3) for p in pts})
    ys = sorted({round(p[1], 3) for p in pts})
    if len(xs) != 2 or len(ys) != 2:
        return None
    return (xs[0], ys[0], xs[1], ys[1])


def _on_boundary(pt: tuple[float, float], rect: tuple[float, float, float, float]) -> bool:
    x, y = pt
    x0, y0, x1, y1 = rect
    inside = x0 - _TOL <= x <= x1 + _TOL and y0 - _TOL <= y <= y1 + _TOL
    on_edge = (
        abs(x - x0) <= _TOL or abs(x - x1) <= _TOL or abs(y - y0) <= _TOL or abs(y - y1) <= _TOL
    )
    return inside and on_edge


def _frame_anchors(axes: ET.Element, skip: ET.Element) -> list[tuple[float, float]]:
    """图区里「必挨着图区边界」的锚点：刻度标记的 `<use x y>`、边框线（两点直线）的端点。"""
    out: list[tuple[float, float]] = []
    for g in axes.iter(f"{_SVG}g"):
        if not (g.get("id") or "").startswith(("xtick_", "ytick_")):
            continue
        for tick in g:
            if tick.tag != f"{_SVG}g" or not (tick.get("id") or "").startswith("line2d_"):
                continue
            for use in tick.iter(f"{_SVG}use"):
                try:
                    out.append((float(use.get("x")), float(use.get("y"))))
                except (TypeError, ValueError):
                    continue
    for g in axes:
        if g is skip or g.tag != f"{_SVG}g" or not (g.get("id") or "").startswith("patch_"):
            continue
        path = next((c for c in g if c.tag == f"{_SVG}path"), None)
        toks = (
            re.findall(r"-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?", path.get("d") or "")
            if path is not None
            else []
        )
        if len(toks) == 4:
            x0, y0, x1, y1 = map(float, toks)
            if abs(x0 - x1) <= _TOL or abs(y0 - y1) <= _TOL:
                out += [(x0, y0), (x1, y1)]
    return out


def confirmed_backgrounds(
    svg: bytes | str,
) -> tuple[list[tuple[float, float, float, float]], int]:
    """配对 SVG 里确认的页面底 / 图区底矩形（PDF 坐标：原点在左下，页面底在前），以及**没能确认 / 处理**的数量。

    第二项 > 0 = 有「看起来像底」的第一个子组 `patch_*` 但证明不了（或不是矩形，如极坐标图区底）：保留、计入应摘。
    读不懂 SVG 就是 `([], 0)`。
    """
    try:
        root = ET.fromstring(svg if isinstance(svg, bytes) else svg.encode("utf-8"))
    except ET.ParseError:
        return [], 0
    vb = (root.get("viewBox") or "").split()
    try:
        vx, vy, width, height = (float(v) for v in vb[:4])
    except ValueError:
        return [], 0
    if len(vb) < 4:
        return [], 0
    page = (vx, vy, vx + width, vy + height)
    out: list[tuple[float, float, float, float]] = []
    unresolved = 0
    for fig in root.iter(f"{_SVG}g"):
        if fig.get("id") != "figure_1":
            continue
        owners = [
            fig,
            *(g for g in fig if g.tag == f"{_SVG}g" and (g.get("id") or "").startswith("axes_")),
        ]
        for owner in owners:
            first = next((c for c in owner if c.tag == f"{_SVG}g"), None)
            if first is None or not (first.get("id") or "").startswith("patch_"):
                continue
            path = next((c for c in first if c.tag == f"{_SVG}path"), None)
            rect = _rect_of_path(path.get("d")) if path is not None else None
            if rect is None:
                unresolved += 1
                continue
            if owner is fig:
                proven = all(abs(a - b) <= _TOL for a, b in zip(rect, page, strict=True))
            else:
                anchors = _frame_anchors(owner, first)
                proven = bool(anchors) and all(_on_boundary(p, rect) for p in anchors)
            if not proven:
                unresolved += 1
                continue
            x0, y0, x1, y1 = rect
            out.append((x0, height - y1, x1, height - y0))
        break
    return out, unresolved


def strip_backgrounds(pdf_bytes: bytes, svg: bytes | str) -> tuple[bytes | None, int, int]:
    """从存档 PDF 摘掉确认的页面底 / 图区底。返回 `(新 PDF 字节 | None, 摘掉几个, 应摘几个)`。

    「应摘」含没能确认 / 处理而保留下来的底（`removed < wanted` → 调用方给「透明背景不可用」提示）。
    什么都没摘成（或读不懂）→ `(None, 0, 应摘几个)`，调用方沿用原存档。
    """
    rects, unresolved = confirmed_backgrounds(svg)
    wanted = len(rects) + unresolved
    if not wanted:
        return None, 0, 0
    if not rects:
        return None, 0, wanted
    stripped, removed = pdfbackend.strip_pdf_background_rects(pdf_bytes, rects)
    if stripped is None:
        return None, 0, wanted
    return stripped, removed, wanted
