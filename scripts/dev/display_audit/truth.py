"""画面事实提取器：画完之后，从 matplotlib 对象上直接读「图上实际是什么样」。

独立取证：本文件**不 import** `manifest` / `overrides`，也不读它们给的值。调用方只借引擎的
gid → artist 对应（身份），长什么样一律自己读。读不准的不猜，记进 `unjudged`。
每个属性给「出现过的全部取值」（去重后的列表）：一个取值 = 统一，多个 = 图上真的不一样。
"""

from __future__ import annotations

import numpy as np
from matplotlib import font_manager
from matplotlib.collections import Collection, PathCollection
from matplotlib.colors import to_hex, to_rgba
from matplotlib.lines import Line2D
from matplotlib.markers import MarkerStyle
from matplotlib.patches import Patch
from matplotlib.text import Text

NONE = "none"


def _hex(c) -> str:
    rgba = to_rgba(c)
    return NONE if rgba[3] == 0 else to_hex(rgba)


def _uniq(values) -> list:
    out = []
    for v in values:
        if v not in out:
            out.append(v)
    return out


def _shape(path, alt=None) -> dict | None:
    """标记轮廓：按子路径铺成折线，归一到最长边为 1 的框（中心在原点，y 向上）。

    `alt` = 半填充标记的另一半，只有轮廓，单列在 `open`。"""
    polys = [np.asarray(p, float) for p in path.to_polygons(closed_only=False)]
    polys = [p for p in polys if len(p) > 1]
    if not polys:
        return None
    rest = [] if alt is None else [np.asarray(p, float) for p in alt.to_polygons(closed_only=False)]
    pts = np.vstack(polys + rest)
    lo, hi = pts.min(0), pts.max(0)
    span = float((hi - lo).max()) or 1.0
    mid = (lo + hi) / 2
    flat = lambda ps: [np.round((p - mid) / span, 4).tolist() for p in ps]  # noqa: E731
    return {"polys": flat(polys), **({"open": flat(rest)} if rest else {})}


def line_facts(ln: Line2D) -> dict:
    drawn_line = ln.get_linestyle() not in ("None", "none", " ", "") and ln.get_linewidth() > 0
    marker = ln.get_marker()
    has_marker = marker not in (None, "None", "none", " ", "") and ln.get_markersize() > 0
    out = {
        "visible": [bool(ln.get_visible())],
        "alpha": [1.0 if ln.get_alpha() is None else round(float(ln.get_alpha()), 2)],
        "line": [bool(drawn_line)],
        "color": [_hex(ln.get_color())],
        "linewidth": [round(float(ln.get_linewidth()), 2)],
        "has_marker": [bool(has_marker)],
    }
    if has_marker:
        style = MarkerStyle(marker, fillstyle=ln.get_fillstyle())
        path = style.get_path().transformed(style.get_transform())
        alt = style.get_alt_path()
        if alt is not None:
            alt = alt.transformed(style.get_alt_transform())
        shape = _shape(path, alt)
        # x / + 这类不填充的标记没有面：面色属性不影响画面
        fills = style.is_filled() and ln.get_fillstyle() != "none"
        face = _hex(ln.get_markerfacecolor()) if fills else NONE
        edge = _hex(ln.get_markeredgecolor()) if ln.get_markeredgewidth() > 0 else NONE
        out.update(
            marker_shape=[shape],
            markersize=[round(float(ln.get_markersize()), 2)],
            marker_face=[face],
            marker_edge=[edge],
            marker_unfillable=not fills,
        )
    return out


def collection_facts(c: Collection) -> dict:
    # 颜色数组可以比画出来的点长（图例示意只有一个点，却带着整条系列的颜色）：只数画出来的
    n = max(len(c.get_offsets()), len(c.get_paths()), 1) if isinstance(c, PathCollection) else None
    faces = _uniq(_hex(x) for x in c.get_facecolor()[:n]) or [NONE]
    lws = _uniq(round(float(x), 2) for x in np.atleast_1d(c.get_linewidth()))
    edges = _uniq(_hex(x) for x in c.get_edgecolor()[:n]) or [NONE]
    if lws == [0.0]:
        edges = [NONE]
    out = {
        "visible": [bool(c.get_visible())],
        "face": faces,
        "edge": edges,
        "linewidth": lws,
        "mapped": c.get_array() is not None,
    }
    a = c.get_alpha()
    out["alpha"] = _uniq([1.0] if a is None else [round(float(x), 2) for x in np.atleast_1d(a)[:n]])
    if isinstance(c, PathCollection):
        shapes = _uniq(_shape(p) for p in c.get_paths())
        out["has_marker"] = [True]
        out["marker_shape"] = shapes
        out["sizes"] = _uniq(round(float(s), 1) for s in c.get_sizes())
    return out


def patch_facts(p: Patch) -> dict:
    return {
        "visible": [bool(p.get_visible())],
        "alpha": [1.0 if p.get_alpha() is None else round(float(p.get_alpha()), 2)],
        "face": [_hex(p.get_facecolor()) if p.get_fill() else NONE],
        "edge": [_hex(p.get_edgecolor()) if p.get_linewidth() > 0 else NONE],
        "linewidth": [round(float(p.get_linewidth()), 2)],
    }


def text_facts(t: Text) -> dict | None:
    s = t.get_text()
    if not s.strip():
        return None
    out = {
        "visible": [bool(t.get_visible())],
        "fontsize": [round(float(t.get_fontsize()), 2)],
        "color": [_hex(t.get_color())],
        "requested": [[str(f) for f in t.get_fontfamily()]],
    }
    if t.get_usetex() or (t.get_parse_math() and s.count("$") >= 2):
        out["unjudged"] = ["font"]  # 数学排版的字形归属另有一套，不猜
        return out
    from matplotlib import _text_helpers
    from matplotlib.ft2font import FT2Font  # noqa: F401  (字体对象类型只作说明)

    try:
        font = font_manager.get_font(
            font_manager.fontManager._find_fonts_by_props(t.get_fontproperties())
        )
        faces, bold, italic = [], [], []
        # 逐行排：matplotlib 画的时候也逐行；整段一起排，换行符会被当成缺字
        for item in (i for row in s.split("\n") for i in _text_helpers.layout(row, font)):
            ft = getattr(item, "ft_object", font)
            if not str(getattr(item, "char", "x")).strip():
                continue
            faces.append(ft.family_name)
            bold.append("bold" in ft.style_name.lower() or "black" in ft.style_name.lower())
            italic.append(any(k in ft.style_name.lower() for k in ("italic", "oblique")))
        out["font"] = _uniq(faces)
        out["bold"] = _uniq(bold)
        out["italic"] = _uniq(italic)
    except Exception as e:  # 各版本私有入口不同：读不出就明说
        out["unjudged"] = ["font", f"{type(e).__name__}: {e}"]
    return out


def artist_facts(a) -> dict | None:
    if isinstance(a, Line2D):
        return {"kind": "line", **line_facts(a)}
    if isinstance(a, Collection):
        return {"kind": "collection", **collection_facts(a)}
    if isinstance(a, Patch):
        return {"kind": "patch", **patch_facts(a)}
    if isinstance(a, Text):
        f = text_facts(a)
        return f and {"kind": "text", **f}
    return None


def merge(items: list[dict]) -> dict | None:
    """一组成员的合并事实：每个属性是全体成员出现过的取值。"""
    items = [i for i in items if i]
    if not items:
        return None
    out = {"kind": items[0]["kind"], "members": len(items)}
    for key in {k for i in items for k in i if k not in ("kind", "unjudged")}:
        vals = [i[key] for i in items if key in i]
        out[key] = _uniq(x for v in vals for x in v) if isinstance(vals[0], list) else any(vals)
    miss = sorted({x for i in items for x in i.get("unjudged", [])})
    if miss:
        out["unjudged"] = miss
    return out


def legend_handle_artists(legend, text) -> list:
    """图例里与这行文字同一格的示意图元：从图例自己的排版盒子里找，不靠下标对应。"""

    def walk(box):
        kids = box.get_children() if hasattr(box, "get_children") else []
        areas = [k for k in kids if getattr(k, "_text", None) is text]
        if areas:
            return [k for k in kids if k not in areas]
        for k in kids:
            if (hit := walk(k)) is not None:
                return hit
        return None

    out: list = []
    for area in walk(legend._legend_box) or []:
        stack = list(area.get_children())
        while stack:
            a = stack.pop(0)
            if isinstance(a, (Line2D, Collection, Patch)):
                out.append(a)
            elif hasattr(a, "get_children"):
                stack.extend(a.get_children())
    return out
