"""配方 `guides` 与 `texts` 的画法：真 Legend、真 colorbar、图标题 / 副标题 / 图注。"""

from __future__ import annotations

import re
from contextlib import contextmanager

import matplotlib as mpl
import numpy as np
from matplotlib import colors as mcolors, lines as mlines
from matplotlib.artist import Artist
from matplotlib.backends.backend_agg import RendererAgg
from matplotlib.cm import ScalarMappable
from matplotlib.collections import LineCollection, PathCollection
from matplotlib.container import ErrorbarContainer
from matplotlib.font_manager import FontProperties
from matplotlib.legend import Legend
from matplotlib.legend_handler import HandlerBase
from matplotlib.lines import Line2D
from matplotlib.markers import MarkerStyle
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch, PathPatch, Rectangle
from matplotlib.path import Path as MPath
from matplotlib.textpath import TextPath, text_to_path
from matplotlib.ticker import FixedFormatter, FixedLocator, NullLocator
from matplotlib.transforms import Bbox, ScaledTranslation

import figaxes
import figmarks
import figrecipe

#: 量版面用的 dpi：取大一些，字形微调带来的取整误差就小于 0.1 pt
_MEASURE_DPI = 720
#: 一个图例项由几个系列合成时，谁当「那一条」（handle_* 控件改的是它）
_PRIMARY = ("line", "bars", "points", "band")
#: 文字位置最多允许与来源差多少（pt，契约）
_TEXT_SLACK = 0.5
#: 列宽的实测值与建图时差在这以内算「内容没变」（pt）：位图按 dpi 微调字形，字宽会差出这么多
_HINTING_SLACK = 3.0


@contextmanager
def _measuring(fig):
    dpi = fig.dpi
    fig.dpi = _MEASURE_DPI
    try:
        width, height = fig.get_size_inches() * _MEASURE_DPI
        yield RendererAgg(width, height, _MEASURE_DPI), _MEASURE_DPI / 72
    finally:
        fig.dpi = dpi


def _rgba(colour):
    return (0.0, 0.0, 0.0, 0.0) if colour is None else mcolors.to_rgba(colour)


def _words(spec: dict) -> str:
    """配方文字 → matplotlib 字符串：普通文字里的 `$` 转义，免得被当公式解析。"""
    math = spec.get("math")
    return (
        figaxes._symbol_glyphs(math)
        if math
        else str(spec.get("text", spec.get("label", ""))).replace("$", r"\$")
    )


def _font(style: dict) -> FontProperties:
    return FontProperties(
        family=figaxes.font_chain(style.get("family")),
        size=style["size"],
        weight=style.get("weight", "normal"),
        style=style.get("style", "normal"),
    )


def _dress(text, spec: dict) -> None:
    text.set_fontproperties(_font(spec))
    text.set_color(_rgba(spec.get("color")))
    text.set_rotation(spec.get("rotation", 0))
    text.set_rotation_mode("anchor")
    text.set_horizontalalignment(spec.get("ha", "left"))
    text.set_verticalalignment(spec.get("va", "baseline"))


# ---- 图例 -------------------------------------------------------------------


def _glyph_props(artist) -> dict:
    if isinstance(artist, Line2D):
        alpha = artist.get_alpha()
        return {
            "color": mcolors.to_rgba(artist.get_color(), alpha),
            "linewidth": artist.get_linewidth(),
            "linestyle": _pattern(artist._unscaled_dash_pattern),  # noqa: SLF001
            "marker": _outline(artist.get_marker()),
            "size": artist.get_markersize(),
            "face": mcolors.to_rgba(artist.get_markerfacecolor(), alpha),
            "edge": mcolors.to_rgba(artist.get_markeredgecolor(), alpha),
            "edge_width": artist.get_markeredgewidth(),
        }
    if isinstance(artist, PathCollection):
        face, edge, sizes = artist.get_facecolor(), artist.get_edgecolor(), artist.get_sizes()
        paths = artist.get_paths()
        return {
            "marker": paths[0] if paths else None,
            "size": float(np.sqrt(sizes[0])) if len(sizes) else 0.0,
            "face": tuple(face[0]) if len(face) else (0.0, 0.0, 0.0, 0.0),
            "edge": tuple(edge[0]) if len(edge) else (0.0, 0.0, 0.0, 0.0),
            "edge_width": float(np.atleast_1d(artist.get_linewidth())[0]),
        }
    if isinstance(artist, (Rectangle, FancyBboxPatch)):
        return {
            "face": artist.get_facecolor(),
            "edge": artist.get_edgecolor(),
            "linewidth": artist.get_linewidth(),
            "linestyle": _pattern(artist._unscaled_dash_pattern),  # noqa: SLF001
        }
    return {}


def _pattern(style) -> tuple:
    """线型名与 (起点, 段长) 写法归成同一种，才比得出相同。"""
    offset, dashes_ = mlines._get_dash_pattern(style)  # noqa: SLF001
    return (offset, None if dashes_ is None else tuple(float(d) for d in dashes_))


def _outline(marker) -> MPath | None:
    """标记的轮廓：名字与自定义 Path 按画出来的样子比。"""
    if marker is None or (isinstance(marker, str) and marker in ("", " ", "none", "None")):
        return None
    style = MarkerStyle(marker)
    return style.get_path().transformed(style.get_transform())


def _same(a, b) -> bool:
    if isinstance(a, MPath) and isinstance(b, MPath):
        # 连同笔顺一起：丢了闭合指令，三角形尖上会缺一块
        return _same(a.vertices, b.vertices) and _same(a.codes, b.codes)
    # 线型是 (起点, 段长)，段长是 None 或元组
    return a == b if isinstance(a, (str, tuple)) else bool(np.array_equal(a, b))


_COLOURS = ("color", "face", "edge")


def _blend(name: str, now, built, want):
    """系列没动过的部分照来源那一格，动过的跟系列。颜色与透明度分开看：
    图例单独设了 alpha 时改系列颜色，新颜色仍带图例的 alpha。"""
    if name in _COLOURS:
        now, built, want = (np.asarray(v, float) for v in (now, built, want))
        rgb = now[:3] if not np.allclose(now[:3], built[:3]) else want[:3]
        alpha = now[3] if not np.isclose(now[3], built[3]) else want[3]
        return (*(float(v) for v in rgb), float(alpha))
    return want if _same(now, built) else now


_SETTERS = {
    Line2D: {
        "color": "set_color",
        "linewidth": "set_linewidth",
        "linestyle": "set_linestyle",
        "size": "set_markersize",
        "face": "set_markerfacecolor",
        "edge": "set_markeredgecolor",
        "edge_width": "set_markeredgewidth",
    },
    PathCollection: {
        "face": "set_facecolor",
        "edge": "set_edgecolor",
        "edge_width": "set_linewidth",
    },
    Rectangle: {
        "face": "set_facecolor",
        "edge": "set_edgecolor",
        "linewidth": "set_linewidth",
        "linestyle": "set_linestyle",
    },
}


def _set_glyph(artist, key: str, value) -> None:
    if key == "size" and isinstance(artist, PathCollection):
        artist.set_sizes([value**2])
        return
    if key == "marker":
        _set_marker(artist, value)
        return
    if key == "linestyle":
        offset, dashes_ = value
        value = "-" if dashes_ is None else (offset, dashes_)
    table = next(t for kind, t in _SETTERS.items() if isinstance(artist, kind))
    getattr(artist, table[key])(value)


def _set_marker(artist, path) -> None:
    if isinstance(artist, PathCollection):
        artist.set_paths([path])
    else:
        artist.set_marker(path)


def _wanted(artist, swatch: dict) -> dict:
    """来源那一格的长相，换成这种示意图元认得的键。"""
    line, marker, patch = swatch.get("line"), swatch.get("marker"), swatch.get("patch")
    out: dict = {}
    if isinstance(artist, Line2D) and line and artist.get_linestyle() not in ("None", "none", ""):
        out.update(
            color=_rgba(line["color"]),
            linewidth=line["width"],
            linestyle=_pattern(figaxes.dashes(line)),
        )
    if isinstance(artist, (Line2D, PathCollection)) and marker:
        shape, factor, fillable = figmarks._marker(marker["marker"])  # noqa: SLF001
        if _outline(artist.get_marker() if isinstance(artist, Line2D) else "o") is not None:
            out.update(
                marker=_outline(shape),
                size=marker["size"] * factor,
                face=_rgba(marker.get("face") if fillable else None),
                edge=_rgba(marker.get("edge")),
                edge_width=marker.get("edge_width", 0),
            )
    if isinstance(artist, (Rectangle, FancyBboxPatch)) and patch:
        edge = patch.get("edge")
        out.update(
            face=_rgba(patch.get("face")),
            edge=_rgba(edge["color"] if edge else None),
            linewidth=edge["width"] if edge else 0,
        )
        if edge:
            out["linestyle"] = _pattern(figaxes.dashes(edge))
    return out


def _series_colour(source):
    """系列当下的映射颜色（`colour` 美学落在点的面、线色、色块的描边上）。"""
    if isinstance(source, PathCollection):
        source.update_scalarmappable()
        found = source.get_facecolor()
        found = found if len(found) else source.get_edgecolor()
        return tuple(found[0]) if len(found) else None
    if isinstance(source, Line2D):
        return None if source.get_marker() in (None, "None", "") else source.get_color()
    return None


def _end_caps(artist, line: dict | None) -> None:
    """线端与转角照来源那一格：系列改不到它们，matplotlib 复制示意时也不一定带着。"""
    if not line or "cap" not in line:
        return
    cap = figmarks._cap(line)  # noqa: SLF001
    if isinstance(artist, Line2D):
        artist.set_solid_capstyle(cap)
        artist.set_dash_capstyle(cap)
        artist.set_solid_joinstyle(line["join"])
        artist.set_dash_joinstyle(line["join"])
    elif isinstance(artist, (Rectangle, FancyBboxPatch)):
        artist.set_capstyle(cap)
        artist.set_joinstyle(line["join"])


def _bar_line(container: ErrorbarContainer) -> Line2D:
    """误差棒的键在来源里是一段线（竖的或横的），matplotlib 自带画法给的是工字；改用一条线代表它。"""
    data, _, bars = container.lines
    coll = bars[0]
    width = float(np.atleast_1d(coll.get_linewidths())[0])
    offset, dashes_ = coll.get_linestyle()[0]
    style = "-"
    if dashes_ is not None:
        scale = width if mpl.rcParams["lines.scale_dashes"] and width else 1
        style = (offset / scale, [d / scale for d in dashes_])
    proxy = Line2D([], [], color=tuple(coll.get_colors()[0]), linewidth=width, linestyle=style)
    proxy.set_solid_capstyle("butt")
    proxy.set_dash_capstyle("butt")
    if data is not None and _outline(data.get_marker()) is not None:
        alpha = data.get_alpha()
        proxy.set(
            marker=data.get_marker(),
            markersize=data.get_markersize(),
            markerfacecolor=mcolors.to_rgba(data.get_markerfacecolor(), alpha),
            markeredgecolor=mcolors.to_rgba(data.get_markeredgecolor(), alpha),
            markeredgewidth=data.get_markeredgewidth(),
        )
    return proxy


def _component(artist) -> str:
    """派生出来的示意图元是哪一种成分（首层）。"""
    if isinstance(artist, (Rectangle, FancyBboxPatch)):
        return "patch"
    if isinstance(artist, PathCollection) or (
        isinstance(artist, Line2D) and artist.get_linestyle() in ("None", "none", "")
    ):
        return "marker:0"
    return "line:0"


def _fills(member) -> bool:
    """这个系列的示意是不是一个色块。"""
    return not isinstance(member, (Line2D, PathCollection, LineCollection, ErrorbarContainer))


def _has_marker(artist) -> bool:
    return isinstance(artist, Line2D) and _outline(artist.get_marker()) is not None


def _line_look(source) -> dict:
    """来源那一格里多出来的线跟着谁变：误差棒跟它自己的棒，箱线图的须跟箱的描边。"""
    if isinstance(source, ErrorbarContainer):
        source = _bar_line(source)
    props = _glyph_props(source) if isinstance(source, (Line2D, Rectangle)) else {}
    colour = props.get("color", props.get("edge"))
    look = {
        "color": colour,
        "linewidth": props.get("linewidth"),
        "linestyle": props.get("linestyle"),
    }
    return {name: value for name, value in look.items() if value is not None}


class _EntryHandler(HandlerBase):
    """一格示意：按 matplotlib 自己的 handler 从系列派生，再摆到来源量到的位置。

    样式先听系列的：只有系列还是建图时的样子，才换上来源那一格画的样子（例如气泡图的颜色图例键
    比点小）；系列一改，示意跟着系列走。
    """

    def __init__(
        self,
        members: list,
        primary: int,
        swatch: dict,
        geometry: tuple,
        line_followers=(),
        marker_followers=(),
        own_size: bool = False,
    ) -> None:
        super().__init__()
        # 同一格里第二层起的线 / 点（折线上再叠误差棒、两层点）各跟哪个对象变
        self.line_followers = list(line_followers)
        self.marker_followers = list(marker_followers)
        self.members = members
        self.primary = primary
        self.swatch = swatch
        self.width, self.height, self.centre = geometry
        self.own_size = own_size  # 这一格比别的格高 / 宽（映射线宽、大小的图例）
        self.as_built: dict = {}

    def legend_artist(self, legend, orig_handle, fontsize, handlebox):
        if self.own_size:
            # 绘图区按这一格的大小占位，行距就跟着各格的高走
            handlebox.width, handlebox.height = self.width, self.height
            handlebox.ydescent = self.height / 2 - self.centre
            handlebox.recipe_box = (self.width, self.height, self.centre)
        chosen = None
        line = self.swatch.get("line")
        placed: list = []  # (成分, 示意图元)，最后按来源的叠放次序排

        def derive(source, key, swatch):
            handler = Legend.get_legend_handler(Legend.get_default_handler_map(), source)
            before = len(handlebox.get_children())
            first = handler.legend_artist(legend, source, fontsize, handlebox)
            children = handlebox.get_children()
            radius = (swatch.get("patch") or {}).get("radius")
            # 示意处理器一律造直角矩形：圆角框换成圆角的
            for i in range(before, len(children)):
                if radius and isinstance(children[i], Rectangle):
                    rounded = FancyBboxPatch(
                        (0, 0), 1, 1, boxstyle=f"round,pad=0,rounding_size={radius}"
                    )
                    rounded.update_from(children[i])
                    rounded.set_transform(children[i].get_data_transform())
                    first = rounded if first is children[i] else first
                    children[i] = rounded
            made = children[before:]
            for n, artist in enumerate(made):
                self._style(artist, (*key, n), swatch)
                self._place(artist, swatch)
                if swatch.get("marker") and _component(artist) == "marker:0":
                    figmarks.round_marker(artist)
            return first, made

        def add(token, artist):
            artist.set_transform(handlebox.get_transform())
            handlebox.add_artist(artist)
            placed.append((token, artist))

        taken: set = set()
        # 来源那一格叠着几个色块时，第 i 个给得出色块的系列（按图层次序）认第 i 个
        boxes = self.swatch.get("more_boxes") or []
        filled = [k for k, m in enumerate(self.members) if _fills(m)] if boxes else []
        # 主系列先派生：同一成分（底色块、第一条线、点）几个系列都给得出时只留它那份
        for k, member in sorted(enumerate(self.members), key=lambda item: item[0] != self.primary):
            # 「那一条」用调用方给的对象派生：定格快照与重建都经这里
            source = orig_handle if k == self.primary else member
            if isinstance(source, ErrorbarContainer):
                source = _bar_line(source)
            swatch, rank = self.swatch, filled.index(k) if k in filled else 0
            if 0 < rank <= len(boxes):
                swatch = {**swatch, "patch": boxes[rank - 1]}
            first, made = derive(source, (k,), swatch)
            parts = [
                (f"patch:{rank}" if rank and token == "patch" else token, artist)
                for token, artist in ((_component(artist), artist) for artist in made)
            ]
            for token, artist in parts:
                if token in taken:
                    # 半透明的叠两遍就变深
                    handlebox.get_children().remove(artist)
                else:
                    placed.append((token, artist))
            taken.update(token for token, _ in parts)
            if k == self.primary:
                chosen = first
                first._recipe_handler = self  # noqa: SLF001 — 引擎重建时拿它的副本来派生
        # 色块之外还画着线段的键（箱线图的须等）、同一格里第二层起的线：照来源量到的端点补上
        groups = list(enumerate([{"line": line, "strokes": self.swatch.get("strokes")}]))
        groups += enumerate(self.swatch.get("more") or [], start=1)
        drawn_line = any(token == "line:0" for token, _ in placed)
        for index, group in groups:
            # 派生出来的那条线只占得了第一段，同样子的其余线段逐段补
            if index == 0 and drawn_line:
                group = {**group, "strokes": (group.get("strokes") or [])[1:]}
            if not group["line"]:
                continue
            follower = (
                self.line_followers[index - 1] if 0 < index <= len(self.line_followers) else chosen
            )
            for artist in self._extra_lines(handlebox, group, index, follower):
                add(f"line:{index}", artist)
        if self.swatch.get("arrow"):
            shaft = next((a for t, a in placed if t == "line:0" and isinstance(a, Line2D)), None)
            add("line:0", self._arrow_heads(self.swatch["arrow"], line, shaft))
        for index, marker in enumerate(self.swatch.get("more_markers") or [], start=1):
            only = {"marker": marker}
            if index <= len(self.marker_followers):
                _, made = derive(self.marker_followers[index - 1], ("marker", index), only)
                placed.extend((f"marker:{index}", artist) for artist in made)
            else:
                dot = _proxy(only)
                dot.set_data([self.width / 2], [self.centre])
                add(f"marker:{index}", dot)
        self._fill_in(placed, add)
        for index, key in enumerate(self.swatch.get("texts") or []):
            add(f"text:{index}", self._key_text(key, orig_handle if self.members else None))
        self._restack(handlebox, placed)
        return chosen

    def _key_text(self, key: dict, source) -> PathPatch:
        """键里的字母画成轮廓（不是文字对象：图例的文字只有各项标签）。映射颜色的字跟着系列变。"""
        prop = FontProperties(
            family=figaxes.font_chain("Arial"),
            weight=key["weight"],
            style=key["style"],
            size=key["size"],
        )
        path = TextPath((0, 0), key["text"], prop=prop)
        advance = text_to_path.get_text_width_height_descent(key["text"], prop, False)[0]
        x, y = key["at"]
        shift = (
            x * self.width - advance / 2,
            self.centre - self.height / 2 + y * self.height,
        )
        colour = _rgba(key["color"])
        now = _series_colour(source)
        built = self.as_built.setdefault(("text",), now)
        if (
            now is not None
            and built is not None
            and mcolors.to_rgb(built) == mcolors.to_rgb(colour) != mcolors.to_rgb(now)
        ):
            colour = (*mcolors.to_rgb(now), colour[3])
        return PathPatch(MPath(path.vertices + shift, path.codes), fc=colour, ec="none", lw=0)

    def _fill_in(self, placed: list, add) -> None:
        """来源那一格有、系列派生不出来的色块与点（折线配色块键、线层配点键等）单独造。"""
        patch, marker = self.swatch.get("patch"), self.swatch.get("marker")
        have = {token for token, _ in placed}
        boxes = [patch, *(self.swatch.get("more_boxes") or [])] if patch else []
        for index, box in enumerate(boxes):
            token = f"patch:{index}" if index else "patch"
            if token not in have:
                under = _proxy({"patch": box})
                self._place(under, {"patch": box})
                add(token, under)
        dots = [a for _, a in placed if isinstance(a, PathCollection) or _has_marker(a)]
        stack = self.swatch.get("stack") or []
        # 一条线自带的点总画在线上面；来源把点垫在线下时拆开画
        below = (
            "marker:0" in stack
            and "line:0" in stack
            and stack.index("marker:0") < stack.index("line:0")
        )
        joined = [a for a in dots if below and _component(a) == "line:0"]
        for artist in joined:
            artist.set_marker("None")
        if marker and (joined or not dots):
            dot = _proxy({"marker": marker})
            dot.set_data([self.width / 2], [self.centre])
            add("marker:0", dot)

    def _restack(self, handlebox, placed: list) -> None:
        """这一格的图元按来源的图层次序叠（后画的在上）。"""
        stack = self.swatch.get("stack") or []
        children = handlebox.get_children()
        mine = [artist for _, artist in placed]
        start = len(children) - len(mine)
        ranked = sorted(
            placed, key=lambda item: stack.index(item[0]) if item[0] in stack else len(stack)
        )
        children[start:] = [artist for _, artist in ranked]

    def _extra_lines(self, handlebox, group: dict, index: int, follower) -> list:
        line = group["line"]
        look = _line_look(follower)
        built = self.as_built.setdefault(("line", index), look)
        want = {
            "color": _rgba(line["color"]),
            "linewidth": line["width"],
            "linestyle": _pattern(figaxes.dashes(line)),
        }
        made = []
        for stroke in group.get("strokes") or ():
            xs, ys = self._stroke(stroke)
            extra = Line2D(xs, ys, solid_capstyle="butt", dash_capstyle="butt")
            for name, value in want.items():
                now = look.get(name)
                _set_glyph(
                    extra,
                    name,
                    value if now is None else _blend(name, now, built[name], value),
                )
            _end_caps(extra, line)
            made.append(extra)
        return made

    def _style(self, artist, key, swatch: dict) -> None:
        if isinstance(artist, (Rectangle, FancyBboxPatch)):
            _end_caps(artist, (swatch.get("patch") or {}).get("edge"))
        else:
            _end_caps(artist, swatch.get("line"))
        if isinstance(artist, PathCollection):
            artist.update_scalarmappable()  # 按数值上色的，先让逐点颜色落到实处
        now = _glyph_props(artist)
        built = self.as_built.setdefault(key, now)
        goal = {
            name: _blend(name, now[name], built[name], value)
            for name, value in _wanted(artist, swatch).items()
            if name in now
        }
        changed = [name for name, value in goal.items() if not _same(now[name], value)]
        if not changed:
            return
        if isinstance(artist, PathCollection) and any(name in _COLOURS for name in changed):
            artist.set_array(None)  # 不撤掉的话，下次绘制又按系列的数值盖回来
        if artist.get_alpha() is not None and any(name in _COLOURS for name in changed):
            # 整个对象的透明度会盖掉逐项颜色里的：撤掉它，透明度写进每个颜色
            artist.set_alpha(None)
            goal = {**{n: now[n] for n in _COLOURS if n in now}, **goal}
        for name, value in goal.items():
            # 本来就一样的不写：写了会把「跟随示意线颜色」的自动值钉死，改色就改不到点上
            if not _same(_glyph_props(artist)[name], value):
                _set_glyph(artist, name, value)

    def _arrow_heads(self, arrow: dict, line: dict, shaft: Line2D | None) -> PathPatch:
        """键里线段两端的箭头，顶点按 R（grid）的算法：逐个写出来，不让 matplotlib 的箭头样式缩端点。"""
        xs, ys = self._stroke(self.swatch["strokes"][0])
        ends = np.column_stack([xs, ys])
        turn = np.radians(arrow["angle"])
        vertices, codes = [], []
        for tip, other in ((0, 1), (1, 0)):
            if arrow["ends"] not in ("both", ("first", "last")[tip]):
                continue
            back = np.arctan2(*(ends[other] - ends[tip])[::-1])
            wings = [
                ends[tip] + arrow["length"] * np.array([np.cos(back + a), np.sin(back + a)])
                for a in (turn, -turn)
            ]
            vertices += [wings[0], ends[tip], wings[1]]
            codes += [MPath.MOVETO, MPath.LINETO, MPath.LINETO]
            if arrow["closed"]:
                vertices.append(wings[0])
                codes.append(MPath.CLOSEPOLY)
        cap = line.get("cap") or "butt"
        # 箭头跟着键里那条线的颜色走（线跟着系列走）；填充本来就另给了颜色的不动
        colour = _rgba(line["color"]) if shaft is None else shaft.get_color()
        fill = arrow.get("fill")
        return PathPatch(
            MPath(vertices, codes),
            fc="none" if not fill else colour if fill == line["color"] else _rgba(fill),
            ec=colour,
            lw=line["width"],
            ls=figaxes.dashes(line),
            capstyle="projecting" if cap == "square" else cap,
            joinstyle={"mitre": "miter"}.get(line.get("join"), line.get("join") or "round"),
        )

    def _stroke(self, stroke) -> tuple[list, list]:
        x0, y0, x1, y1 = stroke
        bottom = self.centre - self.height / 2
        return [x0 * self.width, x1 * self.width], [
            bottom + y0 * self.height,
            bottom + y1 * self.height,
        ]

    def _place(self, artist, swatch: dict | None = None) -> None:
        if isinstance(artist, Line2D):
            x = np.asarray(artist.get_xdata(), float)
            y = np.asarray(artist.get_ydata(), float)
            if len(x) == 0:
                return
            strokes = self.swatch.get("strokes")
            if strokes and len(x) > 1 and artist.get_linestyle() not in ("None", "none", ""):
                xs, ys = self._stroke(strokes[0])
                # 带标记的线在示意里是三个点、只在中间那个画标记：中点要留着
                if len(x) == 3:
                    xs, ys = [xs[0], sum(xs) / 2, xs[1]], [ys[0], sum(ys) / 2, ys[1]]
                artist.set_data(xs, ys)
                return
            if len(x) > 1 and np.ptp(x) > 0:
                x = np.linspace(0.1 * self.width, 0.9 * self.width, len(x))
            else:
                x = np.full(len(x), self.width / 2)
            artist.set_data(x, y - (y.min() + y.max()) / 2 + self.centre)
        elif isinstance(artist, FancyBboxPatch):
            x, y, w, h = ((swatch or self.swatch).get("patch") or {}).get("box") or (0, 0, 1, 1)
            bottom = self.centre - self.height / 2 + y * self.height
            artist.set_bounds(x * self.width, bottom, w * self.width, h * self.height)
        elif isinstance(artist, Rectangle):
            x, y, w, h = ((swatch or self.swatch).get("patch") or {}).get("box") or (0, 0, 1, 1)
            # 从左上角顺时针描边：虚线的起点与来源一致
            top = self.centre - self.height / 2 + (y + h) * self.height
            artist.set_bounds(x * self.width, top, w * self.width, -h * self.height)
        elif isinstance(artist, PathCollection):
            artist.set_offsets([[self.width / 2, self.centre]])
        elif isinstance(artist, LineCollection):
            segments = [np.asarray(s, float) for s in artist.get_segments()]
            if segments:
                points = np.concatenate(segments)
                shift = (self.width / 2, self.centre) - (points.min(0) + points.max(0)) / 2
                artist.set_segments([s + shift for s in segments])


class _RecipeLegend(Legend):
    """在原生 Legend 上补三样它没有的版面量：键底色、标题落点、外框矩形。

    都挂在 `_init_legend_box` / 实例方法上，引擎改列数、藏条目时整体重建也还在；不往格子里
    添 artist——引擎会把「一格多个 artist」当成脚本自定义画法定格。
    """

    def __init__(
        self, parent, handles, labels, *, key_box, leading=0.0, title_leading=0.0, **kwargs
    ):
        self._key_box = key_box
        self._title_fit = kwargs.pop("title_fit", (None, None))  # 公式标题在来源里的总宽与画法
        # 条目文字、标题的多行行距 ÷ 字号；没有多行文字时是 0
        self._leading, self._title_leading = leading, title_leading
        self._title_shift = (0.0, 0.0)
        self._pins: list = []
        self._size0 = None  # 建图时的条目字号
        self._built = None  # 建图时各块的大小与锚法，改字号时按差额让位
        self._title_left = 0.0  # 这一帧横排标题加宽了多少（pt），外框要跟着
        self._frame_extra = (0.0, 0.0, 0.0)
        super().__init__(parent, handles, labels, **kwargs)

    def set_title(self, title, prop=None):
        super().set_title(title, prop=prop)
        heading = self.get_title()
        # 同一个文字对象只接一次：接两遍会伸缩两次
        if heading.get_text() and not hasattr(heading, "_tavotto_runs"):
            figaxes.fit_width(heading, *self._title_fit)

    def get_legend_handler(self, legend_handler_map, orig_handle):
        # 没跟随系列的条目，引擎重建时给的是示意的副本：按实例登记查不到，看它自带的
        own = getattr(orig_handle, "_recipe_handler", None)
        return own or Legend.get_legend_handler(legend_handler_map, orig_handle)

    def _init_legend_box(self, handles, labels, markerfirst=True):
        # 原生图例的键框与间距按字号的倍数给；来源的键是固定大小，改条目字号不许跟着撑开
        if self._size0 is None:
            self._size0 = self._fontsize
        names = ("handlelength", "handleheight", "handletextpad", "labelspacing", "columnspacing")
        plain = {name: getattr(self, name) for name in names}
        for name, value in plain.items():
            setattr(self, name, value * self._size0 / self._fontsize)
        super()._init_legend_box(handles, labels, markerfirst)
        for name, value in plain.items():
            setattr(self, name, value)
        width, height, centre, colour, border = self._key_box
        items = [i for c in self._legend_handle_box.get_children() for i in c.get_children()]
        known = self.get_legend_handler_map()
        # 多行条目把这一行的键格撑高了多少（pt）：记在条目自己的画法上，藏条目重建后也对得上
        grows = [getattr(self.get_legend_handler(known, h), "grow", 0.0) for h in handles]
        if colour is not None or border:
            for item, grow in zip(items, grows):
                handlebox = item.get_children()[0]
                box = getattr(handlebox, "recipe_box", (width, height + grow, centre))
                _paint_key(handlebox, box, colour, border)
        self.shift_title(*self._title_shift)
        heading = self._legend_title_box._text  # noqa: SLF001
        figaxes.set_line_gap(heading, self._title_leading * heading.get_fontsize())
        _pin_line(self._legend_title_box)
        for item, grow, handle in zip(items, grows, handles):
            area = item.get_children()[1]
            handler = self.get_legend_handler(known, handle)
            # 单独改过字样的条目先换上自己的字再匀宽：匀宽认字样，事后换字就不补距了
            if look := getattr(handler, "look", None):
                area._text.set_fontproperties(_font(look))  # noqa: SLF001
            figaxes.fit_width(area._text, *getattr(handler, "math_fit", (None, None)))  # noqa: SLF001
            if self._leading:
                figaxes.set_line_gap(area._text, self._leading * area._text.get_fontsize())  # noqa: SLF001
            _pin_line(
                area,
                self._leading,
                grow,
                getattr(handler, "rise", 0.0),
                getattr(handler, "built", None),
            )
        columns = self._legend_handle_box.get_children()
        if len(columns) == len(self._pins):
            for column, pin in zip(columns, self._pins):
                _pin_width(column, *pin)

    def pin_columns(self, pins: list) -> None:
        """每列 `(建图时的自然宽, 要占的宽)`（pt）：列的落点按来源量到的给，不跟着字宽累加。"""
        self._pins = pins

    def shift_title(self, dx: float, dy: float) -> None:
        self._title_shift = (dx, dy)
        self._place_title(0.0, 0.0)

    def _place_title(self, more_x: float, more_y: float) -> None:
        dx, dy = self._title_shift[0] + more_x, self._title_shift[1] + more_y
        box = self._legend_title_box
        box._text.set_transform(  # noqa: SLF001 — TextArea 没有挪字的公开接口
            box.offset_transform
            + box._baseline_transform  # noqa: SLF001
            + ScaledTranslation(dx / 72, dy / 72, self.get_figure(root=True).dpi_scale_trans)
        )

    def _sizes(self, renderer) -> np.ndarray:
        """`(标题字宽, 标题行高, 键区宽, 键区高)`（pt）。"""
        unit = renderer.points_to_pixels(1.0)
        keys = self._legend_handle_box.get_bbox(renderer)
        title = self.get_title()
        if not title.get_text():
            return np.array([0, 0, keys.width, keys.height]) / unit
        line = self._legend_title_box.get_bbox(renderer).height
        # 标题字宽按轮廓量、与 dpi 无关：改一档字号（不到 1 pt 的加宽）也要让位
        width = max(
            text_to_path.get_text_width_height_descent(
                part, title.get_fontproperties(), "$" in part
            )[0]
            for part in title.get_text().split("\n")
        )
        return np.array([width, line / unit, keys.width / unit, keys.height / unit])

    def remember(self, renderer, title_left: bool, anchor: tuple) -> None:
        """记下建图时的样子：`anchor` 是图例里不动的那一点（0 / .5 / 1，左→右、下→上）。"""
        placed = self.get_bbox_to_anchor().bounds
        scale = renderer.points_to_pixels(1.0)
        self._built = (
            self._sizes(renderer),
            title_left,
            anchor,
            self._loc,
            np.array(placed) / scale,
        )

    def _findoffset(self, width, height, xdescent, ydescent, renderer):
        x, y = super()._findoffset(width, height, xdescent, ydescent, renderer)
        if self._built is None:
            return x, y
        sizes, title_left, (ax, ay), loc, placed = self._built
        unit = renderer.points_to_pixels(1.0)
        now = self._sizes(renderer)
        # 键区的字宽随 dpi 取整：这么小的差不是改出来的，没改过的图要一个像素都不动
        slack = np.array([0.01, 0.01, _HINTING_SLACK, 0.01])
        grown = np.where(np.abs(now - sizes) > slack, now - sizes, 0.0)
        title_w, title_h, keys_w, keys_h = grown
        # 被用户拖走过：左上角是他放的地方
        moved = self._loc != loc or not np.allclose(
            np.array(self.get_bbox_to_anchor().bounds) / unit, placed, atol=0.5
        )
        if moved:
            ax, ay = 0.0, 1.0
        wide = max(sizes[0] + title_w, sizes[2] + keys_w) - max(sizes[0], sizes[2])
        if title_left:
            # 标题在键的左边：版面引擎仍按「标题在上」排，键右移、上提，标题与键区对中
            total_w, total_h = title_w + keys_w, keys_h
            move_x, move_y = -ax * total_w + title_w, (1 - ay) * total_h + title_h
            self._place_title(-title_w, -(keys_h + title_h) / 2)
            self._frame_extra = (title_w, total_w - wide, title_h)
        else:
            total_w, total_h = wide, title_h + keys_h
            move_x, move_y = -ax * total_w, (1 - ay) * total_h
            self._place_title(0.0, 0.0)
            self._frame_extra = (0.0, 0.0, 0.0)
        return x + move_x * unit, y + move_y * unit

    def pin_frame(self, margins) -> None:
        """外框相对内容盒的四边外扩（左下右上，pt）。"""
        patch = self.legendPatch
        figure = self.get_figure(root=True)
        plain = type(patch).set_bounds

        def set_bounds(*bounds):
            x, y, w, h = bounds[0] if len(bounds) == 1 else bounds
            left, bottom, right, top = (m * figure.dpi / 72 for m in margins)
            shift, wider, lower = (v * figure.dpi / 72 for v in self._frame_extra)
            x, w, h = x - shift, w + wider, h - lower
            plain(patch, x - left, y - bottom, w + left + right, h + bottom + top)

        patch.set_bounds = set_bounds


def _pin_line(
    area, leading: float = 0.0, grow: float = 0.0, rise: float = 0.0, built: float | None = None
) -> None:
    """文字占的高只按正文字体算：中文等后备字体的行高更大，会把行距撑开，与来源量到的
    对不上。字照旧画在基线上，这里只改它向版面报的高度。

    多行条目（`leading` 是行距 ÷ 字号）整段绕单行的位置居中，这一行上下各撑开 `grow` 的一半。
    `rise` 是这一项的基线比同一行的常规位置高多少（pt）：公式按墨迹居中，基线随内容走，键格不动。
    `built` 是建图时这一项的字号：改字号后行高不变（来源的键格是固定大小），字仍按大写字母半高对键。
    """
    plain = area.get_bbox

    def get_bbox(renderer):
        box = plain(renderer)  # 同时摆好基线
        text = area._text  # noqa: SLF001 — TextArea 没有公开的取字接口
        extra = text.get_text().count("\n")
        if extra and not leading:
            return box
        # 按字形轮廓量、不按像素量：Agg 的字高随 dpi 取整，行距会跟着导出分辨率漂
        unit = renderer.points_to_pixels(1.0)
        prop, raised = text._fontproperties, rise  # noqa: SLF001
        if built is not None and abs(text.get_fontsize() - built) > 1e-6:
            prop = prop.copy()
            prop.set_size(built)
            _, tall, below = text_to_path.get_text_width_height_descent("H", prop, False)
            raised -= (tall - below) / built * (text.get_fontsize() - built) / 2
        _, height, descent = (
            unit * value
            for value in text_to_path.get_text_width_height_descent(
                "lp",
                prop,
                False,
            )
        )
        drop = extra * leading * text.get_fontsize() * unit / 2
        if drop or raised:
            area._baseline_transform.clear().translate(0, raised * unit - drop)  # noqa: SLF001
        wide = grow * unit
        return Bbox.from_bounds(box.x0, -descent - wide / 2, box.width, height + wide)

    area.get_bbox = get_bbox


def _pin_width(column, built: float, wanted: float) -> None:
    plain = column.get_bbox

    def get_bbox(renderer):
        box = plain(renderer)
        unit = renderer.points_to_pixels(1.0)
        natural = box.width / unit
        # 字或字号改过：保留原来的差额，让列跟着内容走
        width = wanted if abs(natural - built) <= _HINTING_SLACK else natural + wanted - built
        return Bbox.from_bounds(box.x0, box.y0, width * unit, box.height)

    column.get_bbox = get_bbox


def _paint_key(handlebox, box, colour, border) -> None:
    width, height, centre = box
    plain = type(handlebox).draw

    def draw(renderer):
        # DrawingArea 在自己的 draw 里才按当前 dpi 设缩放；先画底色就得先设一次
        handlebox.dpi_transform.clear()
        handlebox.dpi_transform.scale(renderer.points_to_pixels(1.0))
        ground = Rectangle((0, centre - height / 2), width, height, fc=colour or "none", lw=0)
        if border:
            figaxes.stroke_patch(ground, border)
            ground.set_joinstyle(
                {"mitre": "miter"}.get(border.get("join"), border.get("join") or "round")
            )
        ground.set_transform(handlebox.get_transform())
        ground.set_figure(handlebox.get_figure(root=False))
        ground.draw(renderer)
        plain(handlebox, renderer)

    handlebox.draw = draw


def _member(drawn):
    """`figmarks.draw` 的返回值里拿得去做图例示意的那个对象。"""
    if isinstance(drawn, dict):
        return next((m for m in map(_member, drawn.values()) if m is not None), None)
    if isinstance(drawn, list):
        return _member(drawn[0]) if drawn else None
    # 带箭头的线段是逐条的箭头块，缺省示意会画成色块：按没有系列算，照来源的键画
    if not isinstance(drawn, (Artist, tuple)) or isinstance(drawn, FancyArrowPatch):
        return None
    handler = Legend.get_legend_handler(Legend.get_default_handler_map(), drawn)
    return None if handler is None else drawn


def _matching(keys: dict, marks: list) -> list:
    """图例条目与系列按「美学 → 文字」对：两边都有的美学全部相等才算。只比显示文字会让
    两个图例里同样的字（颜色和形状都叫 0 / 1）串到别的系列上。"""
    out = []
    for mark in marks:
        own = mark.get("keys") or {}
        shared = keys.keys() & own.keys()
        if shared and all(own[a] == keys[a] for a in shared):
            out.append(mark)
    return out


def _layer(mark: dict):
    """系列来自第几层（标识是 `m层-p面板-…`）；认不出的当同一层。"""
    found = re.match(r"m(\d+)-", str(mark.get("id")))
    return found and found[1]


def _several_series(marks: list) -> bool:
    """同一层同一画法里不止一个系列：分面里同一组每个面板一份、两层画法相同，都不算。"""
    seen: dict = {}
    for mark in marks:
        identity = tuple(sorted(mark["keys"].items()))
        identities, panels = seen.setdefault((mark["kind"], _layer(mark)), (set(), []))
        identities.add(identity)
        panels.append(mark.get("panel"))
    return any(len(i) > 1 or len(p) != len(set(p)) for i, p in seen.values())


def _entry_members(entry: dict, marks: list, drawn: dict) -> tuple[list, int]:
    # 没有键的条目（大小图例等）不对应任何系列
    found = _matching(entry.get("keys") or {}, marks)
    # 来源那一格画了什么，示意里就放什么（例如键里只有色块时不带误差棒）
    needs = {"line": "line", "errorbars": "line", "points": "marker"}
    needs.update(dict.fromkeys(("bars", "band", "boxes", "violins", "polygons"), "patch"))
    swatch = entry.get("swatch") or {}
    found = [m for m in found if m["kind"] not in needs or swatch.get(needs[m["kind"]])]
    # 有折线或色块时示意由它们代表；误差棒的线照量到的样子另补，跟着误差棒变（见 `_bars_of`）
    if {m["kind"] for m in found} & {"line", "bars", "band", "boxes", "violins", "polygons"}:
        found = [m for m in found if m["kind"] != "errorbars"]
    # 一项管着好几个系列：跟谁都不对，用示意图元
    if _several_series(found):
        return [], 0
    members, kinds = [], []
    for mark in found:
        art = _member(drawn.get(mark["id"]))
        # 分面里同一组在每个面板各有一份，示意只取第一份
        if art is not None and mark["kind"] not in kinds:
            members.append(art)
            kinds.append(mark["kind"])
    if not members:
        return [], 0
    rank = [_PRIMARY.index(k) if k in _PRIMARY else len(_PRIMARY) for k in kinds]
    return members, rank.index(min(rank))


def _followers(entry: dict, marks: list, drawn: dict) -> tuple[list, list]:
    """首层之外的线层（含误差棒）与点层各是哪个对象，按图层次序。"""
    found = _matching(entry.get("keys") or {}, marks)
    if not found or _several_series(found):
        return [], []
    # 分面里每个面板一份，只取一个面板的
    found = [m for m in found if m.get("panel") == found[0].get("panel")]

    def of(*kinds):
        return [a for m in found if m["kind"] in kinds and (a := _member(drawn.get(m["id"])))]

    lines = of("line")[1:] + of("errorbars")
    return lines, of("points")[1:]


def _proxy(swatch: dict):
    """图上没有对应系列的条目（大小图例等）：按来源那一格造一个示意对象。"""
    line, marker, patch = swatch.get("line"), swatch.get("marker"), swatch.get("patch")
    if patch and not marker:
        edge = patch.get("edge")
        rounded = patch.get("radius")
        box = (FancyBboxPatch if rounded else Rectangle)(
            (0, 0),
            1,
            1,
            **({"boxstyle": f"round,pad=0,rounding_size={rounded}"} if rounded else {}),
            fc=_rgba(patch.get("face")),
            ec=_rgba(edge["color"] if edge else None),
            lw=edge["width"] if edge else 0,
            ls=figaxes.dashes(edge) if edge else "-",
        )
        _end_caps(box, edge)
        return box
    proxy = Line2D([], [], linestyle="none")
    if line:
        proxy.set(
            color=_rgba(line["color"]), linewidth=line["width"], linestyle=figaxes.dashes(line)
        )
    if marker:
        shape, factor, fillable = figmarks._marker(marker["marker"])  # noqa: SLF001
        face, edge = marker.get("face") if fillable else None, marker.get("edge")
        proxy.set(
            marker=shape, markersize=marker["size"] * factor, markeredgewidth=marker["edge_width"]
        )
        if face is not None and face == edge:
            # 实心点：面与边都跟着 `color` 走，改示意颜色才改得到
            proxy.set(color=_rgba(face), markerfacecolor="auto", markeredgecolor="auto")
        else:
            proxy.set(
                markerfacecolor="none" if face is None else _rgba(face), markeredgecolor=_rgba(edge)
            )
    _end_caps(proxy, line)
    if marker:
        figmarks.round_marker(proxy)
    return proxy


def _label_points(leg, renderer, scale) -> np.ndarray:
    """每一项标签的左端与基线（pt）。"""
    out = []
    for text in leg.get_texts():
        box = text.get_window_extent(renderer)
        _, y = text.get_transform().transform(text.get_position())
        out.append((box.x0 / scale, y / scale))
    return np.array(out)


def _respace(leg, handles, labels) -> None:
    """间距改过之后原样重排一次（与引擎的 `rebuild_legend` 同一条路）。"""
    old = leg.get_title()
    words, font, colour = old.get_text(), old.get_fontproperties().copy(), old.get_color()
    looks = [(t.get_color(), t.get_fontproperties().copy()) for t in leg.get_texts()]
    leg._init_legend_box(handles, labels)  # noqa: SLF001
    leg._legend_box.set_offset(leg._findoffset)  # noqa: SLF001
    # 没有标题也要设一次：重排出来的空标题框默认可见、占高度，引擎重建时会藏掉它，版面就对不上
    leg.set_title(words, prop=font)
    leg.get_title().set_color(colour)
    for text, (colour, font) in zip(leg.get_texts(), looks):
        text.set_color(colour)
        text.set_fontproperties(font)


def _anchor_point(recipe: dict, rect: list) -> tuple:
    """字变大时图例不动的那一点：贴着面板外侧的贴原来那一边，其余居中；图内的按靠哪个角。"""
    x, y, w, h = rect
    boxes = np.array([p["rect"] for p in recipe.get("panels") or []], float)
    if not len(boxes):
        return 0.5, 0.5
    left, bottom = boxes[:, :2].min(axis=0)
    right, top = (boxes[:, :2] + boxes[:, 2:]).max(axis=0)
    if x >= right:
        return 0.0, 0.5
    if x + w <= left:
        return 1.0, 0.5
    if y >= top:
        return 0.5, 0.0
    if y + h <= bottom:
        return 0.5, 1.0

    def third(at: float, room: float) -> float:
        return min(max(round(2 * at / room), 0), 2) / 2 if room > 0 else 0.5

    return third(x - left, right - left - w), third(y - bottom, top - bottom - h)


def _add_legend(fig, recipe: dict, spec: dict, drawn: dict) -> None:
    width, height = recipe["size"]
    # matplotlib 按列填：条目换成「逐列、列内自上而下」的顺序
    xs = sorted({round(e["label_at"][0], 1) for e in spec["entries"]})
    entries = sorted(
        spec["entries"], key=lambda e: (xs.index(round(e["label_at"][0], 1)), -e["label_at"][1])
    )
    style = spec["entry_text"]
    size = style["size"]
    key_w, key_h = spec["key_size"]
    first = entries[0]
    gap = style.get("line_gap") or 0

    def _middle(entry) -> float:
        """键格中心比这一项（换成单行时）的基线高多少。"""
        extra = str(entry.get("label") or "").count("\n")
        return entry["key_at"][1] - entry["label_at"][1] - extra * gap / 2

    centre = _middle(first)
    pad = (first["label_at"][0] - first["key_at"][0] - first.get("size", (key_w,))[0] / 2) / size

    handles, labels, handler_map, sources = [], [], {}, []
    for entry in entries:
        members, primary = _entry_members(entry, recipe["marks"], drawn)
        sources.append(members[primary] if members else None)
        if not members:
            members, primary = [_proxy(entry["swatch"])], 0
        handle = members[primary]
        handler_map[handle] = _EntryHandler(
            members,
            primary,
            entry["swatch"],
            (*entry.get("size", (key_w, key_h)), centre),
            *_followers(entry, recipe["marks"], drawn),
            own_size="size" in entry,
        )
        handler_map[handle].grow = (entry.get("key_height") or key_h) - key_h
        rise = centre - _middle(entry)
        handler_map[handle].rise = rise if abs(rise) > 0.05 else 0.0
        handler_map[handle].math_fit = (entry.get("math_width"), entry.get("math_drawn"))
        handler_map[handle].look = entry.get("entry_text")
        handler_map[handle].built = entry.get("entry_text", style)["size"]
        handles.append(handle)
        labels.append(_words(entry))

    title = spec.get("title")
    background, border = spec.get("background"), spec.get("border")
    key_colour, key_border = spec.get("key_background"), spec.get("key_border")
    leg = _RecipeLegend(
        fig,
        handles,
        labels,
        key_box=(
            key_w,
            key_h,
            centre,
            None if key_colour is None else _rgba(key_colour),
            key_border,
        ),
        leading=gap / size,
        title_leading=(title.get("line_gap") or 0) / title["size"] if title else 0.0,
        handler_map=handler_map,
        prop=_font(style),
        labelcolor=_rgba(style.get("color")),
        title=_words(title) if title else None,
        title_fit=(title.get("math_width"), title.get("math_drawn")) if title else (None, None),
        title_fontproperties=_font(title) if title else None,
        alignment="left",
        ncols=len(xs),
        numpoints=1,
        scatterpoints=1,
        markerscale=1,
        scatteryoffsets=[0.5],
        handlelength=key_w / size,
        handleheight=0.7,
        handletextpad=pad,
        labelspacing=0.0,
        columnspacing=0.0,
        borderpad=0.0,
        borderaxespad=0.0,
        loc="upper left",
        bbox_to_anchor=(0.0, 1.0),
        bbox_transform=fig.transFigure,
        frameon=background is not None or border is not None,
        fancybox=False,
        facecolor=_rgba(background),
        edgecolor=_rgba(border["color"] if border else None),
    )
    # 每一项跟哪个系列由配方说了算（没有就是 None）：引擎认它，不再按样子和名字猜
    leg._tavotto_entry_sources = sources  # noqa: SLF001
    leg.legendPatch.set_alpha(None)
    leg.legendPatch.set_linewidth(border["width"] if border else 0)
    for text, entry in zip(leg.get_texts(), entries):
        own = entry.get("entry_text")
        if own:
            text.set_fontproperties(_font(own))
            text.set_color(_rgba(own.get("color")))
    if title:
        leg.get_title().set_color(_rgba(title.get("color")))
    leg._remove_method = fig.legends.remove  # noqa: SLF001 — 与 `Figure.legend` 同样的登记
    fig.legends.append(leg)

    targets = np.array([e["label_at"] for e in entries], float)
    with _measuring(fig) as (renderer, scale):
        leg.draw(renderer)
        found = _label_points(leg, renderer, scale)
        column = [xs.index(round(x, 1)) for x, _ in targets]
        # 行距看同列相邻两项的基线差，列距看各列首项的左端差
        pairs = [(i, i + 1) for i in range(len(entries) - 1) if column[i] == column[i + 1]]
        if pairs:
            want, got = (np.mean([p[a, 1] - p[b, 1] for a, b in pairs]) for p in (targets, found))
            leg.labelspacing = float(want - got) / size
        if len(xs) > 1:
            heads = [column.index(c) for c in range(len(xs))]
            want, got = (np.diff(p[heads, 0]).mean() for p in (targets, found))
            leg.columnspacing = float(want - got) / size
        _respace(leg, handles, labels)
        leg.draw(renderer)
        # 逐列钉住：第 i 列占的宽 = 来源相邻两列首项的距离 − 列间距；末列钉在自然宽上
        natural = [
            c.get_bbox(renderer).width / scale
            for c in leg._legend_handle_box.get_children()  # noqa: SLF001
        ]
        # 列的起点 = 标签左端往左一个键格（各列键宽可以不同）和固定的空隙
        heads = [
            targets[i, 0] - entries[i].get("size", (key_w,))[0]
            for i in (column.index(c) for c in range(len(xs)))
        ]
        sep = leg.columnspacing * size
        wanted = [*(np.diff(heads) - sep).tolist(), natural[-1]]
        leg.pin_columns(list(zip(natural, wanted)))
        _respace(leg, handles, labels)
        leg.draw(renderer)
        dx, dy = (targets - _label_points(leg, renderer, scale)).mean(axis=0)
        leg.set_bbox_to_anchor((dx / width, 1 + dy / height), fig.transFigure)
        leg.draw(renderer)
        # 某一项字号不同时行高也跟着不同，同样只有一个行距可调
        odd = any(e.get("entry_text", style)["size"] != size for e in entries)
        if gap or odd:
            # 行高各不相同，整列只有一个行距可调：对不上来源的排法就不画
            off = np.abs(targets - _label_points(leg, renderer, scale)).max()
            if off > _TEXT_SLACK:
                raise figrecipe.RecipeError("legend: rows of different heights")
        if title:
            text = leg.get_title()
            _, y = text.get_transform().transform(text.get_position())
            box = text.get_window_extent(renderer)
            share = {"left": 0.0, "center": 0.5, "right": 1.0}[title.get("ha", "left")]
            left = (box.x0 + share * box.width) / scale
            leg.shift_title(title["x"] - left, title["y"] - y / scale)
            leg.draw(renderer)
        inner = leg._legend_box.get_window_extent(renderer)  # noqa: SLF001
        x, y, w, h = spec["rect"]
        leg.pin_frame(
            (
                inner.x0 / scale - x,
                inner.y0 / scale - y,
                x + w - inner.x1 / scale,
                y + h - inner.y1 / scale,
            )
        )
        words = leg.get_title()
        leftmost = min(e["key_at"][0] for e in entries) - key_w / 2
        beside = bool(title) and (
            title["x"]
            + words.get_window_extent(renderer).width
            / scale
            * (1 - {"left": 0.0, "center": 0.5, "right": 1.0}[title.get("ha", "left")])
            <= leftmost + _HINTING_SLACK
        )
        leg.remember(renderer, beside, _anchor_point(recipe, spec["rect"]))


# ---- 色条 -------------------------------------------------------------------


def _colormap(spec: dict):
    positions = [float(p) for p, _ in spec["cmap"]]
    colours = [_rgba(c) for _, c in spec["cmap"]]
    if spec["scale_type"] == "boundary":
        # 分段色表：每段两个同色端点
        return mcolors.ListedColormap(colours[::2], name="recipe")
    positions = [float(p) for p in np.clip(np.maximum.accumulate(positions), 0, 1)]
    if positions[0] > 0:
        positions, colours = [0.0, *positions], [colours[0], *colours]
    if positions[-1] < 1:
        positions, colours = [*positions, 1.0], [*colours, colours[-1]]
    return mcolors.LinearSegmentedColormap.from_list(
        "recipe", list(zip(positions, colours)), N=max(256, len(colours))
    )


def _norm(spec: dict, cmap):
    low, high = spec["limits"]
    if spec["scale_type"] == "boundary":
        return mcolors.BoundaryNorm(spec["boundaries"], cmap.N)
    if spec["scale_type"] == "log":
        return mcolors.LogNorm(low, high)
    return mcolors.Normalize(low, high)


def _keep_both_sides(bar) -> None:
    """刻度线两侧都画。matplotlib 每次重画色条（换色图、改范围、翻方向）都把刻度收回标签那
    一侧，所以挂在它的重画上。"""
    plain = bar._draw_all  # noqa: SLF001

    def draw_all():
        plain()
        if bar.orientation == "vertical":
            bar.ax.tick_params(axis="y", left=True, right=True)
        else:
            bar.ax.tick_params(axis="x", bottom=True, top=True)

    bar._draw_all = draw_all  # noqa: SLF001
    draw_all()


def _keep_reversed(bar) -> None:
    """色带倒着放（颜色与数值的对应不变）。matplotlib 每次重画色条都把轴范围正过来，所以挂在它的重画上。"""
    plain = bar._draw_all  # noqa: SLF001

    def draw_all():
        plain()
        vertical = bar.orientation == "vertical"
        if not (bar.ax.yaxis_inverted() if vertical else bar.ax.xaxis_inverted()):
            (bar.ax.invert_yaxis if vertical else bar.ax.invert_xaxis)()

    bar._draw_all = draw_all  # noqa: SLF001
    draw_all()


def _keep_opaque(bar) -> None:
    """色条不随系列变半透明：matplotlib 每次重画色条都从系列取 alpha。"""
    plain = bar._draw_all  # noqa: SLF001

    def draw_all():
        bar.alpha = 1
        plain()

    bar._draw_all = draw_all  # noqa: SLF001
    draw_all()


def _keep_ticks(bar, positions: list, labels: list) -> None:
    """刻度位置与文字是来源给的。记在色条自己的 locator / formatter 上（色条重画按它们复位）；
    引擎翻方向时会整套换掉，norm 还是原来那个就换完照旧放回去。"""
    norm = bar.norm
    plain = bar._reset_locator_formatter_scale  # noqa: SLF001

    def pin():
        if bar.norm is norm:
            bar.locator = FixedLocator(positions)
            bar.formatter = FixedFormatter(labels)
        bar.minorlocator = NullLocator()

    def reset():
        plain()
        pin()

    bar._reset_locator_formatter_scale = reset  # noqa: SLF001
    pin()
    bar.update_ticks()


def _scale_members(spec: dict, marks: list, drawn: dict) -> list:
    """声明了同一个色阶名、带数值的系列。"""
    name = spec.get("scale")
    arts = (drawn.get(m["id"]) for m in marks if name and m.get("scale") == name)
    return [a for a in arts if isinstance(a, ScalarMappable) and a.get_array() is not None]


def _add_colorbar(fig, recipe: dict, spec: dict, drawn: dict) -> None:
    width, height = recipe["size"]
    x, y, w, h = spec["rect"]
    vertical = spec["orient"] == "vertical"
    cax = fig.add_axes((x / width, y / height, w / width, h / height))
    mapped = _scale_members(spec, recipe["marks"], drawn)
    if mapped and spec["scale_type"] == "linear":
        # 图上的颜色是系列说了算：色条照抄它的色图与 norm
        cmap, norm = mapped[0].get_cmap(), mapped[0].norm
    else:
        cmap = _colormap(spec)
        norm = _norm(spec, cmap)
    # 受同一色阶控制的系列与色条共用色图与 norm 对象：引擎据此认成一个色阶
    for art in mapped:
        art.set_cmap(cmap)
        art.set_norm(norm)
    bar = fig.colorbar(
        mapped[0] if mapped else ScalarMappable(norm=norm, cmap=cmap),
        cax=cax,
        orientation=spec["orient"],
        spacing="proportional" if spec["scale_type"] == "boundary" else "uniform",
    )
    _keep_opaque(bar)
    ticks = spec["ticks"]
    _keep_ticks(bar, [t["at"] for t in ticks], [_words(t) for t in ticks])
    axis = "y" if vertical else "x"
    text, tick = spec.get("tick_text"), spec.get("tick")
    params = {
        "direction": "in",
        "length": tick["length"] if tick else 0,
        "width": tick["width"] if tick else 0,
        "color": _rgba(tick["color"] if tick else None),
    }
    if text:
        params.update(
            labelsize=text["size"],
            labelcolor=_rgba(text["color"]),
            labelfontfamily=figaxes.font_chain(text.get("family")),
        )
    cax.tick_params(axis=axis, which="major", **params)
    if tick and tick.get("both"):
        _keep_both_sides(bar)
    border = spec.get("border")
    bar.outline.set_visible(border is not None)
    if border:
        bar.outline.set_edgecolor(_rgba(border["color"]))
        bar.outline.set_linewidth(border["width"])

    if text:
        face = {
            name: text[key]
            for name, key in (("fontweight", "weight"), ("fontstyle", "style"))
            if text.get(key, "normal") != "normal"
        }
        first = _words(ticks[0]).split("\n")[0] if ticks else ""
        off = figaxes.cap_middle_off(text, text.get("family"), first) if vertical else 0
        long_axis = cax.yaxis if vertical else cax.xaxis
        figaxes.persist_line_gap(long_axis, text.get("line_gap"), text["size"], off, **face)
    if text and ticks:
        # pad 量到来源的落点：matplotlib 按字的左沿 / 行顶摆，来源给的是左端 / 基线
        long_axis = cax.yaxis if vertical else cax.xaxis
        with _measuring(fig) as (renderer, scale):
            cax.tick_params(axis=axis, pad=0)
            long_axis.get_tightbbox(renderer)
            label = long_axis.get_majorticklabels()[0]
            box = label.get_window_extent(renderer)
            if vertical:
                pad = text["anchor"] - box.x0 / scale
            else:
                descent = renderer.get_text_width_height_descent(
                    "lp", label.get_fontproperties(), False
                )[2]
                low = box.y0 + descent
                if text.get("line_gap"):
                    low = figaxes.last_baseline(label, renderer)
                pad = low / scale - text["anchor"]
        cax.tick_params(axis=axis, pad=float(pad))

    title = spec.get("title")
    if title:
        artist = cax.set_title(_words(title), loc=title["ha"], y=(title["y"] - y) / h, pad=0)
        _dress(artist, title)
        artist.set_x((title["x"] - x) / w)
        figaxes.set_line_gap(artist, title.get("line_gap"))
        figaxes.fit_width(artist, title.get("math_width"), title.get("math_drawn"))
    if spec.get("reverse"):
        _keep_reversed(bar)


def add_guides(fig, axes: dict, recipe: dict, drawn: dict) -> None:
    for spec in recipe["guides"]:
        if spec["kind"] == "colorbar":
            _add_colorbar(fig, recipe, spec, drawn)
        else:
            _add_legend(fig, recipe, spec, drawn)


def add_texts(fig, axes: dict, recipe: dict) -> None:
    width, height = recipe["size"]
    # 只有一个面板时标题归它：引擎才报 role=title，样式与分层检查认得。分面图没有唯一归属
    owner = next(iter(axes.values())) if len(axes) == 1 else None
    for spec in recipe["texts"]:
        x, y = spec["x"] / width, spec["y"] / height
        if spec["role"] != "title":
            text = fig.text(x, y, _words(spec))
        elif owner is None:
            text = fig.suptitle(_words(spec), x=x, y=y)
        else:
            text = _panel_title(fig, owner, spec, x, y)
        _dress(text, spec)
        figaxes.set_line_gap(text, spec.get("line_gap"))
        figaxes.fit_width(text, spec.get("math_width"), spec.get("math_drawn"))


def _panel_title(fig, ax, spec: dict, x: float, y: float):
    """坐标轴自己的标题，落在整图分数 (x, y) 上。给了 y，matplotlib 就不再自动避让。"""
    # 极坐标等固定长宽比的坐标轴画图时才收窄方框，换算前先收好
    ax.apply_aspect()
    ax_x, ax_y = ax.transAxes.inverted().transform(fig.transFigure.transform((x, y)))
    loc = spec.get("ha", "left")
    text = ax.set_title(_words(spec), loc=loc, y=float(ax_y), pad=0)
    text.set_x(float(ax_x))
    return text
