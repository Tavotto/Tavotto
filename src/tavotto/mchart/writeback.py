"""把修改写回 MATLAB 脚本的副本。

用户的语句不动，只有两处改写：存图调用换成副本里的 ``tavotto_save``，它先套用修改再存进
``<副本名>_figures``，原来的图不会被覆盖；修改本身集中写在文件末尾的 ``tavotto_edit`` 里。
一张图按“第几次存图”认，没存过的按图号认；对象按坐标区与子对象的次序认。写完由共用流程
重跑副本核对，认错对象或 MATLAB 画得不一样都会在那里被拒绝。
"""

from __future__ import annotations

import codecs
import re
from pathlib import Path

from . import Refusal, need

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
    # 公式写法两边不同，先只写普通文字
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

_TEXT = {
    "text": ("String", _plain),
    "fontsize": ("FontSize", _positive),
    "color": ("Color", _color),
    "weight": ("FontWeight", _one_of(normal="normal", bold="bold")),
    "style": ("FontAngle", _one_of(normal="normal", italic="italic")),
    "visible": ("Visible", _switch),
}
_LINE = {
    "color": ("Color", _color),
    "linewidth": ("LineWidth", _positive),
    "linestyle": ("LineStyle", _style),
    "marker": ("Marker", _marker),
    "markersize": ("MarkerSize", _positive),
    "markerfacecolor": ("MarkerFaceColor", _color),
    "markeredgecolor": ("MarkerEdgeColor", _color),
    "label": ("DisplayName", _plain),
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
    "label": ("DisplayName", _plain),
    "visible": ("Visible", _switch),
}
_AREA = {name: _BAR[name] for name in ("facecolor", "label", "visible")}
_AREA_EDGE = {
    "color": ("EdgeColor", _color),
    "linewidth": ("LineWidth", _positive),
    "linestyle": ("LineStyle", _style),
}
_RULE = {name: _LINE[name] for name in ("color", "linewidth", "linestyle", "visible")}
# 来源类型 → {模型系列种类: 属性表}
_SERIES = {
    "Line": {"line": _LINE},
    "ErrorBar": {"line": _LINE, "errorbar": _ERRORBAR},
    "Bar": {"bar": _BAR},
    "ConstantLine": {"line": _RULE},
    "Area": {"band": _AREA, "line": _AREA_EDGE},
}
_AXES = {
    "xlim": ("XLim", _range),
    "ylim": ("YLim", _range),
    "facecolor": ("Color", _color),
}
_TICKS = {"fontsize": ("FontSize", _positive), "color": ("TickLabelColor", _color)}
_LEGEND = {
    "visible": ("Visible", _switch),
    "frameon": ("Box", _switch),
    "facecolor": ("Color", _color),
    "edgecolor": ("EdgeColor", _color),
}


def _place(gid: str, document: dict, sources: dict, owners: dict):
    """``gid`` → (认对象的写法, 属性表, 系列 id 或 "")。"""
    model = document["chart"]["model"]
    if at := re.fullmatch(r"fig\.texts_(\d+)", gid):
        anchor = model["texts"][int(at[1])].get("data_anchor")
        if anchor is None:  # 整页总标题
            raise Blocked("matlab_save_unsupported")
        index = next(i for i, a in enumerate(model["axes"]) if a["id"] == anchor["axes"])
        return f"{_axes(sources, index)}.Title", _TEXT, ""
    found = re.fullmatch(r"axes_(\d+)(?:\.(.+))?", gid)
    if not found:
        raise Blocked("matlab_save_unsupported")
    index, part = int(found[1]), found[2]
    if series := owners.get(gid, "").partition("series:")[2]:
        item = next(s for s in model["series"] if s["id"] == series)
        source = sources["series"].get(series)
        props = _SERIES.get((source or {}).get("type"), {}).get(item["kind"])
        whole = not re.search(r"\.bar_\d+$", gid)
        if props is None or not whole:
            raise Blocked("matlab_save_unsupported")
        return f"{_ax(source['axes'])}@{source['child']}", props, series
    if index >= len(sources["axes"]):  # 色条的坐标轴
        raise Blocked("matlab_save_unsupported")
    ax = _axes(sources, index)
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


def plan(edits: list, document: dict, view: dict, sources: dict) -> list[dict]:
    """每处修改 → ``dict(target, name, value)`` 或 ``dict(reason)``。

    MATLAB 一个属性管着预览里几处时（误差棒的颜色同时是连线与棒的颜色），几处改成一样才写。
    """
    owners, after = view["owners"], view["after"]
    shared: dict = {}
    for gid, values in after.items():
        try:
            target, props, series = _place(gid, document, sources, owners)
        except Blocked:
            continue
        if not series:
            continue
        for prop, value in values.items():
            if prop in props:
                shared.setdefault((target, props[prop][0]), set()).add(str(value).lower())
        if values.get("marker") not in (None, "", "None", "none"):
            # 记号的边宽也用 LineWidth，预览里却另算
            shared.setdefault((target, "LineWidth"), set()).add("marker")
    done = []
    for edit in edits:
        gid, prop, value = edit["gid"], edit["prop"], edit["value"]
        try:
            target, props, series = _place(gid, document, sources, owners)
            if prop not in props:
                raise Blocked("matlab_save_unsupported")
            name, write = props[prop]
            if series and len(shared.get((target, name), ())) > 1:
                raise Blocked("matlab_shared_property")
            done.append(dict(target=target, name=name, value=write(value)))
        except Blocked as no:
            done.append(dict(reason=no.reason))
            continue
        seen = after.get(gid, {})
        if name == "Color" and series and seen.get("marker") not in (None, "", "None", "none"):
            # 记号的颜色可能跟着线走：按预览里的样子写明，线改色时记号不受牵连
            done[-1]["also"] = [
                (_LINE[p][0], _color(seen[p])) for p in ("markerfacecolor", "markeredgecolor")
            ]
    return done


def _statements(records: list) -> list[str]:
    lines = ["ax = findall(fig, 'Type', 'axes');"]
    for record in records:
        target, name, value = (record["locators"][0][k] for k in ("target", "name", "value"))
        if "@" in target:
            ax, _, child = target.partition("@")
            lines.append(f"h = allchild({ax}); h = h({child});")
            target = "h"
        pairs = [(name, value), *record["locators"][0].get("also", [])]
        if name == "String":
            pairs.append(("Interpreter", "'none'"))
        line = f"set({target}, " + ", ".join(f"'{n}', {v}" for n, v in pairs) + ");"
        if target.endswith("Axis") and name == "FontSize":
            # 轴标题的字号默认跟着刻度走，预览里两者各管各的
            lines += [f"size = {target}.Label.FontSize;", line, f"{target}.Label.FontSize = size;"]
        else:
            lines.append(line)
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
