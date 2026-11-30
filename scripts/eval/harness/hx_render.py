"""评测用渲染器：画布对象（文档里的 camelCase 形态）→ PNG / 灰度数组。

**不是产品的渲染**（产品的「渲染截图工具」`tavotto_layout_render` 是 ADR 0223 第 2 期的事）：评测第 1 期只要一个确定的、能在评测机上复现的光栅化，
用来 ① 给参考图出 PNG；② 把标准答案 / 模型产出画成同一口径的图做轮廓 IoU / SSIM。只认评测会遇到的四种对象：`path`（比例坐标三次贝塞尔）、
`shape`（rect / ellipse）、`arrow`、`text`。线宽按 pt 换算，画框 = 画布毫米范围。纯 matplotlib + numpy，Agg 后端，不读任何用户配置。
"""

from __future__ import annotations

import math
import os
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from matplotlib import font_manager  # noqa: E402
from matplotlib.patches import Ellipse, Polygon, Rectangle  # noqa: E402
from matplotlib.path import Path as MPath  # noqa: E402

MM = 1 / 25.4  # mm → inch
PT_PER_MM = 72 / 25.4
_FONT: font_manager.FontProperties | None = None
_S = 1.0  # pt → matplotlib pt 的缩放（随输出像素密度变，render_png 里设）


def _font() -> font_manager.FontProperties | None:
    """思源黑体（批准字体目录里的 Noto Sans SC）；找不到就退回 matplotlib 缺省（中文会成方块，评测只需要形状）。"""
    global _FONT
    if _FONT is None:
        d = os.environ.get("TAVOTTO_FONTS_DIR")
        cand = [Path(d) / "noto" / "NotoSansSC-Regular.otf"] if d else []
        for p in cand:
            if p.is_file():
                _FONT = font_manager.FontProperties(fname=str(p))
                break
        else:
            _FONT = font_manager.FontProperties()
    return _FONT


def _star(n=5, ratio=0.382):
    pts = []
    for i in range(2 * n):
        r = 0.5 if i % 2 == 0 else 0.5 * ratio
        ang = -math.pi / 2 + i * math.pi / n
        pts.append((0.5 + r * math.cos(ang), 0.5 + r * math.sin(ang)))
    return pts


def _ngon(n=6):
    return [
        (
            0.5 + 0.5 * math.cos(-math.pi / 2 + i * 2 * math.pi / n),
            0.5 + 0.5 * math.sin(-math.pi / 2 + i * 2 * math.pi / n),
        )
        for i in range(n)
    ]


#: 形状 → 单位框内的顶点（与 `rendercore/geometry` 的缺省同形：三角 / 菱形 / 六边形 / 五角星；vectorscene 不传 sides / 内径比，所以只有缺省）
_POLY = {
    "triangle": lambda: [(0.5, 0.0), (1.0, 1.0), (0.0, 1.0)],
    "diamond": lambda: [(0.5, 0.0), (1.0, 0.5), (0.5, 1.0), (0.0, 0.5)],
    "polygon": _ngon,
    "star": _star,
}


def _rot(p, c, deg):
    if not deg:
        return p
    r = math.radians(deg)
    cs, sn = math.cos(r), math.sin(r)
    dx, dy = p[0] - c[0], p[1] - c[1]
    return (c[0] + dx * cs - dy * sn, c[1] + dx * sn + dy * cs)


def _subpath_mpl(sp: dict, o: dict):
    x, y, w, h = (float(o[k]) for k in ("x", "y", "w", "h"))
    c = (x + w / 2, y + h / 2)
    deg = float(o.get("rotationDeg") or 0.0)

    def at(q):
        return _rot((x + q[0] * w, y + q[1] * h), c, deg)

    nodes = sp.get("nodes") or []
    if len(nodes) < 2:
        return None
    verts, codes = [], []
    n = len(nodes)
    verts.append(at(nodes[0]["p"]))
    codes.append(MPath.MOVETO)
    segs = n if sp.get("closed") else n - 1
    for i in range(segs):
        a, b = nodes[i], nodes[(i + 1) % n]
        verts += [at(a.get("out") or a["p"]), at(b.get("in") or b["p"]), at(b["p"])]
        codes += [MPath.CURVE4] * 3
    if sp.get("closed"):
        verts.append(verts[0])
        codes.append(MPath.CLOSEPOLY)
    return MPath(verts, codes)


def _draw(ax, o: dict) -> None:
    t = o.get("type")
    lw = float(o.get("strokePt") or 0.75) * _S
    col = o.get("color") or "#000000"
    fill = o.get("fill")
    stroke = o.get("stroke") is not False
    if t == "path":
        for sp in o.get("subpaths") or ():
            mp = _subpath_mpl(sp, o)
            if mp is None:
                continue
            from matplotlib.patches import PathPatch

            closed = sp.get("closed") is True
            ax.add_patch(
                PathPatch(
                    mp,
                    facecolor=fill if (fill and closed) else "none",
                    edgecolor=col if stroke else "none",
                    lw=lw,
                    joinstyle="round",
                    capstyle="round",
                )
            )
    elif t == "shape":
        x, y, w, h = (float(o[k]) for k in ("x", "y", "w", "h"))
        kw = dict(facecolor=fill or "none", edgecolor=col, lw=lw)
        deg = float(o.get("rotationDeg") or 0)
        kind = o.get("shape")
        if kind == "ellipse":
            ax.add_patch(Ellipse((x + w / 2, y + h / 2), w, h, angle=deg, **kw))
        elif kind in _POLY:
            c = (x + w / 2, y + h / 2)
            pts = [_rot((x + px * w, y + py * h), c, deg) for px, py in _POLY[kind]()]
            ax.add_patch(Polygon(pts, closed=True, **kw))
        elif kind in (
            "line",
            "brace",
            "arc",
        ):  # 只描边：线按对角线画，brace / arc 评测里不用，退成对角线
            p0, p1 = (
                _rot((x, y), (x + w / 2, y + h / 2), deg),
                _rot((x + w, y + h), (x + w / 2, y + h / 2), deg),
            )
            ax.plot([p0[0], p1[0]], [p0[1], p1[1]], color=col, lw=lw, solid_capstyle="round")
        else:
            ax.add_patch(Rectangle((x, y), w, h, angle=deg, **kw))
    elif t == "arrow":
        x, y, w, h = (float(o[k]) for k in ("x", "y", "w", "h"))
        s, e = o.get("start") or {"rx": 0, "ry": 0}, o.get("end") or {"rx": 1, "ry": 1}
        p0 = (x + s["rx"] * w, y + s["ry"] * h)
        p1 = (x + e["rx"] * w, y + e["ry"] * h)
        ax.plot([p0[0], p1[0]], [p0[1], p1[1]], color=col, lw=lw, solid_capstyle="round")
        d = math.hypot(p1[0] - p0[0], p1[1] - p0[1]) or 1.0
        ux, uy = (p1[0] - p0[0]) / d, (p1[1] - p0[1]) / d
        hl, hw = min(1.8, d * 0.5), 0.8

        def head(tip, sgn):
            bx, by = tip[0] - sgn * ux * hl, tip[1] - sgn * uy * hl
            ax.add_patch(
                Polygon(
                    [tip, (bx - uy * hw, by + ux * hw), (bx + uy * hw, by - ux * hw)],
                    closed=True,
                    facecolor=col,
                    edgecolor=col,
                    lw=0.3,
                )
            )

        if o.get("head") in ("end", "both"):
            head(p1, 1)
        if o.get("head") in ("start", "both"):
            head(p0, -1)
    elif t == "text":
        x, y, w, h = (float(o[k]) for k in ("x", "y", "w", "h"))
        ax.text(
            x + w / 2,
            y + h / 2,
            str(o.get("text") or ""),
            ha="center",
            va="center",
            fontsize=float(o.get("sizePt") or 7.0) * _S,
            color=col,
            fontproperties=_font(),
            fontweight="bold" if o.get("bold") else "normal",
        )


def render_png(
    objects: list[dict],
    page: dict,
    out: str | Path | None = None,
    *,
    crop: tuple[float, float, float, float] | None = None,
    long_edge_px: int = 1000,
    hide_names: tuple[str, ...] = (),
) -> np.ndarray:
    """把对象画成 RGB 数组（`out` 给了就同时写 PNG）。`crop` = 画布毫米范围 (x, y, w, h)，缺省整页；长边 `long_edge_px`。
    `hide_names`：名字以这些前缀开头的对象不画（比如把「示意图框」从参考图里去掉）。"""
    global _S
    cx, cy, cw, ch = crop or (0.0, 0.0, float(page["w"]), float(page["h"]))
    k = long_edge_px / max(cw, ch)
    _S = 25.4 * k / 100
    fig = plt.figure(figsize=(cw * k / 100, ch * k / 100), dpi=100)
    ax = fig.add_axes((0, 0, 1, 1))
    ax.set_xlim(cx, cx + cw)
    ax.set_ylim(cy + ch, cy)  # 画布 y 向下
    ax.set_aspect("equal")
    ax.axis("off")
    fig.patch.set_facecolor("white")
    for o in objects:
        if hide_names and str(o.get("name") or "").startswith(hide_names):
            continue
        _draw(ax, o)
    fig.canvas.draw()
    arr = np.asarray(fig.canvas.buffer_rgba())[..., :3].copy()
    if out is not None:
        fig.savefig(out, dpi=100, facecolor="white")
    plt.close(fig)
    return arr


def to_gray(rgb: np.ndarray) -> np.ndarray:
    return (0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]).astype(
        np.float64
    ) / 255.0
