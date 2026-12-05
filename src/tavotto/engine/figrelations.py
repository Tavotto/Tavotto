"""图的科研关系层（ADR 0219 第 1–3 期）：worker 建 manifest 时认出元素之间的关系，写成只读字段 `relations`。

元素表里只有逐个元素的事实；这里补上**元素之间**的：哪个图例项代表哪条曲线、哪组误差线属于哪个系列、哪几个子图里
是同一个条件；第 2 期加上色条 ↔ 映射数据、双轴 ↔ 系列（确定档）与轴标签单位、子图编号（推断档，只给助手）；第 3 期加上标注箭头 ↔ 目标（越界是确定档，指向空白是推断档）与显著性标记 ↔ 组（推断档，只给助手）。依据只有这几种——创建图例时实际传入的 artist（`figcapture` 捕获、`legendmodel.bind_verified_sources`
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

#: 关系类型闭集（第 1 期三种、第 2 期三种）
REL_LEGEND = "legend_entry->series"
REL_ERRORBAR = "errorbar->series"
REL_SAME_CONDITION = "same_condition"
REL_COLORBAR = "colorbar->mappable"
REL_SERIES_AXIS = "series->axis"
REL_PANEL_LABEL = "panel_label->panel"
REL_ANNOTATION = "annotation->target"
REL_SIGNIFICANCE = "significance->groups"

#: 预检会折叠的发现（预检 id；严重度只从 profile 来；只折叠 `certain` 的）。图例 ↔ 系列不在这里：它的发现只有一份，
#: 即图例项元素上的 `legend_style_mismatch`（预检 `legend-style-mismatch`），这里只建关系、不另出发现
CHECK_ERRORBAR = "errorbar-color-mismatch"
CHECK_CONDITION = "condition-style-mismatch"
CHECK_COLORBAR_CLIPPED = "colorbar-range-clipped"
CHECK_TWIN_AXIS_COLOR = "twin-axis-color-mismatch"
CHECK_ANNOTATION_OUTSIDE = "annotation-target-outside"
ISSUE_CHECKS = (
    CHECK_ERRORBAR,
    CHECK_CONDITION,
    CHECK_COLORBAR_CLIPPED,
    CHECK_TWIN_AXIS_COLOR,
    CHECK_ANNOTATION_OUTSIDE,
)
#: 只作事实、不出 issue 的发现
FACT_ERRORBAR_MEANING = "errorbar-meaning"
FACT_COLORBAR_RANGE_DIFFERS = "colorbar-range-differs"
FACT_UNIT_MISSING = "axis-unit-missing"
FACT_PANEL_LABELS = "panel-label-inconsistent"
FACT_ANNOTATION_BLANK = "annotation-target-blank"
FACT_SIGNIFICANCE = "significance-marker-misplaced"
FACT_CHECKS = (
    FACT_ERRORBAR_MEANING,
    FACT_COLORBAR_RANGE_DIFFERS,
    FACT_PANEL_LABELS,
    FACT_UNIT_MISSING,
    FACT_ANNOTATION_BLANK,
    FACT_SIGNIFICANCE,
)
#: 图例关系上 `check` 的取值闭集（`legend_style_compared` 的结果）
LEGEND_CHECK_STATES = ("consistent", "mismatch", "unchecked")
#: 误差线 ↔ 系列的核对结果：同色或中性 / 撞了别的系列的色 / 与自己系列不同色但不撞别人（不判错）/ 没比成
ERRORBAR_CHECK_STATES = ("consistent", "mismatch_other_series", "differs", "unchecked")

CONDITION_PROPS = ("color", "marker")
#: 色条截掉数据的那一侧（`props`）；对边的 `extend` 箭头盖住了就不算
COLORBAR_SIDES = ("min", "max")
#: 孪生轴着色的部位（`props`）
TWIN_AXIS_PARTS = ("label", "ticks")
#: 子图编号不一致的方面（`props`，只给助手）
PANEL_LABEL_PROPS = ("gap", "duplicate", "order", "case", "brackets", "size", "weight")
#: 标注箭头指向坐标范围外（`props`，第 3 期）：hidden = matplotlib 按 `annotation_clip` 整条不画；
#: outside = 画了（`annotation_clip=False`），箭头伸出坐标区
ANNOTATION_OUTSIDE_PROPS = ("hidden", "outside")
#: 显著性标记的问题（`props`，只给助手）：横线一端没落在任何一根柱上 / 星号在横线下方
SIGNIFICANCE_PROPS = ("off_group", "below_line")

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
        order = {c: i for i, c in enumerate((*ISSUE_CHECKS, *FACT_CHECKS))}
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
    gid_of = {id(el["artist"]): el["gid"] for el in state.elements if el["gid"] in emitted}
    _colorbar_relations(state, emitted, gid_of, out)
    _twin_relations(state, emitted, series, out)
    _unit_facts(state, emitted, out)
    _panel_label_facts(state, emitted, out)
    renderer = _renderer(state)
    _annotation_relations(state, emitted, gid_of, renderer, out)
    _significance_facts(state, emitted, gid_of, out)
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


# ------------------------------ 色条 ↔ 映射数据（第 2 期） ------------------------------
#: 截掉的数据占比到这个数才说（千分之一）：大图里零星几个坏点不值得一条建议
_CLIP_MIN_FRACTION = 1e-3
#: 超出色标范围的容差：占色标跨度的比例（浮点 / 自动缩放的边界值不算截）
_CLIP_REL_TOL = 1e-3
#: 单张色图参与比对的数据点上限（计数预算）
MAX_CLIP_VALUES = 4_000_000


def _sig(v: float) -> str:
    """色标范围的显示写法：4 位有效数字（确定性：同一个数同一串字）。"""
    return f"{float(v):.4g}"


def _clip_sides(cb, m) -> tuple[list[str], list[str], dict] | None:
    """色条 `cb` 截掉了 `m` 的哪几侧数据 → (`sides`, 数值)。没比成（规范化不认识、没有数据、等高线、RGB 图）回 None。

    只认能直接读出上下界的规范化（`Normalize` 及其子类里有 `vmin`/`vmax` 的）；`BoundaryNorm` / `NoNorm`（离散、
    越界另有规矩）与等高线（`ContourSet` 的数组是等级，不是数据）不比。对数色标只比正值（非正值本来画成「坏值」色）。
    **用户是不是有意设的范围看不出来**（ADR 0219 §二），所以按侧判：那一侧有 `extend` 箭头就不算截。"""
    from matplotlib.colors import BoundaryNorm, LogNorm, NoNorm
    from matplotlib.contour import ContourSet

    if isinstance(m, ContourSet):
        return None
    norm = getattr(m, "norm", None)
    if norm is None or isinstance(norm, (BoundaryNorm, NoNorm)):
        return None
    try:
        arr = m.get_array()
    except Exception:  # noqa: BLE001
        return None
    if arr is None:
        return None
    # 先看形状与大小再转浮点：大图（如 10000×10000）不许为了一条建议多拷两份 float64，
    # 这里跑在每次出 manifest 时（含之后的每次修改）
    shape = np.shape(arr)
    if len(shape) not in (1, 2) or int(np.prod(shape)) > MAX_CLIP_VALUES:
        return None
    try:
        data = np.ma.masked_invalid(np.ma.asarray(arr, dtype=float))
    except (TypeError, ValueError):
        return None
    vals = np.asarray(data.compressed(), dtype=float)
    vmin, vmax = getattr(norm, "vmin", None), getattr(norm, "vmax", None)
    if vmin is None or vmax is None:
        return None
    vmin, vmax = float(vmin), float(vmax)
    if not (np.isfinite(vmin) and np.isfinite(vmax)) or vmin >= vmax:
        return None
    if isinstance(norm, LogNorm):
        if vmin <= 0:
            return None
        vals = np.log10(vals[vals > 0])
        lo_b, hi_b = np.log10(vmin), np.log10(vmax)
    else:
        lo_b, hi_b = vmin, vmax
    if vals.size == 0:
        return None
    tol = _CLIP_REL_TOL * (hi_b - lo_b)
    n = float(vals.size)
    below = float(np.count_nonzero(vals < lo_b - tol)) / n
    above = float(np.count_nonzero(vals > hi_b + tol)) / n
    extend = getattr(cb, "extend", "neither") or "neither"
    sides, covered = [], []
    for side, frac, arrows in (("min", below, ("min", "both")), ("max", above, ("max", "both"))):
        if frac < _CLIP_MIN_FRACTION:
            continue
        (covered if extend in arrows else sides).append(side)
    raw = np.asarray(data.compressed(), dtype=float)
    if isinstance(norm, LogNorm):
        raw = raw[raw > 0]
    values = {
        "vmin": _sig(vmin),
        "vmax": _sig(vmax),
        "data_min": _sig(raw.min()),
        "data_max": _sig(raw.max()),
        "below": round(below, 3),
        "above": round(above, 3),
        "extend": str(extend),
    }
    return sides, covered, values


def _colorbar_label(cb) -> str | None:
    try:
        long_axis = cb.ax.yaxis if cb.orientation == "vertical" else cb.ax.xaxis
        text = long_axis.label.get_text()
    except Exception:  # noqa: BLE001
        return None
    text = text.strip() if isinstance(text, str) else ""
    return text or None


def _colorbar_relations(state, emitted: set[str], gid_of: dict, out: _Out) -> None:
    """色条 ↔ 它映射的数据：`Colorbar.mappable` 是 matplotlib 自己给的对应（`certain`）。

    * 截掉数据（`colorbar-range-clipped`，`certain`）：数据有千分之一以上落在色标范围外、那一侧又没有 `extend` 箭头——
      超出的部分和端点画成同一种颜色，读者看不出来。
    * 同名色条范围不一（`colorbar-range-differs`，`inferred`）：色条标签逐字相同、各自规范化的上下界不同——标签相同是文字上的
      对应（同一个量？），只给助手。"""
    by_label: dict[str, list[tuple[str, tuple[str, str]]]] = {}
    for el in state.elements:
        if el["role"] != "colorbar" or el["gid"] not in emitted:
            continue
        gid = el["gid"]
        cb = getattr(el["artist"], "cb", None)
        if cb is None:
            continue
        try:
            if not cb.ax.get_visible():
                continue
        except Exception:  # noqa: BLE001
            continue
        out.entity(gid, "colorbar")
        m = cb.mappable
        to = gid_of.get(id(m))
        try:
            clip = _clip_sides(cb, m)
        except Exception:  # noqa: BLE001 —— 比不了就是没比，不当一致
            clip = None
        if to is not None:
            role = next((e["role"] for e in state.elements if e["gid"] == to), "mappable")
            out.entity(to, role)
            out.relations.append(
                {
                    "type": REL_COLORBAR,
                    "from": gid,
                    "to": to,
                    "confidence": "certain",
                    "basis": "colorbar",
                    # consistent = 色标范围盖住了全部数据；extended = 有数据在外、但那一侧画了延伸箭头
                    "check": "unchecked"
                    if clip is None
                    else ("clipped" if clip[0] else ("extended" if clip[1] else "consistent")),
                }
            )
        if clip is not None and clip[0]:
            finding = {
                "check": CHECK_COLORBAR_CLIPPED,
                "confidence": "certain",
                "subject": gid,
                "axes": _owner(to) if to else _owner(gid),
                "props": list(clip[0]),
                "detail": {"values": clip[2]},
            }
            if to:
                finding["other"] = to
            out.findings.append(finding)
        label = _colorbar_label(cb)
        norm = getattr(m, "norm", None)
        if label is not None and norm is not None and clip is not None:
            by_label.setdefault(label, []).append((gid, (clip[2]["vmin"], clip[2]["vmax"])))
    for label in sorted(by_label):
        members = sorted(by_label[label], key=lambda kv: _gid_key(kv[0]))
        if len(members) < 2 or len({rng for _g, rng in members}) < 2:
            continue
        first_gid, first_rng = members[0]
        for gid, rng in members[1:]:
            if rng == first_rng:
                continue
            out.findings.append(
                {
                    "check": FACT_COLORBAR_RANGE_DIFFERS,
                    "confidence": "inferred",
                    "subject": gid,
                    "other": first_gid,
                    "axes": _owner(gid),
                    "detail": {
                        "label": label[:60],
                        "values": {"range": [list(rng), list(first_rng)]},
                    },
                }
            )


# ------------------------------ 双坐标轴 ↔ 系列（第 2 期） ------------------------------
def _own_axis(ax, sibs) -> str | None:
    """孪生簇里这根轴**自己的**那一维：与兄弟共享 x（twinx）→ "y"，共享 y（twiny）→ "x"；两维都共享 / 都不共享回 None。"""
    shared = set()
    for other in sibs:
        if other is ax:
            continue
        try:
            if ax.get_shared_x_axes().joined(ax, other):
                shared.add("x")
            if ax.get_shared_y_axes().joined(ax, other):
                shared.add("y")
        except Exception:  # noqa: BLE001
            return None
    if shared == {"x"}:
        return "y"
    if shared == {"y"}:
        return "x"
    return None


def _uniform_color(texts) -> tuple | None:
    colors = {_rgba(t.get_color()) for t in texts if t.get_visible() and t.get_text()}
    return next(iter(colors)) if len(colors) == 1 else None


def _twin_relations(state, emitted: set[str], series, out: _Out) -> None:
    """双坐标轴（twinx / twiny）↔ 系列：系列画在哪根轴上是 `artist.axes`（`certain`）。

    只在有孪生的子图里建关系（单轴图人人都知道）。检查（`twin-axis-color-mismatch`，`certain`）：一根轴的标签或刻度字
    **着了色**，这颜色不是它自己任何一个系列的颜色、却正是孪生兄弟上某个系列的颜色——读者会把那条线读到这根轴上。
    没着色（中性灰 / 黑）不比；双轴本身不报（G-041 明确不做成规则）。"""
    axes = {
        el["gid"]: el["artist"]
        for el in state.elements
        if el["role"] == "axes" and el["gid"] in emitted
    }
    by_ax: dict[int, str] = {id(a): g for g, a in axes.items()}
    seen: set[tuple[str, ...]] = set()
    colors = {g: _primary_color(a) for g, _r, a in series}
    for gid in sorted(axes, key=_gid_key):
        ax = axes[gid]
        try:
            sibs = list(ax._twinned_axes.get_siblings(ax))  # noqa: SLF001
        except Exception:  # noqa: BLE001
            continue
        if len(sibs) < 2 or any(id(s) not in by_ax for s in sibs):
            continue
        cluster = tuple(sorted((by_ax[id(s)] for s in sibs), key=_gid_key))
        if cluster in seen:
            continue
        seen.add(cluster)
        on: dict[str, list[str]] = {g: [] for g in cluster}
        for g, _r, _a in series:
            if _owner(g) in on:
                on[_owner(g)].append(g)
        if sum(1 for v in on.values() if v) < 2:
            continue
        for ag in cluster:
            a = axes[ag]
            dim = _own_axis(a, sibs)
            side = None
            if dim is not None:
                try:
                    side = getattr(a, f"{dim}axis").get_label_position()
                except Exception:  # noqa: BLE001
                    side = None
            out.entity(ag, "axes")
            for sg in on[ag]:
                rel = {
                    "type": REL_SERIES_AXIS,
                    "from": sg,
                    "to": ag,
                    "confidence": "certain",
                    "basis": "artist",
                }
                if side:
                    rel["side"] = side
                out.relations.append(rel)
            if dim is None or not on[ag]:
                continue
            axis = getattr(a, f"{dim}axis")
            own = {colors.get(g) for g in on[ag]}
            # 这根轴上的系列要恰好一种颜色、且都读得出颜色：轴着色才有「该着哪种」可比
            if len(own) != 1 or None in own:
                continue
            others = sorted(
                (g for og in cluster if og != ag for g in on[og] if colors.get(g) is not None),
                key=_gid_key,
            )
            parts: list[str] = []
            painted = None
            label_gid = f"{ag}.{dim}label"
            tick_gids = sorted(
                (g for g in emitted if g.startswith(f"{ag}.{dim}ticklabels_")), key=_gid_key
            )
            for part, color, subj in (
                ("label", _uniform_color([axis.label]), label_gid),
                (
                    "ticks",
                    _uniform_color(axis.get_ticklabels()),
                    tick_gids[0] if tick_gids else None,
                ),
            ):
                if color is None or _neutral(color) or _invisible(color) or color in own:
                    continue
                hit = next((g for g in others if colors[g] == color), None)
                if hit is None:
                    continue
                if subj is None or subj not in emitted:
                    continue
                parts.append(part)
                painted = painted or (color, hit, subj)
            if not parts or painted is None:
                continue
            color, hit, subj = painted
            own_c = next(iter(own))
            out.findings.append(
                {
                    "check": CHECK_TWIN_AXIS_COLOR,
                    "confidence": "certain",
                    "subject": subj,
                    "other": hit,
                    "axes": ag,
                    "props": parts,
                    "detail": {
                        "side": side,
                        "values": {
                            "axis": _hex(color),
                            "series": _hex(own_c),
                            "other": _hex(color),
                        },
                    },
                }
            )


# ------------------------------ 轴标签单位（第 2 期，只给助手） ------------------------------
#: 写了单位的样子：末尾括号 / 方括号、「/ 单位」「in 单位」、a.u.
_UNIT_RE = re.compile(
    r"[(（\[【][^()（）\[\]【】]+[)）\]】]\s*$|\s/\s*\S+\s*$|\bin\s+\S+\s*$|\ba\.?\s?u\.?|\$[^$]*\\(?:mathrm|rm|text)\{",
    re.I,
)
#: 本来就不用写单位的量：计数、次数、比例、编号、类别、概率、pH……（只提示不断言，宁可少说）
_UNITLESS_RE = re.compile(
    r"\b(?:counts?|numbers?|no\.|frequency|fraction|ratio|percent(?:age)?|index|rank|score|"
    r"probability|conversion|yield|efficiency|selectivity|coverage|absorbance|transmittance|"
    r"reflectance|normali[sz]ed|relative|fold|correlation|p\s*-?\s*value|ph|samples?|groups?|"
    r"conditions?|treatments?|replicates?|days?|weeks?|months?|years?)\b|%|"
    r"次数|数量|个数|计数|比例|比值|占比|频率|频数|概率|转化率|产率|收率|效率|选择性|覆盖度|吸光度|透过率|"
    r"反射率|归一化|相对|倍|编号|序号|组|样品|样本|处理|天|周|月|年",
    re.I,
)
#: 一张图最多报几根没写单位的轴（多了也只是同一句话）
_MAX_UNIT_FACTS = 6


def _categorical(axis) -> bool:
    """类别轴（字符串刻度）：`StrCategoryConverter`。读不出来当类别轴（宁可少说）。"""
    from matplotlib.category import StrCategoryConverter

    try:
        getter = getattr(axis, "get_converter", None)  # Matplotlib ≥ 3.10
        conv = getter() if getter is not None else getattr(axis, "converter", None)
    except Exception:  # noqa: BLE001
        return True
    return isinstance(conv, StrCategoryConverter)


def _unit_facts(state, emitted: set[str], out: _Out) -> None:
    """轴标签写没写单位（ADR 0219 §二：只提示不断言，`inferred`、只给助手）。

    只看画着字、对着数值轴（不是类别轴、不是色条轴、不是日期轴）的二维轴标签；标签读着像计数 / 比例 / 编号这类本来
    无量纲的量不说；**不凭取值落在 [0, 1] 猜归一化**。量级对不对单位这里不判——数据范围已在版面事实里，助手自己对照。"""
    import matplotlib.dates as mdates

    colorbar_axes = set(getattr(state, "colorbar_axes", ()) or ())
    axes_by_gid = {e["gid"]: e["artist"] for e in state.elements if e["role"] == "axes"}
    hits = 0
    for el in state.elements:
        if hits >= _MAX_UNIT_FACTS:
            break
        if el["role"] != "axis_label" or el["gid"] not in emitted:
            continue
        t = el["artist"]
        try:
            text = t.get_text()
        except Exception:  # noqa: BLE001
            continue
        if not isinstance(text, str) or not text.strip() or not t.get_visible():
            continue
        dim = el["gid"].rsplit(".", 1)[-1][:1]
        if dim not in ("x", "y"):
            continue
        ax_gid = _owner(el["gid"])
        ax = axes_by_gid.get(ax_gid)
        if ax is None or ax in colorbar_axes or getattr(ax, "name", "") != "rectilinear":
            continue
        axis = getattr(ax, f"{dim}axis", None)
        if axis is None or _categorical(axis):
            continue
        try:
            fmt = axis.get_major_formatter()
            if isinstance(
                fmt, (mdates.DateFormatter, mdates.AutoDateFormatter, mdates.ConciseDateFormatter)
            ):
                continue
        except Exception:  # noqa: BLE001
            continue
        if _UNIT_RE.search(text) or _UNITLESS_RE.search(text):
            continue
        hits += 1
        out.findings.append(
            {
                "check": FACT_UNIT_MISSING,
                "confidence": "inferred",
                "subject": el["gid"],
                "axes": ax_gid,
                "detail": {"label": text.strip()[:60]},
            }
        )


# ------------------------------ 子图编号 ↔ 子图（第 2 期，只给助手） ------------------------------
#: 子图编号的写法：一个字母，可带括号 / 句点 / 右括号；中括号、全角括号也认
_PANEL_RE = re.compile(r"^\s*([(（\[]?)([A-Za-z])([)）\]]?)(\.?)\s*$")


def _panel_label_facts(state, emitted: set[str], out: _Out) -> None:
    """子图编号（a、b、c……）：跳号 / 重号 / 顺序与阅读顺序不符 / 写法不统一（大小写、括号、字号、字重）。

    认编号靠文字与位置（`inferred`，只给助手）：一个字母的文字，放在**整张图坐标**（`fig.text`）或**子图的轴坐标**
    （`transform=ax.transAxes`）里——数据坐标里的单个字母多半是标峰 / 标点，不算。至少两个子图、至少两个编号才看。
    画布上的编号（排版文档）归一键排版，这里不管。"""
    fig = getattr(state, "fig", None)
    mains = [
        el["artist"]
        for el in state.elements
        if el["role"] == "axes"
        and el["gid"] in emitted
        and el["artist"] not in set(getattr(state, "colorbar_axes", ()) or ())
    ]
    if len(mains) < 2:
        return
    cands = []
    for el in state.elements:
        if el["role"] != "text" or el["gid"] not in emitted:
            continue
        t = el["artist"]
        try:
            text = t.get_text()
            if not t.get_visible() or not isinstance(text, str):
                continue
        except Exception:  # noqa: BLE001
            continue
        m = _PANEL_RE.match(text)
        if m is None:
            continue
        tr = t.get_transform()
        ax = getattr(t, "axes", None)
        if not (
            (fig is not None and tr == fig.transFigure)
            or (fig is not None and tr == getattr(fig, "transSubfigure", None))
            or (ax is not None and tr == ax.transAxes)
        ):
            continue
        try:
            x, y = tr.transform(t.get_position())
        except Exception:  # noqa: BLE001
            continue
        try:
            size = round(float(t.get_fontsize()), 1)
            weight = str(t.get_fontweight())
        except Exception:  # noqa: BLE001
            size, weight = None, None
        cands.append(
            {
                "gid": el["gid"],
                "letter": m.group(2),
                "text": text.strip(),
                "brackets": f"{m.group(1)}|{m.group(3)}{m.group(4)}",
                "x": float(x),
                "y": float(y),
                "size": size,
                "weight": weight,
            }
        )
    if len(cands) < 2:
        return
    cands.sort(key=lambda c: _gid_key(c["gid"]))
    for c in cands:
        out.entity(c["gid"], "panel_label")
    props: list[str] = []
    letters = [c["letter"].lower() for c in cands]
    if len(set(letters)) != len(letters):
        props.append("duplicate")
    uniq = sorted(set(letters))
    if uniq and (uniq[0] != "a" or ord(uniq[-1]) - ord(uniq[0]) + 1 != len(uniq)):
        props.append("gap")
    # 阅读顺序：先上后下（同一行容差 = 图高的 4%）、再左到右
    try:
        h = float(fig.bbox.height) if fig is not None else 0.0
    except Exception:  # noqa: BLE001
        h = 0.0
    tol = 0.04 * h if h > 0 else 1.0
    rows: list[list[dict]] = []
    for c in sorted(cands, key=lambda c: -c["y"]):
        if rows and abs(rows[-1][0]["y"] - c["y"]) <= tol:
            rows[-1].append(c)
        else:
            rows.append([c])
    reading = [c["letter"].lower() for row in rows for c in sorted(row, key=lambda c: c["x"])]
    if "duplicate" not in props and reading != sorted(reading):
        props.append("order")
    if len({c["letter"].isupper() for c in cands}) > 1:
        props.append("case")
    if len({c["brackets"] for c in cands}) > 1:
        props.append("brackets")
    if len({c["size"] for c in cands}) > 1:
        props.append("size")
    if len({c["weight"] for c in cands}) > 1:
        props.append("weight")
    if not props:
        return
    out.findings.append(
        {
            "check": FACT_PANEL_LABELS,
            "confidence": "inferred",
            "subject": cands[0]["gid"],
            "axes": "figure",
            "props": [p for p in PANEL_LABEL_PROPS if p in props],
            "detail": {"labels": [c["text"] for c in cands][:12], "reading": reading[:12]},
        }
    )


# ------------------------------ 标注箭头 ↔ 目标（第 3 期） ------------------------------
#: 箭头头在 xy（目标）那一端的样式——只有这些是「指向」某处；无头 / 双头 / 括号样式（`-`、`<->`、`|-|`、`]-[`）
#: 是标尺、显著性横线一类，不问它指没指到数据
_POINTER_STYLES = ("CurveB", "CurveFilledB", "Simple", "Fancy", "Wedge")
#: 画显著性横线常用的无头 / 括号样式（`annotate("", xy, xytext, arrowprops=dict(arrowstyle="-"))`）
_BAR_STYLES = ("Curve", "BarAB", "BracketAB")
#: 画出来的箭头（`annotation_clip=False`）伸出坐标区多远才算「指到范围外」：占坐标区边长的比例——
#: 标最后一个点时 xy 常压在边上
_OUTSIDE_TOL = 0.02
#: 指向空白：离最近的数据 / 图内元素超过坐标区短边的这个比例、且不少于这么多像素才说
_BLANK_FRACTION = 0.08
_BLANK_MIN_PX = 12.0
#: 认「箭头指的是哪个系列」：最近的那个在这个距离内、且明显比第二近的近
_NEAR_FRACTION = 0.03
_NEAR_MIN_PX = 6.0
#: 每张图最多看这么多条标注 / 显著性标记（计数上限，不用时钟）
_MAX_ANNOTATIONS = 40
_MAX_SIG_TEXTS = 40


def _step_funcs() -> dict:
    from matplotlib.cbook import STEP_LOOKUP_MAP

    return {k: v for k, v in STEP_LOOKUP_MAP.items() if k != "default"}


_STEP_FUNCS = _step_funcs()


def _renderer(state):
    fig = getattr(state, "fig", None)
    if fig is None:
        return None
    try:
        return fig.canvas.get_renderer()
    except Exception:  # noqa: BLE001
        try:
            return fig._get_renderer()  # noqa: SLF001
        except Exception:  # noqa: BLE001
            return None


def _style_name(ap) -> str:
    try:
        return type(ap.get_arrowstyle()).__name__
    except Exception:  # noqa: BLE001
        return ""


def _annotations(state, emitted: set[str]):
    """→ (箭头 gid, 注释, 箭头 patch, 所在坐标轴)：只要 `annotate(..., arrowprops=…)` 的箭头、目标在数据坐标
    （`xycoords="data"`）、直角坐标轴上的——目标是别的元素 / 图分数 / 像素的，不是「数据点」，不问。"""
    n = 0
    for el in state.elements:
        if el["role"] != "arrow_patch" or el["gid"] not in emitted:
            continue
        ap = el["artist"]
        ann = getattr(ap, "_mm_annotation", None)
        if ann is None or getattr(ann, "arrow_patch", None) is not ap:
            continue
        ax = getattr(ann, "axes", None)
        if ax is None or getattr(ax, "name", "") != "rectilinear":
            continue
        xyc = getattr(ann, "xycoords", None)
        if not isinstance(xyc, str) or xyc != "data":
            continue
        try:
            if not ann.get_visible() or not ax.get_visible():
                continue
        except Exception:  # noqa: BLE001
            continue
        n += 1
        if n > _MAX_ANNOTATIONS:
            return
        yield el["gid"], ann, ap, ax


def _xy_display(ann, renderer) -> np.ndarray | None:
    """注释目标 `xy` 的像素坐标（matplotlib 自己的换算，带单位转换）；算不出 / 不有限 → None。"""
    try:
        p = np.asarray(ann._get_position_xy(renderer), dtype=float)  # noqa: SLF001
    except Exception:  # noqa: BLE001
        return None
    if p.shape != (2,) or not np.all(np.isfinite(p)):
        return None
    return p


def _xy_values(ann) -> dict:
    try:
        x, y = (float(v) for v in ann.xy)
    except Exception:  # noqa: BLE001 —— 日期 / 类别单位：不给数值
        return {}
    if not (np.isfinite(x) and np.isfinite(y)):
        return {}
    return {"x": _sig(x), "y": _sig(y)}


def _path_segments(tpath) -> np.ndarray:
    segs = []
    for poly in tpath.to_polygons(closed_only=False):
        poly = np.asarray(poly, dtype=float)
        if len(poly) >= 2:
            segs.append(np.stack([poly[:-1], poly[1:]], axis=1))
    return np.concatenate(segs) if segs else np.zeros((0, 2, 2))


def _seg_dist(p: np.ndarray, segs: np.ndarray) -> float:
    if len(segs) == 0:
        return float("inf")
    a, b = segs[:, 0], segs[:, 1]
    ab = b - a
    denom = np.einsum("ij,ij->i", ab, ab)
    t = np.where(denom > 0, np.einsum("ij,ij->i", p - a, ab) / np.where(denom > 0, denom, 1), 0.0)
    t = np.clip(t, 0.0, 1.0)
    proj = a + ab * t[:, None]
    d = np.hypot(*(proj - p).T)
    d = d[np.isfinite(d)]
    return float(d.min()) if len(d) else float("inf")


def _ink_distances(
    ax, ann, renderer, p: np.ndarray, budget: list[int]
) -> list[tuple[object, float]] | None:
    """目标点到坐标区里每个画出来的东西（数据、柱、形状、别的文字）的像素距离 → [(artist, 距离)]。

    有量不了的东西（图像、网格、等值线、PatchCollection……整个区域都可能是数据）→ None：认不准就不认。"""
    from matplotlib.collections import LineCollection, PolyCollection
    from matplotlib.patches import FancyArrowPatch

    if getattr(ax, "images", None) or getattr(ax, "artists", None) or getattr(ax, "tables", None):
        return None
    fig = ax.figure
    # 目标落在别的坐标区里（孪生轴、嵌入的小图）或图例框里：那里的东西这里没量，不判
    axes_all = list(getattr(fig, "axes", ()))
    axes_all += [
        c for a in list(axes_all) for c in getattr(a, "child_axes", ())
    ]  # inset_axes 不在 fig.axes 里
    for other in axes_all:
        if other is not ax and other.get_visible() and other.bbox.contains(*p):
            return None
    if renderer is not None:
        for leg in [ax.get_legend(), *getattr(fig, "legends", ())]:
            try:
                if (
                    leg is not None
                    and leg.get_visible()
                    and leg.get_window_extent(renderer).contains(*p)
                ):
                    return None
            except Exception:  # noqa: BLE001
                return None
    dpi = float(fig.dpi)
    out: list[tuple[object, float]] = []
    for ln in ax.lines:
        if not _visible(ln):
            continue
        try:
            data = np.asarray(ln.get_xydata(), dtype=float)
            # 阶梯线（`step` / drawstyle="steps-*"）量画出来的台阶路径，不量数据点之间的斜线
            step = _STEP_FUNCS.get(str(ln.get_drawstyle()))
            if step is not None and _line_drawn(ln) and len(data) >= 2:
                data = np.column_stack(step(data[:, 0], data[:, 1]))
            xy = np.asarray(ln.get_transform().transform(data), dtype=float)
        except Exception:  # noqa: BLE001
            return None
        xy = xy[np.all(np.isfinite(xy), axis=1)]
        budget[0] -= len(xy)
        if budget[0] < 0:
            return None
        if not len(xy):
            continue
        d = float("inf")
        if _line_drawn(ln) and len(xy) >= 2:
            d = _seg_dist(p, np.stack([xy[:-1], xy[1:]], axis=1))
        if str(ln.get_marker()) not in ("None", "none", "", " "):
            r = float(ln.get_markersize()) * dpi / 144.0
            d = min(d, max(float(np.hypot(*(xy - p).T).min()) - r, 0.0))
        elif d == float("inf"):
            d = float(np.hypot(*(xy - p).T).min())
        out.append((ln, d))
    for c in ax.collections:
        if not _visible(c):
            continue
        try:
            if isinstance(c, PathCollection):
                pts = np.asarray(c.get_offset_transform().transform(c.get_offsets()), dtype=float)
                pts = pts[np.all(np.isfinite(pts), axis=1)]
                budget[0] -= len(pts)
                if budget[0] < 0:
                    return None
                if not len(pts):
                    continue
                sizes = np.asarray(c.get_sizes(), dtype=float)
                r = float(np.sqrt(sizes.max()) * dpi / 144.0) if sizes.size else 0.0
                out.append((c, max(float(np.hypot(*(pts - p).T).min()) - r, 0.0)))
            elif isinstance(c, (LineCollection, PolyCollection)):
                tr = c.get_transform()
                d = float("inf")
                for path in c.get_paths():
                    tp = tr.transform_path(path)
                    budget[0] -= len(tp.vertices)
                    if budget[0] < 0:
                        return None
                    if isinstance(c, PolyCollection) and tp.contains_point(p):
                        d = 0.0
                        break
                    d = min(d, _seg_dist(p, _path_segments(tp)))
                out.append((c, d))
            else:
                return None
        except Exception:  # noqa: BLE001
            return None
    for pt in ax.patches:
        if isinstance(pt, FancyArrowPatch) or not _visible(pt):
            continue
        try:
            tp = pt.get_transform().transform_path(pt.get_path())
        except Exception:  # noqa: BLE001
            return None
        budget[0] -= len(tp.vertices)
        if budget[0] < 0:
            return None
        out.append((pt, 0.0 if tp.contains_point(p) else _seg_dist(p, _path_segments(tp))))
    if renderer is not None:
        from matplotlib.text import Annotation, Text

        for t in ax.texts:
            if t is ann or not _visible(t) or not t.get_text():
                continue
            try:
                if isinstance(t, Annotation) and not t._check_xy(renderer):  # noqa: SLF001
                    continue  # 没画出来的注释
                # 只量字本身：`Annotation.get_window_extent` 把它的箭头也并进来（同 manifest 的 `_text_ink_extent`）
                bb = Text.get_window_extent(t, renderer)
            except Exception:  # noqa: BLE001
                continue
            dx = max(bb.x0 - p[0], 0.0, p[0] - bb.x1)
            dy = max(bb.y0 - p[1], 0.0, p[1] - bb.y1)
            if np.isfinite(dx) and np.isfinite(dy):
                out.append((t, float(np.hypot(dx, dy))))
    return out


def _annotation_relations(state, emitted: set[str], gid_of: dict, renderer, out: _Out) -> None:
    """标注箭头 ↔ 它指的目标（ADR 0219 §二）。

    * 指到坐标范围外（`annotation-target-outside`，`certain`）：`Annotation.xy` 与坐标范围都是 matplotlib 给的。
      默认的 `annotation_clip` 下 matplotlib 整条不画（`hidden`，判据就是它自己的 `_check_xy`，与 manifest 量框同一处）；
      `annotation_clip=False` 时画出来、箭头伸出坐标区（`outside`，留 2% 余量）。
    * 指向空白（`annotation-target-blank`，`inferred`、只给助手）：只问「指向型」箭头（头在目标那端）；目标离坐标区里画出来的
      任何东西（线、点、柱、形状、别的文字）都远、且坐标区里没有量不了的东西（图像、网格、等值线）才说。
    * 关系（`inferred`）：目标点明显最靠近某一个系列时，记「这条箭头指的是它」——只靠几何，给助手，不联动。"""
    if renderer is None:
        return
    budget = [MAX_MATCH_POINTS]
    series_of = _series_index(state, gid_of)
    for gid, ann, ap, ax in _annotations(state, emitted):
        out.entity(gid, "annotation_arrow")
        p = _xy_display(ann, renderer)
        if p is None:
            continue
        text = str(ann.get_text() or "").strip()[:40]
        clip = ann.get_annotation_clip()
        bb = ax.bbox
        if clip or clip is None:
            try:
                drawn = bool(ann._check_xy(renderer))  # noqa: SLF001
            except Exception:  # noqa: BLE001
                continue
            state_ = None if drawn else "hidden"
        else:
            tx, ty = _OUTSIDE_TOL * float(bb.width), _OUTSIDE_TOL * float(bb.height)
            off = p[0] < bb.x0 - tx or p[0] > bb.x1 + tx or p[1] < bb.y0 - ty or p[1] > bb.y1 + ty
            state_ = "outside" if off else None
        if state_ is not None:
            # 没画出来的那条：箭头 / 文字的框都是上一次的残影，主语改为所在子图（定位到它），箭头记在 other
            hidden = state_ == "hidden"
            out.findings.append(
                {
                    "check": CHECK_ANNOTATION_OUTSIDE,
                    "confidence": "certain",
                    "subject": _owner(gid) if hidden else gid,
                    **({"other": gid} if hidden else {}),
                    "axes": _owner(gid),
                    "props": [state_],
                    "detail": {"text": text, "values": _xy_values(ann)},
                }
            )
            continue
        if not (bb.x0 <= p[0] <= bb.x1 and bb.y0 <= p[1] <= bb.y1):
            continue
        dists = _ink_distances(ax, ann, renderer, p, budget)
        if not dists:
            continue
        short = min(float(bb.width), float(bb.height))
        ranked = sorted(dists, key=lambda ad: ad[1])
        best_art, best = ranked[0]
        if _style_name(ap) in _POINTER_STYLES:
            # 目标贴着坐标区边：可能指的是坐标轴 / 刻度本身，不说
            edge = min(p[0] - bb.x0, bb.x1 - p[0], p[1] - bb.y0, bb.y1 - p[1])
            far = max(_BLANK_FRACTION * short, _BLANK_MIN_PX)
            if best > far and edge > far:
                out.findings.append(
                    {
                        "check": FACT_ANNOTATION_BLANK,
                        "confidence": "inferred",
                        "subject": gid,
                        "axes": _owner(gid),
                        "detail": {
                            "text": text,
                            "values": {**_xy_values(ann), "gap": round(best / short, 2)},
                        },
                    }
                )
                continue
        to = series_of.get(id(best_art))
        if to is None:
            continue
        near = max(_NEAR_FRACTION * short, _NEAR_MIN_PX)
        second = next((d for a, d in ranked[1:] if series_of.get(id(a)) not in (None, to)), None)
        if best <= near and (second is None or second > 2 * best + 4):
            out.relations.append(
                {
                    "type": REL_ANNOTATION,
                    "from": gid,
                    "to": to,
                    "confidence": "inferred",
                    "basis": "geometry",
                }
            )


def _series_index(state, gid_of: dict) -> dict[int, str]:
    """artist id → 它的数据系列 gid：系列自己、柱（优先柱自己的 gid，没有就归所在柱形系列）。文字、形状不在里面。"""
    emitted = set(gid_of.values())
    idx: dict[int, str] = {}
    for el in state.elements:
        if el["gid"] not in emitted:
            continue
        a = el["artist"]
        if isinstance(a, SeriesGroup):
            try:
                for m in a.members():
                    idx.setdefault(id(m), el["gid"])
            except Exception:  # noqa: BLE001
                continue
    for el in state.elements:
        # 形状（`patch`：流程图的框、示意图的圆）不是数据——箭头指着它是「指向另一元素」
        if el["gid"] in emitted and el["role"] in (*_SERIES_ROLES, "bar") and el["role"] != "patch":
            idx[id(el["artist"])] = el["gid"]
    return idx


# ------------------------------ 显著性标记 ↔ 组（第 3 期，只给助手） ------------------------------
#: 显著性标记的文字：星号（1–4 个）、ns / n.s.、p 值
_SIG_RE = re.compile(
    r"^\s*(\*{1,4}|n\.?\s?s\.?|p\s*[<>=≤≥]\s*\d*\.?\d+(?:\s*[eE][-−+]?\d+)?)\s*$", re.I
)


def _sig_anchor(t, dpi: float) -> tuple[float, float, float] | None:
    """文字的中心（像素）与字高：按锚点 + 对齐方式推，不量字形（不依赖字体与渲染器）。"""
    try:
        if float(t.get_rotation()) % 360 != 0:
            return None
        x, y = (float(v) for v in t.get_transform().transform(t.get_unitless_position()))
        h = float(t.get_fontsize()) * dpi / 72.0
        ha, va = t.get_horizontalalignment(), t.get_verticalalignment()
    except Exception:  # noqa: BLE001
        return None
    if not (np.isfinite(x) and np.isfinite(y) and h > 0):
        return None
    w = 0.6 * h * len(str(t.get_text()).strip())
    cx = x + {"left": w / 2, "right": -w / 2}.get(ha, 0.0)
    cy = y + {"bottom": h / 2, "baseline": h / 2, "top": -h / 2}.get(va, 0.0)
    return cx, cy, h


def _brackets(
    ax, state, emitted: set[str], gid_of: dict, renderer
) -> list[tuple[str, float, float, float]]:
    """坐标区里像显著性横线的东西 → [(gid, 左端 x, 右端 x, 横线 y)]（像素）。

    * 没有图例标签的 2 点水平线（`plot([x1, x2], [y, y])`）或 4 点「倒 U」括号（两条腿朝下）；
    * 无头 / 括号样式的水平注释箭头（`annotate("", xy, xytext, arrowprops=dict(arrowstyle="-"))`）。"""
    out = []
    for ln in ax.lines:
        gid = gid_of.get(id(ln))
        if gid is None or not _visible(ln) or not _line_drawn(ln):
            continue
        lab = str(ln.get_label() or "")
        if lab and not lab.startswith("_"):
            continue
        try:
            xy = np.asarray(ln.get_transform().transform(ln.get_xydata()), dtype=float)
        except Exception:  # noqa: BLE001
            continue
        if not np.all(np.isfinite(xy)):
            continue
        if len(xy) == 2 and abs(xy[0, 1] - xy[1, 1]) <= 1 and abs(xy[0, 0] - xy[1, 0]) >= 4:
            out.append((gid, float(xy[:, 0].min()), float(xy[:, 0].max()), float(xy[0, 1])))
        elif (
            len(xy) == 4
            and abs(xy[0, 0] - xy[1, 0]) <= 1
            and abs(xy[2, 0] - xy[3, 0]) <= 1
            and abs(xy[1, 1] - xy[2, 1]) <= 1
            and abs(xy[1, 0] - xy[2, 0]) >= 4
            and xy[0, 1] < xy[1, 1] - 1
            and xy[3, 1] < xy[1, 1] - 1
        ):
            out.append(
                (
                    gid,
                    float(min(xy[1, 0], xy[2, 0])),
                    float(max(xy[1, 0], xy[2, 0])),
                    float(xy[1, 1]),
                )
            )
    if renderer is not None:
        for gid, ann, ap, a in _annotations(state, emitted):
            if a is not ax or _style_name(ap) not in _BAR_STYLES:
                continue
            p = _xy_display(ann, renderer)
            try:
                q = np.asarray(
                    ann.get_transform().transform(ann.get_unitless_position()), dtype=float
                )
            except Exception:  # noqa: BLE001
                continue
            if p is None or not np.all(np.isfinite(q)):
                continue
            if abs(p[1] - q[1]) <= 1 and abs(p[0] - q[0]) >= 4:
                out.append(
                    (gid, float(min(p[0], q[0])), float(max(p[0], q[0])), float((p[1] + q[1]) / 2))
                )
    return out


def _bar_groups(ax, gid_of: dict) -> list[tuple[str, float, float]]:
    """竖直柱 → [(gid, 左 x, 右 x)]（像素）。横向柱、没有登记的柱不算。"""
    from matplotlib.container import BarContainer

    out = []
    for cont in getattr(ax, "containers", []) or []:
        if not isinstance(cont, BarContainer) or getattr(cont, "orientation", None) != "vertical":
            continue
        for r in cont.patches:
            if not _visible(r):
                continue
            gid = gid_of.get(id(r)) or gid_of.get(id(cont))
            try:
                bb = r.get_window_extent()
            except Exception:  # noqa: BLE001
                continue
            if gid is None or not (np.isfinite(bb.x0) and np.isfinite(bb.x1)) or bb.width <= 0:
                continue
            out.append((gid, float(bb.x0), float(bb.x1)))
    return out


def _significance_facts(state, emitted: set[str], gid_of: dict, out: _Out) -> None:
    """显著性标记（`*` / `ns` / `p < 0.05`）↔ 它比较的两组（ADR 0219 §二：`inferred`、只给助手）。

    星号与横线的配对、横线端点落在哪根柱上都只靠几何：星号正下方 1.5 个字高内**恰好一条**横线才配对，配不上 / 有歧义
    什么都不说；两端落在同一根柱上的不是比较横线（像柱顶的误差帽），也不说。只在有竖直柱的坐标区判「端点没落在组上」——
    箱线图 / 小提琴图 / 散点的「组」在哪认不准，不判。"""
    fig = getattr(state, "fig", None)
    if fig is None:
        return
    renderer = _renderer(state)
    dpi = float(fig.dpi)
    by_ax: dict[int, list] = {}
    n = 0
    for el in state.elements:
        if el["role"] != "text" or el["gid"] not in emitted:
            continue
        t = el["artist"]
        ax = getattr(t, "axes", None)
        if ax is None or getattr(ax, "name", "") != "rectilinear" or not _visible(t):
            continue
        if getattr(t, "arrow_patch", None) is not None:
            continue
        if not _SIG_RE.match(str(t.get_text() or "")):
            continue
        n += 1
        if n > _MAX_SIG_TEXTS:
            break
        by_ax.setdefault(id(ax), [ax, []])[1].append((el["gid"], t))
    for ax, stars in by_ax.values():
        brackets = _brackets(ax, state, emitted, gid_of, renderer)
        if not brackets:
            continue
        bars = _bar_groups(ax, gid_of)
        for sgid, t in stars:
            anc = _sig_anchor(t, dpi)
            if anc is None:
                continue
            cx, cy, h = anc
            near = [
                b
                for b in brackets
                if b[1] - 0.25 * h <= cx <= b[2] + 0.25 * h and abs(cy - b[3]) <= 1.5 * h
            ]
            if len(near) != 1:
                continue
            bgid, x1, x2, y = near[0]
            ends = []
            for side, x in (("left", x1), ("right", x2)):
                hit = [g for g, a, b in bars if a - 0.1 * (b - a) <= x <= b + 0.1 * (b - a)]
                ends.append((side, hit[0] if len(hit) == 1 else (None if not hit else "")))
            if len(bars) >= 2 and ends[0][1] and ends[0][1] == ends[1][1]:
                continue  # 两端落在同一根柱上：不是比较两组的横线
            out.entity(sgid, "significance")
            props = []
            if len(bars) >= 2 and any(g is None for _s, g in ends):
                props.append("off_group")
            if cy < y - 0.25 * h:
                props.append("below_line")
            for side, g in ends:
                if g:
                    out.relations.append(
                        {
                            "type": REL_SIGNIFICANCE,
                            "from": sgid,
                            "to": g,
                            "confidence": "inferred",
                            "basis": "geometry",
                            "side": side,
                        }
                    )
            if props:
                out.findings.append(
                    {
                        "check": FACT_SIGNIFICANCE,
                        "confidence": "inferred",
                        "subject": sgid,
                        "other": bgid,
                        "axes": _owner(sgid),
                        "props": [p for p in SIGNIFICANCE_PROPS if p in props],
                        "detail": {"text": str(t.get_text()).strip()[:20]},
                    }
                )


__all__ = [
    "CHECK_ANNOTATION_OUTSIDE",
    "CHECK_COLORBAR_CLIPPED",
    "CHECK_CONDITION",
    "CHECK_ERRORBAR",
    "DISABLE_ENV",
    "CHECK_TWIN_AXIS_COLOR",
    "ISSUE_CHECKS",
    "build",
]
