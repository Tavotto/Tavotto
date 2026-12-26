"""出版规范预检 —— 规则来自 profile，判据来自 manifest 与版面几何。

**输入是一份规范化的 figure spec**（见 `SPEC_DOC`），不是画布文档、也不是
manifest 本身。这样同一套规则能同时服务两条入口：

  * Codex 的 MCP server（`tavotto_preflight`）：一张图 = 一个 panel、scale=1、
    page 就是 manifest 的 size_mm；
  * Tavotto 画布（`web/src/lib/preflight.ts`）：多面板拼版，每个 panel 带自己
    的 scale（摆放宽度 / 原生宽度）。

TS 侧是同一套规则的第二个求值器（浏览器里跑不了 Python），两侧的判据靠
`tests/golden/preflight_vectors.json` 对齐：**pytest 与 vitest 各跑一遍同一份
向量**，改任一侧必须让两边同时绿。规则常量本身只有一份（profile JSON）。

字号一律按**最终物理尺寸**判：manifest 里的 fontsize 是脚本坐标系里的 pt，
面板被缩到 60% 摆上版面时，读者拿尺子量到的是 fontsize × scale。只看原始
fontsize 会让「缩一缩就放行」成为常态，而那正是投稿被拒的头号原因。
"""

from __future__ import annotations

import math
import re
from decimal import ROUND_HALF_UP, Decimal

from .. import glyphplan
from . import interference as interference_mod, profiles as profiles_mod
from .check_catalog import SMALL_FORMAT_WIDTH_MM

SPEC_DOC = """
figure spec（两侧同源的规范化输入）：

{
  "page":   {"w_mm": float, "h_mm": float, "margin_mm": float},
  "panels": [{
     "id": str, "name": str, "kind": "pdf"|"raster",
     "rect_mm": [x, y, w, h],        # 页面落位（MCP 单图 = [0,0,w,h]）
     "scale": float,                 # 最终尺寸 / 原生尺寸，字号线宽都乘它
     "manifest": {...}|null,         # 引擎 manifest（矢量面板才有）
     "px_w": int|null,               # 位图源的像素宽
     "raster_kind": {"status": "line_art"|"photo"|"combination"|"unknown",
                     "basis": "user"|"auto"}|null,  # 位图的图类（ADR 0227；缺席 / 形状不对 = unknown，按今天判）
     "figure_rect_mm": [x, y, w, h], # 整张图（未裁剪）在页面上的矩形；缺席 = 与 rect_mm 相同（没有裁剪）
     "transformed": bool,            # 面板旋转 / 翻转过：分数坐标落不到页面上，缺席 = false
     "missing": bool, "stale": bool,
     "render_error": str|null,
     "unapplied_overrides": int,
     "manifest_borrowed": bool,      # manifest 不是这张面板自己那份渲染（显示回退借来的，ADR 0017；缺席 = false）
     "hidden": bool
  }],
  "texts":   [{"id": str, "text": str, "size_pt": float, "bold": bool,
               "font_family": str,      # 生效的族（没设过 = 默认族，不是空串）
               "interpretation": str,   # 科学文本解释档（没设过 = auto，不是空串）
               "text_format": str,      # 文字写法（缺席 = 旧标记；"latex" = ADR 0152）
               "math_errors": [{"src": str, "why": str}],  # 已知排不出来的公式（缺席 = 无）
               "source_font_missing": {"family": str, "reason": str},  # 原图字体此刻用不了（缺席 = 能用 / 没有）
               "source_font_in_use": bool,  # 文字由原图字体（本机用户脸）排：批准字体的覆盖表不适用，字形缺失以导出的 glyph_missing 为准
               "rect_mm": [x,y,w,h], "hidden": bool}],
  "objects": [{"id": str, "type": str, "rect_mm": [x,y,w,h], "hidden": bool,
               "stroke_pt": float}]   # 只有画得出描边的箭头 / 形状 / 路径才带（缺席 = 没有描边，ADR 0208）
}
"""

#: 页面/几何比较的容差（mm）。比 0.05 更小会被浮点噪音刷屏。
EPS_MM = 0.05

#: 「元素超出图幅」的容差（**图自身的 mm**，不乘面板缩放；与 TS 侧同名同值）。
#: manifest 的 bbox 是 `get_window_extent` 那类**布局框**，不是墨迹。教程
#: Fig1_kinetics 实测：x 轴标题框超出底边 2.45 mm、墨迹 2.33 mm（descender 留白
#: 0.12 mm）；y 轴标题框只超出左边 0.56 mm，墨迹却有 0.85 mm——字母顶端真的被裁
#: 掉了（放大 PDF 可见）。所以容差只能吸收布局框自己的抖动（descender 留白、
#: 坐标取整），不能大到把 0.56 mm 这种真裁切放过去：取 0.3 mm。零厚度元素的
#: 4 px 最小命中厚度（120 dpi 下每边 0.42 mm）会越过它——但那种元素恰好压在
#: 图幅边线上的情况极少，而漏报一条真裁切的代价是一张缺了轴标题的成图。
FIGURE_CLIP_EPS_MM = 0.3

#: 超出图幅不查的角色：`figure` 的 bbox 按定义就是 [0,0,1,1]；`ticks` 是整组刻度
#: 文字的并集，探出去的那一条会以自己的 `ticklabel` 身份被报出来（可定位到
#: 单条），整组再报一次只是同一件事说两遍。
_CLIP_SKIP_ROLES = ("figure", "ticks")

_CJK = re.compile("[⺀-⻿぀-ヿ㐀-䶿一-鿿豈-﫿＀-￯]")

#: 带 fontsize 的角色 → text_weight_policy 的键
_TEXT_ROLES = (
    "text",
    "title",
    "axis_label",
    "legend_text",
    "ticklabel",
    "ticks",
    "legend",
    "colorbar",
)

#: 判定「这条曲线是拟合线」的标签特征（只用于 suggestion，判错也不阻断）
_FIT_WORDS = re.compile(r"fit|拟合|regression|回归|trend|linear", re.I)


def has_cjk(text: object) -> bool:
    return isinstance(text, str) and bool(_CJK.search(text))


def _num(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _num_or(value: object, default: float) -> float:
    """取数值，**显式的 0 也算数**；只有真的没给（或不是数）才用 default。

    这一条不许退回 `_num(x) or default` 的写法。Python 的真值判断分不清
    「没表态」与「明确设成 0」，而期刊覆盖里 0 恰恰是有意义的值：
    `widths_mm.tolerance_mm = 0` 是「页宽必须精确等于规范值」、
    `absolute_min_font_size_pt = 0` 是「不设绝对字号下限」。用 `or` 的话
    这两条都会被悄悄换回我们的默认值，而 `web/src/lib/preflight.ts` 那份
    求值器用的是 `??`、忠实执行 0——同一份 spec 在 MCP 与画布两条链路上
    于是给出相反的合规结论，且更危险的方向是 Python 一侧**偷偷放宽**了检查。
    """
    got = _num(value)
    return default if got is None else got


def _field(element: dict, prop: str):
    for f in element.get("editable") or []:
        if f.get("prop") == prop:
            return f.get("value")
    return None


def _fp_part(element: dict) -> dict | None:
    """元素 `data_fingerprint` 里唯一的那一份数据（曲线 `xy` / 散点 `offsets`）；状态不是 ok、缺席、多份都回 None。"""
    fp = element.get("data_fingerprint")
    if not isinstance(fp, dict) or fp.get("status") != "ok":
        return None
    parts = fp.get("parts")
    if not isinstance(parts, dict) or len(parts) != 1:
        return None
    part = next(iter(parts.values()))
    return part if isinstance(part, dict) else None


def _scatter_marks_line(line: dict, scatter: dict) -> bool:
    """这个散点系列是不是这条曲线的 marker：数据点单独画成了一个散点集合（数据出图的「点 + 折线」就是这样画的）。

    三条同时成立才算：散点画得出来（`visible` 不为假、`alpha` 不为 0）；散点的填充色与曲线同色（颜色写成文字才比，逐点着色不比）；
    散点与曲线是同一批数据——指纹的摘要相同，或有限坐标数相同（曲线遇缺失值会断开，摘要里留着 NaN 行，散点没有那几行）。
    指纹缺席 / 状态不是 ok = 判不了，不算 marker（保持原来的结论，不替它判过）。
    """
    if _field(scatter, "visible") is False:
        return False
    alpha = _num(_field(scatter, "alpha"))
    if alpha is not None and alpha <= 0:
        return False
    line_color, dot_color = _field(line, "color"), _field(scatter, "facecolor")
    if not (isinstance(line_color, str) and isinstance(dot_color, str) and line_color):
        return False
    if line_color.strip().lower() != dot_color.strip().lower():
        return False
    a, b = _fp_part(line), _fp_part(scatter)
    if a is None or b is None:
        return False
    if a.get("sha256") and a.get("sha256") == b.get("sha256"):
        return True
    finite = a.get("finite")
    return (
        isinstance(finite, int)
        and not isinstance(finite, bool)
        and finite > 0
        and finite == b.get("finite")
    )


def _axes_of(gid: str) -> str:
    """元素 gid → 它所属的 axes 前缀（figure 级元素回空串）。"""
    return gid.split(".", 1)[0] if gid.startswith("axes_") else ""


def _r2(value: float | None) -> float | None:
    return None if value is None else round(float(value) + 0.0, 2)


class _Sink:
    """检查结果收集器：按 check_id 聚合，等级从 profile 取。"""

    def __init__(self, profile: dict) -> None:
        self.profile = profile
        self._items: dict[str, dict] = {}
        self._order: list[str] = []
        #: check_id → 目前见过的最糟排名（见 `add` 的说明）
        self._worst: dict[str, float] = {}

    def add(
        self,
        check_id: str,
        text: str,
        *,
        message: tuple[str, dict],
        object_ids=(),
        gids=(),
        detail: dict | None = None,
        worse: float | None = None,
        severity: str | None = None,
    ) -> None:
        """一条检查项一个条目，命中的对象累积进 object_ids/gids。

        `message` 是这条问题的**可翻译描述符** `(key, params)`（issue #30）：
        宿主界面（MCP 画布 / Codex webview）按自己的 locale 用
        `errors:preflight.<key>` 渲染，`text` 只是没有那份文案表时的回退。
        key 与 params 必须与 `web/src/lib/preflight.ts` 同名调用**逐字对齐**
        ——golden vectors 连它们一起比（两个求值器只允许有一种说法）。

        **文案与 detail 必须来自同一次命中**（与 `web/src/lib/preflight.ts`
        的 `Sink` 逐条同源）：旧实现保留第一条文案却让 detail 被最后一条无
        条件覆盖，8.1pt 与 8.4pt 先后命中 `font-too-small` 时，文案说 8.1、
        `effective_pt` 却是 8.4，写进 proof 的留档自相矛盾。

        * 带 `worse`（越大越糟的量化排名）：**最糟的那次**同时决定文案与
          detail，其余只贡献 object_ids/gids；
        * 不带 `worse`（family / cmap / 文本这类没法比大小的）：第一次命中
          说了算——与保留第一条文案一致，至少永远自洽。
        """
        item = self._items.get(check_id)
        fresh = item is None
        if item is None:
            item = {
                "id": check_id,
                "severity": severity or profiles_mod.severity_of(self.profile, check_id),
                "text": text,
                "message": {"key": message[0], "params": message[1]},
                "object_ids": [],
                "gids": [],
                "detail": {},
            }
            self._items[check_id] = item
            self._order.append(check_id)
        for oid in object_ids:
            if oid not in item["object_ids"]:
                item["object_ids"].append(oid)
        for gid in gids:
            if gid not in item["gids"]:
                item["gids"].append(gid)
        prev = self._worst.get(check_id)
        ranked = worse is not None
        better = ranked and (prev is None or worse > prev)
        if better:
            self._worst[check_id] = worse
        if not (fresh or better):
            return
        item["text"] = text
        item["message"] = {"key": message[0], "params": message[1]}
        if detail:
            item["detail"] = {**item["detail"], **detail}

    def result(self) -> list[dict]:
        return [self._items[k] for k in self._order]


# ------------------------------ 各组检查 ------------------------------------
def judged_page_columns(profile: dict) -> list[dict]:
    """页宽判据认的栏位（`page-width` 的合格范围由它们划定）：exact（等于）与 max（上限），
    有 `width_mm`；typical / range 不参与。每项带 `qualifier`（缺省补 exact）。
    与前端 `judgedPageColumns` 同一口径；预检与 MCP 的栏位选择都读这一份，不许各写筛选条件。"""
    return [
        {**c, "qualifier": c.get("qualifier", "exact")}
        for c in profiles_mod.derive_page_columns(profile)
        if _num(c.get("width_mm")) is not None and c.get("qualifier", "exact") in ("exact", "max")
    ]


def page_height_cap(profile: dict, width_mm: float) -> tuple[str, float] | None:
    """这块画布的高度上限 → (规则路径, mm)；没规定 = None（ADR 0218 第 4 期）。

    期刊分大小开本时，数据里不知道它是哪种，按画布宽度认：等于小开本栏宽用小开本的上限，否则用大开本的；
    几条都管得着时取最宽松的一条（宁可少报）。与前端 `pageHeightCap` 同一口径。"""
    widths = profile.get("widths_mm") or {}
    tol = _num_or(widths.get("tolerance_mm"), 0.5)
    small = abs(width_mm - SMALL_FORMAT_WIDTH_MM) <= tol
    best: tuple[str, float] | None = None
    for path in ("max_height_mm", "max_height_small_mm" if small else "max_height_large_mm"):
        cap = _num(profile.get(path))
        if cap and cap > 0 and (best is None or cap > best[1]):
            best = (path, cap)
    return best


def height_tolerance(profile: dict) -> float:
    """高度上限的容差（mm），同页宽。"""
    return _num_or((profile.get("widths_mm") or {}).get("tolerance_mm"), 0.5)


def over_height_cap(cap: float, height_mm: float, profile: dict) -> bool:
    """超过高度上限没有。预检、投稿核对与一键排版共用同一容差。"""
    return height_mm > cap + height_tolerance(profile)


def width_tolerance(profile: dict) -> float:
    return _num_or((profile.get("widths_mm") or {}).get("tolerance_mm"), 0.5)


def page_width_matches(profile: dict, width_mm: float) -> bool:
    """页宽是否落在规范的栏位里（没写栏位 = 是）。不在就由 `page-width` 报。"""
    tol = width_tolerance(profile)
    columns = judged_page_columns(profile)
    return not columns or any(
        abs(width_mm - float(c["width_mm"])) <= tol
        if c["qualifier"] == "exact"
        else width_mm <= float(c["width_mm"]) + tol
        for c in columns
    )


def width_floor(profile: dict) -> float | None:
    """导出图的最小宽度（mm）；没规定 = None（ADR 0218 第 4 期）。"""
    floor = _num(profile.get("min_width_mm"))
    return floor if floor and floor > 0 else None


def below_width_floor(profile: dict, width_mm: float) -> bool:
    tol = width_tolerance(profile)
    floor = width_floor(profile)
    return floor is not None and width_mm < floor - tol


def reports_width_floor(profile: dict, page_w_mm: float, width_mm: float) -> bool:
    """该不该报「图宽小于下限」，预检与投稿核对同一口径：窄于下限，且页宽那条没报、
    这个宽度也不是期刊任何一个栏宽（单栏图本来合规，不拿文件下限否掉它）。前端 `reportsWidthFloor`。"""
    if not below_width_floor(profile, width_mm) or not page_width_matches(profile, page_w_mm):
        return False
    tol = width_tolerance(profile)
    return not any(
        _num(c.get("width_mm")) is not None and abs(width_mm - float(c["width_mm"])) <= tol
        for c in profiles_mod.derive_page_columns(profile)
    )


#: 画布上 Tavotto 自己的子图编号（`(a)` 形，大小写都认）。与 `layoutarrangeapply._SUB_LABEL` / 前端 `isSubLabel` 同一判据
SUB_LABEL_TEXT = re.compile(r"^\([a-z]\)$", re.I)
#: 期刊没写时的编号写法（小写、加粗）
_PANEL_LABEL_DEFAULT = {"case": "lower", "bold": True}


def panel_label_rule(profile: dict, key: str) -> tuple[object, bool] | None:
    """期刊对编号 `case` / `bold` 的要求 → `(值, 是否只是建议)`；没写 = None（ADR 0218 第 4 期）。"""
    for suffix, advised in (("", False), ("_advised", True)):
        value = profile.get(f"panel_label_{key}{suffix}")
        if value in ("lower", "upper") if key == "case" else isinstance(value, bool):
            return value, advised
    return None


def panel_label_writing(profile: dict) -> dict:
    """新编号怎么写：`{case, bold}`。**写法的唯一出处**（生成、检查、一键改都读它；前端 `panelLabelWriting`）。"""
    out = dict(_PANEL_LABEL_DEFAULT)
    for key in out:
        rule = panel_label_rule(profile, key)
        if rule:
            out[key] = rule[0]
    return out


def panel_label_text(index: int, profile: dict) -> str:
    upper = panel_label_writing(profile)["case"] == "upper"
    return f"({chr((65 if upper else 97) + index)})"


def panel_label_mismatch(profile: dict, text: str, bold: bool) -> list[str]:
    """这一个编号哪几样和期刊写的不一样（`case` / `bold`）；不是编号 / 期刊没写 = 空。"""
    stripped = str(text or "").strip()
    if not SUB_LABEL_TEXT.match(stripped):
        return []
    bad = []
    case = panel_label_rule(profile, "case")
    if case and stripped[1].isupper() != (case[0] == "upper"):
        bad.append("case")
    weight = panel_label_rule(profile, "bold")
    if weight and bool(bold) != weight[0]:
        bad.append("bold")
    return bad


#: 不一致的那几样 → 文案 key（键写全，不拼串：i18n 死键门禁按字面量认）
_PANEL_LABEL_MESSAGES = {
    ("upper", "", ""): "panelLabelUpper",
    ("lower", "", ""): "panelLabelLower",
    ("", "bold", ""): "panelLabelBold",
    ("", "regular", ""): "panelLabelRegular",
    ("upper", "bold", ""): "panelLabelUpperBold",
    ("upper", "regular", ""): "panelLabelUpperRegular",
    ("lower", "bold", ""): "panelLabelLowerBold",
    ("lower", "regular", ""): "panelLabelLowerRegular",
    ("upper", "", "advised"): "panelLabelUpperAdvised",
    ("lower", "", "advised"): "panelLabelLowerAdvised",
    ("", "bold", "advised"): "panelLabelBoldAdvised",
    ("", "regular", "advised"): "panelLabelRegularAdvised",
    ("upper", "bold", "advised"): "panelLabelUpperBoldAdvised",
    ("upper", "regular", "advised"): "panelLabelUpperRegularAdvised",
    ("lower", "bold", "advised"): "panelLabelLowerBoldAdvised",
    ("lower", "regular", "advised"): "panelLabelLowerRegularAdvised",
    # 一样是要求、一样是建议：不说「要求」也不说「建议」
    ("upper", "bold", "mixed"): "panelLabelUpperBoldMixed",
    ("upper", "regular", "mixed"): "panelLabelUpperRegularMixed",
    ("lower", "bold", "mixed"): "panelLabelLowerBoldMixed",
    ("lower", "regular", "mixed"): "panelLabelLowerRegularMixed",
}


def _check_panel_labels(spec: dict, profile: dict, sink: _Sink) -> None:
    """整张画布的编号写法只出一条（挂在第一个不一致的编号上）；从不说「符合」。"""
    hits = []
    for t in spec.get("texts") or []:
        if t.get("hidden"):
            continue
        bad = panel_label_mismatch(profile, t.get("text"), t.get("bold"))
        if bad:
            hits.append((t, bad))
    if not hits:
        return
    keys = [k for k in ("case", "bold") if any(k in bad for _, bad in hits)]
    rules = {k: panel_label_rule(profile, k) for k in keys}
    advised = {rules[k][1] for k in keys}
    mode = "mixed" if len(advised) > 1 else ("advised" if True in advised else "")
    case = rules["case"][0] if "case" in rules else ""
    weight = ("bold" if rules["bold"][0] else "regular") if "bold" in rules else ""
    first = next((t for t, bad in hits if "case" in bad), hits[0][0])
    current = want = ""
    if case:
        current = str(first.get("text")).strip()
        want = current.upper() if case == "upper" else current.lower()
    sink.add(
        "panel-label-style",
        "子图编号写法与期刊不一致",
        message=(_PANEL_LABEL_MESSAGES[(case, weight, mode)], {"current": current, "want": want}),
        object_ids=[first.get("id", "")],
        detail={
            "label_ids": [t.get("id", "") for t, _ in hits],
            "rule_paths": [f"panel_label_{k}{'_advised' if rules[k][1] else ''}" for k in keys],
        },
        severity="suggestion" if mode == "advised" else None,
    )


def _check_width_floor(page: dict, profile: dict, sink: _Sink) -> None:
    # 与最大图高同一口径：单图画布 / 原图导出按图本身的导出宽度，问题挂在它身上
    figure = page.get("figure") or {}
    w = _num_or((figure or page).get("w_mm"), 0.0)
    if w <= 0 or not reports_width_floor(profile, _num_or(page.get("w_mm"), 0.0), w):
        return
    floor = width_floor(profile)
    advised = profiles_mod.severity_of(profile, "page-width-min") == "suggestion"
    sink.add(
        "page-width-min",
        f"图宽 {w:g}mm 小于{'期刊建议' if advised else '期刊要求'}的最小宽度 {floor:g}mm",
        message=(
            "pageWidthMinAdvised" if advised else "pageWidthMin",
            {"actual": f"{w:g}", "min": f"{floor:g}"},
        ),
        object_ids=[figure["id"]] if figure.get("id") else [],
        detail={"page_w_mm": _r2(w), "min_mm": floor, "rule_path": "min_width_mm"},
    )


def _check_page_height(page: dict, profile: dict, sink: _Sink) -> None:
    # 单图画布 / 原图导出：导出的就是那张图，按它的导出尺寸判、挂在它身上（`page.figure`，前端给）
    figure = page.get("figure") or {}
    w = _num_or((figure or page).get("w_mm"), 0.0)
    h = _num_or((figure or page).get("h_mm"), 0.0)
    found = page_height_cap(profile, w)
    if found is None or not over_height_cap(found[1], h, profile):
        return
    path, cap = found
    # 期刊只是建议时不说「规范允许」
    advised = profiles_mod.severity_of(profile, "page-height") == "suggestion"
    sink.add(
        "page-height",
        f"图高 {h:g}mm 超过{'期刊建议' if advised else '规范允许'}的最大高度 {cap:g}mm",
        message=(
            "pageHeightAdvised" if advised else "pageHeightMax",
            {"actual": f"{h:g}", "max": f"{cap:g}"},
        ),
        object_ids=[figure["id"]] if figure.get("id") else [],
        detail={"page_h_mm": _r2(h), "max_mm": cap, "rule_path": path},
    )


def _check_page(spec: dict, profile: dict, sink: _Sink) -> None:
    page = spec.get("page") or {}
    w = _num_or(page.get("w_mm"), 0.0)
    h = _num_or(page.get("h_mm"), 0.0)
    widths = profile.get("widths_mm") or {}
    single, double = _num(widths.get("single")), _num(widths.get("double"))

    # 栏位只有一种读法：`page_columns`（期刊自有栏位），没写就由 widths_mm 派生单栏 / 双栏。
    def _q(c: dict) -> str:
        return c.get("qualifier", "exact")

    columns = judged_page_columns(profile)
    all_cols = columns
    maxes = [c for c in all_cols if _q(c) == "max"]
    if not page_width_matches(profile, w):
        # detail.columns 里 exact 栏位保持 {id, width_mm}（缺省即 exact），非 exact 的带 qualifier
        col_detail = [
            {"id": c["id"], "width_mm": float(c["width_mm"])}
            if _q(c) == "exact"
            else {"id": c["id"], "width_mm": float(c["width_mm"]), "qualifier": _q(c)}
            for c in columns
        ]
        if maxes:
            cap = max(float(c["width_mm"]) for c in maxes)
            message = ("pageWidthMax", {"actual": f"{w:g}", "max": f"{cap:g}"})
            text = f"页面宽 {w:g}mm 超过规范允许的最大宽度 {cap:g}mm"
        else:
            want = "/".join(f"{float(c['width_mm']):g}" for c in columns)
            zh = " / ".join(f"{c['label']['zh']} {float(c['width_mm']):g}" for c in columns)
            both = " / ".join(
                f"{c['label']['zh']} ({c['label']['en']}) {float(c['width_mm']):g}" for c in columns
            )
            text = f"页面宽 {w:g}mm 不是规范里的栏宽（{zh} mm）"
            message = ("pageWidth", {"actual": f"{w:g}", "want": want, "columns": both})
        sink.add(
            "page-width",
            text,
            message=message,
            detail={
                "page_w_mm": _r2(w),
                "single_mm": single,
                "double_mm": double,
                "column": None,
                "columns": col_detail,
            },
        )

    _check_width_floor(page, profile, sink)
    _check_page_height(page, profile, sink)

    ratios = profile.get("allowed_aspect_ratios") or []
    if ratios and w > 0 and h > 0:
        tol_r = _num_or(profile.get("aspect_tolerance"), 0.04)
        actual = w / h
        best = None
        for r in ratios:
            rw, rh = _num(r.get("w")), _num(r.get("h"))
            if not rw or not rh:
                continue
            target = rw / rh
            rel = abs(actual - target) / target
            if best is None or rel < best[1]:
                best = (r.get("id", f"{rw:g}:{rh:g}"), rel)
            if rel <= tol_r:
                best = (r.get("id", ""), 0.0)
                break
        if best is not None and best[1] > tol_r:
            allowed = "、".join(str(r.get("id")) for r in ratios)
            sink.add(
                "page-aspect",
                f"页面比例 {actual:.3f}（{w:g}×{h:g}mm）不在规范允许的 {allowed} 之内",
                message=(
                    "pageAspect",
                    {"ratio": f"{actual:.3f}", "w": f"{w:g}", "h": f"{h:g}", "allowed": allowed},
                ),
                detail={"aspect": _r2(actual), "closest": best[0]},
            )


def _check_panel_state(panel: dict, sink: _Sink) -> None:
    pid = panel.get("id", "")
    if panel.get("missing"):
        sink.add(
            "missing-asset",
            "面板引用的素材文件不在当前图库中，导出会失败或出空白",
            message=("missingAsset", {}),
            object_ids=[pid],
        )
    if panel.get("render_error"):
        sink.add(
            "render-error",
            "面板最近一次渲染失败，导出前请先修复",
            message=("renderError", {}),
            object_ids=[pid],
            detail={"error": str(panel["render_error"])[:200]},
        )
    if panel.get("stale"):
        sink.add(
            "stale-render",
            "面板的脚本已更新但尚未重建，导出的会是旧图",
            message=("staleRender", {}),
            object_ids=[pid],
        )
    n = int(panel.get("unapplied_overrides") or 0)
    if n > 0:
        sink.add(
            "unapplied-override",
            f"面板有 {n} 条图内修改尚未应用到渲染上，成图会与画布不一致",
            message=("unappliedOverride", {"count": n}),
            object_ids=[pid],
            detail={"count": n},
            worse=n,
        )


#: 图类取值闭集与它在规范里的下限键（ADR 0227）。严格同源对：`preflight.ts` 的 `RASTER_KIND_FLOOR_KEYS`。
RASTER_KIND_FLOOR_KEYS = {
    "line_art": "min_raster_dpi_line_art",
    "photo": "min_raster_dpi_photo",
    "combination": "min_raster_dpi_combination",
}


def _panel_raster_kind(panel: dict) -> tuple[str, str] | None:
    """面板的位图图类 `(status, basis)`；缺席、形状不对、取值在闭集外、`unknown` 一律 None（按今天判）。"""
    fact = panel.get("raster_kind")
    if not isinstance(fact, dict):
        return None
    status, basis = fact.get("status"), fact.get("basis")
    if status not in RASTER_KIND_FLOOR_KEYS or basis not in ("user", "auto"):
        return None
    return status, basis


def _check_panel_raster(panel: dict, profile: dict, sink: _Sink) -> None:
    pid = panel.get("id", "")
    rect = panel.get("rect_mm") or [0, 0, 0, 0]
    w_mm = _num_or(rect[2], 0.0)
    px_w = panel.get("px_w")
    min_dpi = _num_or(profile.get("min_raster_dpi"), 300)
    # 图类（ADR 0227 §四）：用户确认了的，按该类下限判（没有就还是 min_raster_dpi）；只是自动识别的，
    # 判据与今天逐字相同，仅当「看起来是线条图」且低于线条图下限时多一条建议级提示
    kind = _panel_raster_kind(panel)
    kind_floor = (
        _num(profile.get(RASTER_KIND_FLOOR_KEYS[kind[0]])) or 0.0 if kind is not None else 0.0
    )
    # 阈值是哪条规则路径定的：只有按图类的那条才写进 detail（缺席 = `min_raster_dpi`），出处卡据此只引那一条
    rule_path = None
    if kind is not None and kind[1] == "user" and kind_floor > 0:
        min_dpi = kind_floor
        rule_path = RASTER_KIND_FLOOR_KEYS[kind[0]]
    if px_w and w_mm > 0:
        dpi = float(px_w) / (w_mm / 25.4)
        if dpi < min_dpi:
            sink.add(
                "raster-dpi",
                f"位图面板的等效分辨率 {dpi:.0f}dpi 低于规范的 {min_dpi:g}dpi",
                # JS 的 toFixed(0) 半数进位，Python 的 :.0f 半数取偶：
                # 190.5dpi 会一边说 191、一边说 190。params 必须逐字对齐，
                # 显示格式跟 JS 走（+0.5 截断 = 正数的半数进位）。
                message=("rasterDpi", {"dpi": str(int(dpi + 0.5)), "min": f"{min_dpi:g}"}),
                object_ids=[pid],
                detail={
                    "dpi": _r2(dpi),
                    "min_dpi": min_dpi,
                    **({"rule_path": rule_path} if rule_path else {}),
                },
                worse=-dpi,
            )
        elif kind is not None and kind[0] == "line_art" and kind[1] == "auto" and dpi < kind_floor:
            sink.add(
                "raster-dpi-kind-hint",
                f"这张位图看起来是线条图，等效分辨率 {dpi:.0f}dpi 低于线条图的 {kind_floor:g}dpi",
                message=(
                    "rasterDpiKindHint",
                    {"dpi": str(int(dpi + 0.5)), "min": f"{kind_floor:g}"},
                ),
                object_ids=[pid],
                detail={"dpi": _r2(dpi), "min_dpi": kind_floor},
                worse=-dpi,
            )
    # 外部位图内部的文字字号无法可靠判定：如实报 not_verifiable，绝不假装通过
    sink.add(
        "raster-text-not-verifiable",
        "位图面板内部的文字字号无法自动核验（没有矢量文字层），请人工确认其最终字号大于规范下限",
        message=("rasterTextNotVerifiable", {}),
        object_ids=[pid],
    )


def _hidden_legends(manifest: dict) -> set[str]:
    """被整体藏起来的图例的 gid。

    图例条目（`legend_text`，含标题）的 `visible` 是**条目自己**的可见性，图例整体
    `set_visible(False)` 时它们仍报 True——「这段字画没画出来」要回到图例本体上问。
    """
    return {
        str(el.get("gid", ""))
        for el in manifest.get("elements") or []
        if el.get("role") == "legend" and _field(el, "visible") is False
    }


def _is_drawn(el: dict, hidden_legends: set[str]) -> bool:
    """这个元素此刻画出来了吗——预检里所有「只量画出来的东西」共用的唯一判据。

    `visible` 不是 False，且（图例条目）所在的图例没有被整体藏起来。
    """
    if _field(el, "visible") is False:
        return False
    if el.get("role") == "legend_text":
        return str(el.get("gid", "")).rpartition(".")[0] not in hidden_legends
    return True


def legend_entry_sizes(manifest: dict) -> dict[str, list[float]]:
    """图例 gid → 它里面**画出来的条目文字**的字号（脚本值，不乘缩放）。

    `legend-font-size` 量的是这个，不是图例的 `fontsize` 设置器；按规范修图
    （`specfix`）也从这里取数，免得「判的」与「改的」不是同一个量。标题
    （`.title`）不在内——它是单独一个文字元素，由字号三条规则按自己的 gid 报。
    """
    hidden = _hidden_legends(manifest)
    out: dict[str, list[float]] = {}
    for el in manifest.get("elements") or []:
        if el.get("role") != "legend_text" or not _is_drawn(el, hidden):
            continue
        parent, _, leaf = str(el.get("gid", "")).rpartition(".")
        size = _num(_field(el, "fontsize"))
        if leaf.startswith("texts_") and size is not None:
            out.setdefault(parent, []).append(size)
    return out


def _iter_font_elements(manifest: dict, hidden_legends: set[str]):
    """(element, fontsize) —— 一切**画出来的文字元素**的字号。

    只量字真正画在图上的元素。容器上的字号设置器（图例的 `fontsize` /
    `title_fontsize`、色条的 `tick_fontsize`）不量：它们画出来的字已经由
    `legend_text`（含图例标题）与 `ticks` 元素各自带着真实字号报过一遍，再量一次
    是同一段字报两次；而设置器的值与画出来的字会分叉（逐条改好图例项后
    `_fontsize` 不动），那样的提醒用户永远消不掉。
    """
    for el in manifest.get("elements") or []:
        if el.get("role") == "legend" or not _is_drawn(el, hidden_legends):
            continue
        size = _num(_field(el, "fontsize"))
        if size is not None:
            yield el, size


def _font_advice(profile: dict) -> tuple[dict | None, dict | None]:
    """期刊说明的字号建议（`advisories`，只产生 suggestion 级提示，不是判据）。"""
    body = script = None
    for a in profile.get("advisories") or []:
        if not isinstance(a, dict) or a.get("check") != "font-size-recommended":
            continue
        if a.get("role") == "body_min" and body is None:
            body = a
        elif a.get("role") == "script_min" and script is None:
            script = a
    return body, script


def _advise_font(profile: dict, eff: float, sink: _Sink, ids: dict, detail_eff: float) -> None:
    """有效字号低于参考记录的比较值时给 suggestion，并保留原话。

    该比较值由旧字段派生，不证明原文规定了下限；上下标求值器也无法区分。
    """
    body, script = _font_advice(profile)
    lead = body or script
    if lead is None:
        return
    thr = float(lead["value_pt"])
    if not eff < thr - profiles_mod.FONT_FLOOR_TOL_PT:
        return
    journal = lead["journal"]
    quote = " … ".join(a["quote"] for a in (body, script) if a)
    if body and script:
        key = "fontSizeAdvisedBoth"
        text = (
            f"{journal} 的参考记录列出 {body['value_pt']:g} pt（正文）、"
            f"{script['value_pt']:g} pt（上下标）；这些数值不一定是期刊规定的下限，"
            "投稿前检查以正文数值比较，未区分文字类型"
        )
    elif body:
        key = "fontSizeAdvisedBody"
        text = (
            f"{journal} 的参考记录以 {body['value_pt']:g} pt 作为正文比较值；"
            "该数值不一定是期刊规定的下限，投稿前检查未区分文字类型"
        )
    else:
        key = "fontSizeAdvisedScript"
        text = (
            f"{journal} 的参考记录以 {script['value_pt']:g} pt 作为上下标比较值；"
            "该数值不一定是期刊规定的下限，投稿前检查未区分文字类型"
        )
    params = {
        "journal": journal,
        "body": f"{body['value_pt']:g}" if body else "",
        "script": f"{script['value_pt']:g}" if script else "",
        "quote": quote,
    }
    sink.add(
        "font-size-recommended",
        f"{text}（原文：{quote}）",
        message=(key, params),
        detail={
            "effective_pt": _r2(detail_eff),
            "body_min_pt": float(body["value_pt"]) if body else None,
            "script_min_pt": float(script["value_pt"]) if script else None,
        },
        worse=-eff,
        **ids,
    )


def _sans_advice(profile: dict) -> dict | None:
    """期刊要求无衬线字体的提示（`advisories` 里 `font-family-serif`，只产生 suggestion 级提示，不是判据）。"""
    for a in profile.get("advisories") or []:
        if isinstance(a, dict) and a.get("check") == "font-family-serif":
            return a
    return None


def _add_serif_advice(
    advice: dict, family: str, sink: _Sink, ids: dict, *, canvas: bool = False
) -> None:
    """图里用了衬线字体而期刊要求无衬线：suggestion，引用期刊原文。"""
    journal, quote = advice["journal"], advice["quote"]
    text = (
        f"{'画布文字' if canvas else '图内文字'}用的是衬线字体 {family}；"
        f"{journal} 的作者指南要求无衬线字体（原文：{quote}）"
    )
    sink.add(
        "font-family-serif",
        text,
        message=(
            "textFontFamilySerifAdvised" if canvas else "fontFamilySerifAdvised",
            {"family": family, "journal": journal, "quote": quote},
        ),
        detail={"family": family},
        **ids,
    )


def _check_panel_fonts(panel: dict, profile: dict, sink: _Sink) -> None:
    manifest = panel.get("manifest")
    if not isinstance(manifest, dict):
        return
    pid = panel.get("id", "")
    scale = _num_or(panel.get("scale"), 1.0)
    strict = _num_or(
        profile.get("min_effective_font_size_pt"), profiles_mod.FALLBACK_MIN_FONT_SIZE_PT
    )
    floor = _num_or(
        profile.get("absolute_min_font_size_pt"), profiles_mod.FALLBACK_MIN_FONT_SIZE_PT
    )
    biggest = _num_or(profile.get("max_font_size_pt"), 72.0)
    fam = profile.get("font_family") or {}
    accepted = {str(x).lower() for x in (fam.get("latin_accepted") or [])}
    flagged = {str(x).lower() for x in (fam.get("latin_substitutes_flagged") or [])}
    cjk = profile.get("cjk_fallback") or {}
    cjk_ok = {str(x).lower() for x in (cjk.get("accepted") or [])}
    weights = profile.get("text_weight_policy") or {}

    sans = _sans_advice(profile)
    serif_gids: dict[str, tuple[str, list[str]]] = {}  # 小写族名 → (原样族名, 用它的元素 gid)
    hidden_legends = _hidden_legends(manifest)
    for el, size in _iter_font_elements(manifest, hidden_legends):
        gid = el.get("gid", "")
        eff = size * scale
        if eff < floor - profiles_mod.FONT_FLOOR_TOL_PT:
            sink.add(
                "font-below-absolute-floor",
                f"图内文字的最终有效字号 {eff:.2f}pt 低于绝对下限 {floor:g}pt",
                message=("fontBelowFloor", {"effective": f"{eff:.2f}", "floor": f"{floor:g}"}),
                object_ids=[pid],
                gids=[gid],
                detail={"effective_pt": _r2(eff), "floor_pt": floor},
                worse=-eff,
            )
        elif eff < strict - profiles_mod.FONT_FLOOR_TOL_PT:
            sink.add(
                "font-too-small",
                f"图内文字的最终有效字号 {eff:.2f}pt 低于规范下限 {strict:g}pt",
                message=("fontTooSmall", {"effective": f"{eff:.2f}", "min": f"{strict:g}"}),
                object_ids=[pid],
                gids=[gid],
                detail={"effective_pt": _r2(eff), "min_pt": strict},
                worse=-eff,
            )
        if eff > biggest:
            sink.add(
                "font-too-large",
                f"图内文字的最终有效字号 {eff:.2f}pt 超过 {biggest:g}pt，通常大于正文字号",
                message=("fontTooLarge", {"effective": f"{eff:.2f}", "max": f"{biggest:g}"}),
                object_ids=[pid],
                gids=[gid],
                detail={"effective_pt": _r2(eff), "max_pt": biggest},
                worse=eff,
            )
        _advise_font(profile, eff, sink, {"object_ids": [pid], "gids": [gid]}, eff)

    for el in manifest.get("elements") or []:
        if not _is_drawn(el, hidden_legends):
            continue
        gid = el.get("gid", "")
        family = _field(el, "fontfamily")
        text = _field(el, "text")
        if isinstance(family, str) and family:
            low = family.lower()
            if sans is not None and profiles_mod.is_serif_font_name(family):
                serif_gids.setdefault(low, (family, []))[1].append(gid)
            if accepted and low not in accepted:
                sink.add(
                    "font-family-substituted",
                    f"图内文字用的是 {family}，规范要求 "
                    f"{fam.get('latin', 'Times New Roman')}"
                    + ("（该字体是常见的替代品，说明目标字体没装上）" if low in flagged else ""),
                    message=(
                        (
                            "fontFamilySubstitutedKnown"
                            if low in flagged
                            else "fontFamilySubstituted"
                        ),
                        {"family": family, "want": fam.get("latin")},
                    ),
                    object_ids=[pid],
                    gids=[gid],
                    detail={"family": family},
                )
            # 中日韩白名单的主语是**真正画出汉字的那张脸**：正文族自己盖得住
            # 时是它；盖不住、由回退链（ADR 0045）接手时是 manifest 报的
            # `cjk_family`。只看正文族名的话，回退链画得好好的中文会被报成
            # 「会是方框」——一句错的断言比没有断言更坏。
            face = el.get("cjk_family")
            face = face if isinstance(face, str) and face else ""
            drawn_by = face or family
            if has_cjk(text) and cjk.get("required") and drawn_by.lower() not in cjk_ok:
                sink.add(
                    "cjk-fallback-missing",
                    (
                        f"含中日韩字符的文字由 {face} 画出（正文字体 {family}），"
                        "它不在规范接受的中文字体里"
                        if face
                        else f"含中日韩字符的文字用的是 {family}，没有可用的中文 fallback，"
                        "导出 PDF 里会是方框"
                    ),
                    message=(
                        ("cjkFallbackUnaccepted", {"family": family, "face": face})
                        if face
                        else ("cjkFallbackMissing", {"family": family})
                    ),
                    object_ids=[pid],
                    gids=[gid],
                    detail={"family": family, "face": drawn_by},
                )
        # 字形覆盖：判据是**引擎实际解析到的那套字体画不画得出这些字**
        # （manifest 的 `glyphs_missing` / `glyphs_fallback`，产生者只有
        # `manifest._glyph_scan()` 一处，两个求值器读的是同一份 manifest）。
        # 与上面那条族白名单是两个问题：白名单里的字体没装上时它不响，
        # 而装了一个不在白名单里、却画得出中文的字体时它误报。
        gone = el.get("glyphs_missing")
        if isinstance(gone, list) and gone:
            shown = "".join(str(c) for c in gone)
            sink.add(
                "glyph-missing",
                f"图内文字有字符当前字体画不出来，导出后是方框：{shown}",
                message=("glyphMissing", {"chars": shown, "count": str(len(gone))}),
                object_ids=[pid],
                gids=[gid],
                detail={"chars": list(gone), "family": family if isinstance(family, str) else ""},
                worse=len(gone),
            )
        subst = el.get("glyphs_fallback")
        if isinstance(subst, list) and subst:
            shown = "".join(str(c) for c in subst)
            sink.add(
                "glyph-substituted",
                f"图内文字有字符不是用它自己的字体画的（自动回退）：{shown}",
                message=("glyphSubstituted", {"chars": shown, "count": str(len(subst))}),
                object_ids=[pid],
                gids=[gid],
                detail={"chars": list(subst), "family": family if isinstance(family, str) else ""},
            )
        role = el.get("role", "")
        want = weights.get(role)
        if want in ("bold", "normal") and role in _TEXT_ROLES:
            got = _field(el, "weight")
            if isinstance(got, str) and got and got != want:
                sink.add(
                    "text-weight-policy",
                    f"规范建议 {role} 的字重为 {want}（当前 {got}）",
                    message=("textWeightPolicy", {"role": role, "want": want, "got": got}),
                    object_ids=[pid],
                    gids=[gid],
                    detail={"role": role, "want": want, "got": got},
                )
    # 期刊要求无衬线、图里用了衬线：每个（面板，字体）一条，gids 列出用它的全部文字——
    # 一张图的 40 个刻度标签都是 Times，用户要看到的是「这个字体」，不是 40 行同样的话
    if sans is not None:
        for family, gids in serif_gids.values():
            _add_serif_advice(sans, family, sink, {"object_ids": [pid], "gids": gids})


#: 「数据线」线宽下限判的图元（`min_line_width_pt`）。严格同源对：`preflight.ts` 的 `DATA_LINE_ROLES`。
#: 只收**确实画出描边**的数据图元：折线 / 线集（hlines、等值线…）；柱要边色不是 `none`。
#: 误差棒也不判：容器的 `linewidth` 是连线（或探针）的宽，误差线与帽的宽（`elinewidth` / `capthick`）manifest 没给全，量了会漏报或错报。
#: 不判：坐标轴脊线、刻度、网格、图例框与图例示意线、标注箭头——它们不是数据；
#: 散点与填充区域的描边——manifest 的 `edgecolor` 把「无边」与「黑边」都写成 `#000000`，分不出画没画。
DATA_LINE_ROLES = ("line", "linecoll", "bar_series", "bar")


def _is_data_line(el: dict, role: str) -> bool:
    if role not in DATA_LINE_ROLES:
        return False
    if role == "line":
        # 只画点不画线（`plot(x, y, "o")`）：线宽是设置器，墨迹里没有这条线
        ls = _field(el, "linestyle")
        return not (isinstance(ls, str) and ls.strip().lower() in ("none", ""))
    if role in ("bar_series", "bar"):
        # 柱的描边：`none` / 空 = 没画；字段缺席按有描边（宁可多报，同本文件一贯口径）
        ec = _field(el, "edgecolor")
        return not (isinstance(ec, str) and ec.strip().lower() in ("none", ""))
    return True


def _domain_count(value: object) -> int:
    """`scale_domain` 里的计数：非负整数才算数（JSON 的 2.0 也算 2），其余一律当 0（不判）。

    与 `preflight.ts` 的 `domainCount` 同源：`Number.isInteger` 认 2.0、不认 true / "3" / NaN。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    if not math.isfinite(value) or not float(value).is_integer() or value <= 0:
        return 0
    return int(value)


def _check_log_axis_nonpositive(
    manifest: dict, pid: str, hidden_legends: set[str], sink: _Sink
) -> None:
    """V-001：对数轴上有 ≤ 0 的值（log 无定义，matplotlib 静默画到轴外 / 丢掉）。

    事实只读 axes 元素的 `scale_domain`（产生者只有 `engine/manifest.scale_domain`）：那一维 `status` 是 `ok` 且
    `nonpositive + errorbar_low_nonpositive > 0` 才报，`over_budget` / `unavailable` / 缺席一律不判——「没量」
    不是「没有」。每个（axes, 维）一次命中，x 先于 y；与 `preflight.ts` 的 `checkLogAxisNonpositive` 同源。"""
    for el in manifest.get("elements") or []:
        if el.get("role") != "axes" or not _is_drawn(el, hidden_legends):
            continue
        domain = el.get("scale_domain")
        if not isinstance(domain, dict):
            continue
        gid = str(el.get("gid", ""))
        for dim in ("x", "y"):
            fact = domain.get(dim)
            if not isinstance(fact, dict) or fact.get("status") != "ok":
                continue
            points = _domain_count(fact.get("nonpositive"))
            low = _domain_count(fact.get("errorbar_low_nonpositive"))
            total = points + low
            if total <= 0:
                continue
            sink.add(
                "log-axis-nonpositive",
                f"对数 {dim} 轴上有 {total} 个 ≤ 0 的值画不出来",
                message=("logAxisNonpositive", {"count": total, "axis": dim}),
                object_ids=[pid],
                gids=[gid],
                detail={"axis": dim, "nonpositive": points, "errorbar_low_nonpositive": low},
                worse=total,
            )


def _finite(value: object) -> float | None:
    got = _num(value)
    return got if got is not None and math.isfinite(got) else None


#: `_axis_num` 的量级分档：第 n 档（`|v| >= edge`）保留 n 位小数，约 4 位有效数字；比最后一档还小的保留 16 位
_AXIS_NUM_EDGES = (
    1000,
    100,
    10,
    1,
    0.1,
    0.01,
    1e-3,
    1e-4,
    1e-5,
    1e-6,
    1e-7,
    1e-8,
    1e-9,
    1e-10,
    1e-11,
    1e-12,
)


def _axis_num(value: float) -> str:
    """轴上的数（柱的基线、轴范围的两端）写进文案的样子：约 4 位有效数字、去掉末尾的 0。

    与 `preflight.ts` 的 `axisNum` 同源（golden 连 message params 一起比）：小数位数按量级分档取（不用 log10，
    两种语言在 10 的整次幂上可能差一个 ulp），舍入是「对精确二进制值四舍五入、正好一半远离 0」——`Decimal` 的
    `ROUND_HALF_UP` 就是 JS `toFixed` 的规则；`f"{v:.2f}"` 遇到正好一半时取偶，会与 JS 分叉。"""
    a = abs(value)
    if (
        a >= 1e21
    ):  # JS 的 toFixed 在这里改写指数形式；两侧都退回各自的默认写法（轴范围到不了这么大）
        return f"{value:g}"
    places = next((n for n, edge in enumerate(_AXIS_NUM_EDGES) if a >= edge), len(_AXIS_NUM_EDGES))
    text = f"{Decimal(value).quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP):f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return "0" if text == "-0" else text


#: 「画了数据」的元素角色：坐标轴标题缺失只对画着这些的坐标轴判（图像 / 色条 / 纯装饰的轴不判）
_AXIS_LABEL_DATA_ROLES = frozenset({"line", "scatter", "bar_series", "errorbar"})
#: 刻度文字是不是数字：普通数（含负号 U+2212、千分位逗号、百分号、科学计数）与对数轴的 10^n
_NUMERIC_TICK = re.compile(
    r"^[+\-\u2212]?(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)?(?:\.[0-9]+)?(?:[eE][+\-\u2212]?[0-9]+)?%?$"
    r"|^\$?(?:\\mathdefault\{)?10\^\{?[+\-\u2212]?[0-9]+\}?\}?\$?$"
)
_YEAR_TICK = re.compile(r"^(?:1[89]|2[01])[0-9]{2}$")
_HAS_DIGIT = re.compile(r"[0-9]")


def _numeric_ticks(texts: list[str]) -> bool:
    """这根轴的刻度文字全是数字（至少两个）、且不是年份：只有这样的轴才由读者去猜量与单位。
    类别名、日期、年份这类一看就懂的（G-032 的例外）一律不判。"""
    shown = [t.strip() for t in texts if t.strip()]
    if len(shown) < 2 or not all(_NUMERIC_TICK.match(t) and _HAS_DIGIT.search(t) for t in shown):
        return False
    return not all(_YEAR_TICK.match(t) for t in shown)


def _categorical_ticks(texts: list[str]) -> bool:
    """这根轴画着刻度文字、且不全是数字：类别 / 组别（也含日期）轴。分组的图整张不判（用户 12-14 裁决）。"""
    shown = [t.strip() for t in texts if t.strip()]
    return bool(shown) and not all(_NUMERIC_TICK.match(t) and _HAS_DIGIT.search(t) for t in shown)


def _check_axis_label_missing(
    manifest: dict, pid: str, hidden_legends: set[str], sink: _Sink
) -> None:
    """V-018：画着数据、刻度是数字的坐标轴没有标题（读者要猜这根轴量的是什么、什么单位；G-032）。

    主语是**这根坐标轴**（某个 axes 的某一维），事实只读 manifest 里的元素：
    * 坐标轴标题元素 `<axes>.xlabel` / `<axes>.ylabel`（`role == axis_label`）；文字为空的标题 manifest 不登记，所以「没有这个元素」就是没有标题；
    * 这个 axes 下至少有一个画出来的数据元素（`_AXIS_LABEL_DATA_ROLES`），且不是内嵌小图（`inset_of`）；
    * 这一维画出来的刻度文字全是数字（`_numeric_ticks`）——类别 / 日期 / 年份 / 隐藏了刻度的轴（共享轴里面的格子）不判；
    * 共享这一维范围的轴（`autoscale.peers`）合起来算：组里任何一根有标题就不报，没有的只在**组里满足本检查条件的成员**中排第一的那根上报一次。
    * **分组的图整张不判**：任意一根轴是类别 / 组别轴（`_categorical_ticks`，如分组柱图、箱线、小提琴、按组的点图），两根轴都不报；
    x 与 y 各判各的，y 先于 x。与 `preflight.ts` 的 `checkAxisLabelMissing` 同源（golden `axis-label-missing-*`）。"""
    elements = manifest.get("elements") or []
    labelled: set[str] = set()
    ticks: dict[tuple[str, str], list[str]] = {}
    has_data: set[str] = set()
    for el in elements:
        gid, role = str(el.get("gid", "")), el.get("role", "")
        ax = _axes_of(gid)
        if not ax or not _is_drawn(el, hidden_legends):
            continue
        if role == "axis_label":
            text = _field(el, "text")
            if gid in (f"{ax}.xlabel", f"{ax}.ylabel") and isinstance(text, str) and text.strip():
                labelled.add(gid)
        elif role == "ticklabel":
            m = re.match(rf"^{re.escape(ax)}\.([xy])ticklabels_", gid)
            text = _field(el, "text")
            if m and isinstance(text, str):
                ticks.setdefault((ax, m.group(1)), []).append(text)
        elif role in _AXIS_LABEL_DATA_ROLES and "." in gid:
            has_data.add(ax)
    # 先筛出「满足本检查条件」的（axes, 维）：画出来、非内嵌、有数据、非分组图、这一维刻度全是数字
    eligible: dict[str, set[str]] = {"x": set(), "y": set()}
    axes_els = []
    for el in elements:
        if el.get("role") != "axes" or not _is_drawn(el, hidden_legends) or el.get("inset_of"):
            continue
        ax = str(el.get("gid", ""))
        if ax not in has_data:
            continue
        if _categorical_ticks(ticks.get((ax, "x"), [])) or _categorical_ticks(
            ticks.get((ax, "y"), [])
        ):
            continue
        axes_els.append((ax, el))
        for dim in ("x", "y"):
            if _numeric_ticks(ticks.get((ax, dim), [])):
                eligible[dim].add(ax)
    for ax, el in axes_els:
        peers = (
            (el.get("autoscale") or {}).get("peers")
            if isinstance(el.get("autoscale"), dict)
            else None
        )
        for dim in ("y", "x"):
            if ax not in eligible[dim]:
                continue
            group = {ax}
            shared = peers.get(dim) if isinstance(peers, dict) else None
            if isinstance(shared, list):
                group |= {str(g) for g in shared}
            # 有标题看整组；代表只从组里满足条件的成员里挑（`sharex` 时只有底下一格画刻度，不能让没刻度的那格占着代表位）
            if any(f"{g}.{dim}label" in labelled for g in group):
                continue
            if ax != min(group & eligible[dim]):
                continue
            word = "纵轴" if dim == "y" else "横轴"
            sink.add(
                "axis-label-missing",
                f"{ax} 的{word}没有标题，读者要猜它量的是什么、单位是什么",
                message=(f"axisLabelMissing{dim.upper()}", {}),
                object_ids=[pid],
                gids=[ax],
            )


def _check_bar_baseline_truncated(
    manifest: dict, pid: str, hidden_legends: set[str], sink: _Sink
) -> None:
    """V-002：线性轴上柱的共同基线落在可见范围之外（柱底被截，柱长不再和数值成比例）。

    事实读 axes 元素的 `bar_baseline`（产生者只有 `engine/manifest.bar_baseline`）：那一维 `status` 是 `ok`，
    且同一元素 editable 里那一维的尺度**正是** `linear`、范围是两个有限数（`lo < hi`，按 min / max 判，反转的轴一样）
    才判；缺范围 / 缺尺度 / log / symlog / logit / 其它尺度一律不判。基线落在闭区间 `[lo, hi]` 外（容差为跨度的
    1e-9，只吃浮点噪声）就报。每个（axes, 维）一次命中，x 先于 y，那一维里截得最远的基线决定 detail；
    `worse` 是截掉的距离占跨度的比例（不同轴之间可比）。与 `preflight.ts` 的 `checkBarBaselineTruncated` 同源。"""
    for el in manifest.get("elements") or []:
        if el.get("role") != "axes" or not _is_drawn(el, hidden_legends):
            continue
        facts = el.get("bar_baseline")
        if not isinstance(facts, dict):
            continue
        gid = str(el.get("gid", ""))
        for dim in ("x", "y"):
            fact = facts.get(dim)
            if not isinstance(fact, dict) or fact.get("status") != "ok":
                continue
            if _field(el, f"{dim}scale") != "linear":
                continue
            lim = _field(el, f"{dim}lim")
            if not isinstance(lim, list) or len(lim) != 2:
                continue
            a, b = _finite(lim[0]), _finite(lim[1])
            if a is None or b is None:
                continue
            lo, hi = min(a, b), max(a, b)
            span = hi - lo
            if not span > 0:
                continue
            eps = span * 1e-9
            entries = fact.get("baselines")
            if not isinstance(entries, list):
                continue
            worst: tuple[float, float, int] | None = None
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                base = _finite(entry.get("value"))
                bars = _domain_count(entry.get("bars"))
                if base is None or bars <= 0 or lo - eps <= base <= hi + eps:
                    continue
                dist = lo - base if base < lo else base - hi
                if worst is None or dist > worst[0]:
                    worst = (dist, base, bars)
            if worst is None:
                continue
            dist, base, bars = worst
            edge = lo if base < lo else hi
            word = "纵轴" if dim == "y" else "横轴"
            sink.add(
                "bar-baseline-truncated",
                f"柱子从 {_axis_num(base)} 画起，但{word}只显示 {_axis_num(lo)} 到 {_axis_num(hi)}，"
                f"{_axis_num(base)} 不在图里，每根柱子都被切掉一截，"
                f"{'高矮' if dim == 'y' else '长短'}看起来和数值不成比例了",
                message=(
                    f"barBaselineTruncated{dim.upper()}",
                    {
                        "baseline": _axis_num(base),
                        "low": _axis_num(lo),
                        "high": _axis_num(hi),
                        "edge": _axis_num(edge),
                    },
                ),
                object_ids=[pid],
                gids=[gid],
                detail={
                    "axis": dim,
                    "baseline": base,
                    "lim_low": lo,
                    "lim_high": hi,
                    "bars": bars,
                },
                worse=dist / span,
            )


#: 改动事务（按规范修图、改图验收）的「这次新增 / 加重的问题」**不拿来挡改动**的规则：改曲线（颜色、线宽）
#: 本身是对的，图例项不跟随（脚本自己画的示意、或用户断开过）没跟上是图例那边的事——挡掉曲线的改动
#: 只会让用户要的那一处改不成。它们照常进问题面板与改图助手的事实。
NON_BLOCKING_RULES = ("legend-style-mismatch", "legend-handle-style-mismatch")

#: `legend_style_mismatch` 事实里的 `prop` → 问题文案 key（多于一种 → `legendStyleMismatchMany`）。
#: 标记的填充 / 描边合成「标记颜色」，形状 / 柱的面色 / 边色合成「颜色」：读者看到的是这一层区别。
#: 与 `preflight.ts` 的 `LEGEND_STYLE_MESSAGE` 严格同源（golden `legend-style-*` 看护）。
LEGEND_STYLE_MESSAGE = {
    "color": "legendStyleMismatchColor",
    "linestyle": "legendStyleMismatchLinestyle",
    "linewidth": "legendStyleMismatchLinewidth",
    "marker": "legendStyleMismatchMarker",
    "markerfacecolor": "legendStyleMismatchMarkerColor",
    "markeredgecolor": "legendStyleMismatchMarkerColor",
    "facecolor": "legendStyleMismatchFill",
    "edgecolor": "legendStyleMismatchFill",
}
#: 代理图例句柄只比这两项（与 `engine/legendmodel.PROXY_MISMATCH_PROPS`、`preflight.ts` 的 `PROXY_MISMATCH_PROPS` 同值）
PROXY_MISMATCH_PROPS = ("color", "linestyle")
_LEGEND_STYLE_WORD = {
    "legendStyleMismatchColor": "线条颜色",
    "legendStyleMismatchLinestyle": "线型",
    "legendStyleMismatchLinewidth": "线宽",
    "legendStyleMismatchMarker": "标记形状",
    "legendStyleMismatchMarkerColor": "标记颜色",
    "legendStyleMismatchFill": "颜色",
    "legendStyleMismatchMany": "样式",
}


def legend_entry_text(el: dict) -> str:
    """图例项此刻显示的文字（一行、至多 30 字），给问题文案与改图助手的事实行用。"""
    v = _field(el, "text")
    text = v if isinstance(v, str) and v.strip() else str(el.get("label") or "")
    return " ".join(text.split())[:30]


def legend_style_source(el: dict) -> str | None:
    """图例项元素上 worker **确证**的来源系列 gid（`legend_style_source`，只随 `legend_style_mismatch` 出现）；
    缺席 / 读不懂 → None（= 来源未确证，不报、不给改法）。"""
    v = el.get("legend_style_source")
    return v if isinstance(v, str) and v else None


def legend_style_diffs(el: dict) -> list[dict]:
    """图例项元素上的 `legend_style_mismatch` 事实（产生者只有 `engine/legendmodel.legend_style_mismatch`）里
    认得的条目：`prop` 在 `LEGEND_STYLE_MESSAGE` 里、按 prop 去重。读不懂 → 空表。"""
    raw = el.get("legend_style_mismatch")
    if not isinstance(raw, list):
        return []
    out: list[dict] = []
    seen: set[str] = set()
    for d in raw:
        if not isinstance(d, dict):
            continue
        prop = d.get("prop")
        if prop not in LEGEND_STYLE_MESSAGE or prop in seen:
            continue
        seen.add(prop)
        out.append(d)
    return out


def _check_legend_style_mismatch(
    manifest: dict, pid: str, hidden_legends: set[str], sink: _Sink
) -> None:
    """图例项的示意（线 / 标记 / 色块）与它代表的图中对象看得见的样式不一致（读者会把图例对错曲线）。

    事实读图例项元素的 `legend_style_mismatch`（只在来源确证、认得准、确实不一致时出现，见
    `legendmodel.legend_style_mismatch`）；画出来的项、且有 `legend_style_source`（worker 确证的那条系列，ADR 0219）
    才判——`legend_entry.source_gid` 是 0034 的编辑绑定、可能是猜的，不当来源证据。每项一次命中，
    `worse` = 不一致的属性种数（多的那项决定文案）。与 `preflight.ts` 的 `checkLegendStyleMismatch` 同源。"""
    for el in manifest.get("elements") or []:
        if el.get("role") != "legend_text" or not _is_drawn(el, hidden_legends):
            continue
        source = legend_style_source(el)
        if source is None:
            continue
        diffs = legend_style_diffs(el)
        if not diffs:
            continue
        keys = {LEGEND_STYLE_MESSAGE[d["prop"]] for d in diffs}
        key = keys.pop() if len(keys) == 1 else "legendStyleMismatchMany"
        label = legend_entry_text(el)
        sink.add(
            "legend-style-mismatch",
            f"图例「{label}」的{_LEGEND_STYLE_WORD[key]}与"
            f"{'图中对象' if key == 'legendStyleMismatchFill' else '曲线'}不一致",
            message=(key, {"label": label}),
            object_ids=[pid],
            gids=[str(el.get("gid", ""))],
            detail={"props": [d["prop"] for d in diffs], "source_gid": source},
            worse=float(len(diffs)),
        )


def _check_legend_handle_style_mismatch(
    manifest: dict, pid: str, hidden_legends: set[str], sink: _Sink
) -> None:
    """代理图例句柄（脚本自己画的 `plt.Line2D`，没确证来源）的颜色 / 线型与它按文字**唯一**对上的那条线不一致
    （ADR 0219 修订 2026-12-14）。

    事实读图例项元素的 `legend_proxy_source`（worker 按文字唯一对上的线）与 `legend_proxy_mismatch`（颜色 / 线型对不上的几处，
    产生者只有 `engine/legendmodel.proxy_series_match`）。有 `legend_style_source`（来源已确证）的项归 `legend-style-mismatch`，
    不在这里重复报；对不上 / 对上多条的项 worker 不给事实，这里自然不报。文案复用 `legend-style-mismatch` 的那套
    （`LEGEND_STYLE_MESSAGE`）。与 `preflight.ts` 的 `checkLegendHandleStyleMismatch` 同源。"""
    for el in manifest.get("elements") or []:
        if el.get("role") != "legend_text" or not _is_drawn(el, hidden_legends):
            continue
        if legend_style_source(el) is not None:
            continue
        source = el.get("legend_proxy_source")
        raw = el.get("legend_proxy_mismatch")
        if not isinstance(source, str) or not source or not isinstance(raw, list):
            continue
        props: list[str] = []
        for d in raw:
            prop = d.get("prop") if isinstance(d, dict) else None
            if prop in PROXY_MISMATCH_PROPS and prop not in props:
                props.append(prop)
        if not props:
            continue
        keys = {LEGEND_STYLE_MESSAGE[p] for p in props}
        key = keys.pop() if len(keys) == 1 else "legendStyleMismatchMany"
        label = legend_entry_text(el)
        sink.add(
            "legend-handle-style-mismatch",
            f"图例「{label}」的{_LEGEND_STYLE_WORD[key]}与曲线不一致",
            message=(key, {"label": label}),
            object_ids=[pid],
            gids=[str(el.get("gid", ""))],
            detail={"props": props, "source_gid": source},
            worse=float(len(props)),
        )


#: ADR 0219 关系层里进问题面板的发现（与 `engine/figrelations.ISSUE_CHECKS`、`preflight.ts` 的 `RELATION_CHECKS` 同值）。
#: 图例 ↔ 系列不在这里：它只有一份，即上面的 `legend-style-mismatch`（只认 worker 确证的来源）
RELATION_CHECKS = (
    "errorbar-color-mismatch",
    "condition-style-mismatch",
    "colorbar-range-clipped",
    "twin-axis-color-mismatch",
    "annotation-target-outside",
)
#: 每条检查认的属性闭集（也是文案 key 的后缀；顺序 = 关系层报告的先后）
RELATION_PROPS = {
    "condition-style-mismatch": ("color", "marker"),
    "colorbar-range-clipped": ("min", "max"),
    "twin-axis-color-mismatch": ("label", "ticks"),
    "annotation-target-outside": ("hidden", "outside"),
}
_RELATION_KEY_SUFFIX = {"color": "Color", "marker": "Marker"}


def _pair(value: object) -> list[str] | None:
    """关系层 `values[prop]` 的 `[这一方, 另一方]`：两个字符串才收（文案参数只放字符串）。"""
    if isinstance(value, list) and len(value) == 2 and all(isinstance(v, str) for v in value):
        return [value[0], value[1]]
    return None


def _check_figure_relations(
    panel: dict, manifest: dict, pid: str, hidden_legends: set[str], sink: _Sink
) -> None:
    """ADR 0219：图的科研关系层的发现**只折叠、不重算**——判据在 worker（`engine/figrelations.py`）。

    只收 `relations.status == "ok"`、`check` 在 `RELATION_CHECKS` 里、`confidence == "certain"` 的；`inferred` 只给改图助手。
    主语（`subject`）必须是这张 manifest 里画出来的元素。**只认这张面板自己那份渲染**（ADR 0017）：面板过期、或文档里的
    override 还没画进这份 manifest（`unapplied_overrides`），或 manifest 根本不是自己那份渲染（`manifest_borrowed`）时整段
    不判——显示回退借来的 manifest 不产生发现。
    与 `preflight.ts` 的 `checkFigureRelations` 同源（golden `relation-*`）。"""
    rel = manifest.get("relations")
    if not isinstance(rel, dict) or rel.get("status") != "ok":
        return
    if (
        panel.get("stale")
        or panel.get("manifest_borrowed") is True
        or (_num(panel.get("unapplied_overrides")) or 0) > 0
    ):
        return
    findings = rel.get("findings")
    if not isinstance(findings, list):
        return
    by_gid = {
        str(el.get("gid")): el for el in manifest.get("elements") or [] if isinstance(el, dict)
    }
    for f in findings:
        if not isinstance(f, dict) or f.get("confidence") != "certain":
            continue
        check = f.get("check")
        if check not in RELATION_CHECKS:
            continue
        subject = f.get("subject")
        if not isinstance(subject, str) or not subject:
            continue
        el = by_gid.get(subject)
        if el is None or not _is_drawn(el, hidden_legends):
            continue
        other = f.get("other") if isinstance(f.get("other"), str) else None
        raw_detail = f.get("detail") if isinstance(f.get("detail"), dict) else {}
        raw_values = raw_detail.get("values") if isinstance(raw_detail.get("values"), dict) else {}
        if check == "errorbar-color-mismatch":
            bar = raw_values.get("errorbar")
            own = raw_values.get("series")
            if not isinstance(bar, str) or not isinstance(own, str):
                continue
            sink.add(
                check,
                f"误差线是 {bar}，与另一个系列同色，但它自己的系列是 {own}——读者会把误差归到那个系列",
                message=("errorbarColorMismatch", {"errorbar": bar, "series": own}),
                object_ids=[pid],
                gids=[subject],
                detail={"other": other, "values": {"errorbar": bar, "series": own}},
                worse=1,
            )
            continue
        allowed = RELATION_PROPS[check]
        if check == "colorbar-range-clipped":
            props = [p for p in f.get("props") or [] if p in allowed]
            rng = {k: raw_values.get(k) for k in ("vmin", "vmax", "data_min", "data_max")}
            if not props or not all(isinstance(v, str) for v in rng.values()):
                continue
            # 文案按侧（字面量 key，i18n 死键检查看得到）：只说没画箭头的那一端
            if len(props) == 2:
                key = "colorbarRangeClippedBoth"
            elif props[0] == "min":
                key = "colorbarRangeClippedMin"
            else:
                key = "colorbarRangeClippedMax"
            sink.add(
                check,
                f"色标范围是 {rng['vmin']}–{rng['vmax']}，数据是 {rng['data_min']}–{rng['data_max']}，"
                f"超出部分画成端点颜色、色条{'两端' if len(props) == 2 else '那一端'}没有延伸箭头",
                message=(
                    key,
                    {
                        "vmin": rng["vmin"],
                        "vmax": rng["vmax"],
                        "dataMin": rng["data_min"],
                        "dataMax": rng["data_max"],
                    },
                ),
                object_ids=[pid],
                gids=[subject],
                detail={"other": other, "props": props, "values": rng},
                worse=len(props),
            )
            continue
        if check == "twin-axis-color-mismatch":
            props = [p for p in f.get("props") or [] if p in allowed]
            axis_c = raw_values.get("axis")
            own = raw_values.get("series")
            if not props or not isinstance(axis_c, str) or not isinstance(own, str):
                continue
            sink.add(
                check,
                f"这根坐标轴着了 {axis_c}，是另一根轴上数据的颜色，而它自己的数据是 {own}",
                message=("twinAxisColorMismatch", {"axis": axis_c, "series": own}),
                object_ids=[pid],
                gids=[subject],
                detail={"other": other, "props": props, "values": {"axis": axis_c, "series": own}},
                worse=len(props),
            )
            continue
        if check == "annotation-target-outside":
            props = [p for p in f.get("props") or [] if p in allowed]
            if len(props) != 1:
                continue
            # hidden：matplotlib 按 annotation_clip 整条没画；outside：画了，箭头伸出坐标区
            hidden = props[0] == "hidden"
            label = raw_detail.get("text") if isinstance(raw_detail.get("text"), str) else ""
            sink.add(
                check,
                "标注指向的位置超出了坐标范围，该标注没有画出来"
                if hidden
                else "箭头指向坐标范围之外，没有指向图中的数据",
                message=("annotationTargetHidden" if hidden else "annotationTargetOutside", {}),
                object_ids=[pid],
                gids=[subject],
                detail={"other": other, "props": props, "text": label},
                # 同一面板两种都有时并成一条：没画出来的那种更严重，文案取它
                worse=2 if hidden else 1,
            )
            continue
        props = [p for p in f.get("props") or [] if p in allowed and _pair(raw_values.get(p))]
        if not props:
            continue
        values = {p: _pair(raw_values.get(p)) for p in props}
        first = props[0]
        this_v, other_v = values[first]
        detail: dict = {"other": other, "props": props, "values": values}
        text = f"同一条件在这个子图里是 {this_v}，在另一个子图里是 {other_v}（{'、'.join(props)}）"
        key = "conditionStyleMismatch" + _RELATION_KEY_SUFFIX[first]
        params = {"here": this_v, "there": other_v}
        sink.add(
            check,
            text,
            message=(key, params),
            object_ids=[pid],
            gids=[subject],
            detail=detail,
            worse=len(props),
        )


def _check_panel_axes(panel: dict, profile: dict, sink: _Sink) -> None:
    manifest = panel.get("manifest")
    if not isinstance(manifest, dict):
        return
    pid = panel.get("id", "")
    scale = _num_or(panel.get("scale"), 1.0)
    axis = profile.get("axis_policy") or {}
    legend = profile.get("legend_policy") or {}
    presets = [float(v) for v in (profile.get("line_widths_pt") or [])]
    tol = _num_or(profile.get("line_width_tolerance_pt"), 0.08)
    # 数据线宽下限：缺席 / 0 = 不判（旧快照、课题组规范都没有这个键）
    min_lw = _num(profile.get("min_line_width_pt")) or 0.0
    want_dir = axis.get("tick_direction")
    enclosed = bool(axis.get("enclosed_spines"))
    max_labels = int(axis.get("max_tick_labels") or 0)
    label_re = axis.get("label_format_regex")
    palette = profile.get("palette_policy") or {}
    bad_cmaps = {str(c).lower() for c in (palette.get("discouraged_colormaps") or [])}
    good_cmaps = {
        str(c).lower() for group in (palette.get("by_semantic") or {}).values() for c in group
    }

    hidden_legends = _hidden_legends(manifest)
    legend_sizes = legend_entry_sizes(manifest)
    barred_series = {
        str(el.get("gid", "")).rpartition(".")[0]
        for el in manifest.get("elements") or []
        if el.get("role") == "bar"
    }

    tick_labels: dict[str, int] = {}
    lines_by_axes: dict[str, list[dict]] = {}
    scatters_by_axes: dict[str, list[dict]] = {}
    roles_by_axes: dict[str, set[str]] = {}

    for el in manifest.get("elements") or []:
        gid, role = el.get("gid", ""), el.get("role", "")
        ax = _axes_of(gid)
        roles_by_axes.setdefault(ax, set()).add(role)

        if role == "legend" and _is_drawn(el, hidden_legends):
            if legend.get("frame") is False and _field(el, "frameon") is True:
                sink.add(
                    "legend-frame",
                    "图例带边框，规范要求图例无框",
                    message=("legendFrame", {}),
                    object_ids=[pid],
                    gids=[gid],
                )
            # 量的是图例里**画出来的条目文字**，不是图例的 `fontsize` 设置器
            # （它是创建时的值，逐条改完条目也不动）。多条出界取离区间最远的那条
            lo, hi = _num(legend.get("min_font_size_pt")), _num(legend.get("max_font_size_pt"))
            if lo is not None and hi is not None:
                worst: tuple[float, float] | None = None  # (离区间多远, 有效字号)
                for size in legend_sizes.get(gid, []):
                    eff = size * scale
                    if eff < lo - 1e-9 or eff > hi + 1e-9:
                        dist = max(lo - eff, eff - hi)
                        if worst is None or dist > worst[0]:
                            worst = (dist, eff)
                if worst is not None:
                    dist, eff = worst
                    sink.add(
                        "legend-font-size",
                        f"图例字号最终有效值 {eff:.2f}pt 不在规范的 {lo:g}–{hi:g}pt 之间",
                        message=(
                            "legendFontSize",
                            {"effective": f"{eff:.2f}", "min": f"{lo:g}", "max": f"{hi:g}"},
                        ),
                        object_ids=[pid],
                        gids=[gid],
                        detail={"effective_pt": _r2(eff)},
                        # 越出区间越远越糟（两边都可能出界）
                        worse=dist,
                    )

        if role == "ticks":
            got = _field(el, "direction")
            if want_dir and isinstance(got, str) and got != want_dir:
                sink.add(
                    "tick-direction",
                    f"刻度朝向为 {got}，规范要求 {want_dir}",
                    message=("tickDirection", {"got": got, "want": want_dir}),
                    object_ids=[pid],
                    gids=[gid],
                    detail={"direction": got, "want": want_dir},
                )

        if role == "ticklabel" and _is_drawn(el, hidden_legends):
            tick_labels[gid.rsplit("_", 1)[0]] = tick_labels.get(gid.rsplit("_", 1)[0], 0) + 1

        if role in ("axes",):
            if enclosed:
                off = [
                    s
                    for s in ("top", "right", "bottom", "left")
                    if _field(el, f"spine_{s}") is False
                ]
                if off:
                    sink.add(
                        "spines-not-enclosed",
                        f"坐标轴未封闭（缺 {', '.join(off)} 边），规范要求封闭坐标轴",
                        message=("spinesNotEnclosed", {"sides": ", ".join(off)}),
                        object_ids=[pid],
                        gids=[gid],
                        detail={"missing": off},
                    )
            lw = _num(_field(el, "spine_linewidth"))
            frame_lw = [float(v) for v in (axis.get("frame_linewidth_pt") or [])]
            if lw is not None and frame_lw:
                eff = lw * scale
                if all(abs(eff - v) > tol for v in frame_lw):
                    sink.add(
                        "line-width-off-preset",
                        f"外框线宽最终有效值 {eff:.2f}pt 不在规范档位 "
                        f"{'/'.join(f'{v:g}' for v in frame_lw)}pt 上",
                        message=(
                            "frameWidthOffPreset",
                            {
                                "effective": f"{eff:.2f}",
                                "presets": "/".join(f"{v:g}" for v in frame_lw),
                            },
                        ),
                        object_ids=[pid],
                        gids=[gid],
                        detail={"effective_pt": _r2(eff)},
                        worse=min(abs(eff - v) for v in frame_lw),
                    )

        if role == "axis_label" and label_re and _is_drawn(el, hidden_legends):
            text = _field(el, "text")
            if isinstance(text, str) and text.strip() and not re.match(label_re, text.strip()):
                sink.add(
                    "axis-label-format",
                    f"坐标轴标题「{text.strip()[:30]}」不是规范的"
                    f"「{axis.get('label_format')}」形式",
                    message=(
                        "axisLabelFormat",
                        {"label": text.strip()[:30], "want": axis.get("label_format")},
                    ),
                    object_ids=[pid],
                    gids=[gid],
                    detail={"text": text.strip()[:60]},
                )

        if role in (
            "line",
            "scatter",
            "fill",
            "bar_series",
            "bar",
            "errorbar",
            "arrow_patch",
        ) and not (role == "bar_series" and gid in barred_series):
            # 柱形系列容器的 linewidth 是设置器（广播到每根柱）；柱已各自登记成 `bar`
            # 元素、各报各的，再量容器是同一处墨迹报两遍。茎叶 / 误差棒的成员没有登记成
            # 元素，容器就是唯一的被量对象，照旧量
            lw = _num(_field(el, "linewidth"))
            if lw is not None and presets and lw > 0:
                eff = lw * scale
                if all(abs(eff - v) > tol for v in presets):
                    sink.add(
                        "line-width-off-preset",
                        f"线宽最终有效值 {eff:.2f}pt 不在规范档位 "
                        f"{'/'.join(f'{v:g}' for v in presets)}pt 上",
                        message=(
                            "lineWidthOffPreset",
                            {
                                "effective": f"{eff:.2f}",
                                "presets": "/".join(f"{v:g}" for v in presets),
                            },
                        ),
                        object_ids=[pid],
                        gids=[gid],
                        detail={"effective_pt": _r2(eff)},
                        worse=min(abs(eff - v) for v in presets),
                    )
        if (
            min_lw > 0
            and _is_drawn(el, hidden_legends)
            and _is_data_line(el, role)
            and not (role == "bar_series" and gid in barred_series)
        ):
            lw = _num(_field(el, "linewidth"))
            if lw is not None and lw > 0:
                eff = lw * scale
                if eff < min_lw - 1e-9:
                    sink.add(
                        "line-width-below-min",
                        f"数据线宽最终有效值 {eff:.2f}pt，规范要求至少 {min_lw:g}pt",
                        message=(
                            "lineWidthBelowMin",
                            {"effective": f"{eff:.2f}", "min": f"{min_lw:g}"},
                        ),
                        object_ids=[pid],
                        gids=[gid],
                        detail={"effective_pt": _r2(eff)},
                        worse=min_lw - eff,
                    )
        if role == "legend_text" and _is_drawn(el, hidden_legends):
            # 图例项的示意线（ADR 0034）：**自定义**的那些自己是一份状态，宽度
            # 要过档位，且定位到图例项本身；跟随源的由源那条规则管着——再报
            # 一次是同一件事报两遍。没有源的项（binding 字段缺席）按自定义算
            lw = _num(_field(el, "handle_linewidth"))
            if lw is not None and presets and lw > 0 and _field(el, "binding") != "follow_source":
                eff = lw * scale
                if all(abs(eff - v) > tol for v in presets):
                    sink.add(
                        "line-width-off-preset",
                        f"图例示意线宽最终有效值 {eff:.2f}pt 不在规范档位 "
                        f"{'/'.join(f'{v:g}' for v in presets)}pt 上",
                        message=(
                            "lineWidthOffPreset",
                            {
                                "effective": f"{eff:.2f}",
                                "presets": "/".join(f"{v:g}" for v in presets),
                            },
                        ),
                        object_ids=[pid],
                        gids=[gid],
                        detail={"effective_pt": _r2(eff)},
                        worse=min(abs(eff - v) for v in presets),
                    )
        if role == "line":
            lines_by_axes.setdefault(ax, []).append(el)
        if role == "scatter":
            scatters_by_axes.setdefault(ax, []).append(el)

        if role in ("image", "colorbar"):
            cmap = _field(el, "cmap")
            if isinstance(cmap, str) and cmap:
                low = cmap.lower()
                if low in bad_cmaps:
                    sink.add(
                        "discouraged-colormap",
                        f"色谱 {cmap} 不是感知均匀的，规范推荐 "
                        f"{palette.get('recommended', 'Scientific colour maps')}",
                        message=(
                            "discouragedColormap",
                            {"cmap": cmap, "recommended": palette.get("recommended")},
                        ),
                        object_ids=[pid],
                        gids=[gid],
                        detail={"cmap": cmap},
                    )
                elif good_cmaps and low not in good_cmaps:
                    sink.add(
                        "palette-semantic",
                        f"色谱 {cmap} 不在推荐的科学色系里（按 sequential / "
                        f"diverging / categorical 语义选：{palette.get('url', '')}）",
                        message=("paletteSemantic", {"cmap": cmap, "url": palette.get("url")}),
                        object_ids=[pid],
                        gids=[gid],
                        detail={"cmap": cmap},
                    )

    for prefix, count in sorted(tick_labels.items()):
        if max_labels and count > max_labels:
            sink.add(
                "tick-label-count",
                f"{prefix} 有 {count} 个刻度标签，规范建议控制在 {max_labels} 个以内",
                message=("tickLabelCount", {"axis": prefix, "count": count, "max": max_labels}),
                object_ids=[pid],
                gids=[prefix],
                detail={"count": count},
                worse=count,
            )

    # --- 数据与编码客观不一致（V-001）：数学上可判定，进 warn；不自动修（改 symlog / 删点是科学决策） ---
    _check_log_axis_nonpositive(manifest, pid, hidden_legends, sink)
    # V-002 线性轴上柱的共同基线被截掉：同属这一档，同样不自动修（从 0 起还是改点图由作者定）
    _check_bar_baseline_truncated(manifest, pid, hidden_legends, sink)
    # 图例示意与它代表的曲线 / 柱看得见的样式对不上：同属客观不一致，进 warn；不自动修（见 `legend_style_diffs`）
    _check_legend_style_mismatch(manifest, pid, hidden_legends, sink)
    _check_legend_handle_style_mismatch(manifest, pid, hidden_legends, sink)
    # ADR 0219 关系层：误差线 ↔ 系列与同一条件跨子图（suggestion）；结论在 worker，这里只折叠（图例那条是上面的 legend-style-mismatch）
    _check_figure_relations(panel, manifest, pid, hidden_legends, sink)
    # V-018 画着数据、刻度是数字的坐标轴没有标题（G-032）：只给建议，不替用户起标题
    _check_axis_label_missing(manifest, pid, hidden_legends, sink)

    # --- 数据语义：只给建议，绝不替用户裁决 ---
    for ax, roles in sorted(roles_by_axes.items()):
        if "bar_series" in roles and "errorbar" not in roles:
            sink.add(
                "bar-without-errorbar",
                "柱状图没有误差棒——如果这些柱子是多次测量的均值，规范期望标出误差",
                message=("barWithoutErrorbar", {}),
                object_ids=[pid],
                gids=[ax],
            )
        lines = lines_by_axes.get(ax) or []
        if (
            any(_FIT_WORDS.search(str(_field(ln, "label") or "")) for ln in lines)
            and "fill" not in roles
        ):
            sink.add(
                "fit-without-ci",
                "有拟合曲线但没有置信区间填充带——投稿时通常要求给出拟合的不确定度",
                message=("fitWithoutCi", {}),
                object_ids=[pid],
                gids=[ax],
            )
        # 没有 marker 又共用同一种线型的曲线才分不开：实线 + 虚线本来就是这条
        # 建议给出的解法之一，两条线型各不相同时不响（教程 Fig1 就是这种图）
        # 点单独画成同色同数据的散点系列（数据出图的「点 + 折线」）也算这条线的 marker
        scatters = scatters_by_axes.get(ax) or []
        no_markers = len(lines) >= 2 and all(
            str(_field(ln, "marker") or "None") in ("None", "none", "")
            and not any(_scatter_marks_line(ln, sc) for sc in scatters)
            for ln in lines
        )
        styles = {str(_field(ln, "linestyle") or "-") for ln in lines}
        if no_markers and len(styles) < len(lines):
            sink.add(
                "palette-line-markers",
                f"{len(lines)} 条曲线全部没有 marker，黑白打印或色觉障碍读者难以区分，"
                "可考虑点线图或不同线型",
                message=("paletteLineMarkers", {"count": len(lines)}),
                object_ids=[pid],
                gids=[ax],
                detail={"lines": len(lines)},
                worse=len(lines),
            )


def _rects(spec: dict) -> list[tuple[str, list[float], bool, str]]:
    out = []
    for o in spec.get("objects") or []:
        rect = [float(v) for v in (o.get("rect_mm") or [0, 0, 0, 0])]
        out.append((o.get("id", ""), rect, bool(o.get("hidden")), o.get("type", "")))
    return out


def _check_geometry(spec: dict, sink: _Sink) -> None:
    page = spec.get("page") or {}
    pw = _num_or(page.get("w_mm"), 0.0)
    ph = _num_or(page.get("h_mm"), 0.0)
    margin = _num_or(page.get("margin_mm"), 0.0)
    items = _rects(spec)
    visible = [(i, r, t) for i, r, hidden, t in items if not hidden]

    out = [
        i
        for i, r, _t in visible
        if r[0] < -EPS_MM
        or r[1] < -EPS_MM
        or r[0] + r[2] > pw + EPS_MM
        or r[1] + r[3] > ph + EPS_MM
    ]
    if out:
        sink.add(
            "out-of-page",
            "对象超出页面范围，超出部分不会出现在成图里",
            message=("outOfPage", {}),
            object_ids=out,
        )
    if margin > 0:
        inside = [i for i, r, _t in visible if i not in set(out)]
        near = [
            i
            for i, r, _t in visible
            if i in set(inside)
            and (
                r[0] < margin - EPS_MM
                or r[1] < margin - EPS_MM
                or r[0] + r[2] > pw - margin + EPS_MM
                or r[1] + r[3] > ph - margin + EPS_MM
            )
        ]
        if near:
            sink.add(
                "outside-margin",
                f"对象越过了 {margin:g}mm 安全区页边距",
                message=("outsideMargin", {"margin": f"{margin:g}"}),
                object_ids=near,
            )

    panels = [(i, r) for i, r, t in visible if t == "panel"]
    hit: list[str] = []
    for a in range(len(panels)):
        for b in range(a + 1, len(panels)):
            (ia, ra), (ib, rb) = panels[a], panels[b]
            w = min(ra[0] + ra[2], rb[0] + rb[2]) - max(ra[0], rb[0])
            h = min(ra[1] + ra[3], rb[1] + rb[3]) - max(ra[1], rb[1])
            if w > 0 and h > 0 and w * h > 1:
                for i in (ia, ib):
                    if i not in hit:
                        hit.append(i)
    if hit:
        sink.add(
            "overlap",
            "面板互相重叠，确认是有意的压盖再导出",
            message=("overlap", {}),
            object_ids=hit,
        )

    hidden = [i for i, _r, is_hidden, _t in items if is_hidden]
    if hidden:
        sink.add("hidden", "隐藏的对象不会出现在导出中", message=("hidden", {}), object_ids=hidden)


#: 覆盖 oracle 按进程缓存：一次预检要过很多段文字，而它只是一次 JSON 读盘。
_COVERAGE: glyphplan.Coverage | None = None


def _canvas_coverage() -> glyphplan.Coverage:
    global _COVERAGE
    if _COVERAGE is None:
        _COVERAGE = glyphplan.canvas_coverage()
    return _COVERAGE


#: 画布上判线宽下限的对象类型（ADR 0208 §四 第 7 条：所有画布上的箭头 / 形状 / 路径都管，
#: 包括用户自己画的）。严格同源对：`preflight.ts` 的 `CANVAS_STROKE_TYPES`。
CANVAS_STROKE_TYPES = ("arrow", "shape", "path")


def _check_canvas_strokes(spec: dict, profile: dict, sink: _Sink) -> None:
    """画布对象的描边 < 期刊线宽下限（`min_line_width_pt`）→ `line-width-below-min`。

    与数据线同一条检查（期刊的最小线宽不分是谁画的），严重级别与期刊抬级照旧；文案另一句。
    画布对象的 `stroke_pt` 已是页面上的绝对 pt（拖图时标注的线宽已按比例写回），不再乘缩放。
    `stroke_pt` 缺席 = 这个对象没有画得出的描边（关了描边 / 描边全透明），不判；等于下限不报。"""
    min_lw = _num(profile.get("min_line_width_pt")) or 0.0
    if min_lw <= 0:
        return
    for o in spec.get("objects") or []:
        if o.get("hidden") or o.get("type") not in CANVAS_STROKE_TYPES:
            continue
        lw = _num(o.get("stroke_pt"))
        if lw is None or lw <= 0 or lw >= min_lw - 1e-9:
            continue
        sink.add(
            "line-width-below-min",
            f"画布上的线条线宽 {lw:.2f}pt，规范要求至少 {min_lw:g}pt",
            message=("canvasLineWidthBelowMin", {"effective": f"{lw:.2f}", "min": f"{min_lw:g}"}),
            object_ids=[o.get("id", "")],
            detail={"effective_pt": _r2(lw)},
            worse=min_lw - lw,
        )


def _check_texts(spec: dict, profile: dict, sink: _Sink) -> None:
    strict = _num_or(
        profile.get("min_effective_font_size_pt"), profiles_mod.FALLBACK_MIN_FONT_SIZE_PT
    )
    floor = _num_or(
        profile.get("absolute_min_font_size_pt"), profiles_mod.FALLBACK_MIN_FONT_SIZE_PT
    )
    cjk = profile.get("cjk_fallback") or {}
    fam = profile.get("font_family") or {}
    accepted = {str(x).lower() for x in (fam.get("latin_accepted") or [])}
    flagged = {str(x).lower() for x in (fam.get("latin_substitutes_flagged") or [])}
    sans = _sans_advice(profile)
    for t in spec.get("texts") or []:
        if t.get("hidden"):
            continue
        tid = t.get("id", "")
        size = _num_or(t.get("size_pt"), 0.0)
        # 画布标注的 size_pt 已经是页面上的绝对 pt：不再乘 scale
        if size < floor - profiles_mod.FONT_FLOOR_TOL_PT:
            sink.add(
                "font-below-absolute-floor",
                f"画布文字 {size:g}pt 低于绝对下限 {floor:g}pt",
                message=("textBelowFloor", {"size": f"{size:g}", "floor": f"{floor:g}"}),
                object_ids=[tid],
                detail={"effective_pt": _r2(size), "floor_pt": floor},
                worse=-size,
            )
        elif size < strict - profiles_mod.FONT_FLOOR_TOL_PT:
            sink.add(
                "font-too-small",
                f"画布文字 {size:g}pt 低于规范下限 {strict:g}pt",
                message=("textTooSmall", {"size": f"{size:g}", "min": f"{strict:g}"}),
                object_ids=[tid],
                detail={"effective_pt": _r2(size), "min_pt": strict},
                worse=-size,
            )
        _advise_font(profile, size, sink, {"object_ids": [tid]}, size)
        # 字体族：画布文字现在也能各设各的（不再是「全文档一个字体」），
        # 于是规范里那条族约束必须看得见它们——**新增一条能违反规则的路，
        # 就要同时把检查的范围扩到那条路上**，否则规范窄过了它想守的东西。
        family = str(t.get("font_family") or "")
        if family and sans is not None and profiles_mod.is_serif_font_name(family):
            _add_serif_advice(sans, family, sink, {"object_ids": [tid]}, canvas=True)
        if family and accepted and family.lower() not in accepted:
            known = family.lower() in flagged
            sink.add(
                "font-family-substituted",
                f"画布文字用的是 {family}，规范要求 {fam.get('latin', 'Times New Roman')}"
                + ("（该字体是常见的替代品）" if known else ""),
                message=(
                    ("textFontFamilySubstitutedKnown" if known else "textFontFamilySubstituted"),
                    {"family": family, "want": fam.get("latin")},
                ),
                object_ids=[tid],
                detail={"family": family},
            )
        # 字形覆盖：量的是**渲染表示**（标记拆掉、该合成的已合成），
        # 判据与前端 `glyphPlan.ts` 同源，读同一张生成的覆盖表。
        gone, subst = (
            ([], [])  # 用户脸的覆盖表在本机、不在批准集合里：不拿批准表冒充（ADR 0164）
            if t.get("source_font_in_use")
            else glyphplan.text_diagnostics(
                str(t.get("text") or ""),
                _canvas_coverage(),
                t.get("interpretation"),
                text_format=t.get("text_format"),
            )
        )
        if gone:
            shown = "".join(gone)
            sink.add(
                "glyph-missing",
                f"画布文字有字符画不出来，导出后是方框：{shown}",
                message=("textGlyphMissing", {"chars": shown, "count": str(len(gone))}),
                object_ids=[tid],
                detail={"chars": gone, "family": family},
                worse=len(gone),
            )
        if subst:
            shown = "".join(subst)
            sink.add(
                "glyph-substituted",
                f"画布文字有字符不是用所选字体画的（自动回退）：{shown}",
                message=("textGlyphSubstituted", {"chars": shown, "count": str(len(subst))}),
                object_ids=[tid],
                detail={"chars": subst, "family": family},
            )
        if has_cjk(t.get("text")) and cjk.get("required") and not cjk.get("accepted"):
            sink.add(
                "cjk-fallback-missing",
                "画布中文文字没有可用的中文字体 fallback",
                message=("textCjkFallbackMissing", {}),
                object_ids=[tid],
            )
        # 原图字体（ADR 0164）此刻在这台机器上用不了：名字保留、导出按 `font_family` 的批准族画；
        # 事实由 spec 带进来（本机状态只有后端 `/api/source-fonts/status` 说了算），与 TS 侧同源。
        gone_font = t.get("source_font_missing")
        if isinstance(gone_font, dict) and gone_font.get("family"):
            sf_family = str(gone_font["family"])
            sf_reason = str(gone_font.get("reason") or "")
            sink.add(
                "source-font-unavailable",
                f"画布文字用的字体 {sf_family} 在这台电脑上用不了（{sf_reason}），导出按 {family or 'serif'} 画",
                message=(
                    _SOURCE_FONT_MESSAGES.get(sf_reason, _SOURCE_FONT_MESSAGES["unreadable"]),
                    {"font": sf_family, "fallback": family or "serif"},
                ),
                object_ids=[tid],
                detail={"font": sf_family, "reason": sf_reason},
            )
        # 排不出来的公式：导出按源码原样画并给 `math_unrenderable` 警告；这里让它进问题清单。
        # 事实由 spec 带进来（求值器纯函数、不起排版进程）；与 TS 侧同源。
        bad = [e for e in (t.get("math_errors") or []) if isinstance(e, dict) and "src" in e]
        if bad:
            sink.add(
                "math-unrenderable",
                f"画布文字里有 {len(bad)} 个公式排不出来，导出时按源码原样画：{_math_shown(bad[0]['src'])}",
                message=(
                    "textMathUnrenderable",
                    {
                        "count": str(len(bad)),
                        "src": _math_shown(bad[0]["src"]),
                        "why": _math_why(bad[0].get("why")),
                    },
                ),
                object_ids=[tid],
                detail={
                    "formulas": [
                        {"src": str(e["src"]), "why": _math_why(e.get("why"))} for e in bad
                    ]
                },
                worse=len(bad),
            )


#: 原图字体用不了的原因 → 文案 key（`sourcefont.REASONS` + 前端自己的 `unsupported`；↔ `web/src/lib/preflight.ts`
#: 的 `SOURCE_FONT_MESSAGES`，两侧逐项相同，看护 `tests/test_preflight_source_font.py`）
_SOURCE_FONT_MESSAGES = {
    "not_found": "textSourceFontNotFound",
    "embedding_restricted": "textSourceFontEmbeddingRestricted",
    "too_large": "textSourceFontTooLarge",
    "unsupported_format": "textSourceFontUnsupportedFormat",
    "unreadable": "textSourceFontUnreadable",
    "invalid": "textSourceFontInvalid",
    "unsupported": "textSourceFontUnsupported",
}


def _math_shown(src: object) -> str:
    """公式源码在文案里的样子：`$…$`，过长截断（与 TS 侧 `mathShown` 同源）。"""
    one = " ".join(str(src).split())
    return f"${one[:40] + '…' if len(one) > 40 else one}$"


def _math_why(why: object) -> str:
    """排不出的原因：折成单行、截到 80 字（与 TS 侧 `mathWhy` 同源）。"""
    one = " ".join(str(why or "").split())
    return one[:80] + "…" if len(one) > 80 else one


def _clip_rect(el: dict) -> tuple[float, float, float, float] | None:
    """元素的裁剪框（figure 分数、top-origin）；没有 / 读不懂回 None = 不裁。

    产生者只有 `engine/manifest._clip_bbox()` 一处；与 TS 侧 `clipRect` 同源。
    """
    rect = el.get("clip_bbox")
    if not isinstance(rect, (list, tuple)) or len(rect) != 4:
        return None
    try:
        cx, cy, cw, ch = (float(v) for v in rect)
    except (TypeError, ValueError):
        return None
    if not all(math.isfinite(v) for v in (cx, cy, cw, ch)):
        return None
    return cx, cy, cw, ch


def element_overflow(el: dict, w_mm: float, h_mm: float) -> tuple[str, float] | None:
    """一个元素探出图幅最糟的那一边：`(side, 毫米数)`；没探出（或不查）回 None。

    这是 `element-outside-figure` 的**逐元素判据**，`_check_panel_clipping` 与
    保留式规范化的 B0 对比（`engine/normalize.py`——它要知道**每个**元素各探出
    多少，而 `_Sink` 按检查 id 聚合只留最糟的一条）共用这一份。判据的主语是
    「真画出来的那部分」：bbox 先折进 `clip_bbox`，见下面的说明。
    """
    if el.get("role") in _CLIP_SKIP_ROLES:
        return None
    if _field(el, "visible") is False:
        return None
    bbox = el.get("bbox")
    if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
        return None
    try:
        x, y, w, h = (float(v) for v in bbox)
    except (TypeError, ValueError):
        return None
    if not all(math.isfinite(v) for v in (x, y, w, h)):
        return None
    # **判据的主语是「真画出来的那部分」，不是「数据到哪儿」。** manifest 的
    # bbox 对曲线 / 散点 / 填充这类元素是**未裁剪的整个数据范围**（离群点、
    # 显式收窄的 xlim 都会撑大它），而 matplotlib 在 `clip_bbox` 处把它切掉，
    # 框外一笔都不画。不折进来的话，一个 x=1e3 而 xlim=(0,1) 的离群散点会报出
    # 几万毫米的阻断级「超出图幅」，可图幅边界处根本没有任何本该显示的内容被
    # 切掉。`clip_bbox` 缺席 = 不裁——`clip_on=False` 的文字 / 标注 / 图例正是
    # 如此，它们真的会画到图幅外，照旧要报。
    clipped = _clip_rect(el)
    if clipped is not None:
        cx, cy, cw, ch = clipped
        x0, y0 = max(x, cx), max(y, cy)
        x1, y1 = min(x + w, cx + cw), min(y + h, cy + ch)
        if x1 <= x0 or y1 <= y0:
            return None  # 整个被裁掉了，一笔墨都没画出来
        x, y, w, h = x0, y0, x1 - x0, y1 - y0
    # 四边各自探出多少（图自身 mm）；取最糟的一边，并列时取先出现的
    side, over = "left", -x * w_mm
    for cand, amount in (
        ("top", -y * h_mm),
        ("right", (x + w - 1.0) * w_mm),
        ("bottom", (y + h - 1.0) * h_mm),
    ):
        if amount > over:
            side, over = cand, amount
    if over <= FIGURE_CLIP_EPS_MM:
        return None
    return side, _r2(over)


def _check_panel_clipping(panel: dict, sink: _Sink) -> None:
    """图内元素超出图幅——导出时超出的部分会被**静默**裁掉（审计 T14）。

    live 图的框是这张图的图幅：没有 `bbox_inches` 的脚本是 figsize，按 `bbox_inches` 存盘的
    是 savefig 裁出来的那个框（ADR 0098；以前一律按 figsize，tight 图紧贴图幅的轴标题在预览
    与导出里被切掉半截，审计 T14）。伸出图幅的元素在导出里会被静默裁掉——用户编辑让它伸出去、
    或升级前的排版仍按 figsize（`figure.frame = "figsize"`）。这条规则就是那句话。

    判据：bbox **先折进 `clip_bbox`**（matplotlib 真会画出来的那部分），再看四边
    超出 [0, 1] 多少、折成图自身 mm 后大于 `FIGURE_CLIP_EPS_MM` 就报；一个元素
    只报最糟的那一边。与 TS 侧 `checkPanelClipping` 逐条同源（golden vectors 看护）。
    """
    manifest = panel.get("manifest")
    if not isinstance(manifest, dict):
        return
    size = manifest.get("size_mm") or [0.0, 0.0]
    w_mm = _num_or(size[0] if len(size) > 0 else None, 0.0)
    h_mm = _num_or(size[1] if len(size) > 1 else None, 0.0)
    if w_mm <= 0 or h_mm <= 0:
        return
    pid = panel.get("id", "")
    for el in manifest.get("elements") or []:
        hit = element_overflow(el, w_mm, h_mm)
        if hit is None:
            continue
        side, over = hit
        sink.add(
            "element-outside-figure",
            f"元素超出图幅 {over:g} mm（{side}），导出时超出的部分会被裁掉",
            message=("elementOutsideFigure", {"mm": f"{over:g}"}),
            object_ids=[pid],
            gids=[str(el.get("gid", ""))],
            detail={"overflow_mm": over, "side": side},
            worse=over,
        )


#: 干涉检测（V-011）折进预检时，「确定」压住数据的图例永远排在「只是风险」前面：排名 = 命中数 + 这个数。
#: 聚合项只留最糟那次的文案与 detail，不加这一档的话 3 个风险目标会压过 1 个确定目标，聚合项就说成「可能」。
#: 与 `web/src/lib/interference.ts` 的 `CERTAIN_RANK` 同值（golden `interference-*` 看护）。
INTERFERENCE_CERTAIN_RANK = 1_000_000


def _check_panel_interference(panel: dict, profile: dict, sink: _Sink) -> None:
    """V-011：真实渲染几何上的干涉（文字互相重叠 / 文字压到别的子图 / 图例压住数据）接进常规预检。

    判据只有 `engine/interference.detect` 一份（MCP 与保留式规范化逐对用的也是它），这里只把它
    逐对的结果折进 `_Sink`：

    * `text-overlap`：两段文字都是主语（gids 两个）；排名 = 重叠面积。
    * `text-over-axes`：主语是那段伸出去的文字，被压的子图写进 `detail.against`；排名 = 面积。
    * `legend-over-data`：主语是图例，被压的数据在 `detail.targets`；「确定 / 风险」原样保留
      （`detail.certain`、两种文案），排名让确定的恒大于风险。

    文案不带 gid（问题行的主语已经是那个元素，界面不出现内部标识）；毫米数沿用 `detect` 自己
    格式化好的那两个参数。与 `preflight.ts` 的 `checkPanelInterference` 逐条同源。
    """
    manifest = panel.get("manifest")
    if not isinstance(manifest, dict):
        return
    pid = panel.get("id", "")
    # 只把**会改变结果**的那几对交给 `_Sink`：带来新主语、让某个主语或这一面板更糟的。其余各对在 `_Sink`
    # 里本来就是空操作（主语已在、排名不更大），跳过它们结论逐字不变——几十段文字压成一团时（每面板几百对）
    # 每对一次 `add` 是这条检查的大头。与 `preflight.ts` 的 `checkPanelInterference` 同一规则。
    seen: dict[tuple[str, str], float] = {}
    top: dict[str, float] = {}

    def changes(cid: str, subjects: list[str], worse: float) -> bool:
        hit = False
        for g in subjects:
            prev = seen.get((cid, g))
            if prev is None or worse > prev:
                seen[(cid, g)] = worse
                hit = True
        if cid not in top or worse > top[cid]:
            top[cid] = worse
            hit = True
        return hit

    def keep(cid: str, a: str, b: str, area: float) -> bool:
        # 文字重叠两段文字都是主语；压到别的子图只有那段文字（b 是被压的子图）
        subjects = [a, b] if cid == interference_mod.CHECK_TEXT_OVERLAP else [a]
        return changes(cid, subjects, area)

    for it in interference_mod.detect(manifest, profile, panel_id=pid, keep=keep):
        cid = it["id"]
        gids = list(it.get("gids") or [])
        detail = dict(it.get("detail") or {})
        params = (it.get("message") or {}).get("params") or {}
        if cid == interference_mod.CHECK_LEGEND_OVER_DATA:
            rank = len(detail.get("targets") or []) + (
                INTERFERENCE_CERTAIN_RANK if detail.get("certain") else 0
            )
            if not changes(cid, gids[:1], rank):
                continue
        else:
            rank = _num_or(detail.get("overlap_mm2"), 0.0)
        if cid == interference_mod.CHECK_TEXT_OVERLAP:
            sink.add(
                "text-overlap",
                it["text"],
                message=("interferenceTextOverlap", {"w": params.get("w"), "h": params.get("h")}),
                object_ids=[pid],
                gids=gids,
                detail=detail,
                worse=rank,
            )
        elif cid == interference_mod.CHECK_TEXT_OVER_AXES:
            detail["against"] = gids[1] if len(gids) > 1 else ""
            sink.add(
                "text-over-axes",
                it["text"],
                message=("interferenceTextOverAxes", {"w": params.get("w"), "h": params.get("h")}),
                object_ids=[pid],
                gids=gids[:1],
                detail=detail,
                worse=rank,
            )
        elif cid == interference_mod.CHECK_LEGEND_OVER_DATA:
            certain = bool(detail.get("certain"))
            count = len(detail.get("targets") or [])
            sink.add(
                "legend-over-data",
                it["text"],
                message=(
                    "interferenceLegendOverData" if certain else "interferenceLegendOverDataRisk",
                    {"count": count},
                ),
                object_ids=[pid],
                gids=gids[:1],
                detail=detail,
                worse=rank,
            )


#: 画布文字压住图内文字（ux31 第 8 条）：主语是**画布上的文字对象的框**（含序号）与**面板内由精确 manifest 给出的
#: 文字元素在页面上的框**。两个方向上都至少咬进这么多 mm 才算（吸收文字对象框比字形大一圈的余量）。
#: 与 `web/src/lib/preflight.ts` 的 `CANVAS_TEXT_MIN_OVERLAP_MM` / `CANVAS_TEXT_OVER_ROLES` 同值（golden `canvas-text-*`）。
CANVAS_TEXT_MIN_OVERLAP_MM = 0.5
CANVAS_TEXT_OVER_ROLES = ("ticklabel", "axis_label", "legend_text", "title", "text")


def _rect4(value: object) -> tuple[float, float, float, float] | None:
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        return None
    try:
        x, y, w, h = (float(v) for v in value)
    except (TypeError, ValueError):
        return None
    if not all(math.isfinite(v) for v in (x, y, w, h)):
        return None
    return x, y, w, h


def _overlap_mm(a: tuple[float, float, float, float], b: tuple[float, float, float, float]):
    """两个 [x, y, w, h] 的重叠宽高（mm）；不相交回 (0, 0)。"""
    w = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
    h = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
    return (w, h) if w > 0 and h > 0 else (0.0, 0.0)


def _panel_text_boxes(panel: dict) -> list[tuple[str, tuple[float, float, float, float]]] | None:
    """面板里画出来的文字元素在页面上的框 `(gid, [x, y, w, h])`；**判不了回 None**（调用方报「无法核验」，不假装判过）。

    能判的条件：矢量面板、有这张面板自己那份精确 manifest（不是显示回退借来的，ADR 0017）、没有旋转 / 翻转。
    分数坐标摊在「整张图」的页面矩形上（`figure_rect_mm`，缺席 = `rect_mm`），再与可见框求交（裁剪窗外的字画布上看不见）。
    """
    if panel.get("kind") == "raster" or panel.get("transformed") or panel.get("manifest_borrowed"):
        return None
    manifest = panel.get("manifest")
    if not isinstance(manifest, dict):
        return None
    visible = _rect4(panel.get("rect_mm"))
    full = _rect4(panel.get("figure_rect_mm")) or visible
    if visible is None or full is None or full[2] <= 0 or full[3] <= 0:
        return None
    hidden = _hidden_legends(manifest)
    out: list[tuple[str, tuple[float, float, float, float]]] = []
    for el in manifest.get("elements") or []:
        if el.get("role") not in CANVAS_TEXT_OVER_ROLES or not _is_drawn(el, hidden):
            continue
        b = _rect4(el.get("bbox"))
        if b is None:
            continue
        page = (full[0] + b[0] * full[2], full[1] + b[1] * full[3], b[2] * full[2], b[3] * full[3])
        x0, y0 = max(page[0], visible[0]), max(page[1], visible[1])
        x1 = min(page[0] + page[2], visible[0] + visible[2])
        y1 = min(page[1] + page[3], visible[1] + visible[3])
        if x1 > x0 and y1 > y0:
            out.append((str(el.get("gid", "")), (x0, y0, x1 - x0, y1 - y0)))
    return out


def _check_canvas_text_over_figure(spec: dict, sink: _Sink) -> None:
    """画布文字（含序号）压住图内文字：框与图内文字框在两个方向上都咬进 `CANVAS_TEXT_MIN_OVERLAP_MM` 以上。

    只有精确 manifest 才判；落在这张面板上却判不了的文字，报 `canvas-text-not-verifiable`（not_verifiable），
    不是通过。严格同源对：`web/src/lib/preflight.ts` `checkCanvasTextOverFigure`。
    """
    texts = []
    for t in spec.get("texts") or []:
        r = _rect4(t.get("rect_mm"))
        if not t.get("hidden") and r is not None:
            texts.append((t.get("id", ""), r))
    if not texts:
        return
    for panel in spec.get("panels") or []:
        if panel.get("hidden"):
            continue
        visible = _rect4(panel.get("rect_mm"))
        if visible is None:
            continue
        near = [(tid, r) for tid, r in texts if _overlap_mm(r, visible)[0] > 0]
        if not near:
            continue
        pid = panel.get("id", "")
        boxes = _panel_text_boxes(panel)
        if boxes is None:
            sink.add(
                "canvas-text-not-verifiable",
                "画布文字压在没有精确内容范围的图上，是否压住图内文字无法自动检查",
                message=("canvasTextNotVerifiable", {}),
                object_ids=[tid for tid, _r in near] + [pid],
            )
            continue
        for tid, r in near:
            for gid, box in boxes:
                w, h = _overlap_mm(r, box)
                if w < CANVAS_TEXT_MIN_OVERLAP_MM or h < CANVAS_TEXT_MIN_OVERLAP_MM:
                    continue
                # `_Sink` 把 gids 与 object_ids[0] 配对（与 web `Sink.record` 同源）：图内文字（有 gid）
                # 必须与面板成一条命中，画布文字（没有 gid）另成一条，两条都能在问题面板里点开定位（Codex #2709 P2）
                text = f"画布文字压住了图内文字 {w:.1f} × {h:.1f} mm"
                message = ("canvasTextOverFigureText", {"w": f"{w:.1f}", "h": f"{h:.1f}"})
                sink.add(
                    "canvas-text-over-figure-text",
                    text,
                    message=message,
                    object_ids=[pid],
                    gids=[gid],
                    detail={"overlap_mm2": _r2(w * h), "against": pid},
                    worse=w * h,
                )
                sink.add(
                    "canvas-text-over-figure-text",
                    text,
                    message=message,
                    object_ids=[tid],
                    worse=w * h,
                )


#: 各图字体不一致（ADR 0224 修订，#2902）：同一份排版里每张可判的面板有一个「正文字体」，两张以上不同就提示。
#: 面板的正文字体 = 它画出来的文字元素（这些角色）里按元素数取多数的实际族；R 图取 `drawn_family`（字体字段里引擎
#: 解析出的真实族），matplotlib 取元素的 `face`（`manifest.font_faces` 写入的实际解析族，`serif` 之类通用族名因此按真字体比），
#: 都没有才退回请求的 `fontfamily`。族名按 `_family_key` 折叠（大小写、空格 / 连字符、PostScript 后缀）。
#: 与 `web/src/lib/preflight.ts` 的 `FONT_CONSISTENCY_ROLES` / `familyKey` 同值（golden `figure-font-*`）。
FONT_CONSISTENCY_ROLES = ("title", "axis_label", "ticks", "ticklabel", "legend_text", "text")


def _family_key(name: str) -> str:
    """族名折叠键：小写、只留字母数字、去掉 PostScript 的 `psmt` 后缀（TimesNewRomanPSMT == Times New Roman）。"""
    key = "".join(c for c in name.lower() if c.isalnum())
    return key[: -len("psmt")] if key.endswith("psmt") and len(key) > 4 else key


def _panel_body_font(panel: dict) -> tuple[str, str] | None:
    """面板的正文字体 `(折叠键, 显示名)`；判不了（位图 / 无精确 manifest / 借来的 / 没有带字体的文字）回 None。"""
    if panel.get("hidden") or panel.get("kind") == "raster" or panel.get("manifest_borrowed"):
        return None
    manifest = panel.get("manifest")
    if not isinstance(manifest, dict):
        return None
    hidden = _hidden_legends(manifest)
    counts: dict[str, int] = {}
    shown: dict[str, str] = {}
    for el in manifest.get("elements") or []:
        if el.get("role") not in FONT_CONSISTENCY_ROLES or not _is_drawn(el, hidden):
            continue
        family = None
        for f in el.get("editable") or []:
            if f.get("prop") == "fontfamily":
                # 实际族优先级：R 的 `drawn_family` > 引擎解析出的真脸 `face`（matplotlib，`manifest.font_faces`）>
                # 请求的族名 `value`（`serif` 这类通用族名在不同图里可以解析成不同字体，不能当真身）
                drawn = f.get("drawn_family")
                face = el.get("face")
                if isinstance(drawn, str) and drawn:
                    family = drawn
                elif isinstance(face, str) and face:
                    family = face
                else:
                    family = f.get("value")
                break
        if not isinstance(family, str) or not family.strip():
            continue
        key = _family_key(family)
        if not key:
            continue
        counts[key] = counts.get(key, 0) + 1
        shown.setdefault(key, family)
    if not counts:
        return None
    best = sorted(counts, key=lambda k: (-counts[k], k))[0]
    return best, shown[best]


def _check_figure_font_consistency(spec: dict, sink: _Sink) -> None:
    """同一份排版里各图正文字体不同：一条命中，带上所有相关面板。严格同源对：`preflight.ts` `checkFigureFontConsistency`。"""
    fonts: list[tuple[str, str, str]] = []
    for panel in spec.get("panels") or []:
        body = _panel_body_font(panel)
        if body is not None:
            fonts.append((panel.get("id", ""), body[0], body[1]))
    if len({key for _pid, key, _name in fonts}) < 2:
        return
    names = sorted({name for _pid, _key, name in fonts})
    sink.add(
        "figure-font-inconsistent",
        f"排版里各图的正文字体不一致：{'、'.join(names)}",
        message=("figureFontInconsistent", {"families": "、".join(names)}),
        object_ids=[pid for pid, _key, _name in fonts],
        detail={"families": names},
    )


def _check_missing_manifest(panel: dict, sink: _Sink) -> None:
    sink.add(
        "panel-text-not-verifiable",
        "矢量面板还没有引擎 manifest（未渲染 / 非脚本产物），图内文字字号与字体无法自动核验",
        message=("panelTextNotVerifiable", {}),
        object_ids=[panel.get("id", "")],
    )


def run(spec: dict, profile: dict, *, with_interference: bool = False) -> list[dict]:
    """跑一遍预检，返回问题清单（顺序即报告顺序）。

    `with_interference=True`：把干涉检测（V-011）折进聚合清单——与画布 / 导出对话框的 TS 求值器
    （`preflight.ts` 的 `runSpec`，那一侧恒开）同一份输出，golden 对拍按 True 生成。**默认关**：Python 这边的
    生产调用方（保留式规范化 / 按规范修图的事务、改图验收、MCP 桥）都已经逐对调 `interference.detect`，
    它们按 `(规则, gid)` 配对前后两份清单，聚合项混进来会把同一次碰撞报两遍、还会被当成新增的确定性干涉挡掉
    事务；而**已经发出去的插件**的桥调的是不带参数的 `run()`（插件只设引擎下限），默认开着它们改不到。
    """
    sink = _Sink(profile)
    _check_page(spec, profile, sink)
    for panel in spec.get("panels") or []:
        if panel.get("hidden"):
            continue
        _check_panel_state(panel, sink)
        if panel.get("kind") == "raster":
            _check_panel_raster(panel, profile, sink)
        elif not isinstance(panel.get("manifest"), dict):
            _check_missing_manifest(panel, sink)
        else:
            _check_panel_fonts(panel, profile, sink)
            _check_panel_axes(panel, profile, sink)
            _check_panel_clipping(panel, sink)
            if with_interference:
                _check_panel_interference(panel, profile, sink)
    _check_texts(spec, profile, sink)
    _check_panel_labels(spec, profile, sink)
    _check_canvas_strokes(spec, profile, sink)
    _check_canvas_text_over_figure(spec, sink)
    _check_figure_font_consistency(spec, sink)
    _check_geometry(spec, sink)
    return sink.result()


def summarize(issues: list[dict]) -> dict:
    """按等级分组 + 计数。MCP 与导出对话框都用它做「能不能导出」的判据。"""
    buckets: dict[str, list[dict]] = {s: [] for s in profiles_mod.SEVERITIES}
    for issue in issues:
        buckets.setdefault(issue["severity"], []).append(issue)
    return {
        "errors": buckets["error"],
        "warnings": buckets["warn"],
        "not_verifiable": buckets["not_verifiable"],
        "suggestions": buckets["suggestion"],
        "counts": {k: len(v) for k, v in buckets.items()},
        "blocking": len(buckets["error"]) > 0,
    }


def spec_from_manifest(
    manifest: dict,
    *,
    panel_id: str = "figure",
    kind: str = "pdf",
    scale: float = 1.0,
    page: dict | None = None,
) -> dict:
    """单张 figure（MCP 路径）→ figure spec。页面就是 figure 自己的尺寸。"""
    size = manifest.get("size_mm") or [0.0, 0.0]
    w, h = float(size[0]) * scale, float(size[1]) * scale
    rect = [0.0, 0.0, w, h]
    return {
        "page": {"w_mm": round(w, 4), "h_mm": round(h, 4), "margin_mm": 0.0},
        "panels": [
            {
                "id": panel_id,
                "name": manifest.get("stem", panel_id),
                "kind": kind,
                "rect_mm": rect,
                "scale": scale,
                "manifest": manifest,
                "px_w": None,
                "missing": False,
                "stale": False,
                "render_error": None,
                "unapplied_overrides": 0,
                "hidden": False,
            }
        ],
        "texts": [],
        "objects": [{"id": panel_id, "type": "panel", "rect_mm": rect, "hidden": False}],
    }
