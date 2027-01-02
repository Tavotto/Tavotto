"""把修改写回 MATLAB 脚本的副本。

用户的语句不动，只有两处改写：存图调用换成副本里的 ``tavotto_save``，它先套用修改再存进
``<副本名>_figures``，原来的图不会被覆盖；修改本身集中写在文件末尾的 ``tavotto_edit`` 里。
一张图按“第几次存图”认，没存过的按图号认；对象按坐标区与子对象的次序认。写完由共用流程
重跑副本核对，认错对象或 MATLAB 画得不一样都会在那里被拒绝。
"""

from __future__ import annotations

import codecs
import math
import re
from pathlib import Path

from ..engine.chartmodel import series_color_scale
from . import Refusal, need, texmarkup

_MARK = "% ===== Tavotto edits ====="
_END = "    % tavotto: more edits go above this line"
_SAVERS = ("saveas", "print", "exportgraphics", "savefig", "hgexport", "exportapp")

_HELPERS = """
{mark}
% These functions change the figures at the moment they are saved. Images go to
% "<script>_figures" next to this file, so the original images stay as they are.
function tavotto_save(saver, varargin)
count = getappdata(groot, 'tavotto_saves') + 1;
setappdata(groot, 'tavotto_saves', count);
fig = get(groot, 'CurrentFigure');
at = 1;
if isscalar(varargin{{1}}) && ~ischar(varargin{{1}}) && ~isstring(varargin{{1}}) && isgraphics(varargin{{1}})
    fig = ancestor(varargin{{1}}, 'figure');
    at = 2;
elseif strcmp(saver, 'print') && startsWith(varargin{{1}}, '-f')
    picked = sscanf(char(varargin{{1}}), '-f%d');
    if ~isempty(picked), fig = findall(groot, 'Type', 'figure', 'Number', picked); end
end
tavotto_edit(count, fig);
while startsWith(varargin{{at}}, '-'), at = at + 1; end
folder = [mfilename('fullpath') '_figures'];
if ~isfolder(folder), mkdir(folder); end
[~, name, extension] = fileparts(char(varargin{{at}}));
varargin{{at}} = fullfile(folder, [name extension]);
feval(saver, varargin{{:}});
end

function tavotto_edit(count, fig)
{end}
end
"""


class Blocked(ValueError):
    """这一项写不了；``reason`` 进写回记录。"""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def _text(value: str) -> str:
    if value.isascii():
        return "'" + value.replace("'", "''") + "'"
    # 脚本可能不是 UTF-8，MATLAB 按哪种编码读又随系统变：非英文字符写成码位
    units = value.encode("utf-16-le")
    codes = [int.from_bytes(units[i : i + 2], "little") for i in range(0, len(units), 2)]
    return f"char([{' '.join(map(str, codes))}])"


def _color(value) -> str:
    if value == "none":
        return "'none'"
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", str(value)):
        raise Blocked("matlab_value_unsupported")
    return "[" + " ".join(f"{int(value[i : i + 2], 16) / 255:.4g}" for i in (1, 3, 5)) + "]"


def _number(value) -> str:
    return f"{value:.10g}"


def _positive(value) -> str:
    if not value > 0:  # MATLAB 不收零线宽、零字号
        raise Blocked("matlab_value_unsupported")
    return _number(value)


def _switch(value) -> str:
    return "'on'" if value else "'off'"


def _range(value) -> str:
    low, high = value
    if not low < high:
        raise Blocked("matlab_value_unsupported")
    return f"[{low:.15g} {high:.15g}]"


def _plain(value: str) -> str:
    if "\n" in value:
        raise Blocked("matlab_formula_text")
    try:
        return _text(texmarkup.markup(value)[0])
    except ValueError:
        raise Blocked("matlab_formula_text") from None


def _name(value: str) -> str:
    # 图例名的解释方式由图例统一定，单独一条说不清
    if re.search(r"[$\\^_{}\n]", value):
        raise Blocked("matlab_formula_text")
    return _text(value)


def _one_of(**names):
    def write(value):
        if str(value) not in names:
            raise Blocked("matlab_value_unsupported")
        return _text(names[str(value)])

    return write


_STYLES = {"-": "-", "--": "--", ":": ":", "-.": "-.", "None": "none", "none": "none"}
_style = _one_of(**_STYLES)
_MARKERS = {"o": "o", "+": "+", "x": "x", "s": "s", "D": "d", "None": "none", "none": "none"}
_marker = _one_of(**(_MARKERS | {m: m for m in "^v<>"}))


def _steps(values) -> str:
    if not values or sorted(values) != list(values) or len(set(values)) != len(values):
        raise Blocked("matlab_value_unsupported")
    return "[" + " ".join(f"{v:.15g}" for v in values) + "]"


def _area_of(value) -> str:
    return _number(float(_positive(value)) ** 2)


_way = _one_of(**{"False": "normal", "True": "reverse"})

_TEXT = {
    "text": ("String", _plain),
    "fontsize": ("FontSize", _positive),
    "color": ("Color", _color),
    "weight": ("FontWeight", _one_of(normal="normal", bold="bold")),
    "style": ("FontAngle", _one_of(normal="normal", italic="italic")),
    "visible": ("Visible", _switch),
}
# 参考线上的文字没有单独的显隐开关
_NOTES = {
    "Text": _TEXT,
    "ConstantLine": {name: _TEXT[name] for name in ("fontsize", "weight", "style")}
    | {"text": ("Label", _plain), "color": ("LabelColor", _color)},
}
_LINE = {
    "color": ("Color", _color),
    "linewidth": ("LineWidth", _positive),
    "linestyle": ("LineStyle", _style),
    "marker": ("Marker", _marker),
    "markersize": ("MarkerSize", _positive),
    "markerfacecolor": ("MarkerFaceColor", _color),
    "markeredgecolor": ("MarkerEdgeColor", _color),
    "label": ("DisplayName", _name),
    "visible": ("Visible", _switch),
}
_ERRORBAR = {
    "color": ("Color", _color),
    "ecolor": ("Color", _color),
    "linewidth": ("LineWidth", _positive),
    "cap_thickness": ("LineWidth", _positive),
    "capsize": ("CapSize", _number),
    "visible": ("Visible", _switch),
}
_BAR = {
    "facecolor": ("FaceColor", _color),
    "edgecolor": ("EdgeColor", _color),
    "linewidth": ("LineWidth", _positive),
    "label": ("DisplayName", _name),
    "visible": ("Visible", _switch),
}
# 箱线图各部件同属一个对象；箱框、须与离群点的线宽是同一个属性
_BOX = {
    "body": {
        "facecolor": ("BoxFaceColor", _color),
        "edgecolor": ("BoxEdgeColor", _color),
        "linewidth": ("LineWidth", _positive),
        "label": ("DisplayName", _name),
    },
    "median": {
        "color": ("BoxMedianLineColor", _color),
        "linewidth": ("LineWidth", _positive),
    },
    "outliers": {
        "marker": ("MarkerStyle", _marker),
        "markersize": ("MarkerSize", _positive),
        "markeredgecolor": ("MarkerColor", _color),
    },
}
_BOX_WHISKER = {
    "color": ("WhiskerLineColor", _color),
    "linewidth": ("LineWidth", _positive),
    "linestyle": ("WhiskerLineStyle", _style),
}
_BOX |= dict.fromkeys(("upper", "lower", "high_cap", "low_cap"), _BOX_WHISKER)
# 缺省时后者跟着前者变色；预览里各管各的，改前者时把后者按预览写明
_BOX_FOLLOWERS = {
    "BoxFaceColor": ("BoxEdgeColor", "BoxMedianLineColor", "MarkerColor"),
    "BoxEdgeColor": ("BoxMedianLineColor",),
}
_AREA = {name: _BAR[name] for name in ("facecolor", "label", "visible")}
_AREA_EDGE = {
    "color": ("EdgeColor", _color),
    "linewidth": ("LineWidth", _positive),
    "linestyle": ("LineStyle", _style),
}
_SCATTER = {
    name: _LINE[name]
    for name in ("marker", "markerfacecolor", "markeredgecolor", "label", "visible")
} | {"markersize": ("SizeData", _area_of)}
# 每点一个数值、按色阶取色的散点：颜色归色阶管
_MAPPED = {name: ("CLim", _range) for name in ("vmin", "vmax")} | {"visible": ("Visible", _switch)}
_IMAGE = {"visible": ("Visible", _switch), "vmin": ("CLim", _range), "vmax": ("CLim", _range)}
# 单根柱：只有填色能各管各的
_ONE_BAR = {"facecolor": ("CData", _color)}
_RULE = {name: _LINE[name] for name in ("color", "linewidth", "linestyle", "visible")}
# 针与记号同色同粗，是一个对象；只有记号自己的几样能单独改
_STEM = {name: _LINE[name] for name in ("marker", "markersize", "markerfacecolor")}
# 来源类型 → {模型系列种类: 属性表}
_SERIES = {
    "Line": {"line": _LINE},
    "ErrorBar": {"line": _LINE, "errorbar": _ERRORBAR},
    "Bar": {"bar": _BAR},
    "ConstantLine": {"line": _RULE},
    "Area": {"band": _AREA, "line": _AREA_EDGE},
    "Scatter": {"line": _SCATTER, "scatter": _MAPPED},
    "Image": {"image": _IMAGE},
    "Surface": {"image": _IMAGE},
    "Histogram": {"bar": _BAR},
    "Patch": {"band": _AREA, "region": _BAR, "line": _AREA_EDGE},
    "Stem": {"line": _STEM},
}
_AXES = {
    "xlim": ("XLim", _range),
    "ylim": ("YLim", _range),
    "facecolor": ("Color", _color),
    "invert_x": ("XDir", _way),
    "invert_y": ("YDir", _way),
}
# 双纵轴：纵向的几项写到各自的那根轴上，不必切换当前一侧
_RULER = {"ylim": ("Limits", _range), "invert_y": ("Direction", _way)}
_TICKS = {
    "fontsize": ("FontSize", _positive),
    "color": ("TickLabelColor", _color),
    # 刻度的几种定法都写成画面上的那几个位置
    "major_mode": ("TickValues", _steps),
    "major_step": ("TickValues", _steps),
    "major_values": ("TickValues", _steps),
}
_BARSCALE = {
    "tick_fontsize": ("FontSize", _positive),
    "tick_color": ("Color", _color),
    "outline_color": ("Color", _color),
    "outline_width": ("LineWidth", _positive),
}
_BARSCALE_TICKS = {
    "fontsize": ("FontSize", _positive),
    "color": ("Color", _color),
    "mark_color": ("Color", _color),
    "width": ("LineWidth", _positive),
    **{name: ("Ticks", _steps) for name in ("major_mode", "major_step", "major_values")},
}
_LEGEND = {
    "fontsize": ("FontSize", _positive),
    "visible": ("Visible", _switch),
    "frameon": ("Box", _switch),
    "facecolor": ("Color", _color),
    "edgecolor": ("EdgeColor", _color),
}


def _place(gid: str, document: dict, sources: dict, owners: dict, prop: str = ""):
    """``gid`` → (认对象的写法, 属性表, 系列 id 或 "")。"""
    model = document["chart"]["model"]
    if at := re.fullmatch(r"fig\.texts_(\d+)", gid):
        item = model["texts"][int(at[1])]
        anchor, source = item.get("data_anchor"), sources.get("texts", {}).get(item.get("id"))
        if isinstance(source, dict):  # 写在坐标区里的文字
            if source["type"] not in _NOTES:
                raise Blocked("matlab_save_unsupported")
            return f"{_ax(source['axes'])}@{source['child']}", _NOTES[source["type"]], ""
        if anchor is None:  # 整页总标题
            if not source:
                raise Blocked("matlab_save_unsupported")
            return source, _TEXT, ""
        index = next(i for i, a in enumerate(model["axes"]) if a["id"] == anchor["axes"])
        return f"{_axes(sources, index)}.{source or 'Title'}", _TEXT, ""
    found = re.fullmatch(r"axes_(\d+)(?:\.(.+))?", gid)
    if not found:
        raise Blocked("matlab_save_unsupported")
    index, part = int(found[1]), found[2]
    if series := owners.get(gid, "").partition("series:")[2]:
        item = next(s for s in model["series"] if s["id"] == series)
        source = sources["series"].get(series)
        props = _SERIES.get((source or {}).get("type"), {}).get(item["kind"])
        if box := item.get("quartile_box") or item.get("notched_box"):
            props = _BOX[box["part"]]
            first = next(
                s["id"]
                for s in model["series"]
                if s["x"] == item["x"] and s["kind"] == item["kind"]
            )
            if item["kind"] == "region" and item["id"] != first:  # 再画一遍的箱框没有填色
                props = {k: v for k, v in props.items() if k != "facecolor"}
        if props is None:
            raise Blocked("matlab_save_unsupported")
        target = f"{_ax(source['axes'])}@{source['child']}"
        if one := re.search(r"\.bar_(\d+)$", gid):
            if source["type"] != "Bar":  # 直方图只有一种颜色
                raise Blocked("matlab_save_unsupported")
            return f"{target}#{int(one[1]) + 1}", _ONE_BAR, ""
        return target, props, series
    if index >= len(sources["axes"]):  # 色条的坐标轴排在所有子图之后
        scales = [s for s in model["series"] if "cbar_node" in s]
        if index - len(sources["axes"]) >= len(scales):
            raise Blocked("matlab_save_unsupported")
        owner = scales[index - len(sources["axes"])]["axes"]
        own = next(i for i, a in enumerate(model["axes"]) if a["id"] == owner)
        if part == "title":
            return f"{_axes(sources, own)}.Colorbar.Label", _TEXT, ""
        props = {"colorbar": _BARSCALE, "yticks": _BARSCALE_TICKS, "xticks": _BARSCALE_TICKS}
        if part not in props:
            raise Blocked("matlab_save_unsupported")
        return f"{_axes(sources, own)}.Colorbar", props[part], "colorbar"
    ax = _axes(sources, index)
    if side := (sources.get("sides") or [None] * (index + 1))[index]:
        ruler = f"{ax}.YAxis({1 + (side == 'right')})"
        if part is None:
            return (ruler, _RULER, "") if prop in _RULER else (ax, _AXES, "")
        if part == "ylabel":
            return f"{ruler}.Label", _TEXT, ""
        if part == "yticks":
            return ruler, _TICKS, ""
    if part is None:
        return ax, _AXES, ""
    if part in ("xlabel", "ylabel"):
        return f"{ax}.{part[0].upper()}Label", _TEXT, ""
    if part in ("xticks", "yticks"):
        return f"{ax}.{part[0].upper()}Axis", _TICKS, ""
    if part == "legend":
        return f"{ax}.Legend", _LEGEND, ""
    raise Blocked("matlab_save_unsupported")


def _ax(index) -> str:
    if not index:
        raise Blocked("matlab_save_unsupported")
    return f"ax({index})"


def _axes(sources, index) -> str:
    return _ax(sources["axes"][index])


def _inside(gid: str, after: dict) -> list:
    """轴范围内的主刻度；预览里范围外也可能列着一两个，不画。"""
    axes, _, part = gid.rpartition(".")
    bar = after.get(f"{axes}.colorbar")
    low, high = sorted((bar["vmin"], bar["vmax"]) if bar else after[axes][f"{part[0]}lim"])
    slack = (high - low) * 1e-9
    return [v for v in after[gid]["major_values"] if low - slack <= v <= high + slack]


def _side(model: dict, series: str, sources: dict) -> str | None:
    """系列画在双纵轴的哪一侧；不是双纵轴时为空。"""
    own = next((s["axes"] for s in model["series"] if s["id"] == series), None)
    at = next((i for i, a in enumerate(model["axes"]) if a["id"] == own), None)
    sides = sources.get("sides") or []
    return sides[at] if at is not None and at < len(sides) else None


def _scale_ticks(model: dict, series: str, after: dict) -> list:
    """``series`` 的色条上画出的刻度；没有色条时为空。"""
    scales = [s["id"] for s in model["series"] if "cbar_node" in s]
    bars = sorted((g for g in after if g.endswith(".colorbar")), key=lambda g: int(g[5:-9]))
    if series not in scales or len(bars) != len(scales):
        return []
    axes = bars[scales.index(series)].removesuffix(".colorbar")
    gid = next((g for g in (f"{axes}.yticks", f"{axes}.xticks") if g in after), None)
    return _inside(gid, after) if gid else []


def _small_scale_ticks(model: dict, series: str, limits: list) -> list:
    """色条上没有文字的短刻度，只留新范围里的。"""
    spec = next(series_color_scale(s) or {} for s in model["series"] if s["id"] == series)
    low, high = limits
    return [v for v in spec.get("colorbar_minor_ticks", {}).get("values", ()) if low <= v <= high]


def _held(gid: str, prop: str, name: str, after: dict, sources: dict, edits: list, model) -> list:
    """改一根轴的范围时 MATLAB 会重选它的刻度，还会按露出来的数据重定另一根轴：都按预览写明。"""
    held = []
    axis = model["axes"][int(gid.removeprefix("axes_"))]
    exact = [t["value"] for t in axis.get("fixed_ticks", {}).get(prop[0], {}).get("major", [])]
    if (ticks := f"{gid}.{prop[0]}ticks") in after and "major_values" in after[ticks]:
        taken = any(e["gid"] == ticks and e["prop"].startswith("major_") for e in edits)
        if (at := _inside(ticks, after)) and not taken:
            # 画面上的刻度位置只记到小数后六位，日期差这一点就是另一分钟
            at = [next((v for v in exact if abs(v - a) <= 1e-6), a) for a in at]
            held.append(
                ("TickValues" if name == "Limits" else f"{prop[0].upper()}Tick", _steps(at))
            )
    dated = prop[0] in _units(gid, sources)
    if not dated and prop[0] in axis.get("fixed_ticks", {}) and axis[prop[0] + "scale"] == "linear":
        # 数量级变了 MATLAB 会另选公共倍数（×10ⁿ），预览里的倍数不变
        power = round(math.log10(axis.get("tick_divisors", {}).get(prop[0], 1)))
        held.append(("Exponent" if name == "Limits" else f"{prop[0].upper()}Axis.Exponent", power))
    other = "ylim" if prop == "xlim" else "xlim"
    # 双纵轴的两根各有范围，坐标区上的 YLim 只管其中一根
    paired = (sources.get("sides") or [None])[int(gid.removeprefix("axes_")) :][:1] not in (
        [],
        [None],
    )
    if not paired and other in after.get(gid, {}):
        if not any(e["gid"] == gid and e["prop"] == other for e in edits):
            held.append((_AXES[other][0], _range(sorted(after[gid][other]))))
    return held


def _units(gid: str, sources: dict) -> dict:
    """这个坐标区里哪根轴是日期、时长或类别：``{"x": ["date", 文字格式]}``。"""
    index = re.match(r"axes_(\d+)(\.[xy]ticks)?$", gid)
    return ((sources.get("units") or [])[int(index[1]) :][:1] or [{}])[0] if index else {}


_ON_AXIS = {"XLim": "x", "XTick": "x", "YLim": "y", "YTick": "y"}


def _in_units(gid: str, prop: str, found: dict, sources: dict) -> None:
    """日期轴、时长轴上的范围与刻度换回 ``datetime`` / ``seconds``；文字格式按画面上的写明。"""
    units = _units(gid, sources)
    if not units:
        return
    own = gid.partition(".")[2][:1] or prop[0]

    def named(name):  # 类别轴只认类别名，位置数字写不进去
        dim = _ON_AXIS.get(name, own if name in ("Limits", "TickValues") else None)
        return units.get(dim, [None])[0] == "category"

    if named(found["name"]):
        found.clear()
        found["reason"] = "matlab_save_unsupported"
        return
    if "also" in found:  # 没改的那根轴本来就不用写
        found["also"] = [pair for pair in found["also"] if not named(pair[0])]

    def convert(pair):
        name, value = pair
        dim = _ON_AXIS.get(name, own if name in ("Limits", "TickValues") else None)
        kind = units.get(dim, [None])[0]
        if kind == "date":
            # 以天记的小数差一点就会显示成前一分钟：取整到毫秒
            value = f"datetime(round({value} * 86400, 3), 'ConvertFrom', 'posixtime')"
        elif kind == "duration":
            value = f"seconds({value})"
        return name, value

    found["value"] = convert((found["name"], found["value"]))[1]
    if "also" in found:
        found["also"] = [convert(pair) for pair in found["also"]]
    if prop in ("xlim", "ylim") and own in units:  # 范围变了 MATLAB 会另选日期的写法
        name = "TickLabelFormat"
        name = name if found["name"] == "Limits" else f"{own.upper()}Axis.{name}"
        found["also"].append((name, _text(units[own][1])))


def plan(edits: list, document: dict, view: dict, sources: dict) -> list[dict]:
    """每处修改 → ``dict(target, name, value)`` 或 ``dict(reason)``。

    MATLAB 一个属性管着预览里几处时（误差棒的颜色同时是连线与棒的颜色），几处改成一样才写。
    """
    owners, after, model = view["owners"], view["after"], document["chart"]["model"]
    shared: dict = {}
    # 来源的记号没有描边：预览里描边宽是零，写了颜色 MATLAB 反而会多画一圈
    unrimmed = {s["id"] for s in model["series"] if s.get("style", {}).get("markeredgewidth") == 0}
    for gid, values in after.items():
        try:
            target, props, series = _place(gid, document, sources, owners)
        except Blocked:
            continue
        if not series:
            continue
        for prop, value in values.items():
            if prop in props:
                name = props[prop][0]
                if name not in ("CLim", "Ticks"):  # 这两项几处合起来才是一个值
                    shared.setdefault((target, name), set()).add(str(value).lower())
        if props is _BOX["outliers"]:
            continue  # 离群点的边宽恒为 1，不归 LineWidth 管
        if values.get("marker") not in (None, "", "None", "none"):
            # 记号的边宽也用 LineWidth，预览里却另算
            shared.setdefault((target, "LineWidth"), set()).add("marker")
    done = []
    for edit in edits:
        gid, prop, value = edit["gid"], edit["prop"], edit["value"]
        try:
            target, props, series = _place(gid, document, sources, owners, prop)
            if prop not in props:
                raise Blocked("matlab_save_unsupported")
            name, write = props[prop]
            if series and len(shared.get((target, name), ())) > 1:
                raise Blocked("matlab_shared_property")
            if name in ("TickValues", "Ticks"):
                if prop == "major_mode" and value == "auto":
                    raise Blocked("matlab_save_unsupported")
                value = _inside(gid, after)
            elif name == "CLim":  # MATLAB 两端一起写
                value = [after[gid]["vmin"], after[gid]["vmax"]]
                target = target.partition("@")[0]  # 色阶范围是坐标区的
            if name == "MarkerEdgeColor" and series in unrimmed:
                value = "none"
            done.append(dict(target=target, name=name, value=write(value)))
            if name == "String":
                tex = "'tex'" if texmarkup.markup(value)[1] else "'none'"
                done[-1]["also"] = [("Interpreter", tex)]
        except Blocked as no:
            done.append(dict(reason=no.reason))
            continue
        if prop in ("xlim", "ylim"):
            done[-1]["also"] = _held(gid, prop, name, after, sources, edits, model)
        _in_units(gid, prop, done[-1], sources)
        if name == "CLim" and (side := _side(model, series, sources)):
            done[-1]["side"] = side  # 双纵轴两侧各有一份色阶范围，写的是当前一侧的
        if name == "CLim" and (ticks := _scale_ticks(model, series, after)):
            # MATLAB 换了范围会重选色条刻度，预览里的刻度留在原处
            done[-1]["ticks"] = _steps(ticks)
            if small := _small_scale_ticks(model, series, value):
                done[-1]["small_ticks"] = _steps(small)
        if name in _BOX_FOLLOWERS:
            held = {n: shared.get((target, n), ()) for n in _BOX_FOLLOWERS[name]}
            done[-1]["also"] = [(n, _color(*v)) for n, v in held.items() if len(v) == 1]
        seen = after.get(gid, {})
        if name == "Color" and series and seen.get("marker") not in (None, "", "None", "none"):
            # 记号的颜色可能跟着线走：按预览里的样子写明，线改色时记号不受牵连
            done[-1]["also"] = [
                (_LINE[p][0], _color("none" if p[6] == "e" and series in unrimmed else seen[p]))
                for p in ("markerfacecolor", "markeredgecolor")
            ]
    return done


_HEADINGS = {"sgtitle": "h = findall(fig, 'Type', 'subplottext');"} | {
    f"tiledlayout.{name}": f"h = findall(fig, 'Type', 'tiledlayout'); h = h.{name};"
    for name in ("Title", "XLabel", "YLabel")
}


def _statements(records: list) -> list[str]:
    lines = ["ax = findall(fig, 'Type', 'axes');"]
    for record in records:
        target, name, value = (record["locators"][0][k] for k in ("target", "name", "value"))
        if target in _HEADINGS:
            lines.append(_HEADINGS[target])
            target = "h"
        elif "@" in target:
            ax, _, child = target.partition("@")
            child, _, row = child.partition("#")
            lines.append(f"h = allchild({ax}); h = h({child});")
            target = "h"
            if row:  # 单根柱的颜色在 CData 里，先让每根都照原来的颜色
                lines += [
                    "if ~strcmp(h.FaceColor, 'flat')",
                    "    h.CData = repmat(h.FaceColor, numel(h.YData), 1); h.FaceColor = 'flat';",
                    "end",
                    f"h.CData({row}, :) = {value};",
                ]
                continue
        pairs = [(name, value), *record["locators"][0].get("also", [])]
        if held := record["locators"][0].get("ticks"):
            lines.append(f"set({target}.Colorbar, 'Ticks', {held});")
        if held := record["locators"][0].get("small_ticks"):
            lines.append(f"{target}.Colorbar.Ruler.MinorTickValues = {held};")
        if side := record["locators"][0].get("side"):
            lines += [f"side = {target}.YAxisLocation;", f"yyaxis({target}, '{side}');"]
        line = f"set({target}, " + ", ".join(f"'{n}', {v}" for n, v in pairs if "." not in n) + ");"
        if re.search(r"Axis(\(\d\))?$", target) and name == "FontSize":
            # 轴标题的字号默认跟着刻度走，预览里两者各管各的
            lines += [f"size = {target}.Label.FontSize;", line, f"{target}.Label.FontSize = size;"]
        elif target.endswith(".Colorbar") and name in ("FontSize", "Color"):
            held = f"{target}.Label.{name}"  # 色条标题默认也跟着走
            lines += [f"kept = {held};", line, f"{held} = kept;"]
        else:
            lines.append(line)
        lines += [f"{target}.{n} = {v};" for n, v in pairs if "." in n]
        if side:
            lines.append(f"yyaxis({target}, side);")
    return lines


def _decoded(data: bytes) -> tuple[str, str, bytes]:
    bom = codecs.BOM_UTF8 if data.startswith(codecs.BOM_UTF8) else b""
    for codec in ("utf-8", "gbk"):
        try:
            return data[len(bom) :].decode(codec), codec, bom
        except UnicodeDecodeError:
            continue
    raise Refusal("matlab_script_encoding")


def _first_function(lines: list[str]) -> int:
    """第一个本地函数的行号；没有就是文件末尾。块注释里的不算。"""
    depth = 0
    for index, line in enumerate(lines):
        word = line.strip()
        if word in ("%{", "#{"):
            depth += 1
        elif word in ("%}", "#}"):
            depth = max(depth - 1, 0)
        elif not depth and re.match(r"function\b", word):
            return index
    return len(lines)


def _wrapped(line: str, name: str) -> str:
    found = list(re.finditer(rf"(?:^|(?<=[;,]))(\s*){name}\s*\(", line))
    need(len(found) == 1, "matlab_save_call", call=name)
    at = found[0]
    return f"{line[: at.start()]}{at[1]}tavotto_save('{name}', {line[at.end() :]}"


def check_saves(before: dict, after: dict, script: str) -> None:
    """副本的每次存图都落在它自己的 ``_figures`` 目录，次数与先后同原脚本；否则会覆盖原图。"""
    folder = Path(script).stem + "_figures"
    one, two = (
        [(s["name"], re.split(r"[\\/]", s["file"])) for s in _list(run.get("saves"))]
        for run in (before, after)
    )
    need(
        [(name, file[-1]) for name, file in one] == [(name, file[-1]) for name, file in two]
        and all(len(file) > 1 and file[-2] == folder for _, file in two),
        "matlab_save_call",
        call=", ".join(sorted({name for name, _ in one})),
    )


def _list(value) -> list:
    # MATLAB 的 jsonencode 把只有一项的列表写成那一项
    return value if isinstance(value, list) else [value] if value else []


def copy_bytes(data: bytes, run: dict, chosen: dict, records: list, beside: Path | None) -> bytes:
    """副本的字节。``run`` 是 ``result.json``；``chosen`` 是其中这张图；副本不与原脚本同目录时
    ``beside`` 给原目录，好让数据与函数仍找得到。"""
    text, codec, bom = _decoded(data)
    eol = "\r\n" if text.count("\r\n") * 2 > text.count("\n") else "\n"
    lines = text.replace("\r\n", "\n").split("\n")
    script, saves = Path(run["script"]).name, _list(run.get("saves"))
    mine = [n for n, s in enumerate(saves, 1) if s["figure"] and s["figure"] == chosen["number"]]
    need(chosen["number"], "matlab_figure_unnumbered")
    need(all(saves[n - 1]["looks"] == chosen["looks"] for n in mine), "matlab_figure_changed_later")
    # 没存过的图在副本里按图号认；中途关过图，单独运行时的图号就不一样了
    need(mine or not run.get("closed"), "matlab_figure_closed")
    names: dict = {}
    for save in saves:
        need(
            save["name"] in _SAVERS and save["file"] and Path(save["script"]).name == script,
            "matlab_save_call",
            call=save["name"],
        )
        base = re.split(r"[\\/]", save["file"])[-1].lower()
        # 几处存到不同目录的同名图，收进一个目录会互相覆盖
        need(names.setdefault(base, save["file"]) == save["file"], "matlab_save_names", name=base)
    started = any(line.strip() == _MARK for line in lines)
    for number, name in {(s["line"], s["name"]) for s in saves}:
        if f"tavotto_save('{name}'" not in lines[number - 1]:
            lines[number - 1] = _wrapped(lines[number - 1], name)
    if not started:
        stop = _first_function(lines)
        need(
            any(line.strip() and not line.strip().startswith("%") for line in lines[:stop]),
            "matlab_function_file",
        )
        head, tail = "setappdata(groot, 'tavotto_saves', 0);", "tavotto_edit(0, []);"
        lines = [head, *lines[:stop], tail, *lines[stop:]]
        lines += _HELPERS.format(mark=_MARK, end=_END).strip("\n").split("\n")
        lines.append("")
    if beside is not None:
        lines.insert(0, f"addpath({_text(str(beside))});")
    if mine:
        opening = f"if any(count == [{' '.join(map(str, mine))}])"
        body = _statements(records)
    else:
        opening = f"if count == 0 && ~isempty(findall(groot, 'Type', 'figure', 'Number', {chosen['number']}))"
        body = [f"fig = findall(groot, 'Type', 'figure', 'Number', {chosen['number']});"]
        body += _statements(records)
    end = max(i for i, line in enumerate(lines) if line == _END)
    lines[end:end] = [f"    {opening}", *(f"        {line}" for line in body), "    end"]
    return bom + eol.join(lines).encode(codec)
