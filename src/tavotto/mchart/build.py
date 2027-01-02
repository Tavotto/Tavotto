"""提取结果（``matlab_chart.m`` 写出的 JSON）→ 待标定的图表草稿。

字号与位置以来源机器的导出页为准：同一字号在不同屏幕缩放下导出值不同，脚本里的原值另记在
``nominal_sizes``。
"""

from __future__ import annotations

import functools
import math

from ..rendercore.svgfonts import cjk_substitute
from . import Refusal, claims, key, need

_LINE_STYLES = {(False, False): "--", (True, False): ":"}
_MARKERS = {m: m for m in ("o", "s", "+", "x", "^", "v", "<", ">", "D", "*", "_", "|")}
_MARKERS["hexagram"] = _MARKERS["asterisk"] = "*"
# 六角星没有现成的记号名，按它实际的轮廓画（R2025a 实测是正六角星，外接圆直径 = 记号大小）
_HEXAGRAM = [
    [-1, -0.5], [-0.333333, -0.5], [0, -1], [0.333333, -0.5], [1, -0.5], [0.57735, 0],
    [1, 0.5], [0.333333, 0.5], [0, 1], [-0.333333, 0.5], [-1, 0.5], [-0.57735, 0], [-1, -0.5],
]  # fmt: skip
# 星号是过中心的四条线（轴向臂长 = 记号大小，斜向同长），不是实心五角星。记号名与共用图表里
# 其它来源的星号一致记 "*"
_ASTERISK = [
    [[-1, 0], [1, 0]], [[0, -1], [0, 1]],
    [[-0.707107, -0.707107], [0.707107, 0.707107]], [[-0.707107, 0.707107], [0.707107, -0.707107]],
]  # fmt: skip
_OUTLINED = {"hexagram": (0.866025, [_HEXAGRAM]), "asterisk": (1, _ASTERISK)}  # 宽、轮廓
# 三角是正三角形，重心在数据点上；菱形同样要给宽高：(宽, 高, 横移, 纵移)，单位为记号大小
_TRIANGLES = {
    "^": (2 / 3**0.5, 1, 0, 1 / 6),
    "v": (2 / 3**0.5, 1, 0, -1 / 6),
    "<": (1, 2 / 3**0.5, -1 / 6, 0),
    ">": (1, 2 / 3**0.5, 1 / 6, 0),
    "D": (1, 1.3303, 0, 0),  # 菱形比宽高出三分之一
}


def _color(value):
    if not value:
        return "none"
    return value[:7] if value.upper().endswith("FF") else value


def _opaque(value, what):
    need(not value or value.upper().endswith("FF"), "matlab_not_supported", what=what)
    return _color(value)


def _sizes(ref: dict, area=(-math.inf, -math.inf, math.inf, math.inf)) -> dict:
    found: dict = {}
    for item in ref["texts"]:
        x, y = (item["box"][0] + item["box"][2]) / 2, (item["box"][1] + item["box"][3]) / 2
        if not (area[0] <= x <= area[2] and area[1] <= y <= area[3]):
            continue
        # 同样的字可能又作上下标出现：正文字号是大的那个
        found[item["key"]] = max(found.get(item["key"], 0), round(item["size"], 4))
    return found


def _drawn(ref: dict, rect: list) -> list:
    """来源落笔对齐像素格，和它报的位置差零点几磅：以导出页上画出来的框为准。"""
    x, y, w, h = rect
    want = (x, y, x + w, y + h)
    near = []
    for item in [*ref["fills"], *ref["strokes"]]:
        if "box" in item:
            box = item["box"]
        else:
            xs, ys = [p[0] for p in item["points"]], [p[1] for p in item["points"]]
            box = (min(xs), min(ys), max(xs), max(ys))
        box = tuple(box)
        off = max(abs(a - b) for a, b in zip(box, want))
        if off < 1.5:
            near.append((off, box))
    if not near:
        return rect
    box = min(near)[1]
    return [round(v, 4) for v in (box[0], box[1], box[2] - box[0], box[3] - box[1])]


def _grid_strip(box, panels) -> bool:
    """横贯或纵贯一个绘图区的细条：导出页上的网格线。"""
    size = (box[2] - box[0], box[3] - box[1])
    return any(
        abs(size[d] - p["rect"][2 + d]) < 1.5 and size[1 - d] < 3 for p in panels for d in (0, 1)
    )


_BESIDE = 60  # pt；轴标题离绘图框不会更远，找不到时再看整页


class _Draft:
    def __init__(self, ref):
        self.ref, self.sizes = ref, _sizes(ref)
        self.overrides: list = []
        self.nominal: dict = {}
        self.at = 0  # 正在写第几个子图：``axes_0`` 开头的 gid 换成它

    def gid(self, gid: str) -> str:
        return f"axes_{self.at}{gid[6:]}" if gid.startswith("axes_0") else gid

    def put(self, gid, **values):
        gid = self.gid(gid)
        self.overrides.extend(
            dict(gid=gid, prop=k, value=round(v, 4) if isinstance(v, float) else v)
            for k, v in values.items()
        )

    def size(self, gid, text, nominal, area=None):
        """画面用导出页上量到的字号，原值记下。``area``：先在这一块里找，别处同样的字可能是另一号。"""
        self.nominal[self.gid(gid)] = nominal
        if area and (found := _sizes(self.ref, area).get(key(text))) is not None:
            return found
        if (found := self.sizes.get(key(text))) is not None:
            return found
        # 带上下标的一行在页上断成几段：按认到的最长一段定字号，短段可能是别处的同一个字
        pieces = [(len(k), v) for k, v in self.sizes.items() if claims(text, k)]
        return max(pieces)[1] if pieces else nominal


def _written(value):
    """带公式的文字按公式写法用：``text`` / ``label`` 换成同一处的 ``math``。"""
    if isinstance(value, list):
        return [_written(v) for v in value]
    if not isinstance(value, dict):
        return value
    out = {name: _written(v) for name, v in value.items()}
    if math_text := out.pop("math", None):
        out["label" if "label" in out and isinstance(math_text, str) else "text"] = math_text
    return out


def build(facts: dict, ref: dict) -> dict:
    unsupported = facts.get("unsupported") or []
    unsupported = unsupported if isinstance(unsupported, list) else [unsupported]
    if unsupported:
        first = unsupported[0]
        # 提取端自己出错（例如某个版本读不到未公开属性）：明确拒绝，不当作图的问题
        need(
            first.get("what") != "extractor error",
            "matlab_unreadable",
            local=str(first.get("detail", "")),
        )
        raise Refusal(
            "matlab_not_supported", what=first.get("what"), detail=str(first.get("detail", ""))
        )
    several = len(facts["panels"]) > 1
    for panel in facts["panels"]:
        need(panel["coord"]["kind"] == "cartesian", "matlab_not_supported", what="polar")
        need(not panel.get("strips"), "matlab_not_supported", what="strips")
        # 多子图里斜排刻度标签、隐藏坐标区的认领与校位还没做
        need(
            not (several and panel["x"]["tick_text"].get("rotation")),
            "matlab_not_supported",
            what="tick_rotation",
        )
        need(not (several and panel["hidden"]), "matlab_not_supported", what="hidden_axes")
        for dim in ("x", "y"):
            log = panel[dim]["scale"] == "log"
            need(log or panel[dim]["scale"] == "linear", "matlab_not_supported", what="axis_scale")
            need(
                not (panel.get(dim + "2") or {}).get("show_labels"),
                "matlab_not_supported",
                what="second_axis",
            )
            # 线性轴的次网格位置写在 fixed_ticks 里：只有自动刻度的轴有这一份
            need(
                log or panel[dim]["minor_grid"] is None or panel[dim].get("auto"),
                "matlab_not_supported",
                what="minor_grid",
            )
    unknown = ref.get("unknown_symbols", [])
    need(not unknown, "matlab_not_supported", what="symbol", detail=", ".join(unknown))
    # 图窗用深色主题时导出页是黑底，画布只有白底
    need(
        all(v == 255 for v in ref.get("backdrop", [])),
        "matlab_not_supported",
        what="page_background",
    )
    facts = _written(facts)
    width, height = facts["size"]
    # 页面与图窗大小的差只放到 2 pt（厘米尺寸经整像素取整实测差到 1.3）；图元位置另按 0.5 pt 逐个核对
    need(
        all(
            abs(a - b) <= 2
            for a, b in zip((width, height), facts.get("window_size", (width, height)))
        ),
        "matlab_not_supported",
        what="export_page_size",
    )
    draft = _Draft(ref)
    need(
        all(g["kind"] in ("legend", "colorbar") for g in facts["guides"]),
        "matlab_not_supported",
        what="guides",
    )
    # 透明的线来源导出成填充轮廓，提取结果里也没有透明度；照不透明的线画会画错
    owned_ink = {
        tuple(bytes.fromhex(pen["color"][1:]))
        for panel in facts["panels"]
        for dim in "xy"
        if (pen := panel[dim]["minor_grid"]) and pen["dash"]
    }
    # 填充本来就半透明、又与某条线同色（置信带）：这种块有主，不是透明的线
    owned_ink |= {
        tuple(bytes.fromhex(face[1:]))
        for m in facts["marks"]
        for face in (m["face"] if isinstance(m.get("face"), list) else [m.get("face")])
        if face
    }
    pens = {m["line"]["color"][:7] for m in facts["marks"] if m["kind"] == "line" and m.get("line")}
    need(
        not any(
            f["color"][3] < 255 and "#%02X%02X%02X" % tuple(f["color"][:3]) in pens
            for f in ref["fills"]
            # 网格也是半透明的，可能与线同色；点线的次网格是一个个小块。真有半透明的线，后面逐块核得出
            if not _grid_strip(f["box"], facts["panels"]) and tuple(f["color"]) not in owned_ink
        ),
        "matlab_not_supported",
        what="line_transparency",
    )
    axes, boxes, series, columns, grids, legends, scales = [], [], [], {}, {}, [], []
    notes = []  # 写在坐标区里的文字与它在第几个子图
    sources = {}  # 系列 → 它在来源图里的对象；存回时按这个找
    labels, bars = [], {}
    for index, panel in enumerate(facts["panels"]):
        draft.at = index
        own = panel.get("id") if several else None  # 归属取提取端按对象父子记的
        marks = [m for m in facts["marks"] if not several or m["panel"] == own]
        notes += [(m, index) for m in marks if m["kind"] == "text"]
        marks = [m for m in marks if m["kind"] != "text"]
        x0, y0, w, h = panel["rect"]
        x0, top, w, h = _drawn(ref, [x0, height - y0 - h, w, h])
        axis = _axis(panel, [x0, top, w, h], draft, marks)
        if index:
            axis["id"] = f"panel{index + 1}"
        right = panel.get("pair") == "right"  # 与前一个子图共用横轴，自己的纵轴在右边
        if right:
            axis["right_y_of"] = axes[-1]["id"]
        before = (labels, bars) if right else ([], {})
        more, cells, mine, labels, bars = _series(marks, panel, axis, len(series), draft)
        labels, bars = [*before[0], *labels], {**before[1], **bars}  # 图例把两侧的系列列在一起
        if panel["frame_below"]:  # 数据画在框线与刻度线之上（纯线、点的图）
            axis["data_on_top"] = True
        inks = {panel[d]["line"]["color"] for d in "xy" if panel[d]["line"]}
        if panel.get("pair") or len(inks) > 1:  # 两根轴的颜色不同，框线谁压谁看得出：横轴先画
            axis["axis_paint"] = _painted(panel)
            for frame in (axis["line_frame"], axis["bar_frame"]):
                frame["above_axes"] = panel["frame_below"]
        need(not panel["ontop"], "matlab_not_supported", what="grid_on_top")
        shades = {m.get("scale") for m in marks if m.get("scale")}  # 色条按色阶认子图
        guides = [
            g
            for g in facts["guides"]
            if not several or g.get("panel") == own or g.get("scale", "") in shades
        ]
        axes.append(axis)
        series += mine
        for made in mine:
            if source := made.pop("source", None):
                sources[made["id"]] = dict(source, axes=panel.get("source"))
        bars_of_colour = [g for g in guides if g["kind"] == "colorbar"]
        guides = [g for g in guides if g["kind"] == "legend"]
        behind = len(facts["panels"]) + len(scales)  # 色条的坐标轴排在所有子图之后
        scales += _colorbars(bars_of_colour, marks, mine, (index, behind), height, ref, draft)
        legends += _legends(guides, labels, bars, len(series), axis["id"], height, ref, draft)
        columns.update(more)
        grids.update(cells)
        boxes.append(dict(x0=x0, y0=top, x1=x0 + w, y1=top + h))
        notes += [
            (_multiplier(panel[dim]["multiplier"], dim == "x", right, boxes[-1], height), index)
            for dim in "xy"
            if panel[dim].get("multiplier")
        ]
    # 日期轴（数据是 1970 起的天数）、时长轴（秒）：存回时换回 MATLAB 的写法
    units = [
        {d: [p[d]["unit"], p[d]["format"]] for d in "xy" if p[d].get("unit")}
        | {d: ["category", ""] for d in "xy" if p[d].get("categories")}
        for p in facts["panels"]
    ]
    sides = [p.get("pair") for p in facts["panels"]]  # 双纵轴：存回时写哪一根
    texts, headings, heads = _titles(facts, height, ref, draft, axes, boxes)
    _notes(notes, facts, draft, axes, boxes, texts, heads)
    fallback = list(facts["font"].get("fallback", []))
    notices = [
        dict(code="chart_font_unavailable", params={"family": name})
        for name in fallback
        if cjk_substitute(name)  # 画布与导出都换成随包的同类字体
    ]
    # \circ、希腊字母与数学符号的来源字体没有随包，每款提示一次
    notices += [
        dict(code="chart_font_unavailable", params={"family": name})
        for name in ref.get("substituted", [])
        if not any(n["params"]["family"] == name for n in notices)
    ]
    if facts.get("custom_background"):
        notices.append(dict(code="matlab_background_white"))
    return dict(
        page=dict(width_pt=width, height_pt=height),
        default_fontfamily=facts["font"]["family"],
        fallback_fontfamilies=fallback,
        math_layout=_math_layout(facts["font"].get("script"), ref, _nominal(facts)),
        axes=axes,
        series=series,
        dataset=dict(columns=columns, grids=grids) if grids else dict(columns=columns),
        legends=legends,
        scales=scales,
        texts=texts,
        overrides=draft.overrides,
        nominal_sizes=draft.nominal,
        notices=notices,
        panels=boxes,
        headings=headings,
        hidden=facts["panels"][0]["hidden"],
        sources=dict(
            axes=[p.get("source") for p in facts["panels"]],
            series=sources,
            texts=heads,
            **({"sides": sides} if any(sides) else {}),
            **({"units": units} if any(units) else {}),
        ),
    )


_NEAR = {"x": "bottom", "y": "left"}
_FAR = {"x": "top", "y": "right"}


def _axis(panel, rect, draft, facts_marks) -> dict:
    x, y = panel["x"], panel["y"]
    right = panel.get("pair") == "right"
    dims = "y" if right else "xy"  # 横轴由左侧那一份画
    axis = dict(
        id="panel",
        rect=rect,
        kind="numeric",
        xlim=x["limits"],
        ylim=y["limits"],
        xscale=x["scale"],
        yscale=y["scale"],
        invert_x=False,
        invert_y=False,
        xlabel="" if right else (x["title"] or {}).get("text", ""),
        ylabel=(y["title"] or {}).get("text", ""),
        # 导出页上超界的线与柱边是切几何后按全宽描边，没有裁剪区
        line_frame=dict(clip_to_frame=True, above_axes=False, trim_to_limits=True),
        bar_frame=dict(clip_to_frame=True, above_axes=False, trim_to_limits=True),
        tick_label_pad={d: 3.0 for d in dims},
        tick_label_shift={"y": [0.0, 0.0]},
    )
    if right:
        axis["tick_label_spines"] = {"y": "right"}
    # 刻度与文字在上方、右侧的轴（双纵轴的右侧那份另有 right_y_of）
    moved = {d for d in dims if not panel["hidden"] and panel[d]["side"] == _FAR[d]} - (
        {"y"} if right else set()
    )
    if "x" in moved:
        axis["x_axis_side"] = "top"
    if "y" in moved:
        axis["y_axis_side"] = "right"
    far = moved | ({"y"} if right else set())
    named = {
        d: [{"value": t["at"], "label": t["label"]} for t in panel[d]["ticks"]]
        for d in dims
        if panel[d]["ticks"]
    }
    if panel["hidden"]:  # 不画刻度与文字：每根轴只留一个无名、无长度的刻度
        named = {d: [{"value": panel[d]["limits"][0], "label": ""}] for d in "xy"}
    # 整组写进 fixed_ticks：对数轴（次刻度不等距，步长定位器表达不了）、刻度由 MATLAB 自动取的轴
    # （打开后改了范围换自动刻度），以及日期、时长轴（数值本身不该当刻度文字）
    for dim in dims:
        log, auto = panel[dim]["scale"] == "log", bool(panel[dim].get("auto"))
        dated = bool(panel[dim].get("unit"))
        if not (log or auto or dated) or panel["hidden"] or (not log and dim not in named):
            continue
        major = sorted(named.pop(dim, []), key=lambda t: t["value"])
        need(bool(major), "matlab_not_supported", what="log_ticks_missing")
        spec = dict(major=major, minor=_tick_minor(panel, dim, facts_marks))
        if auto:
            spec["auto_when_rescaled"] = True
            if not log:  # MATLAB 的数字不补零：-2、-1.5、-1
                axis.setdefault("decimal_exponents", {})[dim] = [-15, 15]
                axis.setdefault("decimal_digits", {})[dim] = 5
                if times := panel[dim].get("multiplier"):
                    axis.setdefault("tick_divisors", {})[dim] = 10.0 ** times["exponent"]
        axis.setdefault("fixed_ticks", {})[dim] = spec
    if named:
        axis["named_ticks"] = named
    if axis["xlabel"]:
        axis["xlabel_tick_clearance"] = {"outward": 1, "inward": 0, "offset_pt": [0.0, 0.0]}
        if panel["x"]["tick_text"].get("rotation"):  # 斜排下标题落点照偏移量走
            axis["xlabel_tick_clearance"]["alignment"] = dict(ha="center", va="top")
        if "x" in moved:
            axis["xlabel_tick_clearance"]["alignment"] = dict(ha="center", va="bottom")
    if axis["ylabel"]:
        axis["right_ylabel_layout" if "y" in far else "left_ylabel_layout"] = {
            "outward": 1,
            "inward": 0,
            "offset_pt": [0.0, 0.0],
        }
    marks = {}
    for dim in dims:
        data, tick = panel[dim], panel[dim]["tick"]
        need(
            panel["hidden"] or data["side"] == (_FAR if dim in far else _NEAR)[dim],
            "matlab_not_supported",
            what="axis_side",
        )
        if tick:
            marks[f"{dim}_major"] = dict(
                direction=tick["direction"],
                near=dim not in far or (dim in moved and bool(panel.get(dim + "2"))),
                far=dim in far or bool(panel.get(dim + "2")),
                width=tick["width"],
                color=_color(tick["color"]),
                cap={"square": "projecting"}.get(tick.get("cap", "butt"), tick.get("cap", "butt")),
            )
    axis["tick_marks"] = marks
    steps = _minor_ticks(panel, facts_marks, marks, far)
    for dim in dims:  # 只开次网格：次刻度的位置要有，短线不画
        if panel[dim]["minor_grid"] and marks.get(f"{dim}_major"):
            marks.setdefault(f"{dim}_minor", dict(marks[f"{dim}_major"], near=False, far=False))
    _grid(panel, axis, draft)
    if panel.get("facecolor") and not right:
        draft.put("axes_0", facecolor=_color(panel["facecolor"]))
    border = panel.get("border")
    owners = dict(left="y", bottom="x", right=None, top=None)
    if right:
        owners = dict(left=None, bottom=None, right="y", top=None)
    elif panel.get("pair") and panel.get("x2"):
        owners["top"] = "x"
    for d in moved:
        owners |= {_NEAR[d]: d if panel.get("pair") and panel.get(d + "2") else None, _FAR[d]: d}
    for side, dim in owners.items():
        line = border or (dim and panel[dim]["line"])
        draft.put("axes_0", **{f"spine_{side}": bool(line)})
        if line:
            draft.put(
                "axes_0",
                **{
                    f"spine_{side}_color": _color(line["color"]),
                    f"spine_{side}_linewidth": line["width"],
                },
            )
    if panel["hidden"]:
        for dim in "xy":
            draft.put(
                f"axes_0.{dim}ticks",
                length=0.0,
                major_mode="fixed",
                major_values=[panel[dim]["limits"][0]],
            )
        return axis
    for dim in dims:
        fixed = dim in axis.get("fixed_ticks", {})
        if dim in steps and not fixed:
            draft.put(f"axes_0.{dim}ticks", minor_mode="step", minor_step=steps[dim])
        data, tick = panel[dim], panel[dim]["tick"]
        text, gid = data["tick_text"], f"axes_0.{dim}ticks"
        angle = text.get("rotation") or 0
        need(not angle or dim == "x", "matlab_not_supported", what="rotated_ticks")
        if angle:  # 斜排：文字绕基线的一端转；离轴距离与横向偏移由标定量出
            draft.put(gid, rotation=angle)
            axis["tick_label_baseline"] = dict(x=10.0, dx=0.0, align=text["ha"])
        first = data["ticks"][0]["label"] if data["ticks"] else ""
        x0, y0, x1, y1 = rect[0], rect[1], rect[0] + rect[2], rect[1] + rect[3]
        # 同一个字在别的子图里可能是另一号：只在这根轴旁边找
        # 纵轴的文字竖向居中在框内的刻度上：再往外的是横轴角上同字的那个
        beside = (x0 - _BESIDE, y0 - 1, x0, y1 + 1)
        if dim == "x":
            beside = (x0 - 30, y1, x1 + 30, y1 + _BESIDE)
            if "x" in moved:
                beside = (x0 - 30, y0 - _BESIDE, x1 + 30, y0)
        elif "y" in far:
            beside = (x1, y0 - 1, x1 + _BESIDE, y1 + 1)
        draft.put(
            gid,
            fontsize=draft.size(gid, first, text["size"], beside),
            color=_color(text["color"]),
            # fixed_ticks 里的刻度不再另写覆盖；改刻度方式会换掉它
            **(
                {}
                if fixed
                else dict(major_mode="fixed", major_values=[t["at"] for t in data["ticks"]])
            ),
        )
        if tick:
            draft.put(
                gid,
                direction=tick["direction"],
                length=tick["length"],
                width=tick["width"],
                mark_color=_color(tick["color"]),
            )
        else:
            draft.put(gid, length=0.0)
        if title := data["title"]:
            gid = f"axes_0.{dim}label"
            draft.put(
                gid,
                fontsize=draft.size(gid, title["text"], title["size"], beside),
                color=_color(title["color"]),
                weight=title["weight"],
            )
        elif blank := data.get("blank_title"):  # 没有文字可量：MATLAB 导出时字号向下取到半磅
            gid = f"axes_0.{dim}label"
            draft.put(
                gid,
                fontsize=draft.size(gid, "", math.floor(blank["size"] * 2) / 2),
                color=_color(blank["color"]),
                weight=blank["weight"],
            )
    return axis


def _minor_ticks(panel, facts_marks, marks, far) -> dict:
    """次刻度：提取结果给的是贴边短线；写进 tick_marks 的次刻度组，返回各轴的步长。"""
    steps = {}
    for dim in "xy":
        near = (_FAR if dim in far else _NEAR)[dim][0]
        number = 1 if dim == "x" else 2
        edges = {m["edge"]: m for m in facts_marks if str(m["id"]).startswith(f"minor-{number}-")}
        if not edges:
            continue
        need(near in edges and not panel["hidden"], "matlab_not_supported", what="minor_ticks")
        found = edges[near]
        log = panel[dim]["scale"] == "log"
        if not log:
            step = _minor_step(panel, dim, found)
        if not log:
            steps[dim] = step
        marks[f"{dim}_minor"] = dict(
            direction=panel[dim]["tick"]["direction"],
            near=dim not in far or len(edges) == 2,
            far=dim in far or len(edges) == 2,
            width=found["line"]["width"],
            length=abs(found["length"]),
            color=_color(found["line"]["color"]),
            cap="projecting",
        )
    return steps


def _minor_step(panel, dim, found) -> float:
    major = [t["at"] for t in panel[dim]["ticks"]]
    values = sorted({*found["at"], *major})
    low, high = sorted(panel[dim]["limits"])
    step = min((b - a for a, b in zip(values, values[1:])), default=0)
    # 步长定位器画的是 0 起的整倍数：来源的主次刻度须正好是范围内的全部整倍数
    need(step > 0, "matlab_not_supported", what="minor_ticks")
    grid = range(math.ceil(low / step - 1e-6), math.floor(high / step + 1e-6) + 1)
    need(
        len(grid) == len(values)
        and all(math.isclose(k * step, v, abs_tol=step * 1e-6) for k, v in zip(grid, values)),
        "matlab_not_supported",
        what="minor_ticks",
    )
    return step


def _tick_minor(panel, dim, facts_marks) -> list:
    """次刻度记号与次网格的位置（去掉与主刻度重合的）。"""
    number = 1 if dim == "x" else 2
    found = [v for m in facts_marks if str(m["id"]).startswith(f"minor-{number}-") for v in m["at"]]
    major = [t["at"] for t in panel[dim]["ticks"]]
    return [
        v
        for v in sorted({*found, *panel[dim]["minor"]})
        if not any(math.isclose(v, m, rel_tol=1e-9) for m in major)
    ]


def _grid(panel, axis, draft) -> None:
    pens = {}
    for dim, which in (("x", "major"), ("y", "major"), ("x", "minor"), ("y", "minor")):
        if pen := panel[dim]["grid" if which == "major" else "minor_grid"]:
            color, style = pen["color"], "-"
            if dash := pen["dash"]:
                style = "-." if len(dash) == 4 else _LINE_STYLES[(dash[0] < dash[1], False)]
                pattern = [v / pen["width"] for v in dash]
                patterns = axis.setdefault("grid_dash_stroke", dict(capstyle="butt", patterns={}))[
                    "patterns"
                ]
                # 一种线型只有一份段长
                need(
                    patterns.setdefault(style, pattern) == pattern,
                    "matlab_not_supported",
                    what="grid_dash",
                )
            pens[f"{dim}_{which}"] = dict(
                visible=True, color=color[:7], linestyle=style, linewidth=pen["width"]
            )
            if len(color) == 9:
                draft.put("axes_0", grid_alpha=round(int(color[7:], 16) / 255, 4))
    for dim in "xy":  # 只开次网格时，主刻度处也照次网格画一条
        if pen := pens.get(f"{dim}_minor"):
            pens.setdefault(f"{dim}_major", dict(pen))
    if pens:
        axis["gridlines"] = pens
        # MATLAB 任一轴是对数时，网格虚线改从下端与右端起笔
        if "grid_dash_stroke" in axis and "log" in (axis["xscale"], axis["yscale"]):
            axis["grid_dash_stroke"]["from_far_end"] = True
    if not panel["frame_below"]:  # 网格在数据下面，框线与刻度线压在所有数据上面
        axis["data_on_top"] = True
        axis["axis_paint"] = _painted(panel)


def _painted(panel) -> list:
    """框线的先后。来源框线与刻度线一样，两端各伸出半个线宽。"""
    ends = {d: (_NEAR[d], _FAR[d]) for d in "xy"}
    if not panel["hidden"]:
        ends = {d: v if panel[d]["side"] == v[0] else v[::-1] for d, v in ends.items()}
    drawn = [(ends[d][0], d) for d in "xy"]
    if panel["border"]:
        drawn += [(ends[d][1], d) for d in "xy"]
    elif panel.get("pair") == "right":
        drawn = [("right", "y")]
    elif panel.get("pair") and panel.get("x2"):
        drawn.insert(1, (ends["x"][1], "x"))
    return [
        dict(side=side, cap="projecting")
        for side, dim in drawn
        if panel["border"] or panel[dim]["line"]
    ]


def _series(marks, panel, axis, before, draft):
    """一个子图的系列；``before`` = 前面子图已有几条。

    末项是 ``{连线或记号系列: 同一对象的误差棒系列}``，图例要把两者叠成一个示意。
    """
    columns, grids, series, labels = {}, {}, [], []
    whiskers, bars, boxes = {}, {}, {}
    now = {}  # 正在写的标记

    def add(kind, x, y, style, label="", **more):
        sid = f"s{before + len(series) + 1}"
        if kind != "image":
            columns[f"x_{sid}"], columns[f"y_{sid}"] = list(x), list(y)
        if "reference_line" in more:  # 只存那一个值，两个方向共用
            del columns[f"y_{sid}"]
        # MATLAB 在对数轴上丢掉零和负值，连线就此断开；柱本来就从轴底画起，不用标
        if kind != "bar" and any(
            v is not None and v != "" and v <= 0
            for scale, data in ((axis["xscale"], x), (axis["yscale"], y))
            if scale == "log" and "reference_line" not in more
            for v in data
        ):
            axis["log_nonpositive"] = "mask"
        series.append(
            dict(
                id=sid,
                kind=kind,
                axes=axis["id"],
                node=sid,
                x=f"x_{sid}",
                y=f"x_{sid}" if "reference_line" in more else f"y_{sid}",
                style=dict(style)
                if kind == "image" or "point_scale" in more
                else dict(style, label=label or ""),
                **more,
                **({"source": now["source"]} if now.get("source") else {}),
            )
        )
        labels.append(label)
        return series[-1]

    spine = {
        "x": bool(panel.get("border") or panel["x"]["line"]),
        "y": bool(panel.get("border") or panel["y"]["line"]),
    }
    # 参考线（at 是列表）画在所有数据之上，排到最后
    references = [m for m in marks if m["kind"] == "rules" and isinstance(m["at"], list)]
    for mark in marks:
        kind = mark["kind"]
        if str(mark["id"]).startswith("minor-"):  # 已并进坐标轴的次刻度
            continue
        if mark in references:
            continue
        now = mark
        if kind == "bars":
            flat = mark["orient"] == "h"
            need(
                not flat or (axis["xscale"], axis["yscale"]) == ("linear", "linear"),
                "matlab_not_supported",
                what="horizontal_bars",
            )
            gaps = None in mark["top"]
            tops = ["" if v is None else v for v in mark["top"]]
            faces = mark["face"] if isinstance(mark["face"], list) else [mark["face"]]
            add(
                "bar",
                *((tops, mark["pos"]) if flat else (mark["pos"], tops)),
                dict(
                    **_bar_fill(faces),
                    edgecolor=_color(mark["edge"]),
                    linewidth=mark["edge_width"] if mark["edge"] else 0,
                    bar_width=mark["width"],
                ),
                mark["label"],
                **(dict(orientation="horizontal") if flat else {}),
                **(dict(missing_rows="break") if gaps else {}),
            )
            at = sum(s["kind"] == "bar" for s in series) - 1
            for row, face in enumerate(faces):  # 逐柱上色：与第一根不同的各记一条
                if face != faces[0]:
                    draft.put(f"axes_0.barseries_{at}.bar_{row}", facecolor=_color(face))
            floor = axis["yscale"] == "log" and set(mark["base"]) == {axis["ylim"][0]}
            # 堆叠：这一层从前几层的末端画起。对数轴上柱底就在轴下限时，柱一直画到轴底，改范围时跟着走
            if any(mark["base"]) and not floor:
                sid = series[-1]["id"]
                series[-1]["baseline_column"] = f"b_{sid}"
                columns[f"b_{sid}"] = ["" if v is None else v for v in mark["base"]]
        elif kind == "line":
            pen, spot = mark["line"], mark.get("marker")
            style, extra = {}, {}
            if pen:
                _opaque(pen["color"], "line_transparency")
                style, extra = _pen(pen)
            if spot:
                need(
                    "at" not in spot and not mark.get("marker_at"),
                    "matlab_not_supported",
                    what="partial_markers",
                )
                style.update(_marker(spot))
                extra.update(_shape(spot))
                if not pen:
                    style.update(linestyle="none", color=style["markeredgecolor"])
            if mark.get("step"):
                extra["connection"] = _STEPS[mark["step"]]
            x, y = mark["x"], mark["y"]
            if None in x or None in y:  # NaN：线在这里断开，数据行保留
                extra["missing_rows"] = "break"
                x, y = (["" if v is None else v for v in column] for column in (x, y))
            add("line", x, y, style, mark["label"], **extra)
            if bar := whiskers.get(_object(mark["id"])):
                bars[series[-1]["id"]] = bar
        elif kind == "points" and "values" in mark:
            _mapped_points(mark, columns, add)
        elif kind == "points":
            need(
                isinstance(mark["marker"], str) and not isinstance(mark["size"], list),
                "matlab_not_supported",
                what="varying_points",
            )
            style = _marker(mark)
            add(
                "line",
                mark["x"],
                mark["y"],
                dict(style, linestyle="none", color=style["markeredgecolor"]),
                mark["label"],
                **_shape(mark),
            )
            if bar := whiskers.get(_object(mark["id"])):
                bars[series[-1]["id"]] = bar
        elif kind == "segments":  # 针状图：一根针一段，段与段之间断开
            need(not mark["arrow"], "matlab_not_supported", what=kind)
            _opaque(mark["line"]["color"], "line_transparency")
            style, extra = _pen(mark["line"])
            ends = [[mark[k] for k in pair] for pair in (("x0", "x1"), ("y0", "y1"))]
            x, y = ([v for a, b in zip(*pair) for v in (a, b, "")][:-1] for pair in ends)
            extra["missing_rows"] = "break"
            add("line", x, y, style, **extra)
        elif kind == "errorbars":
            _errorbar(mark, axis, columns, add)
            whiskers[_object(mark["id"])] = series[-1]["id"]
        elif kind == "band":
            _area(mark, columns, add)
        elif kind == "polygons":
            pen, solid = mark["line"], str(mark["face"] or "FF").upper().endswith(("FF", "NONE"))
            if band := None if pen and solid else _folded(mark):
                _area(band, columns, add)
            else:
                _polygon(mark if solid else dict(mark, line=None), add)
            if pen and not solid:  # 填色半透明、描边不透明：描边另是一条闭合的线
                _opaque(pen["color"], "line_transparency")
                style, extra = _pen(pen)
                x, y = ([p[i] for p in mark["rings"][0]] for i in (0, 1))
                add("line", x, y, style, missing_rows="close", **extra)
        elif kind == "boxes":
            at = len(series)
            _boxes(mark, columns, add)
            boxes[mark["id"]] = [item["id"] for item in series[at:]]
        elif kind == "rules":
            # 面积图的基线压在哪几层之下、针穿过基线谁在上都看得出来，不能并进坐标轴的零线
            plain = any(m["kind"] in ("band", "segments") for m in marks)
            _baseline(mark, axis, spine, add, plain)
        elif kind in _SCALED:
            _image(mark, grids, add, panel["rect"], axis)
        else:
            raise Refusal("matlab_not_supported", what=kind)
    over = {}
    if references and not panel["frame_below"]:
        # 柱图的框线压在数据上，参考线又压在框线上；线框只有整组开关，有别的线或点时分不开
        if any(m["kind"] in ("line", "points") for m in marks):
            over = dict(above_frame=True)  # 只抬参考线，数据线仍在框线之下
        else:
            axis["line_frame"]["above_axes"] = True
    for mark in references:
        now = mark
        across = "x" if mark["orient"] == "h" else "y"
        for value in mark["at"]:
            _reference(value, across, mark["line"], axis, functools.partial(add, **over))
    need(series, "matlab_not_supported", what="no_data")
    layered = {item["kind"] for item in series}
    if boxes:  # 一个箱线图的各部件是一层，其余各成一层
        axis["series_order"] = [*boxes.values()] + [
            [item["id"]] for item in series if not any(item["id"] in ids for ids in boxes.values())
        ]
        axis["series_order"].sort(key=lambda ids: int(ids[0][1:]))
    if len(series) > 1 and "band" in layered <= {"band", "line"}:
        # 后一层面积盖住前一层的顶边：填色与线要按来源的先后交错着画
        axis["series_order"] = [[item["id"]] for item in series]
    return columns, grids, series, labels, bars


def _boxes(mark, columns, add) -> None:
    """``boxchart``：每个箱子按部件写成几条系列，共用同一列观测；同类部件跟着第一个走。

    先后照来源：须与帽在箱体之下，中位线压在箱体上，箱框又压住中位线的两端——箱框因此再画一遍，
    没有填色，颜色与线宽跟着箱体。
    """
    flat = dict(orientation="horizontal") if mark["orient"] == "h" else {}
    rule = dict(quantile_method="hazen", **flat)
    seats = list(zip(mark["pos"], mark["values"]))
    homes, leads = {}, {}

    def part(seat, kind, role, style, spec, label="", own=(), **more):
        """``role``：同一角色的各件共用样式；线宽不分角色，整个箱线图是一个。"""
        at, values = seat
        made = add(kind, [at], values, {}, label)
        home = homes.setdefault(at, (made["x"], made["y"]))
        for dim, name in zip("xy", home):
            if made[dim] != name:
                del columns[made[dim]]
                made[dim] = name
        links = {}
        for name in style:
            if name not in own:
                lead = leads.setdefault((role, name), made["id"])
                if name == "linewidth":
                    lead = leads.setdefault(name, made["id"])
                if lead != made["id"]:
                    links[name] = lead
        made["style"] = {k: v for k, v in style.items() if k not in links}
        if label:
            made["style"]["label"] = label
        if links:
            made["style_sources"] = links
        made.update(more)
        made["notched_box" if "neck_fraction" in spec else "quartile_box"] = {**rule, **spec}

    need(mark["edge"], "matlab_not_supported", what="box_without_outline")
    if pen := mark["whisker"]:
        style, extra = _pen(pen)
        cap = dict(width=mark["cap_width"])
        for name, size in (("lower", {}), ("upper", {}), ("low_cap", cap), ("high_cap", cap)):
            for seat in seats:
                part(seat, "line", "whisker", style, dict(part=name, **size), **extra)
    face = mark["face"]
    style = dict(
        facecolor=_color(face)[:7] if face else "none",
        edgecolor=_color(mark["edge"]),
        linewidth=mark["edge_width"],
        fill_opacity=round(int(face[7:], 16) / 255, 4) if face and len(face) == 9 else 1,
    )
    shape = dict(part="body", width=mark["width"])
    if mark["notch"]:
        # 缺口处箱宽收到四分之三，填色只涂缺口那一段（R2025a 矢量导出实测）
        shape.update(neck_fraction=0.75, notch_iqr=1.57, fill_extent="notch")
    for index, seat in enumerate(seats):
        label = "" if index else mark["label"]
        part(seat, "region", "body", style, shape, label, own=("fill_opacity",))
    if mark["median"]:
        line, extra = _pen(dict(color=mark["median"], width=mark["edge_width"], dash=None))
        spec = dict(part="median", width=mark["width"] * (0.75 if mark["notch"] else 1))
        for seat in seats:
            part(seat, "line", "median", line, spec, **extra)
        rim = {k: "none" if k == "facecolor" else v for k, v in style.items()}
        for seat in seats:
            part(seat, "region", "body", rim, shape, own=("facecolor", "fill_opacity"))
    if spot := mark.get("marker"):
        spec = dict(part="outliers")
        if outline := _shape(spot).get("marker_geometry"):
            spec["markers"] = outline
        own = ("markeredgewidth",)
        for seat in seats:
            part(seat, "scatter", "outliers", _marker(spot), spec, own=own)


def _bar_fill(faces) -> dict:
    """柱的填色；整组同一个透明度时单独记，改了颜色透明度还在。"""
    alphas = {face[7:].upper() for face in faces if face and face != "none"}
    if alphas <= {"", "FF"} or len(alphas) > 1 or len({*faces}) > 1:
        return dict(facecolor=_color(faces[0]))
    return dict(facecolor=faces[0][:7], fill_opacity=round(int(alphas.pop(), 16) / 255, 4))


def _folded(mark) -> dict | None:
    """``fill`` 围的一圈：去程、回程横坐标一样时就是一条带（置信带、竖向阴影），换成上下两条边。"""
    (ring,) = mark["rings"]
    if ring[0] == ring[-1]:
        ring = ring[:-1]
    half, odd = divmod(len(ring), 2)
    for turn in range(0 if odd else len(ring)):
        turned = ring[turn:] + ring[:turn]
        there, back = turned[:half], turned[half:][::-1]
        xs = [p[0] for p in there]
        if xs == [p[0] for p in back] and all(a < b for a, b in zip(xs, xs[1:])):
            one, other = ([p[1] for p in side] for side in (there, back))
            if sum(one) > sum(other):
                one, other = other, one
            return dict(mark, x=xs, low=one, high=other)
    return None


def _polygon(mark, add) -> None:
    """一般多边形：填色与描边同属一个区域。"""
    face, pen = mark["face"], mark["line"]
    style = dict(facecolor="none", edgecolor="none", linewidth=0)
    if face not in (None, "none"):
        style["facecolor"] = face[:7]
        if not face.upper().endswith("FF"):
            style["alpha"] = round(int(face[7:], 16) / 255, 4)
    if pen:
        need(not pen["dash"], "matlab_not_supported", what="dashed_polygon_edge")
        style.update(edgecolor=_opaque(pen["color"], "line_transparency"), linewidth=pen["width"])
    (ring,) = mark["rings"]
    x, y = ([p[i] for p in ring] for i in (0, 1))
    add("region", x, y, style, mark["label"], region={"shape": "polygon"})


def _area(mark, columns, add) -> None:
    """``area``：填色是带（上、下两条边各一列），顶边另是一条线。"""
    face = mark["face"]
    need(face not in (None, "none"), "matlab_not_supported", what="area_without_fill")
    style = dict(facecolor=face[:7], linewidth=0)
    if len(face) == 9 and not face.upper().endswith("FF"):
        style["alpha"] = round(int(face[7:], 16) / 255, 4)
    made = add("band", mark["x"], mark["high"], style, mark["label"])
    made["y2"] = f"low_{made['id']}"
    columns[made["y2"]] = list(mark["low"])
    if edge := (mark.get("edge") or {}).get("high"):
        style, extra = _pen(edge)
        add("line", mark["x"], mark["high"], style, **extra)


_STEPS = {"post": "step_after"}  # MATLAB 的 stairs 只有先横后竖这一种
_SCALED = ("grid", "contours")  # 按坐标区色阶取色的图元


def _contour_labels(mark, box, axis) -> dict:
    """等高线上的数值：位置照抄；断口取文字两侧到最近的线端、沿这条线量的长度。"""
    import numpy as np
    from contourpy import contour_generator

    from ..engine.chartcontours import project

    source, levels = mark["labels"], mark["levels"]
    scale = [
        size / (ends[1] - ends[0])  # 轴反向时为负，角度才与页面一致
        for size, ends in zip(box[2:], (axis["xlim"], axis["ylim"]))
    ]
    lines = contour_generator(
        mark["x"], mark["y"], np.asarray(mark["values"], dtype=float), line_type="Separate"
    )
    ends = [np.multiply(p, scale) for p in source["ends"]]
    texts, at, curves = {}, [], {}
    for item in source["items"]:
        level = item["level"]
        need(
            texts.setdefault(level, item["text"]) == item["text"],
            "matlab_not_supported",
            what="contour label text",
        )
        if level not in curves:
            curves[level] = [
                np.multiply(c, scale) for c in lines.lines(levels[level]) if len(c) > 1
            ]
        spot = np.multiply((item["x"], item["y"]), scale)
        away, here, way, curve = min(
            ((*project(c, spot, item["angle"]), c) for c in curves[level]),
            key=lambda found: found[0],
            default=(math.inf, 0, 1, None),
        )
        need(curve is not None, "matlab_not_supported", what="contour label off its line")
        around = math.inf
        if np.array_equal(curve[0], curve[-1]):
            around = float(np.hypot(*np.diff(curve, axis=0).T).sum())
        sides = [math.inf, math.inf]  # 往前、往后到最近线端的距离
        for end in ends:
            off, there, _ = project(curve, end)
            if off > 0.05:
                continue
            for side, step in enumerate((here - there, there - here)):
                if around < math.inf:
                    step %= around
                if step > 0:
                    sides[side] = min(sides[side], step)
        # 文字挨着线的尽头时，只有一侧还剩线
        half = [v for v in sides if v < math.inf]
        need(half, "matlab_not_supported", what="contour label gap")
        gaps = [round(v if v < math.inf else half[0], 3) for v in sides[::way]]
        # 线弯的地方，来源把文字放在弯的内侧
        need(away <= max(gaps), "matlab_not_supported", what="contour label off its line")
        at.append([level, item["x"], item["y"], item["angle"], *gaps])
    named = [texts.get(k, f"{v:.5g}") for k, v in enumerate(levels)]
    labels = dict(texts=named, at=at, fontsize=source["size"])
    if source.get("bold"):
        labels["bold"] = True
    if source["color"] != "flat":
        labels["color"] = _color(source["color"])
    return labels


def _mapped_points(mark, columns, add) -> None:
    """每点一个数值、按色阶取色的圆点；大小逐点各给直径（磅）。"""
    need(mark.get("color_scale") != "log", "matlab_not_supported", what="log color scale")
    need(not mark.get("label"), "matlab_not_supported", what="legend_scatter")
    spec = dict(_shades(mark), diameter_factor=1.0)
    style = {} if mark["alpha"] == 1 else dict(alpha=mark["alpha"])
    series = add("scatter", mark["x"], mark["y"], style, point_scale=spec)
    for field, name in (("column", "values"), ("size_column", "size")):
        spec[field] = f"{name}_{series['id']}"
        columns[spec[field]] = list(mark[name])


def _shades(mark) -> dict:
    """来源把色阶范围等分给色图的每一色，超出的取两端的色。"""
    low, high = mark["limits"]
    colors = [_color(c) for _, c in mark["cmap"]]
    spacing = mark.get("color_scale", "linear")
    if spacing == "log":
        known = [v for row in mark["values"] for v in row if v is not None]
        need(low > 0 and min(known, default=1) > 0, "matlab_not_supported", what="log color scale")
        levels = [low * (high / low) ** (k / len(colors)) for k in range(len(colors))] + [high]
    else:
        levels = [low + (high - low) * k / len(colors) for k in range(len(colors))] + [high]
    return dict(
        levels=levels,
        colors=colors,
        under=colors[0],
        over=colors[-1],
        **({"level_spacing": "log"} if spacing == "log" else {}),
    )


def _image(mark, grids, add, box, axis) -> None:
    """按色阶取色的格子图与等高线。"""
    cut = mark["kind"] == "contours"
    x, y = (mark["x"], mark["y"]) if cut else (mark["x_edges"], mark["y_edges"])
    spec = dict(
        extent=[x[0], x[-1], y[0], y[-1]],
        **_shades(mark),
    )
    if cut:
        spec["contour_axes"] = [x, y]
        spec["contours"] = dict(levels=mark["levels"], filled=mark["filled"])
        if line := mark["line"]:
            spec["contours"]["line"] = dict(width=line["width"])
            if dash := line.get("dash"):
                style, stroke = _dashes(dash, line["width"])
                spec["contours"]["line"].update(linestyle=style, dash_stroke=stroke)
            if line["color"] != "flat":
                spec["contours"]["line"]["color"] = _color(line["color"])
        if mark.get("labels"):
            spec["contours"]["labels"] = _contour_labels(mark, box, axis)
    else:
        spec["exact_cells"] = True
    series = add("image", (), (), {}, mark.get("label") or "", image_spec=spec)
    series["x"] = series["y"] = "-"
    series["grid"] = f"g_{series['id']}"
    grids[series["grid"]] = dict(values=mark["values"])


def _colorbars(guides, marks, series, places, height, ref, draft) -> list:
    """一个子图的色条：与它的格子图同一份色阶，刻度在数值处、文字照写。"""
    if not guides:
        return []
    cells = [m for m in marks if m.get("scale")]
    need(len(guides) == len(cells) == 1, "matlab_not_supported", what="colorbar")
    guide, mark, (index, own) = guides[0], cells[0], places
    need(
        guide["scale_type"] == mark.get("color_scale", "linear")
        and guide["ticks"]
        and guide["tick"]["direction"] == "in"
        and guide["border"]
        and (guide["limits"], guide["cmap"]) == (mark["limits"], mark["cmap"]),
        "matlab_not_supported",
        what="colorbar",
    )
    flat = guide["orient"] == "horizontal"
    side = guide.get("side") or ("bottom" if flat else "right")  # 刻度文字在哪一侧
    (image,) = [s for s in series if "image_spec" in s or "point_scale" in s]
    spec = image.get("image_spec") or image["point_scale"]
    low, high = mark["limits"]
    x, y, w, h = guide["rect"]
    rect = _drawn(ref, [x, height - y - h, w, h])
    pen = dict(color=_color(guide["tick"]["color"]), width=guide["tick"]["width"])
    need(
        (_color(guide["border"]["color"]), guide["border"]["width"])
        == (pen["color"], pen["width"]),
        "matlab_not_supported",
        what="colorbar",
    )
    plain = dict(pen, visible=True, labels=False, direction="none", length=0.0)
    # 来源的刻度线是方头；细线上看不出
    mark = dict(plain, labels=True, direction="in", length=guide["tick"]["length"])
    text = guide["tick_text"]
    spec.update(
        colorbar_rect=rect,
        colorbar_title="",
        colorbar_extend="neither",
        colorbar_named_ticks=[
            dict(value=min(max(t["at"], low), high), label=t["label"])
            for t in sorted(guide["ticks"], key=lambda t: t["at"])
        ],
        colorbar_style=dict(
            label_pad=3.0,
            label_shift_em=[0.0, 0.0],
            outline_color=pen["color"],
            outline_width=pen["width"],
            edges={
                **dict.fromkeys(("bottom", "top") if flat else ("left", "right"), plain),
                side: dict(mark, cap="projecting"),
            },
        ),
    )
    if minor := guide.get("minor"):
        spec["colorbar_minor_ticks"] = dict(
            values=[min(max(v, low), high) for v in minor], length=guide["tick"]["length"] / 2
        )
    if title := guide["title"]:
        need(
            (title["weight"], title["style"], title["rotation"])
            == ("normal", "normal", 0 if flat else 90),
            "matlab_not_supported",
            what="colorbar",
        )
        spec["colorbar_title"] = title["text"]
        spec["colorbar_style"]["title"] = dict(
            fontfamily=title["family"],
            fontsize=draft.size(f"axes_{own}.title", title["text"], title["size"]),
            color=_color(title["color"]),
            gap=20.0,
            **({} if side == "top" else {"side": side}),
        )
    need(
        (text["weight"], text["style"]) == ("normal", "normal"),
        "matlab_not_supported",
        what="colorbar",
    )
    gid = f"axes_{own}.{'x' if flat else 'y'}ticks"
    left, top, right, bottom = rect[0], rect[1], rect[0] + rect[2], rect[1] + rect[3]
    beside = dict(
        right=(right, top - 30, right + 60, bottom + 30),
        left=(left - 60, top - 30, left, bottom + 30),
        bottom=(left - 30, bottom, right + 30, bottom + 40),
        top=(left - 30, top - 40, right + 30, top),
    )[side]
    draft.put(
        gid,
        fontsize=draft.size(
            gid,
            guide["ticks"][0]["label"],
            text["size"],
            beside,
        ),
        color=_color(text["color"]),
    )
    names = [t["label"] for t in guide["ticks"]]
    image["cbar_node"] = f"scale{index + 1}" if index else "scale"
    return [dict(at=index, spec=spec, rect=rect, names=names, gid=gid, side=side)]


def _object(mark_id) -> str:
    """同一绘图对象的几条标记共用的部分：id 末段是种类（误差棒、连线、记号），多子图时再带 ``@面板``。"""
    name, _, panel = str(mark_id).partition("@")
    return name.rsplit("-", 1)[0] + "@" + panel


def _marker(spot) -> dict:
    name = _MARKERS.get(spot["marker"])
    need(name, "matlab_not_supported", what="marker", detail=spot["marker"])
    # 提取结果给的是外接直径；方块按边长、叉号按所在方框的边长画
    size = spot["size"] / 2**0.5 if name in ("s", "x") else spot["size"]
    need(spot["face"] or spot["edge"], "matlab_not_supported", what="marker", detail="no ink")
    # 半透明的记号：填色与描边同一个透明度（或没有描边）才能记成整条系列的透明度
    ink = {c[7:].upper() or "FF" for c in (spot["face"], spot["edge"]) if c and c != "none"}
    need(len(ink) < 2, "matlab_not_supported", what="marker_transparency")
    faint = {} if ink <= {"FF"} else dict(alpha=round(int(ink.pop(), 16) / 255, 4))
    if faint:
        spot = spot | {k: spot[k] and spot[k][:7] for k in ("face", "edge")}
    # 没有描边的记号：边色取面色、笔宽 0
    return dict(
        **faint,
        marker=name,
        markersize=size,
        markerfacecolor=_color(spot["face"]),
        markeredgecolor=_color(spot["edge"] or spot["face"]),
        markeredgewidth=spot["edge_width"] if spot["edge"] else 0,
    )


def _errorbar(mark, axis, columns, add) -> None:
    """误差棒：单独一条不连线的误差棒系列；连线与记号是另一条曲线。两侧不等长时各用一列。

    ``pos`` 是棒所在的位置，``center`` / ``low`` / ``high`` 沿误差方向。
    """
    flat = mark["orient"] == "h"
    along, across = ("x", "y") if flat else ("y", "x")
    # 点本身缺数据时整根不画；只有一侧长度缺数据时，那一侧的须与帽都不画
    rows = [
        row
        for row in zip(*(mark[k] for k in ("pos", "center", "low", "high")))
        if None not in row[:2] and row[2:] != (None, None)
    ]
    need(bool(rows), "matlab_not_supported", what="nan_errorbar")
    pos, center, low, high = ([row[i] for row in rows] for i in range(4))
    if only := mark.get("cap_end"):  # 整个系列只给一侧
        low, high = (low, [None] * len(pos)) if only == "low" else ([None] * len(pos), high)
    up = ["" if b is None else round(b - c, 12) for c, b in zip(center, high)]
    down = ["" if a is None else round(c - a, 12) for c, a in zip(center, low)]
    limits = axis[f"{along}lim"]
    span = max(abs(limits[1] - limits[0]), 1e-12)
    even = "" not in [*up, *down] and all(abs(a - b) <= span * 1e-6 for a, b in zip(up, down))
    pen = mark["line"]
    _opaque(pen["color"], "line_transparency")
    need(not pen["dash"], "matlab_not_supported", what="dashed_errorbars")
    style = dict(
        color=pen["color"][:7],
        linewidth=pen["width"],
        linestyle="none",
        capsize=mark["cap"],
        cap_thickness="linewidth",
    )
    x, y = (center, pos) if flat else (pos, center)
    series = add("errorbar", x, y, style, **(dict(orientation="horizontal") if flat else {}))
    series["yerr"] = f"e_{series['id']}"  # 按系列起名：多个子图的数据列合在一张表里
    columns[series["yerr"]] = up
    if axis[f"{along}scale"] == "log" and any(v is not None and v <= 0 for v in [*low, *high]):
        axis["log_nonpositive"] = "mask"  # 够到零或负值的那一侧整个不画
    if not even:
        series["yerr_minus"] = f"d_{series['id']}"
        columns[series["yerr_minus"]] = down


def _shape(spot) -> dict:
    if spot["marker"] in _OUTLINED:
        width, outline = _OUTLINED[spot["marker"]]
        return dict(
            marker_geometry=[dict(shape="*", width=width, height=1, offset_y=0, outline=outline)]
        )
    if not (found := _TRIANGLES.get(spot["marker"])):
        return {}
    width, height, dx, dy = (round(v, 6) for v in found)
    return dict(
        marker_geometry=[
            dict(shape=spot["marker"], width=width, height=height, offset_x=dx, offset_y=dy)
        ]
    )


def _dashes(dash, width) -> tuple[str, dict]:
    """段长（磅）→ 线型名与按线宽倍数记的段长。"""
    need(len(dash) in (2, 4), "matlab_not_supported", what="dash")
    name = "-." if len(dash) == 4 else _LINE_STYLES[(dash[0] < dash[1], False)]
    return name, dict(capstyle="butt", patterns={name: [v / width for v in dash]})


def _pen(pen) -> tuple[dict, dict]:
    style = dict(color=pen["color"][:7], linewidth=pen["width"], linestyle="-")
    extra = dict(line_cap="butt")  # MATLAB 的线端齐平；改成虚线时另看 dash_stroke
    if len(pen["color"]) == 9 and not pen["color"].upper().endswith("FF"):
        style["alpha"] = round(int(pen["color"][7:], 16) / 255, 4)
    if dash := pen["dash"]:
        style["linestyle"], extra["dash_stroke"] = _dashes(dash, pen["width"])
    return style, extra


def _baseline(mark, axis, spine, add, plain=False) -> None:
    """柱基线：与框线重合时不用另画；框内且框线在时用零线；其余画一条两点线。"""
    across = "x" if mark["orient"] == "h" else "y"  # 基线沿哪根轴
    low, high = axis["ylim" if across == "x" else "xlim"]
    at, pen = mark["at"], mark["line"]
    if not low <= at <= high:
        return
    if spine[across]:
        if at in (low, high):
            return
        if at == 0 and not plain:
            axis.setdefault("zero_lines", []).append(across)
            return
    ends = axis["xlim" if across == "x" else "ylim"]
    x, y = (ends, [at, at]) if across == "x" else ([at, at], ends)
    add("line", x, y, dict(color=_color(pen["color"]), linewidth=pen["width"], linestyle="-"))


def _legends(guides, labels, bars, total, axes, height, ref, draft) -> list:
    """一个子图的图例；``labels`` 是它自己的系列名，``total`` = 连它在内已有几条系列。"""
    need(len(guides) <= 1, "matlab_not_supported", what="guides")
    if not guides:
        return []
    guide = guides[0]
    need(not guide["title"], "matlab_not_supported", what="legend_title")
    x, y, w, h = guide["rect"]
    entries, used = [], set()
    for index, entry in enumerate(guide["entries"]):
        at = next((i for i, v in enumerate(labels) if v == entry["label"] and i not in used), None)
        need(at is not None, "matlab_not_supported", what="legend_entry")
        used.add(at)
        series = f"s{total - len(labels) + at + 1}"
        entries.append(dict(index=index, series=series, label=entry["label"]))
        if entry["swatch"].get("rings"):
            entries[-1]["sample"] = "contour"
        # 误差棒的图例键是横线叠竖须与两个帽
        if more := entry["swatch"].get("more"):
            need(len(more) == 1 and series in bars, "matlab_not_supported", what="errorbar_legend")
            _, low, _, high = more[0]["strokes"][0]
            rise = abs(high - low) * guide["key_size"][1]  # pt
            # 图例里的帽宽是 min(CapSize, 6)
            entries[-1].update(overlay=[bars[series]], overlay_height=rise, overlay_cap_max=6)
        if spot := entry["swatch"].get("marker") or None:
            if spot.get("fixed"):
                entries[-1]["marker_size"] = _marker(spot)["markersize"]
            elif "max" in spot:
                entries[-1]["marker_size_max"] = _marker(dict(spot, size=spot["max"]))["markersize"]
    first = guide["entries"][0]
    text = guide["entry_text"]
    size = draft.size("axes_0.legend", first["label"], text["size"])
    for item in entries:
        if "overlay_height" in item:  # 合同里是图例字号的倍数
            item["overlay_height"] = round(item["overlay_height"] / size, 4)
    key_w, key_h = guide["key_size"]
    # 柱与线混排时色块不一定在第一行
    patches = (entry["swatch"].get("patch") for entry in guide["entries"])
    patch = next(filter(None, patches), None)
    cell = key_h * patch["box"][3] if patch else size
    item = dict(
        id=f"main{draft.at + 1}" if draft.at else "main",
        axes=axes,
        node=f"legend{draft.at + 1}" if draft.at else "legend",
        rect=_drawn(ref, [x, height - y - h, w, h]),
        anchor="upper left",
        handle_height=max((cell / size - 0.245) / 0.65, 0.05),
        entries=entries,
        row_padding={mode: [0.4, 0.4, 0.4, 0.4] for mode in ("clear", "painted")},
    )
    if patch:
        # 标定时键高随线样本的高低走，色块的高另给
        item["sample_box"] = [0, 1, cell / size, 0]
    border = guide["border"]
    reach = first["label_at"][0] - first["key_at"][0]  # 键中心到名称左缘
    swatch = first["swatch"]
    if not swatch.get("line") and not patch:  # 只有记号时来源用窄键
        key_w = max(2 * (reach - 0.25 * size), 0.1)
    draft.put(
        "axes_0.legend",
        fontsize=size,
        frameon=bool(border),
        ncol=guide["columns"],
        frame_rounded=False,
        framealpha=1.0,
        borderpad=0.0,
        labelspacing=0.2,
        columnspacing=1.0,
        handlelength=key_w / size,
        handletextpad=max((reach - key_w / 2) / size, 0.0),
    )
    if border:
        draft.put(
            "axes_0.legend", edgecolor=_color(border["color"]), frame_linewidth=border["width"]
        )
    if guide["background"]:
        draft.put("axes_0.legend", facecolor=_color(guide["background"]))
    for index in range(len(entries)):
        draft.put(f"axes_0.legend.texts_{index}", color=_color(text["color"]))
    return [item]


# 屏幕缩放 100%、125%、150%、200%、250%、300% 下一像素的磅数
_PIXELS = (0.75, 0.6, 0.5, 0.375, 0.3, 0.25)


def _nominal(facts) -> set:
    """提取结果里出现过的原字号。"""
    if isinstance(facts, list):
        return set().union(*map(_nominal, facts))
    if not isinstance(facts, dict):
        return set()
    own = (
        {facts["size"]}
        if "family" in facts and isinstance(facts.get("size"), (int, float))
        else set()
    )
    return own.union(*map(_nominal, facts.values()))


def _math_layout(script, ref: dict, nominal: set) -> dict:
    """MATLAB 的上下标排法（R2025a 实测）。

    字号是脚本里的原字号乘倍数、再向下取到一个屏幕像素；正文字号同样由原字号取到像素。一像素合多少 pt
    随屏幕缩放变，由页上的字号反推。只把页上确实量到的成对字号记下。
    带上下标的图例行里示意抬、压的比例也对着导出页量得。
    """
    if not script:
        return {}
    measured = sorted({round(item["size"], 4) for item in ref["texts"]}, reverse=True)
    pairs = []

    def snapped(size, pixel):
        return math.floor(size / pixel + 1e-6) * pixel

    def drawn(size):
        return next((m for m in measured if abs(m - size) < 0.01), None)

    # 文字里用 \fontsize 另写的字号不在提取结果里，按整磅推
    guesses = {math.ceil(size - 1e-6) for size in measured} - nominal
    for pixel in _PIXELS:
        if any(abs(size - round(size / pixel) * pixel) > 0.01 for size in measured):
            continue
        for size in [*sorted(nominal, reverse=True), *sorted(guesses, reverse=True)]:
            pair = [drawn(snapped(size, pixel)), drawn(snapped(size * script["size"], pixel))]
            if None not in pair and pair[0] not in [body for body, _ in pairs]:
                pairs.append(pair)
    layout = dict(
        script_size=script["size"],
        script_shift=script["shift"],
        legend_shift=dict(up=0.22, down=0.46),
    )
    if pairs:
        layout["script_sizes"] = pairs[:16]
    return layout


def _spot(item, ref, page) -> tuple:
    """版面级总标题的落点（提取端只有字与样式）：页上字同、字号相近、最居中的那一处的中心。"""
    same = [t for t in ref["texts"] if claims(item["text"], t["key"])]
    need(same, "matlab_not_supported", what="figure_text")
    across = 1 if item["rotation"] else 0

    def off(text):
        box = text["box"]
        middle = (box[across] + box[across + 2]) / 2
        return round(abs(text["size"] - item["size"])), abs(middle - page[across] / 2)

    box = min(same, key=off)["box"]
    return (box[0] + box[2]) / 2, (box[1] + box[3]) / 2


def _titles(facts, height, ref, draft, axes, boxes) -> tuple[list, list]:
    """页面文字；返回 ``(文字, 其中整页总标题的 id)``。

    子图标题挂在所属坐标区上（``data_anchor``，锚在上沿中点）：归属由此记下，挪、缩子图时跟着走；
    ``x`` / ``y`` 是离锚点的偏移（pt，向右、向上）。
    """
    found, headings, sources = [], [], {}
    ids = [p.get("id") for p in facts["panels"]]
    several = len(ids) > 1
    for item in facts["texts"]:
        need(item["role"] == "title", "matlab_not_supported", what="figure_text")
        need("\n" not in item["text"], "matlab_not_supported", what="multiline_text")
        gid = f"title{len(found) + 1}"
        artist = f"fig.texts_{len(found)}"
        anchor = {}
        if "x" in item:
            index = ids.index(item["panel"]) if several else 0
            box = boxes[index]
            x = item["x"] - (box["x0"] + box["x1"]) / 2
            y = box["y0"] - (height - item["y"])
            anchor["data_anchor"] = dict(axes=axes[index]["id"], x=0.5, y=1.0, space="axes")
            if "source" in item:
                sources[gid] = item["source"]
        else:
            need(item["rotation"] in (0, 90), "matlab_not_supported", what="figure_text")
            x, y = _spot(item, ref, (facts["size"][0], height))
            headings.append(gid)
            if "source" in item:
                sources[gid] = item["source"]
            if item["rotation"]:
                draft.put(artist, rotation=item["rotation"])
        if item["weight"] == "bold":
            draft.put(artist, weight="bold")
        found.append(
            dict(
                id=gid,
                node=gid,
                x=x,
                y=y,
                text=item["text"],
                fontsize=draft.size(gid, item["text"], item["size"]),
                color=_color(item["color"]),
                **anchor,
            )
        )
    return found, headings, sources


def _multiplier(item, flat, right, box, height) -> dict:
    """刻度的公共倍数（×10ⁿ）、日期轴末端的年份、时长轴末端的单位：当作坐标区里的文字，钉在这根轴末端的框角上。"""
    y = height - item["y"]
    right, up = float(flat or right), float(abs(y - box["y0"]) < abs(y - box["y1"]))
    return dict(
        item,
        text=[item["text"]],
        space="axes",
        ticks="x" if flat else "y",
        x=[right],
        y=[up],
        dx=item["x"] - box["x1" if right else "x0"],
        dy=box["y0" if up else "y1"] - y,
        source=dict(type="Exponent" if "exponent" in item else "AxisCaption"),
    )


def _notes(notes, facts, draft, axes, boxes, texts, sources) -> None:
    """坐标区里的文字（``text`` 与参考线的文字），锚在数据坐标上，排在各标题之后。"""
    for mark, index in notes:
        artist, gid = f"fig.texts_{len(texts)}", f"note{len(texts) + 1}"
        text = mark["text"][0]
        if mark["ha"] != "left":
            draft.put(artist, ha=mark["ha"])
        if mark["rotation"]:
            draft.put(artist, rotation=mark["rotation"])
        if mark["weight"] == "bold":
            draft.put(artist, weight="bold")
        if mark["style"] == "italic":
            draft.put(artist, style="italic")
        need(mark["family"] == facts["font"]["family"], "matlab_not_supported", what="text_font")
        source = mark["source"]
        sources[gid] = dict(source, axes=facts["panels"][index].get("source"))
        texts.append(
            dict(
                id=gid,
                node=gid,
                x=mark["dx"],
                y=mark["dy"],
                text=text,
                fontsize=draft.size(gid, text, mark["size"], tuple(boxes[index].values())),
                color=_color(mark["color"]),
                data_anchor=dict(
                    axes=axes[index]["id"],
                    x=mark["x"][0],
                    y=mark["y"][0],
                    **({"space": mark["space"]} if "space" in mark else {}),
                ),
                **({"follows_ticks": mark["ticks"]} if "ticks" in mark else {}),
            )
        )


def _reference(at, across, pen, axis, add) -> None:
    # 在范围外的也留着：画面上看不见，改了范围会露出来
    if at <= 0 and axis["yscale" if across == "x" else "xscale"] == "log":
        return  # 对数轴上没有这个位置
    style, extra = _pen(pen)
    add("line", [at], [at], style, reference_line={"y" if across == "x" else "x": at}, **extra)
