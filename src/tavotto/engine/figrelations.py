"""图的科研关系层（ADR 0219 第 1 期）：worker 建 manifest 时认出元素之间的关系，写成只读字段 `relations`。

元素表里只有逐个元素的事实；这里补上**元素之间**的：哪个图例项代表哪条曲线、哪组误差线属于哪个系列、哪几个子图里
是同一个条件。依据只有这几种——创建图例时实际传入的 artist（`figcapture` 捕获、`legendmodel.bind_verified_sources`
确证）、`ErrorbarContainer`、渲染后的 artist 属性、数据坐标的逐点重合；不读脚本、不读数据文件、不跑额外代码（ADR 0219 §一 / §六）。

输出（`build`）：

    {"version": 1, "status": "ok",
     "entities":  [{"gid", "kind"}],                        # 按 gid 排
     "relations": [{"type", "from", "to", "confidence", ...}],
     "findings":  [{"check", "confidence", "subject", "other"?, "axes", "props"?, "detail"}],
     "truncated": ["relations" | "findings" | "entities"]}  # 只在截断过时出现

* 两档把握（ADR 0219 §一）：`certain` 只有 matplotlib 自己给的对应——图例项 ↔ 创建图例时实际传入的那条已画系列
  （`verified_gids`，不是 0034 按样式指纹 / 标签 / 位置猜的 `source_gid`）、误差棒 ↔ 同一 `ErrorbarContainer` 的数据线；
  `inferred` 是靠几何或文字推断的——`fmt="none"` 误差棒逐点落在唯一一条线上、不同子图里同名系列、「图中写明了 SD / SEM」。
  **认不准就不认**：候选不唯一时不建关系；没确证来源的图例项不建关系。
* 图例 ↔ 系列不在这里出发现：不一致只有一份，即图例项元素上的 `legend_style_mismatch`（预检 `legend-style-mismatch`）；
  这里的关系只带它的核对结果（`check`），给事实块说「已核对的几项」用。
* 发现的 `check` 中，预检只折叠 `ISSUE_CHECKS` 里、`certain` 的（`preflight._check_figure_relations`）；其余
  （误差代表什么、inferred 的发现）只进改图助手的事实块（`figure_facts`）。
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

from legendmodel import legend_entries, legend_style_compared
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

#: 预检会折叠的发现（预检 id；严重度只从 profile 来；只折叠 `certain` 的）。图例 ↔ 系列不在这里：它的发现只有一份，
#: 即图例项元素上的 `legend_style_mismatch`（预检 `legend-style-mismatch`），这里只建关系、不另出发现
CHECK_ERRORBAR = "errorbar-color-mismatch"
CHECK_CONDITION = "condition-style-mismatch"
ISSUE_CHECKS = (CHECK_ERRORBAR, CHECK_CONDITION)
#: 只作事实、不出 issue 的发现
FACT_ERRORBAR_MEANING = "errorbar-meaning"
#: 图例关系上 `check` 的取值闭集（`legend_style_compared` 的结果）
LEGEND_CHECK_STATES = ("consistent", "mismatch", "unchecked")
#: 误差线 ↔ 系列的核对结果：同色或中性 / 撞了别的系列的色 / 与自己系列不同色但不撞别人（不判错）/ 没比成
ERRORBAR_CHECK_STATES = ("consistent", "mismatch_other_series", "differs", "unchecked")

CONDITION_PROPS = ("color", "marker")

MAX_ENTITIES = 300
MAX_RELATIONS = 200
MAX_FINDINGS = 40
#: 推断 `fmt="none"` 的误差棒属于哪条线时，逐点比对的点数上限（计数预算，不用时钟）
MAX_MATCH_POINTS = 20_000
#: 误差棒中心 ↔ 线上数据点的重合容差：占数据范围的比例
_MATCH_REL_TOL = 1e-3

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
        order = {c: i for i, c in enumerate((*ISSUE_CHECKS, FACT_ERRORBAR_MEANING))}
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
    """图例项 ↔ 系列：**只读 main 的确证结果**，不在这里另认一遍、也不另比样式（ADR 0219 §一 第 1 期验收）。

    来源证据只有一份：`legendmodel.bind_verified_sources` 按创建图例时实际传入的 artist 写的 `verified_gids[j]`。
    有它 → 一条 `certain` 关系，`check` 记 `legend_style_compared` 的结果（`consistent` / `mismatch` /
    `unchecked`=确证了但认不准、没比）；不一致的发现本身是图例项元素上的 `legend_style_mismatch`
    （预检 `legend-style-mismatch`、事实块 `legend_mismatch_facts`），这里不重复出发现。
    没确证的项（代理句柄、0034 按指纹 / 标签 / 位置猜的 `source_gid`、twinx 另一根轴的线）**不建关系**——
    0034 的并列挑选不暴露唯一性，依据不唯一时不认；只登记实体，供事实块说「其余未能确认来源」。
    """
    for el in state.elements:
        if el["role"] != "legend" or el["gid"] not in emitted:
            continue
        leg = el["artist"]
        if not leg.get_visible():
            continue
        model = legend_entries(leg)
        if model is None:
            continue
        for j in range(model.n):
            gid = model.gid_of(j)
            if gid not in emitted or j in model.hidden:
                continue
            out.entity(gid, "legend_entry")
            src_gid = model.verified_gids[j]
            if src_gid is None or src_gid not in emitted:
                continue
            try:
                diffs = legend_style_compared(model.texts[j])
            except Exception:  # noqa: BLE001 —— 比不了就是「没比」，不当一致
                diffs = None
            out.relations.append(
                {
                    "type": REL_LEGEND,
                    "from": gid,
                    "to": src_gid,
                    "confidence": "certain",
                    "basis": "captured",
                    "check": "unchecked"
                    if diffs is None
                    else ("mismatch" if diffs else "consistent"),
                }
            )


# ------------------------------ 误差线 ↔ 系列 ------------------------------
#: 「误差线代表什么」写明了没有（V-004）：(名字, 全称——单独出现就算, 缩写——同一段文字里还有误差语境才算)。
#: 缩写单独出现太容易撞别的意思（「SEM image」是扫描电镜、「SD card」、裸「CI」可以是作者名 / 化学式），认不准就不认
_MEANING = (
    (
        "SEM",
        re.compile(r"standard error|标准误", re.I),
        re.compile(r"\bS\.?E\.?M\.?(?![A-Za-z])", re.I),
    ),
    (
        "SD",
        re.compile(r"standard deviation|标准差", re.I),
        re.compile(r"\bS\.?D\.?(?![A-Za-z])|\bstd\b\.?|\bstdev\b", re.I),
    ),
    (
        "CI",
        # 置信区间的缩写只认带百分数的（「95% CI」）；裸「CI」一律不算
        re.compile(
            r"confidence interval|置信区间|\b\d{2}(?:\.\d+)?\s*%\s*C\.?I\.?(?![A-Za-z])", re.I
        ),
        None,
    ),
)
#: 误差语境：±、error（bar）、mean、n =、误差、均值 / 平均
_ERROR_CONTEXT = re.compile(r"±|\+\s*/\s*-|\berror\b|\bmean\b|\bn\s*=|误差|均值|平均", re.I)


def _meanings_in(text: str) -> set[str]:
    """一段文字里写明了哪几种误差含义（`_MEANING` 的口径）。"""
    found: set[str] = set()
    context = _ERROR_CONTEXT.search(text) is not None
    for name, full, abbrev in _MEANING:
        if full.search(text) or (abbrev is not None and context and abbrev.search(text)):
            found.add(name)
    return found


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
        found |= _meanings_in(text)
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
    # 误差棒中心 = 竖线段中点（对称 yerr 才推得回；不对称时中点不是数据点，对不上就不认）。要求每根误差棒的
    # 中心与候选线上的某个数据点 x、y 都重合——区间包含不算（线落在误差区间里不等于它就是这组误差的中心）
    mids = np.asarray([[x, (lo + hi) / 2.0] for x, lo, hi, _v in pts], dtype=float)
    if not np.isfinite(xy).all() or not np.isfinite(mids).all():
        return False
    tol = [
        _MATCH_REL_TOL * max(float(np.ptp(np.concatenate([xy[:, k], mids[:, k]]))), 1e-12)
        for k in (0, 1)
    ]
    order = np.argsort(xy[:, 0], kind="stable")
    sx, sy = xy[order, 0], xy[order, 1]
    for mx, my in mids:
        lo_i = int(np.searchsorted(sx, mx - tol[0], side="left"))
        hi_i = int(np.searchsorted(sx, mx + tol[0], side="right"))
        if not np.any(np.abs(sy[lo_i:hi_i] - my) <= tol[1]):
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
            # 同一个 ErrorbarContainer 里的数据线：matplotlib 自己给的对应
            own_gid, own_color, confidence = gid, _primary_color(line), "certain"
            rel = {
                "type": REL_ERRORBAR,
                "from": gid,
                "to": gid,
                "confidence": "certain",
                "basis": "container",
            }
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
            # `fmt="none"`：误差棒逐点落在同一坐标轴唯一一条线上——几何推断，不是 matplotlib 给的对应
            own_gid, confidence = cands[0], "inferred"
            own_color = colors.get(own_gid)
            rel = {
                "type": REL_ERRORBAR,
                "from": gid,
                "to": own_gid,
                "confidence": "inferred",
                "basis": "points",
            }
        # 核对结果明记在关系上：事实块的「已核对」只认 consistent；不同色但不撞别的系列（differs）不判错也不说已核对
        if bar is None or own_color is None:
            rel["check"] = "unchecked"
            out.relations.append(rel)
            continue
        if _neutral(bar) or _invisible(bar) or bar == own_color:
            rel["check"] = "consistent"
            out.relations.append(rel)
            continue
        others = sorted(
            (
                g
                for g, r, a in series
                if g not in (gid, own_gid) and _owner(g) == axes and colors.get(g) == bar
            ),
            key=_gid_key,
        )
        rel["check"] = "mismatch_other_series" if others else "differs"
        out.relations.append(rel)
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
    # V-004：误差线代表什么——只作事实（图中没写就如实说，不猜）。「写明了」靠读文字推断，所以是 inferred
    gids = sorted((g for g, _r, _a in groups), key=_gid_key)
    out.findings.append(
        {
            "check": FACT_ERRORBAR_MEANING,
            "confidence": "inferred",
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
    """同一条件跨子图：不同子图里**系列自己的 label 逐字相同**、且每个子图恰好一条。

    把握档是 `inferred`（ADR 0219 §一）：label 相同是文字上的对应，不是 matplotlib 给的对应——同名不代表同一条件来源
    （各子图的「Control」可能是不同实验的对照组，作者有意用不同颜色）。所以它的关系与发现只进改图助手的事实块，
    不进问题面板（预检只折叠 `certain`）；`condition-style-mismatch` 的折叠路径与文案留着，等有独立来源证据时再升档。
    """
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
                    "confidence": "inferred",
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
                        "confidence": "inferred",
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
    "DISABLE_ENV",
    "ISSUE_CHECKS",
    "build",
]
