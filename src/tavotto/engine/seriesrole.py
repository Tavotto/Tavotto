"""「这条线是不是一条数据系列」的事实（ADR 0210 修订 2026-12-09）。

推荐配色与样式的配色循环按 manifest 的 `role` 找系列：`line` 一律算。可 seaborn 的小提琴图把
内部的须线 / 箱体 / 中位数点都画成**没有名字的 `Line2D`**，`ax.boxplot` 的箱体、须、帽、中位数也是，
它们是图形的零件，不是数据系列；按系列给它们一条条换色，小提琴就被涂成花的。

判断放在引擎（事实在后端，前端只翻译不判断），这里只回答三件事：

* `palette_series(...)`：这条线是不是系列。`False` = 装饰线（成群出现的无名短线）。
* `palette_body(...)`（2026-12-10 第二期）：这个 `fill` / `patch` 是不是小提琴的面 / 箱线的箱体（主体）。
  主体由配色按原色分类上色；误差带、置信带、面积图不是主体，一概不碰。
* `unclaimed_count(...)`：面板上「有面、没做颜色映射、又不在配色名单里、也不是主体」的数据型 `fill` 数——
  小提琴的半边（`split`）、面积图、`fill_between` 的带。它们不是系列，也没有谁来给它们上色。
* `bar_color_groups(...)`：一组柱在脚本里是不是逐柱分了颜色，每根柱属于第几种（ADR 0210 修订 2026-12-11）。

叶子模块：只用标准库与 matplotlib 的公开 getter，不 import 引擎里的任何别的模块，
也不碰 `fig.axes`（遍历归 `axestraversal`）。「装饰线」只判**无名、顶点极少、同色同线型成群**的线；
带 label 的、点数多的、孤零零的短线一律照旧当系列（宁可少认，不误伤数据线）。
"""

from __future__ import annotations

import numpy as np
from matplotlib.collections import LineCollection, PolyCollection
from matplotlib.colors import to_hex, to_rgba
from matplotlib.container import BarContainer, ErrorbarContainer, StemContainer
from matplotlib.lines import Line2D
from matplotlib.patches import Patch

#: 短线的顶点上限：须线 2 点、中位数 1 点、`boxplot` 的闭合箱体 5 点（首尾重合）
SHORT_MAX_VERTICES = 5
#: 同色同线型的无名短线至少要有几条、落在几个不同位置，才算「成群出现的零件」（建议值，待 CompatBench 校准）
MIN_GROUP_SIZE = 2
MIN_DISTINCT_POSITIONS = 2
#: 一组柱里脚本给的颜色多于这么多种，就不是「按类别分色」而是颜色跟着数值走（渐变柱）：配色整组不碰
MAX_BAR_COLOR_GROUPS = 12


def _is_named(ln) -> bool:
    """显式起过名字（`label=`）。`_` 开头是 matplotlib 自动起的（`_child3` / `_nolegend_`），不算。"""
    label = ln.get_label()
    return isinstance(label, str) and bool(label) and not label.startswith("_")


def _short_points(ln) -> list[tuple] | None:
    """短线的顶点；点数超过上限、取不到、或形状不像零件（多于 2 个不同顶点又不是闭合小多边形）返回 None。"""
    try:
        xs = list(ln.get_xdata(orig=False))
        ys = list(ln.get_ydata(orig=False))
    except Exception:  # noqa: BLE001 — 取不到就当不是短线（保守：当系列）
        return None
    n = len(xs)
    if n == 0 or n != len(ys) or n > SHORT_MAX_VERTICES:
        return None
    pts = list(zip(xs, ys, strict=True))
    try:
        distinct = set(pts)
    except TypeError:
        return None
    closed = n >= 4 and pts[0] == pts[-1]
    if len(distinct) <= 2 or closed:
        return pts
    return None


def _position(pts: list[tuple]) -> tuple:
    """这条短线落在哪儿（包围盒中心）；数值化不了就退回顶点本身，反正只用来判「是不是同一个位置」。"""
    try:
        xs = [float(p[0]) for p in pts]
        ys = [float(p[1]) for p in pts]
    except (TypeError, ValueError):
        return tuple(pts)
    return (round((min(xs) + max(xs)) / 2, 9), round((min(ys) + max(ys)) / 2, 9))


def _is_empty(ln) -> bool:
    try:
        return len(ln.get_xdata(orig=False)) == 0
    except Exception:  # noqa: BLE001
        return False


def _style_key(ln) -> tuple | None:
    try:
        rgba = tuple(round(float(c), 6) for c in to_rgba(ln.get_color()))
        return (rgba, str(ln.get_linestyle()))
    except Exception:  # noqa: BLE001 — 颜色认不出就不并组
        return None


def _flatten(obj):
    if isinstance(obj, (list, tuple)):
        for item in obj:
            yield from _flatten(item)
    else:
        yield obj


def _container_line_ids(ax) -> set[int]:
    """误差棒 / 茎容器里的线：它们有自己的系列身份，不参与「成群的无名短线」计数。
    只认这两种：seaborn 的 `BoxPlotContainer` 装的恰恰是箱线的须 / 帽 / 中位数，那些正是要判的装饰线。"""
    ids: set[int] = set()
    for cont in getattr(ax, "containers", []) or []:
        if not isinstance(cont, (ErrorbarContainer, StemContainer)):
            continue
        for child in _flatten(tuple(cont)):
            if isinstance(child, Line2D):
                ids.add(id(child))
    return ids


def _is_parts_group(members: list[tuple[int, int, tuple]]) -> bool:
    """同色同线型的一组无名短线，是不是同一个图形的零件。

    * 至少 2 条、落在至少 2 个不同位置（k 把小提琴 / 箱线），且至少 3 条或形状一致（两把小提琴各一个中位数点）；
    * 或者至少 3 条、形状不一（单把小提琴：须线 2 点 + 箱体 2 点 + 中位数 1 点，对称时三条中心重合）。
    两条同色同形的线段可能只是普通数据，所以 2 条而形状不一的不算。
    """
    if len(members) < MIN_GROUP_SIZE:
        return False
    kinds = len({n for _, n, _ in members})
    if len({pos for _, _, pos in members}) >= MIN_DISTINCT_POSITIONS:
        return len(members) >= 3 or kinds == 1
    return len(members) >= 3 and kinds > 1


def decorative_line_ids(ax) -> frozenset[int]:
    """这个 axes 上的装饰线（`id(Line2D)`）。3D 轴的 `Line3D` 不判（顶点是投影后的，判不准），一律当系列。"""
    if hasattr(ax, "get_zlim"):
        return frozenset()
    skip = _container_line_ids(ax)
    groups: dict[tuple, list[tuple[int, int, tuple]]] = {}
    for ln in ax.lines:
        if id(ln) in skip or _is_named(ln):
            continue
        pts = _short_points(ln)
        if pts is None:
            continue
        key = _style_key(ln)
        if key is None:
            continue
        groups.setdefault(key, []).append((id(ln), len(pts), _position(pts)))
    out: set[int] = set()
    for members in groups.values():
        if _is_parts_group(members):
            out.update(i for i, _, _ in members)
    if out:
        # 同一个 axes 上已认出成群的零件时，没有数据的无名线（`boxplot` 没有离群点时的 flier 空线）也是同一套零件
        out.update(
            id(ln) for ln in ax.lines if id(ln) not in skip and not _is_named(ln) and _is_empty(ln)
        )
    return frozenset(out)


#: 对称判据的相对容差（相对于路径在对称轴方向的全长）
_SYM_RTOL = 1e-7
#: 单条路径最多看这么多顶点（小提琴的密度曲线几百点；再多的不是小提琴）
_MAX_BODY_VERTICES = 4000
#: 半宽「会变化」：最大半宽与最小半宽之差至少占最大半宽的这个比例（排除等宽的色带）
_MIN_WIDTH_VARIATION = 0.05
#: 至少有这么多个不同的「高度」才谈得上轮廓（小提琴的密度曲线上百个）
_MIN_LEVELS = 5


def _data_transform(artist, ax) -> bool:
    """位置是数据的（不是 `transAxes` 手画的排版）。"""
    try:
        return bool(artist.get_transform().contains_branch(ax.transData))
    except Exception:  # noqa: BLE001
        return False


def _has_visible_face(artist) -> bool:
    try:
        if isinstance(artist, Patch) and not artist.get_fill():
            return False
        fc = artist.get_facecolor()
        arr = np.atleast_2d(np.asarray(fc, dtype=float))
        return arr.shape[0] > 0 and bool(np.all(arr[:, 3] > 0))
    except Exception:  # noqa: BLE001
        return False


def _mirror_axis(verts) -> int | None:
    """路径关于哪条与坐标轴平行的直线镜像对称，且半宽会变化：返回对称轴所在的坐标维（0 = 关于竖线 x=c，1 = 关于横线 y=c）。

    小提琴的面是 `fill_betweenx(y, c-h(y), c+h(y))`：关于竖线 x=c 镜像对称，半宽 h(y) 随密度变化。
    置信带围着变化的均值（不关于任何常数线对称）、等宽的色带（半宽不变）都过不了这一关。
    """
    n = len(verts)
    if n < 6 or n > _MAX_BODY_VERTICES or not np.all(np.isfinite(verts)):
        return None
    # `fill_between` 在路径首尾各多一个重复的顶点：先去重，再比镜像
    verts = np.unique(verts, axis=0)
    for d in (0, 1):
        o = 1 - d
        lo, hi = float(verts[:, d].min()), float(verts[:, d].max())
        full = hi - lo
        if full <= 0:
            continue
        c = (lo + hi) / 2
        refl = verts.copy()
        refl[:, d] = 2 * c - refl[:, d]
        a = verts[np.lexsort((verts[:, d], verts[:, o]))]
        b = refl[np.lexsort((refl[:, d], refl[:, o]))]
        if not np.allclose(a, b, rtol=0, atol=_SYM_RTOL * full):
            continue
        # 每个「高度」（另一维的取值）上的半宽：小提琴随密度变化；等宽的色带只有两个高度、半宽不变
        levels, inverse = np.unique(verts[:, o], return_inverse=True)
        half = np.zeros(len(levels))
        np.maximum.at(half, inverse, np.abs(verts[:, d] - c))
        if (
            len(levels) >= _MIN_LEVELS
            and float(half.max()) > 0
            and float(np.ptp(half)) >= _MIN_WIDTH_VARIATION * float(half.max())
        ):
            return d
    return None


def _line_along(ax, d: int, c: float, tol: float, skip: frozenset[int]) -> bool:
    """有没有一条非装饰线沿着 `坐标维 d == c` 画（置信带围着的那条均值线）。"""
    for ln in ax.lines:
        if id(ln) in skip:
            continue
        try:
            vals = np.asarray(ln.get_xdata() if d == 0 else ln.get_ydata(), dtype=float)
        except Exception:  # noqa: BLE001
            continue
        if len(vals) >= 2 and np.all(np.isfinite(vals)) and np.all(np.abs(vals - c) <= tol):
            return True
    return False


def _fill_body_geom(coll, ax, decor: frozenset[int]) -> tuple[int, float, float, float] | None:
    """小提琴的面的几何 (对称轴所在维 d, 对称轴位置 c, 另一维的下沿, 上沿)；不是主体返回 None。"""
    if not _is_unclaimed_fill(coll) or not _has_visible_face(coll):
        return None
    paths = coll.get_paths()
    if len(paths) != 1:
        return None
    verts = np.asarray(paths[0].vertices, dtype=float)
    d = _mirror_axis(verts)
    if d is None:
        return None
    lo, hi = float(verts[:, d].min()), float(verts[:, d].max())
    c = (lo + hi) / 2
    if _line_along(ax, d, c, 1e-6 * (hi - lo), decor):
        return None
    o = 1 - d
    return d, c, float(verts[:, o].min()), float(verts[:, o].max())


def _patch_extent(p, ax):
    """补丁在数据坐标里的包围盒 (x0, y0, x1, y1)；不是数据坐标的返回 None。"""
    if not _data_transform(p, ax):
        return None
    verts = p.get_patch_transform().transform(p.get_path().vertices)
    verts = np.asarray(verts, dtype=float)
    if not len(verts) or not np.all(np.isfinite(verts)):
        return None
    return (
        float(verts[:, 0].min()),
        float(verts[:, 1].min()),
        float(verts[:, 0].max()),
        float(verts[:, 1].max()),
    )


def _median_spans(box, lines) -> bool:
    """有一条装饰线正好跨过箱体的整个宽（竖放的箱）或高（横放的箱），且落在箱体内：箱线图的中位数线。"""
    x0, y0, x1, y1 = box
    wx, wy = x1 - x0, y1 - y0
    if wx <= 0 or wy <= 0:
        return False
    for ln in lines:
        try:
            xs = np.asarray(ln.get_xdata(), dtype=float)
            ys = np.asarray(ln.get_ydata(), dtype=float)
        except Exception:  # noqa: BLE001
            continue
        if (
            len(xs) != 2
            or len(ys) != 2
            or not (np.all(np.isfinite(xs)) and np.all(np.isfinite(ys)))
        ):
            continue
        if abs(ys[0] - ys[1]) <= 1e-9 * wy and y0 <= ys[0] <= y1:
            if abs(min(xs) - x0) <= 1e-6 * wx and abs(max(xs) - x1) <= 1e-6 * wx:
                return True
        if abs(xs[0] - xs[1]) <= 1e-9 * wx and x0 <= xs[0] <= x1:
            if abs(min(ys) - y0) <= 1e-6 * wy and abs(max(ys) - y1) <= 1e-6 * wy:
                return True
    return False


def body_ids(
    ax, decor: frozenset[int]
) -> tuple[frozenset[int], list[tuple[int, float, float, float]]]:
    """这个 axes 上的主体（`id(artist)`）：小提琴的面（`fill`）与箱线的箱体（`patch`）；另给小提琴的面的几何（找它的伴随线用）。3D 轴一律没有。"""
    if hasattr(ax, "get_zlim"):
        return frozenset(), []
    out: set[int] = set()
    geoms: list[tuple[int, float, float, float]] = []
    for coll in ax.collections:
        if isinstance(coll, PolyCollection):
            g = _fill_body_geom(coll, ax, decor)
            if g is not None:
                out.add(id(coll))
                geoms.append(g)
    decor_lines = [ln for ln in ax.lines if id(ln) in decor]
    if decor_lines:
        bar_ids = {
            id(p)
            for cont in getattr(ax, "containers", []) or []
            if isinstance(cont, BarContainer)
            for p in _flatten(tuple(cont))
            if isinstance(p, Patch)
        }
        for p in ax.patches:
            if id(p) in bar_ids or not p.get_visible() or not _has_visible_face(p):
                continue
            box = _patch_extent(p, ax)
            if box is not None and _median_spans(box, decor_lines):
                out.add(id(p))
    return frozenset(out), geoms


def body_part_ids(ax, geoms: list[tuple[int, float, float, float]]) -> frozenset[int]:
    """小提琴的伴随线组（`LineCollection`）：matplotlib `violinplot` 的 cbars / cmins / cmaxes / cmeans / cmedians。

    判据：无名、数据坐标，且**每一条线段**都以某个小提琴的对称轴为中心（线段中点落在那条轴上），
    两端都在这把小提琴的范围内。围着别处画的 `hlines` / `vlines` 过不了这一关。
    """
    if not geoms:
        return frozenset()
    out: set[int] = set()
    for coll in ax.collections:
        if not isinstance(coll, LineCollection) or _is_named(coll) or not _data_transform(coll, ax):
            continue
        segs = coll.get_segments()
        if not segs:
            continue
        ok = True
        for seg in segs:
            seg = np.asarray(seg, dtype=float)
            if seg.shape != (2, 2) or not np.all(np.isfinite(seg)):
                ok = False
                break
            ok = any(
                abs(float(seg[:, d].mean()) - c) <= 1e-6 * max(1.0, abs(c))
                and float(seg[:, 1 - d].min()) >= lo - 1e-6 * max(1.0, hi - lo)
                and float(seg[:, 1 - d].max()) <= hi + 1e-6 * max(1.0, hi - lo)
                for d, c, lo, hi in geoms
            )
            if not ok:
                break
        if ok:
            out.add(id(coll))
    return frozenset(out)


#: 一个 axes 的事实：(装饰线 id, 主体 id, 主体的伴随线组 id)
AxesFacts = tuple[frozenset[int], frozenset[int], frozenset[int]]


def _facts(ax, cache: dict[int, AxesFacts]) -> AxesFacts:
    facts = cache.get(id(ax))
    if facts is None:
        try:
            decor = decorative_line_ids(ax)
            bodies, geoms = body_ids(ax, decor)
            facts = (decor, bodies, body_part_ids(ax, geoms))
        except Exception:  # noqa: BLE001 — 事实只是提示：判不了就当系列、没有主体，绝不拖垮 manifest
            facts = (frozenset(), frozenset(), frozenset())
        cache[id(ax)] = facts
    return facts


def palette_series(artist, cache: dict[int, AxesFacts]) -> bool:
    """这个元素是不是配色该管的数据系列。只有 `Line2D` 会被判成装饰线；`cache` 按 axes 缓存，一次 manifest 里每个 axes 只算一遍。"""
    if not isinstance(artist, Line2D):
        return True
    ax = artist.axes
    if ax is None:
        return True
    return id(artist) not in _facts(ax, cache)[0]


def palette_body_part(artist, cache: dict[int, AxesFacts]) -> bool:
    """这条线组是不是小提琴的伴随线（须 / 帽 / 均值 / 中位数）：配色让它跟着主体一起改（原色与主体相同时）。"""
    ax = getattr(artist, "axes", None)
    if ax is None:
        return False
    return id(artist) in _facts(ax, cache)[2]


def palette_body(artist, cache: dict[int, AxesFacts]) -> bool:
    """这个 `fill` / `patch` 是不是小提琴 / 箱线的主体（配色按原色分类上色）。"""
    ax = getattr(artist, "axes", None)
    if ax is None:
        return False
    return id(artist) in _facts(ax, cache)[1]


def _is_unclaimed_fill(artist) -> bool:
    if not isinstance(artist, PolyCollection) or not artist.get_visible():
        return False
    try:
        if artist.get_array() is not None:  # 做了颜色映射的面（热图类）有自己的色阶，不是这里的事
            return False
        ax = artist.axes
        # 位置不是数据的面（`transform=ax.transAxes` 手画的色块）是排版
        return ax is not None and artist.get_transform().contains_branch(ax.transData)
    except Exception:  # noqa: BLE001
        return False


def unclaimed_count(artists, cache: dict[int, AxesFacts] | None = None) -> int:
    """给定的 `fill` 元素里，有几个是数据型、又不是主体的面（小提琴的半边、面积图、`fill_between` 的带）。"""
    cache = {} if cache is None else cache
    return sum(1 for a in artists if _is_unclaimed_fill(a) and not palette_body(a, cache))


def bar_color_groups(colors) -> list[int] | None:
    """脚本给这组柱逐柱分了颜色时，每根柱属于第几种颜色（按首次出现编号）；整组同色返回 None。

    `colors` 是每根柱**脚本原样**的面色（不是改过之后的）。空心柱（`none` / 完全透明）记 -1：它本来就没有颜色，不上色。
    透明度不参与分组。认不出的颜色也记 -1。"""
    index: dict[str, int] = {}
    out: list[int] = []
    for color in colors:
        try:
            rgba = to_rgba(color)
        except Exception:  # noqa: BLE001 — 认不出的颜色不上色，绝不拖垮 manifest
            out.append(-1)
            continue
        if rgba[3] == 0:
            out.append(-1)
            continue
        out.append(index.setdefault(to_hex(rgba), len(index)))
    return out if len(set(out)) > 1 else None
