"""结构块第三期（ADR 0245 第七节）：改图助手回答里**由程序算**的三种主体——色觉对照、印刷尺寸、期刊对照。

模型只决定「用哪种卡片」，数字一律在这里算：同一份结果既写进 `<figure_facts>` 让模型的结论有据可依（`fact_lines`），
又由 `answerblocks.clean` 原样画成卡片（`AnswerContext`）。算不出来（没有两种以上的系列颜色 / 没有图宽或栏宽 /
话里没有两本库里的期刊）就没有那一项：模型写了那种主体也只留结论，不出空卡。

全是纯函数，不联网、不读用户数据文件：输入是本图 manifest、请求里的出版规范块（`changeplan.clean_standard`）
和用户这一句话；期刊参数取本机期刊库（`journals`，远程目录里本机没有的期刊不算）。
"""

from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass, field

from . import journals as journals_mod, preflight

# --------------------------------------------------------------------------- 系列颜色
#: 与前端 `stylePresets.PALETTE_PROP` 同一份：系列承接颜色的属性
PALETTE_PROP = {"line": "color", "scatter": "facecolor", "bar_series": "facecolor"}
MAX_SERIES = 8
_HEX = re.compile(r"^#([0-9a-fA-F]{6})([0-9a-fA-F]{2})?$")
_HEX3 = re.compile(r"^#([0-9a-fA-F]{3})$")


def _elements(manifest: object) -> list[dict]:
    els = manifest.get("elements") if isinstance(manifest, dict) else None
    return (
        [e for e in els if isinstance(e, dict) and isinstance(e.get("gid"), str)]
        if isinstance(els, list)
        else []
    )


def _fields(el: dict) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for f in el.get("editable") or []:
        if isinstance(f, dict) and isinstance(f.get("prop"), str):
            out[f["prop"]] = f
    return out


def _hidden(el: dict) -> bool:
    v = _fields(el).get("visible", {}).get("value")
    return v is False


def _hex(v: object) -> str | None:
    if not isinstance(v, str):
        return None
    s = v.strip()
    m = _HEX.match(s)
    if m:
        return "#" + m.group(1).lower()
    m = _HEX3.match(s)
    if m:
        return "#" + "".join(c * 2 for c in m.group(1)).lower()
    return None


def _name(el: dict) -> str:
    lab = _fields(el).get("label", {}).get("value")
    if isinstance(lab, str) and lab.strip() and not lab.startswith("_"):
        return lab.strip()[:40]
    return str(el.get("label") or "")[:40]


def _bar_groups(el: dict, by_gid: dict[str, dict]) -> list[list[str]] | None:
    """逐柱分了颜色的柱组 → 每种颜色各是哪几根柱；整组同色 = None。`palette_groups` 是每根柱（`<gid>.bar_<k>`）的颜色序号，
    `-1` = 空心柱不算。同前端 `stylePresets.barColorGroups`。"""
    raw = el.get("palette_groups")
    if el.get("role") != "bar_series" or not isinstance(raw, list):
        return None
    out: dict[int, list[str]] = {}
    for k, g in enumerate(raw):
        gid = f"{el['gid']}.bar_{k}"
        if type(g) is int and g >= 0 and "facecolor" in _fields(by_gid.get(gid) or {}):
            out.setdefault(g, []).append(gid)
    return [out[g] for g in sorted(out)] or None


def series_colors(manifest: object) -> list[dict]:
    """图里参与配色的系列颜色 `[{name, color}]`（去重、按出现顺序、至多 `MAX_SERIES` 种）。取法同前端 `canvasPaletteColors`：
    折线 / 散点 / 柱组的承接属性，装饰线（`palette_series: false`）不算，逐柱分了颜色的柱组每种颜色算一种，`none` 不算。"""
    els = [e for e in _elements(manifest) if not _hidden(e)]
    by_gid = {e["gid"]: e for e in els}
    out: list[dict] = []
    seen: set[str] = set()
    for el in els:
        prop = PALETTE_PROP.get(str(el.get("role")))
        if not prop or el.get("palette_series") is False:
            continue
        groups = _bar_groups(el, by_gid)
        for src in [by_gid[g[0]] for g in groups] if groups else [el]:
            c = _hex(_fields(src).get(prop, {}).get("value"))
            if c is None or c in seen:
                continue
            seen.add(c)
            out.append({"name": _name(el) or f"{len(out) + 1}", "color": c})
    return out[:MAX_SERIES]


def _achromatic(color: str) -> bool:
    r, g, b = (int(color[i : i + 2], 16) for i in (1, 3, 5))
    return max(r, g, b) - min(r, g, b) <= 16


def _series_errorbars(manifest: dict) -> set[str]:
    """自己就是一条系列的误差线（`errorbar()` 连线带误差线一起画的那种，关系表里它的系列就是它自己）。
    柱上的、说不清归谁的都不算：前者跟着系列走，后者不动。"""
    rel = manifest.get("relations")
    rows = rel.get("relations") if isinstance(rel, dict) else None
    return {
        r["from"]
        for r in rows or []
        if isinstance(r, dict)
        and r.get("type") == "errorbar->series"
        and r.get("confidence") == "certain"
        and isinstance(r.get("from"), str)
        and r["from"] == r.get("to")
    }


def palette_slots(manifest: object) -> list[tuple[str, list[tuple[str, str]]]] | None:
    """整套换配色时要改的格子：`[(此刻的颜色, [(gid, 属性), …]), …]`，按出现顺序，同色的归一格（换完仍同色）。

    取法同 `series_colors`（不截断），再加两种：`errorbar()` 画的带误差线的线（整条是一个元素，不归哪条系列时自己算一条）、
    与某条系列同色的填充带（置信带，跟着那条系列）。没有名字的灰 / 黑线（参考线）与灰 / 黑点（叠在柱上的原始数据点），图里还有别的系列时不动。
    认不全就返回 None、交给模型：有箱线 / 小提琴这类主体（`palette_body`）、有对不上颜色的数据面（`palette_unclaimed`）、
    某个系列的颜色不是一个色值。图例示意与柱上的误差线不在这里列，由 `changeplan.link_changes` 按关系带上。"""
    if not isinstance(manifest, dict):
        return None
    els = _elements(manifest)
    if any(e.get("palette_body") is True for e in els):
        return None
    by_gid = {e["gid"]: e for e in els}
    alone = _series_errorbars(manifest)
    slots: dict[str, list[tuple[str, str]]] = {}
    plain: dict[str, list[tuple[str, str]]] = {}  # 没有名字的灰 / 黑线、点
    for el in els:
        role = str(el.get("role"))
        prop = "color" if role == "errorbar" and el["gid"] in alone else PALETTE_PROP.get(role)
        if not prop or el.get("palette_series") is False or _hidden(el):
            continue
        groups = _bar_groups(el, by_gid)
        named = bool(str(_fields(el).get("label", {}).get("value") or "").strip("_ "))
        for gid in [g for grp in groups for g in grp] if groups else [el["gid"]]:
            color = _hex(_fields(by_gid[gid]).get(prop, {}).get("value"))
            if color is None:
                return None
            ref = role in ("line", "scatter", "errorbar") and not named and _achromatic(color)
            (plain if ref else slots).setdefault(color, []).append((gid, prop))
    slots = slots or plain
    bands = 0
    for el in els:
        if el.get("role") != "fill" or _hidden(el):
            continue
        cell = slots.get(_hex(_fields(el).get("facecolor", {}).get("value")) or "")
        if cell is not None:
            cell.append((el["gid"], "facecolor"))
            bands += 1
    if bands < (manifest.get("palette_unclaimed") or 0):
        return None
    return list(slots.items()) or None


def colormap_targets(manifest: object) -> list[tuple[str, str]] | None:
    """换色带时要改的格子：有色条就只改色条（同一份色阶的热图会跟着），没有色条就改每个按数值上色的元素；没有 = None。"""
    has = [e for e in _elements(manifest) if "cmap" in _fields(e)]
    bars = [e for e in has if e.get("role") == "colorbar"]
    return [(e["gid"], "cmap") for e in bars or has] or None


_COLOR_PROPS = ("color", "facecolor", "markerfacecolor", "markeredgecolor", "handle_color")


def shows_palette(before: object, after: object, changes: list[dict]) -> bool:
    """改完那张图里，参与配色的颜色 / 色带是不是真的都换成了要的：没有漏掉的系列 / 热图，也没有哪处（图例示意、标记）还留着旧颜色。"""
    want = {c["value"].lower() for c in changes if isinstance(c.get("value"), str)}
    if any(c["prop"] == "cmap" for c in changes):
        now = {
            str(f["cmap"].get("value")).lower()
            for e in _elements(after)
            if "cmap" in (f := _fields(e))
        }
        return now == want
    slots, old = palette_slots(after), palette_slots(before)
    if not slots or not old or {color for color, _ in slots} != want:
        return False
    stale = {color for color, _ in old if not _achromatic(color)} - want
    # 柱图的 `yerr` 误差线：元素表里的颜色取自横帽线的 `color`，不是画出来的描边色，不能拿来判「还留着旧颜色」
    bars = {str(e["gid"]).split(".")[0] for e in _elements(after) if e.get("role") == "bar_series"}
    return not any(
        _hex(f[p].get("value")) in stale
        for e in _elements(after)
        if not _hidden(e) and not (e.get("role") == "errorbar" and e["gid"].split(".")[0] in bars)
        for f in (_fields(e),)
        for p in _COLOR_PROPS
        if p in f
    )


# --------------------------------------------------------------------------- 色觉模拟
#: Machado, Oliveira & Fernandes 2009，严重度 1.0（线性 RGB 上的 3×3 矩阵）
_MACHADO = {
    "deutan": (
        (0.367322, 0.860646, -0.227968),
        (0.280085, 0.672501, 0.047413),
        (-0.01182, 0.04294, 0.968881),
    ),
    "protan": (
        (0.152286, 1.052583, -0.204868),
        (0.114503, 0.786281, 0.099216),
        (-0.003882, -0.048116, 1.051998),
    ),
}
VISION_MODES = ("normal", "deutan", "protan", "gray")
#: 两色在 CIELAB 里的距离（ΔE76）小于它算「几乎同色」；黑白打印只比明度 L*
DELTA_E_CLOSE = 12.0
DELTA_L_CLOSE = 10.0


def _lin(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _srgb(c: float) -> float:
    c = min(1.0, max(0.0, c))
    return 12.92 * c if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055


def _rgb_lin(h: str) -> tuple[float, float, float]:
    return tuple(_lin(int(h[i : i + 2], 16) / 255) for i in (1, 3, 5))  # type: ignore[return-value]


def _to_hex(lin: tuple[float, float, float]) -> str:
    return "#" + "".join(f"{round(_srgb(c) * 255):02x}" for c in lin)


def _simulate(lin: tuple[float, float, float], mode: str) -> tuple[float, float, float]:
    if mode == "normal":
        return lin
    if mode == "gray":
        y = 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]
        return (y, y, y)
    m = _MACHADO[mode]
    return tuple(min(1.0, max(0.0, r[0] * lin[0] + r[1] * lin[1] + r[2] * lin[2])) for r in m)  # type: ignore[return-value]


def _lab(lin: tuple[float, float, float]) -> tuple[float, float, float]:
    r, g, b = lin
    x = (0.4124 * r + 0.3576 * g + 0.1805 * b) / 0.95047
    y = 0.2126 * r + 0.7152 * g + 0.0722 * b
    z = (0.0193 * r + 0.1192 * g + 0.9505 * b) / 1.08883

    def f(t: float) -> float:
        return t ** (1 / 3) if t > 216 / 24389 else (24389 / 27 * t + 16) / 116

    fx, fy, fz = f(x), f(y), f(z)
    return (116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz))


def vision(manifest: object) -> dict | None:
    """各系列颜色在正常视觉、绿色弱、红色弱、黑白打印下的样子与「几乎分不开」的两两组合。系列颜色不到两种 = None。

    → `{"series": [{name, color}], "rows": [{"mode", "colors": [模拟后的色值], "pairs": [[i, j], …]}]}`；`pairs` 空 = 都分得开。"""
    series = series_colors(manifest)
    if len(series) < 2:
        return None
    lins = [_rgb_lin(s["color"]) for s in series]
    rows = []
    for mode in VISION_MODES:
        sim = [_simulate(c, mode) for c in lins]
        labs = [_lab(c) for c in sim]
        pairs = []
        for i in range(len(labs)):
            for j in range(i + 1, len(labs)):
                if mode == "gray":
                    close = abs(labs[i][0] - labs[j][0]) < DELTA_L_CLOSE
                else:
                    close = math.dist(labs[i], labs[j]) < DELTA_E_CLOSE
                if close:
                    pairs.append([i, j])
        rows.append({"mode": mode, "colors": [_to_hex(c) for c in sim], "pairs": pairs})
    return {"series": series, "rows": rows}


_MODE_WORD = {"normal": "正常视觉", "deutan": "绿色弱", "protan": "红色弱", "gray": "黑白打印"}


def vision_fact(v: dict) -> str:
    names = [s["name"] for s in v["series"]]
    parts = []
    for r in v["rows"]:
        if r["pairs"]:
            bad = "、".join(f"「{names[i]}」与「{names[j]}」" for i, j in r["pairs"][:4])
            parts.append(f"{_MODE_WORD[r['mode']]}下{bad}几乎分不开")
        else:
            parts.append(f"{_MODE_WORD[r['mode']]}下都分得开")
    return (
        f"色觉模拟（Tavotto 按 Machado 2009 在本机算的，{len(names)} 种系列颜色）："
        + "；".join(parts)
        + "。"
    )


# --------------------------------------------------------------------------- 印刷尺寸
def _num(v: object) -> float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    f = float(v)
    return f if math.isfinite(f) and f > 0 else None


def figure_width_mm(manifest: object) -> float | None:
    for el in _elements(manifest):
        v = _fields(el).get("size_mm", {}).get("value")
        if isinstance(v, list) and len(v) == 2:
            w = _num(v[0])
            if w is not None:
                return w
    return None


def min_font_pt(manifest: object) -> float | None:
    """画出来的文字里最小的字号。与预检同一个判据与迭代器（`preflight._iter_font_elements`：
    只量画出来的文字元素，不量图例 / 色条容器上的字号设置器，整体藏起来的图例里的条目也不算）。"""
    if not isinstance(manifest, dict):
        return None
    vals = [
        n
        for _el, size in preflight._iter_font_elements(
            manifest, preflight._hidden_legends(manifest)
        )
        if (n := _num(size)) is not None
    ]
    return min(vals) if vals else None


def _r(v: float, nd: int = 1) -> float:
    return round(v, nd)


def fit(manifest: object, standard: dict | None) -> dict | None:
    """图宽与当前出版规范栏宽的对照；缩放到各栏后图里最小的字变成多大。图宽或栏宽缺一 = None。

    → `{"width_mm", "columns": [{"id": "single" | "double", "mm", "scale", "font_pt"?}], "font_pt"?, "limit_pt"?, "journal"?}`。"""
    w = figure_width_mm(manifest)
    rules = (standard or {}).get("rules") or {}
    cols = []
    font = min_font_pt(manifest)
    for cid, key in (("single", "single_column_width_mm"), ("double", "double_column_width_mm")):
        mm = _num(rules.get(key))
        if mm is None or w is None:
            continue
        col: dict = {"id": cid, "mm": _r(mm), "scale": _r(mm / w, 2)}
        if font is not None:
            col["font_pt"] = _r(font * mm / w)
        cols.append(col)
    if w is None or not cols:
        return None
    out: dict = {"width_mm": _r(w), "columns": cols}
    if font is not None:
        out["font_pt"] = _r(font)
    limit = _num(rules.get("min_font_size_pt")) or _num(rules.get("absolute_min_font_size_pt"))
    if limit is not None:
        out["limit_pt"] = _r(limit)
    name = (standard or {}).get("name")
    if isinstance(name, str) and name:
        out["journal"] = name[:80]
    return out


def fit_fact(f: dict) -> str:
    cols = []
    for c in f["columns"]:
        word = "单栏" if c["id"] == "single" else "双栏"
        verb = "缩到" if c["scale"] < 1 else "放大到"
        tail = (
            f"，图里最小的字 {_fmt(f['font_pt'])} pt → {_fmt(c['font_pt'])} pt"
            if "font_pt" in c
            else ""
        )
        cols.append(f"{word} {_fmt(c['mm'])} mm（{verb} {round(c['scale'] * 100)}%{tail}）")
    lim = f"；规范最小字号 {_fmt(f['limit_pt'])} pt" if "limit_pt" in f else ""
    return (
        f"印刷尺寸（Tavotto 算的）：图宽 {_fmt(f['width_mm'])} mm；" + "、".join(cols) + lim + "。"
    )


def _fmt(v: float) -> str:
    return str(int(v)) if float(v).is_integer() else f"{v:g}"


# --------------------------------------------------------------------------- 期刊对照
MAX_JOURNALS = 3
JOURNAL_ROWS = ("single_mm", "double_mm", "min_font_pt", "fonts", "min_dpi")


def _key(s: str) -> str:
    return unicodedata.normalize("NFKC", s).casefold()


def journals_in(text: str | None) -> list[str]:
    """用户这句话里提到的、本机期刊库里有的期刊 id（按在话里出现的先后，至多 `MAX_JOURNALS` 本）。
    名字 / 别名按最长优先匹配，「Nature Communications」不会再算一本「Nature」；英文名要整词。"""
    if not isinstance(text, str) or not text.strip():
        return []
    try:
        items = journals_mod.list_journals()
    except Exception:  # noqa: BLE001 — 期刊库读不了就当没有，不影响回答
        return []
    hay = _key(text)
    names: list[tuple[str, str]] = []
    for it in items:
        for n in (it["label"], *it.get("aliases", [])):
            if isinstance(n, str) and len(n.strip()) >= 2:
                names.append((_key(n.strip()), it["journal_id"]))
    names.sort(key=lambda x: -len(x[0]))
    taken = [False] * len(hay)
    found: list[tuple[int, str]] = []
    for n, jid in names:
        start = 0
        while (i := hay.find(n, start)) >= 0:
            start = i + 1
            end = i + len(n)
            if any(taken[i:end]):
                continue
            if (
                n[0].isascii()
                and n[0].isalnum()
                and i > 0
                and hay[i - 1].isascii()
                and hay[i - 1].isalnum()
            ):
                continue
            if (
                n[-1].isascii()
                and n[-1].isalnum()
                and end < len(hay)
                and hay[end].isascii()
                and hay[end].isalnum()
            ):
                continue
            for k in range(i, end):
                taken[k] = True
            found.append((i, jid))
    out: list[str] = []
    for _, jid in sorted(found):
        if jid not in out:
            out.append(jid)
    return out[:MAX_JOURNALS]


def journal_table(ids: list[str]) -> dict | None:
    """几本期刊的出图要求对照（两本以上才有）。值取期刊规范库；没规定的项是 `None`（界面写「未规定」）。

    → `{"journals": [{id, label}], "rows": [{"id": 行, "values": [...], "differs": bool}], "rev": 规范库版本}`。"""
    cols, rows_by = [], {r: [] for r in JOURNAL_ROWS}
    try:
        listed = {it["journal_id"]: it["label"] for it in journals_mod.list_journals()}
        rev = journals_mod.catalog_rev()
    except Exception:  # noqa: BLE001
        return None
    for jid in ids[:MAX_JOURNALS]:
        if jid not in listed:
            continue
        try:
            o = journals_mod.journal_override(jid)
        except Exception:  # noqa: BLE001
            continue
        # 只读期刊自己（连同出版社）写下的值：`journal_profile` 会并入 journal-base 的兜底值（如 300 dpi），
        # 那不是这本刊的规定，没写的项保持 None（界面写「未规定」）
        widths = o.get("widths_mm") or {}
        ff = o.get("font_family") or {}
        fonts = [
            f
            for f in [ff.get("latin"), *(ff.get("latin_accepted") or [])]
            if isinstance(f, str) and f
        ]
        body_min = next(
            (
                a.get("value_pt")
                for a in o.get("advisories") or []
                if isinstance(a, dict)
                and a.get("check") == "font-size-recommended"
                and a.get("role") == "body_min"
            ),
            None,
        )
        cols.append({"id": jid, "label": listed[jid]})
        rows_by["single_mm"].append(_num(widths.get("single")))
        rows_by["double_mm"].append(_num(widths.get("double")))
        rows_by["min_font_pt"].append(
            _num(o.get("min_effective_font_size_pt"))
            or _num(o.get("absolute_min_font_size_pt"))
            or _num(body_min)
        )
        rows_by["fonts"].append(" / ".join(dict.fromkeys(fonts))[:60] or None)
        rows_by["min_dpi"].append(_num(o.get("min_raster_dpi")))
    if len(cols) < 2:
        return None
    rows = []
    for rid in JOURNAL_ROWS:
        vals = rows_by[rid]
        if all(v is None for v in vals):
            continue
        rows.append({"id": rid, "values": vals, "differs": len({repr(v) for v in vals}) > 1})
    return {"journals": cols, "rows": rows, "rev": int(rev)}


_ROW_WORD = {
    "single_mm": ("单栏宽", "mm"),
    "double_mm": ("双栏宽", "mm"),
    "min_font_pt": ("最小字号", "pt"),
    "fonts": ("字体", ""),
    "min_dpi": ("位图分辨率下限", "dpi"),
}


def cell(rid: str, v: object) -> str:
    if v is None:
        return "未规定"
    unit = _ROW_WORD[rid][1]
    if isinstance(v, float):
        return f"{_fmt(v)} {unit}".strip()
    return str(v)


def journal_fact(t: dict) -> str:
    names = [j["label"] for j in t["journals"]]
    parts = []
    for r in t["rows"]:
        word = _ROW_WORD[r["id"]][0]
        parts.append(word + " " + " / ".join(cell(r["id"], v) for v in r["values"]))
    return f"期刊要求（Tavotto 期刊规范库，依次为 {' / '.join(names)}）：" + "；".join(parts) + "。"


# --------------------------------------------------------------------------- 对应关系核对
#: 一张卡至多列几处（其余只报数，不静默截掉）
MAX_REL_ROWS = 6
#: 图例样式差异（`legend_style_mismatch` 的 prop）归成三类说法；别的（线宽）叫「样式」
_REL_PROP = {
    "color": "color",
    "markerfacecolor": "color",
    "markeredgecolor": "color",
    "facecolor": "color",
    "edgecolor": "color",
    "linestyle": "linestyle",
    "marker": "marker",
}
_REL_SHAPE = {"line": "line", "scatter": "mark", "bar_series": "bar", "patch": "bar", "fill": "bar"}
_PANEL_NO = re.compile(r"子图 (\d+)")
_QUOTED = re.compile(r"“(.+?)”")


def _put_marker(out: dict, field: dict) -> None:
    """标记形状只认图上此刻画的那个（`marker_current`）：`value` 是用户选中的取值，散点没换过时是 `original`，说不出形状。"""
    fact = field.get("marker_current")
    kind = fact.get("kind") if isinstance(fact, dict) else None
    if kind == "named" and isinstance(fact.get("name"), str):
        out["marker"] = fact["name"][:4]
    elif kind == "path":  # 名字画不出的（元组 / 自定义路径）：带上引擎量好的几何，前端照它画
        out["marker"], out["path"] = "custom", fact


def _sample(el: dict | None, color: str | None = None, shape: str | None = None) -> dict:
    """一端的示意 `{shape, color?, ls?, marker?}`：取元素自己的当前样式，`color` / `shape` 给了就用给的。"""
    fs = _fields(el) if el else {}
    role = str((el or {}).get("role"))
    out: dict = {"shape": shape or _REL_SHAPE.get(role, "line")}
    c = color or _hex((fs.get("color") or fs.get("facecolor") or {}).get("value"))
    if c:
        out["color"] = c
    if out["shape"] in ("line", "mark"):
        ls = fs.get("linestyle", {}).get("value")
        if isinstance(ls, str) and ls in ("--", ":", "-."):
            out["ls"] = ls
        _put_marker(out, fs.get("marker", {}))
        if out["shape"] == "mark" and "marker" not in out:
            out["shape"] = "bar"  # 一组散点有好几种形状 / 形状未知：只给色块，不画一个假的圆
    return out


def relations(manifest: object) -> dict | None:
    """图例 / 误差棒 / 同名系列 / 双轴颜色与它们代表的数据对不对得上（ADR 0219 的核对结果，这里不重新判断）。

    → `{"rows": [{"type": "legend" | "errorbar" | "condition" | "axis", "name", "props", "gid", "a", "b", …}], "ok": [{"type", "count"}], "more"?}`；
    `a` = 对不上的那一方、`b` = 它该对上的那一方。关系没认成（`status` 不是 `ok`）= None；都对得上时 `rows` 为空。
    `ok` 只收**全部比过且一致**的（截断过就一项都不说）。"""
    rel = manifest.get("relations") if isinstance(manifest, dict) else None
    if not isinstance(rel, dict) or rel.get("status") != "ok":
        return None
    by = {e["gid"]: e for e in _elements(manifest)}
    links = [r for r in rel.get("relations") or [] if isinstance(r, dict)]
    legend = [r for r in links if r.get("type") == "legend_entry->series"]
    # 误差棒这类元素自己没有系列名：用确证来源的那一项图例文字
    named = {
        r.get("to"): str(_fields(by[r["from"]]).get("text", {}).get("value") or "")
        for r in legend
        if r.get("from") in by
    }

    def nm(gid: object) -> str:
        el = by.get(str(gid))
        if el is None:
            return ""
        s = str(named.get(gid) or "").strip() or _name(el)
        m = _QUOTED.search(s)
        return (m.group(1) if m else s)[:40]

    def panel(gid: object) -> int | None:
        m = _PANEL_NO.search(str((by.get(str(gid)) or {}).get("label") or ""))
        return int(m.group(1)) if m else None

    rows: list[dict] = []
    for gid, el in by.items():
        diffs, src = el.get("legend_style_mismatch"), by.get(str(el.get("legend_style_source")))
        if not isinstance(diffs, list) or not diffs or src is None or _hidden(el):
            continue
        diffs = [d for d in diffs if isinstance(d, dict) and isinstance(d.get("prop"), str)]
        b = _sample(src)
        a = dict(b)
        props: list[str] = []
        for d in diffs:
            p = _REL_PROP.get(d["prop"], "style")
            if p not in props:
                props.append(p)
            v = d.get("legend")
            if (
                p == "color"
                and _hex(v)
                and (
                    d["prop"] in ("color", "facecolor")
                    or "color" not in a
                    or a["color"] == b.get("color")
                )
            ):
                a["color"] = _hex(v)
            elif p == "linestyle" and isinstance(v, str):
                a.pop("ls", None)
                if v in ("--", ":", "-."):
                    a["ls"] = v
            elif p == "marker":
                a.pop("marker", None)
                a.pop("path", None)
                _put_marker(a, _fields(el).get("handle_marker", {}))
        if props:
            text = str(_fields(el).get("text", {}).get("value") or "") or nm(gid)
            rows.append(
                {"type": "legend", "name": text[:40], "props": props, "gid": gid, "a": a, "b": b}
            )
    for f in rel.get("findings") or []:
        if not isinstance(f, dict) or f.get("subject") not in by:
            continue
        gid, other = f["subject"], by.get(str(f.get("other")))
        detail = f.get("detail") if isinstance(f.get("detail"), dict) else {}
        vals = detail.get("values") if isinstance(detail.get("values"), dict) else {}
        check = f.get("check")
        if check == "errorbar-color-mismatch":
            rows.append(
                {
                    "type": "errorbar",
                    "name": nm(detail.get("series") or gid),
                    "with": nm(f.get("other")),
                    "props": ["color"],
                    "gid": gid,
                    "a": {"shape": "err", "color": _hex(vals.get("errorbar"))},
                    "b": _sample(by.get(str(detail.get("series"))), _hex(vals.get("series"))),
                }
            )
        elif check == "condition-style-mismatch" and other is not None:
            pa, pb = panel(f.get("axes")), panel(str(f.get("other")).split(".")[0])
            if pa is None or pb is None:
                continue
            rows.append(
                {
                    "type": "condition",
                    "name": str(detail.get("label") or nm(gid))[:40],
                    "panels": [pa, pb],
                    "props": [p for p in f.get("props") or [] if p in ("color", "marker")],
                    "gid": gid,
                    "a": _sample(by[gid]),
                    "b": _sample(other),
                }
            )
        elif check == "twin-axis-color-mismatch":
            own = next(
                (
                    r.get("from")
                    for r in links
                    if r.get("type") == "series->axis" and r.get("to") == f.get("axes")
                ),
                None,
            )
            side = detail.get("side")
            rows.append(
                {
                    "type": "axis",
                    "side": side if side in ("left", "right", "top", "bottom") else "right",
                    "name": nm(own),
                    "with": nm(f.get("other")),
                    "props": ["color"],
                    "gid": gid,
                    "a": {"shape": "axis", "color": _hex(vals.get("axis"))},
                    "b": _sample(by.get(str(own)), _hex(vals.get("series"))),
                }
            )
    out: dict = {"rows": rows[:MAX_REL_ROWS], "ok": []}
    if len(rows) > MAX_REL_ROWS:
        out["more"] = len(rows) - MAX_REL_ROWS
    if rel.get("truncated"):
        return out
    kinds = [e.get("kind") for e in rel.get("entities") or [] if isinstance(e, dict)]
    for typ, link, kind in (
        ("legend", "legend_entry->series", "legend_entry"),
        ("errorbar", "errorbar->series", "errorbar"),
        ("colorbar", "colorbar->mappable", "colorbar"),
    ):
        got = [r for r in links if r.get("type") == link]
        if (
            got
            and all(
                r.get("confidence") == "certain" and r.get("check") == "consistent" for r in got
            )
            and kinds.count(kind) <= len(got)  # 没认出来源的那些没比过，不能算进「都一致」
        ):
            out["ok"].append({"type": typ, "count": len(got)})
    return out


_REL_PROP_WORD = {"color": "颜色", "linestyle": "线型", "marker": "标记", "style": "样式"}
_SIDE_WORD = {"left": "左轴", "right": "右轴", "top": "上轴", "bottom": "下轴"}
_REL_OK_WORD = {
    "legend": "图例都与数据一致",
    "errorbar": "误差棒都与所属数据同色",
    "colorbar": "色条范围覆盖全部数据",
}


def relation_text(r: dict) -> str:
    """一处不一致的一句话（事实行与等价 Markdown 共用）。"""
    props = "、".join(_REL_PROP_WORD[p] for p in r["props"]) or "样式"
    if r["type"] == "legend":
        return f"图例「{r['name']}」与数据的{props}不同"
    if r["type"] == "errorbar":
        return f"「{r['name']}」的误差棒用了「{r['with']}」的颜色"
    if r["type"] == "condition":
        return f"「{r['name']}」在子图 {r['panels'][1]} 与子图 {r['panels'][0]} 里{props}不同"
    return f"{_SIDE_WORD[r['side']]}用了「{r['with']}」的颜色，它的数据是「{r['name']}」"


def relations_fact(d: dict) -> str:
    n = len(d["rows"]) + d.get("more", 0)
    tail = f"；另有 {d['more']} 处" if d.get("more") else ""
    return (
        f"对应关系核对（Tavotto 核对的，共 {n} 处对不上）："
        + "；".join(relation_text(r) for r in d["rows"])
        + tail
        + "。"
    )


# --------------------------------------------------------------------------- 色觉事实什么时候带
#: 色觉事实只在这句话问到颜色、打印，或要整体检查 / 改进时才交给模型（Desk c-0fbb29fd4f）：
#: 一直带着时，问字号、线宽、图例位置的回答也会顺带一句「另外，……几乎分不开」（12-22 评测：顺带提及 32% → 49%）
VISION_TOPIC = re.compile(
    r"色|红绿|黑白|灰|打印|检查|核对|问题|投|期刊|审稿|改进|优化|好看|建议|合规|要改"
    r"|分得清|分不清|分辨|区分|辨认|看得清|看不清"
    r"|colou?r|palette|print|gr[ae]y|blind|deuter|protan|tritan|monochrom|black.{0,3}white"
    r"|distinguish|differentiat|tell apart|check|review|problem|issue|submi|journal|improve",
    re.IGNORECASE,
)


def vision_topic(text: str | None) -> bool:
    return isinstance(text, str) and bool(VISION_TOPIC.search(text))


# --------------------------------------------------------------------------- 汇总
@dataclass
class AnswerContext:
    """`answerblocks.clean` 画卡片用的、本轮已经算好的几份数据；没有的项是 None。"""

    vision: dict | None = None
    fit: dict | None = None
    journals: dict | None = None
    relations: dict | None = None
    facts: list[str] = field(default_factory=list)
    #: 这一轮的出版规范：检查清单按它认领判据（`answerchecks.bind`）
    standard: dict | None = None


def build(
    manifest: object,
    standard: dict | None,
    instruction: str | None,
    *,
    vision_on: bool = True,
    fit_on: bool = True,
    journals_on: bool = True,
    relations_on: bool = False,
) -> AnswerContext:
    """按开关算出本轮能用的几份数据，并给出写进 `<figure_facts>` 的事实句。色觉只在这句话沾边时才算（`vision_topic`）。"""
    ctx = AnswerContext()
    if vision_on and vision_topic(instruction):
        ctx.vision = vision(manifest)
        if ctx.vision:
            ctx.facts.append(vision_fact(ctx.vision))
    if fit_on:
        ctx.fit = fit(manifest, standard)
        if ctx.fit:
            ctx.facts.append(fit_fact(ctx.fit))
    if journals_on:
        ctx.journals = journal_table(journals_in(instruction))
        if ctx.journals:
            ctx.facts.append(journal_fact(ctx.journals))
    if relations_on:
        found = relations(manifest)
        if found and found["rows"]:  # 都对得上就没有这张卡：结论一句话就够
            ctx.relations = found
            ctx.facts.append(relations_fact(found))
    return ctx


# --------------------------------------------------------------------------- 图改过之后重算
#: 能只凭元素表 + 出版规范重算的主体（期刊对照只取决于用户那句话与规范库，图怎么改都不变）
LIVE_KINDS = ("vision", "fit", "relations")


def refresh(kind: str, manifest: object, standard: dict | None) -> dict | None:
    """回答之后图又改过：按**此刻**的元素表重算这种卡片的数据（ADR 0245「回答跟着图走」）。算不出来 = None，界面留着原来的数据。

    与回答那一刻同一个函数、同一套阈值；不看话题（`vision_topic` 管的是要不要交给模型，这里卡片已经在了）。"""
    if kind == "vision":
        return vision(manifest)
    if kind == "fit":
        return fit(manifest, standard)
    if kind == "relations":
        return relations(manifest)
    return None
