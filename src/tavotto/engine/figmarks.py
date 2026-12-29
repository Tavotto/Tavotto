"""配方 `marks` 的画法：每种 kind 一个函数，画成引擎已认得的原生对象。

每个画法返回它建出的 artist（一个、或一组）：色条认 ScalarMappable。几条契约没写到的约定：

- 标记的 `size` 是**外接圆直径**（pt）：matplotlib 各形状的 `markersize` 口径不一，在这里换算。
- 极坐标面板里配方的 x 恒为角向、y 恒为径向，角向按 `x.limits` 铺满一圈。
- `grid` 的 `cells[j][i]` 盖 `y_edges[j:j+2] × x_edges[i:i+2]`。
- `text` 带 `box` 时，框是「基线到字顶」左右各 `pad`、上下各 `pad_y`（缺省同 `pad`）。
- `points` / `bars` / `grid` 带 `values` + `cmap` + `limits` 时按数值上色；`draw` 返回的散点与格子本身就是
  带数组的 `ScalarMappable`（色条直接接它）。柱子是一组矩形，接不上，只按同一色阶逐根上色。
- `polygons` 的 `rings` 是环的列表，每个环是 `[[x, y], …]`；嵌在奇数层里的是洞。
"""

from __future__ import annotations

import copy
import functools
import inspect
import math

import numpy as np
from matplotlib import rcParams
from matplotlib.axes import Axes
from matplotlib.backends.backend_agg import RendererAgg
from matplotlib.cbook import STEP_LOOKUP_MAP
from matplotlib.collections import LineCollection, PolyCollection
from matplotlib.colors import LinearSegmentedColormap, to_rgba
from matplotlib.font_manager import FontProperties
from matplotlib.lines import Line2D
from matplotlib.markers import MarkerStyle
from matplotlib.patches import BoxStyle, FancyArrowPatch
from matplotlib.path import Path
from matplotlib.patheffects import AbstractPathEffect
from matplotlib.textpath import TextPath
from matplotlib.transforms import (
    Affine2D,
    IdentityTransform,
    blended_transform_factory,
    offset_copy,
)

import figaxes
import figrecipe

DRAW: dict = {}

_CLEAR = (0.0, 0.0, 0.0, 0.0)


def draw(ax, recipe: dict, mark: dict, *, zorder: float):
    return DRAW[mark["kind"]](ax, recipe, mark, zorder)


def _identify(artist, mark: dict, part: str = ""):
    """系列身份：引擎认作系列的对象上记 mark id；一个 mark 出多个对象时带上部件名。"""
    artist._tavotto_mark_id = f"{mark['id']}/{part}" if part else mark["id"]
    return artist


def _named(mark: dict) -> dict:
    """label 只放真正的图例名，没有就不设。"""
    return {"label": mark["label"]} if mark.get("label") else {}


def _kind(name: str):
    def register(fn):
        DRAW[name] = fn
        return fn

    return register


# ---- 公共换算 ----------------------------------------------------------------


def _panel(recipe: dict, mark: dict) -> dict:
    return next(p for p in recipe["panels"] if p["id"] == mark["panel"])


def _clip(recipe: dict, mark: dict) -> bool:
    return bool(_panel(recipe, mark).get("clip", True))


def _angle(recipe: dict, mark: dict):
    """极坐标面板返回（角向位置换算，角向宽度换算）；直角坐标原样。"""
    panel = _panel(recipe, mark)
    if (panel.get("coord") or {}).get("kind") != "polar":
        return (lambda v: v), (lambda w: w)
    start, end = panel["x"]["limits"]
    k = 2 * math.pi / (end - start)
    return (lambda v: (v - start) * k), (lambda w: w * k)


def _num(values) -> np.ndarray:
    """null → NaN（曲线的断点、缺的数据点）。"""
    return np.array([np.nan if v is None else v for v in np.atleast_1d(values)], dtype=float)


def _each(value, n: int) -> list:
    """单个样式值或与数据等长的数组 → 长 n 的列表。"""
    return list(value) if isinstance(value, list) else [value] * n


def _rgba(color) -> tuple:
    return _CLEAR if color is None else to_rgba(color)


def _rgb_alpha(color) -> tuple:
    """拆成不透明色 + alpha：改颜色时透明度留得住，与手写脚本同一形态。"""
    if color is None:
        return "none", None
    r, g, b, a = to_rgba(color)
    return (r, g, b), (None if a >= 1 else a)


def _dashes(dash, width: float, offset: float = 0):
    """`offset`：线的起点落在虚线图案的哪里（pt）。"""
    if not dash:
        return "-"
    # matplotlib 会把虚线段长再乘一次线宽；配方给的是绝对 pt
    k = width if rcParams["lines.scale_dashes"] and width else 1.0
    return ((offset % sum(dash)) / k, [d / k for d in dash])


def _cap(line: dict) -> str:
    """配方的线端名 → matplotlib 的（`square` 在这里叫 `projecting`）。"""
    cap = line.get("cap") or "butt"
    return "projecting" if cap == "square" else cap


def _line_kw(line: dict | None) -> dict:
    if not line or line.get("color") is None:
        return {"color": "none", "linewidth": 0}
    color, alpha = _rgb_alpha(line["color"])
    width = float(line["width"])
    return {
        "color": color,
        "alpha": alpha,
        "linewidth": width,
        "linestyle": _dashes(line.get("dash"), width, line.get("offset", 0)),
        "solid_capstyle": _cap(line),
        "dash_capstyle": _cap(line),
        "solid_joinstyle": line.get("join", "round"),
        "dash_joinstyle": line.get("join", "round"),
    }


def _patch_line(line: dict | None) -> dict:
    """填充形状的描边参数。"""
    if not line or line.get("color") is None:
        return {"edgecolor": "none", "linewidth": 0}
    width = float(line["width"])
    return {
        "edgecolor": line["color"],
        "linewidth": width,
        "linestyle": _dashes(line.get("dash"), width),
        **({"capstyle": _cap(line)} if line.get("cap") else {}),
        **({"joinstyle": line["join"]} if line.get("join") else {}),
    }


def _end_style(artist, line: dict, *, join: str | None = None) -> None:
    """线端与连接方式（集合类对象建完再设）。"""
    artist.set_capstyle(_cap(line))
    if line.get("join") or join:
        artist.set_joinstyle(line.get("join") or join)


def _rect_path(patch) -> Path:
    """矩形描边的起笔与走向：屏幕上从左上角起、顺时针（虚线看得出来）。每次画时现算，改范围、翻转后仍对。"""
    unit = [(0, 0), (1, 0), (1, 1), (0, 1)]
    screen = patch.get_transform().transform(unit)
    right = screen[:, 0] > screen[:, 0].mean()
    low = screen[:, 1] < screen[:, 1].mean()
    order = [
        int(np.flatnonzero((right == r) & (low == b))[0])
        if ((right == r) & (low == b)).any()
        else 0
        for r, b in ((False, False), (True, False), (True, True), (False, True))
    ]
    return Path(
        [unit[i] for i in [*order, order[0]]],
        [Path.MOVETO, Path.LINETO, Path.LINETO, Path.LINETO, Path.CLOSEPOLY],
    )


def _ring_path(horizontal: bool, flip: bool) -> Path:
    """按数据顺序描的框：从（分类轴小端、数值上界）起，先走向下界。分类轴倒序时它的「小端」在数据里是
    大值；数值轴不用管，上下界本来就按数据认。"""
    ring = [(0, 1), (0, 0), (1, 0), (1, 1)]  # (分类, 数值)
    unit = [(1 - k if flip else k, v) for k, v in ring]
    if horizontal:
        unit = [(v, k) for k, v in unit]
    return Path(
        [*unit, unit[0]],
        [Path.MOVETO, Path.LINETO, Path.LINETO, Path.LINETO, Path.CLOSEPOLY],
    )


class _DashedCaps(AbstractPathEffect):
    """误差棒的虚线端帽。端帽仍是 matplotlib 的横杠标记（长度、粗细照常能改），只在画的时候给它加虚线。"""

    def __init__(self, dashes: list, cap: str, axis):
        super().__init__()
        self.dashes, self.cap, self.axis = dashes, cap, axis

    def draw_path(self, renderer, gc, tpath, affine, rgbFace=None):  # noqa: N803 — 基类的参数名
        styled = renderer.new_gc()
        styled.copy_properties(gc)
        styled.set_dashes(0, self.dashes)
        styled.set_capstyle(self.cap)
        # 来源从数据的小端画到大端（位置轴倒序时在屏幕上是从另一头起笔）
        ends = affine.transform(tpath.vertices)
        along = 0 if self.axis.axis_name == "x" else 1
        if (ends[0, along] < ends[-1, along]) == self.axis.get_inverted():
            tpath = Path(tpath.vertices[::-1])
        renderer.draw_path(styled, tpath, affine, rgbFace)
        styled.restore()


def _values(values) -> np.ma.MaskedArray:
    """数值（可为二维）；null → 掩掉。"""
    return np.ma.masked_invalid(np.array(values, dtype=float))


def _mapping(mark: dict, data) -> dict:
    """数值映射颜色的 cmap 与范围。"""
    cmap = LinearSegmentedColormap.from_list("recipe", [(p, c) for p, c in mark["cmap"]], N=1024)
    cmap.set_bad(_CLEAR)
    low, high = mark.get("limits") or (data.min(), data.max())
    return {"cmap": cmap, "vmin": low, "vmax": high}


# ---- 标记形状 ----------------------------------------------------------------


def _glyph(*strokes) -> Path:
    """若干折线拼成一个形状；首尾相同的折线按闭合处理。"""
    verts, codes = [], []
    for points in strokes:
        verts.extend(points)
        codes.extend([Path.MOVETO] + [Path.LINETO] * (len(points) - 1))
        if len(points) > 2 and points[0] == points[-1]:
            codes[-1] = Path.CLOSEPOLY
    return Path(np.array(verts, float), codes)


def _ring() -> list:
    points = [(math.cos(t), math.sin(t)) for t in np.linspace(0, 2 * math.pi, 49)[:-1].tolist()]
    return [*points, points[0]]


def _triangle(up: int) -> list:
    """六角星的一半：高与宽近似相等（尖端 1.556、底边 1.167、半宽 1.347）。"""
    tip, base, half = 1.55512, 1.16634, 1.34677
    return [(0, up * tip), (-half, -up * base), (half, -up * base), (0, up * tip)]


_SQUARE = [(-1, -1), (1, -1), (1, 1), (-1, 1), (-1, -1)]
_DIAMOND = [(0, 1), (-1, 0), (0, -1), (1, 0), (0, 1)]
_PLUS = ([(-1, 0), (1, 0)], [(0, -1), (0, 1)])
_CROSS = ([(-1, -1), (1, 1)], [(-1, 1), (1, -1)])
_UNIT = 1 / math.sqrt(2)

# 名字 → (matplotlib marker, markersize ÷ 外接直径)
_NAMED = {
    "o": ("o", 1.0),
    "s": ("s", _UNIT),
    "D": ("D", _UNIT),
    "^": ((3, 0, 0), 1.0),
    "v": ((3, 0, 180), 1.0),
    "+": ("+", 1.0),
    "x": ("x", _UNIT),
    "asterisk": ((8, 2, 0), 1.0),
}

# matplotlib 没有的复合形状
_COMPOSITE = {
    "square_x": _glyph(_SQUARE, *_CROSS),
    "diamond_plus": _glyph(_DIAMOND, *_PLUS),
    "circle_plus": _glyph(_ring(), *_PLUS),
    "circle_x": _glyph(_ring(), *_CROSS),
    "square_plus": _glyph(_SQUARE, *_PLUS),
    "square_triangle": _glyph(_SQUARE, [(0, 1), (-1, -1), (1, -1), (0, 1)]),
    "triangles": _glyph(_triangle(1), _triangle(-1)),
}
_OPEN = {"+", "x", "asterisk", "1", "2", "3", "4", "|", "_", *_COMPOSITE}


def _marker(name: str) -> tuple:
    """配方形状名 → (matplotlib marker, markersize 换算系数, 有没有可填的面)。"""
    if name in _COMPOSITE:
        path = _COMPOSITE[name]
        # 自定义 Path 的 markersize 量的是最大坐标绝对值，外接直径量的是最远点
        factor = float(np.abs(path.vertices).max() / np.hypot(*path.vertices.T).max())
        return path, factor, False
    marker, factor = _NAMED.get(name, (name, 1.0))
    return marker, factor, name not in _OPEN


def round_marker(artist) -> None:
    """来源画点一律圆头圆角（「+」「×」的线端、方形与三角的角）；改记号形状后仍然如此。"""
    if not isinstance(artist, Line2D):
        artist.set_capstyle("round")
        artist.set_joinstyle("round")
        return
    plain = type(artist).set_marker.__get__(artist)

    def set_marker(marker):
        plain(MarkerStyle(marker, capstyle="round", joinstyle="round"))

    artist.set_marker = set_marker
    set_marker(artist.get_marker())


def _marker_kw(spec: dict) -> dict:
    """曲线上的标记（`ax.plot` / `errorbar` / 箱线离群点）。"""
    marker, factor, fillable = _marker(spec["marker"])
    return {
        "marker": marker,
        "markersize": spec["size"] * factor,
        "markerfacecolor": _rgba(spec.get("face")) if fillable else "none",
        "markeredgecolor": _rgba(spec.get("edge")),
        "markeredgewidth": spec.get("edge_width", 0),
    }


def _scatter(ax, x, y, spec: dict, *, zorder, clip, **named):
    n = len(x)
    marker, factor, fillable = _marker(spec["marker"])
    sizes = np.array([(s or 0) * factor for s in _each(spec["size"], n)], float) ** 2
    face = [_rgba(c) if fillable else _CLEAR for c in _each(spec.get("face"), n)]
    edge = [_rgba(c) for c in _each(spec.get("edge"), n)]
    width = [float(w or 0) for w in _each(spec.get("edge_width", 0), n)]

    alphas = {c[3] for c in [*face, *edge] if c[3] > 0}
    alpha = None
    if len(alphas) == 1 and alphas != {1.0} and all(c[3] > 0 for c in edge):
        # 整组一个透明度时放到 artist 上：改颜色时它还在
        alpha = alphas.pop()
        face = [(*c[:3], 1.0) if c[3] else c for c in face]
        edge = [(*c[:3], 1.0) for c in edge]

    def one(values):
        return values[0] if values and all(v == values[0] for v in values) else values

    coll = ax.scatter(
        x,
        y,
        s=sizes if isinstance(spec["size"], list) else one(sizes.tolist()),
        marker=marker,
        linewidths=one(width),
        alpha=alpha,
        zorder=zorder,
        clip_on=clip,
        **named,
    )
    round_marker(coll)
    # 构造参数里的颜色对无填充形状另有一套规则，建完再写
    mapped = spec.get("values") is not None
    if not mapped:
        coll.set_facecolor(one(face))
        # 描边与填充同色时让描边跟随填充：改一次颜色整颗点都变
        coll.set_edgecolor("face" if fillable and face == edge else one(edge))
        return coll
    data = _values(spec["values"])
    opacity = alpha or next((c[3] for c in [*face, *edge] if c[3] > 0), 1.0)
    if fillable and any(c[3] for c in face):
        coll.set_facecolor(one(face))
        coll.set_edgecolor("face" if face == edge else one(edge))
    else:
        # 只有描边的形状：matplotlib 只在填充为 none、描边没指定时把色阶接到描边上
        coll.set_facecolor("none")
        coll.set_edgecolor(None)
    mapping = _mapping(spec, data)
    coll.set_cmap(mapping["cmap"])
    coll.set_clim(mapping["vmin"], mapping["vmax"])
    coll.set_alpha(opacity)
    coll.set_array(data)
    return coll


# ---- 各种 kind ---------------------------------------------------------------


def _arrow_path(xy: np.ndarray, length: float, angle: float, ends: str, closed: bool) -> Path:
    """grid 的箭头（显示坐标）：每一段连续的线，从端点沿末段往回 `length`、左右各偏 `angle` 度。"""
    verts, codes = [], []
    finite = np.isfinite(xy).all(axis=1)
    for run in np.split(np.arange(len(xy)), np.flatnonzero(~finite)):
        points = xy[run[finite[run]]]
        if len(points) < 2:
            continue
        for end, line in (("first", points), ("last", points[::-1])):
            if ends not in (end, "both"):
                continue
            tip = line[0]
            away = line[np.any(np.abs(line - tip) > 1e-6, axis=1)]
            if not len(away):
                continue
            back = math.atan2(*(away[0] - tip)[::-1])
            turn = math.radians(angle)
            wings = [
                tip + length * np.array([math.cos(back + a), math.sin(back + a)])
                for a in (turn, -turn)
            ]
            verts += [wings[0], tip, wings[1]]
            codes += [Path.MOVETO, Path.LINETO, Path.LINETO]
            if closed:
                verts.append(wings[0])
                codes.append(Path.CLOSEPOLY)
    return Path(verts, codes) if verts else Path(np.empty((0, 2)))


class _WholeLine(Line2D):
    """虚线不做路径简化的线。matplotlib 会把长折线里几乎共线的点并掉，线因此短一点，虚线的
    明暗从那里起逐段错位（阶梯线、密集曲线上看得出来）。实线照常简化。

    只在画这条线的时候关：路径对象在换数据、换坐标变换和各后端写出时都会重建，逐个对象打标记
    保不住。判据在画的那一刻取，用户改线型、改数据后照样成立。
    """

    def draw(self, renderer):
        if not self.is_dashed():
            return super().draw(renderer)
        was = rcParams["path.simplify"]
        rcParams["path.simplify"] = False
        try:
            self.recache(always=True)
            self._transformed_path = None
            super().draw(renderer)
        finally:
            rcParams["path.simplify"] = was
            self.recache(always=True)
            self._transformed_path = None


def keep_dashes_whole(ax) -> None:
    for line in ax.lines:
        if type(line) is Line2D:
            line.__class__ = _WholeLine


class _ArrowLine(_WholeLine):
    """两端带箭头的曲线：仍是一条线，箭头在画的时候照线现在的颜色、粗细与数据补上。

    不用路径效果：图例示意线会把路径效果一起抄过去，键里就画两遍。"""

    #: `arrow` 字段原样
    _tavotto_arrow: dict

    def draw(self, renderer):
        super().draw(renderer)
        if not self.get_visible() or self.get_linestyle() == "None" or not self.get_linewidth():
            return
        arrow = self._tavotto_arrow
        xy = self.get_transform().transform(self.get_path().vertices)
        path = _arrow_path(
            np.asarray(xy, float),
            renderer.points_to_pixels(arrow["length"]),
            arrow.get("angle", 30),
            arrow.get("ends", "last"),
            bool(arrow.get("closed")),
        )
        if not len(path.vertices):
            return
        colour = to_rgba(self.get_color(), self.get_alpha())
        fill = None
        if arrow.get("closed"):
            fill = _rgba(arrow["fill"]) if arrow.get("fill") else colour
        gc = renderer.new_gc()
        self._set_gc_clip(gc)
        gc.set_foreground(colour, isRGBA=True)
        gc.set_linewidth(self.get_linewidth())
        gc.set_capstyle(self.get_solid_capstyle())
        gc.set_joinstyle(self.get_solid_joinstyle())
        if self.is_dashed():
            gc.set_dashes(*self._dash_pattern)
        renderer.draw_path(gc, path, IdentityTransform(), fill)
        gc.restore()


@_kind("line")
def _line(ax, recipe, mark, zorder):
    theta, _ = _angle(recipe, mark)
    if mark.get("separate"):
        return _strands(ax, recipe, mark, theta, zorder)
    kw = _line_kw(mark["line"])
    if mark.get("step"):
        kw["drawstyle"] = f"steps-{mark['step']}"
    if mark.get("marker"):
        kw.update(_marker_kw(mark["marker"]))
    (artist,) = ax.plot(
        theta(_num(mark["x"])),
        _num(mark["y"]),
        zorder=zorder,
        clip_on=_clip(recipe, mark),
        **_named(mark),
        **kw,
    )
    if mark.get("marker"):
        round_marker(artist)
    if mark.get("arrow"):
        artist.__class__ = _ArrowLine
        artist._tavotto_arrow = mark["arrow"]  # noqa: SLF001
    return _identify(artist, mark)


def _strands(ax, recipe, mark, theta, zorder):
    """`separate`：x / y 里 null 分开的各段各画各的，半透明时重叠处叠深；整组仍是一个对象。"""
    x, y = theta(_num(mark["x"])), _num(mark["y"])
    gaps = np.flatnonzero(np.isnan(x) | np.isnan(y))
    step = {"pre": "steps-pre", "post": "steps-post", "mid": "steps-mid"}.get(mark.get("step"))
    strands, starts = [], []
    for start, stop in zip([0, *(gaps + 1)], [*gaps, len(x)]):
        if stop - start < 2:
            continue
        xs, ys = x[start:stop], y[start:stop]
        if step:
            xs, ys = STEP_LOOKUP_MAP[step](xs, ys)
        strands.append(np.column_stack([xs, ys]))
        starts.append(start)
    line = mark["line"]
    width = float(line["width"])
    coll = LineCollection(
        strands, colors=[_rgba(line["color"])], linewidths=width, zorder=zorder, **_named(mark)
    )
    if line.get("dash"):
        coll.set_linestyle(_dashes(line["dash"], width, line.get("offset", 0)))
    _end_style(coll, line, join="round")
    coll.set_clip_on(_clip(recipe, mark))
    ax.add_collection(coll, autolim=False)
    if mark.get("order") is not None:
        order = _num(mark["order"])
        _stack(ax, coll, str(mark.get("stack")), [order[a] for a in starts])
    return _identify(coll, mark)


@_kind("points")
def _points(ax, recipe, mark, zorder):
    theta, _ = _angle(recipe, mark)
    artist = _scatter(
        ax,
        theta(_num(mark["x"])),
        _num(mark["y"]),
        mark,
        zorder=zorder,
        clip=_clip(recipe, mark),
        **_named(mark),
    )
    if mark.get("order") is not None:
        _stack(ax, artist, str(mark.get("stack")), mark["order"])
    return _identify(artist, mark)


# ---- 散点的叠放次序 --------------------------------------------------------
# 来源按数据行逐点画，几个系列的点互相交错；一个系列画完再画下一个，重叠处露出来的就不是同一批点。
# 引擎里每个系列仍是一个 collection，只在画的时候由排在最前的那个按行号分段代画全部。


def _rank_patches(ax, patches, stack: str, order, zorder: float) -> None:
    """重叠的柱 / 色块：矩形各是一个对象，按行号给它们排层级就是来源的次序。

    整组共用第一个系列的层级，行号只占下一个图层之前的那一小段；用户改某个系列的层级时
    整组设成同一个值，撤销时逐根还原。
    """
    base = ax.__dict__.setdefault("_tavotto_bases", {}).setdefault(stack, zorder)
    for patch, row in zip(patches, order):
        patch.set_zorder(base + 0.009 * row / (row + 1000))


def _stack(ax, artist, stack: str, order) -> None:
    # 同一图层的须与点（pointrange）带同一个 stack，来源是先画完所有须再画点：各叠各的
    if isinstance(artist, LineCollection):
        stack = f"{stack}/lines"
    count = len(artist.get_paths() if isinstance(artist, LineCollection) else artist.get_offsets())
    if len(order) != count:
        raise figrecipe.RecipeError(f"{stack}: order has {len(order)} items, series has {count}")
    members = ax.__dict__.setdefault("_tavotto_stacks", {}).setdefault(stack, [])
    members.append(artist)
    ax.__dict__.setdefault("_tavotto_stacks_of", {})[artist] = members
    artist._tavotto_stack = (np.asarray(order, float), artist.get_zorder())
    artist.draw = functools.partial(_draw_stacked, artist, members)


def _ride(member, riders) -> None:
    """端帽跟着它的须走：须由别人代画时端帽一起画，自己那一遍就不画。"""
    member._tavotto_riders = list(riders)
    for rider in riders:
        rider._tavotto_rides = member
        rider.draw = functools.partial(_draw_rider, rider)


def _draw_rider(rider, renderer) -> None:
    member = rider._tavotto_rides
    members = member.axes._tavotto_stacks_of[member]
    run = _run_of(member, members)
    if len(run) < 2 or _segments_of(run) is None:
        type(rider).draw(rider, renderer)


def _draw_stacked(artist, members, renderer) -> None:
    plain = type(artist).draw
    active = _run_of(artist, members)
    if len(active) < 2:
        plain(artist, renderer)
        return
    segments = _segments_of(active)
    if segments is None:
        plain(artist, renderer)
        return
    if artist is not active[0]:
        return
    lines = isinstance(active[0], LineCollection)
    # 线的每一笔只取一次路径：逐段重取整个系列会随笔数平方增长
    brushes = [m.get_paths() if lines else _brush(renderer, m) for m in active]
    drawn = [0] * len(active)
    for index, picks in segments:
        member = active[index]
        drawn[index] += 1
        gid = member.get_gid()
        if gid and drawn[index] > 1:
            gid = f"{gid}:{drawn[index]}"  # 只用安全的 id 字符
        if lines:
            for rider in getattr(member, "_tavotto_riders", ()):
                _paint_points(renderer, rider, picks)
            _paint_strands(renderer, member, [brushes[index][i] for i in picks], gid)
        elif brushes[index] is None:
            _paint_copy(renderer, member, picks, gid)
        else:
            _paint(renderer, member, picks, gid, brushes[index])
    for brush in [] if lines else brushes:
        if brush is not None:
            brush[-1].restore()
    for member in active:
        member.stale = False


def _brush(renderer, member) -> tuple | None:
    """一个系列画任意一段都要用的东西，一次算好；带花纹、路径效果等少见样式时给 None。

    段数随点数走（不设上限：分块近似会让谁盖谁与来源不同），逐段复制整个 collection 再走它的 `draw` 太慢；这里直接调渲染器，
    两个分支与 `Collection.draw` 一一对应（整组同一样式走 `draw_markers`，否则逐点）。
    """
    if (
        member.get_hatch()
        or member.get_path_effects()
        or member.get_sketch_params()
        or member.get_rasterized()
        or member.get_agg_filter()
    ):
        return None
    member.update_scalarmappable()
    member.set_sizes(member.get_sizes(), member.figure.dpi)
    offsets = np.ma.asarray(member.get_offsets(), float).filled(np.nan)
    trf = member.get_offset_transform()
    if not trf.is_affine:
        offsets = np.ma.filled(np.ma.asarray(trf.transform_non_affine(offsets), float), np.nan)
        trf = trf.get_affine()
    paths, scales = member.get_paths(), member.get_transforms()
    look = (
        member.get_facecolor(),
        member.get_edgecolor(),
        np.atleast_1d(member.get_linewidth()),
        member.get_linestyle(),
    )
    gc = renderer.new_gc()
    member._set_gc_clip(gc)
    gc.set_snap(member.get_snap())
    if member.get_joinstyle():
        gc.set_joinstyle(member.get_joinstyle())
    if member.get_capstyle():
        gc.set_capstyle(member.get_capstyle())
    face, edge, widths, styles = look
    aa, urls = member.get_antialiased(), member.get_urls()
    marker = None
    matrix = member.get_transform()
    if (
        len(paths) == 1
        and len(scales) <= 1
        and all(len(values) == 1 for values in look)
        and styles[0][1] is None
    ):
        marker = (Affine2D(scales[0]) + matrix if len(scales) else matrix).frozen()
        gc.set_foreground(tuple(edge[0]), isRGBA=True)
        gc.set_linewidth(widths[0])
        gc.set_dashes(*styles[0])
        gc.set_antialiased(aa[0])
        gc.set_url(urls[0])
    return offsets, trf.frozen(), paths, scales, look, marker, matrix.frozen(), aa, urls, gc


def _paint(renderer, member, picks, gid, brush) -> None:
    offsets, trf, paths, scales, (face, edge, widths, styles), marker, matrix, aa, urls, gc = brush
    name = type(member).__name__
    renderer.open_group(name, gid)
    if marker is not None:
        renderer.draw_markers(gc, paths[0], marker, Path(offsets[picks]), trf, tuple(face[0]))
    else:
        renderer.draw_path_collection(
            gc,
            matrix,
            paths,
            _take(scales, picks),
            offsets[picks],
            trf,
            _take(face, picks),
            _take(edge, picks),
            _take(widths, picks),
            styles,
            aa,
            urls,
            "screen",
        )
    renderer.close_group(name)


def _paint_strands(renderer, member, paths, gid) -> None:
    piece = copy.copy(member)
    piece.stale_callback = None
    piece._paths = paths  # noqa: SLF001 — 公开接口要先拆回顶点再重建，逐段做太慢
    piece.set_gid(gid)
    type(member).draw(piece, renderer)


def _paint_points(renderer, line, picks) -> None:
    if not line.get_visible():
        return
    piece = copy.copy(line)
    piece.stale_callback = None
    x, y = (np.asarray(values)[picks] for values in line.get_data(orig=True))
    piece.set_data(x, y)
    type(line).draw(piece, renderer)


def _paint_copy(renderer, member, picks, gid) -> None:
    piece = copy.copy(member)
    piece.stale_callback = None
    face, edge = member.get_facecolor(), member.get_edgecolor()
    piece.set_array(None)
    piece.set_offsets(member.get_offsets()[picks])
    piece.set_sizes(_take(member.get_sizes(), picks), member.figure.dpi)
    piece.set_linewidth(_take(member.get_linewidth(), picks))
    piece.set_facecolor(_take(face, picks) if len(face) else "none")
    piece.set_edgecolor(_take(edge, picks) if len(edge) else "none")
    piece.set_gid(gid)
    type(member).draw(piece, renderer)


def _run_of(artist, members) -> list:
    """与 `artist` 在绘制次序上紧挨着的同组系列（含它自己）。

    代画不许越过别的图层（参考线、误差棒、单独改过叠放层级的系列）：中间隔了东西就分开画。
    """
    ax = artist.axes
    drawn = sorted(
        (a for a in ax.get_children() if a is not ax.patch and a.get_visible()),
        key=lambda a: a.get_zorder(),
    )
    ids = {id(m) for m in members}
    run: list = []
    for other in drawn:
        if id(getattr(other, "_tavotto_rides", None)) in ids:
            continue  # 同组某根须的端帽：随须一起画，不算隔开
        if id(other) in ids:
            run.append(other)
        elif artist in run:
            break
        else:
            run = []
    return run


def _take(values, picks):
    """逐点样式按下标取出这一段；整组一个值（或没有）的原样返回。"""
    values = np.asarray(values)
    return values if len(values) <= 1 else values[picks % len(values)]


def _segments_of(members) -> list | None:
    """按行号交错后的分段 `[(第几个系列, 点的下标)]`；照整组画结果一样时给 None。

    同一次绘制里每个系列都会来问一遍。屏幕位置与大小（坐标、变换、dpi、点大小、线宽、形状都
    反映在这里）和在场的系列都没变，就用上次的答案。
    """
    if not isinstance(members[0], LineCollection):
        spots, cross = _spots(members), _discs_cross
    elif hasattr(members[0], "_tavotto_riders"):
        spots, cross = [_whiskers(m) for m in members], _rects_cross
    else:
        return _cut(members, None, None)  # 曲线之间几乎总有交叉，不另判重叠
    key = tuple((id(m), spot.tobytes()) for m, spot in zip(members, spots))
    cached = getattr(members[0], "_tavotto_segments", None)
    if cached is None or cached[0] != key:
        cached = members[0]._tavotto_segments = (key, _cut(members, spots, cross))
    return cached[1]


def _cut(members, spots, cross) -> list | None:
    rows = np.concatenate([m._tavotto_stack[0] for m in members])
    owner = np.concatenate([np.full(len(m._tavotto_stack[0]), i) for i, m in enumerate(members)])
    local = np.concatenate([np.arange(len(m._tavotto_stack[0])) for m in members])
    order = np.lexsort((owner, rows))
    owner, local = owner[order], local[order]
    if np.all(np.diff(owner) >= 0) or (spots is not None and not cross(spots)):
        return None
    cuts = np.flatnonzero(np.diff(owner)) + 1
    starts = [0, *cuts.tolist()]
    return [(int(owner[a]), local[a:b]) for a, b in zip(starts, [*starts[1:], len(owner)])]


def _spots(members) -> list:
    """每个系列在屏幕上的点（x, y, 外接圆半径）。"""
    spots = []
    for member in members:
        at = member.get_offset_transform().transform(np.ma.asarray(member.get_offsets()))
        at = np.ma.filled(np.ma.asarray(at, float), np.nan)
        reach = max(np.hypot(*path.vertices.T).max() for path in member.get_paths())
        sizes = _cycle(member.get_sizes(), len(at))
        widths = _cycle(member.get_linewidth(), len(at))
        radius = (np.sqrt(sizes) * reach + widths / 2) * member.figure.dpi / 72
        spot = np.column_stack([at, radius])
        spots.append(spot[np.isfinite(spot).all(axis=1)])
    return spots


def _whiskers(stem) -> np.ndarray:
    """一个误差棒系列在屏幕上占的矩形 (x0, y0, x1, y1)：每根竖线和每个端帽各一个。"""
    dpi = stem.figure.dpi / 72
    paths = stem.get_paths()
    ends = np.array([path.vertices[[0, -1]] for path in paths], float).reshape(-1, 2)
    ends = stem.get_transform().transform(ends).reshape(-1, 2, 2)
    half = float(stem.get_linewidths()[0]) * dpi / 2
    # 竖线两端不外伸：只向两侧加半个线宽
    side = np.where(np.ptp(ends, axis=1) > 0, 0.0, half)
    rects = [np.column_stack([ends.min(axis=1) - side, ends.max(axis=1) + side])]
    for cap in stem._tavotto_riders:  # noqa: SLF001
        if not cap.get_visible():
            continue
        at = cap.get_transform().transform(np.column_stack(cap.get_data(orig=False)).astype(float))
        long, thick = cap.get_markersize() * dpi / 2, cap.get_markeredgewidth() * dpi / 2
        reach = np.array(
            {"_": (long, thick), "|": (thick, long)}.get(cap.get_marker(), (long,) * 2)
        )
        rects.append(np.column_stack([at - reach, at + reach]))
    rects = np.concatenate(rects)
    return rects[np.isfinite(rects).all(axis=1)]


def _rects_cross(groups) -> bool:
    """几批矩形之间有没有两批相交（只贴边不算）。按左边界排序后只比横向够得着的。"""
    owner = np.concatenate([np.full(len(g), i) for i, g in enumerate(groups)])
    rects = np.concatenate(groups)
    order = np.argsort(rects[:, 0], kind="stable")
    owner, rects = owner[order], rects[order]
    x0, y0, x1, y1 = rects.T
    count = np.maximum(np.searchsorted(x0, x1 - 1e-6, "left") - np.arange(len(x0)) - 1, 0)
    total = np.cumsum(count)
    lo = 0
    while lo < len(x0):
        done = total[lo - 1] if lo else 0
        hi = max(lo + 1, int(np.searchsorted(total, done + _PAIRS, "right")))
        n = count[lo:hi]
        if pairs := int(n.sum()):
            mine = np.repeat(np.arange(lo, hi), n)
            theirs = mine + 1 + np.arange(pairs) - np.repeat(np.cumsum(n) - n, n)
            hit = owner[mine] != owner[theirs]
            hit &= (y0[theirs] < y1[mine] - 1e-6) & (y0[mine] < y1[theirs] - 1e-6)
            if hit.any():
                return True
        lo = hi
    return False


def _cycle(values, n: int):
    """按 matplotlib 的循环规则把逐点样式铺到 n 个点上。"""
    values = np.atleast_1d(np.asarray(values, float))
    if len(values) == 1:
        return np.broadcast_to(values, (n,))
    return values[np.arange(n) % len(values)] if len(values) else np.zeros(n)


#: 一次最多同时比这么多对点
_PAIRS = 1_000_000


def _discs_cross(spots) -> bool:
    """几批圆（x, y, r）之间有没有两批相交。只比不同批的，同一批再密也不花时间。"""
    every = np.concatenate(spots)
    if not len(every):
        return False
    cell = 2 * every[:, 2].max() or 1.0

    def keys(spot):
        ij = np.floor(np.clip(spot[:, :2] / cell, -1e7, 1e7)).astype(np.int64)
        return (ij[:, 0] << 26) + ij[:, 1]

    for index in range(1, len(spots)):
        spot, seen = spots[index], np.concatenate(spots[:index])
        order = np.argsort(keys(seen), kind="stable")
        seen, seen_keys = seen[order], keys(seen)[order]
        own = keys(spot)
        for shift in [(di << 26) + dj for di in (-1, 0, 1) for dj in (-1, 0, 1)]:
            first = np.searchsorted(seen_keys, own + shift, "left")
            count = np.searchsorted(seen_keys, own + shift, "right") - first
            total = np.cumsum(count)
            lo = 0
            while lo < len(spot):
                done = total[lo - 1] if lo else 0
                hi = max(lo + 1, int(np.searchsorted(total, done + _PAIRS, "right")))
                n = count[lo:hi]
                if pairs := int(n.sum()):
                    mine = np.repeat(np.arange(lo, hi), n)
                    offset = np.arange(pairs) - np.repeat(np.cumsum(n) - n, n)
                    theirs = first[mine] + offset
                    gap = spot[mine, :2] - seen[theirs, :2]
                    if ((gap**2).sum(axis=1) < (spot[mine, 2] + seen[theirs, 2]) ** 2).any():
                        return True
                lo = hi
    return False


@_kind("bars")
def _bars(ax, recipe, mark, zorder):
    theta, span = _angle(recipe, mark)
    pos, base, top = _num(mark["pos"]), _num(mark["base"]), _num(mark["top"])
    n = len(pos)
    width = _num(_each(mark["width"], n))
    horizontal = mark.get("orient") == "h"
    if horizontal:
        base, top = theta(base), theta(top)
    else:
        pos, width = theta(pos), span(width)
    edge = [_rgba(c) for c in _each(mark.get("edge"), n)]
    face = [_rgba(c) for c in _each(mark.get("face"), n)]
    if mark.get("values") is not None and not any(c[3] for c in face):
        data = _values(mark["values"])
        mapping = _mapping(mark, data)
        span_ = mapping["vmax"] - mapping["vmin"] or 1
        face = [tuple(mapping["cmap"]((v - mapping["vmin"]) / span_)) for v in data]
    kw = {
        "color": face,
        "edgecolor": edge,
        "zorder": zorder,
        "clip_on": _clip(recipe, mark),
        **_named(mark),
    }
    widths = _each(mark.get("edge_width", 0), n)
    lw = [float(w or 0) if e[3] else 0.0 for w, e in zip(widths, edge)]
    if horizontal:
        bars = ax.barh(pos, top - base, height=width, left=base, linewidth=lw, **kw)
    else:
        bars = ax.bar(pos, top - base, width=width, bottom=base, linewidth=lw, **kw)
    panel = _panel(recipe, mark)
    polar = (panel.get("coord") or {}).get("kind") == "polar"
    reversed_axes = [_descending(panel, k) for k in ("x", "y")]
    if mark.get("order") is not None:
        _rank_patches(ax, bars, str(mark.get("stack")), mark["order"], zorder)
    for patch, w in zip(bars, lw):
        if mark.get("edge_cap"):
            patch.set_capstyle(_cap({"cap": mark["edge_cap"]}))
        if mark.get("edge_join"):
            patch.set_joinstyle(mark["edge_join"])
        if mark.get("edge_dash") and w:
            patch.set_linestyle(_dashes(mark["edge_dash"], w))
            if polar:
                continue
            if mark.get("edge_ring"):
                flip = reversed_axes[1] if horizontal else reversed_axes[0]
                patch.get_path = functools.partial(_ring_path, horizontal, flip)
            else:
                patch.get_path = functools.partial(_rect_path, patch)
    return _identify(bars, mark)


@_kind("errorbars")
def _errorbars(ax, recipe, mark, zorder):
    theta, _ = _angle(recipe, mark)
    pos, low, high = _num(mark["pos"]), _num(mark["low"]), _num(mark["high"])
    center = _num(_each(mark.get("center"), len(pos)))
    # matplotlib 按中点画须，长度不许为负：没给中点、或中点落在区间外时取正中
    outside = np.isnan(center) | (center < np.minimum(low, high)) | (center > np.maximum(low, high))
    center = np.where(outside, (low + high) / 2, center)
    horizontal = mark.get("orient") == "h"
    line = mark["line"]
    width = float(line["width"])
    color, alpha = _rgb_alpha(line["color"])
    err = np.array([center - low, high - center])
    kw = {
        "fmt": "none",
        "ecolor": color,
        "elinewidth": width,
        "capsize": float(mark.get("cap") or 0),
        "capthick": width,
        "alpha": alpha,
        "zorder": zorder,
        **_named(mark),
    }
    if mark.get("marker"):
        kw.update(_marker_kw(mark["marker"]), linestyle="none")
        del kw["fmt"]
    if horizontal:
        container = ax.errorbar(center, pos, xerr=err, **kw)
    else:
        container = ax.errorbar(theta(pos), center, yerr=err, **kw)
    data_line, caps, bars = container.lines
    if mark.get("marker"):
        round_marker(data_line)
    for coll in bars:
        # 虚线从哪一端起笔看得出来：来源从上端画到下端时照着反过来
        if line.get("dash") and mark.get("from_high"):
            coll.set_segments([segment[::-1] for segment in coll.get_segments()])
        coll.set_linestyle(_dashes(line.get("dash"), width))
        _end_style(coll, line)
    if mark.get("order") is not None:
        # 来源按数据行一根根画（竖线连同两个端帽），几个系列穿插着叠
        _stack(ax, bars[0], str(mark.get("stack")), mark["order"])
        _ride(bars[0], caps)
    if line.get("dash") or line.get("cap"):
        dash = list(line["dash"]) if line.get("dash") else None
        position = ax.yaxis if horizontal else ax.xaxis
        for cap in caps:
            cap.set_path_effects([_DashedCaps(dash, _cap(line), position)])
    clip = _clip(recipe, mark)
    for artist in [data_line, *caps, *bars]:
        if artist is not None:
            artist.set_clip_on(clip)
    return _identify(container, mark)


@_kind("band")
def _band(ax, recipe, mark, zorder):
    theta, _ = _angle(recipe, mark)
    x, low, high = _num(mark["x"]), _num(mark["low"]), _num(mark["high"])
    horizontal = mark.get("orient") == "h"
    if not horizontal:
        x = theta(x)
    fill = ax.fill_betweenx if horizontal else ax.fill_between
    clip = _clip(recipe, mark)
    area = fill(
        x,
        low,
        high,
        facecolor=_rgba(mark.get("face")),
        edgecolor="none",
        linewidth=0,
        zorder=zorder,
        clip_on=clip,
        **_named(mark),
    )
    artists = [_identify(area, mark)]
    edge = mark.get("edge") or {}
    for side, values in (("low", low), ("high", high)):
        if edge.get(side):
            # 下边从尾画到头：ggplot2 把色带当一圈来描，虚线的起点在那一头
            step = -1 if side == "low" else 1
            along, across = x[::step], values[::step]
            xy = (across, along) if horizontal else (along, across)
            (line,) = ax.plot(*xy, zorder=zorder, clip_on=clip, **_line_kw(edge[side]))
            artists.append(_identify(line, mark, side))
    return artists


@_kind("boxes")
def _boxes(ax, recipe, mark, zorder):
    n = len(mark["pos"])
    notch = mark.get("notch")
    stats = []
    for i in range(n):
        item = {
            "med": mark["median"][i],
            "q1": mark["q1"][i],
            "q3": mark["q3"][i],
            "whislo": mark["low"][i],
            "whishi": mark["high"][i],
            "fliers": mark["outliers"][i] or [],
        }
        if notch:
            # 单个箱给 [低, 高]，多个箱给等长数组
            low, high = notch[i] if isinstance(notch[0], list) else notch
            item.update(cilo=low, cihi=high)
        stats.append(item)
    vertical = mark.get("orient") != "h"
    panel = _panel(recipe, mark)
    flips = [_descending(panel, k) for k in (("x", "y") if vertical else ("y", "x"))]
    orient = (
        {"orientation": "vertical" if vertical else "horizontal"}
        if "orientation" in inspect.signature(Axes.bxp).parameters
        else {"vert": vertical}
    )
    outlier = mark.get("outlier")
    faces = _each(mark.get("face"), n)
    line = mark["line"]
    caps = mark.get("caps")
    ends = (
        {"showcaps": True, "capwidths": caps["width"], "capprops": _line_kw(caps["line"])}
        if caps
        else {"showcaps": False}
    )
    drawn = ax.bxp(
        stats,
        positions=mark["pos"],
        widths=_each(mark["width"], n),
        patch_artist=True,
        shownotches=bool(notch),
        **ends,
        showfliers=bool(outlier),
        manage_ticks=False,
        boxprops=_patch_line(line),
        whiskerprops=_line_kw(mark.get("whisker_line") or line),
        # 不写 zorder 时 bxp 把中位线抬高 0.1，会压住画在箱子之后的点
        medianprops={**_line_kw(mark["median_line"]), "zorder": zorder},
        flierprops={**_marker_kw(outlier), "linestyle": "none"} if outlier else None,
        zorder=zorder,
        **orient,
    )
    # 来源先画端帽和须线、再画箱体，颜色不同时箱框要盖住须线的根。bxp 把线画在补丁之后，
    # 同一层里靠先后分上下，所以把箱体、中位线、离群点挪到队尾
    for artist in (*drawn["boxes"], *drawn["medians"], *drawn["fliers"]):
        artist.remove()
        ax.add_artist(artist)
    for flier in drawn["fliers"]:
        round_marker(flier)
    for i, (patch, face) in enumerate(zip(drawn["boxes"], faces)):
        patch.set_facecolor(_rgba(face))
        if line.get("dash"):
            corner = (mark["q1"] if flips[1] else mark["q3"])[i]
            _start_box_outline(patch, corner, vertical, flips[0])
    if mark.get("order") is not None:
        # 一个箱子的须、端帽、箱体、中位线、离群点同一层，整箱整箱地叠
        for artists in drawn.values():
            each = len(artists) // n
            for i in range(n if each else 0):
                order = [mark["order"][i]] * each
                part = artists[i * each : (i + 1) * each]
                _rank_patches(ax, part, str(mark.get("stack")), order, zorder)
    clip = _clip(recipe, mark)
    for part, artists in drawn.items():
        for i, artist in enumerate(artists):
            artist.set_clip_on(clip)
            _identify(artist, mark, f"{part}{i}")
    return drawn["boxes"]


def _start_box_outline(patch, corner: float, vertical: bool, flip_pos: bool) -> None:
    """虚线箱体：轮廓从（低位置侧, q3）起笔、先往 q1 走（来源的起点与走向）。来源在换算过的坐标里分高低，
    倒序轴上的「低位置侧」在数据里是大值、「q3」是数据里的 q1，由调用方给 corner。
    缺口可以伸出 q3，所以不能拿最高的那个顶点当起点。"""
    path = patch.get_path()
    corners = path.vertices[:-1]
    pos, value = (0, 1) if vertical else (1, 0)
    side = corners[:, pos].max() if flip_pos else corners[:, pos].min()
    on_side = np.flatnonzero(np.isclose(corners[:, pos], side))
    first = min(on_side, key=lambda i: abs(corners[i, value] - corner))
    ring = np.roll(corners, -first, axis=0)
    if not np.isclose(ring[1, pos], ring[0, pos]):
        ring = np.roll(ring[::-1], 1, axis=0)
    patch.set_path(Path(np.vstack([ring, ring[:1]]), closed=True))


@_kind("violins")
def _violins(ax, recipe, mark, zorder):
    fill = ax.fill_between if mark.get("orient") == "h" else ax.fill_betweenx
    n = len(mark["pos"])
    faces, lines = _each(mark.get("face"), n), _each(mark.get("line"), n)
    out = [
        _identify(
            fill(
                _num(mark["at"][i]),
                _num(mark["left"][i]),
                _num(mark["right"][i]),
                facecolor=_rgba(faces[i]),
                zorder=zorder,
                clip_on=_clip(recipe, mark),
                **(_named(mark) if i == 0 else {}),
                **_patch_line(lines[i]),
            ),
            mark,
            str(i) if i else "",
        )
        for i in range(n)
    ]
    for body, line in zip(out, lines):
        if line and line.get("dash"):
            # matplotlib 先走一段底边再上左侧；来源从左下角起笔
            ring = body.get_paths()[0].vertices[1:-1]
            body.set_verts([np.vstack([ring, body.get_paths()[0].vertices[:1]])])
    if mark.get("order") is not None:
        _rank_patches(ax, out, str(mark.get("stack")), mark["order"], zorder)
    return out


def _reach_tips(patch):
    """让箭尖落在端点上：matplotlib 为了不让尖角越过端点，会按线宽把箭头缩回一截，这里先把连线加长同样多。

    按画的那一刻的线宽与箭头样式算，改线宽、换样式、拖端点之后仍然对。"""

    def connect(posA, posB, **_):  # noqa: N803 — matplotlib 按这两个关键字传
        start, end = np.array(posA, float), np.array(posB, float)
        style = patch.get_arrowstyle()
        head, tail = getattr(style, "arrow", "-").split("-", 1)
        width, length = getattr(style, "head_width", 0), getattr(style, "head_length", 0)
        distance = float(np.hypot(*(end - start)))
        if width and distance:
            sine = width / math.hypot(width, length)
            pad = 0.5 * patch.get_linewidth() * patch.figure.dpi / 72 / sine
            unit = (end - start) / distance
            if head.startswith("<"):
                start = start - unit * pad
            if tail.endswith(">"):
                end = end + unit * pad
        return Path([start, end])

    return connect


@_kind("segments")
def _segments(ax, recipe, mark, zorder):
    if mark.get("edge"):
        return _edge_ticks(ax, recipe, mark, zorder)
    theta, _ = _angle(recipe, mark)
    x0, y0 = theta(_num(mark["x0"])), _num(mark["y0"])
    x1, y1 = theta(_num(mark["x1"])), _num(mark["y1"])
    n = len(x0)
    line = mark["line"]
    colors = [_rgba(c) for c in _each(line["color"], n)]
    widths = [float(w or 0) for w in _each(line["width"], n)]
    dash = line.get("dash")
    clip = _clip(recipe, mark)
    arrow = mark.get("arrow")
    if arrow:
        length, angle = arrow["length"], math.radians(arrow.get("angle", 30))
        head = f"head_length={length * math.cos(angle)},head_width={length * math.sin(angle)}"
        closed = bool(arrow.get("closed"))
        shapes = {
            "last": ("->", "-|>"),
            "first": ("<-", "<|-"),
            "both": ("<->", "<|-|>"),
        }
        shape = shapes[arrow.get("ends", "last")][closed]
        out = []
        for i in range(n):
            patch = FancyArrowPatch(
                (x0[i], y0[i]),
                (x1[i], y1[i]),
                arrowstyle=f"{shape},{head}",
                mutation_scale=1,
                shrinkA=0,
                shrinkB=0,
                edgecolor=colors[i],
                # 实心箭头可以另给填充色
                facecolor=_rgba(arrow["fill"]) if arrow.get("fill") else colors[i],
                linewidth=widths[i],
                linestyle=_dashes(dash, widths[i]),
                capstyle=_cap(line),
                joinstyle=line.get("join", "round"),
                zorder=zorder,
                clip_on=clip,
            )
            patch.set_connectionstyle(_reach_tips(patch))
            ax.add_patch(patch)
            out.append(_identify(patch, mark, str(i) if n > 1 else ""))
        return out
    coll = LineCollection(
        [[(x0[i], y0[i]), (x1[i], y1[i])] for i in range(n)],
        colors=colors,
        linewidths=widths,
        zorder=zorder,
        **_named(mark),
    )
    if dash:
        # 逐段线宽不同时只能按第一段换算虚线
        coll.set_linestyle(_dashes(dash, widths[0]))
    _end_style(coll, line)
    coll.set_clip_on(clip)
    ax.add_collection(coll, autolim=False)
    return _identify(coll, mark)


def _edge_ticks(ax, recipe, mark, zorder):
    """贴着面板一边的短线（对数刻度线）：`edge` = b｜t｜l｜r，`at` 是沿边的数据坐标，
    `length`（pt）向内为正、向外为负。改坐标范围后仍贴着边。"""
    edge = mark["edge"]
    along_x = edge in ("b", "t")
    at = _num(mark["at"])
    deep = _panel(recipe, mark)["rect"][3 if along_x else 2]
    lengths = np.array(_each(mark["length"], len(at)), float) / deep
    base = 1.0 if edge in ("t", "r") else 0.0
    ends = base - lengths if base else lengths
    if along_x:
        segments = [[(v, base), (v, end)] for v, end in zip(at, ends)]
        transform = blended_transform_factory(ax.transData, ax.transAxes)
    else:
        segments = [[(base, v), (end, v)] for v, end in zip(at, ends)]
        transform = blended_transform_factory(ax.transAxes, ax.transData)
    line = mark["line"]
    width = float(line["width"])
    coll = LineCollection(
        segments,
        colors=[_rgba(line["color"])],
        linewidths=width,
        transform=transform,
        zorder=zorder,
    )
    if line.get("dash"):
        coll.set_linestyle(_dashes(line["dash"], width))
    # 刻度线的来源没有指定线端，用的是圆头
    coll.set_capstyle("round")
    # 细短线按像素取整会长短、粗细不一
    coll.set_snap(False)
    coll.set_clip_on(_clip(recipe, mark))
    ax.add_collection(coll, autolim=False)
    return _identify(coll, mark)


@_kind("rules")
def _rules(ax, recipe, mark, zorder):
    kw = {**_line_kw(mark["line"]), "zorder": zorder, "clip_on": _clip(recipe, mark)}
    if mark["orient"] == "slope" and "through" in mark:
        # 对数轴：过两点的线在轴的刻度空间里是直的，改范围后照样铺满面板
        lines = [ax.axline((x0, y0), (x1, y1), **kw) for x0, y0, x1, y1 in mark["through"]]
    elif mark["orient"] == "slope":
        slopes = np.atleast_1d(mark["slope"]).tolist()
        intercepts = _each(mark["intercept"], len(slopes))
        lines = [ax.axline((0, at), slope=m, **kw) for m, at in zip(slopes, intercepts)]
    else:
        rule = ax.axhline if mark["orient"] == "h" else ax.axvline
        lines = [rule(float(at), **_named(mark), **kw) for at in np.atleast_1d(mark["at"])]
    return [_identify(line, mark, str(i) if len(lines) > 1 else "") for i, line in enumerate(lines)]


@_kind("grid")
def _grid(ax, recipe, mark, zorder):
    x_edges, y_edges = _num(mark["x_edges"]), _num(mark["y_edges"])
    panel = _panel(recipe, mark)
    linear = panel["x"]["scale"] == "linear" and panel["y"]["scale"] == "linear"

    def even(edges):
        step = np.diff(edges)
        return bool(step[0] > 0 and np.allclose(step, step[0]))

    mapped = mark.get("values") is not None
    kw = {}
    if mapped:
        data = _values(mark["values"])
        kw = _mapping(mark, data)
    else:
        data = np.array([[_rgba(c) for c in row] for row in mark["cells"]], float)
    edge = mark.get("edge")
    bordered = bool(edge and edge.get("color") is not None)
    clip = _clip(recipe, mark)
    if linear and not bordered and even(x_edges) and even(y_edges):
        # `ax.imshow` 会改面板的长宽比设定；面板大小由配方定
        aspect = ax.get_aspect()
        image = ax.imshow(
            data,
            origin="lower",
            extent=(x_edges[0], x_edges[-1], y_edges[0], y_edges[-1]),
            interpolation="bilinear" if mark.get("interpolate") else "nearest",
            zorder=zorder,
            **_named(mark),
            **kw,
        )
        ax.set_aspect(aspect)
        image.set_clip_on(clip)
        return _identify(image, mark)
    mesh = ax.pcolormesh(x_edges, y_edges, data, zorder=zorder, **_named(mark), **kw)
    mesh.set_clip_on(clip)
    # `QuadMesh.draw` 不把连接方式交给渲染器（`set_joinstyle` 无效，画出来是圆角），而来源的格边框是直角。
    # 它每一格的路径也不闭合，起点那个角只有两个线端：线端一并补上。在它交给渲染器之前的画笔上设；
    # 没有边框时不碰画笔，输出与原样逐字节相同
    join = (edge or {}).get("join") or "miter"
    mesh._set_gc_clip = functools.partial(_joined_gc, mesh, mesh._set_gc_clip, join)  # noqa: SLF001
    if bordered and edge.get("dash"):
        artists = [_identify(mesh, mark), _cell_outlines(ax, panel, mark, data, zorder, clip)]
        return artists
    if bordered:
        mesh.set_linewidth(edge["width"])
        # 空格子（缺数据、瓦片之间的空当）不描边
        filled = ~np.ma.getmaskarray(data).ravel() if mapped else data[..., 3].ravel() > 0
        color = _rgba(edge["color"])
        mesh.set_edgecolor([color if f else _CLEAR for f in filled.tolist()])
    return _identify(mesh, mark)


def _joined_gc(mesh, clip_gc, join: str, gc) -> None:
    clip_gc(gc)
    edges = mesh.get_edgecolor()
    if len(edges) and np.any(edges[:, 3] > 0) and mesh.get_linewidth()[0] > 0:
        gc.set_joinstyle(join)
        gc.set_capstyle("round" if join == "round" else "projecting")


def _cell_outlines(ax, panel, mark, data, zorder, clip):
    """热图的虚线格边框：网格对象画不了虚线，另描一组矩形（每格从屏幕左上角起、顺时针）。"""
    x_edges, y_edges = _num(mark["x_edges"]), _num(mark["y_edges"])
    filled = ~np.ma.getmaskarray(data) if mark.get("values") is not None else data[..., 3] > 0
    flip_x, flip_y = (_descending(panel, k) for k in ("x", "y"))
    cells = []
    for j, i in zip(*np.nonzero(filled)):
        left, right = sorted(x_edges[i : i + 2], reverse=flip_x)
        low, high = sorted(y_edges[j : j + 2], reverse=flip_y)
        cells.append([(left, high), (right, high), (right, low), (left, low)])
    edge = mark["edge"]
    stroke = _patch_line(edge)
    coll = PolyCollection(
        cells,
        facecolors="none",
        edgecolors=stroke["edgecolor"],
        linewidths=stroke["linewidth"],
        linestyles=stroke["linestyle"],
        zorder=zorder,
    )
    _end_style(coll, edge, join="miter")
    coll.set_clip_on(clip)
    ax.add_collection(coll, autolim=False)
    return _identify(coll, mark, "edge")


def _descending(panel: dict, axis: str) -> bool:
    limits = panel[axis].get("limits")
    return bool(limits) and limits[0] > limits[-1]


def _compound(rings, keep: bool = False) -> tuple:
    """带洞的一组环 → (顶点, 路径码)。matplotlib 按非零环绕填色，洞要反向；`keep` 时照来源的走向。"""
    rings = [np.array(r, float) for r in rings if len(r) >= 3]
    rings = [r[:-1] if np.allclose(r[0], r[-1]) else r for r in rings]
    # 只有一个环时填色与走向无关：保持来源的走向，虚线才对得上
    orient = len(rings) > 1 and not keep
    paths = [Path(r) for r in rings]
    verts, codes = [], []
    for i, ring in enumerate(rings):
        depth = sum(p.contains_point(ring[0]) for j, p in enumerate(paths) if j != i)
        x, y = ring[:, 0], ring[:, 1]
        area = float(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1)))
        if orient and (area > 0) != (depth % 2 == 0):
            ring = ring[::-1]
        verts.extend([*ring, ring[0]])
        codes.extend([Path.MOVETO] + [Path.LINETO] * (len(ring) - 1) + [Path.CLOSEPOLY])
    return np.array(verts), codes


@_kind("polygons")
def _polygons(ax, recipe, mark, zorder):
    theta, _ = _angle(recipe, mark)
    rings = [[(theta(x), y) for x, y in ring] for ring in mark["rings"]]
    line = mark.get("line")
    winding = mark.get("rule") == "winding"
    # 为填色反向过的洞，虚线的起点与走向就和来源不同了：填色与描边分开画
    apart = bool(line and line.get("dash")) and len(rings) > 1 and not winding

    def draw(face, stroke, keep, z):
        verts, codes = _compound(rings, keep)
        coll = PolyCollection(
            [],
            facecolors=[face],
            edgecolors=stroke["edgecolor"],
            linewidths=stroke["linewidth"],
            linestyles=stroke.get("linestyle", "-"),
            zorder=z,
        )
        coll.set_verts_and_codes([verts], [codes])
        _end_style(coll, line or {})
        coll.set_clip_on(_clip(recipe, mark))
        ax.add_collection(coll, autolim=False)
        return coll

    face, named = _rgba(mark.get("face")), _named(mark)
    if not apart:
        coll = draw(face, _patch_line(line), winding, zorder)
        coll.set(**named)
        return _identify(coll, mark)
    # 描边先建（系列身份与改线宽落在它上面），填色压在它下面
    edge = draw("none", _patch_line(line), True, zorder)
    edge.set(**named)
    under = draw(face, _patch_line(None), False, zorder - 1e-6)
    return [_identify(edge, mark), _identify(under, mark, "fill")]


class _LabelBox(BoxStyle.Round):
    """按基线与字顶定上下边的圆角框。仍是 `BoxStyle.Round`：内边距、圆角照常能改。

    `below` / `above` 是相对 matplotlib 排版框多出（可为负）的量，以字号为单位。"""

    def __init__(self, pad, rounding_size, below, above):
        # matplotlib 把圆角 0 当成「没给」、改用内边距
        super().__init__(pad=pad, rounding_size=rounding_size or 1e-9)
        self.below, self.above = below, above

    def __call__(self, x0, y0, width, height, mutation_size):
        low, high = self.below * mutation_size, self.above * mutation_size
        return super().__call__(x0, y0 - low, width, height + low + high, mutation_size)


def _label_box(
    artist, size: float, pad: float, vertical: float, radius: float, leading
) -> _LabelBox:
    renderer = RendererAgg(1, 1, artist.figure.dpi)
    lines = artist.get_text().split("\n")
    # 排版框随 matplotlib 版本与字形内容变，现量它相对末行基线的下沿与上沿
    rotation = artist.get_rotation()
    artist.set_rotation(0)
    extent = artist.get_window_extent(renderer)
    # 末行基线相对锚点的位置（3.10 的多行文字不一定在锚点上）
    row = artist._get_layout(renderer)[1][-1]  # noqa: SLF001 — 公开接口量不出基线位置
    anchor = artist.get_transform().transform(artist.get_position())[1]
    anchor += float(np.ravel(row[-1])[-1])
    artist.set_rotation(rotation)
    scale = 72 / artist.figure.dpi
    under, over = (anchor - extent.y0) * scale, (extent.y1 - anchor) * scale
    # 框按大写字高定，不随这段字的字形高低变
    ascent = TextPath((0, 0), "H", prop=artist.get_fontproperties()).get_extents().y1
    top = ascent + (leading or 1.2) * size * (len(lines) - 1) + vertical
    return _LabelBox(
        pad / size, radius / size, (vertical - under - pad) / size, (top - over - pad) / size
    )


def _set_leading(artist, leading: float) -> None:
    """行距按「基线到基线 = 字号 × leading」定。`linespacing` 的含义随 matplotlib 版本与各行字形变，
    拿这段文字本身量两次再反推。"""
    lines = artist.get_text().count("\n")
    if not lines:
        return
    renderer = RendererAgg(1, 1, artist.figure.dpi)
    rotation = artist.get_rotation()
    artist.set_rotation(0)

    def baselines(spacing: float) -> tuple[float, float]:
        """首末两行基线相对锚点的高度（pt）。"""
        artist.set_linespacing(spacing)
        # 末项 3.10 是 y，3.11 是 (x, y)
        rows = artist._get_layout(renderer)[1]  # noqa: SLF001 — 公开接口量不出基线位置
        first, last = (float(np.ravel(row[-1])[-1]) for row in (rows[0], rows[-1]))
        return first * 72 / artist.figure.dpi, last * 72 / artist.figure.dpi

    def advance(spacing: float) -> float:
        first, last = baselines(spacing)
        return (first - last) / lines

    # 行距小的时候 matplotlib 按字形高度兜底（不随 linespacing 变），在大值处取两点才是线性的
    two, three = advance(2.0), advance(3.0)
    wanted = leading * artist.get_fontsize()
    spacing = 2.0 + (wanted - two) / (three - two) if three > two else 1.2
    stray = baselines(spacing)[1]
    artist.set_rotation(rotation)
    # matplotlib 3.10 按基线对齐的多行文字，行距一变末行就离开锚点；沿文字的竖直方向挪回去
    if artist.get_verticalalignment() == "baseline" and abs(stray) > 0.01:
        turn = math.radians(rotation)
        artist.set_transform(
            offset_copy(
                artist.get_transform(),
                fig=artist.figure,
                x=stray * math.sin(turn),
                y=-stray * math.cos(turn),
                units="points",
            )
        )


@_kind("text")
def _text(ax, recipe, mark, zorder):
    theta, _ = _angle(recipe, mark)
    x, y = theta(_num(mark["x"])), _num(mark["y"])
    n = len(x)
    plain = _each(mark["text"], n)
    formula = _each(mark.get("math"), n)
    wide = _each(mark.get("width"), n)
    kerned = _each(mark.get("math_drawn"), n)
    defaults = {
        "size": 10,
        "color": "#000000FF",
        "weight": "normal",
        "style": "normal",
        "family": (recipe.get("font") or {}).get("family"),
        "rotation": 0,
        "ha": "center",
        "va": "center",
        "dx": 0,
        "dy": 0,
    }
    columns = {key: _each(mark.get(key, value), n) for key, value in defaults.items()}
    box = mark.get("box")
    out, rows = [], []
    for i in range(n):
        if np.isnan(x[i]) or np.isnan(y[i]):
            continue
        style = {key: values[i] for key, values in columns.items()}
        color, alpha = _rgb_alpha(style["color"])
        artist = ax.text(
            x[i],
            y[i],
            formula[i] or plain[i],
            fontproperties=FontProperties(
                family=figaxes.font_chain(style["family"] or defaults["family"]),
                size=style["size"],
                weight=style["weight"],
                style=style["style"],
            ),
            color=color,
            alpha=alpha,
            rotation=style["rotation"],
            rotation_mode="anchor",
            ha=style["ha"],
            va=style["va"],
            transform=offset_copy(
                ax.transData, fig=ax.figure, x=style["dx"], y=style["dy"], units="points"
            ),
            # 普通文字里的 $ 就是 $
            parse_math=bool(formula[i]),
            zorder=zorder,
            clip_on=_clip(recipe, mark),
        )
        if "\n" in artist.get_text() and mark.get("leading"):
            _set_leading(artist, mark["leading"])
        if box:
            artist.set_bbox(
                {"facecolor": _rgba(_each(box.get("face"), n)[i]), **_patch_line(box.get("edge"))}
            )
            pad, vertical, radius = (
                _each(box.get(key, box.get("pad", 0) if key == "pad_y" else 0), n)[i]
                for key in ("pad", "pad_y", "radius")
            )
            artist.get_bbox_patch().set_boxstyle(
                _label_box(artist, style["size"], pad, vertical, radius, mark.get("leading"))
            )
        if wide[i]:
            figaxes.fit_width(artist, wide[i], kerned[i])
            # 纯文字的关系式：关系号两侧要对得上
            artist._tavotto_strict = "$" not in formula[i]  # noqa: SLF001
        out.append(_identify(artist, mark, str(i) if n > 1 else ""))
        rows.append(i)
    if mark.get("order") is not None:
        order = [mark["order"][i] for i in rows]
        _rank_patches(ax, out, str(mark.get("stack")), order, zorder)
    return out
