"""「这条线是不是一条数据系列」的事实（ADR 0210 修订 2026-12-09）。

推荐配色与样式的配色循环按 manifest 的 `role` 找系列：`line` 一律算。可 seaborn 的小提琴图把
内部的须线 / 箱体 / 中位数点都画成**没有名字的 `Line2D`**，`ax.boxplot` 的箱体、须、帽、中位数也是，
它们是图形的零件，不是数据系列；按系列给它们一条条换色，小提琴就被涂成花的。

判断放在引擎（事实在后端，前端只翻译不判断），这里只回答三件事：

* `palette_series(...)`：这条线是不是系列。`False` = 装饰线（成群出现的无名短线）。
* `unclaimed_count(...)`：面板上「有面、没做颜色映射、又不在配色名单里」的数据型 `fill` 数——
  小提琴的主体就是这类。它不是系列，也没有谁来给它上色（给主体按类别上色属于 ADR 0210 第二期）。
* `bar_color_groups(...)`：一组柱在脚本里是不是逐柱分了颜色，每根柱属于第几种（ADR 0210 修订 2026-12-11）。

叶子模块：只用标准库与 matplotlib 的公开 getter，不 import 引擎里的任何别的模块，
也不碰 `fig.axes`（遍历归 `axestraversal`）。「装饰线」只判**无名、顶点极少、同色同线型成群**的线；
带 label 的、点数多的、孤零零的短线一律照旧当系列（宁可少认，不误伤数据线）。
"""

from __future__ import annotations

from matplotlib.collections import PolyCollection
from matplotlib.colors import to_hex, to_rgba
from matplotlib.lines import Line2D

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
    """容器（误差棒 / 茎 / 柱）里的线：它们有自己的系列身份，不参与「成群的无名短线」计数。"""
    ids: set[int] = set()
    for cont in getattr(ax, "containers", []) or []:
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


def palette_series(artist, cache: dict[int, frozenset[int]]) -> bool:
    """这个元素是不是配色该管的数据系列。只有 `Line2D` 会被判成装饰线；`cache` 按 axes 缓存，一次 manifest 里每个 axes 只算一遍。"""
    if not isinstance(artist, Line2D):
        return True
    ax = artist.axes
    if ax is None:
        return True
    decor = cache.get(id(ax))
    if decor is None:
        try:
            decor = decorative_line_ids(ax)
        except Exception:  # noqa: BLE001 — 事实只是提示：判不了就当系列，绝不拖垮 manifest
            decor = frozenset()
        cache[id(ax)] = decor
    return id(artist) not in decor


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


def unclaimed_count(artists) -> int:
    """给定的 `fill` 元素里，有几个是数据型的面（小提琴主体、`fill_between` 的带）。"""
    return sum(1 for a in artists if _is_unclaimed_fill(a))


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
