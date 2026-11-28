"""图的科研关系层（ADR 0219 第 1 期）：worker 建 manifest 时认出元素之间的关系，写成只读字段 `relations`。

元素表里只有逐个元素的事实；这里补上**元素之间**的：哪个图例项代表哪条曲线、哪组误差线属于哪个系列、哪几个子图里
是同一个条件。依据只有三种——渲染后的 artist 属性、matplotlib 自带的对应（`get_legend_handles_labels()` 的位置、
`ErrorbarContainer`）、数据坐标的逐点重合；不读脚本、不读数据文件、不跑额外代码（ADR 0219 §一 / §六）。

输出（`build`）：

    {"version": 1, "status": "ok",
     "entities":  [{"gid", "kind"}],                        # 按 gid 排
     "relations": [{"type", "from", "to", "confidence", ...}],
     "findings":  [{"check", "confidence", "subject", "other"?, "axes", "props"?, "detail"}],
     "truncated": ["relations" | "findings" | "entities"]}  # 只在截断过时出现

* 两档把握：`certain`（matplotlib 自带对应 / 同一容器 / 示意与源逐项相等 / 系列自己的 label 逐字相同）与 `inferred`
  （只靠标签或几何推断）。**认不准就不认**：候选不唯一时不建关系。
* 发现的 `check` 中，预检只折叠 `ISSUE_CHECKS` 里、`certain` 的（`preflight._check_figure_relations`）；其余
  （线宽差异、误差代表什么、inferred 的发现）只进改图助手的事实块（`figure_facts`）。
* 确定性：同一份渲染逐字节相同（它进提示词与缓存键）——全部按 gid 排、浮点按 3 位小数取整、只有计数预算没有时钟。
  出错 → `{"version": 1, "status": "unknown"}`，下游少说、不报、不显示「已通过」。
* 逃生口 `TAVOTTO_NO_FIGURE_RELATIONS=1` 由调用方（`manifest._measure_manifest`）判：整个键不写。
"""

from __future__ import annotations

import re

import matplotlib.colors as mcolors
import numpy as np
from matplotlib.collections import Collection, PathCollection
from matplotlib.lines import Line2D
from matplotlib.markers import MarkerStyle
from matplotlib.patches import Patch

from legendmodel import _dash_key, legend_entries, legend_fresh_handle
from overrides import SeriesGroup

VERSION = 1
#: 逃生口（ADR 0219 §七）：设成 "1" 时 worker 不写 `relations`，事实块、预检、方案与今天逐字节相同
DISABLE_ENV = "TAVOTTO_NO_FIGURE_RELATIONS"
STATUSES = ("ok", "unknown")
CONFIDENCES = ("certain", "inferred")

#: 关系类型闭集（第 1 期三种）
REL_LEGEND = "legend_entry->series"
REL_ERRORBAR = "errorbar->series"
REL_SAME_CONDITION = "same_condition"

#: 进问题面板的发现（预检 id；严重度只从 profile 来）
CHECK_LEGEND = "legend-series-mismatch"
CHECK_ERRORBAR = "errorbar-color-mismatch"
CHECK_CONDITION = "condition-style-mismatch"
ISSUE_CHECKS = (CHECK_LEGEND, CHECK_ERRORBAR, CHECK_CONDITION)
#: 只作事实、不出 issue 的发现
FACT_LEGEND_LINEWIDTH = "legend-series-linewidth"
FACT_ERRORBAR_MEANING = "errorbar-meaning"

#: 图例比对的属性闭集，也是报告的先后（文案按第一个挑）
LEGEND_PROPS = ("color", "linestyle", "marker", "marker_face", "marker_edge", "face")
CONDITION_PROPS = ("color", "marker")

MAX_ENTITIES = 300
MAX_RELATIONS = 200
MAX_FINDINGS = 40
#: 推断 `fmt="none"` 的误差棒属于哪条线时，逐点比对的点数上限（计数预算，不用时钟）
MAX_MATCH_POINTS = 20_000

_SERIES_ROLES = ("line", "scatter", "fill", "patch", "bar_series", "errorbar", "collection")
_TEXT_ROLES = ("title", "axis_label", "text", "legend_text")


def _gid_key(gid: str) -> tuple:
    """gid 的自然序（`axes_2` 在 `axes_10` 前）：数字段按数比，其余按字。"""
    return tuple(
        (0, int(p), "") if p.isdigit() else (1, 0, p) for p in re.split(r"(\d+)", gid) if p
    )


def _owner(gid: str) -> str:
    return gid.split(".", 1)[0]


def _rgba(c, alpha=None) -> tuple | None:
    try:
        r, g, b, a = mcolors.to_rgba(c)
    except (ValueError, TypeError):
        return None
    if alpha is not None:
        a = a * float(alpha)
    return tuple(round(float(v), 3) for v in (r, g, b, a))


def _hex(rgba: tuple | None) -> str | None:
    if rgba is None:
        return None
    if rgba[3] <= 0:
        return "none"
    return mcolors.to_hex(rgba, keep_alpha=rgba[3] < 1)


def _neutral(rgba: tuple | None) -> bool:
    """灰 / 黑 / 白（R = G = B）：误差线、统一示意用中性色不算对不上。"""
    return rgba is not None and abs(rgba[0] - rgba[1]) <= 0.002 and abs(rgba[1] - rgba[2]) <= 0.002


def _invisible(rgba: tuple | None) -> bool:
    return rgba is None or rgba[3] <= 0


def _first_rgba(colors, alpha=None) -> tuple | None:
    """一组颜色里**唯一**的那一种（多于一种 = 色图 / 逐点着色，回 None）。"""
    try:
        arr = np.asarray(colors, dtype=float)
    except (ValueError, TypeError):
        return None
    if arr.ndim != 2 or arr.shape[0] == 0 or arr.shape[1] != 4:
        return None
    uniq = {tuple(round(float(v), 3) for v in row) for row in arr}
    if len(uniq) != 1:
        return None
    return _rgba(next(iter(uniq)), alpha)


def _marker_key(marker, fillstyle) -> tuple | None:
    """标记形状的比较键：命名标记取名字，自定义路径取变换后的顶点；没有标记回 None。"""
    if marker is None or (isinstance(marker, str) and marker in ("None", "none", "", " ")):
        return None
    try:
        ms = marker if isinstance(marker, MarkerStyle) else MarkerStyle(marker, fillstyle)
    except (ValueError, TypeError):
        return ("?",)
    spec = ms.get_marker()
    if spec is None or (isinstance(spec, str) and spec in ("None", "none", "", " ")):
        return None
    if isinstance(spec, (str, int)) and not isinstance(spec, bool):
        key: object = str(spec)
    else:
        path = ms.get_path().transformed(ms.get_transform())
        key = tuple(round(float(v), 3) for v in np.asarray(path.vertices).ravel())
    return (key, ms.get_fillstyle())


def _path_key(coll) -> tuple | None:
    try:
        paths = coll.get_paths()
    except Exception:  # noqa: BLE001
        return None
    if not len(paths):
        return None
    return tuple(round(float(v), 3) for v in np.asarray(paths[0].vertices).ravel())


def _line_drawn(ln: Line2D) -> bool:
    ls = ln.get_linestyle()
    return ls not in ("None", "none", "", " ") and float(ln.get_linewidth()) > 0


def _style(a) -> dict | None:
    """示意 / 系列此刻**画出来**的样子（只收能比的几项）。说不清的类型回 None。"""
    if isinstance(a, Line2D):
        alpha = a.get_alpha()
        drawn = _line_drawn(a)
        marker = _marker_key(a.get_marker(), a.get_fillstyle())
        return {
            "kind": "line",
            "color": _rgba(a.get_color(), alpha) if drawn else None,
            "linestyle": (str(a.get_linestyle()), _dash_key(a)) if drawn else None,
            "linewidth": round(float(a.get_linewidth()), 3) if drawn else None,
            "marker": marker,
            "marker_face": _rgba(a.get_markerfacecolor(), alpha) if marker else None,
            "marker_edge": _rgba(a.get_markeredgecolor(), alpha) if marker else None,
        }
    if isinstance(a, Patch):
        return {
            "kind": "patch",
            "face": _rgba(a.get_facecolor()) if a.get_fill() else None,
        }
    if isinstance(a, PathCollection):
        if a.get_array() is not None:
            return None
        face = _first_rgba(a.get_facecolor())
        edge = _first_rgba(a.get_edgecolor())
        if face is None and len(a.get_facecolor()) > 1:
            return None
        return {"kind": "scatter", "face": face, "marker_edge": edge, "marker": _path_key(a)}
    return None


def _primary_color(a) -> tuple | None:
    """系列的主色（线色 / 面色）；色图映射、逐个着色、看不见的回 None。"""
    if isinstance(a, SeriesGroup):
        if a.kind == "errorbar":
            line = a.artists.get("line")
            return _primary_color(line) if line is not None else None
        if a.kind == "bar_series":
            faces = {_rgba(r.get_facecolor()) for r in a.artists if r.get_visible()}
            return next(iter(faces)) if len(faces) == 1 else None
        return None
    if isinstance(a, Line2D):
        if _line_drawn(a):
            return _rgba(a.get_color(), a.get_alpha())
        if _marker_key(a.get_marker(), a.get_fillstyle()):
            face = _rgba(a.get_markerfacecolor(), a.get_alpha())
            return face if not _invisible(face) else _rgba(a.get_markeredgecolor(), a.get_alpha())
        return None
    if isinstance(a, Collection):
        if a.get_array() is not None:
            return None
        face = _first_rgba(a.get_facecolor())
        if face is not None and not _invisible(face):
            return face
        return _first_rgba(a.get_edgecolor())
    if isinstance(a, Patch):
        return _rgba(a.get_facecolor()) if a.get_fill() else None
    return None


def _series_marker(a) -> tuple | None:
    if isinstance(a, SeriesGroup) and a.kind == "errorbar":
        line = a.artists.get("line")
        return _series_marker(line) if line is not None else None
    if isinstance(a, Line2D):
        return _marker_key(a.get_marker(), a.get_fillstyle())
    if isinstance(a, PathCollection):
        return _path_key(a)
    return None


def _series_label(a) -> str | None:
    """系列自己的 label（artist 属性）；没有 / 以 `_` 开头（不进图例）回 None。"""
    src = a.container if isinstance(a, SeriesGroup) else a
    if src is None:
        return None
    try:
        label = src.get_label()
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(label, str) or not label.strip() or label.startswith("_"):
        return None
    return label


def _visible(a) -> bool:
    if isinstance(a, SeriesGroup):
        return any(m.get_visible() for m in a.members())
    try:
        return bool(a.get_visible())
    except Exception:  # noqa: BLE001
        return False


class _Out:
    def __init__(self) -> None:
        self.entities: dict[str, str] = {}
        self.relations: list[dict] = []
        self.findings: list[dict] = []

    def entity(self, gid: str, kind: str) -> None:
        self.entities.setdefault(gid, kind)

    def result(self) -> dict:
        truncated = []
        ents = sorted(self.entities.items(), key=lambda kv: _gid_key(kv[0]))
        if len(ents) > MAX_ENTITIES:
            truncated.append("entities")
        rels = sorted(
            self.relations,
            key=lambda r: (r["type"], _gid_key(r["from"]), _gid_key(r["to"])),
        )
        if len(rels) > MAX_RELATIONS:
            truncated.append("relations")
        order = {
            c: i
            for i, c in enumerate((*ISSUE_CHECKS, FACT_LEGEND_LINEWIDTH, FACT_ERRORBAR_MEANING))
        }
        finds = sorted(
            self.findings,
            key=lambda f: (
                CONFIDENCES.index(f["confidence"]),
                order.get(f["check"], 99),
                _gid_key(f["subject"]),
                _gid_key(f.get("other") or ""),
            ),
        )
        if len(finds) > MAX_FINDINGS:
            truncated.append("findings")
        out: dict = {
            "version": VERSION,
            "status": "ok",
            "entities": [{"gid": g, "kind": k} for g, k in ents[:MAX_ENTITIES]],
            "relations": rels[:MAX_RELATIONS],
            "findings": finds[:MAX_FINDINGS],
        }
        if truncated:
            out["truncated"] = truncated
        return out


def build(state, elements: list[dict]) -> dict:
    """→ `relations` 字段。任何异常都只把这一张图记成 `unknown`，不拖垮出图。"""
    try:
        return _build(state, elements)
    except Exception:  # noqa: BLE001 —— 关系是附加事实：认错了比不认更坏，认不了就说不知道
        return {"version": VERSION, "status": "unknown"}


def _build(state, elements: list[dict]) -> dict:
    emitted = {e["gid"] for e in elements if isinstance(e, dict) and "gid" in e}
    out = _Out()
    series: list[tuple[str, str, object]] = []  # (gid, role, artist)
    for el in state.elements:
        gid = el["gid"]
        if gid not in emitted or el["role"] not in _SERIES_ROLES:
            continue
        art = el["artist"]
        if not _visible(art):
            continue
        series.append((gid, el["role"], art))
        out.entity(gid, el["role"])
    _legend_relations(state, emitted, out)
    _errorbar_relations(state, emitted, series, out)
    _condition_relations(state, series, out)
    return out.result()


# ------------------------------ 图例 ↔ 系列 ------------------------------
def _legend_relations(state, emitted: set[str], out: _Out) -> None:
    for el in state.elements:
        if el["role"] != "legend" or el["gid"] not in emitted:
            continue
        leg = el["artist"]
        if not leg.get_visible():
            continue
        model = legend_entries(leg)
        if model is None:
            continue
        entries = []
        for j in range(model.n):
            gid = model.gid_of(j)
            if gid not in emitted or j in model.hidden:
                continue
            src, src_gid = model.sources[j], model.source_gids[j]
            if src is None or src_gid is None or src_gid not in emitted:
                continue
            entries.append((j, gid, src, src_gid))
        # 「整个图例统一用同一种灰色示意」：颜色类的差异不报（ADR 0219 §二）
        handle_colors = []
        for j in range(model.n):
            if j in model.hidden:
                continue
            st = _style(model.handle_of(j))
            if st is not None:
                handle_colors.append(st.get("color") or st.get("face") or st.get("marker_face"))
        uniform_gray = (
            len(handle_colors) >= 2
            and len(set(handle_colors)) == 1
            and _neutral(handle_colors[0])
            and not _invisible(handle_colors[0])
        )
        for j, gid, src, src_gid in entries:
            binding = model.effective_binding(j)
            basis = model.bind_basis[j] if j < len(model.bind_basis) else None
            # 只有脚本原样里示意与源逐项相等的才算 matplotlib 给出的对应；只靠标签（含位置恰好对上）分不开
            # 「legend() 之后改了示意」与「代理句柄」，认不准就只给助手（ADR 0219 §一）
            confidence = "certain" if basis == "fingerprint" else "inferred"
            out.entity(gid, "legend_entry")
            rel = {
                "type": REL_LEGEND,
                "from": gid,
                "to": src_gid,
                "confidence": confidence,
                "binding": binding or "custom",
            }
            out.relations.append(rel)
            # 跟随的项按构造一致；脚本自定义 handler 画的整格（色带等）没有「那一条」示意可比
            if binding == "follow_source" or model.is_frozen(j):
                continue
            src_art = src.container if isinstance(src, SeriesGroup) else src
            if isinstance(src_art, Collection) and src_art.get_array() is not None:
                continue
            try:
                fresh = legend_fresh_handle(leg, src_art)
            except Exception:  # noqa: BLE001 —— 派生不出示意：只有关系，不比
                fresh = None
            cur = model.handle_of(j)
            if fresh is None or type(fresh) is not type(cur):
                continue
            a, b = _style(cur), _style(fresh)
            if a is None or b is None:
                continue
            diff, values = _legend_diff(a, b, uniform_gray)
            detail = {
                "source": src_gid,
                "binding_default": model.default_binding[j],
                "label": str(model.texts[j].get_text())[:60],
            }
            if diff:
                out.findings.append(
                    {
                        "check": CHECK_LEGEND,
                        "confidence": confidence,
                        "subject": gid,
                        "other": src_gid,
                        "axes": _owner(gid),
                        "props": diff,
                        "detail": {**detail, "values": values},
                    }
                )
            lw_a, lw_b = a.get("linewidth"), b.get("linewidth")
            if lw_a is not None and lw_b is not None and abs(lw_a - lw_b) > 1e-3:
                out.findings.append(
                    {
                        "check": FACT_LEGEND_LINEWIDTH,
                        "confidence": confidence,
                        "subject": gid,
                        "other": src_gid,
                        "axes": _owner(gid),
                        "detail": {**detail, "values": {"linewidth": [lw_a, lw_b]}},
                    }
                )


def _legend_diff(a: dict, b: dict, uniform_gray: bool) -> tuple[list[str], dict]:
    """示意 `a` 与源派生的示意 `b` 哪几项画得不一样（只比两边都画得出来的）。"""
    diff: list[str] = []
    values: dict = {}

    def note(prop: str, va, vb, show) -> None:
        diff.append(prop)
        values[prop] = [show(va), show(vb)]

    color_props = ("color", "marker_face", "marker_edge", "face")
    for prop in LEGEND_PROPS:
        if uniform_gray and prop in color_props:
            continue
        va, vb = a.get(prop), b.get(prop)
        if prop == "color":
            if va is not None and vb is not None and va != vb:
                note(prop, va, vb, _hex)
        elif prop == "linestyle":
            if a["kind"] == "line" and (va is None) != (vb is None):
                note(prop, va, vb, lambda v: "none" if v is None else v[0])
            elif va is not None and vb is not None and va != vb:
                note(
                    prop,
                    va,
                    vb,
                    lambda v: v[0] if v[1] is None else f"{v[0]} {list(v[1][1] or ())}",
                )
        elif prop == "marker":
            if va != vb and (a["kind"] == "line" or (va is not None and vb is not None)):
                note(prop, va, vb, _marker_text)
        elif prop in ("marker_face", "marker_edge"):
            # 形状不同已经报了 `marker`；标记的颜色只在两边是同一种标记时比
            if a.get("marker") is None or a.get("marker") != b.get("marker"):
                continue
            if va is not None and vb is not None and va != vb:
                note(prop, va, vb, _hex)
        elif prop == "face":
            if va is not None and vb is not None and va != vb:
                note(prop, va, vb, _hex)
    return diff, values


# ------------------------------ 误差线 ↔ 系列 ------------------------------
_MEANING = (
    ("SEM", re.compile(r"\bS\.?E\.?M\.?\b|standard error|标准误", re.I)),
    ("SD", re.compile(r"\bS\.?D\.?\b|\bstd\.?\b|\bstdev\b|standard deviation|标准差", re.I)),
    ("CI", re.compile(r"\b\d{2}\s*%\s*C\.?I\.?\b|\bC\.?I\.?\b|confidence interval|置信区间", re.I)),
)


def _stated_meanings(state, emitted: set[str]) -> list[str]:
    found: set[str] = set()
    for el in state.elements:
        if el["role"] not in _TEXT_ROLES or el["gid"] not in emitted:
            continue
        try:
            text = el["artist"].get_text()
        except Exception:  # noqa: BLE001
            continue
        if not isinstance(text, str):
            continue
        for name, pat in _MEANING:
            if pat.search(text):
                found.add(name)
    return sorted(found)


def _bar_color(grp: SeriesGroup) -> tuple | None:
    colors: set = set()
    for coll in grp.artists.get("bars") or []:
        if not coll.get_visible():
            continue
        c = _first_rgba(coll.get_color(), coll.get_alpha())
        if c is None:
            return None
        colors.add(c)
    return next(iter(colors)) if len(colors) == 1 else None


def _errorbar_points(
    grp: SeriesGroup, budget: list[int]
) -> list[tuple[float, float, float, bool]] | None:
    """误差线段 → (x, y 低端, y 高端, 是竖线)。只收竖线（yerr）；没有竖线回 None。"""
    pts = []
    for coll in grp.artists.get("bars") or []:
        for seg in coll.get_segments():
            seg = np.asarray(seg, dtype=float)
            if seg.shape != (2, 2):
                return None
            budget[0] -= 1
            if budget[0] < 0:
                return None
            (x0, y0), (x1, y1) = seg
            if x0 == x1 and y0 != y1:
                pts.append((float(x0), min(y0, y1), max(y0, y1), True))
    return pts or None


def _matches_line(pts, ln: Line2D, budget: list[int]) -> bool:
    try:
        xy = np.asarray(ln.get_xydata(), dtype=float)
    except Exception:  # noqa: BLE001
        return False
    if xy.ndim != 2 or len(xy) != len(pts):
        return False
    budget[0] -= len(xy)
    if budget[0] < 0:
        return False
    by_x: dict[float, list[float]] = {}
    for x, y in xy:
        by_x.setdefault(float(x), []).append(float(y))
    for x, lo, hi, _v in pts:
        ys = by_x.get(x)
        if not ys or not any(lo - 1e-12 <= y <= hi + 1e-12 for y in ys):
            return False
    return True


def _errorbar_relations(state, emitted: set[str], series, out: _Out) -> None:
    groups = [(g, r, a) for g, r, a in series if r == "errorbar" and isinstance(a, SeriesGroup)]
    if not groups:
        return
    budget = [MAX_MATCH_POINTS]
    colors = {g: _primary_color(a) for g, r, a in series}
    for gid, _role, grp in groups:
        axes = _owner(gid)
        line = grp.artists.get("line")
        bar = _bar_color(grp)
        if line is not None and _visible(line):
            own_gid, own_color, confidence = gid, _primary_color(line), "certain"
            out.relations.append(
                {
                    "type": REL_ERRORBAR,
                    "from": gid,
                    "to": gid,
                    "confidence": "certain",
                    "basis": "container",
                }
            )
        else:
            pts = _errorbar_points(grp, budget)
            cands = []
            if pts is not None:
                for g, r, a in series:
                    if g == gid or _owner(g) != axes or r != "line" or not isinstance(a, Line2D):
                        continue
                    if _matches_line(pts, a, budget):
                        cands.append(g)
            if len(cands) != 1:  # 认不准就不认
                continue
            own_gid, confidence = cands[0], "inferred"
            own_color = colors.get(own_gid)
            out.relations.append(
                {
                    "type": REL_ERRORBAR,
                    "from": gid,
                    "to": own_gid,
                    "confidence": "inferred",
                    "basis": "points",
                }
            )
        if bar is None or own_color is None or _neutral(bar) or _invisible(bar) or bar == own_color:
            continue
        others = sorted(
            (
                g
                for g, r, a in series
                if g not in (gid, own_gid) and _owner(g) == axes and colors.get(g) == bar
            ),
            key=_gid_key,
        )
        if not others:
            continue
        out.findings.append(
            {
                "check": CHECK_ERRORBAR,
                "confidence": confidence,
                "subject": gid,
                "other": others[0],
                "axes": axes,
                "detail": {
                    "series": own_gid,
                    "values": {
                        "errorbar": _hex(bar),
                        "series": _hex(own_color),
                        "other": _hex(bar),
                    },
                },
            }
        )
    # V-004：误差线代表什么——只作事实（图中没写就如实说，不猜）
    gids = sorted((g for g, _r, _a in groups), key=_gid_key)
    out.findings.append(
        {
            "check": FACT_ERRORBAR_MEANING,
            "confidence": "certain",
            "subject": gids[0],
            "axes": _owner(gids[0]),
            "detail": {"count": len(gids), "stated": _stated_meanings(state, emitted)},
        }
    )


# ------------------------------ 同一条件跨子图 ------------------------------
def _panel_key(state, gid: str, art) -> str:
    """系列所在的子图：孪生轴（twinx / twiny）与宿主算同一个子图，取兄弟里最小的 gid。"""
    owner = _owner(gid)
    src = art.container if isinstance(art, SeriesGroup) else art
    ax = getattr(src, "axes", None)
    if ax is None and isinstance(art, SeriesGroup):
        members = art.members()
        ax = getattr(members[0], "axes", None) if members else None
    if ax is None:
        return owner
    try:
        sibs = ax._twinned_axes.get_siblings(ax)  # noqa: SLF001
    except Exception:  # noqa: BLE001
        return owner
    gids = [
        e["gid"] for e in state.elements if e["role"] in ("axes", "axes3d") and e["artist"] in sibs
    ]
    return min(gids, key=_gid_key) if gids else owner


def _condition_relations(state, series, out: _Out) -> None:
    by_label: dict[str, dict[str, list[tuple[str, object]]]] = {}
    for gid, _role, art in series:
        label = _series_label(art)
        if label is None:
            continue
        panel = _panel_key(state, gid, art)
        by_label.setdefault(label, {}).setdefault(panel, []).append((gid, art))
    for label in sorted(by_label):
        panels = by_label[label]
        if len(panels) < 2 or any(len(v) != 1 for v in panels.values()):
            continue
        ordered = sorted(panels.items(), key=lambda kv: _gid_key(kv[0]))
        first_gid, first = ordered[0][1][0]
        c0, m0 = _primary_color(first), _series_marker(first)
        for _panel, members in ordered[1:]:
            gid, art = members[0]
            out.relations.append(
                {
                    "type": REL_SAME_CONDITION,
                    "from": gid,
                    "to": first_gid,
                    "confidence": "certain",
                    "label": label[:60],
                }
            )
            c1, m1 = _primary_color(art), _series_marker(art)
            diff, values = [], {}
            if c0 is not None and c1 is not None and c0 != c1:
                diff.append("color")
                values["color"] = [_hex(c1), _hex(c0)]
            # 标记：两边是同一类图元（都是折线 / 都是散点）才比；折线上「有标记 vs 没标记」也算不同
            base0, base1 = _style_base(first), _style_base(art)
            same_kind = type(base0) is type(base1) and isinstance(base0, (Line2D, PathCollection))
            if same_kind and m0 != m1 and (isinstance(base0, Line2D) or None not in (m0, m1)):
                diff.append("marker")
                values["marker"] = [_marker_text(m1), _marker_text(m0)]
            if diff:
                out.findings.append(
                    {
                        "check": CHECK_CONDITION,
                        "confidence": "certain",
                        "subject": gid,
                        "other": first_gid,
                        "axes": _owner(gid),
                        "props": diff,
                        "detail": {"label": label[:60], "values": values},
                    }
                )


def _marker_text(key: tuple | None) -> str:
    if key is None:
        return "none"
    head = key[0]
    return head[:24] if isinstance(head, str) else "custom"


def _style_base(art):
    if isinstance(art, SeriesGroup) and art.kind == "errorbar":
        return art.artists.get("line")
    return art


__all__ = [
    "CHECK_CONDITION",
    "CHECK_ERRORBAR",
    "CHECK_LEGEND",
    "DISABLE_ENV",
    "ISSUE_CHECKS",
    "build",
]
