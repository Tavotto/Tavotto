"""画布摘要：把「一张画布上有哪几张图、各在哪、各是什么图」写成给模型 / Agent 读的文字事实（ADR 0235 §四）。

**纯函数**：输入是画布 dict（前端给的内存画布，或插件从磁盘读的排版）、范围、可选的出版规范与网格记忆；
本模块不调模型、不读盘、不起 worker。桌面端点、插件工具与离线评测共用它，所以评测不需要任何进程。

字段只取隐私说明（`docs/privacy.md`「Arranging several figures」）列出的几类：图在画布上的位置与大小、项目相对文件名、
画法的归纳（图型 / 轴标题与范围 / 曲线与图例名 / 有无图例与色条）、页面尺寸、期刊栏宽。**数据值、脚本、脚本路径、项目文件、
显示名、刻度文字一律不进摘要；画布上的文字只有「(a)」形的序号标签进（`label`，隐私句 2026-12-08 已覆盖）**（`_clean_panel` 先把面板收窄到白名单键，之后的代码只读白名单）。

短号与 `layoutannotate._figure_panels` 同一套：画布上**不隐藏**的子图按文档顺序 P1、P2…（桌面与插件两边一致，有看护）。
"""

from __future__ import annotations

import re
import statistics

#: 面板对象进摘要之前先收窄到这些键（其余的——名字、组名、脚本、文字——一律丢）
PANEL_KEYS = (
    "id",
    "type",
    "x",
    "y",
    "w",
    "h",
    "rotation",
    "flipH",
    "flipV",
    "crop",
    "hidden",
    "fileId",
    "fileKind",
    "overrides",
    "figureSnapshot",
    "figureOrigin",
    "source",
)

MAX_FILE_CHARS = 120
#: 各图已有的序号标签（「(a)」形）：只要文字本身，每图最多一个，最多这么多字（ADR 0235 隐私句）
MAX_LABEL_CHARS = 8
_SUB_LABEL = re.compile(r"^\([A-Za-z]\)$")
#: 标签落在图外框外这么多 mm 以内仍算这张图的（序号常排在图左上角外侧）
LABEL_REACH_MM = 6.0
#: 一份摘要里最多完整描述多少张图；其余只给外框 / 轴标题 / 序号（ADR 0235 §四）
MAX_FULL_FIGURES = 12

_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f  ]")


def _num(v: object) -> bool:
    return (
        isinstance(v, (int, float))
        and not isinstance(v, bool)
        and v == v
        and abs(v) != float("inf")
    )


def clean_text(text: object, limit: int) -> str:
    """文字去控制字符、压空白、截断（外来文本不原样进摘要）。"""
    if not isinstance(text, str):
        return ""
    return " ".join(_CONTROL.sub(" ", text).split())[:limit]


def clean_panel(obj: dict) -> dict:
    """面板对象 → 只留白名单键的副本（不改入参）。"""
    return {k: obj[k] for k in PANEL_KEYS if k in obj}


def is_sub_label(obj: object) -> bool:
    """画布文字是不是「(a)」形的序号标签（与前端 `isSubLabel` 同一个判据）。"""
    return (
        isinstance(obj, dict)
        and obj.get("type") == "text"
        and isinstance(obj.get("text"), str)
        and _SUB_LABEL.match(obj["text"].strip()) is not None
        and not obj.get("hidden")
    )


def clean_labels(objects: object) -> list[dict]:
    """画布对象里的序号标签 → 只留位置、大小与标签文字（其余键、其余文字一律丢）。"""
    out = []
    for o in objects if isinstance(objects, list) else []:
        if is_sub_label(o) and all(_num(o.get(k)) for k in ("x", "y")):
            out.append(
                {
                    "id": str(o.get("id")),
                    "type": "text",
                    "x": o["x"],
                    "y": o["y"],
                    "w": o["w"] if _num(o.get("w")) else 0,
                    "h": o["h"] if _num(o.get("h")) else 0,
                    "text": o["text"].strip(),
                }
            )
    return out


def labels_by_panel(canvas: dict, panels: list[dict]) -> dict[str, str]:
    """面板 id → 它已有的序号标签文字：标签中心落在图外框（外扩 `LABEL_REACH_MM`）内，多个候选取离图左上角最近的；每个标签只归一张图。"""
    labels = [o for o in canvas.get("objects") or [] if is_sub_label(o)]
    taken: set[int] = set()
    out: dict[str, str] = {}
    for p in panels:
        px, py, pw, ph = (p.get(k, 0) for k in ("x", "y", "w", "h"))
        best, best_d = None, None
        for i, t in enumerate(labels):
            if i in taken:
                continue
            cx = t["x"] + (t.get("w") or 0) / 2
            cy = t["y"] + (t.get("h") or 0) / 2
            if (
                px - LABEL_REACH_MM <= cx <= px + pw + LABEL_REACH_MM
                and py - LABEL_REACH_MM <= cy <= py + ph + LABEL_REACH_MM
            ):
                d = (t["x"] - px) ** 2 + (t["y"] - py) ** 2
                if best_d is None or d < best_d:
                    best, best_d = i, d
        if best is not None:
            taken.add(best)
            out[str(p.get("id"))] = clean_text(labels[best]["text"], MAX_LABEL_CHARS)
    return out


def figure_panels(canvas: dict) -> list[dict]:
    """画布上不隐藏的子图（文档顺序）：短号 P1… 的依据，与 `layoutannotate._figure_panels` 逐条同判。"""
    return [
        o
        for o in canvas.get("objects") or []
        if isinstance(o, dict) and o.get("type") == "panel" and not o.get("hidden")
    ]


def refs_of(canvas: dict) -> dict[str, str]:
    """短号 → 子图对象 id（P1…）。"""
    return {f"P{i}": str(o.get("id")) for i, o in enumerate(figure_panels(canvas), start=1)}


def _r(v: float) -> float:
    return round(float(v), 1)


def _box(p: dict) -> list[float]:
    return [_r(p.get("x", 0)), _r(p.get("y", 0)), _r(p.get("w", 0)), _r(p.get("h", 0))]


def gap_mm(boxes: list[list[float]]) -> float | None:
    """相邻两张图外框间距的中位数（mm）：每张图向右、向下各取最近的、与它在另一维上有重叠的邻居。没有邻居 = None。"""
    gaps: list[float] = []
    for i, a in enumerate(boxes):
        ax, ay, aw, ah = a
        right = down = None
        for j, b in enumerate(boxes):
            if i == j:
                continue
            bx, by, bw, bh = b
            if min(ay + ah, by + bh) - max(ay, by) > 0 and bx >= ax + aw - 0.05:
                d = bx - (ax + aw)
                right = d if right is None or d < right else right
            if min(ax + aw, bx + bw) - max(ax, bx) > 0 and by >= ay + ah - 0.05:
                d = by - (ay + ah)
                down = d if down is None or d < down else down
        gaps += [d for d in (right, down) if d is not None and d >= 0]
    return _r(statistics.median(gaps)) if gaps else None


def column_widths(standard: dict | None) -> dict:
    """出版规范块里的单栏 / 双栏宽（mm）。没有 = 空。"""
    rules = (standard or {}).get("rules") or {}
    out: dict = {}
    for key, name in (("single_column_width_mm", "single"), ("double_column_width_mm", "double")):
        v = rules.get(key)
        if _num(v) and v > 0:
            out[name] = _r(v)
    return out


def clean_grid(grid: object, ids: set[str]) -> dict | None:
    """一键排版的网格记忆（前端只在仍有效时才给）→ `{rows, cols, cells: {面板 id: [行, 列]}}`；形状不对 / 引用画布上没有的图 = None。"""
    if not isinstance(grid, dict):
        return None
    rows, cols, cells = grid.get("rows"), grid.get("cols"), grid.get("cells")
    if not (isinstance(rows, int) and isinstance(cols, int) and 0 < rows <= 20 and 0 < cols <= 20):
        return None
    if not isinstance(cells, dict) or not cells or len(cells) > 100:
        return None
    out: dict[str, list[int]] = {}
    for pid, rc in cells.items():
        if (
            not isinstance(pid, str)
            or pid not in ids
            or not isinstance(rc, (list, tuple))
            or len(rc) != 2
            or not all(isinstance(n, int) and not isinstance(n, bool) and 0 <= n < 20 for n in rc)
        ):
            return None
        out[pid] = [int(rc[0]), int(rc[1])]
    return {"rows": rows, "cols": cols, "cells": out}


def build(
    canvas: dict,
    *,
    scope: list[str],
    standard: dict | None = None,
    grid: object = None,
) -> dict:
    """画布 → 摘要（见模块说明与 ADR 0235 §四）。`scope` 是要排 / 要改的子图对象 id。

    只含几何层的事实（第 1 期）；画法的归纳（图型、轴、系列）由 `with_scene` 在量过子图之后并进来。"""
    panels = [clean_panel(o) for o in figure_panels(canvas)]
    page = canvas.get("page") or {}
    out_page: dict = {"w_mm": _r(page.get("w", 0)), "h_mm": _r(page.get("h", 0))}
    if _num(page.get("margin")) and page["margin"] > 0:
        out_page["margin_mm"] = _r(page["margin"])
    cols = column_widths(standard)
    if cols:
        out_page["column_mm"] = cols
    boxes = [_box(p) for p in panels]
    gap = gap_mm(boxes)
    if gap is not None:
        out_page["gap_mm"] = gap
    in_scope = set(scope)
    own_label = labels_by_panel(canvas, panels)
    cell_of: dict[str, list[int]] = {}
    memo = clean_grid(grid, {str(p.get("id")) for p in panels})
    if memo:
        cell_of = memo["cells"]
    figures = []
    for i, (p, box) in enumerate(zip(panels, boxes, strict=True), start=1):
        pid = str(p.get("id"))
        fig: dict = {
            "ref": f"P{i}",
            "file": clean_text(p.get("fileId"), MAX_FILE_CHARS),
            "box_mm": box,
            "size_mm": [box[2], box[3]],
            "in_scope": pid in in_scope,
        }
        if p.get("rotation") in (90, 180, 270):
            fig["rotated"] = int(p["rotation"])
        if p.get("fileKind") == "raster":
            fig["raster"] = True
        if p.get("figureSnapshot") or p.get("figureOrigin"):
            fig["frozen"] = True
        if pid in cell_of:
            fig["cell"] = cell_of[pid]
        if own_label.get(pid):
            fig["label"] = own_label[pid]
        figures.append(fig)
    out: dict = {"page": out_page, "figures": figures}
    if memo:
        out["grid"] = {"rows": memo["rows"], "cols": memo["cols"]}
    return out


# ------------------------------------------------------------------ 画法的归纳（第 2 期：量过的子图）

#: 每图最多列多少个系列名、每个系列名最多多少字（ADR 0235 §四）
MAX_SERIES = 8
MAX_SERIES_CHARS = 30
MAX_AXES = 4
MAX_TITLE_CHARS = 60
#: 一张图的摘要字符数上限（约 600–900 字，ADR 0235 §四）；超了先省系列名，再省轴的范围
MAX_FIGURE_CHARS = 900
#: 整份摘要的字符数上限；超了从最后一张完整描述的图开始降级成「只给外框 / 轴标题」
MAX_DIGEST_CHARS = 12_000

#: 数据角色 → 图型归纳用的家族
_KIND_OF_ROLE = {
    "line": "line",
    "errorbar": "line",
    "scatter": "scatter",
    "bar": "bar",
    "bar_series": "bar",
    "stem_series": "line",
    "image": "image",
}


def _field(el: dict, prop: str):
    for f in el.get("editable") or []:
        if isinstance(f, dict) and f.get("prop") == prop:
            return f.get("value")
    return None


def _round_lim(value: object) -> list | None:
    if isinstance(value, (list, tuple)) and len(value) == 2 and all(_num(v) for v in value):
        return [float(f"{float(v):.4g}") for v in value]
    return None


def _scale(value: object) -> str | None:
    return value if value in ("linear", "log", "symlog", "logit") else None


def _quoted_name(label: object) -> object:
    """界面显示名（`曲线 “Sample B”`，名字在引号里、最长 18 字）→ 脚本里起的名字；没有引号的原样返回。"""
    if isinstance(label, str):
        m = re.search(r"“(.*)”\s*$", label)
        if m:
            return m.group(1)
    return label


def _series_name(label: object) -> str:
    text = clean_text(label, MAX_SERIES_CHARS)
    return "" if not text or text.startswith("_") else text


def describe_manifest(manifest: object) -> dict:
    """一张子图量出来的 draw_manifest → 画法的归纳（只取隐私说明列出的几类：图型、轴标题与范围、系列名、有无图例与色条）。

    只读元素的**角色白名单**：`axes`（范围、刻度类型）、`axis_label`（轴标题）、数据角色（系列名）、`legend`、`colorbar`。
    刻度文字、图内自由文字、标题、批注一律不看。认不出的写法给不出的字段就不给，不猜。"""
    elements = (
        [e for e in (manifest or {}).get("elements") or [] if isinstance(e, dict)]
        if isinstance(manifest, dict)
        else []
    )
    titles: dict[str, dict[str, str]] = {}
    for el in elements:
        gid = el.get("gid")
        if el.get("role") == "axis_label" and isinstance(gid, str) and "." in gid:
            owner, _, tail = gid.rpartition(".")
            which = tail[:1]
            text = clean_text(_field(el, "text"), MAX_TITLE_CHARS)
            if which in ("x", "y") and text:
                titles.setdefault(owner, {})[which] = text
    axes: list[dict] = []
    for el in elements:
        if el.get("role") != "axes" or len(axes) >= MAX_AXES:
            continue
        ax: dict = {}
        owner = el.get("gid")
        for which in ("x", "y"):
            title = titles.get(owner, {}).get(which) if isinstance(owner, str) else None
            if title:
                ax[f"{which}_title"] = title
            lim = _round_lim(_field(el, f"{which}lim"))
            if lim:
                ax[f"{which}lim"] = lim
            sc = _scale(_field(el, f"{which}scale"))
            if sc and sc != "linear":
                ax[f"{which}scale"] = sc
        axes.append(ax)
    series: list[str] = []
    families: set[str] = set()
    legend = colorbar = False
    for el in elements:
        role = el.get("role")
        if role in _KIND_OF_ROLE:
            families.add(_KIND_OF_ROLE[role])
            # 只收脚本里**起了名字**的系列（`identity` 为 `label:…`）：没起名的界面显示名（「柱子 1」）不是曲线 / 图例名
            named = isinstance(el.get("identity"), str)
            name = _series_name(_quoted_name(el.get("label"))) if named else ""
            if name and name not in series and role != "image":
                series.append(name)
        elif role == "legend":
            legend = True
        elif role == "colorbar":
            colorbar = True
    out: dict = {}
    if families:
        out["kind"] = next(iter(families)) if len(families) == 1 else "mixed"
    if axes:
        out["axes"] = axes
    if series:
        out["series"] = series[:MAX_SERIES]
        if len(series) > MAX_SERIES:
            out["series_more"] = len(series) - MAX_SERIES
    out["legend"] = legend
    out["colorbar"] = colorbar
    return out


#: 数据含义每图最多几行、每行最多几字（ADR 0219 §九；与单图助手同一份事实，只有变量名、单位、点数与是否经脚本变换，没有数值）
MAX_MEANING_ROWS = 6
MAX_MEANING_ROW_CHARS = 140


def _meaning_rows(manifest: object, meaning: object) -> list[str]:
    """`figcapture.read_data_meaning` 的结果 + 这张图的 manifest → 数据含义的几行（复用 `figure_facts.data_meaning_facts`，不另写一份）。
    它的第一行是给单图提示用的总说明，这里不要（摘要的总说明在系统提示里）。"""
    if meaning is None:
        return []
    from . import figure_facts

    rows = figure_facts.data_meaning_facts(manifest, meaning)[1:]
    return [clean_text(r, MAX_MEANING_ROW_CHARS) for r in rows[:MAX_MEANING_ROWS]]


def _chars(obj: object) -> int:
    import json

    return len(json.dumps(obj, ensure_ascii=False, separators=(",", ":")))


def _first_axis(fig: dict) -> dict:
    axes = fig.get("axes") or []
    return axes[0] if axes else {}


def _same(a: dict, b: dict) -> dict:
    """与上一张是否一致：只给布尔事实（不给值）；两张都有这项才比。"""
    out: dict = {}
    pa, pb = _first_axis(a), _first_axis(b)
    for key in ("x_title", "y_title", "xlim", "ylim"):
        if key in pa and key in pb:
            out[key] = pa[key] == pb[key]
    if a.get("series") and b.get("series"):
        out["series"] = a["series"] == b["series"]
    return out


def with_measured(
    digest: dict, panels: dict, unmeasured: dict | None = None, meanings: dict | None = None
) -> dict:
    """摘要 + 量过的子图（`layoutannotate.measure_panels` 的 `panels`：短号 → `{panel, draw_manifest?}`）→ 带画法归纳的新摘要。

    * 只描述**范围内**的图；量不了的（冻结 / 位图 / 没脚本 / 超时 / 没量到）如实写 `measured: false` 与原因码，不假装；
    * 前 `MAX_FULL_FIGURES` 张完整描述，其余只给外框与轴标题（`elided` 记个数）；每图 ≤ `MAX_FIGURE_CHARS`、整份 ≤ `MAX_DIGEST_CHARS`；
    * 不改入参。"""
    unmeasured = unmeasured or {}
    figures: list[dict] = []
    prev: dict | None = None
    full = 0
    elided = 0
    for fig in digest.get("figures") or []:
        fig = dict(fig)
        if not fig.get("in_scope"):
            figures.append(fig)
            continue
        ref = fig["ref"]
        entry = panels.get(ref) or {}
        manifest = entry.get("draw_manifest")
        if fig.get("raster") or fig.get("frozen") or manifest is None:
            fig["measured"] = False
            if ref in unmeasured:
                fig["unmeasured"] = str(unmeasured[ref])[:40]
            figures.append(fig)
            continue
        fig["measured"] = True
        desc = describe_manifest(manifest)
        slim = full >= MAX_FULL_FIGURES
        if slim:
            elided += 1
            axes = [
                {k: v for k, v in a.items() if k in ("x_title", "y_title")}
                for a in desc.get("axes") or []
            ]
            desc = {"axes": [a for a in axes if a]} if any(axes) else {}
        else:
            full += 1
        fig.update(desc)
        rows = _meaning_rows(manifest, (meanings or {}).get(ref)) if not slim else []
        if rows:
            fig["meaning"] = rows
        if not slim and prev is not None:
            same = _same(prev, fig)
            if same:
                fig["same_as_prev"] = same
        # 单图体积：先省系列名，再省轴的范围
        for drop in ("meaning", "series", "ranges"):
            if _chars(fig) <= MAX_FIGURE_CHARS:
                break
            if drop == "meaning":
                fig.pop("meaning", None)
            elif drop == "series":
                fig.pop("series", None)
                fig.pop("series_more", None)
            else:
                for a in fig.get("axes") or []:
                    for k in ("xlim", "ylim"):
                        a.pop(k, None)
        figures.append(fig)
        if not slim:
            prev = fig
    out = {**digest, "figures": figures}
    if elided:
        out["elided"] = elided
    # 整份超了：从后往前把完整描述降成外框 + 轴标题
    i = len(figures) - 1
    while _chars(out) > MAX_DIGEST_CHARS and i >= 0:
        f = figures[i]
        if "legend" in f:
            keep = {
                k: v
                for k, v in f.items()
                if k
                in (
                    "ref",
                    "file",
                    "box_mm",
                    "size_mm",
                    "in_scope",
                    "measured",
                    "cell",
                    "rotated",
                    "raster",
                    "frozen",
                )
            }
            titles = [
                {k: v for k, v in a.items() if k.endswith("_title")} for a in f.get("axes") or []
            ]
            if any(titles):
                keep["axes"] = [t for t in titles if t]
            figures[i] = keep
            elided += 1
            out["elided"] = elided
        i -= 1
    return out
