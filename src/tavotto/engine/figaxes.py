"""配方 `panels` 的画法：轴框、坐标、刻度、网格、分面条、副轴、极坐标。

全部落在 matplotlib 原生对象上，引擎的 override 才接得住。刻度对齐这类「新建的刻度也要沿用」的
样式挂在实例方法上（`functools.partial` 到模块级函数，图仍可 pickle）：locator 一换刻度对象就
重建，只改现有对象的话，用户一改刻度间隔样式就丢了。
"""

from __future__ import annotations

import datetime
import functools
import math
import os
import re
import statistics

import matplotlib as mpl
import matplotlib.dates as mdates
import matplotlib.scale as mscale
import matplotlib.ticker as mticker
import numpy as np
from matplotlib import _mathtext as mathtext_parser, font_manager
from matplotlib.backends.backend_agg import FigureCanvasAgg, RendererAgg
from matplotlib.colors import to_rgba
from matplotlib.figure import Figure
from matplotlib.font_manager import FontProperties
from matplotlib.markers import MarkerStyle
from matplotlib.patches import BoxStyle, Rectangle
from matplotlib.path import Path
from matplotlib.patheffects import Normal, Stroke
from matplotlib.text import Text
from matplotlib.textpath import TextPath
from matplotlib.transforms import Bbox, IdentityTransform, ScaledTranslation

import figrecipe
import mixedtext
import overrides

_SIDES = {"x": ("bottom", "top"), "y": ("left", "right")}
# 配方的线端头 → matplotlib 的名字
_CAPS = {"butt": "butt", "square": "projecting", "round": "round"}


def font_chain(family):
    """配方点名的字体 + 引擎的回退尾巴（中日韩等）。建图时就挂上：量字与渲染用同一套字体，
    否则之后 instrument 才补上的中文字体会让按旧宽高算好的锚点、pad 与列距全部走样。"""
    return overrides._family_chain(family or mpl.rcParams["font.family"])  # noqa: SLF001


def stroke_patch(patch, line) -> None:
    """给矩形底色块描边（背景自带的边线，在网格与数据之下）。"""
    if not line or not line.get("color"):
        return
    patch.set_edgecolor(line["color"])
    patch.set_linewidth(line["width"])
    # 整图底板默认关抗锯齿，Agg 那时把虚线段长取整（位图导出与画布预览都走 Agg）
    patch.set_antialiased(True)
    if line.get("dash"):
        # 配方的矩形虚线从左上角顺时针走，matplotlib 的从左下角逆时针走：高取负就是同一条路径
        x, y = patch.get_xy()
        w, h = patch.get_width(), patch.get_height()
        if h > 0:
            patch.set_bounds(x, y + h, w, -h)
    patch.set_linestyle(dashes(line))
    if line.get("cap"):
        patch.set_capstyle(_CAPS[line["cap"]])
    patch.set_snap(False)


def add_panel(fig, recipe: dict, panel: dict):
    width, height = recipe["size"]
    background = panel.get("background_line")
    frame = panel.get("frame")
    if frame:  # 极坐标：底色铺满整个方框，matplotlib 的极坐标轴底色只到圆周
        fx, fy, fw, fh = frame["rect"]
        if background:
            under = Rectangle(
                (fx / width, fy / height),
                fw / width,
                fh / height,
                transform=fig.transFigure,
                facecolor=frame.get("facecolor") or "none",
                zorder=-1.5,
            )
            stroke_patch(under, background)
            if panel.get("clip"):
                under.set_clip_path(under)
            fig.add_artist(under)
        border = frame.get("border") or {}
        line = border.get("width") or 0
        clip = bool(panel.get("clip"))
        dashed = bool(border.get("dash"))
        if clip and not dashed:
            line /= 2  # 同面板边框：只露框内那一半
        inset = line / 2 if clip and not dashed else 0
        edge = Rectangle(
            ((fx + inset) / width, (fy + inset) / height),
            (fw - 2 * inset) / width,
            (fh - 2 * inset) / height,
            transform=fig.transFigure,
            facecolor="none" if background else frame.get("facecolor") or "none",
            zorder=-1,
        )
        stroke_patch(edge, {**border, "width": line} if line else None)
        fig.add_artist(edge)
        if clip and dashed:
            edge.set_clip_path(edge)
    x, y, w, h = panel["rect"]
    polar = panel["coord"]["kind"] == "polar"
    ax = fig.add_axes(
        [x / width, y / height, w / width, h / height],
        projection="polar" if polar else None,
        label=panel["id"],  # 同一方框的两个面板不许被 add_axes 合并
    )
    ax.set_facecolor("none" if frame else panel.get("facecolor") or "none")
    if background and not frame:
        stroke_patch(ax.patch, background)
        if panel.get("clip"):  # 来源裁掉框外那一半
            ax.patch.set_clip_path(Rectangle((0, 0), 1, 1, transform=ax.transAxes))
    return ax


def finish_panel(fig, ax, recipe: dict, panel: dict) -> None:
    family = (recipe.get("font") or {}).get("family")
    ax.set_axisbelow(True)
    polar = panel["coord"]["kind"] == "polar"
    if polar:
        panel = {**panel, "x": _in_radians(panel["x"])}
    for dim in ("x", "y"):
        _apply_axis(ax, dim, panel[dim], family)
    if polar:
        _apply_polar(ax, panel)
    else:
        _apply_spines(ax, panel)
    hold = None if polar else _ticks_over_panel(ax, panel)
    if panel.get("ontop"):  # 来源把网格压在系列之上
        ax.set_axisbelow(False)
        for axis in (ax.xaxis, ax.yaxis):
            axis.set_zorder(15)
    for dim in ("x", "y"):
        second = panel.get(f"{dim}2")
        if second:
            made = _apply_secondary(fig, ax, recipe, dim, panel[dim], second, family)
            if hold:
                hold(made, dim)
    for strip in panel.get("strips") or []:
        _add_strip(ax, panel, strip, family)
    for dim in ("x", "y"):
        title = panel[dim].get("title")
        if title:
            _place_title(fig, ax, recipe, panel, dim, title, family)


# ---- 刻度 -----------------------------------------------------------------


# 交给 matplotlib 的换算一律递增：它按数值的先后决定朝向，递减的换算会整根轴画反。
# 递减的变换（倒数、负幂、底小于 1 的指数）在这里取负号，屏幕位置不变
def _signed_power(p, values):
    values = np.asarray(values, float)
    return np.sign(values) * np.abs(values) ** p


def _negative_power(p, values):
    """`-sign(x)|x|^p`（p < 0）；它自己的逆是同一写法的 `1/p` 次。"""
    values = np.asarray(values, float)
    with np.errstate(divide="ignore", invalid="ignore"):
        return -np.sign(values) * np.abs(values) ** p


def _atanh(values):
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.arctanh(np.asarray(values, float))


def _exp(rate, values):
    return math.copysign(1, rate) * np.exp(rate * np.asarray(values, float))


def _ln_over(rate, values):
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.log(math.copysign(1, rate) * np.asarray(values, float)) / rate


def _normal(method: str, values):
    of = getattr(statistics.NormalDist(), method)
    low, high = (0.0, 1.0) if method == "inv_cdf" else (-math.inf, math.inf)
    values = np.asarray(values, float)
    flat = [of(v) if low < v < high else math.nan for v in values.ravel().tolist()]
    return np.array(flat, float).reshape(values.shape)


_TINY = 1e-12
_OPEN_UNIT = (_TINY, 1 - _TINY)


class RecipeScale(mscale.FuncScale):
    """配方里 matplotlib 没有现成的那几种变换轴：轴上存的是原始数值，位置按变换后的值排。

    范围夹在定义域里：用户把范围拖到域外时停在边上，而不是让整张图渲染失败。
    `name` 是属性页上「刻度类型」显示的那个值；`_tavotto_keep` 让换走再换回时仍是这一个对象
    （参数不在名字里，按名字重建不出来）。
    """

    _tavotto_keep = True

    def __init__(self, axis, name, forward, inverse, domain=(-math.inf, math.inf)):
        super().__init__(axis, (forward, inverse))
        self.name = name
        self.domain = domain

    def limit_range_for_scale(self, vmin, vmax, minpos):
        low, high = self.domain
        return min(max(vmin, low), high), min(max(vmax, low), high)


class _OneSignScale(RecipeScale):
    """负幂：两端必须同号（跨过 0 就是跨过无穷远）。越过去的那一端停在另一端这一侧。"""

    def limit_range_for_scale(self, vmin, vmax, minpos):
        if vmin * vmax > 0:
            return vmin, vmax
        anchor = vmin if abs(vmin) > abs(vmax) else vmax
        near = math.copysign(max(abs(anchor) * 1e-3, _TINY), anchor or 1)
        return (vmin, near) if anchor == vmin else (near, vmax)


def _curved_scale(axis, spec: dict):
    """配方的非线性刻度 → matplotlib 的刻度对象；线性与对数轴给 None（走原生的名字）。"""
    kind = spec["scale"]
    if kind == "logit":
        scale = mscale.LogitScale(axis, nonpositive="clip")
    elif kind == "asinh":
        scale = mscale.AsinhScale(axis, linear_width=spec["width"])
    elif kind == "power":
        p = spec["p"]
        if p < 0:
            return _OneSignScale(
                axis,
                "reciprocal" if p == -1 else "power",
                functools.partial(_negative_power, p),
                functools.partial(_negative_power, 1 / p),
            )
        return RecipeScale(
            axis,
            "sqrt" if p == 0.5 else "power",
            functools.partial(_signed_power, p),
            functools.partial(_signed_power, 1 / p),
        )
    elif kind == "log1p":
        return RecipeScale(axis, kind, np.log1p, np.expm1, (-1 + _TINY, math.inf))
    elif kind == "exp":
        rate = math.log(spec["base"])
        return RecipeScale(
            axis, kind, functools.partial(_exp, rate), functools.partial(_ln_over, rate)
        )
    elif kind == "probit":
        forward, inverse = (functools.partial(_normal, name) for name in ("inv_cdf", "cdf"))
        return RecipeScale(axis, kind, forward, inverse, _OPEN_UNIT)
    elif kind == "atanh":
        return RecipeScale(axis, kind, _atanh, np.tanh, (-1 + _TINY, 1 - _TINY))
    else:
        return None
    scale._tavotto_keep = True  # noqa: SLF001
    return scale


class RecipeLocator(mticker.FixedLocator):
    """来源给定的刻度位置。引擎里切「自动」时换回自动定位（认 `_tavotto_auto_locator`）。"""

    def __init__(self, locs, log_base=None, date=False, logit=False):
        super().__init__(locs)
        self.log_base = log_base
        self.date = date
        self.logit = logit

    def _tavotto_auto_locator(self):
        if self.date:
            return mdates.AutoDateLocator()
        if self.log_base:
            return mticker.LogLocator(base=self.log_base)
        if self.logit:
            return mticker.LogitLocator()
        return mticker.AutoLocator()


class RecipeFormatter(mticker.Formatter):
    """这批刻度全是来源给过的位置时照来源的文字写；用户换了间隔就整批按数值写，不混两种写法。

    文字与数值不是一回事的轴（分类、日期、非线性变换）没有可信的数值写法，宁可留空也不写错数。
    """

    def __init__(self, ticks, numeric: bool, date: bool = False):
        super().__init__()
        self.ticks = [(float(t["at"]), _label_of(t)) for t in ticks]
        self.numeric = numeric
        self.date = date
        self.by_number = False
        self.pattern = "%Y-%m-%d"

    def set_locs(self, locs):
        super().set_locs(locs)
        low, high = sorted(self.axis.get_view_interval())
        shown = [v for v in locs if low <= v <= high]
        self.by_number = (self.numeric or self.date) and any(self._given(v) is None for v in shown)
        if self.date and self.by_number:
            self.pattern = _date_pattern(shown)

    def _given(self, value):
        span = abs(float(value)) * 1e-7 + 1e-9
        return next((label for at, label in self.ticks if abs(at - value) <= span), None)

    def __call__(self, value, pos=None):
        given = None if self.by_number else self._given(value)
        if given is not None:
            return given
        if self.date:
            return mdates.num2date(value).strftime(self.pattern)
        return f"{value:.10g}".replace("-", "\N{MINUS SIGN}") if self.numeric else ""


def _date_pattern(days) -> str:
    """换过间隔的日期刻度写到哪一级：看相邻刻度隔多久、是不是都落在整月 / 整年上。"""
    moments = [mdates.num2date(v) for v in days]
    gap = min((b - a for a, b in zip(sorted(moments), sorted(moments)[1:])), default=None)
    midnight = all(m.time() == datetime.time() for m in moments)
    if midnight and all(m.day == 1 for m in moments):
        return "%Y" if all(m.month == 1 for m in moments) else "%Y-%m"
    if gap is not None and gap < datetime.timedelta(minutes=1):
        return "%H:%M:%S"
    if not midnight and (gap is None or gap < datetime.timedelta(days=1)):
        return "%H:%M" if len({m.date() for m in moments}) == 1 else "%m-%d %H:%M"
    return "%Y-%m-%d"


def _label_of(item: dict) -> str:
    """刻度 / 文字条目的实际字符串：公式走 mathtext。"""
    math_text = item.get("math")
    if math_text:
        return _symbol_glyphs(
            math_text
        )  # 已经是完整写法（公式段自带 $）；再包一层会把正文变斜体、吃掉空格
    value = item.get("label", item.get("text"))
    text = "" if value is None else str(value)
    # 成对的 $ 在 matplotlib 里是公式记号；普通文字里的（价格之类）要转义。单个 $ 本来就原样显示
    return text.replace("$", r"\$") if text.count("$") > 1 else text


def _is_numeric(ticks) -> bool:
    for t in ticks:
        text = _label_of(t).replace("\N{MINUS SIGN}", "-").replace(",", "")
        if not text:
            continue
        try:
            value = float(text)
        except ValueError:
            return False
        if not math.isclose(value, float(t["at"]), rel_tol=1e-6, abs_tol=1e-9):
            return False
    return True


def dashes(line: dict):
    """配方的线 → matplotlib 线型；轴线、网格与图例共用。"""
    dash = line.get("dash")
    if not dash:
        return "-"
    # matplotlib 默认按线宽放大虚线段，配方给的是 pt
    scale = line["width"] if mpl.rcParams["lines.scale_dashes"] and line["width"] else 1
    return (line.get("offset", 0) / scale, [d / scale for d in dash])


def _rephase(line: dict, start: float, length: float, reverse: bool = False) -> dict:
    """矩形一圈是一条连续虚线：某条边从周长 `start` 处开始、长 `length`，换算成单独画这条边的相位。
    `reverse` 表示这条边画的方向与周长方向相反。"""
    dash = list(line["dash"])
    period = sum(dash)
    if reverse:
        return {
            **line,
            "dash": dash[:1] + dash[:0:-1],
            "offset": (dash[0] - start - length) % period,
        }
    return {**line, "offset": start % period}


def _border_phase(panel: dict, border: dict, side: str) -> dict:
    """配方的边框从左上角顺时针走；matplotlib 的脊线一律从左到右、从下到上。"""
    _, _, w, h = panel["rect"]
    start, length, reverse = {
        "top": (0, w, False),
        "right": (w, h, True),
        "bottom": (w + h, w, True),
        "left": (2 * w + h, h, False),
    }[side]
    return _rephase(border, start, length, reverse)


def _apply_axis(ax, dim: str, spec: dict, family, primary: bool = True) -> None:
    axis = getattr(ax, f"{dim}axis")
    ticks = spec.get("ticks") or []
    log = spec["scale"] == "log"
    base = (spec.get("base") or 10) if log else None
    if primary and log:
        getattr(ax, f"set_{dim}scale")("log", base=base)
    elif primary:
        getattr(ax, f"set_{dim}scale")(_curved_scale(axis, spec) or "linear")
    date = spec.get("unit") == "date"
    if date:
        axis.axis_date()
    logit = spec["scale"] == "logit"
    axis.set_major_locator(RecipeLocator([t["at"] for t in ticks], base, date, logit))
    axis.set_major_formatter(RecipeFormatter(ticks, not date and _is_numeric(ticks), date))
    axis.set_minor_locator(mticker.FixedLocator(spec.get("minor") or []))
    axis.set_minor_formatter(mticker.NullFormatter())

    text = spec.get("tick_text")
    if text:
        text = _drop_to_cap_height(dim, spec, text, family)
        text = _shift_to_cap_middle(dim, ticks, text, family)
        _persist_tick_style(dim, axis, text)

    side = spec.get("side") or _SIDES[dim][0]
    if offset := spec.get("offset"):
        # 轴与面板之间隔着分面条：刻度线、刻度文字跟着脊线挪到条的外侧（边框在 `_apply_spines` 里留在原处）
        ax.spines[side].set_position(("outward", offset))
    tick = spec.get("tick")
    params = {
        "length": tick["length"] if tick else 0,
        "width": tick["width"] if tick else 0,
        "direction": (tick.get("direction") or "out") if tick else "out",
    }
    if tick and tick.get("color"):
        params["color"] = tick["color"]
    for s in _SIDES[dim]:
        params[s] = bool(tick) and s == side
        params[f"label{s}"] = bool(spec.get("show_labels")) and s == side
    if text:
        params.update(pad=text.get("pad", 0), labelsize=text["size"], labelcolor=text["color"])
        params["labelrotation"] = text.get("rotation") or 0
        params["labelfontfamily"] = font_chain(text.get("family") or family)
    ax.tick_params(axis=dim, which="major", **params)
    small = spec.get("minor_tick")
    params = {"length": 0, **{s: False for s in _SIDES[dim]}}
    if small:
        params.update(
            length=small["length"],
            width=small["width"],
            direction=small.get("direction") or "out",
            **{side: True},
        )
        if small.get("color"):
            params["color"] = small["color"]
    ax.tick_params(axis=dim, which="minor", **params)

    _persist_caps(axis, tick, spec.get("grid"), spec.get("minor_grid"))
    if dodged := [(float(t["at"]), float(t["dodge"])) for t in ticks if t.get("dodge")]:
        _persist_dodge(axis, side, dodged)

    for which, key in (("major", "grid"), ("minor", "minor_grid")):
        line = spec.get(key)
        if line and line.get("color"):
            ax.tick_params(
                axis=dim,
                which=which,
                grid_color=line["color"],
                grid_linewidth=line["width"],
                grid_linestyle=dashes(line),
                grid_alpha=mpl.colors.to_rgba(line["color"])[3],
            )
            ax.grid(True, which=which, axis=dim)
        else:
            ax.grid(False, which=which, axis=dim)
    if primary:
        getattr(ax, f"set_{dim}lim")(*spec["limits"], auto=False)


def _drop_to_cap_height(dim: str, spec: dict, text: dict, family) -> dict:
    """横轴下方的刻度文字：配方的 `va: top` 指大写字母顶，matplotlib 顶对齐的是整个排版框顶，
    中文等后备字体的框比大写字母高出一截，从 `pad` 里扣掉。"""
    bottom = dim == "x" and (spec.get("side") or "bottom") == "bottom"
    ticks = spec.get("ticks") or []
    if not (bottom and ticks and text.get("va") == "top" and not (text.get("rotation") or 0)):
        return text
    look = (
        text["size"],
        text.get("family") or family,
        text.get("weight") or "normal",
        text.get("style") or "normal",
    )
    boxes = [_metrics(*look, _label_of(tick).split("\n")[0]) for tick in ticks]
    cap = boxes[0][0]
    ascents = sorted(box[1] for box in boxes)
    if ascents[-1] - ascents[0] > 0.3:  # 高矮不一（中文与西文混排）：一个 pad 顾不齐，改按基线对
        return {**text, "va": "baseline", "pad": text.get("pad", 0) + cap}
    return {**text, "pad": text.get("pad", 0) - (ascents[len(ascents) // 2] - cap)}


_MIDDLE_FROM = 0.2  # pt：正文字体（Arial）本来就只差几个百分点，不动它


def cap_middle_off(text: dict, family, words: str) -> float:
    """居中的刻度文字该沿字的「向上」方向再挪多少（pt）。来源把大写字母的半高对准刻度，
    matplotlib 居中的是行高：Times、Courier 这些字体两者差得明显。"""
    size = text["size"]
    weight, slant = text.get("weight") or "normal", text.get("style") or "normal"
    prop = FontProperties(family=font_chain(family), size=size, weight=weight, style=slant)
    cap = TextPath((0, 0), "H", prop=prop).get_extents().y1
    probe = Figure(dpi=600)
    label = probe.text(0, 0, words or "0", fontproperties=prop, va="center_baseline")
    row = label._get_layout(FigureCanvasAgg(probe).get_renderer())[1][0]  # noqa: SLF001
    off = -cap / 2 - _row_height(row)[1] * 72 / 600
    return float(off) if abs(off) >= _MIDDLE_FROM else 0.0


def _shift_to_cap_middle(dim: str, ticks: list, text: dict, family) -> dict:
    """只有字的「向上」正好沿着轴时才补（横排的纵轴刻度、竖排的横轴刻度），别的转角 `pad` 与
    沿轴偏移凑不出这个方向。"""
    if not ticks or (text.get("va") or "center") != "center":
        return text
    angle = math.radians(text.get("rotation") or 0)
    up = -math.sin(angle) if dim == "x" else math.cos(angle)
    if abs(up) < 0.999:
        return text
    words = _label_of(ticks[len(ticks) // 2]).split("\n")[0]
    off = cap_middle_off(text, text.get("family") or family, words)
    return {**text, "shift": (text.get("shift") or 0) + off * up} if off else text


def _ticks_over_panel(ax, panel: dict):
    """来源的轴画在面板之上：压得到面板内容或边框的刻度线，等系列、轴线、边框画完再画；
    网格线照旧垫在系列之下。不压任何东西的向外刻度照 matplotlib 原样画。

    补画发生在坐标区的 SVG 分组关上之前，仍按坐标轴 / 刻度分组：拖动子图、按分组取元素都找得到。
    返回给副轴用的挂钩：副轴的刻度也要等主轴的边框画完。来源先画左右两侧、再画上下两侧，
    所以角上是横轴压着纵轴的刻度。
    """
    held: dict = {"x": [], "y": []}
    # 只有轴线、没有整圈边框时，横轴那条线还要盖在纵轴的刻度上
    late = []
    if panel["x"].get("line") and not panel.get("border"):
        _hold_line(ax, ax.spines[panel["x"].get("side") or _SIDES["x"][0]], held["y"], late)
    for dim, axis in (("x", ax.xaxis), ("y", ax.yaxis)):
        _hold_tick_marks(ax, dim, axis, held[dim])

    def flush(renderer):
        for dim in ("y", "x"):
            if not held[dim]:
                continue
            if dim == "x":
                while late:
                    late.pop()(renderer)
            renderer.open_group("matplotlib.axis")
            for tick, marks in held[dim]:
                renderer.open_group(tick.__name__, gid=tick.get_gid())
                for mark in marks:
                    mark.draw(renderer)
                renderer.close_group(tick.__name__)
            renderer.close_group("matplotlib.axis")
        while late:
            late.pop()(renderer)

    plain = ax.draw

    def draw(renderer):
        held["x"].clear()
        held["y"].clear()
        late.clear()
        own = renderer.__dict__.get("open_group"), renderer.__dict__.get("close_group")
        opened, closed = renderer.open_group, renderer.close_group
        depth = 0

        def open_group(name, gid=None):
            nonlocal depth
            depth += name == "axes"
            opened(name, gid=gid)

        def close_group(name):
            nonlocal depth
            if name == "axes":
                depth -= 1
                if not depth:  # 副轴是套在里面的坐标区：等外层关组时一起补画
                    flush(renderer)
            closed(name)

        renderer.open_group, renderer.close_group = open_group, close_group
        try:
            plain(renderer)
        finally:
            for name, value in zip(("open_group", "close_group"), own):
                if value is None:
                    del renderer.__dict__[name]
                else:
                    renderer.__dict__[name] = value

    ax.draw = draw
    return lambda second, dim: _hold_tick_marks(ax, dim, getattr(second, f"{dim}axis"), held[dim])


def _hold_line(ax, spine, above: list, late: list) -> None:
    """纵轴刻度要补画时，横轴线推迟到它们之后画：只画这一次，重画一遍会让半透明的线变深、
    导出的矢量图里多出一条线。"""
    plain = spine.draw

    def draw(renderer):
        # 网格置顶时坐标轴排在轴线之后画，轮到轴线时还不知道有没有要补的刻度
        if above or ax.yaxis.get_zorder() > spine.get_zorder():
            late.append(plain)
        else:
            plain(renderer)

    spine.draw = draw


def _over_panel(ax, side: str, tick, mark) -> bool:
    """这条刻度线画在原处会不会被不该盖住它的东西盖住。"""
    if tick._tickdir != "out":  # noqa: SLF001 — 朝向没有公开读法
        return True
    spine = ax.spines[side]
    return bool(
        spine.get_visible()
        and spine.get_linewidth()
        and spine.get_edgecolor()[3]
        and to_rgba(spine.get_edgecolor()) != to_rgba(mark.get_color())
    )


def _hold_tick_marks(ax, dim: str, axis, held: list) -> None:
    plain = axis.draw

    def draw(renderer, *args, **kwargs):
        if not axis.get_visible():
            plain(renderer, *args, **kwargs)
            return
        found = []
        for tick in axis._update_ticks():  # noqa: SLF001 — 这一遍要画的刻度只有它给得出
            marks = [
                mark
                for mark, side in zip((tick.tick1line, tick.tick2line), _SIDES[dim])
                if mark.get_visible() and _over_panel(ax, side, tick, mark)
            ]
            if marks:
                found.append((tick, marks))
        hidden = [mark for _, marks in found for mark in marks]
        for mark in hidden:
            mark.set_visible(False)
        try:
            plain(renderer, *args, **kwargs)
        finally:
            for mark in hidden:
                mark.set_visible(True)
        held.extend(found)

    axis.draw = draw


def _persist_caps(axis, tick, grid, minor_grid) -> None:
    """刻度线与网格线的端头：`tick_params` 不管，改刻度样式、新建刻度时都要补上。"""
    mark = _CAPS[(tick or {}).get("cap") or "butt"]
    lines = [_CAPS[(line or {}).get("cap") or "butt"] for line in (grid, minor_grid)]
    if mark == "butt" and lines == ["butt", "butt"]:
        return
    make = axis._get_tick

    def styled(major):
        new = make(major)
        _cap_tick(new, mark, lines[0 if major else 1])
        return new

    axis._get_tick = styled
    for ticks, line in ((axis.majorTicks, lines[0]), (axis.minorTicks, lines[1])):
        for old in ticks:
            _cap_tick(old, mark, line)


def _cap_tick(tick, mark: str, line: str) -> None:
    if line != "butt":
        tick.gridline.set_solid_capstyle(line)
        tick.gridline.set_dash_capstyle(line)
    if mark == "butt":
        return

    def cap_marks():
        for drawn in (tick.tick1line, tick.tick2line):
            drawn.set_marker(MarkerStyle(drawn.get_marker(), capstyle=mark))

    def apply(tickdir, make=tick._apply_tickdir):  # 改长度 / 朝向时 matplotlib 会换回默认记号
        make(tickdir)
        cap_marks()

    tick._apply_tickdir = apply
    cap_marks()


def _row_height(row) -> np.ndarray:
    """排版结果里一行的 (x, y)：matplotlib 3.10 把它们放在末两项，3.11 是末项的一对。"""
    return np.array(row[-1] if np.size(row[-1]) == 2 else row[-2:], float)


def set_line_gap(text, gap: float | None) -> None:
    """多行文字按来源的规则排：每行基线相距 `gap`（pt，随字号缩放），整段按 `va` 摆，
    离锚点最近的那一行与只有一行时同高。

    matplotlib 的行距与首行上方的留白随版本、字体和字形变，靠 `linespacing` 凑不出来，
    所以在它排完之后逐行挪；单行文字原样不动。
    """
    if not gap:
        return
    ratio = gap / text.get_fontsize()
    plain = text._get_layout  # noqa: SLF001 — 逐行落点没有公开接口

    def layout(renderer):
        words = text.get_text()
        out = plain(renderer)
        rows = out[1]
        if len(rows) < 2:
            return out
        text._text = words.split("\n")[0]  # noqa: SLF001 — 只借来量单行的落点，不算改动
        try:
            single = _row_height(plain(renderer)[1][0])
        finally:
            text._text = words  # noqa: SLF001
        angle = math.radians(text.get_rotation())
        up = np.array([-math.sin(angle), math.cos(angle)])
        step = ratio * text.get_fontsize() * renderer.points_to_pixels(1.0)
        share = {"top": 0.0, "center": 0.5, "center_baseline": 0.5}.get(
            text.get_verticalalignment(), 1.0
        )
        spots = [_row_height(row) for row in rows]
        moves = [
            float(single @ up) + step * (share * (len(rows) - 1) - i) - float(spot @ up)
            for i, spot in enumerate(spots)
        ]
        placed = []
        for row, spot, move in zip(rows, spots, moves):
            x, y = spot + move * up
            old = np.size(row[-1]) == 2
            placed.append((*row[:-1], (x, y)) if old else (*row[:-2], x, y))
        first, last = moves[0], moves[-1]
        grown = first - last
        box = out[0]
        width = box.width + abs(up[0]) * grown
        height = box.height + abs(up[1]) * grown
        cx = (box.x0 + box.x1) / 2 + up[0] * (first + last) / 2
        cy = (box.y0 + box.y1) / 2 + up[1] * (first + last) / 2
        frame = Bbox.from_bounds(cx - width / 2, cy - height / 2, width, height)
        tail = out[2]
        if isinstance(tail, tuple):  # 3.11：未旋转的底框（左下角, (宽, 高)）
            corner, (w, h) = tail
            tail = (tuple(np.array(corner) + last * up), (w, h + grown))
        return frame, placed, tail

    text._get_layout = layout  # noqa: SLF001


_FIT_FROM = 0.5  # pt：总宽差不到这么多就不动
_FIT_MOST = 0.3  # 空格最多伸缩三成，再多就看得出


def fit_width(text, width: float | None, drawn: str | None = None) -> None:
    """公式的总宽向来源靠拢：把差额匀进公式段以外的空格。

    R 的 plotmath 在等号、小于号两侧留的空比普通空格窄，希腊字母与运算符又取自 Symbol 字体，
    总宽能差出近 2 pt；左对齐的标题因此整段偏向一侧。`drawn` 是照 R 逐字补了斜体距离的画法，
    只用来排版，文字内容仍是可编辑的那一份。改了字、字体或字重就不再伸缩也不补距，字号按比例走。
    """
    words = text.get_text()
    if not width:
        return
    text._tavotto_source_width = width  # noqa: SLF001 — 建完图统一核（`check_widths`）
    if "\n" in words or (" " not in words and not drawn):
        return
    drawn = _symbol_glyphs(drawn)
    pieces = _spaced(drawn or words)
    if len(pieces) < 2 and not drawn:
        return
    ratio = width / text.get_fontsize()
    if any(kind == _DELIM for *_, kind in pieces):
        _delim_face(text.get_fontproperties(), pieces)

    def face():
        return text.get_fontfamily(), text.get_fontweight(), text.get_fontstyle()

    made_with = face()
    plain = text._get_layout  # noqa: SLF001

    def runs(renderer, line=None):
        """([(文字, 是公式, 起点, 换用的字)], 总宽)；不需要或不该伸缩时 None。`line` 是渲染器要画的那一行。"""
        if text.get_text() != words or face() != made_with:
            return None
        prop = text.get_fontproperties()

        big = _delim_face(prop, pieces) if any(p[3] == _DELIM for p in pieces) else None

        def size(piece, is_math, own=None):
            return renderer.get_text_width_height_descent(piece, own or prop, is_math)[0]

        space = size("n n", False) - size("nn", False)
        px = renderer.points_to_pixels(1.0)
        faces = [
            big
            if kind == _DELIM
            else functools.partial(_draw_slash, prop=prop)
            if kind == _SLASH
            else None
            for *_, kind in pieces
        ]
        widths = [
            _ink_top("x", prop) * px if p[3] == _SLASH else size(p[0], p[1], own)
            for p, own in zip(pieces, faces)
        ]
        gaps = sum(p[2] for p in pieces)
        own = sum(widths) + gaps * space
        short = ratio * text.get_fontsize() * px - own
        if abs(short) < _FIT_FROM * px or not gaps:
            if not drawn:
                return None
        else:
            space += max(-_FIT_MOST * space, min(_FIT_MOST * space, short / gaps))
        out, pen = [], 0.0
        for (piece, is_math, count, _), own, wide in zip(pieces, faces, widths):
            pen += count * space
            if piece:
                out.append((piece, is_math, pen, own))
            pen += wide
        return out, pen

    def layout(renderer):
        out = plain(renderer)
        fitted = runs(renderer)
        if fitted is None:
            return out
        row = out[1][0]
        own = text._tavotto_line_width(renderer)  # noqa: SLF001
        grown = fitted[1] - own
        share = {"left": 0.0, "center": 0.5, "right": 1.0}[text.get_horizontalalignment()]
        angle = math.radians(text.get_rotation())
        along = np.array([math.cos(angle), math.sin(angle)])
        x, y = _row_height(row) - share * grown * along
        old = np.size(row[-1]) == 2
        moved = (*row[:-1], (x, y)) if old else (*row[:-2], x, y)
        box = out[0]
        wide = box.width + abs(along[0]) * grown
        high = box.height + abs(along[1]) * grown
        cx = (box.x0 + box.x1) / 2 + along[0] * (0.5 - share) * grown
        cy = (box.y0 + box.y1) / 2 + along[1] * (0.5 - share) * grown
        tail = out[2]
        if isinstance(tail, tuple):  # 3.11：未旋转的底框（左下角, (宽, 高)）
            corner, (w, h) = tail
            tail = (tuple(np.array(corner) - share * grown * along), (w + grown, h))
        return Bbox.from_bounds(cx - wide / 2, cy - high / 2, wide, high), [moved], tail

    def own_width(renderer):
        line, ismath = text._preprocess_math(words)  # noqa: SLF001
        return renderer.get_text_width_height_descent(line, text.get_fontproperties(), ismath)[0]

    def draw_runs(renderer, _line):
        fitted = runs(renderer)
        return fitted[0] if fitted else None

    text._tavotto_line_width = own_width  # noqa: SLF001
    text._tavotto_runs = draw_runs  # noqa: SLF001 — 落笔处在 mixedtext 的 draw_text
    text._get_layout = layout  # noqa: SLF001


def _ink_top(glyph: str, prop) -> float:
    """这个字的墨迹比基线高多少（pt）：R 量字就是量它。"""
    return TextPath((0, 0), glyph, prop=prop).get_extents().ymax


def _draw_slash(renderer, gc, x, y, angle, *, prop) -> None:
    """R 的除号是画出来的一条线（plotmath.c RenderSlash）：整段宽一个小写 x 高，线占中间一半，
    从轴高一半以下斜到大写高以上一半轴高，实线、圆头、线宽 0.75 pt。同一处再落一个全透明的「/」，
    导出的文字层里仍能选中、搜到。"""
    small, tall, half = _ink_top("x", prop), _ink_top("X", prop), _ink_top("+", prop) / 4
    px = renderer.points_to_pixels(1.0)
    theta, flip = math.radians(angle or 0.0), -1 if renderer.flipy() else 1
    along = np.array([math.cos(theta), math.sin(theta) * flip])
    up = np.array([-math.sin(theta), math.cos(theta) * flip])
    ends = np.array(
        [
            (x, y) + px * (a * along + h * up)
            for a, h in ((small / 4, -half), (small * 0.75, tall + half))
        ]
    )
    if renderer.flipy():  # 落字用自上而下的坐标，画路径用自下而上的
        ends[:, 1] = renderer.get_canvas_width_height()[1] - ends[:, 1]
    line = renderer.new_gc()
    line.copy_properties(gc)
    line.set_linewidth(0.75)
    line.set_capstyle("round")
    renderer.draw_path(line, Path(ends), IdentityTransform())
    line.restore()
    # PostScript 不认透明度，落了就是叠着的第二道斜线
    if "PS" not in type(renderer).__name__:
        hidden = renderer.new_gc()
        hidden.copy_properties(gc)
        hidden.set_alpha(0)
        wide = renderer.get_text_width_height_descent("/", prop, False)[0]
        start = np.array([x, y]) + (small * px - wide) / 2 * along
        renderer.draw_text(hidden, *start, "/", prop, angle, False, None)
        hidden.restore()


def _spaced(words: str) -> list[tuple[str, bool, int, str]]:
    """在公式段以外的空格、放大定界符与除号处切开：[(文字, 是公式, 前面有几个空格, 记号)]。"""
    tokens = mixedtext._tokens(words)  # noqa: SLF001 — 与分段排同一套切法
    if tokens is None:
        return []
    out, piece, is_math, count = [], "", False, 0

    def close():
        nonlocal piece, is_math, count
        if piece:
            out.append((piece if is_math else piece.replace("\\$", "$"), is_math, count, ""))
            piece, is_math, count = "", False, 0

    def plain(part):
        nonlocal piece, count
        head, *rest = _MARKS.split(part)
        piece += head
        for kind, body in zip(rest[::2], rest[1::2]):
            close()
            if kind == _DELIM:
                out.append((body[0], False, count, kind))
                body = body[1:]
            else:
                out.append(("/", False, count, kind))
            count, piece = 0, body

    for math_run, run in tokens:
        if math_run:
            piece, is_math = piece + run, True
            continue
        first, *rest = run.split(" ")
        plain(first)
        for part in rest:
            close()
            count += 1
            plain(part)
    close()
    return out


#: 画法串里换用 Symbol 字形的写法（提取端 `ggplot_guides.R`）
_SYMBOL = re.compile(r"\\mathcal\{(.)\}")
_SYMBOL_ALONE = re.compile(r"\$\\mathcal\{(.)\}\$")


#: Adobe Symbol 的字码 → 字（R plotmath.c 的 SymbolTable；只收配方会画到的）
_SYMBOL_CODES = {
    **dict(zip(range(65, 91), "ΑΒΧΔΕΦΓΗΙϑΚΛΜΝΟΠΘΡΣΤΥςΩΞΨΖ", strict=True)),
    **dict(zip(range(97, 123), "αβχδεφγηιϕκλμνοπθρστυϖωξψζ", strict=True)),
    **{ord(c): c for c in "!(),+:<=>[]{|}"},
    **{45: "−", 64: "≅", 126: "∼", 161: "ϒ", 162: "′", 163: "≤", 165: "∞", 171: "↔", 172: "←"},
    **{173: "↑", 174: "→", 175: "↓", 176: "°", 177: "±", 178: "″", 179: "≥", 180: "×", 181: "∝"},
    **{182: "∂", 184: "÷", 185: "≠", 186: "≡", 187: "≈", 188: "…", 192: "ℵ", 201: "⊃", 202: "⊇"},
    **{204: "⊂", 205: "⊆", 206: "∈", 207: "∉", 209: "∇", 215: "⋅", 219: "⇔", 220: "⇐"},
    **{221: "⇑", 222: "⇒", 223: "⇓"},
}


@functools.cache
def symbol_family() -> str | None:
    """本机 Symbol 字体可按 Unicode 取字的族名；没有返回 None。

    Windows 自带的 symbol.ttf 只有按字节取字的编码表（字码在私有区 F0xx），matplotlib 一个字都取不到：
    用本机这份字体在缓存目录另存一份带 Unicode 表的。字形与字宽不变，导出的文字层仍是原字符。
    """
    try:
        path = font_manager.findfont("Symbol", fallback_to_default=False)
    except ValueError:
        return None
    if font_manager.get_font(path).get_char_index(ord("α")):
        return "Symbol"
    from fontTools.ttLib import TTFont, newTable
    from fontTools.ttLib.tables._c_m_a_p import CmapSubtable

    family = "TavottoSymbol"
    try:
        target = os.path.join(mpl.get_cachedir(), f"{family}-{os.path.getsize(path)}.ttf")
        if not os.path.exists(target):
            font = TTFont(path)
            coded = next(
                (t.cmap for t in font["cmap"].tables if (t.platformID, t.platEncID) == (3, 0)), {}
            )
            table = CmapSubtable.newSubtable(4)
            table.platformID, table.platEncID, table.language = 3, 1, 0
            table.cmap = {
                ord(char): coded[0xF000 + code]
                for code, char in _SYMBOL_CODES.items()
                if 0xF000 + code in coded
            }
            if not table.cmap:
                return None
            font["cmap"] = newTable("cmap")
            font["cmap"].tableVersion, font["cmap"].tables = 0, [table]
            for record in font["name"].names:
                if record.nameID in (1, 4, 6, 16):
                    record.string = family
            partial = f"{target}.{os.getpid()}"
            font.save(partial)
            os.replace(partial, target)
        font_manager.fontManager.addfont(target)
    except Exception:  # noqa: BLE001 — 缓存写不进、字体读不懂：当作没有 Symbol 字体，走拒绝而不是报错
        return None
    return family


def _symbol_glyphs(drawn: str | None) -> str | None:
    """让 Symbol 字形按它自己的字宽排。

    mathtext 给关系号、箭头两侧和叹号后面自动加间距，间距提取端已经另给了，这里抵掉。
    本机没有带这些字的 Symbol 字体就整张拒绝；没装 Arial 时公式本就不按正文字体排，照正文字体画。
    """
    glyphs = set(_SYMBOL.findall(drawn or ""))
    if not glyphs:
        return drawn
    if mpl.rcParams["mathtext.fontset"] != "custom":
        return _SYMBOL.sub(r"\1", _SYMBOL_ALONE.sub(r"\1", drawn))
    family = symbol_family()
    face = family and font_manager.get_font(font_manager.findfont(FontProperties(family=[family])))
    if not face or not all(face.get_char_index(ord(glyph)) for glyph in glyphs):
        raise figrecipe.RecipeError("font: Symbol")
    wide = mathtext_parser.Parser

    def bare(match):
        glyph, body = match.group(1), match.group(0)
        if glyph in wide._relation_symbols or glyph in wide._arrow_symbols:  # noqa: SLF001
            return rf"\hspace{{-0.2}}{body}\hspace{{-0.2}}"
        return body + r"\hspace{-0.2}" if glyph == "!" else body

    return _SYMBOL.sub(bare, drawn)


#: 画法串里放大定界符的记号（提取端写在字符前面）
_DELIM = "\x02"
#: 画法串里除号的记号
_SLASH = "\x03"
_MARKS = re.compile(f"([{_DELIM}{_SLASH}])")
#: R 的 plotmath 画括号用 Symbol 字体、放大这么多倍
_DELIM_MAG = 1.25


def _delim_face(prop, pieces) -> FontProperties:
    """放大定界符用的字：本机没有带这些字形的 Symbol 字体就整张拒绝。"""
    big = prop.copy()
    family = symbol_family()
    if not family:
        raise figrecipe.RecipeError("font: Symbol")
    big.set_family([family])
    big.set_style("normal")
    big.set_weight("normal")
    big.set_size(prop.get_size_in_points() * _DELIM_MAG)
    face = font_manager.get_font(font_manager.findfont(big))
    if not all(face.get_char_index(ord(piece)) for piece, *_, kind in pieces if kind == _DELIM):
        raise figrecipe.RecipeError("font: Symbol")
    return big


#: 公式排不到来源那么宽时容得下多少（pt）：中心偏移与两端偏移
_CENTRE_OFF, _END_OFF = 0.5, 3.0


def check_widths(fig) -> None:
    """匀过空格仍与来源差得太多的公式：整张拒绝，不画一个偏的。"""
    found = [t for t in fig.findobj(Text) if getattr(t, "_tavotto_source_width", None)]
    if not found:
        return
    dpi = 720
    renderer = RendererAgg(8, 8, dpi)
    for text in found:
        off = abs(width_off(text, text._tavotto_source_width, renderer, dpi / 72))  # noqa: SLF001
        aligned = text.get_horizontalalignment() == "center"
        # 图层里带关系号的公式逐段要对上：总宽差超过 0.5 pt 就说明空格没匀到
        if getattr(text, "_tavotto_strict", False):
            aligned, off = False, off * 2
        if off / 2 > (_END_OFF if aligned else _CENTRE_OFF):
            raise figrecipe.RecipeError("plotmath: width")


def width_off(text, width: float | None, renderer, scale: float) -> float:
    """排好以后的总宽与来源差多少（pt，正 = 我们宽）。`scale` 是每 pt 多少渲染单位。"""
    if not width:
        return 0.0
    fit = getattr(text, "_tavotto_runs", None)
    placed = fit(renderer, None) if fit else None
    if placed:
        last, is_math, at, big = placed[-1]
        prop = big or text.get_fontproperties()
        own = at + renderer.get_text_width_height_descent(last, prop, is_math)[0]
    else:
        line, ismath = text._preprocess_math(text.get_text())  # noqa: SLF001
        own = renderer.get_text_width_height_descent(line, text.get_fontproperties(), ismath)[0]
    return own / scale - width


def _persist_tick_style(dim: str, axis, text: dict) -> None:
    """对齐、旋转基准、字重与多行排法 `tick_params` 不管，新建刻度时要自己补上。"""
    va = text.get("va") or "center"
    style = {
        "ha": text.get("ha") or "center",
        "va": "center_baseline" if va == "center" else va,
        "rotation_mode": "anchor",
        "fontweight": text.get("weight") or "normal",
        "fontstyle": text.get("style") or "normal",
    }
    shift = text.get("shift") or 0  # 文字沿轴方向偏出刻度位置多少 pt
    leading = (text.get("line_gap") or 0) / text["size"]
    axis._get_tick = functools.partial(
        _styled_tick, type(axis)._get_tick, axis, style, shift, leading
    )
    for tick in (*axis.majorTicks, *axis.minorTicks):
        _style_tick(tick, style, leading)
        _shift_labels(tick, axis.axis_name, shift)


def persist_line_gap(axis, gap: float | None, size: float, shift: float = 0, **style) -> None:
    """只补 `tick_params` 不管的多行排法、沿轴偏移与字重字形（色条的刻度）：已有的与以后新建的刻度都带上。"""
    if not gap and not shift and not style:
        return
    leading = (gap or 0) / size
    axis._get_tick = functools.partial(
        _styled_tick, type(axis)._get_tick, axis, style, shift, leading
    )
    for tick in (*axis.majorTicks, *axis.minorTicks):
        _style_tick(tick, style, leading)
        _shift_labels(tick, axis.axis_name, shift)


def last_baseline(text, renderer) -> float:
    """末行基线在画布上的高度（渲染器单位）。"""
    _, y = text.get_transform().transform(text.get_position())
    return float(y + _row_height(text._get_layout(renderer)[1][-1])[1])  # noqa: SLF001


def _persist_dodge(axis, side: str, dodged: list) -> None:
    """错行的刻度文字（`guide_axis(n.dodge=)`）：按刻度的**数值**往外多挪，改范围、换刻度对象都跟着数值走；
    用户换了间隔后对不上的刻度落在第一行。"""
    sx, sy = {"bottom": (0, -1), "top": (0, 1), "left": (-1, 0), "right": (1, 0)}[side]
    make = axis._get_tick

    def placed(tick, loc):
        type(tick).update_position(tick, loc)
        extra = next((d for at, d in dodged if abs(at - loc) <= abs(loc) * 1e-7 + 1e-9), 0)
        move = ScaledTranslation(sx * extra / 72, sy * extra / 72, tick.figure.dpi_scale_trans)
        tick.label1.set_transform(tick._get_text1_transform()[0] + move)
        tick.label2.set_transform(tick._get_text2_transform()[0] + move)

    def styled(major):
        new = make(major)
        if major:
            new.update_position = functools.partial(placed, new)
        return new

    axis._get_tick = styled
    for tick in axis.majorTicks:
        tick.update_position = functools.partial(placed, tick)


def _styled_tick(make, axis, style, shift, leading, major):
    tick = make(axis, major)
    _style_tick(tick, style, leading)
    _shift_labels(tick, axis.axis_name, shift)
    return tick


def _shift_labels(tick, dim: str, shift: float) -> None:
    """matplotlib 的刻度文字只有垂直于轴的 `pad`；沿轴的偏移接在它取文字变换的地方，改刻度样式时不丢。"""
    if not shift:
        return
    offset = (shift / 72, 0) if dim == "x" else (0, shift / 72)
    move = ScaledTranslation(*offset, tick.figure.dpi_scale_trans)
    for name, label in (
        ("_get_text1_transform", tick.label1),
        ("_get_text2_transform", tick.label2),
    ):
        setattr(tick, name, functools.partial(_moved, getattr(type(tick), name), tick, move))
        label.set_transform(getattr(tick, name)()[0])


def _moved(make, tick, move):
    transform, va, ha = make(tick)
    return transform + move, va, ha


def _style_tick(tick, style, leading: float = 0) -> None:
    for label in (tick.label1, tick.label2):
        label.set(**style)
        set_line_gap(label, leading * label.get_fontsize())


# ---- 边框与极坐标 ---------------------------------------------------------


def _set_spine(spine, line) -> None:
    if not line or not line.get("color"):
        spine.set_visible(False)
        return
    spine.set_visible(True)
    spine.set_color(line["color"])
    spine.set_linewidth(line["width"])
    spine.set_linestyle(dashes(line))
    spine.set_capstyle(_CAPS.get(line.get("cap"), "projecting"))
    spine.set_zorder(20)  # 边框压在系列之上
    spine.set_snap(False)  # 半像素宽的线对齐到整像素会偏一整个像素


def _set_axis_line(spine, line) -> None:
    """轴线按来源的端头画（缺省齐头）；边框仍是方角闭合。"""
    _set_spine(spine, line)
    if line:
        spine.set_capstyle(_CAPS[line.get("cap") or "butt"])


def _apply_spines(ax, panel: dict) -> None:
    border = panel.get("border")
    if border and not border.get("color"):
        border = None
    clip = bool(border and panel.get("clip"))
    dashed = bool(border and border.get("dash"))
    lines = {
        side: panel[dim].get("line") if (panel[dim].get("side") or sides[0]) == side else None
        for dim, sides in _SIDES.items()
        for side in sides
    }
    # 半透明实线边框：四条脊线在角上叠两层会发深，让左右两条让出角上那一段
    corners = bool(
        border and not dashed and not border["color"].endswith("FF") and not any(lines.values())
    )
    for dim, sides in _SIDES.items():
        for side in sides:
            line = lines[side]
            spine = ax.spines[side]
            # 裁掉一半的虚线边框：圆头是按全宽长的，减半线宽画不出那个形状，整条画在边上再裁到框内。
            # 有轴线的那条边裁不得（轴线在框外），和实线一样减半
            full = clip and dashed and not line
            drawn, inset = border, 0.0
            if clip and not full:
                # 裁剪开着时来源的边框只露出框内那一半：线宽减半、整条挪进框里
                inset = border["width"] / 4
                drawn = {**border, "width": border["width"] / 2}
            sign = 1 if side in ("bottom", "left") else -1
            # 轴被分面条推到外侧时脊线跟着走了，边框往回挪同样多
            back = (
                (panel[dim].get("offset") or 0)
                if (panel[dim].get("side") or sides[0]) == side
                else 0
            )
            move_by = sign * (inset + back)
            shift = (0, move_by) if dim == "x" else (move_by, 0)
            phased = _border_phase(panel, drawn, side) if dashed else drawn
            if line:
                _set_axis_line(spine, line)
                if not drawn:
                    continue
                # 轴线和边框各画各的：边框作为同一条边的底层描边，轴线压在它上面
                under = Stroke(
                    offset=shift,
                    linewidth=drawn["width"],
                    foreground=drawn["color"],
                    capstyle=_CAPS[drawn.get("cap") or "butt"],
                    dashes={
                        "dash_offset": phased.get("offset", 0) if dashed else 0,
                        "dash_list": list(phased["dash"]) if dashed else None,
                    },
                )
                spine.set_path_effects([under, Normal()])
                continue
            _set_spine(spine, phased)
            if not drawn:
                continue
            if full:
                spine.set_clip_path(ax.patch)
            if inset or back:
                # 只挪画出来的线；`set_position` 会把刻度和刻度文字一起带走
                move = ScaledTranslation(shift[0] / 72, shift[1] / 72, ax.figure.dpi_scale_trans)
                spine.set_transform(spine.get_spine_transform() + move)
                spine.set_capstyle(_CAPS[drawn.get("cap") or "butt"])  # 方头会在角上戳出框外
            if corners and dim == "y":
                reach = (drawn["width"] if clip else drawn["width"] / 2) / panel["rect"][3]
                spine.set_clip_path(
                    Rectangle((-1, reach), 3, 1 - 2 * reach, transform=ax.transAxes)
                )
            elif corners and clip:
                spine.set_capstyle("butt")


def _in_radians(spec: dict) -> dict:
    """角向轴：配方给原单位，`limits` 铺满一圈；首尾落在同一角度的刻度只留一个。"""
    start, end = spec["limits"]
    k = 2 * math.pi / (end - start)
    ticks = {}
    for tick in spec.get("ticks") or []:
        at = (tick["at"] - start) * k
        ticks.setdefault(round(at % (2 * math.pi), 6) % round(2 * math.pi, 6), {**tick, "at": at})
    minor = [(v - start) * k for v in spec.get("minor") or []]
    return {
        **spec,
        "limits": [0, 2 * math.pi],
        "ticks": list(ticks.values()),
        "minor": minor,
    }


def _apply_polar(ax, panel: dict) -> None:
    coord = panel["coord"]
    # 配方：12 点为 0、顺时针为正；matplotlib：3 点为 0、逆时针为正
    zero, direction = coord.get("theta_zero", 0), coord.get("direction", 1)
    ax.set_theta_offset(math.pi / 2 - zero)
    ax.set_theta_direction(-direction)
    lo, hi = panel["y"]["limits"]
    inner = coord.get("inner") or 0
    ax.set_rorigin(lo - inner / (1 - inner) * (hi - lo))
    ax.set_ylim(lo, hi, auto=False)
    ax.set_rlabel_position(math.degrees(-zero / direction))  # 半径刻度文字沿屏幕正上方那条半径
    for name, spine in ax.spines.items():
        _set_spine(spine, panel.get("border") if name == "polar" else None)
        if name != "polar":  # matplotlib 画图时会把内圈重新显示出来，颜色也要去掉
            spine.set_color("none")
    # 角度刻度线在圆周上的那一端，在 matplotlib 里是 tick2（tick1 落在内圈）
    ax.tick_params(axis="x", bottom=False, top=bool(panel["x"].get("tick")))
    _place_theta_labels(ax, panel["x"])


def _place_theta_labels(ax, spec: dict) -> None:
    """极坐标的角度刻度文字：配方的 `pad` 是圆周到文字锚点的距离。

    matplotlib 的刻度 pad 到文字锚点另有一段与字号有关的偏移，量一次扣掉。
    """
    text = spec.get("tick_text")
    if not text or not spec.get("show_labels") or not spec.get("ticks"):
        return
    fig = ax.figure
    if not hasattr(fig.canvas, "get_renderer"):
        FigureCanvasAgg(fig)
    renderer = fig.canvas.get_renderer()
    dpi = fig.dpi
    fig.set_dpi(600)
    ax.apply_aspect()
    tick = ax.xaxis.get_major_ticks()[0]
    tick.update_position(ax.xaxis.get_majorticklocs()[0])
    box = ax.bbox
    centre = ((box.x0 + box.x1) / 2, (box.y0 + box.y1) / 2)
    tick.label1.get_window_extent(renderer)  # 触发一次排版，锚点的变换才是当前的
    at = tick.label1.get_transform().transform(tick.label1.get_position())
    got = math.hypot(at[0] - centre[0], at[1] - centre[1])
    want = box.width / 2 + text["pad"] * fig.dpi / 72
    ax.tick_params(axis="x", pad=text["pad"] + (want - got) * 72 / fig.dpi)
    fig.set_dpi(dpi)


# ---- 副轴 -----------------------------------------------------------------


def _affine(a, b, values):
    return a * values + b


def _affine_inverse(a, b, values):
    return (values - b) / a


def _curve(t, floor, values):
    """非线性换算（倒数 / 幂 / 对数 / 指数）：主轴值 → 副轴值。定义域外按 `floor` 处理。"""
    values = np.asarray(values, float)
    kind, a, b, p = t["kind"], t["a"], t["b"], t.get("p")
    if kind == "exp":
        return a * np.exp(p * values) + b
    values = np.where(values > 0, values, floor)
    return a * (np.log(values) if kind == "log" else values**p) + b


def _curve_inverse(t, values):
    kind, a, b, p = t["kind"], t["a"], t["b"], t.get("p")
    with np.errstate(all="ignore"):
        u = (np.asarray(values, float) - b) / a
        if kind == "log":
            return np.exp(u)
        if kind == "exp":
            return np.log(u) / p
        return u ** (1 / p)


def _hide_outside_domain(ax, dim: str, second) -> None:
    """主轴范围伸到 0 及以下时换算没有意义：整根副轴不画，不写凑出来的数。"""
    draw = second.draw

    def guarded(renderer, *args, **kwargs):
        if min(getattr(ax, f"get_{dim}lim")()) > 0:
            draw(renderer, *args, **kwargs)

    second.draw = guarded


def _apply_secondary(fig, ax, recipe, dim: str, primary: dict, spec: dict, family):
    """副轴是主轴的换算读数，所以用 `secondary_[xy]axis`：主轴范围一改它跟着走，`twin` 不会。"""
    transform = spec.get("transform")
    if transform:
        floor = max(primary["limits"]) * 1e-3
        functions = (
            functools.partial(_curve, transform, floor),
            functools.partial(_curve_inverse, transform),
        )
    else:
        (p0, p1), (s0, s1) = primary["limits"], spec["limits"]
        a = (s1 - s0) / (p1 - p0)
        b = s0 - a * p0
        functions = (functools.partial(_affine, a, b), functools.partial(_affine_inverse, a, b))
    side = spec.get("side") or _SIDES[dim][1]
    second = getattr(ax, f"secondary_{dim}axis")(side, functions=functions)
    _apply_axis(second, dim, spec, family, primary=False)
    for name, spine in second.spines.items():
        _set_axis_line(spine, spec.get("line") if name == side else None)
    title = spec.get("title")
    if title:
        _set_label(second, dim, title, family)
        _label_at(second, ax, recipe, dim, title, family, _title_va(dim, side))
    if transform and transform["kind"] != "exp":
        _hide_outside_domain(ax, dim, second)
    return second


# ---- 文字度量与轴标题 -----------------------------------------------------


def _metrics(size: float, family, weight, style, words: str = "H"):
    """(大写字母高, matplotlib 给 `words` 这行字的排版框上伸, 下伸)，单位 pt。

    配方里 `va: top / center` 指大写字母顶 / 半高，与这行字有没有上伸、下伸笔画无关。
    """
    prop = FontProperties(family=font_chain(family), size=size, weight=weight, style=style)
    cap = TextPath((0, 0), "H", prop=prop).get_extents().y1
    # 排版框问 matplotlib 自己：它按实际画字的那几张脸（中文在后备字体里）和公式高矮撑开，
    # 最小上下伸取哪套度量还随版本而变，自己推会差零点几到两 pt
    probe = Figure(dpi=600)
    text = probe.text(0, 0, words or "H", fontproperties=prop, va="baseline")
    box = text.get_window_extent(FigureCanvasAgg(probe).get_renderer())
    return cap, box.y1 * 72 / 600, -box.y0 * 72 / 600


def _font(spec: dict, family) -> dict:
    out = {
        "fontsize": spec["size"],
        "color": spec["color"],
        "fontweight": spec.get("weight") or "normal",
        "fontstyle": spec.get("style") or "normal",
    }
    out["fontfamily"] = font_chain(spec.get("family") or family)
    return out


def _anchor(spec: dict, family, va: str) -> tuple[float, float]:
    """把配方的锚点换成同一行字在 matplotlib 里按 `va` 对齐时的锚点（pt）。"""
    text = _label_of(spec)
    cap, ascent, descent = _metrics(
        spec["size"],
        spec.get("family") or family,
        spec.get("weight") or "normal",
        spec.get("style") or "normal",
        text.split("\n")[0],
    )
    extra = text.count("\n") * (spec.get("line_gap") or spec["size"] * 1.08)
    source = {"top": 1.0, "center": 0.5, "baseline": 0.0, "bottom": 0.0}[spec.get("va") or "center"]
    target = {
        "top": ascent,
        "center": (ascent - descent - extra) / 2,
        "bottom": -descent - extra,
        "baseline": -extra,
    }[va]
    # 两边都从首行基线量起
    shift = target - (source * (cap + extra) - extra)
    angle = math.radians(spec.get("rotation") or 0)
    return spec["x"] - shift * math.sin(angle), spec["y"] + shift * math.cos(angle)


def _set_label(ax, dim: str, title: dict, family) -> None:
    label = getattr(ax, f"set_{dim}label")(_label_of(title), **_font(title, family))
    set_line_gap(label, title.get("line_gap"))
    fit_width(label, title.get("math_width"), title.get("math_drawn"))


def _title_va(dim: str, side: str) -> str:
    # 字号变大时朝远离刻度的方向长
    if dim == "x":
        return "top" if side == "bottom" else "bottom"
    return "bottom"


def _label_at(ax, frame, recipe, dim: str, title: dict, family, va: str) -> None:
    """标题钉在测得的锚点上（`frame` 的轴内坐标，跟着子图走）。"""
    width, height = recipe["size"]
    axis = getattr(ax, f"{dim}axis")
    x, y = _anchor(title, family, va)
    axis.label.set(
        ha=title.get("ha") or "center",
        va=va,
        rotation=title.get("rotation") or 0,
        rotation_mode="anchor",
    )
    box = frame.get_position()
    axis.set_label_coords(
        (x / width - box.x0) / box.width,
        (y / height - box.y0) / box.height,
        transform=frame.transAxes,
    )


def _place_title(fig, ax, recipe, panel, dim: str, title: dict, family) -> None:
    """轴标题尽量用 `labelpad`（刻度文字变大时标题会让开）；沿轴不居中的才钉坐标。"""
    side = panel[dim].get("side") or _SIDES[dim][0]
    _set_label(ax, dim, title, family)
    axis = getattr(ax, f"{dim}axis")
    axis.set_label_position(side)
    va = _title_va(dim, side)
    x, y = _anchor(title, family, va)
    px, py, pw, ph = panel["rect"]
    off = (x - px - pw / 2) if dim == "x" else (y - py - ph / 2)
    if panel["coord"]["kind"] == "polar" or abs(off) > 0.5 or title.get("ha", "center") != "center":
        _label_at(ax, ax, recipe, dim, title, family, va)
        return
    axis.label.set(ha="center", va=va, rotation=title.get("rotation") or 0, rotation_mode="anchor")
    if not hasattr(fig.canvas, "get_renderer"):
        FigureCanvasAgg(fig)
    axis.labelpad = 0
    dpi = fig.dpi
    fig.set_dpi(600)  # 低分辨率下字形取整会让刻度文字的外缘偏出零点几 pt
    axis.get_tightbbox(fig.canvas.get_renderer())  # 这一步把标题放到刻度文字外侧
    at = axis.label.get_transform().transform(axis.label.get_position())
    got = at[1 if dim == "x" else 0] * 72 / fig.dpi
    fig.set_dpi(dpi)
    want = y if dim == "x" else x
    axis.labelpad = got - want if side in ("bottom", "left") else want - got


# ---- 分面条 ---------------------------------------------------------------


class StripBox(BoxStyle.Square):
    """文字底框撑成分面条的整块矩形（pt），跟字号无关。"""

    def __init__(self, text, width, height, dx, dy):
        super().__init__(pad=0)
        self.text, self.width, self.height, self.dx, self.dy = text, width, height, dx, dy

    def __call__(self, x0, y0, width, height, mutation_size):
        unit = mutation_size / self.text.get_fontsize()  # 每 pt 多少显示单位
        w, h = self.width * unit, self.height * unit
        left = x0 + width / 2 + self.dx * unit - w / 2
        low = y0 + height / 2 + self.dy * unit - h / 2
        # 从图上的左上角顺时针走（虚线相位）；文字转了几个直角，局部坐标里的起点就挪几格
        ring = [(left, low + h), (left + w, low + h), (left + w, low), (left, low)]
        k = round(self.text.get_rotation() / 90) % 4
        ring = ring[k:] + ring[:k]
        return Path([*ring, ring[0]], closed=True)


def _add_strip(ax, panel, strip: dict, family) -> None:
    spec = strip["text"]
    px, py, pw, ph = panel["rect"]
    rx, ry, rw, rh = strip["rect"]
    x, y = _anchor(spec, family, "center")
    angle = math.radians(spec.get("rotation") or 0)
    dx, dy = rx + rw / 2 - x, ry + rh / 2 - y
    cos, sin = math.cos(angle), math.sin(angle)
    local = (dx * cos + dy * sin, -dx * sin + dy * cos)  # 底框在文字自己的坐标系里画
    size = (rw, rh) if abs(cos) > abs(sin) else (rh, rw)
    text = ax.text(
        (x - px) / pw,
        (y - py) / ph,
        _label_of(spec),
        transform=ax.transAxes,
        ha="center",
        va="center",
        rotation=spec.get("rotation") or 0,
        rotation_mode="anchor",
        clip_on=False,
        zorder=21,
        **_font(spec, family),
    )
    set_line_gap(text, spec.get("line_gap"))
    fit_width(text, spec.get("math_width"), spec.get("math_drawn"))
    border = strip.get("border") or {}
    text.set_bbox(
        {
            "facecolor": strip.get("facecolor") or "none",
            "edgecolor": border.get("color") or "none",
            "linewidth": border.get("width") or 0,
        }
    )
    box = text.get_bbox_patch()
    box.set_boxstyle(StripBox(text, *size, *local))
    if border.get("dash"):
        box.set_linestyle(dashes(border))
        box.set_capstyle(_CAPS[border.get("cap") or "butt"])
        if strip.get("clip"):  # 虚线边框按全宽给，只露条内那一半
            box.set_clip_on(True)
            box.set_clip_path(
                Rectangle(
                    ((rx - px) / pw, (ry - py) / ph), rw / pw, rh / ph, transform=ax.transAxes
                )
            )
