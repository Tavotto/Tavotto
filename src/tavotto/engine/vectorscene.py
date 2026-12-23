"""Agent 往排版里加矢量元素：图的几何 → 锚点 → 求解（ADR 0208 §一–§三；第 1 期的贯通切片）。

**分工**：Agent 只说「画什么、挂在哪、和谁什么关系」，这里确定性地算出毫米坐标（不调模型），产物交给
`engine/agentobjects.validate_new_objects` 校验后才算数。核对（在导出几何上量）在第 1 期下一块。

坐标与真值：
- 图内元素的框与数据点**都取同一次导出绘制**：`export(..., data_points=…)` 回的 `draw_manifest` 与 `data_points`
  （tight / constrained 下 PNG 预览与 PDF 成品差零点几毫米，对齐的真值是成品；见 `wireproto` 的 `data_points`）。
- 图幅分数 → 画布毫米：`panel_point_to_page`，与前端 `canvas/elementGeometry.elementRectOnPage` 逐步同源
  （`panelFullRect` 的裁剪 + `panelContentTransform` 的先翻转后旋转），golden `tests/golden/vectorscene_vectors.json`。

这一版支持的描述（闭集，随第 1 期的真实任务夹具扩）：
- 锚点 `anchor`：`{"data": {"panel", "axes", "x", "y"}}`（数据点）、`{"element": {"panel", "gid", "point"}}`
  （元素框的 9 个方位点，或曲线 / 散点序列的 `first` / `last` 数据点）、`{"panel": {"id", "point"}}`（子图框的方位点）、`{"item": {"name", "point"}}`（本批里先声明的元素；本批里没有这个名字时，找画布上已有对象的显示名 / 组名——用场景 `annotations[].name` / `groups[].name` 给的名字，`referable: false` 的重名回 `ambiguous_ref`）；
- 元素：`{"kind": "arrow", "name", "from": 位置, "to": 位置, ...样式}`、`{"kind": "text", "name", "text", "at": 位置,
  "attach": 方位, ...样式}`、`{"kind": "shape", "name", "shape", "at": 位置, "size_mm": [w, h], "attach": 方位, ...样式}`
  （圈出一个点、框一块区域）、`{"kind": "bracket", "name", "between": [位置, 位置], "side": "above"|"below", "gap_mm",
  "tick_mm"}`（显著性括号：开口朝向两个点，横线在较高的那个点之上留 `gap_mm`）、`{"kind": "connector", "name", "from",
  "to", "route": "straight"|"elbow-h"|"elbow-v"}`（连线，直角折线先横后竖 / 先竖后横，末端缺省带箭头）、
  `{"kind": "box", "name", "fit": [目标…], "padding_mm"}`（框住一组：子图 / 图内元素 / 本批元素的并集外扩内边距）；
  位置 = `{"anchor": 锚点, "offset_mm": [dx, dy]}`（偏移可省）；目标 = `{"panel": {"id"}}` / `{"element": {"panel", "gid"}}` /
  `{"item": {"name"}}`。产物只用现有对象类型（箭头 / 文字 / 形状 / 路径），路径只有直线段、锚点最少。
"""

from __future__ import annotations

import math
import re
from typing import Any

PT_TO_MM = 25.4 / 72.0

#: 画布对象名表里「这个名字指到了不止一个对象」的标记（`canvas_items`；锚点解析回 `ambiguous_ref`）
from . import agentobjects, mechcheck, packing, scenecurves, styletokens  # noqa: E402
from .vectorgeom import (  # noqa: E402 — 单一出处在 vectorgeom（避免 import 环）
    AMBIGUOUS,
    fit_path_box,
    rotate_about,
    rotated_box,
    to_path_object,
    world_subpaths,
)

#: 方位点 → 框内比例（x 向右、y 向下）
POINTS = {
    "nw": (0.0, 0.0),
    "n": (0.5, 0.0),
    "ne": (1.0, 0.0),
    "w": (0.0, 0.5),
    "center": (0.5, 0.5),
    "e": (1.0, 0.5),
    "sw": (0.0, 1.0),
    "s": (0.5, 1.0),
    "se": (1.0, 1.0),
}

#: 求解错误码（闭集）；结果只报码与定位，不回显输入内容
ERROR_CODES = (
    "bad_item",  # 元素描述的形状不对 / kind 不认识
    "duplicate_name",  # 两个元素同名
    "unknown_ref",  # 锚点指向不存在的子图 / 元素 / 本批元素（或引用了后面才声明的）/ 画布上不存在的对象名
    "ambiguous_ref",  # `item` 锚点的名字在画布上指到了不止一个对象（对象显示名 / 组名重名）：不猜，点名
    "anchor_unresolvable",  # 数据点换算不了（worker 回 unresolvable / 没回）
    "panel_transformed",  # 子图旋转或翻转过：这一版不给子元素锚点
    "bad_point",  # 方位名不认识
    "scene_stale",  # 场景指纹变了（文档被改、脚本重跑出了新图）：方案作废，重新读场景
    "needs_confirmation",  # 统计标注（星号 / n.s. / p 值 / n）没写明来自用户或数据：不由 Agent 编（ADR 0208 §四）
)

#: 统计标注的文字（ADR 0208 §四，维护者 2026-11-24 定）：只能来自用户的话或脚本 / 数据里的结果，
#: 描述里要写 `"provenance": "user" | "data"`；没写的整批不落地，回 `needs_confirmation`。
#: 只作用在 `is_stat_text` 压过空白的文字上（任意空白 → 单个空格、首尾无空白），所以空白一律写成 ` ?`（至多一个空格）：
#: 与原来的 `\s*` 在压过的文字上等价，又没有可回溯的空白重复（CodeQL py/polynomial-redos）。
_STAT_TEXT = re.compile(
    r"^(\*{1,4}|n\.? ?s\.?|ns)$|\bp ?[<>=≤≥]|\bp ?-? ?value|\bn ?= ?\d",
    re.IGNORECASE,
)
PROVENANCES = ("user", "data")


def is_stat_text(text: object) -> bool:
    """是不是统计标注文字。**先把任意空白压成单个空格再匹配**：`_STAT_TEXT` 里 `\\s*` 作用在用户 / 模型给的文字上，
    成千上万个制表符会让回溯正则变成多项式时间；压过之后正则里的空白只写成 ` ?`，匹配是线性的（语义不变——原来的 `\\s` 本来就把各种空白当一回事）。"""
    return bool(_STAT_TEXT.search(" ".join(str(text).split())))


#: 自由曲线、弯连线与批量重复的写法（标注工具与矢量编辑的说明共用这一段）
CURVE_DOC = (
    "curve 自由曲线：{kind: curve, name: mem, points: [[0, 6], [15, 0], [30, 6], [45, 12], [60, 6]], at: {anchor: …}}——points 是曲线依次经过的点（毫米，y 向下，只管形状；整条的外接框按 attach 贴到 at），"
    "自动连成平滑线，点取在峰、谷和转弯处即可（一般 5–12 个），尖角写 [x, y, corner]，smooth: false = 全是直线段；closed: true 首尾相接成轮廓，才能写 fill / fillOpacity；"
    "size_mm 可省（写了就把曲线缩放到这个大小，points 用任意单位）；另有 stroke、dash、headStart / headEnd（不闭合时）、rotationDeg、color、strokePt。"
    "connector 的 route: curve 是弯的连线，bend = 拱高 / 两端距离（−1–1，缺省 0.25；正数往行进方向左侧弯）。"
    "shape / curve 可带 repeat，一条画出很多个（各自独立可选、合成一组，只算一条）："
    "成片 repeat: {cols, rows, gap_mm: 1 或 [横, 纵], stagger?: true 错行, jitter_mm?: 随机抖动}，at / attach 说的是整片；"
    "沿线 repeat: {along: 本批先声明的曲线 / 形状名或画布对象名, count 或 gap_mm, side_mm?: 往左侧（闭合的往外侧）离开多远, turn?: true 随线转向}，不写 at。"
    "锚在它的 name 上 = 整批，锚在「name 3」上 = 第 3 个。"
)

#: 条目词汇的一份说明（给模型 / Agent 看的，**只此一处**）：`vectoredit.OPS_DOC` 的 `add` 从这里取。位置一律写锚点、不写毫米。
ITEMS_DOC = (
    "条目 {kind, name, …}：kind ∈ arrow {from, to, head?} / text {text, at, attach?, sizePt?, place?} / "
    "bracket {between: [位置, 位置], side?: above|below} / box {fit: [目标…], padding_mm?}（框住子图）/ "
    "connector {from, to, route?, bend?} / shape {shape, at, size_mm, fill?, strokePt?, color?, sides?, starRatio?, rotationDeg?, stroke?, repeat?} / "
    "curve {points, at, closed?, size_mm?, fill?, repeat?}；name 是本批内的局部名字。"
    "位置 = {anchor: …, offset_mm?}；anchor 只认 panel = {panel: {id: P1, point: nw|n|ne|w|center|e|sw|s|se}}、"
    "item = {item: {name, point}}（本批里先声明的条目；本批没有这个名字就找画布上已有对象的显示名或组名，用场景 annotations[].name / groups[].name 给的名字，重名的回 ambiguous_ref）；"
    "data = {data: {panel: P1, axes: 坐标轴的 gid, x, y}}（数据坐标上的点，如曲线的峰）、"
    "element = {element: {panel: P1, gid: 元素的 gid, point}}（图内元素的方位点：nw…se 是元素外框上的点、不是曲线的端点；曲线 / 散点序列的首个 / 末个数据点写 point: first / last，其余数据点用 data 锚点）——这两种只在场景里 `measured: true` 的子图上能用（gid 取场景 `scene`），没量过的会被拒。"
    "标签让位：文字锚在对象上（at 是 item 锚点）、没写 offset_mm / attach 的，引擎自动把它放在目标旁边不压叠的位置（上下左右各试几档间距，再不行加一根引线外移），"
    '放不下整批回 label_no_room 并点名「标签>被压的对象」；place: "fixed" 关掉让位（位置原样），place: ["e","n","s","w","in"] 的子集 = 指定优先序（右 / 上 / 下 / 左 / 目标内部）；目标是容器（椭圆 / 矩形，包着别的零件或比标签大得多，如细胞核）时标签默认先试写在里面（居中、贴内边、四角，不压里面的零件），不想要写 place: ["e","n"] 之类；写了 offset_mm / attach 的位置不动。'
    "shape 的 shape 取 rect（矩形）/ ellipse（椭圆，缺省）/ triangle（三角形）/ diamond（菱形）/ polygon（正多边形，sides 3–12，缺省 6）/ star（星形，sides 为角数 3–12，缺省 5，starRatio 内径比 0.05–0.95，缺省 0.382 即正五角星）；"
    "fill 写 #RRGGBB（缺省不填充）、stroke: false = 无描边（只填色的色块用它）、rotationDeg 顺时针度数 −360–360、绕形状中心转，size_mm 是转之前的外框。"
    "旗帜、徽标这类简单图形用 shape 逐个摆（位置写锚点加 offset_mm），不要用 text 凑。"
    "box 的 fit 是目标列表，每个目标是单键对象，如 [{panel: {id: P1}}]。"
    "显著性星号 / n.s. / p 值 / n 的文字必须写 provenance: user，且这段文字必须原样出现在用户的话里，否则不收。"
    "例：外框 {kind: box, name: frame, fit: [{panel: {id: P1}}]}；"
    '子图标注 {kind: text, name: tag, text: "(a)", at: {anchor: {panel: {id: P1, point: nw}}, offset_mm: [2, -3]}, attach: sw}；'
    "括号 {kind: bracket, name: br, between: [{anchor: {panel: {id: P1, point: nw}}}, {anchor: {panel: {id: P1, point: ne}}}], side: above}。"
    + CURVE_DOC
)


class SceneError(Exception):
    def __init__(
        self,
        code: str,
        item: str | None = None,
        detail: str | None = None,
        *,
        target: str | None = None,
        forward: bool = False,
    ):
        assert code in ERROR_CODES, code
        super().__init__(code)
        self.code, self.item, self.detail = code, item, detail
        #: `unknown_ref` 时缺的是哪个目标（条目名 / 子图短号）；`forward`：这个名字在本批里**后面**才声明
        self.target, self.forward = target, forward

    def as_dict(self) -> dict:
        out: dict[str, Any] = {"code": self.code}
        if self.item is not None:
            out["item"] = self.item
        if self.detail is not None:
            out["detail"] = self.detail
        if self.target is not None:
            out["target"] = self.target
        if self.forward:
            out["forward"] = True
        return out


# ------------------------------------------------------------------ 图幅分数 → 画布毫米


def panel_rotation(panel: dict) -> int:
    """与前端 `types/document.panelRotation` 同一条：按 90° 取整、归到 0 / 90 / 180 / 270。"""
    r = panel.get("rotation") or 0
    try:
        r = float(r)
    except (TypeError, ValueError):
        r = 0.0
    return int(((round(r / 90) % 4) + 4) % 4) * 90


def _rotate_vec(x: float, y: float, r: int) -> tuple[float, float]:
    """与前端 `rotateVec` 同一条（顺时针为正，y 向下）。"""
    if r == 90:
        return (-y, x)
    if r == 180:
        return (-x, -y)
    if r == 270:
        return (y, -x)
    return (x, y)


def panel_full_rect(panel: dict) -> tuple[float, float, float, float]:
    """与前端 `lib/elementGeom.panelFullRect` 同一条：面板未裁剪时的完整显示矩形（mm，内容坐标系）。"""
    c = panel.get("crop")
    rot = panel_rotation(panel)
    cw, ch = (panel["h"], panel["w"]) if rot in (90, 270) else (panel["w"], panel["h"])
    cx, cy = panel["x"] + panel["w"] / 2, panel["y"] + panel["h"] / 2
    return (
        cx - cw / 2 - ((c["x"] / c["w"]) * cw if c else 0.0),
        cy - ch / 2 - ((c["y"] / c["h"]) * ch if c else 0.0),
        cw / (c["w"] if c else 1.0),
        ch / (c["h"] if c else 1.0),
    )


def panel_rect_to_page(panel: dict, box: list | tuple) -> tuple[float, float, float, float]:
    """manifest 的分数框 → 页面上看得见的外接框（mm）。与前端 `elementRectOnPage` 逐步同源。"""
    fx, fy, fw, fh = (float(v) for v in box)
    full_x, full_y, full_w, full_h = panel_full_rect(panel)
    rot = panel_rotation(panel)
    sx = -1.0 if panel.get("flipH") else 1.0
    sy = -1.0 if panel.get("flipV") else 1.0
    cx, cy = panel["x"] + panel["w"] / 2, panel["y"] + panel["h"] / 2
    w, h = fw * full_w, fh * full_h
    ox, oy = _rotate_vec(
        (full_x + fx * full_w + w / 2 - cx) * sx, (full_y + fy * full_h + h / 2 - cy) * sy, rot
    )
    rw, rh = (h, w) if rot in (90, 270) else (w, h)
    return (cx + ox - rw / 2, cy + oy - rh / 2, rw, rh)


def panel_point_to_page(panel: dict, fx: float, fy: float) -> tuple[float, float]:
    """图幅分数点 → 画布毫米（零尺寸框的中心）。"""
    x, y, _w, _h = panel_rect_to_page(panel, (fx, fy, 0.0, 0.0))
    return (x, y)


def _box_point(box: tuple[float, float, float, float], point: str, item: str | None):
    if point not in POINTS:
        raise SceneError("bad_point", item, point)
    px, py = POINTS[point]
    return (box[0] + px * box[2], box[1] + py * box[3])


# ------------------------------------------------------------------ 锚点


def required_data_points(items: list) -> dict[str, list[dict]]:
    """这批描述要问 worker 的数据点，按子图分组（调用方对每个子图调一次 `export(..., data_points=…)`）。
    顺序稳定、去重；回包按同一顺序对上（`solve` 的 `panels[id]["data_points"]`）。"""
    out: dict[str, list[dict]] = {}
    for it in items if isinstance(items, list) else []:
        for anchor in _anchors_of(it):
            d = anchor.get("data") if isinstance(anchor, dict) else None
            if not isinstance(d, dict) or not isinstance(d.get("panel"), str):
                continue
            q = {"axes": d.get("axes"), "x": d.get("x"), "y": d.get("y")}
            reqs = out.setdefault(d["panel"], [])
            if q not in reqs:
                reqs.append(q)
    return out


def _anchors_of(it: object) -> list:
    if not isinstance(it, dict):
        return []
    found = []
    positions = [it.get(k) for k in ("from", "to", "at")]
    rep = it.get("repeat")
    if isinstance(rep, dict) and isinstance(rep.get("along"), str):  # 沿着谁排，就锚在谁身上
        positions.append({"anchor": {"item": {"name": rep["along"], "point": "center"}}})
    if isinstance(it.get("between"), list):
        positions += it["between"]
    for pos in positions:
        if isinstance(pos, dict) and isinstance(pos.get("anchor"), dict):
            found.append(pos["anchor"])
    return found


#: 没写 `fontFamily` 的画布文字按它渲染：与前端 `web/src/lib/typography.ts` 的 `CANVAS_TEXT_DEFAULT_FAMILY` 同一个值（同源对，
#: `tests/test_vector_edit_style_check.py` 逐字核对），核对 / 求解里不再各处手写 "serif"。
CANVAS_TEXT_DEFAULT_FAMILY = "serif"


def family_class(name: object) -> str:
    """图里的字体名 → 画布文字的三类族（`TextObject.fontFamily`）：含 mono → 等宽；含 serif 且不含 sans → 衬线；其余无衬线。"""
    n = str(name or "").lower()
    if "mono" in n or "courier" in n:
        return "monospace"
    if (
        "serif" in n
        and "sans" not in n
        or n in ("times", "times new roman", "stix", "cmr10", "dejavu serif")
    ):
        return "serif"
    return "sans-serif"


def _figure_family(panels: dict) -> str:
    """这批子图里最常见的文字字体族（三类之一）；没有文字就无衬线。"""
    counts: dict[str, int] = {}
    for p in panels.values():
        for el in (p.get("draw_manifest") or {}).get("elements", []):
            fam = _field(el, "fontfamily")
            if isinstance(fam, str):
                k = family_class(fam)
                counts[k] = counts.get(k, 0) + 1
    return max(counts, key=counts.get) if counts else "sans-serif"


class _Ctx:
    def __init__(self, panels: dict):
        self.family = _figure_family(panels)
        self.panels = panels  # id -> {"panel": PanelObject, "draw_manifest": …, "data_points": […], "requests": […]}
        self.items: dict[str, tuple[float, float, float, float]] = {}  # 已解出的本批元素的外接框
        self.shapes: dict[str, dict] = {}  # 已解出的本批元素的对象（沿线排列要它的真实走向）
        self.canvas_shapes: dict[str, dict] = {}  # 画布上已有对象：显示名 → 对象
        #: 画布上已落地对象的可引用名（对象显示名 / 组名）→ 外接框或 `vectorgeom.AMBIGUOUS`；本批优先，找不到才查它
        self.canvas_items: dict = {}
        #: 条目名 → 它的 `item` 锚点实际解析到的 `[(目标名, "batch" | "canvas")]`（`solve` 回给调用方算依赖）
        self.resolved: dict[str, list[tuple[str, str]]] = {}
        #: 本批里全部条目的名字（含还没解到的）：`unknown_ref` 时分辨「写在后面」与「根本没有」
        self.batch_names: set[str] = set()
        #: 页面毫米尺寸 `{"w", "h"}`（没给就不查页界）：端点文字的自动让位用
        self.page: dict | None = None


def _item_box(ctx: _Ctx, name: object, item: str) -> tuple[float, float, float, float]:
    """`item` 锚点的目标外接框：**同批优先**（含机理图条目；按声明顺序——还没声明的同名条目不算），再找画布上已有对象（显示名 / 组名）；
    找不到 `unknown_ref`、重名 `ambiguous_ref`。每次解析记进 `ctx.resolved[条目名]`：`(目标名, "batch" | "canvas")`——
    依赖（方案的 `depends_on`、持久锚点的 id）按**实际解析到的**算，不凭名字集合推断。"""
    box = ctx.items.get(name)  # type: ignore[arg-type]
    source = "batch"
    if box is None and isinstance(name, str):
        box = ctx.canvas_items.get(name)
        source = "canvas"
        if box == AMBIGUOUS:
            raise SceneError("ambiguous_ref", item, name)
    if box is None:
        raise SceneError(
            "unknown_ref",
            item,
            "item",
            target=name if isinstance(name, str) else None,
            forward=isinstance(name, str) and name in ctx.batch_names,
        )
    ctx.resolved.setdefault(item, []).append((str(name), source))
    return box  # type: ignore[return-value]


def _panel_of(ctx: _Ctx, pid: object, item: str) -> dict:
    if not isinstance(pid, str) or pid not in ctx.panels:
        raise SceneError("unknown_ref", item, "panel", target=pid if isinstance(pid, str) else None)
    return ctx.panels[pid]


def _require_untransformed(p: dict, item: str) -> None:
    panel = p["panel"]
    if panel_rotation(panel) or panel.get("flipH") or panel.get("flipV"):
        raise SceneError("panel_transformed", item)


#: 元素框本身就贴着墨迹的角色：文字类（`_text_ink_extent`）、坐标轴（绘图区）、图例、色条。
#: 其余元素的 `bbox` 是撑大过的点击热区（`manifest._padded_bbox`）或只是数据范围（散点不含标记大小），
#: 锚上去会差出零点几毫米——它们只认真实轮廓 `geometry.paths`。
INK_BOX_ROLES = (
    "axes",
    "title",
    "axis_label",
    "ticklabel",
    "legend",
    "legend_text",
    "text",
    "colorbar",
    "suptitle",
)


def element_ink_box(p: dict, gid: object, item: str) -> list[float]:
    """图内元素的**墨迹**框（图幅分数 [x, y, w, h]）：有真实轮廓取轮廓点的范围，文字 / 坐标轴类用 `bbox`，其余拒绝。"""
    el = next(
        (e for e in (p.get("draw_manifest") or {}).get("elements", []) if e.get("gid") == gid),
        None,
    )
    if el is None:
        raise SceneError("unknown_ref", item, "element")
    pts = [
        q
        for path in ((el.get("geometry") or {}).get("paths") or [])
        if isinstance(path, dict)
        for q in (path.get("points") or [])
        if isinstance(q, (list, tuple)) and len(q) == 2
    ]
    if pts:
        xs, ys = [float(q[0]) for q in pts], [float(q[1]) for q in pts]
        return [min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)]
    if el.get("role") in INK_BOX_ROLES and isinstance(el.get("bbox"), list):
        return [float(v) for v in el["bbox"]]
    raise SceneError("anchor_unresolvable", item, "no_ink_geometry")


#: element 锚点的两个「数据点」取值（不是外框方位点）：曲线 / 散点序列的首个 / 末个数据点。
ENDPOINT_POINTS = ("first", "last")
#: 有「数据点序列」的元素角色（`geometry.paths` 里点的顺序就是数据顺序）。其余（文字、图例、柱、填充……）没有，要求 first / last 就报错。
_SERIES_ROLES = ("line", "scatter")


def element_endpoint(p: dict, gid: object, which: str, item: str) -> tuple[float, float]:
    """线 / 散点序列的首个 / 末个数据点的**页面毫米**坐标（与 `panel_point_to_page` 同一条换算）。

    点取 manifest 元素的 `endpoints`（`pathgeom.series_endpoints`：序列的原始数据经 artist 变换、跳过 NaN / inf，
    按**数据顺序**取头尾；而不是按 x 排序——折线 / 轨迹的「首 / 末」说的是数据顺序，回头的轨迹按 x 排序会放错，
    常见的 x 递增曲线两者同一个点）。不从 `geometry` 反推：它抽稀过、NaN 隔开的孤立点被丢、`fillstyle`
    会把一颗标记拆成两个半片。没有 `endpoints`（没有数据点序列的元素：文字、图例、矩形、柱……，或这个序列
    给不出端点）一律报错，不退回外框、不凭轮廓猜。"""
    el = next(
        (e for e in (p.get("draw_manifest") or {}).get("elements", []) if e.get("gid") == gid),
        None,
    )
    if el is None:
        raise SceneError("unknown_ref", item, "element")
    ends = el.get("endpoints") if el.get("role") in _SERIES_ROLES else None
    if not (
        isinstance(ends, list)
        and len(ends) == 2
        and all(isinstance(q, (list, tuple)) and len(q) == 2 for q in ends)
    ):
        raise SceneError("anchor_unresolvable", item, "no_data_points")
    q = ends[0 if which == "first" else 1]
    return panel_point_to_page(p["panel"], float(q[0]), float(q[1]))


#: 端点文字的候选方位（先后顺序 = 优先序）。`(文字框上贴着点的方位, 点指向文字的方向 dx, dy)`，y 向下。
#: 末个数据点：曲线是从左边来的（常见的 x 递增），文字放在曲线「去」的那一侧——右上、右、上，再右下、下、左；
#: 首个数据点对称：左上、左、上，再左下、下、右。先斜上方（`ne` / `nw`）是因为曲线几乎总在点的下方 / 来向一侧，上方最空；
#: 顺序与 `labelavoid.DEFAULT_ORDER`（右、上、下、左）同一个思路：先试「远离来路」的那边，再试上下，最后才回到来路那边。
_ENDPOINT_ORDER = {
    "last": (("sw", 1, -1), ("w", 1, 0), ("s", 0, -1), ("nw", 1, 1), ("n", 0, 1), ("e", -1, 0)),
    "first": (("se", -1, -1), ("e", -1, 0), ("s", 0, -1), ("ne", -1, 1), ("n", 0, 1), ("w", 1, 0)),
}
_ENDPOINT_GAPS = (1.5, 3.0, 5.0)


def _data_ink_segments(p: dict) -> list[tuple[tuple[float, float], tuple[float, float]]]:
    """这张子图上图内数据元素的真实轮廓线段（页面毫米）：manifest 里有 `geometry.paths` 的曲线 / 散点 / 填充 / 柱等
    （坐标轴、图例、文字没有 geometry，不算）。"""
    segs = []
    for el in (p.get("draw_manifest") or {}).get("elements", []):
        for path in (el.get("geometry") or {}).get("paths") or []:
            pts = [
                panel_point_to_page(p["panel"], float(q[0]), float(q[1]))
                for q in (path.get("points") or [])
                if isinstance(q, (list, tuple)) and len(q) == 2
            ]
            segs += list(zip(pts, pts[1:]))
    return segs


def _seg_touches_box(a, b, box, pad: float) -> bool:
    """线段与（外扩 `pad` 的）矩形相交——Liang–Barsky 解析裁剪，不取样：耗时与线段长度无关（远处离群点的长线段不会拖慢）。"""
    x0, y0, x1, y1 = box[0] - pad, box[1] - pad, box[0] + box[2] + pad, box[1] + box[3] + pad
    dx, dy = b[0] - a[0], b[1] - a[1]
    t0, t1 = 0.0, 1.0
    for p_, q_ in ((-dx, a[0] - x0), (dx, x1 - a[0]), (-dy, a[1] - y0), (dy, y1 - a[1])):
        if p_ == 0:
            if q_ < 0:
                return False
            continue
        t = q_ / p_
        if p_ < 0:
            t0 = max(t0, t)
        else:
            t1 = min(t1, t)
        if t0 > t1:
            return False
    return True


#: 一次放置最多看多少条数据轮廓线段（候选 × 线段 的量级上限）：轮廓已抽稀到每条 ≤ 600 点，超过它说明图异常复杂，
#: 不再逐个候选比对，按「放不下」回第一候选，交给核对如实报告。
_MAX_INK_SEGMENTS = 20000


def _auto_place_at_endpoint(it: dict, ctx: _Ctx, name: str, faces) -> dict:
    """文字锚在 element 的 `first` / `last` 上、没写 `attach` / `offset_mm`（`place: fixed` 也关掉）：默认 `attach: w` 会把文字
    直接盖在数据点和曲线上。这里在点的周围按 `_ENDPOINT_ORDER` 挑第一个**不压数据轮廓**、且在子图（再退一步：页面）内的位置，
    间距 1.5 / 3 / 5 mm；都不行取第一候选（核对会如实报压数据）。显式写了位置的原样不动。返回补好 `attach` 与 `at.offset_mm` 的条目副本。"""
    at = it.get("at")
    anchor = at.get("anchor") if isinstance(at, dict) else None
    spec = anchor.get("element") if isinstance(anchor, dict) else None
    if (
        not isinstance(spec, dict)
        or spec.get("point") not in ENDPOINT_POINTS
        or "attach" in it
        or "offset_mm" in at
        or it.get("place") == "fixed"
        or it.get("place") not in (None, "auto")
        or not isinstance(it.get("text"), str)
        or not it["text"]
    ):
        return it
    try:
        panel = _panel_of(ctx, spec.get("panel"), name)
        _require_untransformed(panel, name)
        px, py = element_endpoint(panel, spec.get("gid"), spec["point"], name)
    except SceneError:
        return it  # 解不出的错照常由后面的 `_text` 报
    size = float(it.get("sizePt", 8))
    lines = it["text"].split("\n")
    family = it.get("fontFamily", ctx.family)
    bold, italic = bool(it.get("bold", False)), bool(it.get("italic", False))
    em = size * PT_TO_MM
    w = max(faces(ln, size, bold, italic, family) for ln in lines) * PT_TO_MM * 1.04 + 0.5 * em
    h = len(lines) * size * 1.25 * PT_TO_MM
    pn = panel["panel"]
    inside = [(pn["x"], pn["y"], pn["w"], pn["h"])]
    if ctx.page and ctx.page.get("w"):
        inside.append((0.0, 0.0, float(ctx.page["w"]), float(ctx.page["h"])))
    ink = _data_ink_segments(panel)
    # 只看离点不远的线段（候选框都在点周围几十毫米内）：粗筛后的数量再设上限
    near = (px - 60.0, py - 60.0, px + 60.0, py + 60.0)
    ink = [
        sg
        for sg in ink
        if not (
            max(sg[0][0], sg[1][0]) < near[0]
            or min(sg[0][0], sg[1][0]) > near[2]
            or max(sg[0][1], sg[1][1]) < near[1]
            or min(sg[0][1], sg[1][1]) > near[3]
        )
    ]
    too_many = len(ink) > _MAX_INK_SEGMENTS
    first_choice = None
    for bound in (*inside, None):
        for attach, dx, dy in _ENDPOINT_ORDER[spec["point"]]:
            for gap in _ENDPOINT_GAPS:
                ox, oy = dx * gap, dy * gap
                ax_, ay_ = POINTS[attach]
                box = (px + ox - ax_ * w, py + oy - ay_ * h, w, h)
                first_choice = first_choice or (attach, ox, oy)
                if bound is not None and not (
                    bound[0] <= box[0]
                    and bound[1] <= box[1]
                    and box[0] + w <= bound[0] + bound[2]
                    and box[1] + h <= bound[1] + bound[3]
                ):
                    continue
                if too_many:
                    continue  # 放不下：落到下面的第一候选
                if any(_seg_touches_box(a, b, box, 0.4) for a, b in ink):
                    continue
                return {**it, "attach": attach, "at": {**at, "offset_mm": [ox, oy]}}
    attach, ox, oy = first_choice
    return {**it, "attach": attach, "at": {**at, "offset_mm": [ox, oy]}}


def resolve_anchor(anchor: dict, ctx: _Ctx, item: str) -> tuple[float, float]:
    """锚点 → 画布毫米。数据点只认 worker 在导出绘制上换算的结果，不在这里重算。"""
    if not isinstance(anchor, dict) or len(anchor) != 1:
        raise SceneError("bad_item", item, "anchor")
    kind, spec = next(iter(anchor.items()))
    if not isinstance(spec, dict):
        raise SceneError("bad_item", item, "anchor")
    if kind == "data":
        p = _panel_of(ctx, spec.get("panel"), item)
        _require_untransformed(p, item)
        q = {"axes": spec.get("axes"), "x": spec.get("x"), "y": spec.get("y")}
        reqs, results = p.get("requests") or [], p.get("data_points") or []
        if q not in reqs or len(results) != len(reqs):
            raise SceneError("anchor_unresolvable", item, "not_measured")
        r = results[reqs.index(q)]
        if not isinstance(r, dict) or r.get("status") != "ok":
            raise SceneError("anchor_unresolvable", item, str((r or {}).get("reason", "unknown")))
        return panel_point_to_page(p["panel"], *r["xy"])
    if kind == "element":
        p = _panel_of(ctx, spec.get("panel"), item)
        _require_untransformed(p, item)
        if spec.get("point") in ENDPOINT_POINTS:
            return element_endpoint(p, spec.get("gid"), spec["point"], item)
        box = element_ink_box(p, spec.get("gid"), item)
        return _box_point(panel_rect_to_page(p["panel"], box), spec.get("point", "center"), item)
    if kind == "panel":
        p = _panel_of(ctx, spec.get("id"), item)
        pn = p["panel"]
        return _box_point((pn["x"], pn["y"], pn["w"], pn["h"]), spec.get("point", "center"), item)
    if kind == "item":
        return _box_point(_item_box(ctx, spec.get("name"), item), spec.get("point", "center"), item)
    raise SceneError("bad_item", item, "anchor")


def _position(pos: object, ctx: _Ctx, item: str) -> tuple[float, float]:
    if not isinstance(pos, dict) or not isinstance(pos.get("anchor"), dict):
        raise SceneError("bad_item", item, "position")
    x, y = resolve_anchor(pos["anchor"], ctx, item)
    off = pos.get("offset_mm", [0.0, 0.0])
    if (
        not isinstance(off, list)
        or len(off) != 2
        or not all(
            isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
            for v in off
        )
    ):
        raise SceneError("bad_item", item, "offset_mm")
    return (x + float(off[0]), y + float(off[1]))


# ------------------------------------------------------------------ 元素


def _arrow(it: dict, ctx: _Ctx, name: str) -> dict:
    return _arrow_between(
        name, _position(it.get("from"), ctx, name), _position(it.get("to"), ctx, name), it
    )


def _arrow_between(name: str, a: tuple, b: tuple, it: dict) -> dict:
    (ax, ay), (bx, by) = a, b
    x0, y0 = min(ax, bx), min(ay, by)
    w, h = abs(bx - ax), abs(by - ay)

    def rel(v: float, lo: float, span: float) -> float:
        return (v - lo) / span if span > 1e-9 else 0.5

    return {
        "id": name,
        "type": "arrow",
        "x": x0,
        "y": y0,
        "w": w,
        "h": h,
        "start": {"rx": rel(ax, x0, w), "ry": rel(ay, y0, h)},
        "end": {"rx": rel(bx, x0, w), "ry": rel(by, y0, h)},
        "strokePt": float(it.get("strokePt", 0.75)),
        "color": it.get("color", "#000000"),
        "head": it.get("head", "end"),
        **({"headEnd": it["headEnd"]} if "headEnd" in it else {}),
    }


def _text(it: dict, ctx: _Ctx, name: str, faces) -> dict:
    """文字框按它真实的排版落位：宽 = 字形宽（与前端「贴合文字」同一个余量），高 = 一行的行框。
    `attach` 是框上的哪个方位点对到 `at`（缺省 `w`：左边中点）。高度在桌面打开时会按内容重新量（`TextView`），
    这里给的是同一行框的值，量出来一致。"""
    text = it.get("text")
    if not isinstance(text, str) or not text:
        raise SceneError("bad_item", name, "text")
    if is_stat_text(text) and it.get("provenance") not in PROVENANCES:
        raise SceneError("needs_confirmation", name, "statistical_text")
    size = float(it.get("sizePt", 8))
    bold, italic = bool(it.get("bold", False)), bool(it.get("italic", False))
    family = it.get("fontFamily", ctx.family)
    # 多行（`\n`）：宽取最宽的一行，高按行数——只给一行高时，导出会画出全部行、桌面打开后又把框撑高而不重新落位（Codex #2201）
    lines = text.split("\n")
    natural_mm = max(faces(line, size, bold, italic, family) for line in lines) * PT_TO_MM
    em = size * PT_TO_MM
    w = natural_mm * 1.04 + 0.5 * em  # 与前端 `textFit.fitWidthMm` 同一个余量
    h = (
        len(lines) * size * 1.25 * PT_TO_MM
    )  # 行高缺省 1.25（`TextView` / `typography.layout_text`）
    px, py = _position(it.get("at"), ctx, name)
    attach = it.get("attach", "w")
    if attach not in POINTS:
        raise SceneError("bad_point", name, attach)
    ax_, ay_ = POINTS[attach]
    return {
        "id": name,
        "type": "text",
        "x": px - ax_ * w,
        "y": py - ay_ * h,
        "w": w,
        "h": h,
        "text": text,
        "sizePt": size,
        "bold": bold,
        **({"italic": True} if italic else {}),
        "color": it.get("color", "#000000"),
        "align": {
            "w": "left",
            "nw": "left",
            "sw": "left",
            "e": "right",
            "ne": "right",
            "se": "right",
        }.get(attach, "center"),
        "fontFamily": family,
    }


def _spot(it: dict, ctx: _Ctx, name: str, at: tuple | None) -> tuple[float, float, float, float]:
    """单落点元素落在哪：`(x, y, 贴过去的方位点比例)`。`at` = 批量重复已经排好的中心，这时不看条目自己的位置。"""
    if at is not None:
        return (*at, 0.5, 0.5)
    px, py = _position(it.get("at"), ctx, name)
    attach = it.get("attach", "center")
    if attach not in POINTS:
        raise SceneError("bad_point", name, attach)
    return (px, py, *POINTS[attach])


#: 自由曲线 / 批量重复写错时的 detail：把期望形态直接给出来（原样念给模型）
POINTS_FORM = (
    'points 应是曲线依次经过的点 [[x, y], …]（y 向下；尖角写 [x, y, "corner"]），闭合轮廓至少 3 个'
)
HEAP_FORM = "repeat 的立体堆叠是 {stack: [横几个, 纵几个, 几层], keep?: 0–1}，密排截面是 {pack: 横几个, heights: [从左到右各处几行…]}"
REPEAT_FORM = (
    "repeat 应是成片 {cols, rows, gap_mm?, stagger?, jitter_mm?}（条目照写 at），"
    "或沿线 {along: 本批曲线 / 形状名或画布对象名, count 或 gap_mm, side_mm?, turn?}（条目不写 at）"
)


def _curve_points(it: dict, name: str) -> tuple[list[tuple[float, float, bool]], bool]:
    raw = it.get("points")
    pts = []
    for p in raw if isinstance(raw, list) else []:
        ok = isinstance(p, list) and len(p) in (2, 3)
        if not ok or (len(p) == 3 and p[2] != scenecurves.CORNER):
            raise SceneError("bad_item", name, POINTS_FORM)
        x, y = (_range_arg(v, name, POINTS_FORM, -MAX_MM, MAX_MM) for v in p[:2])
        pts.append((x, y, len(p) == 3 or it.get("smooth") is False))
    for key in ("closed", "smooth", "stroke"):
        if key in it and not isinstance(it[key], bool):
            raise SceneError("bad_item", name, key)
    # 写了填充没写闭合：填充只对闭合的有意义，按闭合画
    return pts, bool(it.get("closed", bool(it.get("fill"))))


def _curve(it: dict, ctx: _Ctx, name: str, at: tuple | None = None) -> dict:
    """自由曲线：经过 `points` 的一条平滑线 / 闭合轮廓 → 原生 `path`。没写 `size_mm` 时点的单位就是毫米；写了按它缩放。
    其实是矩形 / 椭圆的（四个直角、圆上的点）直接落成原生形状，好改。"""
    pts, closed = scenecurves.clean_points(*_curve_points(it, name))
    if closed is False and it.get("fill"):
        raise SceneError("bad_item", name, "fill 只用于 closed: true 的曲线")
    if len(pts) == 2 and not closed:
        return _two_points(it, ctx, name, at, pts)
    if len(pts) < 3:
        raise SceneError("bad_item", name, POINTS_FORM)

    def fitted(ps: list) -> dict:
        got = fit_path_box([scenecurves.lean(scenecurves.build(ps, closed))], 0.0, (0.0, 0.0))
        if got is None:
            raise SceneError("bad_item", name, POINTS_FORM)
        return got

    box = fitted(pts)
    if "size_mm" in it:
        w, h = _size_arg(it, name)
        kx, ky = (s / box[k] if box[k] > 0.02 else 1.0 for s, k in ((w, "w"), (h, "h")))
        box = fitted([(x * kx, y * ky, c) for x, y, c in pts])
        box["w"], box["h"] = w, h
    px, py, ax_, ay_ = _spot(it, ctx, name, at)
    obj = {
        "id": name,
        "type": "path",
        "x": px - ax_ * box["w"],
        "y": py - ay_ * box["h"],
        "w": box["w"],
        "h": box["h"],
        "subpaths": box["subpaths"],
        "strokePt": float(it.get("strokePt", 0.75)),
        "color": it.get("color", "#000000"),
        "fill": it.get("fill") if closed else None,
        "lineCap": "butt" if closed else "round",
        "lineJoin": "miter" if it.get("smooth") is False else "round",
    }
    heads = ("headStart", "headEnd")
    for k in ("dash", "fillOpacity", *(() if closed else heads)):
        if k in it:
            obj[k] = it[k]
    if closed and any(it.get(k, "none") != "none" for k in heads):
        raise SceneError("bad_item", name, "headStart / headEnd 只用于不闭合的曲线")
    if it.get("stroke") is False:
        obj["stroke"] = False
    if "rotationDeg" in it and (
        deg := _range_arg(it["rotationDeg"], name, "rotationDeg", *ROTATION_RANGE)
    ):
        obj["rotationDeg"] = deg
    _shaded(it, obj, name)
    native = mechcheck._fits_native(obj) if closed else None  # noqa: SLF001
    if native in ("rect", "ellipse"):
        for k in ("subpaths", "lineCap", "lineJoin"):
            del obj[k]
        obj.update(type="shape", shape=native)
    return obj


def curve_box(it: dict) -> list[float] | None:
    """`curve` 条目的点按原样（不挪、不缩放）画出来占的框 `[x, y, w, h]`；点写得不对回 None（求解时自会点名）。"""
    try:
        pts, closed = scenecurves.clean_points(*_curve_points(it, str(it.get("name"))))
    except SceneError:
        return None
    if len(pts) < 2:
        return None
    if len(pts) == 2:
        (ax, ay, _), (bx, by, _) = pts
        return [min(ax, bx), min(ay, by), abs(bx - ax), abs(by - ay)]
    box = fit_path_box([scenecurves.lean(scenecurves.build(pts, closed))], 0.0, (0.0, 0.0))
    return None if box is None else [box[k] for k in ("x", "y", "w", "h")]


def _two_points(it: dict, ctx: _Ctx, name: str, at: tuple | None, pts: list) -> dict:
    """只有两个点的曲线就是一条直线：落成原生直线（箭头对象，缺省两头都没有箭头），好改。旋转直接算进两个端点。"""
    (ax, ay, _), (bx, by, _) = pts
    w, h = abs(bx - ax), abs(by - ay)
    if "size_mm" in it:
        sw, sh = _size_arg(it, name)
        w, h = sw if w else 0.0, sh if h else 0.0
    px, py, fx, fy = _spot(it, ctx, name, at)
    cx, cy = px + (0.5 - fx) * w, py + (0.5 - fy) * h
    dx, dy = math.copysign(w / 2, bx - ax), math.copysign(h / 2, by - ay)
    deg = _range_arg(it.get("rotationDeg", 0.0), name, "rotationDeg", *ROTATION_RANGE)
    a, b = (rotate_about((cx + k * dx, cy + k * dy), (cx, cy), deg) for k in (-1, 1))
    obj = _arrow_between(name, a, b, {**it, "head": "none"})
    obj.update({k: it[k] for k in ("dash", "headStart", "headEnd") if k in it})
    return obj


def _spot_records(o: dict, local: str, anchor: dict, origin: tuple, attach: str, at: tuple) -> list:
    """单落点对象的锚点记录。直线（箭头对象）没有「落点」，按两个端点各记一条，挪动时整条跟着走。"""
    if o["type"] != "arrow":
        spots = [("at", at, attach)]
    else:
        spots = [
            (role, (o["x"] + o[end]["rx"] * o["w"], o["y"] + o[end]["ry"] * o["h"]), "center")
            for role, end in (("from", "start"), ("to", "end"))
        ]
    return [
        {
            "item": local,
            "role": role,
            "anchor": anchor,
            "offset_mm": [q[0] - origin[0], q[1] - origin[1]],
            "attach": point,
        }
        for role, q, point in spots
    ]


def _size_arg(it: dict, name: str) -> tuple[float, float]:
    size = it.get("size_mm")
    if isinstance(size, (int, float)) and not isinstance(size, bool):
        size = [size, size]  # 只写一个数 = 宽高一样（圆点、方块）
    if (
        not isinstance(size, list)
        or len(size) != 2
        or not all(isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0 for v in size)
    ):
        raise SceneError("bad_item", name, "size_mm")
    return float(size[0]), float(size[1])


def _along_line(target: str, ctx: _Ctx, name: str) -> tuple[list, bool, tuple[float, float]]:
    """沿线排列的那条线：`(折线, 是否闭合, 外接框中心)`。同批优先，再找画布上已有的对象。"""
    box = _item_box(ctx, target, name)  # 找不到 / 重名在这里报，依赖也在这里记
    o = ctx.shapes.get(target) if target in ctx.items else ctx.canvas_shapes.get(target)
    path = o if o is None or o.get("type") == "path" else to_path_object({"id": "_", **o})
    subs = world_subpaths(path) if path else []
    line = scenecurves.flatten(subs[0]) if subs else []
    if len(line) < 2 or scenecurves.line_length(line) < 0.01:
        raise SceneError("bad_item", name, f"{target} 不是一条能沿着排的线或形状；{REPEAT_FORM}")
    return line, bool(subs[0]["closed"]), (box[0] + box[2] / 2, box[1] + box[3] / 2)


def _heap(it: dict, ctx: _Ctx, name: str, make) -> tuple[list[dict], list[dict]]:
    """立体堆叠 / 密排截面（`packing`）：`at` 说的是整块的外接框，画的先后就是前后遮挡。"""
    rep = packing.clean(it["repeat"])
    if rep is None or set(it["repeat"]) - {"stack", "keep", "pack", "heights", "seed"}:
        raise SceneError("bad_item", name, HEAP_FORM)
    base = {k: v for k, v in it.items() if k not in ("repeat", "at", "attach")}
    one = rotated_box(make(base, ctx, name, (0.0, 0.0)))
    seed = it["repeat"].get("seed", name)
    pts = packing.spots(rep, one[2], seed if isinstance(seed, str) else name)
    most = agentobjects.table()["budgets"]["max_objects"]
    if not pts or len(pts) > most:
        raise SceneError("bad_item", name, f"repeat 一共 {len(pts)} 个，要在 1 到 {most} 之间")
    px, py = _position(it.get("at"), ctx, name)
    attach = it.get("attach", "center")
    if attach not in POINTS:
        raise SceneError("bad_point", name, attach)
    x, y, w, h = packing.extent(pts, one[2])
    dx, dy = px - POINTS[attach][0] * w - x, py - POINTS[attach][1] * h - y
    anchor = it["at"]["anchor"]
    origin = resolve_anchor(anchor, ctx, name)
    objs, recs = [], []
    for k, p in enumerate(pts, 1):
        c, local = (p[0] + dx, p[1] + dy), f"{name} {k}"
        o = make(base, ctx, name, c)
        objs.append({**o, "id": local, **({"groupPath": [name]} if len(pts) > 1 else {})})
        recs += _spot_records(o, local, anchor, origin, "center", c)
    return objs, recs


def _repeat(it: dict, ctx: _Ctx, name: str, make) -> tuple[list[dict], list[dict]]:
    """一个形状 / 曲线重复成很多个：每个都是独立对象（局部 id = `名字 k`，k 从 1 起），外加各自的锚点记录。
    成片：`at` / `attach` 说的是**整片**的外接框；每个成员记自己到同一个锚点的位移，目标挪了整片跟着走。"""
    rep = it["repeat"]
    if not isinstance(rep, dict):
        raise SceneError("bad_item", name, REPEAT_FORM)
    if "stack" in rep or "pack" in rep:
        return _heap(it, ctx, name, make)
    line_mode = "along" in rep
    allowed = (
        {"along", "count", "gap_mm", "side_mm", "turn"}
        if line_mode
        else {"cols", "rows", "gap_mm", "stagger", "jitter_mm"}
    )
    if (
        set(rep) - allowed
        or (line_mode and ("at" in it or not isinstance(rep["along"], str)))
        or not all(isinstance(rep.get(k, False), bool) for k in ("turn", "stagger"))
    ):
        raise SceneError("bad_item", name, REPEAT_FORM)
    most = agentobjects.table()["budgets"]["max_objects"]
    base = {k: v for k, v in it.items() if k not in ("repeat", "at", "attach")}
    one = rotated_box(make(base, ctx, name, (0.0, 0.0)))

    def whole(key: str, default: int) -> int:
        return _range_arg(rep.get(key, default), name, f"repeat.{key}", 1, most, integer=True)

    if line_mode:
        line, closed, mid = _along_line(rep["along"], ctx, name)
        side = _range_arg(rep.get("side_mm", 0.0), name, "repeat.side_mm", -MAX_MM, MAX_MM)
        if "count" in rep:
            n = whole("count", 1)
        else:
            gap = _range_arg(rep.get("gap_mm", 0.5), name, "repeat.gap_mm", -MAX_MM, MAX_MM)
            step = max(one[2] + gap, 0.05)
            n = max(1, int(scenecurves.line_length(line) / step + 1e-6) + (0 if closed else 1))
        spots = scenecurves.along(line, closed, min(n, most + 1), side)
        turn = rep.get("turn", False)
        origin = mid
        anchor = {"item": {"name": rep["along"], "point": "center"}}
    else:
        cols, rows = whole("cols", 1), whole("rows", 1)
        raw = rep.get("gap_mm", 1.0)
        gaps = raw if isinstance(raw, list) and len(raw) == 2 else [raw, raw]
        gx, gy = (_range_arg(v, name, "repeat.gap_mm", -MAX_MM, MAX_MM) for v in gaps)
        jitter = _range_arg(rep.get("jitter_mm", 0.0), name, "repeat.jitter_mm", 0.0, MAX_MM)
        n = cols * rows
        px, py = _position(it.get("at"), ctx, name)
        attach = it.get("attach", "center")
        if attach not in POINTS:
            raise SceneError("bad_point", name, attach)
        origin = resolve_anchor(it["at"]["anchor"], ctx, name)
        anchor = it["at"]["anchor"]
        turn = False
        centers = (
            scenecurves.grid(
                cols, rows, (one[2] + gx, one[3] + gy), bool(rep.get("stagger")), jitter, name
            )
            if n <= most
            else []
        )
        if centers:
            xs, ys = [c[0] for c in centers], [c[1] for c in centers]
            x0, y0 = min(xs) - one[2] / 2, min(ys) - one[3] / 2
            w, h = max(xs) + one[2] / 2 - x0, max(ys) + one[3] / 2 - y0
            dx = px - POINTS[attach][0] * w - x0
            dy = py - POINTS[attach][1] * h - y0
            centers = [(x + dx, y + dy) for x, y in centers]
        spots = [(c, 0.0) for c in centers]
    if n > most:
        raise SceneError("bad_item", name, f"repeat 一共 {n} 个，超过一张画布能放的 {most} 个")
    objs, recs = [], []
    for k, (c, deg) in enumerate(spots, 1):
        local = f"{name} {k}"
        spec = base
        if turn:
            own = _range_arg(it.get("rotationDeg", 0.0), name, "rotationDeg", *ROTATION_RANGE)
            spec = {**base, "rotationDeg": round((own + deg + 180.0) % 360.0 - 180.0, 4)}
        o = make(spec, ctx, name, c)
        objs.append({**o, "id": local, **({"groupPath": [name]} if n > 1 else {})})
        recs += _spot_records(o, local, anchor, origin, "center", c)
    return objs, recs


def _shape(it: dict, ctx: _Ctx, name: str, at: tuple | None = None) -> dict:
    w, h = _size_arg(it, name)
    px, py, ax_, ay_ = _spot(it, ctx, name, at)
    kind = it.get("shape", "ellipse")
    obj = {
        "id": name,
        "type": "shape",
        "x": px - ax_ * w,
        "y": py - ay_ * h,
        "w": w,
        "h": h,
        "shape": kind,
        "strokePt": float(it.get("strokePt", 0.75)),
        "color": it.get("color", "#000000"),
        "fill": it.get("fill"),
    }
    # 多边形 / 星形的角数、星形内径比、旋转、无描边：范围与字段表 `profiles/agent_objects.json` 同一组（越界整批拒）
    if "sides" in it:
        if kind not in ("polygon", "star"):
            raise SceneError("bad_item", name, "sides")
        obj["sides"] = _range_arg(it["sides"], name, "sides", *SIDES_RANGE, integer=True)
    if "starRatio" in it:
        if kind != "star":
            raise SceneError("bad_item", name, "starRatio")
        obj["starRatio"] = _range_arg(it["starRatio"], name, "starRatio", *STAR_RATIO_RANGE)
    if "rotationDeg" in it:
        deg = _range_arg(it["rotationDeg"], name, "rotationDeg", *ROTATION_RANGE)
        if deg:
            obj["rotationDeg"] = deg
    if "stroke" in it:
        if not isinstance(it["stroke"], bool):
            raise SceneError("bad_item", name, "stroke")
        if it["stroke"] is False:
            obj["stroke"] = False
    # 原生形状本来就有的外观字段，值由字段表核
    obj.update({k: it[k] for k in ("dash", "fillOpacity", "cornerRadius") if k in it})
    _shaded(it, obj, name)
    return obj


def _shaded(it: dict, obj: dict, name: str) -> None:
    if "shade" not in it:
        return
    if it["shade"] not in (*styletokens.SHADES, *styletokens.TINTS):
        raise SceneError("bad_item", name, f"shade 只能是 {' / '.join(styletokens.SHADES)}")
    if obj.get("fill") and (grad := styletokens.shaded(obj["fill"], it["shade"])):
        obj["fillGradient"] = grad


#: 与 `profiles/agent_objects.json` 的 shape.sides / shape.starRatio / common.rotationDeg 同一组范围（这里先拒，字段表再兜底）
SIDES_RANGE = (3, 12)
STAR_RATIO_RANGE = (0.05, 0.95)
ROTATION_RANGE = (-360.0, 360.0)
MAX_MM = 10000.0  # 同一张表的 max_coord_mm


def _range_arg(v: object, name: str, key: str, lo: float, hi: float, *, integer: bool = False):
    if (
        not isinstance(v, (int, float))
        or isinstance(v, bool)
        or not math.isfinite(v)
        or not lo <= v <= hi
        or (integer and v != int(v))
    ):
        raise SceneError("bad_item", name, key)
    return int(v) if integer else float(v)


def _measure_text_mm(text: str, size_pt: float, bold: bool, italic: bool, family: str) -> float:
    from ..rendercore import facade

    fam = {"sans-serif": "sans-serif", "serif": "serif", "monospace": "monospace"}.get(
        family, "sans-serif"
    )
    return float(facade.text_width(text, size_pt, bold=bold, italic=italic, family=fam))


def _num_arg(it: dict, key: str, default: float, name: str, lo: float = 0.0) -> float:
    v = it.get(key, default)
    if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v) or v < lo:
        raise SceneError("bad_item", name, key)
    return float(v)


def _path_from_points(name: str, it: dict, pts: list[tuple[float, float]], **extra) -> dict:
    """画布上的一条折线 → `path` 对象（比例坐标、包围盒 = 折线范围；零宽 / 零高的那一维放在 0.5）。"""
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    x0, y0 = min(xs), min(ys)
    w, h = max(xs) - x0, max(ys) - y0

    def rel(v: float, lo: float, span: float) -> float:
        return (v - lo) / span if span > 1e-9 else 0.5

    return {
        "id": name,
        "type": "path",
        "x": x0,
        "y": y0,
        "w": w,
        "h": h,
        "subpaths": [
            {"closed": False, "nodes": [{"p": [rel(x, x0, w), rel(y, y0, h)]} for x, y in pts]}
        ],
        "strokePt": float(it.get("strokePt", 0.75)),
        "color": it.get("color", "#000000"),
        "fill": None,
        "lineJoin": "miter",
        **extra,
    }


def _node_records(name: str, pts, refs) -> list[dict]:
    """路径节点 k 应该落在 锚点 + 位移：位移 = 节点 − 锚点（求解时已知），核对在导出几何上重新解锚点再比。"""
    out = []
    for k, (pos, anchor_xy) in refs:
        out.append(
            {
                "item": name,
                "role": "node",
                "node": k,
                "anchor": pos["anchor"],
                # 节点相对锚点本身（不含位置偏移）的位移：位置偏移已经算进节点里了
                "offset_mm": [pts[k][0] - anchor_xy[0], pts[k][1] - anchor_xy[1]],
                "attach": "center",
            }
        )
    return out


def _bracket(it: dict, ctx: _Ctx, name: str) -> tuple[dict, list[dict]]:
    between = it.get("between")
    if not isinstance(between, list) or len(between) != 2:
        raise SceneError("bad_item", name, "between")
    (ax, ay), (bx, by) = (_position(p, ctx, name) for p in between)
    gap = _num_arg(it, "gap_mm", 1.0, name)
    tick = _num_arg(it, "tick_mm", 1.0, name)
    side = it.get("side", "above")
    if side == "above":
        yl = min(ay, by) - gap - tick
        pts = [(ax, yl + tick), (ax, yl), (bx, yl), (bx, yl + tick)]
    elif side == "below":
        yl = max(ay, by) + gap + tick
        pts = [(ax, yl - tick), (ax, yl), (bx, yl), (bx, yl - tick)]
    else:
        raise SceneError("bad_item", name, "side")
    obj = _path_from_points(name, it, pts, lineCap="butt")
    raw = [(p, resolve_anchor(p["anchor"], ctx, name)) for p in between]
    return obj, _node_records(name, pts, [(0, raw[0]), (3, raw[1])])


def _connector(it: dict, ctx: _Ctx, name: str) -> tuple[dict, list[dict]]:
    a = _position(it.get("from"), ctx, name)
    b = _position(it.get("to"), ctx, name)
    route = it.get("route", "straight")
    head = it.get("headEnd", "triangle")
    if route != "curve" and "bend" in it:
        raise SceneError("bad_item", name, "bend 只用于 route: curve")
    if route == "curve":
        bend = _range_arg(it.get("bend", 0.25), name, "bend", -1.0, 1.0)
        far = math.hypot(b[0] - a[0], b[1] - a[1]) * abs(bend) > 0.05
        box = (
            fit_path_box([scenecurves.lean(scenecurves.bent(a, b, bend))], 0.0, (0.0, 0.0))
            if far
            else None
        )
        if box is not None:
            obj = _path_from_points(name, it, [a, b], lineCap="round")
            obj.update(box, **({"headEnd": head} if head != "none" else {}))
            last = len(box["subpaths"][0]["nodes"]) - 1
            ends = [
                {
                    "item": name,
                    "role": "node",
                    "node": k,
                    "anchor": pos["anchor"],
                    "offset_mm": [q[0] - at[0], q[1] - at[1]],
                    "attach": "center",
                }
                for k, pos, q in ((0, it["from"], a), (last, it["to"], b))
                for at in [resolve_anchor(pos["anchor"], ctx, name)]
            ]
            return obj, ends
        route = "straight"  # 弯得看不出来：就是直线
    if route == "straight":
        pts = [a, b]
    elif route == "elbow-h":
        pts = [a, (b[0], a[1]), b]
    elif route == "elbow-v":
        pts = [a, (a[0], b[1]), b]
    else:
        raise SceneError("bad_item", name, "route")
    obj = _path_from_points(name, it, pts, **({"headEnd": head} if head != "none" else {}))
    refs = [
        (0, (it["from"], resolve_anchor(it["from"]["anchor"], ctx, name))),
        (len(pts) - 1, (it["to"], resolve_anchor(it["to"]["anchor"], ctx, name))),
    ]
    return obj, _node_records(name, pts, refs)


#: `box` 的 `fit` 写错时 `bad_item` 的 detail：把期望形态直接给出来（插件工具与桌面助手把它原样念给模型）
FIT_FORM = (
    'fit 应是目标列表，每个目标是单键对象，如 [{"panel": {"id": "P1"}}]；'
    '也可写 {"element": {"panel": "P1", "gid": …}} 或 {"item": {"name": …}}'
)


def _target_box(target: object, ctx: _Ctx, name: str) -> tuple[float, float, float, float]:
    """「框住」的一个目标 → 画布外接框（x0, y0, x1, y1）。"""
    if not isinstance(target, dict) or len(target) != 1:
        raise SceneError("bad_item", name, FIT_FORM)
    kind, spec = next(iter(target.items()))
    if not isinstance(spec, dict):
        raise SceneError("bad_item", name, FIT_FORM)
    if kind == "panel":
        pn = _panel_of(ctx, spec.get("id"), name)["panel"]
        return (pn["x"], pn["y"], pn["x"] + pn["w"], pn["y"] + pn["h"])
    if kind == "element":
        p = _panel_of(ctx, spec.get("panel"), name)
        _require_untransformed(p, name)
        x, y, w, h = panel_rect_to_page(p["panel"], element_ink_box(p, spec.get("gid"), name))
        return (x, y, x + w, y + h)
    if kind == "item":
        box = _item_box(ctx, spec.get("name"), name)
        return (box[0], box[1], box[0] + box[2], box[1] + box[3])
    raise SceneError("bad_item", name, FIT_FORM)


def _box(it: dict, ctx: _Ctx, name: str) -> tuple[dict, dict]:
    targets = it.get("fit")
    if not isinstance(targets, list) or not targets:
        raise SceneError("bad_item", name, FIT_FORM)
    boxes = [_target_box(t, ctx, name) for t in targets]
    pad = _num_arg(it, "padding_mm", 1.5, name)
    x0 = min(b[0] for b in boxes) - pad
    y0 = min(b[1] for b in boxes) - pad
    x1 = max(b[2] for b in boxes) + pad
    y1 = max(b[3] for b in boxes) + pad
    obj = {
        "id": name,
        "type": "shape",
        "x": x0,
        "y": y0,
        "w": x1 - x0,
        "h": y1 - y0,
        "shape": "rect",
        "strokePt": float(it.get("strokePt", 0.75)),
        "color": it.get("color", "#000000"),
        "fill": None,
        **({"dash": it["dash"]} if "dash" in it else {}),
        **({"cornerRadius": it["cornerRadius"]} if "cornerRadius" in it else {}),
    }
    return obj, {"item": name, "targets": targets, "boxes": boxes}


_STYLE = {"strokePt", "color"}
#: 每种元素允许的键（闭集）：写错的键（如给箭头写 `dash`）不静默丢掉，整批回 `bad_item`。
ITEM_KEYS = {
    "arrow": {"kind", "name", "from", "to", "head", "headEnd", "over_data"} | _STYLE,
    "text": {
        "kind",
        "name",
        "text",
        "at",
        "attach",
        "sizePt",
        "bold",
        "italic",
        "fontFamily",
        "color",
        "provenance",
        "over_data",
        "place",  # 标签让位（ADR 0223 第 2 期先决 ②）：`fixed` / `auto` / [方向…]；这里不看它，`vectoredit._op_add` 先按它把位置算好再交给求解
    },
    "shape": {
        "kind",
        "name",
        "shape",
        "at",
        "size_mm",
        "attach",
        "fill",
        "over_data",
        "sides",
        "starRatio",
        "rotationDeg",
        "stroke",
        "dash",
        "fillOpacity",
        "cornerRadius",
        "repeat",
        "shade",  # 明暗（`styletokens.SHADES`）：由填充色算出 `fillGradient`
    }
    | _STYLE,
    "curve": {
        "kind",
        "name",
        "points",
        "closed",
        "smooth",
        "at",
        "size_mm",
        "attach",
        "fill",
        "fillOpacity",
        "stroke",
        "dash",
        "headStart",
        "headEnd",
        "rotationDeg",
        "over_data",
        "repeat",
        "shade",
    }
    | _STYLE,
    "bracket": {"kind", "name", "between", "side", "gap_mm", "tick_mm", "over_data"} | _STYLE,
    "connector": {"kind", "name", "from", "to", "route", "bend", "headEnd", "over_data"} | _STYLE,
    "box": {"kind", "name", "fit", "padding_mm", "dash", "cornerRadius"} | _STYLE,
}


def solve(
    items: object,
    panels: dict,
    *,
    measure=_measure_text_mm,
    fingerprint: str | None = None,
    page: dict | None = None,
    known_items: dict | None = None,
    canvas_items: dict | None = None,
    canvas_objects: list[dict] | None = None,
) -> dict:
    """场景描述 → 文档对象（局部 id = 元素名）+ 锚点记录。整批要么全解出、要么全拒（`ok` 为假时 `objects` 为空）。
    `known_items`：同一批里**别处**（示意图框）已经落位的条目 `{名字: (x, y, w, h)}`，免费条目可以用 `item` 锚点贴上去；
    名字不许与本批免费条目重名。
    `canvas_items`：画布上**已落地**对象的可引用名 `{显示名 | 组名: (x, y, w, h) | AMBIGUOUS}`（`vectorgeom.canvas_name_table`）：
    `item` 锚点在本批里找不到名字时查它（同批优先；本批条目名可以与画布对象显示名相同，两个命名空间）。
    `canvas_objects`：画布上已落地的对象本身，只给沿线排列（`repeat.along`）取线的真实走向。

    带 `repeat` 的条目落成很多个对象：`member_of` = `{对象局部 id: 条目名}`，`repeats` = `{条目名: {"members", "box"}}`；
    锚在条目名上 = 整批的外接框，锚在 `名字 k` 上 = 第 k 个。

    `panels`：子图 id → `{"panel": PanelObject, "draw_manifest": …, "requests": [...], "data_points": [...]}`
    （`requests` 与 `data_points` 一一对应，来自同一次 `export(..., data_points=requests)`）。
    `fingerprint`：读场景时拿到的 `build_scene(...)["fingerprint"]`；给了就先核，对不上回 `scene_stale`。"""
    if fingerprint is not None and fingerprint != scene_fingerprint(panels, page):
        return {
            "ok": False,
            "objects": [],
            "anchors": [],
            "fits": [],
            "statistical": [],
            "errors": [SceneError("scene_stale").as_dict()],
        }
    ctx = _Ctx(panels)
    if not isinstance(items, list):
        return {
            "ok": False,
            "objects": [],
            "anchors": [],
            "errors": [SceneError("bad_item").as_dict()],
        }
    ctx.items.update({k: tuple(v) for k, v in (known_items or {}).items()})
    ctx.canvas_items = dict(canvas_items or {})
    ctx.canvas_shapes = {
        o["name"]: o for o in canvas_objects or [] if isinstance(o.get("name"), str)
    }
    ctx.page = page
    member_of: dict[str, str] = {}
    repeats: dict[str, dict] = {}
    ctx.batch_names = {
        n for it in items if isinstance(it, dict) and isinstance(n := it.get("name"), str)
    }
    objects: list[dict] = []
    anchors: list[dict] = []
    fits: list[dict] = []
    seen: set[str] = set()
    try:
        for it in items:
            name = it.get("name") if isinstance(it, dict) else None
            if not isinstance(name, str) or not name:
                raise SceneError("bad_item", None, "name")
            if name in seen or name in (known_items or {}):
                raise SceneError("duplicate_name", name)
            seen.add(name)
            kind = it.get("kind")
            if kind not in ITEM_KEYS:
                raise SceneError("bad_item", name, "kind")
            unknown = sorted(set(it) - ITEM_KEYS[kind])
            if unknown:
                raise SceneError("bad_item", name, "unknown_key")
            records: list[dict] | None = None
            if it.get("repeat") is not None:
                made, recs = _repeat(it, ctx, name, _curve if kind == "curve" else _shape)
                for o in made:
                    if o["id"] in seen or o["id"] in (known_items or {}):
                        raise SceneError("duplicate_name", o["id"])
                    seen.add(o["id"])
                    ctx.items[o["id"]] = rotated_box(o)
                    ctx.shapes[o["id"]] = o
                    member_of[o["id"]] = name
                    if name in ctx.resolved:
                        ctx.resolved[o["id"]] = ctx.resolved[name]
                boxes = [ctx.items[o["id"]] for o in made]
                x0, y0 = min(b[0] for b in boxes), min(b[1] for b in boxes)
                x1, y1 = max(b[0] + b[2] for b in boxes), max(b[1] + b[3] for b in boxes)
                ctx.items[name] = (x0, y0, x1 - x0, y1 - y0)
                repeats[name] = {"members": [o["id"] for o in made], "box": ctx.items[name]}
                objects += made
                anchors += recs
                continue
            if kind == "arrow":
                obj = _arrow(it, ctx, name)
            elif kind == "text":
                it = _auto_place_at_endpoint(it, ctx, name, measure)
                obj = _text(it, ctx, name, measure)
            elif kind == "shape":
                obj = _shape(it, ctx, name)
            elif kind == "curve":
                obj = _curve(it, ctx, name)
                if obj["type"] == "arrow":
                    pin = it["at"]["anchor"]
                    records = _spot_records(
                        obj, name, pin, resolve_anchor(pin, ctx, name), "center", (0.0, 0.0)
                    )
            elif kind == "bracket":
                obj, records = _bracket(it, ctx, name)
            elif kind == "connector":
                obj, records = _connector(it, ctx, name)
            elif kind == "box":
                obj, fit = _box(it, ctx, name)
                fits.append(fit)
                records = []
            else:
                raise SceneError("bad_item", name, "kind")
            # 同批登记旋转后的外接框：与后续批次（`canvas_name_table` 用 `rotated_box`）同一口径，锚在旋转形状边上不差一截
            ctx.items[name] = rotated_box(obj)
            ctx.shapes[name] = obj
            objects.append(obj)
            if records is not None:
                anchors += records
                continue
            for key in ("from", "to", "at"):
                pos = it.get(key)
                if isinstance(pos, dict) and isinstance(pos.get("anchor"), dict):
                    anchors.append(
                        {
                            "item": name,
                            "role": key,
                            "anchor": pos["anchor"],
                            "offset_mm": pos.get("offset_mm", [0.0, 0.0]),
                            "attach": it.get("attach", "w" if kind == "text" else "center"),
                        }
                    )
    except SceneError as exc:
        return {
            "ok": False,
            "objects": [],
            "anchors": [],
            "fits": [],
            "statistical": [],
            "errors": [exc.as_dict()],
        }
    # 锚点的持久身份：元素锚点带上 manifest 的 `identity`（脚本 label= 的摘要，ADR 0208 §六）——脚本重跑、gid
    # 重新编号后据它认回同一个元素；没有 label 的元素没有 identity，只能按 gid（与 override 的口径一致）
    for rec in anchors:
        spec = rec["anchor"].get("element") if isinstance(rec.get("anchor"), dict) else None
        if isinstance(spec, dict):
            p = panels.get(spec.get("panel"))
            el = next(
                (
                    e
                    for e in ((p or {}).get("draw_manifest") or {}).get("elements", [])
                    if e.get("gid") == spec.get("gid")
                ),
                None,
            )
            if el is not None and isinstance(el.get("identity"), str):
                rec["identity"] = el["identity"]
    # 统计标注即使写了来源，也单独列出来交给宿主给用户确认（来源是 Agent 自己填的，不等于用户确认过）
    statistical = [
        {"item": it["name"], "provenance": it.get("provenance")}
        for it in items
        if it.get("kind") == "text" and is_stat_text(it.get("text", ""))
    ]
    return {
        "ok": True,
        "objects": objects,
        "anchors": anchors,
        "fits": fits,
        "statistical": statistical,
        "resolutions": ctx.resolved,
        "member_of": member_of,
        "repeats": repeats,
        "errors": [],
    }


def repeat_groups(solved: dict, checked: dict) -> dict[str, str]:
    """`{批量重复的条目名: 它那个组的正式 id}`：锚在整批上的箭头 / 标签按组跟随。`checked` = `validate_new_objects` 的结果。"""
    by = {o["id"]: o for o in checked["objects"]}
    out = {}
    for name, rep in (solved.get("repeats") or {}).items():
        o = by.get(checked["id_map"].get(rep["members"][0])) or {}
        if len(rep["members"]) > 1 and o.get("groupId"):
            out[name] = o["groupId"]
    return out


# ------------------------------------------------------------------ 读：图的几何场景（ADR 0208 §二）

#: 空白区的网格步长与最小矩形（ADR 0208 §十一 暂定数）
FREE_CELL_MM = 0.5
FREE_MIN_MM = 2.0
FREE_MAX_RECTS = 6


def _field(el: dict, prop: str):
    for f in el.get("editable") or []:
        if f.get("prop") == prop:
            return f.get("value")
    return None


def _scale_of(p: dict) -> float:
    size = (p.get("draw_manifest") or {}).get("size_mm") or [0, 0]
    full = panel_full_rect(p["panel"])
    return full[2] / size[0] if size and size[0] else 1.0


def scene_fingerprint(panels: dict, page: dict | None = None) -> str:
    """场景指纹：每张子图的落位与这次导出绘制的 manifest + 页面。落地前再算一次，不同 = 场景过期（`scene_stale`）。"""
    import hashlib
    import json

    blob = {
        "page": page or {},
        "panels": {
            pid: {"panel": p["panel"], "manifest": p.get("draw_manifest")}
            for pid, p in sorted(panels.items())
        },
    }
    return hashlib.sha256(
        json.dumps(blob, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()


def build_scene(panels: dict, *, page: dict | None = None, objects: list | None = None) -> dict:
    """给 Agent 看的场景：全部是短号 + 画布毫米（不含任何文字内容之外的脚本信息）。

    - `panels[].axes[]`：每根坐标轴（短号、gid、毫米框、范围、刻度类型）；
    - `panels[].elements[]`：带 gid 的数据 / 文字 / 图例元素（短号、角色、标签、墨迹框，没有墨迹几何的标 `ink: false`）；
    - `panels[].free[]`：每根坐标轴里的空白矩形（没有数据墨迹、没有文字），按面积排序，每块至少 2 × 2 mm；
    - `style`：图里的字体族、刻度 / 轴标题字号、轴线线宽（都已乘子图缩放，是画布上的实际值）、系列配色；
    - `annotations[]`：画布上已有的标注对象（id、类型、毫米框、显示名 `name`、所属组名 `group`、能不能拿来当 `item` 锚点 `referable`）；
    - `groups[]`：画布上已有的组（组名、并集毫米框、`referable`）。**引用画布上已有的对象就用这里给的名字**（`item` 锚点，同批条目优先；`referable: false` = 名字重了，会回 `ambiguous_ref`）；
    - `fingerprint`：`scene_fingerprint`。翻转 / 旋转过的子图只给外框（`transformed: true`）。"""
    from . import interference

    roles = set(interference.DATA_ROLES) | set(interference.TEXT_ROLES) | {"legend"}
    out_panels = []
    fonts: dict[str, int] = {}
    sizes: dict[str, list[float]] = {"tick_label": [], "axis_label": [], "title": []}
    spines: list[float] = []
    palette: list[str] = []
    for pid, p in panels.items():
        pn = p["panel"]
        entry: dict = {"ref": pid, "box_mm": [pn["x"], pn["y"], pn["w"], pn["h"]]}
        if panel_rotation(pn) or pn.get("flipH") or pn.get("flipV"):
            entry["transformed"] = True
            out_panels.append(entry)
            continue
        scale = _scale_of(p)
        man = p.get("draw_manifest") or {}
        axes_out, elements_out = [], []
        for el in man.get("elements", []):
            role, gid = el.get("role"), el.get("gid")
            if role == "axes" and isinstance(el.get("bbox"), list):
                x, y, w, h = panel_rect_to_page(pn, el["bbox"])
                axes_out.append(
                    {
                        "ref": f"{pid}.A{len(axes_out) + 1}",
                        "gid": gid,
                        "box_mm": [x, y, w, h],
                        "xlim": _field(el, "xlim"),
                        "ylim": _field(el, "ylim"),
                        "xscale": _field(el, "xscale"),
                        "yscale": _field(el, "yscale"),
                    }
                )
                lw = _field(el, "spine_linewidth")
                if isinstance(lw, (int, float)):
                    spines.append(float(lw) * scale)
                tf = _field(el, "tick_fontsize")
                if isinstance(tf, (int, float)):
                    sizes["tick_label"].append(float(tf) * scale)
                continue
            if role == "ticks":  # 刻度集合（`TickSet`）：刻度文字的字号挂在它身上
                fs = _field(el, "fontsize")
                if isinstance(fs, (int, float)) and interference.is_visible(el):
                    sizes["tick_label"].append(float(fs) * scale)
                continue
            if role not in roles or not interference.is_visible(el):
                continue
            try:
                ink = element_ink_box(p, gid, "scene")
                x, y, w, h = panel_rect_to_page(pn, ink)
                rec = {
                    "ref": f"{pid}.E{len(elements_out) + 1}",
                    "gid": gid,
                    "role": role,
                    "label": el.get("label"),
                    "box_mm": [x, y, w, h],
                    "ink": True,
                }
            except SceneError:
                if not isinstance(el.get("bbox"), list):
                    continue
                x, y, w, h = panel_rect_to_page(pn, el["bbox"])
                rec = {
                    "ref": f"{pid}.E{len(elements_out) + 1}",
                    "gid": gid,
                    "role": role,
                    "label": el.get("label"),
                    "box_mm": [x, y, w, h],
                    "ink": False,
                }
            elements_out.append(rec)
            fam = _field(el, "fontfamily")
            if isinstance(fam, str):
                fonts[fam] = fonts.get(fam, 0) + 1
            fs = _field(el, "fontsize")
            if isinstance(fs, (int, float)):
                bucket = {
                    "ticklabel": "tick_label",
                    "axis_label": "axis_label",
                    "title": "title",
                }.get(role)
                if bucket:
                    sizes[bucket].append(float(fs) * scale)
            col = _field(el, "color")
            if role in interference.DATA_ROLES and isinstance(col, str) and col not in palette:
                palette.append(col)
        entry.update(
            axes=axes_out,
            elements=elements_out,
            free=[r for a in axes_out for r in _free_rects(p, a["box_mm"])],
        )
        out_panels.append(entry)

    def typical(vals):
        return round(sorted(vals)[len(vals) // 2], 2) if vals else None

    from . import vectorgeom

    table = vectorgeom.canvas_name_table([o for o in (objects or []) if isinstance(o, dict)])

    def referable(name: object) -> bool:
        return isinstance(name, str) and name in table and table[name] != AMBIGUOUS

    def group_of(o: dict) -> str | None:
        names = o.get("groupNames") or {}
        for gid in reversed([*(o.get("groupPath") or []), o.get("groupId")]):  # 最内层的组优先
            if gid in names:
                return names[gid]
        return None

    groups: dict[str, dict] = {}
    for o in objects or []:
        if isinstance(o, dict):
            for gname in (o.get("groupNames") or {}).values():
                if gname in table and gname not in groups:
                    box = table[gname]
                    groups[gname] = {
                        "name": gname,
                        "box_mm": None if box == AMBIGUOUS else [round(v, 3) for v in box],
                        "referable": referable(gname),
                    }
    return {
        "page": page,
        "panels": out_panels,
        "annotations": [
            {
                "id": o.get("id"),
                "type": o.get("type"),
                "box_mm": [o.get("x"), o.get("y"), o.get("w"), o.get("h")],
                **({"name": o["name"], "referable": referable(o["name"])} if o.get("name") else {}),
                **({"group": g} if (g := group_of(o)) else {}),
            }
            for o in (objects or [])
            if isinstance(o, dict) and o.get("type") != "panel" and not o.get("hidden")
        ],
        "groups": list(groups.values()),
        "style": {
            "font_family": max(fonts, key=fonts.get) if fonts else None,
            "size_pt": {k: typical(v) for k, v in sizes.items()},
            "axis_line_pt": typical(spines),
            "palette": palette[:12],
        },
        "fingerprint": scene_fingerprint(panels, page),
    }


def _free_rects(p: dict, axes_box: list) -> list[dict]:
    """一根坐标轴绘图区里的空白矩形：按 0.5 mm 网格标出数据墨迹与文字占的格子，反复取最大的空矩形。"""
    from . import interference

    pn = p["panel"]
    ax0, ay0, aw, ah = axes_box
    nx, ny = max(1, int(aw / FREE_CELL_MM)), max(1, int(ah / FREE_CELL_MM))
    full = panel_full_rect(pn)
    busy = [[False] * nx for _ in range(ny)]

    def mark_rect(x0, y0, x1, y1, pad=1):
        i0 = max(0, int((x0 - ax0) / FREE_CELL_MM) - pad)
        i1 = min(nx - 1, int((x1 - ax0) / FREE_CELL_MM) + pad)
        j0 = max(0, int((y0 - ay0) / FREE_CELL_MM) - pad)
        j1 = min(ny - 1, int((y1 - ay0) / FREE_CELL_MM) + pad)
        for j in range(j0, j1 + 1):
            for i in range(i0, i1 + 1):
                busy[j][i] = True

    def to_mm(q):
        return (full[0] + q[0] * full[2], full[1] + q[1] * full[3])

    for el in (p.get("draw_manifest") or {}).get("elements", []):
        role = el.get("role")
        if not interference.is_visible(el):
            continue
        if role in interference.DATA_ROLES:
            paths = (el.get("geometry") or {}).get("paths")
            if not paths or role in interference.BBOX_BASIS_ROLES:
                r = interference.visible_rect(el)
                if r:
                    a, b = to_mm((r[0], r[1])), to_mm((r[2], r[3]))
                    mark_rect(a[0], a[1], b[0], b[1], pad=0)
                continue
            for path in paths:
                pts = [
                    to_mm(q)
                    for q in path.get("points") or []
                    if isinstance(q, (list, tuple)) and len(q) == 2
                ]
                for a, b in zip(pts, pts[1:] + (pts[:1] if path.get("closed") else [])):
                    n = max(1, int(math.hypot(b[0] - a[0], b[1] - a[1]) / (FREE_CELL_MM / 2)))
                    for k in range(n + 1):
                        x, y = a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n
                        mark_rect(x, y, x, y)
                if path.get("closed") and len(pts) > 2:
                    xs, ys = [q[0] for q in pts], [q[1] for q in pts]
                    mark_rect(min(xs), min(ys), max(xs), max(ys), pad=0)
        elif role in interference.TEXT_ROLES:
            r = interference.visible_rect(el)
            if r:
                a, b = to_mm((r[0], r[1])), to_mm((r[2], r[3]))
                mark_rect(a[0], a[1], b[0], b[1], pad=0)
    out = []
    min_cells = int(FREE_MIN_MM / FREE_CELL_MM)
    for _ in range(FREE_MAX_RECTS):
        best = _largest_empty(busy, nx, ny)
        if best is None:
            break
        i0, j0, i1, j1 = best
        if i1 - i0 + 1 < min_cells or j1 - j0 + 1 < min_cells:
            break
        out.append(
            {
                "box_mm": [
                    ax0 + i0 * FREE_CELL_MM,
                    ay0 + j0 * FREE_CELL_MM,
                    (i1 - i0 + 1) * FREE_CELL_MM,
                    (j1 - j0 + 1) * FREE_CELL_MM,
                ]
            }
        )
        for j in range(j0, j1 + 1):
            for i in range(i0, i1 + 1):
                busy[j][i] = True
    return out


def _largest_empty(busy, nx, ny):
    """最大全空矩形（直方图 + 单调栈，O(nx·ny)）：(i0, j0, i1, j1) 或 None。"""
    heights = [0] * nx
    best, best_area = None, 0
    for j in range(ny):
        for i in range(nx):
            heights[i] = 0 if busy[j][i] else heights[i] + 1
        stack: list[int] = []
        for i in range(nx + 1):
            h = heights[i] if i < nx else 0
            while stack and heights[stack[-1]] >= h:
                top = stack.pop()
                height = heights[top]
                left = stack[-1] + 1 if stack else 0
                area = height * (i - left)
                if height and area > best_area:
                    best_area, best = area, (left, j - height + 1, i - 1, j)
            stack.append(i)
    return best
