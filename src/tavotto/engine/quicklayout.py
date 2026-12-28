"""一键排版（ADR 0199）：引擎侧编排——收集几何、问闭源求解器、校验操作、按规范修、量验收指标。

**只算不写**（照 `/api/engine/specfix`）：每张图的渲染由调用方给的 `render(patches)` 做；本模块不碰文档、不落盘。
事务结束时，每张图 worker 的热态要么是 B0，要么是回给前端的那份列表；任何一次渲染不干净由调用方作废 worker。

权益判断只在这里（`license.has("quick-layout")`，ADR 0199 §九）；免费能力（specfix、拖边改图幅、加标签）
的模块里不出现任何判断。sidecar 只拿到数字与结构：角色与外框，不给文字、数据、文件名或路径（ADR 0198 §三）。
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import re
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractContextManager, nullcontext
from copy import deepcopy
from dataclasses import dataclass, field, fields, replace
from itertools import combinations

from . import (
    interference,
    layoutassembly,
    layoutdemand,
    layoutflow,
    layoutfonts,
    layoutframe,
    layoutink,
    layoutintent,
    layoutpeers,
    layouttitles,
    license as engine_license,
    preflight as preflight_mod,
    profiles,
    prohost,
    quicklayoutfig,
    specfix,
    textink,
)

LOG = logging.getLogger("tavotto.quicklayout")

FEATURE = "quick-layout"
#: 一次尝试最多几轮。求解器把文字占的 mm 当常数，图一缩小，柱顶数字、长刻度标签就会多伸出去一点，要逐轮逼近；
#: 普通的柱状图常要 5–6 轮（2026-12-11 用户实例：第 3 轮只差 0.1 mm 就整份作废）。一轮约 0.3 s，收敛就提前停
MAX_ROUNDS = 10
#: 连续这么多轮没有变好 = 不会收敛了，不再空跑
STALL_ROUNDS = 3
#: 轮数用完仍剩这么一点（mm）的留白 / 间距欠缺：肉眼看不出，照样算排好；文字超出图框（会被裁）与重叠不在此列
RESIDUAL_MM = 0.3
PT_MM = 25.4 / 72.0
#: 验收阈值（ADR 0199 §六）
ALIGN_TOL_MM = 0.1 * PT_MM
GAP_TOL_MM = 0.1
WIDTH_TOL_MM = 0.1
#: 页面四周文字外沿到页边的空隙（用户没设安全边距时；ADR 0199 §六，维护者 2026-11-20 定）
DEFAULT_PADDING_MM = 2.0
#: 文字外沿离图框至少这么远：字形会略微超出测得的外框，贴着图框会被裁（2026-11-20 走查）
EDGE_MIN_MM = 0.2
EDGE_TOL_MM = 0.05
#: 按规范修了哪几类（给胶囊那一行灰字）：属性 → 类别码
SPEC_CATEGORY = {
    "fontfamily": "font_family",
    "fontsize": "font_size",
    "title_fontsize": "font_size",
    "tick_fontsize": "font_size",
    "linewidth": "line_width",
    "width": "line_width",
    "direction": "tick_direction",
    "frameon": "legend_frame",
    "weight": "text_weight",
}
#: 求解器只看得到这些角色（ADR 0199 §四）
ELEMENT_ROLES = frozenset({"axes", "colorbar"})
TARGETS = ("single", "double", "page", "auto")
#: `auto` 时单张多子图的原宽落在这个范围（mm）就保持；更宽的是按大图幅作的图，照旧排到双栏宽
KEEP_WIDTH_MM = (80.0, 190.0)
#: 画布：keep = 在用户定好的画布里排；fit = 页宽取期刊栏宽、页高跟着内容（ADR 0199 §一，维护者 2026-11-20）
CANVAS_MODES = ("keep", "fit")
MAX_COLUMNS = 6
#: 「排稳了」的门槛（ADR 0199 2026-12-12 修订）：相邻两轮每张图的盒子（x / y / 宽 / 高）与图幅各边的变化都不超过它才算稳。
#: 求解器把刻度 / 柱顶数字占的 mm 当常数，按数据坐标放的文字却随绘图区高度变，一轮只逼近一步；只看「合格」就停，
#: 再点一次一键排版图还会再缩 1.5–3 mm。取 0.05 mm（与 `EDGE_TOL_MM` 同量级）：远小于 `RESIDUAL_MM`、
#: 也小于 500 dpi 的一个像素，肉眼与导出都看不出，同时比真机每轮的 1.5–3 mm 漂移小两个量级。
BOX_STABLE_MM = 0.05
#: 页高上限（mm），多图一键排版、跟着内容、没指定列数时用：超过就加一列重排。取一个保守的版心高度；
#: 一列排下四张宽图曾把页高拉到约 470 mm。期刊规定的最大图高更小时用期刊的（`_page_height_limit`，ADR 0218 第 4 期）。
MAX_PAGE_H_MM = 240.0
#: 为压低页高而加列时，本身含多个子图的图：里面任何一个子图的绘图区宽度不许缩到原来的这个比例以下（宁可高，也不把子图挤成一条）
MIN_INNER_SHRINK = 0.5
#: 绘图区还有这么宽（mm）就不算挤成一条，哪怕不到原来的一半：原图越宽，「一半」越容易误伤仍然清楚的两列
READABLE_INNER_MM = 20.0
#: 画布上的「(a)」离图框多近算这张图的（mm；前端 `SUB_LABEL_CLEAR_MM`）
LABEL_NEAR_MM = 5.0
OPS = frozenset({"panel.place", "figure.size", "axes.position", "label.place"})
MAX_PAGE_MM = 2000.0
#: 图内重叠（ADR 0199 §六，2026-12-14 修订）：图例压住数据墨迹、压住刻度 / 轴标题 / 标题是硬条件，先自动挪图例、挪不开才整份作废
LEGEND_ROLES = frozenset({"legend", "legend_text"})
LEGEND_CLASH_ROLES = frozenset({"ticklabel", "axis_label", "title"})
#: 图例在坐标轴里的候选位置（九宫格去掉正中，顺序同 `ai_data_template` 的试位：先角落、后边中）
LEGEND_INSIDE = (
    "upper right",
    "upper left",
    "lower right",
    "lower left",
    "center right",
    "center left",
    "upper center",
    "lower center",
)
#: 轴内放不下时放到坐标轴外上方：图例左下角对着坐标轴左上角往上 0.02 个轴高（轴分数坐标）
LEGEND_OUTSIDE_ANCHOR = [0.0, 1.02]
#: 图例哪儿都放不下时，那几行图框依次加高到几倍再排
LEGEND_ROOM_STEPS = (1.08, 1.2, 1.35)


class QuickLayoutError(Exception):
    """方案作废。`code` 给前端选一句话：`not_licensed` / `unavailable` / `too_few` / `invalid_plan` / `not_converged` / `render_failed`；
    图内排版另有 `pro_outdated`（组件太旧、不认图内排版的命令）与 `figure_obstacle`（图里有放不开的元素）。"""

    def __init__(
        self, code: str, detail: str = "", refs: tuple[str, ...] = (), why: str = ""
    ) -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        #: 是哪几张图造成的（面板 key）：界面据此点名，不让用户猜
        self.refs = refs
        #: 同一个码下的具体原因（闭集，目前只有 `legend_overlap`：图例压住数据 / 刻度、挪不开）：界面据此换一句话；
        #: 不另立失败码，使遥测的失败码闭集（`protelemetry.REASONS`）不变
        self.why = why


Render = Callable[[list], dict]


@dataclass
class Panel:
    key: str
    rel_id: str
    base: list
    box: list[float]
    render: Render
    patches: list = field(default_factory=list)
    manifest: dict | None = None
    #: 本次事务首次渲染的清单（只套了 `base`，还没缩图）
    pristine: dict | None = None
    svg_path: str | None = None  # 与 `manifest` 同一次渲染的画布 SVG；没有就只按布局框判重叠
    size_mm: list[float] = field(default_factory=list)
    gid_of: dict[str, str] = field(default_factory=dict)  # 元素短号 → gid
    equal_aspect: bool = False
    specfix_ok: bool | None = None
    #: 试过、图例挪不开的 (图例, 几何) ——同样的几何不再重试（每轮每图 9 次真渲染）
    legend_failed: set = field(default_factory=set)
    #: 这次排版放到标题上方的图例：锚点按轴高的倍数写，轴高变了要重新对准（`_retune_over_title`）
    legend_over: set = field(default_factory=set)
    #: 这次排版改成横排的图例（原来都没有列数覆盖）：换别的摆法时去掉
    legend_cols: set = field(default_factory=set)
    projection_failed: set = field(default_factory=set)
    # 自动序号的角落放不下。只记上一次实测不合格的局部输入，不保留清单。
    frame_miss: bytes | None = None
    #: 等比组图在外层改图幅之前，各主轴绘图区的实际宽高（mm）。
    initial_plots: dict[str, tuple[float, float]] = field(default_factory=dict)
    # 只差轴文字边距的小图，等整版排好后按实测复查。
    pending_margin: tuple[dict, list[tuple[str, str]]] | None = None
    #: 装着的是旧版组件（`_modern` 为假）：这一次按旧判据走
    legacy: bool = False
    # 仅记录本轮确实收紧了间距的图例。退出横排时手动设定仍须保留。
    compact_legends: set = field(default_factory=set)
    # 关掉了规范修正：标注和图例不做新的避让，只做排版本来就要做的那些。
    keep_content: bool = False


def _modern(pro_caps: frozenset[str] | None, solver: Callable | None) -> bool:
    """组件认不认新版排版输入（`CAP_SOLO` 随它们同一版发布）。

    用户手上的组件与 App 会错开更新：旧组件不认「刻度要多宽」「原始比例」这些提示，照新判据验收只会不停减列。
    所以旧组件一律按原来的判据走。开发用的本地求解器没声明能力时按新版算。"""
    if pro_caps is None:
        if solver is not None:
            return True
        try:
            pro_caps = prohost.caps(FEATURE)
        except prohost.ProUnavailable as exc:
            raise QuickLayoutError("unavailable", exc.code) from None
    return CAP_SOLO in pro_caps


def licensed() -> bool:
    return engine_license.has(FEATURE)


# ---------------------------------------------------------------------------
# 质量闸：新解法不许比组件 1.0.2 走的旧路径差
# ---------------------------------------------------------------------------
#: 1.0.2 组件报的能力：带它走一遍，宿主与组件都按旧判据解，结果与线上一致
BASELINE_CAPS = frozenset({layoutintent.CAP_PLACEMENT})
#: 主绘图区的最小短边或最小面积比旧结果小到这个比例以下，算变差
GATE_KEEP = 0.9
#: 新结果少了重叠时放宽到这个比例
GATE_HALF = 0.5
#: 旧结果本身看得清时，新结果的页高最多多出这么多
GATE_TALLER = 1.25
#: 旧结果「看得清」：没有新增重叠，且最小绘图区短边不小于它（mm）
GATE_READABLE_MM = 18.0
#: 现行解法的结果里最小绘图区短边小于它（mm）就带上“绘图区偏小”提示
GATE_SMALL_MM = 12.0
#: 新解法已经用掉这么久（秒）就不再求第二遍
GATE_BUDGET_S = 30.0
#: 组件回执的字段缺了、类型不对时，宿主解析会抛的异常。渲染进程的错误不在其中，照旧上抛
BAD_REPLY = (AttributeError, IndexError, KeyError, TypeError, ValueError)


@dataclass(frozen=True)
class Shape:
    side: float
    area: float
    height: float
    clashes: int
    #: 原稿里等宽 / 等高、这一版里不再相等的子图对数
    unequal: int = 0


def _crossed_legends(manifest: dict) -> int:
    """曲线或数据实际穿过图例框、图例文字框的图例数（干涉检测里「确定」与量得到几何的「可能」）。"""
    by_gid = {e.get("gid"): e for e in manifest.get("elements") or []}
    out = 0
    for issue in interference.detect(manifest):
        if issue.get("id") != interference.CHECK_LEGEND_OVER_DATA:
            continue
        hits = (issue.get("detail") or {}).get("targets") or []
        if (issue.get("detail") or {}).get("certain") or any(
            ((by_gid.get(g) or {}).get("geometry") or {}).get("paths") for g in hits
        ):
            out += 1
    return out


#: 实测绘图区的宽或高差在这以内算相等（mm）
SAME_PLOT_MM = 0.1


def _plot_sizes(manifest: dict, scale: float = 1.0) -> dict[str, tuple[float, float]]:
    width, height = manifest["size_mm"]
    return {
        a["gid"]: (a["bbox"][2] * width * scale, a["bbox"][3] * height * scale)
        for a in _main_axes(manifest)
    }


def _equal_pairs(panel: Panel) -> list[tuple[str, str, int]]:
    """原稿（不带任何覆盖）里等宽（0）或等高（1）的主绘图区对。"""
    probe = replace(panel, patches=[])
    _render(probe, [])
    sizes = _plot_sizes(probe.manifest or {})
    return [
        (a, b, d)
        for a, b in combinations(sorted(sizes), 2)
        for d in (0, 1)
        if abs(sizes[a][d] - sizes[b][d]) <= SAME_PLOT_MM
    ]


def _shape(panels: list[Panel], out: dict, equal: dict[str, list] | None = None) -> Shape:
    """按落位后的实际渲染量最小的主绘图区、重叠数与没保住的等大子图。同时把各图留在这一版结果上。"""
    by_key = {e["key"]: e for e in out["panels"]}
    sides, areas, clashes, unequal = [], [], 0, 0
    for p in panels:
        if p.key not in by_key:
            continue
        _render(p, list(by_key[p.key]["patches"]))
        manifest = p.manifest or {}
        sizes = _plot_sizes(manifest, by_key[p.key]["box"][2] / manifest["size_mm"][0])
        for w, h in sizes.values():
            sides.append(min(w, h))
            areas.append(w * h)
        unequal += sum(
            a in sizes and b in sizes and abs(sizes[a][d] - sizes[b][d]) > SAME_PLOT_MM
            for a, b, d in (equal or {}).get(p.key, ())
        )
        clashes += len(_clashes(manifest)) + _crossed_legends(manifest)
    return Shape(
        min(sides, default=0.0), min(areas, default=0.0), out["page"]["h"], clashes, unequal
    )


def worse(new: Shape, old: Shape) -> bool:
    """页面变矮不能拿绘图区变小来换；旧结果看得清时，也不能为放大而把页面拉得很长。"""
    if new.clashes > old.clashes:
        return True
    if new.clashes < old.clashes:
        # 少了重叠可以稍小，不能小到看不清
        return new.side < GATE_HALF * old.side or new.area < GATE_HALF * old.area
    # 原稿等大、旧结果保住了，新结果不许拉出大小
    if new.unequal > old.unequal:
        return True
    if new.side < GATE_KEEP * old.side or new.area < GATE_KEEP * old.area:
        return True
    return (
        not old.clashes and old.side >= GATE_READABLE_MM and new.height > GATE_TALLER * old.height
    )


def _at_rest(inputs: list[Panel], out: dict) -> bool:
    """这一版结果与进来时的摆放看不出差别：说明当前版面就是它上次排出来的。"""

    def close(a, b) -> bool:
        if isinstance(a, list) and isinstance(b, list):
            return len(a) == len(b) and all(map(close, a, b))
        if _finite(a, b):
            return abs(a - b) <= 0.003 * max(1.0, abs(a))
        return a == b

    by_key = {e["key"]: e for e in out["panels"]}
    for p in inputs:
        if (e := by_key.get(p.key)) is None:
            continue
        if any(abs(a - b) > SAME_MM for a, b in zip(p.box, e["box"], strict=True)):
            return False
        old = {(x["gid"], x["prop"]): x["value"] for x in p.base}
        new = {(x["gid"], x["prop"]): x["value"] for x in e["patches"]}
        if old.keys() != new.keys() or not all(close(old[k], new[k]) for k in old):
            return False
    return True


def guarded(
    panels: list[Panel],
    solve: Callable[[list[Panel], frozenset[str] | None], dict],
    pro_caps: frozenset[str] | None = None,
) -> dict:
    """新版组件下同一请求求两遍：现行解法，与组件 1.0.2 的旧路径。现行解法排不下或更差就用旧的。

    `solve(panels, pro_caps)` 是 `plan` / `plan_figure` 的调用。旧组件只求一遍。`panels` 每张停在
    返回结果的覆盖上；两遍都失败时抛现行解法的错。"""
    if pro_caps is None and licensed():
        try:
            pro_caps = prohost.caps(FEATURE)
        except prohost.ProUnavailable:
            pro_caps = None  # 让 solve 按原样报原因
    if pro_caps is None or CAP_SOLO not in pro_caps:
        return solve(panels, pro_caps)

    def copies() -> list[Panel]:
        # 排版途中往图例记忆这些集合里添东西；第二遍不许接着第一遍的记
        return [
            replace(
                p, **{f.name: deepcopy(getattr(p, f.name)) for f in fields(p) if f.name != "render"}
            )
            for p in panels
        ]

    spare, spare_inputs = copies(), copies()
    started = time.perf_counter()
    new, error = None, None
    try:
        new = solve(panels, pro_caps)
    except QuickLayoutError as exc:
        error = exc
    except BAD_REPLY:
        LOG.warning("一键排版：现行解法的回执处理出错，改用旧路径", exc_info=True)
        error = QuickLayoutError("invalid_plan", "bad reply")
    if new is not None and time.perf_counter() - started > GATE_BUDGET_S:
        return new
    try:
        old = solve(spare, BASELINE_CAPS)
        equal = {p.key: _equal_pairs(p) for p in spare_inputs}
        old_shape = _shape(spare, old, equal)
    except (QuickLayoutError, *BAD_REPLY):
        LOG.warning("一键排版：旧路径这一遍没有结果", exc_info=True)
        if new is None:
            raise error from None
        old = None
    keep_new = old is None
    reason = f"现行解法失败 {error.code}" if error else ""
    new_shape = None
    if old is not None and new is not None:
        try:
            new_shape = _shape(panels, new, equal)
        except (QuickLayoutError, *BAD_REPLY) as exc:
            reason = f"现行解法量取失败 {type(exc).__name__}"
    if new_shape is not None:
        rest_new, rest_old = _at_rest(spare_inputs, new), _at_rest(spare_inputs, old)
        # 连点两次不能挪动版面：上次用的是哪一版，没有多出重叠就还用它
        if rest_new != rest_old:
            keep_new = (
                new_shape.clashes <= old_shape.clashes and new_shape.unequal <= old_shape.unequal
                if rest_new
                else new_shape.clashes < old_shape.clashes
            )
        else:
            keep_new = not worse(new_shape, old_shape)
        reason = f"现行 {new_shape} 旧 {old_shape}" + ("（当前版面是旧结果）" if rest_old else "")
    if not keep_new:
        LOG.info("一键排版用旧路径的结果：%s", reason)
        for p, q in zip(panels, spare, strict=True):
            p.patches, p.manifest, p.svg_path = q.patches, q.manifest, q.svg_path
    # 两遍共用绘图进程，量两版时各渲过一次：停回返回的这一版
    out = new if keep_new else old
    by_key = {e["key"]: e for e in out["panels"]}
    for p in panels:
        if p.key in by_key:
            _render(p, list(by_key[p.key]["patches"]))
    if keep_new:
        # 现行解法排出来但偏小（旧路径常常根本排不出）：照样给结果，点名最小的那张请用户加宽版面。
        # 只看这一版本身，连点两次提示不消失
        out = {**out, **_small_plot_advice(panels, GATE_SMALL_MM)}
    return out


# ---------------------------------------------------------------------------
# 几何
# ---------------------------------------------------------------------------
def _finite(*vals: object) -> bool:
    return all(
        isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in vals
    )


def _upsert(patches: list, gid: str, prop: str, value) -> list:
    out = [p for p in patches if not (p.get("gid") == gid and p.get("prop") == prop)]
    out.append({"gid": gid, "prop": prop, "value": value})
    return out


def _figure(manifest: dict) -> dict:
    for e in manifest.get("elements") or []:
        if e.get("role") == "figure":
            return e
    raise QuickLayoutError("render_failed", "no figure element")


def _main_axes(manifest: dict) -> list[dict]:
    """主坐标轴：去掉色条轴；外框完全落在另一个主轴里面的（inset）也去掉（ADR 0199 §三）。"""
    axes = [
        e
        for e in manifest.get("elements") or []
        if e.get("role") in quicklayoutfig.axes_roles(manifest)
        and not e.get("is_colorbar")
        and len(e.get("bbox") or []) == 4
    ]

    def inside(a: dict, b: dict) -> bool:
        ax, ay, aw, ah = a["bbox"]
        bx, by, bw, bh = b["bbox"]
        return (
            a is not b
            and ax >= bx
            and ay >= by
            and ax + aw <= bx + bw
            and ay + ah <= by + bh
            and aw * ah < bw * bh
        )

    return [a for a in axes if not any(inside(a, b) for b in axes)]


def _union(rects: list[list[float]]) -> list[float]:
    x0 = min(r[0] for r in rects)
    y0 = min(r[1] for r in rects)
    x1 = max(r[0] + r[2] for r in rects)
    y1 = max(r[1] + r[3] for r in rects)
    return [x0, y0, x1, y1]


def _equal_aspect(manifest: dict) -> bool:
    return any(
        quicklayoutfig.equal_aspect(e)
        for e in manifest.get("elements") or []
        if e.get("role") in quicklayoutfig.axes_roles(manifest)
    )


def _measured_ink(manifest: dict) -> list[float] | None:
    ink = _figure(manifest).get("ink_bbox")
    if isinstance(ink, list) and len(ink) == 4 and _finite(*ink):
        return [float(v) for v in ink]
    return None


def _ink(manifest: dict) -> list[float]:
    return _measured_ink(manifest) or [0.0, 0.0, 1.0, 1.0]


# ---------------------------------------------------------------------------
# 与求解器之间的输入输出
# ---------------------------------------------------------------------------
def _panel_input(
    ref: str, p: Panel, minimum: list[float] | None = None, *, per_axis: bool = False
) -> dict:
    m = p.manifest or {}
    elements = []
    p.gid_of = {}
    mains = {id(e) for e in _main_axes(m)}
    reserve = quicklayoutfig.edge_clearance(m, INNER_GAP_MM)
    if minimum:
        reserve = [max(a, b) for a, b in zip(reserve or [0.0] * 4, minimum, strict=True)]
    n = 0
    for e in m.get("elements") or []:
        if e.get("role") not in quicklayoutfig.axes_roles(m) or len(e.get("bbox") or []) != 4:
            continue
        n += 1
        er = f"e{n}"
        p.gid_of[er] = e["gid"]
        role = "colorbar" if e.get("is_colorbar") else "axes"
        main = role == "axes" and id(e) in mains
        element = {
            "ref": er,
            "role": role,
            "main": main,
            "bbox": [round(float(v), 6) for v in e["bbox"]],
        }
        # 等比图里也可以有普通轴。只标明哪些主轴的宽高比受约束，避免把
        # 旁边折线图随图幅变化的比例当作下一轮的固定读数条件。
        if per_axis and main and p.equal_aspect and len(mains) > 1:
            element["equal_aspect"] = quicklayoutfig.equal_aspect(e)
        elements.append(element)
    return {
        "ref": ref,
        "kind": "figure",
        "box": [round(v, 4) for v in p.box],
        "size_mm": [round(float(v), 4) for v in p.size_mm],
        "aspect_locked": True,
        "equal_aspect": p.equal_aspect,
        "ink_bbox": [round(v, 6) for v in _ink(m)],
        **({"edge_clearance_mm": reserve} if reserve else {}),
        "elements": elements,
    }


#: 脚本用 `fig.text(…)` 写的文字：位置是整张图的比例，图幅变了不会跟着子图走
FIG_TEXT_PREFIX = "fig.texts_"


def _carry_texts(p: Panel, size: list[float], pos: dict[str, list[float]]) -> None:
    """外层要挪这张多子图里的子图：定在图上绝对位置的子图标签与共享轴标题
    跟着各自的子图走：有 `pos_frac` 覆盖的（多半是上一次排版写的），和脚本用 `fig.text(…)` 写的。
    不跟的话它们留在原处、被算进文字外沿：图一缩小就露在图外、怎么也收不进来，或者再点一次排版就越排越偏。"""
    pinned = {x.get("gid") for x in p.patches if x.get("prop") == "pos_frac"}
    try:
        a = quicklayoutfig.analyze(p.manifest or {})
    except ValueError:
        return
    if len(a.mains) < 2:
        return
    (w0, h0), (w, h) = a.size, size
    old = {m.gid: m.plot for m in a.mains}
    new = {g: [r[0] / w0 * w, r[1] / h0 * h, r[2] / w0 * w, r[3] / h0 * h] for g, r in old.items()}
    for g, (x, y, pw, ph) in pos.items():  # position 是 y 向上的比例
        if g in new:
            new[g] = [x * w, (1 - y - ph) * h, (x + pw) * w, (1 - y) * h]
    moved = []
    if a.shared:
        targets = dict(quicklayoutfig.follow(a, new)[1])
        for t in a.shared:
            if p.legacy:  # 旧组件：照原来的做法，只跟着子图走
                moved.append((t.gid, t.rect, t.anchor, targets[t.gid]))
                continue
            # 首轮只缩图幅时，保留原始毫米间距有时会把共享标题移出图外。
            # 先把它推回图框内。和刻度的间距仍按实际重绘结果验收。
            to = targets[t.gid]
            for i, limit in enumerate((w, h)):
                shift = max(0.5 - to[i], min(0.0, limit - 0.5 - to[i + 2]))
                to[i] += shift
                to[i + 2] += shift
            moved.append((t.gid, t.rect, t.anchor, to))
    for lab in a.labels:
        dx, dy = new[lab.group][0] - old[lab.group][0], new[lab.group][1] - old[lab.group][1]
        r = lab.rect
        moved.append((lab.gid, r, lab.anchor, [r[0] + dx, r[1] + dy, r[2] + dx, r[3] + dy]))
    for gid, rect, anchor, to in moved:
        if gid in pinned or str(gid).startswith(FIG_TEXT_PREFIX):
            frac = quicklayoutfig.anchor_for(rect, anchor, a.size, to, (w, h))
            p.patches = _upsert(p.patches, gid, "pos_frac", frac)


def _apply_ops(
    ops: object, refs: dict[str, Panel], page: dict, *, digits: int = 4
) -> dict[str, list]:
    """校验并落成各图候选覆盖与新摆放；任何一条不合规整份作废（ADR 0199 §五）。返回 `{"labels": [...]}`。"""
    if not isinstance(ops, list):
        raise QuickLayoutError("invalid_plan", "ops not a list")
    labels: list[dict] = []
    staged: dict[str, dict] = {ref: {"box": None, "size": None, "pos": {}} for ref in refs}
    # 页面随内容收紧（ADR 0199 §五），这里只防荒谬值
    pw = ph = MAX_PAGE_MM
    for op in ops:
        if not isinstance(op, dict) or op.get("op") not in OPS:
            raise QuickLayoutError("invalid_plan", "unknown op")
        ref = op.get("ref")
        if ref not in refs:
            raise QuickLayoutError("invalid_plan", "unknown ref")
        kind = op["op"]
        if kind == "panel.place":
            x, y, w, h = (op.get(k) for k in ("x", "y", "w", "h"))
            if (
                not _finite(x, y, w, h)
                or w <= 0
                or h <= 0
                or x < -0.01
                or y < -0.01
                or x + w > pw + 0.01
                or y + h > ph + 0.01
            ):
                raise QuickLayoutError("invalid_plan", "panel outside page")
            staged[ref]["box"] = [float(x), float(y), float(w), float(h)]
        elif kind == "figure.size":
            w, h = op.get("w"), op.get("h")
            if not _finite(w, h) or not (5 <= w <= 1000 and 5 <= h <= 1000):
                raise QuickLayoutError("invalid_plan", "bad size")
            staged[ref]["size"] = [round(float(w), 3), round(float(h), 3)]
        elif kind == "axes.position":
            er = op.get("element_ref")
            gid = refs[ref].gid_of.get(er) if isinstance(er, str) else None
            x, y, w, h = (op.get(k) for k in ("x", "y", "w", "h"))
            if (
                gid is None
                or not _finite(x, y, w, h)
                or w <= 0
                or h <= 0
                or x < -0.5
                or y < -0.5
                or x + w > 1.5
                or y + h > 1.5
            ):
                raise QuickLayoutError("invalid_plan", "bad axes position")
            # 求解器用 y 向下的外框比例；`axes.position` 是 matplotlib 的 [左, 下, 宽, 高]（y 向上）
            staged[ref]["pos"][gid] = [round(v, digits) for v in (x, 1.0 - y - h, w, h)]
        elif kind == "label.place":
            x, y = op.get("x"), op.get("y")
            if not _finite(x, y) or not (0 <= x <= pw and 0 <= y <= ph):
                raise QuickLayoutError("invalid_plan", "bad label")
            labels.append({"ref": ref, "x": round(float(x), 3), "y": round(float(y), 3)})
    for ref, s in staged.items():
        p = refs[ref]
        if s["box"] is not None:
            p.box = s["box"]
        if s["size"] is not None:
            _carry_texts(p, s["size"], s["pos"])
            p.patches = _upsert(p.patches, "figure", "size_mm", s["size"])
        for gid, pos in s["pos"].items():
            p.patches = _upsert(p.patches, gid, "position", pos)
    return {"labels": labels}


def _roundoff(p: Panel, previous: list, frame: list[float]) -> bool:
    """单轴末轮只差图幅和轴框的舍入时，复用已画好的那一整份覆盖。

    判断以毫米计，图幅至多差两个千分位，轴框四条边各不超过 0.01 mm。
    返回真时调用方必须沿用上次的真实图幅与覆盖，并重新核对整页。
    """
    if (
        p.equal_aspect
        or not previous
        or len(previous) != len(p.patches)
        or len(frame) != 6
        or max(abs(a - b) for a, b in zip(frame[:4], p.box, strict=True)) > 0.00201
        or list(p.size_mm) != frame[4:]
    ):
        return False
    mains = _main_axes(p.manifest or {})
    if len(mains) != 1 or mains[0].get("position_locked"):
        return False
    axis = mains[0]["gid"]
    sizes = positions = None
    for old, new in zip(previous, p.patches, strict=True):
        prop = old.get("prop")
        if (old.get("gid"), prop) not in (("figure", "size_mm"), (axis, "position")):
            if old != new:
                return False
            continue
        a, b = old.get("value"), new.get("value")
        if old.keys() != new.keys() or any(old[k] != new[k] for k in old if k != "value"):
            return False
        count = 2 if prop == "size_mm" else 4
        if not all(isinstance(v, list) and len(v) == count and _finite(*v) for v in (a, b)):
            return False
        if count == 2:
            if sizes is not None or max(abs(x - y) for x, y in zip(a, b, strict=True)) > 0.00201:
                return False
            sizes = a, b
        else:
            if positions is not None:
                return False
            positions = a, b
    if sizes is None or positions is None:
        return False

    def edges(size, position):
        w, h = size
        x, y, dx, dy = position
        return x * w, y * h, (x + dx) * w, (y + dy) * h

    a, b = (edges(s, r) for s, r in zip(sizes, positions, strict=True))
    return all(abs(x - y) <= 0.01 for x, y in zip(a, b, strict=True))


def _render(p: Panel, patches: list) -> None:
    _adopt_render(p, p.render(patches))


def _adopt_render(p: Panel, resp: dict) -> None:
    m = resp.get("manifest")
    if not isinstance(m, dict) or resp.get("warnings"):
        raise QuickLayoutError("render_failed", p.rel_id)
    p.manifest = {**m, quicklayoutfig.LEGACY: True} if p.legacy else m
    p.svg_path = resp.get("svg_path")
    size = m.get("size_mm")
    if not (isinstance(size, list) and len(size) == 2 and _finite(*size)):
        raise QuickLayoutError("render_failed", "no size")
    p.size_mm = [float(size[0]), float(size[1])]
    p.equal_aspect = _equal_aspect(p.manifest)


# ---------------------------------------------------------------------------
# 大图幅先等比缩小（ADR 0199，2026-12-25 修订）
# ---------------------------------------------------------------------------
#: 缩小后正文字号（各文字字号的中位数）停在这里，不再往下缩
DOWNSCALE_FONT_PT = layoutfonts.BODY_PT
#: 单个文字缩小后的下限（原来就更小的不放大）：再小读不清，也躲开 matplotlib 3.11 用 macOS 自带 Helvetica
#: 画极小字时的「failed to load glyph」
DOWNSCALE_MIN_FONT_PT = layoutfonts.MIN_PT
#: 只差这么一点就不动（正常图幅的图照旧，不碰用户的字号线宽）
DOWNSCALE_MIN = 0.85
#: 以 pt 计、要跟着图幅一起缩的属性：角色 → 属性。图例内部的间距是字号的倍数，跟着字号走，不列
_TEXT_ROLES = ("axis_label", "title", "text")
_PT_PROPS: dict[str, tuple[str, ...]] = {
    **{r: ("fontsize",) for r in _TEXT_ROLES},
    "ticks": ("fontsize", "length", "width", "minor_length", "minor_width"),
    "legend": ("fontsize", "title_fontsize", "frame_linewidth"),
    "legend_text": ("handle_linewidth", "handle_markersize"),
    "axes": (
        "grid_linewidth",
        "spine_top_linewidth",
        "spine_right_linewidth",
        "spine_bottom_linewidth",
        "spine_left_linewidth",
    ),
    "line": ("linewidth", "markersize"),
    "errorbar": ("linewidth", "capsize", "cap_thickness"),
    "bar_series": ("linewidth", "hatch_linewidth"),
    "arrow_patch": ("linewidth", "mutation_scale"),
    "scatter": ("size", "linewidth"),
    "fill": ("linewidth",),
    "collection": ("linewidth",),
    "colorbar": ("tick_fontsize", "outline_width"),
}
#: 点面积（pt²）：按比例的平方缩
_AREA_PROPS = frozenset({("scatter", "size")})


def _downscale_factor(
    manifest: dict, width_mm: float, target_mm: float, *, original: bool = False
) -> float:
    """整张图该缩到几倍：缩到目标宽度，但正文字号不缩到 `DOWNSCALE_FONT_PT` 以下。1.0 = 不用缩。"""
    sizes = sorted(
        float(v)
        for e in manifest.get("elements") or []
        if e.get("role") in (*_TEXT_ROLES, "ticks", "legend")
        for f in e.get("editable") or []
        if f.get("prop") == "fontsize"
        and _finite(v := f.get("value_original", f.get("value")) if original else f.get("value"))
        and v > 0
    )
    if not sizes or width_mm <= target_mm:
        return 1.0
    k = max(target_mm / width_mm, DOWNSCALE_FONT_PT / sizes[len(sizes) // 2])
    return k if k < DOWNSCALE_MIN else 1.0


def _downscale(p: Panel, target_mm: float) -> set[str]:
    """按大图幅作的图（二三十英寸宽、二三十 pt 的字，摆上画布缩小着看）：图幅、字号、线宽、标记一起等比缩小，
    排版从用户眼里看到的那个样子出发。不缩的话，改到栏宽时字还是二三十 pt，列里没有地方。返回动了哪几类。"""
    k = _downscale_factor(p.manifest or {}, p.size_mm[0], target_mm)
    if k >= 1.0:
        return set()
    patches = _upsert(list(p.patches), "figure", "size_mm", [round(v * k, 3) for v in p.size_mm])
    changed: set[str] = set()
    for e in (p.manifest or {}).get("elements") or []:
        role = str(e.get("role"))
        for f in e.get("editable") or []:
            prop, v = f.get("prop"), f.get("value")
            if prop not in _PT_PROPS.get(role, ()) or not _finite(v) or float(v) <= 0:
                continue
            if f.get("mixed") and "fontsize" not in prop:
                # 组里各成员本来就不一样（气泡大小、逐点描边常常就是数据）：`value` 只是汇总值，写回去会把它们抹平
                if f.get("scalable"):
                    old = next((x["value"] for x in patches if x["gid"] == e["gid"] and x["prop"] == prop), None)  # fmt: skip
                    was = float(old["scale"]) if isinstance(old, dict) else 1.0
                    patches = _upsert(patches, e["gid"], prop, {"scale": round(was * k * k, 6)})
                continue
            new = float(v) * (k * k if (role, prop) in _AREA_PROPS else k)
            if "fontsize" in prop:
                new = max(new, min(float(v), DOWNSCALE_MIN_FONT_PT))
            lo, hi = f.get("min"), f.get("max")
            new = max(new, float(lo)) if _finite(lo) else new
            new = min(new, float(hi)) if _finite(hi) else new
            patches = _upsert(patches, e["gid"], prop, round(new, 3))
            changed.add(SPEC_CATEGORY.get(prop) or "other")
        if _finite(e.get("labelpad_pt")):
            patches = _upsert(patches, e["gid"], "labelpad", round(float(e["labelpad_pt"]) * k, 3))
    p.patches = patches
    _render(p, patches)
    return changed


# ---------------------------------------------------------------------------
# 图内重叠：图例压住数据 / 刻度 / 轴标题（ADR 0199 §六，2026-12-14 修订）
# ---------------------------------------------------------------------------
def legend_issues(manifest: dict | None, *, avoid_notes: bool = False) -> list[dict]:
    """图里「图例压住了什么」：`[{"legend": 图例 gid, "kind": "data" | "text" | "axes"}]`，空 = 没有。

    判据不另写——就是预检用的干涉检测（`interference.detect`，真实渲染几何）：
    * `legend-over-data` 且**确定**（有真实几何，不是只有包围盒的风险档）→ 压住数据墨迹；
    * `text-overlap` 的一方是图例（框或条目）、另一方是刻度文字 / 轴标题 / 标题 → 压住刻度或轴标题。
    * 试位时设 avoid_notes，连普通文字也要避开。原有标注冲突单独提示，不用它否决整页。
    * `text-over-axes` 的文字是图例：图例落进了别的子图的绘图区（跨子图，`legend-over-data` 只查自己子图）。
    风险档（只有包围盒相交，量不出几何）不当硬条件：那是「可能」，不是「确定」，与预检的阻断口径一致。"""
    if not isinstance(manifest, dict):
        return []
    by_gid = {
        e.get("gid"): e
        for e in manifest.get("elements") or []
        if isinstance(e, dict) and e.get("gid")
    }

    def legend_of(gid: str) -> str:
        el = by_gid.get(gid) or {}
        if el.get("role") == "legend":
            return gid
        parent = el.get("parent_gid")
        return parent if isinstance(parent, str) else interference.legend_of(gid)

    out: list[dict] = []
    for it in interference.detect(manifest):
        gids = it.get("gids") or []
        detail = it.get("detail") or {}
        if it.get("id") == interference.CHECK_LEGEND_OVER_DATA:
            if detail.get("certain") and gids:
                out.append({"legend": str(gids[0]), "kind": "data"})
        elif it.get("id") == interference.CHECK_TEXT_OVER_AXES and len(gids) == 2:
            # 图例落进了**别的**子图的绘图区（图幅里上下叠放的子图，挪到轴外上方时会压到上一个子图的数据）：同样是压住东西
            if (it.get("detail") or {}).get("roles", [None])[0] == "legend":
                out.append({"legend": str(gids[0]), "kind": "axes"})
        elif it.get("id") == interference.CHECK_TEXT_OVERLAP and len(gids) == 2:
            roles = list(detail.get("roles") or [])
            for i, role in enumerate(roles[:2]):
                other = roles[1 - i] if len(roles) == 2 else None
                if role in LEGEND_ROLES and (
                    other in LEGEND_CLASH_ROLES or (avoid_notes and other == "text")
                ):
                    lg = legend_of(str(gids[i]))
                    if lg:
                        out.append({"legend": lg, "kind": "text"})
    return out


#: 图例位置的三条 prop 共用一个位置模型（`legendmodel`）：换位置要一起写、一起清
POS_PROPS = ("loc", "loc_anchor", "loc_frac")
#: 换列数重来时要退回起点的几何覆盖（`plan` 的 `rewind`）
GEOMETRY_PROPS = frozenset({"size_mm", "position", "pos_frac", *POS_PROPS})


def _legend_el(manifest: dict | None, gid: str) -> dict | None:
    return next((e for e in (manifest or {}).get("elements") or [] if e.get("gid") == gid), None)


def _with_pos(patches: list, gid: str, pos: list[dict]) -> list:
    """去掉这个图例原有的位置覆盖（`loc` / `loc_anchor` / `loc_frac`），再落上新的。"""
    out = [x for x in patches if not (x.get("gid") == gid and x.get("prop") in POS_PROPS)]
    for patch in pos:
        out = _upsert(out, patch["gid"], patch["prop"], patch["value"])
    return out


def _legend_candidates(manifest: dict, gid: str) -> list[list[dict]]:
    """一个图例的候选摆法（每个是要写的几个 patch）：轴内八个位置，最后一个是轴外上方。

    都只用现成的键：`loc`（预设档位）与 `loc_anchor`（外侧锚点；manifest 没发这条字段 = 这个图例放不到轴外，只试轴内）。
    只给坐标轴自己的图例（`axes_*`）：图级图例（`fig.legend`）的锚点是图幅分数，套轴分数的锚点会飞出图幅。"""
    el = _legend_el(manifest, gid)
    if el is None or not gid.startswith("axes_"):
        return []
    props = {f.get("prop"): f.get("value") for f in el.get("editable") or []}
    if "loc" not in props:
        return []
    has_anchor = "loc_anchor" in props
    out = []
    for loc in LEGEND_INSIDE:
        if loc == props.get("loc") and not (has_anchor and props.get("loc_anchor")):
            continue  # 现在就在这儿（且没有外侧锚点）：不用试
        pos = [{"gid": gid, "prop": "loc", "value": loc}]
        if has_anchor:
            pos.append({"gid": gid, "prop": "loc_anchor", "value": None})
        out.append(pos)
    if has_anchor:
        out.append(
            [
                {"gid": gid, "prop": "loc", "value": "lower left"},
                {"gid": gid, "prop": "loc_anchor", "value": list(LEGEND_OUTSIDE_ANCHOR)},
            ]
        )
        over = _above_title(manifest, gid)
        if over is not None:
            out.append(
                [
                    {"gid": gid, "prop": "loc", "value": "lower left"},
                    {"gid": gid, "prop": "loc_anchor", "value": [LEGEND_OUTSIDE_ANCHOR[0], over]},
                ]
            )
    return out


#: 图例放到轴外上方时与同一子图标题的最小间距（mm）：贴着也算没让开
LEGEND_TITLE_GAP_MM = 0.8


def _title_box(manifest: dict, gid: str) -> list[float] | None:
    """这个图例所在子图的标题外框 `[x, y, w, h]`（图幅分数）；没有标题 = None。"""
    ax = gid.split(".")[0]
    for e in manifest.get("elements") or []:
        b = e.get("bbox") or []
        if e.get("role") == "title" and str(e.get("gid")).split(".")[0] == ax and len(b) == 4:
            return b if b[2] > 0 and b[3] > 0 else None
    return None


def _above_title(manifest: dict, gid: str) -> float | None:
    """图例放到标题上方要用的锚点高度（轴高的倍数，1 = 轴上沿）；没有标题 = None。"""
    title, ax = _title_box(manifest, gid), _legend_el(manifest, gid.split(".")[0])
    b = (ax or {}).get("bbox") or []
    if title is None or len(b) != 4 or b[3] <= 0:
        return None
    gap = LEGEND_TITLE_GAP_MM * 1.5 / float(manifest["size_mm"][1])
    return round(1 + (b[1] - title[1] + gap) / b[3], 4) if title[1] < b[1] else None


def _legend_entries(manifest: dict, gid: str) -> int:
    """图例有几个条目。"""
    return sum(
        1
        for e in manifest.get("elements") or []
        if e.get("role") == "legend_text" and str(e.get("gid")).startswith(gid + ".texts_")
    )


def _with_rows(p: Panel, gid: str, cands: list[list[dict]]) -> list[list[dict]]:
    """放到轴外上方的摆法，先试排成一行（只占一行字的高度），比子图宽就照原来竖着排。不排成两行：条目数是单数时参差不齐。

    只动原来就是一列的图例；脚本或用户自己设过列数的不碰。"""
    man = p.manifest or {}
    props = {
        f.get("prop"): f.get("value") for f in (_legend_el(man, gid) or {}).get("editable") or []
    }
    mine = gid in p.legend_cols
    if "ncol" not in props or (props["ncol"] != 1 and not mine):
        return cands
    if not mine and any(x.get("gid") == gid and x.get("prop") == "ncol" for x in p.patches):
        return cands
    n = _legend_entries(man, gid)
    out: list[list[dict]] = []
    for cand in cands:
        if any(x["prop"] == "loc_anchor" and x["value"] for x in cand):
            if n > 1:
                out.append([*cand, {"gid": gid, "prop": "ncol", "value": n}])
        out.append(cand)
    return out


_ROW_GAPS = {"columnspacing": 1.1, "handletextpad": 0.5}


def _row_patch(p: Panel, x: dict) -> bool:
    gid = x.get("gid")
    return (x.get("prop") == "ncol" and gid in p.legend_cols) or (
        x.get("prop") in _ROW_GAPS and gid in p.compact_legends
    )


def _compact_legend(p: Panel, gid: str, cand: list[dict]) -> list[dict] | None:
    """横排只宽出几毫米时，先试收紧默认间距。字号、图例文字、线段长度照旧。"""
    if p.legacy or gid in p.legend_cols:
        return None
    if any(
        x.get("gid") == gid and x.get("prop") in (*_ROW_GAPS, "ncol", *POS_PROPS) for x in p.base
    ) or any(x.get("gid") == gid and x.get("prop") in _ROW_GAPS for x in p.patches):
        return None
    m = p.manifest or {}
    lg = _legend_el(m, gid) or {}
    ax = _legend_el(m, gid.split(".")[0]) or {}
    props = {x["prop"]: x.get("value") for x in lg.get("editable") or []}
    n = next(x["value"] for x in cand if x["prop"] == "ncol")
    if (
        props.get("columnspacing") != 2.0
        or props.get("handletextpad") != 0.8
        or props.get("ncol") != n
        or not (pt := interference._num(props.get("fontsize")))
    ):
        return None
    a, b = lg["bbox"], ax["bbox"]
    over = (a[0] + a[2] - b[0] - b[2]) * m["size_mm"][0]
    if over > 0.5 + (0.9 * (n - 1) + 0.3 * n) * pt * PT_MM:
        return None
    return [*cand, *({"gid": gid, "prop": k, "value": v} for k, v in _ROW_GAPS.items())]


def _without_cols(p: Panel, gid: str) -> list:
    """去掉这次排版给这个图例设的列数。"""
    if gid not in p.legend_cols:
        return p.patches
    return [x for x in p.patches if not (x.get("gid") == gid and _row_patch(p, x))]


def _legend_too_wide(manifest: dict | None, gid: str) -> bool:
    """横排的图例比自己的子图还宽（右边多出 0.5 mm 以上）。"""
    man = manifest or {}
    lg, ax = _legend_el(man, gid), _legend_el(man, gid.split(".")[0])
    if lg is None or ax is None:
        return False
    a, b = lg["bbox"], ax["bbox"]
    return (a[0] + a[2] - b[0] - b[2]) * float(man["size_mm"][0]) > 0.5


def _retune_over_title(p: Panel) -> bool:
    """放到标题上方的图例：上一轮之后轴高变了，按现在的轴高重写锚点，离标题的距离才不会忽大忽小。返回有没有动。"""
    patches = p.patches
    for gid in sorted(p.legend_over):
        now = next((x["value"] for x in patches if x["gid"] == gid and x["prop"] == "loc_anchor"), None)  # fmt: skip
        over = _above_title(p.manifest or {}, gid)
        ax = _legend_el(p.manifest, gid.split(".")[0])
        if not now or over is None or ax is None:
            continue
        if abs(over - now[1]) * ax["bbox"][3] * p.size_mm[1] > 0.02:
            patches = _upsert(patches, gid, "loc_anchor", [now[0], over])
    if patches is p.patches:
        return False
    p.patches = patches
    _render(p, patches)
    return True


def _legend_hugs_title(manifest: dict | None, gid: str) -> bool:
    """轴外上方的图例贴着（不到 `LEGEND_TITLE_GAP_MM`）或压着自己子图的标题。轴内的图例不算：那是脚本原来的样子。"""
    man = manifest or {}
    lg, ax = _legend_el(man, gid), _legend_el(man, gid.split(".")[0])
    title = _title_box(man, gid)
    if lg is None or ax is None or title is None or len(lg.get("bbox") or []) != 4:
        return False
    x, y, w, h = lg["bbox"]
    if y + h > ax["bbox"][1]:
        return False
    gx, gy = (LEGEND_TITLE_GAP_MM / float(v) for v in man["size_mm"])
    return (
        x < title[0] + title[2] + gx
        and title[0] < x + w + gx
        and y < title[1] + title[3] + gy
        and title[1] < y + h + gy
    )


def _neighbour_hits(manifest: dict, issues: list[dict]) -> dict[tuple, float]:
    """主轴的标题或刻度压入相邻主轴的绘图区。排除图级文字、插图和相叠的坐标系。

    图内求解失败会退回外层。仅比较文字之间的重叠，会把这种退回后压进曲线的轴标题
    判成已经放下。沿用干涉检测的阈值和配对，不把数据注释算成轴标题。
    """
    hits = [it for it in issues if it.get("id") == interference.CHECK_TEXT_OVER_AXES]
    if not hits:
        return {}
    axes = {
        e["gid"]: e["bbox"]
        for e in _main_axes(manifest)
        if e.get("role") == "axes" and e.get("resizable") is True and not e.get("inset_of")
    }
    decorations = {
        e["gid"]
        for e in manifest.get("elements") or []
        if e.get("role") in ("axis_label", "title", "ticklabel")
    }
    out = {}
    for it in hits:
        text, other = it["gids"]
        owner = interference.owner_axes(text)
        if text not in decorations or owner not in axes or other not in axes or other == owner:
            continue
        x, y, w, h = axes[owner]
        u, v, sw, sh = axes[other]
        if x + w <= u or u + sw <= x or y + h <= v or v + sh <= y:
            out[interference.issue_key(it)] = float(interference.measure(it) or 0.0)
    return out


def _clashes(manifest: dict | None) -> dict[tuple, float]:
    """文字相压、轴标题或刻度进入邻图、确定的图例遮挡。与原图配对比较。"""
    issues = interference.detect(manifest or {})
    # 旧组件照原判据：跨轴压字不算进重叠
    legacy = (manifest or {}).get(quicklayoutfig.LEGACY)
    return ({} if legacy else _neighbour_hits(manifest or {}, issues)) | {
        interference.issue_key(it): float(interference.measure(it) or 0.0)
        for it in issues
        if it.get("id") == interference.CHECK_TEXT_OVERLAP
        or (
            it.get("id") == interference.CHECK_LEGEND_OVER_DATA
            and (it.get("detail") or {}).get("certain")
        )
    }


#: 原图就有的重叠，面积多出这么多（mm²）、且到原来的 1.5 倍以上才算加重（低于它是渲染取整的抖动）
CLASH_WORSE_MM2 = 0.3


def _fresh(now: dict[tuple, float], had: dict[tuple, float]) -> set[tuple]:
    """比原图多出来的、或明显加重了的重叠。"""
    return {
        k
        for k, v in now.items()
        if k not in had
        or (
            k[0] in (interference.CHECK_TEXT_OVERLAP, interference.CHECK_TEXT_OVER_AXES)
            and v > max(had[k] * 1.5, had[k] + CLASH_WORSE_MM2)
        )
    }  # fmt: skip


def _new_overlaps(p: Panel, had: dict[tuple, float], graze: float = textink.GRAZE_MM) -> set[tuple]:
    """这张图排完多出来的重叠。原图没有的文字重叠再按字形核一次，布局框擦边、字没碰到的不算；认不准的照布局框算。"""
    fresh = _fresh(_clashes(p.manifest), had)
    pairs = [k[1] for k in fresh if k[0] == interference.CHECK_TEXT_OVERLAP and k not in had]
    clear = textink.clear_pairs(p.manifest or {}, p.svg_path, pairs, graze) if pairs else set()
    return {k for k in fresh if k in had or k[1] not in clear}


def _fit_projection(p: Panel, had: dict[tuple, float], band: float) -> None:
    """单个三维轴缩放后，轴标题可能出框，自动刻度也可能挤在一起。

    只有合格线以外的图才重试。保持投影视角和绘图区比例，把图移到实测留白的中间。
    轴大小会影响自动刻度数量，最多再试两档，绝不改刻度值或坐标范围。
    """
    m = p.manifest or {}
    axes = [e for e in m.get("elements") or [] if e.get("role") in quicklayoutfig.AXES_ROLES]
    if len(axes) != 1 or axes[0].get("role") != "axes3d" or axes[0].get("resizable") is not True:
        return
    axis = axes[0]
    bbox = axis.get("bbox") or []
    if len(bbox) != 4 or not _finite(*bbox) or min(bbox[2:]) <= 0:
        return
    w, h = p.size_mm

    def margins():
        x0, y0, x1, y1 = _ink(p.manifest or {})
        return (x0 * w, y0 * h - band, (1 - x1) * w, (1 - y1) * h)

    def clear():
        return min(margins()) >= EDGE_MIN_MM and not _new_overlaps(p, had)

    if clear():
        return
    key = (w, h, band, *bbox, *margins())
    if key in p.projection_failed:
        return
    x, y, pw, ph = bbox[0] * w, bbox[1] * h, bbox[2] * w, bbox[3] * h
    left, top, right, bottom = margins()
    # 脚本给 Z 轴标题、刻度等留的物理距离，缩放时不会跟绘图区同比例变化。
    x0 = FRAME_PAD_MM + max(0, x - left)
    x1 = w - FRAME_PAD_MM - max(0, w - x - pw - right)
    y0 = FRAME_PAD_MM + band + max(0, y - top - band)
    y1 = h - FRAME_PAD_MM - max(0, h - y - ph - bottom)
    limit = min((x1 - x0) / pw, (y1 - y0) / ph)
    if limit <= 0:
        return
    original = p.patches
    seen = set()
    for scale in (limit, min(1, limit) * 0.82, min(1, limit) * 0.65):
        if min(pw, ph) * scale < 10:
            continue
        dx, dy = pw * scale, ph * scale
        nx, ny = (x0 + x1 - dx) / 2, (y0 + y1 - dy) / 2
        pos = quicklayoutfig.position_value([nx, ny, nx + dx, ny + dy], p.size_mm)
        if tuple(pos) in seen:
            continue
        seen.add(tuple(pos))
        p.patches = _upsert(original, axis["gid"], "position", pos)
        _render(p, p.patches)
        if clear():
            return
    p.projection_failed.add(key)
    if seen:
        p.patches = original
        _render(p, original)


def _tick_corner(conflict):
    kind, pair = conflict
    if kind == interference.CHECK_TEXT_OVERLAP and len(pair) == 2:
        x, y = sorted(pair)
        match = re.fullmatch(r"(axes_\d+)\.xticklabels_\d+", x)
        if match and y.startswith(match[1] + ".yticklabels_"):
            return match[1]
    return None


def _queue_tick_corners(p: Panel, conflicts: set[tuple]) -> bool:
    """同一主轴角上 X、Y 数字挤在一起，按实测框给横轴多留一点间距。

    只处理数字已经在轴外且最多相压 2 mm 的情形。密排刻度或脚本自己放进图里的留给验收。
    改完会重新量整幅图的边距、间距和干涉，不改 Locator、Formatter 和文字。
    """
    if not conflicts:
        return False
    m = p.manifest or {}
    elements = {e["gid"]: e for e in m.get("elements") or []}
    pads: dict[str, float] = {}
    protected = {q.get("gid") for q in p.base if q.get("prop") == "tick_label_pad"}
    for conflict in conflicts:
        owner = _tick_corner(conflict)
        if not owner or owner + ".xticks" in protected:
            continue
        x, y = sorted(conflict[1])
        ax = elements.get(owner, {})
        gid = owner + ".xticks"
        pad = elements.get(gid, {}).get("tick_pad_pt")
        if not _finite(pad) or ax.get("role") != "axes" or ax.get("is_colorbar"):
            continue
        boxes = [elements.get(k, {}).get("bbox") or [] for k in (x, y, owner)]
        if any(len(b) != 4 for b in boxes):
            continue
        a, b, plot = boxes
        if a[1] >= plot[1] + plot[3]:
            overlap = b[1] + b[3] - a[1]
        elif a[1] + a[3] <= plot[1]:
            overlap = a[1] + a[3] - b[1]
        else:
            continue
        mm = overlap * p.size_mm[1]
        if 0 < mm <= 2.0:
            new = round(pad + (mm + 0.15) / PT_MM, 3)
            if new <= 12:
                pads[gid] = max(pads.get(gid, 0.0), new)
    if not pads:
        return False
    for gid in sorted(pads):
        p.patches = _upsert(p.patches, gid, "tick_label_pad", pads[gid])
    return True


def _clear_tick_corners(p: Panel, conflicts: set[tuple]) -> bool:
    if not _queue_tick_corners(p, conflicts):
        return False
    _render(p, p.patches)
    return True


def _default_corners(p: Panel, had: dict) -> set[tuple]:
    """只处理默认间距，已定位的刻度不动。"""
    if p.legacy or not any(_tick_corner(k) for k in had):
        return set()
    m = p.manifest or {}
    fixed = {q.get("gid") for q in p.patches if q.get("prop") == "tick_label_pad"}
    free = {
        e["gid"].split(".")[0]
        for e in m.get("elements") or ()
        if e.get("tick_pad_pt") == 3.5 and e["gid"].endswith(".xticks") and e["gid"] not in fixed
    }
    free &= {
        e["gid"]
        for e in _main_axes(m)
        if e["role"] == "axes" and not e.get("position_locked") and not e.get("inset_of")
    }
    return {k for k in had if _tick_corner(k) in free}


def _untangle_ticks(p: Panel, had: dict, *, spec: tuple[dict, dict] | None = None) -> dict:
    """按同一帧的实测值一起让开原稿拐角。单稿能和第一次规范修正共用试画。"""

    def paint():
        if spec is None:
            _render(p, p.patches)
        else:
            _spec_with_fonts(p, spec[0], spec[1], had)

    corners = _default_corners(p, had)
    clashes = _clashes(p.manifest) if corners else {}
    corners.intersection_update(clashes)
    before = p.patches
    if _queue_tick_corners(p, corners):
        paint()
        now = _clashes(p.manifest)
        if corners.difference(now) and not _fresh(now, clashes):
            return {k: v for k, v in had.items() if k not in corners or k in now}
        p.patches = before
        paint()
    elif spec is not None:
        paint()
    return had


def _clear_notes(p: Panel):
    """只试移数据锚定的普通标注。在同一张图上合并候选，重画一次验证全部改动。"""
    m = p.manifest or {}
    hits, offsets = layoutink.inspect(m, (*p.base, *p.patches), plan=not p.keep_content)
    if not offsets or not (view := layoutframe.data_view(m)):
        return hits
    patches = p.patches + [
        {"gid": gid, "prop": "offset_pt", "value": v} for gid, v in offsets.items()
    ]
    try:
        _render(p, patches)
    except QuickLayoutError:
        # 试移不支持的数据锚点时保留上一版。恢复本身失败仍交给调用方处理。
        _render(p, p.patches)
        return hits
    now = p.manifest or {}
    remaining, _ = layoutink.inspect(now)
    if (
        remaining < hits
        and all(text not in offsets for text, line in remaining)
        and layoutink.applied(m, now, offsets)
        and view == layoutframe.data_view(now)
        and not _fresh(_clashes(now), _clashes(m))
    ):
        p.patches = patches
        return remaining
    _render(p, p.patches)
    return hits


#: 柱顶数字与下面的误差棒 / 柱顶至少留这么多（mm，按文字外框量；数字的字形离外框底边还有约 0.5 mm）
BAR_LABEL_GAP_MM = 0.3


def _lift_bar_labels(p: Panel, had: dict[tuple, float]) -> bool:
    """按数据坐标写在柱顶的数字：子图变矮后那点间距缩没了、贴到误差棒上，竖直抬到刚好让开。返回有没有动。

    写的是相对原锚点的平移（`offset_pt`），数字仍跟着柱子走。本来就清楚的不动；抬完撞上别的文字、或出了子图上沿，整批放回。"""
    man = p.manifest or {}
    els = man.get("elements") or []
    w, h = man["size_mm"]
    top: dict[
        str, list[tuple[float, float, float]]
    ] = {}  # 子图 → 竖直障碍物（左、右、上沿；mm，y 向下）
    bars: dict[str, list[tuple[float, float, float]]] = {}
    for e in els:
        kind = re.fullmatch(r"(axes_\d+)\.(barseries|errorbar)_\d+", str(e.get("gid")))
        if not kind:
            continue
        for path in (e.get("geometry") or {}).get("paths") or []:
            pts = path.get("points") or []
            if not pts:
                continue
            xs, ys = [q[0] * w for q in pts], [q[1] * h for q in pts]
            box = (min(xs), max(xs), min(ys))
            top.setdefault(kind[1], []).append(box)
            if kind[2] == "barseries":
                bars.setdefault(kind[1], []).append(box)
    patches = list(p.patches)
    dragged = {x.get("gid") for x in patches if x.get("prop") == "pos_frac"}
    for e in els:
        gid, b, off = str(e.get("gid")), e.get("bbox") or [], e.get("offset_pt")
        ax = gid.split(".")[0]
        if off is None or len(b) != 4 or ax not in bars or gid in dragged:
            continue  # 用户自己拖过的位置不动
        x0, y0, x1, y1 = b[0] * w, b[1] * h, (b[0] + b[2]) * w, (b[1] + b[3]) * h
        mid = (x0 + x1) / 2
        bar = next((q for q in bars[ax] if q[0] <= mid <= q[1]), None)
        if bar is None or (y0 + y1) / 2 >= bar[2]:
            continue  # 不在某根柱子的正上方（写在柱子里的、别处的说明）
        # 只看贴着这个数字的障碍：整个在它上方的（别的系列的误差棒）与它无关
        under = min(q[2] for q in top[ax] if q[0] < x1 and x0 < q[1] and q[2] > y0)
        need = BAR_LABEL_GAP_MM - (under - y1)
        if need > 0.05:
            dy = round(float(off[1]) + need * 72 / 25.4, 2)
            patches = _upsert(patches, gid, "offset_pt", [round(float(off[0]), 2), dy])
    if patches == p.patches:
        return False
    before, frames = p.patches, {str(e.get("gid")): e.get("bbox") for e in els if e.get("role") == "axes"}  # fmt: skip
    lifted = {x["gid"] for x in patches if x["prop"] == "offset_pt" and x not in before}
    was = _clashes(man)
    p.patches = patches
    _render(p, patches)
    out = [
        e["gid"]
        for e in (p.manifest or {}).get("elements") or []
        if e.get("gid") in lifted
        and (f := frames.get(str(e["gid"]).split(".")[0]))
        and e["bbox"][1] < f[1] - 1e-4
    ]
    if out or _fresh(_clashes(p.manifest), {**had, **was}):
        p.patches = before
        _render(p, before)
        return False
    return True


#: 自带序号压住刻度时整组挪开的试法（mm，x 向右、y 向下）：先小后大，先往上再往左；再远就不像原来的写法了
LETTER_STEPS_MM = ((0, -0.6), (-0.6, 0), (0, -1.2), (-1.2, 0), (0, -1.8), (-1.8, 0), (-1.2, -1.2))


def _clear_letters(p: Panel, had: dict[tuple, float]) -> None:
    """子图缩小后，写在左上角外侧的序号会真的压到刻度数字（字没跟着缩）：整组挪开一点点，不为它减列。

    各子图的序号挪同样多，彼此仍对齐。先找一处完全不碰的，没有再要「最多擦到一丝」的；出了图幅的不算。都不行放回原处。"""
    fresh = _new_overlaps(p, had)
    if not fresh:
        return
    try:
        a = quicklayoutfig.analyze(p.manifest or {})
    except ValueError:
        return
    letters = {lab.gid for lab in a.labels}
    if a.label_mode != "move" or not all(letters & set(k[1]) for k in fresh):
        return
    before, grazing = p.patches, None
    for dx, dy in LETTER_STEPS_MM:
        patches = before
        for lab in a.labels:
            x0, y0, x1, y1 = lab.rect
            to = [x0 + dx, y0 + dy, x1 + dx, y1 + dy]
            frac = quicklayoutfig.anchor_for(lab.rect, lab.anchor, a.size, to, a.size)
            patches = _upsert(patches, lab.gid, "pos_frac", frac)
        p.patches = patches
        _render(p, patches)
        if _new_overlaps(p, had) or not _letters_inside(p.manifest):
            continue
        if not _new_overlaps(p, had, 0.0):
            return
        grazing = grazing or patches
    p.patches = grazing or before
    _render(p, p.patches)


def _legend_inside_figure(manifest: dict | None, gid: str, *, above_ok: bool = False) -> bool:
    """图例外框完整落在图幅里：放到轴外上方时不许飞出图幅（出了图幅就不「压住」任何东西，那是假的通过）。

    `above_ok`：允许高出图幅上沿（其余三边照样不许），见 `_fix_legends(grow=True)`。"""
    bbox = (_legend_el(manifest, gid) or {}).get("bbox")
    if not (isinstance(bbox, list) and len(bbox) == 4 and _finite(*bbox)):
        return True
    x, y, w, h = bbox
    return x >= -0.001 and (above_ok or y >= -0.001) and x + w <= 1.001 and y + h <= 1.001


def _fix_legends(
    p: Panel,
    force: dict[str, list[dict]] | None = None,
    *,
    grow: bool = False,
    compact_spacing: bool = False,
) -> bool:
    """这张图里压住数据 / 刻度 / 轴标题的图例，逐个换位置：轴内空白处优先，不行放到轴外上方。返回有没有挪动过。

    每个候选都真渲染、真量（同一个 `legend_issues`，并要求外框在图幅里），第一个这个图例不再压东西的就用。挪不开的原样留着，
    由 `check` 报 `legend_overlap`、最终整份作废并点名这张图。拖动留下的绝对位置（`loc_frac`）盖过 `loc`，换位置时一并去掉
    （前端选预设时同样）。结束时热态一定与 `p.patches` 一致：试过没成的候选渲回当前列表。

    `force`：`{图例 gid: 原来的位置覆盖}`——规范修正前被临时停到轴外上方的图例（`_park_legends`）：就算没压东西也要重新找位置，
    先试放回原位，再按上面的顺序。同一张图、同样的几何（图幅与非图例覆盖）下试过没成的图例不再重试（`Panel.legend_failed`）。

    `compact_spacing`：仅在开启规范修正时允许收紧过宽的横排图例的默认间距。

    `grow`：后面还有一轮会按真实占位重新留白（多图排版的循环）时传真：图例放到轴外上方可以暂时高出图幅上沿。脚本没开自动留白
    （matplotlib 默认）的图上方本来就没有余地，要求当场放得下就永远挪不出去。下一轮求解器按它的占位把图加高；
    到头来仍在图幅外的由 `check` 的 `edge` 拦下，不会当成合格。"""
    force = force or {}
    moved = grow and _retune_over_title(p)
    hugging = set()
    if grow:
        hugging = {
            e["gid"]
            for e in (p.manifest or {}).get("elements") or []
            if e.get("role") == "legend"
            and any(x.get("gid") == e["gid"] and x.get("prop") == "loc_anchor" for x in p.patches)
            and (
                _legend_hugs_title(p.manifest, e["gid"])
                or (e["gid"] in p.legend_cols and _legend_too_wide(p.manifest, e["gid"]))
            )
        }
    protected = {x.get("gid") for x in p.base if x.get("prop") in POS_PROPS}
    finer = not (p.legacy or p.keep_content)
    issues = legend_issues(p.manifest, avoid_notes=finer)
    for gid in sorted({b["legend"] for b in issues} | set(force) | hugging):
        before = p.manifest or {}
        custom = None

        def clear(gid: str = gid) -> bool:
            return not any(
                b["legend"] == gid
                for b in legend_issues(p.manifest, avoid_notes=finer and gid not in protected)
            ) and (
                _legend_inside_figure(p.manifest, gid, above_ok=grow)
                and not (grow and _legend_hugs_title(p.manifest, gid))
            )

        too_wide = gid in p.legend_cols and _legend_too_wide(p.manifest, gid)
        if gid not in force and clear() and not too_wide:
            continue  # 前一个图例挪开时顺带解决了
        key = (
            gid,
            repr(
                sorted(
                    (x.get("gid"), x.get("prop"), repr(x.get("value")))
                    for x in p.patches
                    if x.get("prop") not in POS_PROPS
                )
            ),
        )
        if key in p.legend_failed and gid not in force:
            continue
        cands = _legend_candidates(p.manifest or {}, gid)
        if grow:
            cands = _with_rows(p, gid, cands)
        if gid in force:
            cands = [force[gid], *cands]
        elif (
            finer
            and gid not in p.legend_cols
            and gid not in protected
            and (estimate := layoutink.legend_space(p.manifest or {}, gid, LEGEND_INSIDE))
        ):

            def priority(cand):
                if any(x["prop"] == "loc_anchor" and x["value"] for x in cand):
                    return 2
                loc = next(x["value"] for x in cand if x["prop"] == "loc")
                if grow and loc in estimate.blocked:
                    return 3
                return 0 if loc in estimate.ready else 1

            cands.sort(key=priority)
            if (free := estimate.anchor) is not None:
                custom = [
                    {"gid": gid, "prop": "loc", "value": "lower left"},
                    {"gid": gid, "prop": "loc_anchor", "value": free},
                ]
                cands.insert(0, custom)
        placed = False
        for cand in cands:
            compact = False
            trial = _with_pos(_without_cols(p, gid), gid, cand)
            try:
                _render(p, trial)
            except QuickLayoutError:
                continue
            wide = any(x["prop"] == "ncol" for x in cand) and _legend_too_wide(p.manifest, gid)
            if (
                wide
                and compact_spacing
                and (tight := _compact_legend(p, gid, cand))
                and not _legend_hugs_title(p.manifest, gid)
            ):
                trial = _with_pos(_without_cols(p, gid), gid, tight)
                try:
                    _render(p, trial)
                except QuickLayoutError:
                    continue
                got = _legend_el(p.manifest, gid) or {}
                actual = {x["prop"]: x.get("value") for x in got.get("editable") or []}
                if not (
                    all(actual.get(k) == v for k, v in _ROW_GAPS.items())
                    and (view := layoutframe.data_view(before))
                    and view == layoutframe.data_view(p.manifest or {})
                    and not _fresh(_clashes(p.manifest), _clashes(before))
                ):
                    continue
                compact = True
                wide = _legend_too_wide(p.manifest, gid)
            if cand is custom and not (
                layoutink.anchored(before, p.manifest, gid, cand[1]["value"])
                and (view := layoutframe.data_view(before))
                and view == layoutframe.data_view(p.manifest or {})
                and not _fresh(_clashes(p.manifest), _clashes(before))
            ):
                continue
            if clear() and not wide:
                moved = moved or trial != p.patches
                p.patches = trial
                (p.compact_legends.add if compact else p.compact_legends.discard)(gid)
                if any(x["prop"] == "ncol" for x in cand):
                    p.legend_cols.add(gid)
                else:
                    p.legend_cols.discard(gid)
                at = next((x["value"] for x in cand if x["prop"] == "loc_anchor"), None)
                # 放回的原位（`force`）是用户自己的锚点，不归这里对准；新找的位置不管从哪条路来都要记
                over = bool(at) and cand is not force.get(gid) and at[1] > LEGEND_OUTSIDE_ANCHOR[1]
                (p.legend_over.add if over else p.legend_over.discard)(gid)
                placed = True
                break
        if not placed:
            if cands:
                _render(p, p.patches)  # 试过候选才有热态要恢复
            if gid not in force:
                p.legend_failed.add(key)
    return moved


def _park_legends(p: Panel) -> dict[str, list[dict]]:
    """把能放到轴外的图例先停到轴外上方（那里不压数据）：规范修正会因为「字号提上去图例压住数据」整张拒绝，先让出地方。

    返回 `{图例 gid: 原来的位置覆盖}`，修正之后交给 `_fix_legends(force=…)` 重新找位置（先试放回原位）。"""
    parked: dict[str, list[dict]] = {}
    for el in (p.manifest or {}).get("elements") or []:
        gid = el.get("gid") or ""
        if el.get("role") != "legend" or not gid.startswith("axes_"):
            continue
        if "loc_anchor" not in {f.get("prop") for f in el.get("editable") or []}:
            continue
        parked[gid] = [x for x in p.patches if x.get("gid") == gid and x.get("prop") in POS_PROPS]
        outside = [
            {"gid": gid, "prop": "loc", "value": "lower left"},
            {"gid": gid, "prop": "loc_anchor", "value": list(LEGEND_OUTSIDE_ANCHOR)},
        ]
        p.patches = _with_pos(p.patches, gid, outside)
    return parked


# ---------------------------------------------------------------------------
# 验收指标（开源侧判，不信求解器自己的结论）
# ---------------------------------------------------------------------------
def _page_rect(p: Panel, rect: list[float]) -> list[float]:
    """图幅比例坐标（x0,y0,x1,y1，y 向下）→ 页面 mm。图框与图幅等大（缩放 = 1）。"""
    bx, by, bw, bh = p.box
    return [bx + rect[0] * bw, by + rect[1] * bh, bx + rect[2] * bw, by + rect[3] * bh]


def _groups(panels: list[Panel], idx: int) -> list[list[Panel]]:
    out: list[list[Panel]] = []
    for p in sorted(panels, key=lambda q: q.box[idx]):
        if out and abs(out[-1][0].box[idx] - p.box[idx]) < 0.05:
            out[-1].append(p)
        else:
            out.append([p])
    return out


def _groups_by_bottom(panels: list[Panel]) -> list[list[Panel]]:
    """按图框下沿（y + h）分组，容差与 `_groups` 相同。"""
    out: list[list[Panel]] = []
    for p in sorted(panels, key=lambda q: q.box[1] + q.box[3]):
        if out and abs(out[-1][0].box[1] + out[-1][0].box[3] - p.box[1] - p.box[3]) < 0.05:
            out[-1].append(p)
        else:
            out.append([p])
    return out


def check(
    panels: list[Panel],
    page_w: float,
    gap: float,
    padding: float,
    labels: list[dict],
    label_pt: float,
    page_h: float | None = None,
) -> list[dict]:
    """量 ADR 0199 §六 的指标，返回没过的条目（空 = 全过）。间距与页边都按**文字外沿**（ink）量。"""
    bad: list[dict] = []
    inks: list[tuple[Panel, list[float]]] = []
    for p in panels:
        if abs(p.box[2] - p.size_mm[0]) > 0.05 or abs(p.box[3] - p.size_mm[1]) > 0.05:
            bad.append({"metric": "scale", "ref": p.key})
        ink = _ink(p.manifest or {})
        w, h = p.size_mm
        edge = min(ink[0] * w, ink[1] * h, (1 - ink[2]) * w, (1 - ink[3]) * h)
        if edge < EDGE_MIN_MM - EDGE_TOL_MM:
            bad.append({"metric": "edge", "ref": p.key, "mm": round(edge, 3)})
        inks.append((p, _page_rect(p, ink)))
    aligned = [p for p in panels if not p.equal_aspect and _main_axes(p.manifest or {})]
    for col in _groups(aligned, 0):
        lefts = [_page_rect(p, _box_rect(p))[0] for p in col]
        if max(lefts) - min(lefts) > ALIGN_TOL_MM:
            bad.append({"metric": "align_left", "delta_mm": round(max(lefts) - min(lefts), 4)})
    # 上沿按「图框上沿同高」分组、下沿按「图框下沿同高」分组（ADR 0235 2026-12-09 修订）：跨两行的主图上沿与第一行对齐、
    # 下沿与最后一行对齐；普通网格同一行的图框等高，两种分组与原来按上沿分的组完全相同
    for row in _groups(aligned, 1):
        tops = [_page_rect(p, _box_rect(p))[1] for p in row]
        if max(tops) - min(tops) > ALIGN_TOL_MM:
            bad.append({"metric": "align_top", "delta_mm": round(max(tops) - min(tops), 4)})
    for row in _groups_by_bottom(aligned):
        bottoms = [_page_rect(p, _box_rect(p))[3] for p in row]
        if max(bottoms) - min(bottoms) > ALIGN_TOL_MM:
            bad.append(
                {"metric": "align_bottom", "delta_mm": round(max(bottoms) - min(bottoms), 4)}
            )
    ink_of = {id(p): r for p, r in inks}
    # 相邻两张图文字外沿之间至少空出「图间距」（同一行看左右，同一列看上下）
    for row in _groups(panels, 1):
        row = sorted(row, key=lambda q: q.box[0])
        for a, b in zip(row, row[1:]):
            d = ink_of[id(b)][0] - ink_of[id(a)][2]
            if d < gap - GAP_TOL_MM:
                bad.append({"metric": "gap", "delta_mm": round(d - gap, 4)})
    # 上下相邻：每张图与「正上方最近的那张」比。按横向区间相交认，不按左沿相等分列——每行各自撑满栏宽时，
    # 下一行的图与上一行的图左沿不同、却照样上下相邻
    for b in panels:
        above = [
            a
            for a in panels
            if a is not b
            and ink_of[id(a)][1] < ink_of[id(b)][1]
            and ink_of[id(a)][0] < ink_of[id(b)][2] - 0.05
            and ink_of[id(b)][0] < ink_of[id(a)][2] - 0.05
        ]
        if above:
            a = max(above, key=lambda q: ink_of[id(q)][3])
            d = ink_of[id(b)][1] - ink_of[id(a)][3]
            if d < gap - GAP_TOL_MM:
                bad.append({"metric": "gap", "delta_mm": round(d - gap, 4)})
    # 页面四周：任何文字外沿（含标签）离页边都不少于 padding
    lw, lh = layoutframe.label_size(label_pt)
    rects = [r for _p, r in inks] + [
        [lab["x"], lab["y"], lab["x"] + lw, lab["y"] + lh] for lab in labels
    ]
    over = [padding - min(r[0] for r in rects), padding - min(r[1] for r in rects)]
    over.append(max(r[2] for _p, r in inks) - (page_w - padding))
    if page_h is not None:
        over.append(max(r[3] for _p, r in inks) - (page_h - padding))
    bad += [{"metric": "page_edge", "delta_mm": round(-d, 4)} for d in over if d > EDGE_TOL_MM]
    for i, (pa, a) in enumerate(inks):
        for pb, b in inks[i + 1 :]:
            if a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]:
                bad.append({"metric": "overlap", "refs": [pa.key, pb.key]})
    for lab in labels:
        r = [lab["x"], lab["y"], lab["x"] + lw, lab["y"] + lh]
        for pk, a in inks:
            if r[0] < a[2] and a[0] < r[2] and r[1] < a[3] and a[1] < r[3]:
                bad.append({"metric": "label_overlap", "refs": [lab["ref"], pk.key]})
    # 图内重叠（硬条件）：图例不许压住数据墨迹、刻度、轴标题；先由 `_fix_legends` 挪，这里量挪完还剩什么
    for p in panels:
        for it in legend_issues(p.manifest):
            bad.append({"metric": "legend_overlap", "ref": p.key, "kind": it["kind"]})
    return bad


def _badness(bad: list[dict]) -> float:
    """这一轮离验收还差多少（mm 之和；重叠与比例不对按大数算）：只用来比哪一轮更好、判断有没有停滞。"""
    total = 0.0
    for b in bad:
        if b["metric"] == "edge":
            total += max(0.0, EDGE_MIN_MM - b["mm"])
        elif "delta_mm" in b:
            total += abs(b["delta_mm"])
        else:
            total += 100.0 if b["metric"] in ("overlap", "scale", "legend_overlap") else 5.0
    return total


def _negligible(bad: list[dict]) -> bool:
    """剩下的只是肉眼看不出的留白 / 间距欠缺：没有文字出图框、没有重叠、轴线都对齐。"""
    return all(
        (b["metric"] == "edge" and b["mm"] >= 0)
        or (b["metric"] in ("gap", "page_edge") and abs(b["delta_mm"]) <= RESIDUAL_MM)
        for b in bad
    )


#: 单图里的文字挤在一起（子图缩小、字没跟着缩）。只用来决定要不要少排一列，不让整次失败
CROWDED = "crowded"
#: 为它少排一列时，页高最多变成保留原列数那版的几倍（另有期刊页高上限）
CROWDED_GROWTH = 2.5


def _passes(bad: list[dict]) -> bool:
    return not bad or _negligible(bad)


def _acceptable(bad: list[dict]) -> bool:
    """除了单图里文字拥挤，其余都合格。"""
    return _passes([b for b in bad if b["metric"] != CROWDED])


def _better(a: tuple, b: tuple) -> bool:
    """一轮的排名 `(没过, 合格但还在漂, 差多少, 盒子变动)` 是否好过当前最好的：前两项按序比，之后先比差多少（1e-3 内算平），平了再比变动。"""
    if a[:2] != b[:2]:
        return a[:2] < b[:2]
    if a[2] < b[2] - 1e-3:
        return True
    return abs(a[2] - b[2]) <= 1e-3 and a[3] < b[3] - 1e-3


def _original(e: dict, prop: str, length: int) -> list[float] | None:
    for f in e.get("editable") or []:
        if f.get("prop") != prop:
            continue
        v = f.get("value_original")
        if isinstance(v, list) and len(v) == length and _finite(*v) and min(v[-2:]) > 0:
            return v
    return None


def _script_boxes(p: Panel, target: float) -> dict[str, list[float]]:
    """反复点击时只把脚本原样用作形变的参考，行列与相对位置仍按眼前的图认。

    已有图幅覆盖时，当前图可能刚被上一次排版拉高了一倍。旧清单缺原值就按首次渲染量。
    position 是图幅分数，原宽高也要来自同一份原样。保留 Y 向上的毫米框，认列组时才翻转。
    """
    if not any(x.get("gid") == "figure" and x.get("prop") == "size_mm" for x in p.base):
        return {}
    m = p.manifest or {}
    size = _original(_figure(m), "size_mm", 2)
    if not size:
        return {}
    k = _downscale_factor(m, size[0], target, original=True)
    w, h = size[0] * k, size[1] * k
    boxes = {"figure": [0.0, 0.0, w, h]}
    for ax in _main_axes(m):
        pos = _original(ax, "position", 4)
        if pos:
            boxes[ax["gid"]] = [pos[0] * w, pos[1] * h, pos[2] * w, pos[3] * h]
    return boxes


def _space_needs(original: dict, *, fit=False) -> dict:
    """同一轮只在初始图上量一次。控件改了字号或刻度数量，不能影响主次。"""
    levels = {}
    for key, manifest in original.items():
        m = manifest or {}
        level = layoutdemand.measure(m, _main_axes(m)).panel
        if level is None:
            return {}
        levels[key] = level
    # 两幅都需要辨读多格图像时，绝对档位也有意义。只允许自动适应画布
    # 比较上下排与并排，不能因此给同档图分出主次。
    if (
        fit
        and len(levels) == 2
        and min(levels.values()) >= 4
        and all(layoutframe.grid_view(m) is not None for m in original.values())
    ):
        return levels
    if not levels or max(levels.values()) - min(levels.values()) < 2:
        return {}
    return levels


def _value(e: dict, prop: str):
    return next((f.get("value") for f in e.get("editable") or [] if f.get("prop") == prop), None)


def _source_boxes(p: Panel, target: float) -> dict[str, list[float]]:
    """脚本原样的图幅与轴位置（mm），首次点击与再点一次取到同一份。

    首次点击时图已按栏宽等比缩过，constrained / tight 布局会在新尺寸上重排，量当前图
    得到的不是再点一次时从 `value_original` 读到的那一份。改用缩放前的首次清单。
    """
    if boxes := _script_boxes(p, target):
        return boxes
    m = p.pristine or {}
    fig = next((e for e in m.get("elements") or [] if e.get("role") == "figure"), {})
    size = _value(fig, "size_mm")
    if not isinstance(size, list) or len(size) != 2 or not _finite(*size) or min(size) <= 0:
        return {}
    k = _downscale_factor(m, size[0], target, original=True)
    w, h = size[0] * k, size[1] * k
    boxes = {"figure": [0.0, 0.0, w, h]}
    for ax in _main_axes(m):
        pos = _original(ax, "position", 4) or _value(ax, "position")
        if isinstance(pos, list) and len(pos) == 4 and _finite(*pos) and min(pos[2:]) > 0:
            boxes[ax["gid"]] = [pos[0] * w, pos[1] * h, pos[2] * w, pos[3] * h]
    return boxes


def _source_plot(p: Panel, target: float) -> list[float]:
    """脚本原样的绘图区宽高。整张等比缩放的图按图幅计。"""
    boxes = _source_boxes(p, target)
    if boxes:
        keys = ["figure"] if p.equal_aspect else [e["gid"] for e in _main_axes(p.manifest or {})]
        if keys and all(k in boxes for k in keys):
            left, bottom, right, top = _union([boxes[k] for k in keys])
            return [round(right - left, 4), round(top - bottom, 4)]
    x0, y0, x1, y1 = [0, 0, 1, 1] if p.equal_aspect else _box_rect(p)
    return [round((x1 - x0) * p.size_mm[0], 4), round((y1 - y0) * p.size_mm[1], 4)]


def _compound_reference(p: Panel, source: list[float], needs: dict) -> list[float]:
    """一张已经排满整行的等比组图，下一次应参考多高的原稿。"""
    # 和简单散图同排时，主图还会按信息量分得额外高度。把结果当原稿，
    # 复点就会反复加高。已收紧的高度仍保留，避免又按原稿比例撑高。
    if (
        needs.get(p.key, 0) >= 4
        and min(needs.values()) <= 2
        and _original(_figure(p.manifest or {}), "size_mm", 2)
        and (p.size_mm[1] + WIDTH_TOL_MM) * source[0] >= p.size_mm[0] * source[1]
    ):
        return source
    return list(p.size_mm)


def _source_axes(p: Panel, a: quicklayoutfig.Analysis, boxes: dict) -> dict[str, list[float]]:
    sizes = {}
    for m in a.mains:
        if m.gid in boxes:
            w, h = boxes[m.gid][2:]
        elif m.gid in p.initial_plots:
            w, h = p.initial_plots[m.gid]
        else:
            w, h = m.plot[2] - m.plot[0], m.plot[3] - m.plot[1]
        sizes[m.gid] = [round(w, 4), round(h, 4)]
    return sizes


def _legend_rows(
    bad: list[dict], grid: dict | None, refs: dict[str, Panel]
) -> tuple[list[float], set[int]] | None:
    """这一轮没过的只有「图例压着数据」时：各行图框的高度（mm）与压着的图在哪几行；别的问题、认不出行高都给 `None`。"""
    over = [b for b in bad if b["metric"] == "legend_overlap"]
    if not over or not grid or not _negligible([b for b in bad if b not in over]):
        return None
    try:
        cells = {ref: int(rc[0]) for ref, rc in grid["cells"].items()}
        spans = {ref: int(rc[0]) for ref, rc in (grid.get("spans") or {}).items()}
        heights = [0.0] * int(grid["rows"])
        for ref, row in cells.items():
            if spans.get(ref, 1) == 1:
                heights[row] = max(heights[row], float(refs[ref].box[3]))
        keys = {b["ref"] for b in over}
        short = {
            r
            for ref, row in cells.items()
            if refs[ref].key in keys
            for r in range(row, row + spans.get(ref, 1))
        }
    except (KeyError, TypeError, ValueError, IndexError, AttributeError):
        return None
    return (heights, short) if short and all(h > 0 for h in heights) else None


def _box_rect(p: Panel) -> list[float]:
    axes = _main_axes(p.manifest or {})
    return (
        _union([[a["bbox"][0], a["bbox"][1], a["bbox"][2], a["bbox"][3]] for a in axes])
        if axes
        else [0, 0, 1, 1]
    )


# ---------------------------------------------------------------------------
# 事务
# ---------------------------------------------------------------------------
def _rule_width(profile: dict, target: str) -> float | None:
    """规范写了的这一档栏宽；只写了栏位（`page_columns`）或只有一档时，单栏取最窄、双栏取最宽。一档都没写 = None。"""
    widths = profile.get("widths_mm") if isinstance(profile, dict) else None
    w = widths.get(target) if isinstance(widths, dict) else None
    if _finite(w) and w > 0:
        return float(w)
    cols = [
        float(c["width_mm"])
        for c in (profiles.derive_page_columns(profile) if isinstance(profile, dict) else [])
        if _finite(c.get("width_mm")) and c["width_mm"] > 0
    ]
    if not cols:
        return None
    return min(cols) if target == "single" else max(cols)


def target_width(profile: dict, target: str, page: dict) -> float:
    """目标页宽（mm）。规范没规定栏宽（「通用可读性」、没写栏宽的期刊）时用内置默认规范的那一档——
    与界面的页面预设同一个退路（`web/src/lib/pageColumns.ts`）；没写栏宽不是「排不了」。"""
    if target == "page":
        return float(page["w"])
    # 自动模式以双栏为上限。单稿按可见细节、原宽和可读性选择第一档，见 plan_figure。
    if target == "auto":
        target = "double"
    got = _rule_width(profile, target) or _rule_width(profiles.load(), target)
    if got is None:
        raise QuickLayoutError("invalid_plan", "no target width")
    return got


#: 「和现在几乎一样」的上限（mm）：每个元素的外框四边、图幅都不超过它，肉眼看不出
SAME_MM = 0.3
#: 只管摆放的覆盖：它们变了没有，看渲染出来的外框，不看数值
_PLACE_PROPS = frozenset({"size_mm", "position", "pos_frac", "labelpad", "tick_label_pad", "loc", "loc_anchor", "loc_frac"})  # fmt: skip


def _looks_same(p: Panel, before: dict | None) -> bool:
    """这张图排完与原来（`before` = 原图的 manifest）看不出差别：样式一条没改，元素一个不少，外框都在 `SAME_MM` 以内。"""

    def style(patches: list) -> dict:
        return {(x["gid"], x["prop"]): x.get("value") for x in patches if x["prop"] not in _PLACE_PROPS}  # fmt: skip

    def boxes(m: dict) -> dict[str, list[float]]:
        w, h = m["size_mm"]
        return {
            e["gid"]: [b[0] * w, b[1] * h, (b[0] + b[2]) * w, (b[1] + b[3]) * h]
            for e in m.get("elements") or []
            if len(b := e.get("bbox") or []) == 4
        }

    if not before or not p.manifest or style(p.patches) != style(p.base):
        return False
    a, b = boxes(before), boxes(p.manifest)
    return a.keys() == b.keys() and all(
        abs(u - v) <= SAME_MM for g in a for u, v in zip(a[g], b[g], strict=True)
    )


def _match_axis_fonts(
    panels: list[Panel], profile: dict, *, after_downscale=False
) -> dict[str, dict[str, float]]:
    protected = {
        p.key
        for p in panels
        if any(
            x.get("prop") in ("fontsize", "tick_fontsize", "title_fontsize")
            for x in (p.base if after_downscale else (*p.base, *p.patches))
        )
    }
    inputs = {p.key: (p.manifest or {}, _main_axes(p.manifest or {})) for p in panels}
    method = layoutfonts.match if any(p.legacy for p in panels) else layoutfonts.match_roles
    return method(inputs, profile, protected)


def _spec_with_fonts(p: Panel, profile: dict, targets: dict, had: dict) -> None:
    """和第一轮规范修正共用一次重画。热态没有落实、引入新冲突时恢复原来的修正。"""
    if not targets:
        _spec_fix(p, profile)
        return
    previous = p.patches
    for gid, size in targets.items():
        p.patches = _upsert(p.patches, gid, "fontsize", size)
    _spec_fix(p, profile)
    if p.specfix_ok and layoutfonts.applied(p.manifest or {}, targets):
        fresh = _fresh(_clashes(p.manifest), had)
        if not fresh:
            return
        # 换了字号，原先挡住两条线的图例可能还压住其中一条。先在同一份
        # 试排中挪开图例，不能丢掉字号、靠用户再点一次才补齐。
        if (
            legend_issues(p.manifest)
            and not any(q.get("prop") in POS_PROPS for q in p.base)
            and _fix_legends(p)
            and layoutfonts.applied(p.manifest or {}, targets)
            and not _fresh(_clashes(p.manifest), had)
        ):
            return
        # 图例放大后放不下，只退回图例那一项。整组丢掉的话，刻度和轴名要再点一次
        # 才到位，同一页也对不齐。
        legends = {
            gid
            for _, pair in fresh
            for gid in targets
            if gid.endswith(".legend") and any(str(k).startswith(gid) for k in pair)
        }
        kept = {
            gid: size for gid, size in targets.items() if gid.removesuffix(".title") not in legends
        }
        if legends and kept:
            p.patches = previous
            _spec_with_fonts(p, profile, kept, had)
            return
    p.patches = previous
    _spec_fix(p, profile)


def _margin_targets(manifest: dict, profile: dict) -> list[tuple[str, str]]:
    """第一轮只改图幅。简单图的轴文字暂时放不下，可等第二轮一起摆轴。"""
    axes = _main_axes(manifest)
    if len(axes) != 1 or axes[0].get("position_locked"):
        return []
    axis = axes[0]["gid"]
    labels = set()
    for el in manifest.get("elements") or ():
        role = el.get("role")
        if role in ("legend", "colorbar", "axes3d", "text", "title"):
            return []
        if role == "axes" and el["gid"] != axis:
            return []
        if role in ("axis_label", "ticklabel") and interference.owner_axes(el["gid"]) == axis:
            labels.add(el["gid"])
    targets = specfix.select(specfix.all_issues(manifest, profile, 1.0), None)
    if all(rule == "element-outside-figure" and gid in labels for rule, gid in targets):
        return targets
    return []


def _check_margin(p: Panel, profile: dict) -> bool:
    if not p.pending_margin:
        return False
    # 复用规范修正本来的判据，核查最后一次重画。旧组件没挪、仍出界或有新冲突
    # 都不算修成。这里不再落任何覆盖，整页对齐、碰撞与边距也已经逐轮检查过。
    contract, targets = p.pending_margin
    result = specfix.verdict(
        contract, p.manifest or {}, profile, scale=1.0, targets=targets, patches=p.patches
    )
    # 第一轮分行后，相邻图的刻度可能让求解器重新指定这一行的尺寸。
    # 图幅是唯一计划中的属性变化。最终覆盖、外框和渲染回读三者须一致。
    requested = [
        x.get("value") for x in p.patches if x.get("gid") == "figure" and x.get("prop") == "size_mm"
    ]
    measured = (p.manifest or {}).get("size_mm")
    sizes = [*requested, p.box[2:], measured]
    p.specfix_ok = (
        bool(result.get("ok"))
        and len(requested) == 1
        and all(isinstance(s, list) and len(s) == 2 and _finite(*s) and min(s) > 0 for s in sizes)
        and all(max(d) - min(d) <= BOX_STABLE_MM for d in zip(*sizes, strict=True))
    )
    p.pending_margin = None
    return p.specfix_ok


def _spec_fix(p: Panel, profile: dict, *, wait_for_axis=False) -> None:
    """改过图幅之后按规范修（scale = 1：图框与图幅等大），复用 specfix，不另写判据（ADR 0199 §二）。

    specfix 一次修整张图，任何一条冲突就整张不改。整张没修成时退一步按规则逐组修——与用户在问题面板里
    逐条点「修复」走的是同一个免费入口（`only`），每组各自是一次完整事务、各自判、各自回滚。"""
    # 只在这张图的同一次规范修正里复用热会话当前那一帧。试修未改动任何覆盖时，
    # 候选和基线可能相同。画过别的候选必须实画撤回，带警告的帧绝不复用。
    latest: tuple[list, dict] | None = None

    def current(patches: list) -> dict:
        nonlocal latest
        if latest is not None and latest[0] == patches:
            return latest[1]
        latest = None
        result = p.render(patches)
        if not result.get("warnings") and isinstance(result.get("manifest"), dict):
            latest = (deepcopy(patches), result)
        return result

    def run(only):
        return specfix.transaction(current, p.patches, 1.0, profile, only)

    p.pending_margin = None
    if (
        wait_for_axis
        and not p.equal_aspect
        and len(p.patches) == 1
        and p.patches[0].get("gid") == "figure"
        and p.patches[0].get("prop") == "size_mm"
    ):
        # 只量一次。若还有字号、线宽等待修项，常规事务也从同一个干净的热态开始。
        response = current(p.patches)
        _adopt_render(p, response)
        measured = response["manifest"]
        if targets := _margin_targets(measured, profile):
            contract = specfix.build_contract(
                measured, profile, scale=1.0, base_patches=p.patches, planned=p.patches
            )
            p.pending_margin = (contract, targets)
            p.specfix_ok = None
            return
    out = run(None)
    if out.get("ok") and isinstance(out.get("patches"), list):
        p.patches = list(out["patches"])
        p.specfix_ok = True
        _adopt_render(p, current(p.patches))
        return
    _adopt_render(p, current(p.patches))
    issues = specfix.all_issues(p.manifest or {}, profile, 1.0)
    # 只修「全部处理」本来会修的那些规则（`select(…, None)` 去掉了建议档），不多修
    targets = specfix.select(issues, None)
    rules = sorted({rule for rule, _gid in targets})
    all_ok = True

    def attempt(only: list[dict]) -> bool:
        got = run(only)
        if got.get("ok") and isinstance(got.get("patches"), list):
            p.patches = list(got["patches"])
            return True
        return got.get("exit") == specfix.EXIT_NOTHING_TO_DO

    for rule in rules:
        if attempt([{"rule": rule, "gid": ""}]):
            continue
        # 这条规则整组修不成：再逐个元素修（同样是问题面板的逐条修复），修得了的修，修不了的照实报
        for r, gid in targets:
            if r == rule and not attempt([{"rule": r, "gid": gid}]):
                all_ok = False
    p.specfix_ok = all_ok
    _adopt_render(p, current(p.patches))


def _clean_ratios(ratios: object) -> dict:
    """用户拖分隔线得到的列份额 / 行份额 / 行高（`rows_mm`，图框 mm）：正的有限数；不合规的那一维丢掉（= 等分 / 自然高度）。"""
    out: dict = {}
    if not isinstance(ratios, dict):
        return out
    for k in ("cols", "rows", "rows_mm"):
        v = ratios.get(k)
        if (
            isinstance(v, list)
            and 1 <= len(v) <= MAX_COLUMNS * 4
            and all(_finite(x) and x > 0 for x in v)
        ):
            out[k] = [float(x) for x in v]
    return out


def _grid_out(grid: dict | None, by_ref: dict[str, str]) -> dict | None:
    """求解器回的网格（行列数、每张图在哪格、比例），短号换回画布对象 id；形状不对就不回（前端不画分隔线）。"""
    if not grid:
        return None
    try:
        rows, cols = int(grid["rows"]), int(grid["cols"])
        cells = {by_ref[ref]: [int(rc[0]), int(rc[1])] for ref, rc in grid["cells"].items()}
        col_r = [float(x) for x in grid["col_ratios"]]
        row_r = [float(x) for x in grid["row_ratios"]]
    except (KeyError, TypeError, ValueError):
        return None
    if len(col_r) != cols or len(row_r) != rows:
        return None
    out = {"rows": rows, "cols": cols, "cells": cells, "col_ratios": col_r, "row_ratios": row_r}
    # 主图跨格（pro_api 2，ADR 0235）：`{图: [占几行, 占几列]}`；形状不对整份网格不回（前端不画分隔线、也不留网格记忆）
    if grid.get("spans"):
        try:
            spans = {by_ref[ref]: [int(rc[0]), int(rc[1])] for ref, rc in grid["spans"].items()}
        except (KeyError, TypeError, ValueError, IndexError):
            return None
        if any(a < 1 or b < 1 or a > rows or b > cols for a, b in spans.values()):
            return None
        out["spans"] = spans
    # 每行撑满栏宽的网格（ADR 0199 2026-12-14 修订）：每行几张；形状不对 / 与张数对不上就不带（界面按 `cols` 说）
    per_row = grid.get("per_row")
    if (
        isinstance(per_row, list)
        and len(per_row) == rows
        and all(isinstance(k, int) and not isinstance(k, bool) and k >= 1 for k in per_row)
        and sum(per_row) == len(cells)
    ):
        out["per_row"] = list(per_row)
    return out


def _intent_refs(intent: dict, by_key: dict[str, str]) -> dict | None:
    """意图里的面板 key（画布对象 id）→ 组件短号；有不在这次排版里的 key（固定的图、不存在的）= 不合规（None）。"""
    try:
        order = [by_key[k] for k in intent.get("order") or []]
        compare = [[by_key[k] for k in g] for g in intent.get("compare") or []]
        emph = intent.get("emphasis")
        emphasis = by_key[emph] if emph else None
    except (KeyError, TypeError):
        return None
    out = {
        "order": order,
        "compare": compare,
        "emphasis": emphasis,
        "rationale": str(intent.get("rationale") or "按助手的意图"),
    }
    # 主图的大小与方位（ADR 0235 2026-12-09 修订）：原样带下去，由 `layoutintent.check` 核形状
    for k in ("span", "placement"):
        if intent.get(k) is not None:
            out[k] = intent[k]
    return out


def _with_layout(info: dict, clean: dict, grid: dict | None, by_ref: dict[str, str]) -> dict:
    """意图的处置 + 按求解结果说的版面事实（`layout`）；要的方位在结果里没落实 = `dropped` 记 `placement`。

    `layout` 只在网格说得出时给；意图整份没排成（`applied: false`）时也给行列——界面说的是实际排成的样子。"""
    # 意图整份没排成（退回按位置排）：只说行列，不点主图——没有按主图排，说「主图占 1 行 1 列」反倒像排成了
    main = by_ref.get(clean["emphasis"]) if clean.get("emphasis") and info.get("applied") else None
    want = clean.get("placement")
    facts = layoutintent.describe(grid, main, want)
    out = dict(info)
    if facts is not None:
        out["layout"] = facts
    if want and info.get("applied") and info.get("tier") == 2:
        got = (facts or {}).get("main") or {}
        if got.get("side") != want:
            out["dropped"] = [*out.get("dropped", []), "placement"]
    return out


def _each(
    panels: list[Panel],
    fn: Callable[[Panel], object],
    bind: Callable[[], AbstractContextManager] | None = None,
) -> list:
    """按图并行跑 `fn`（每张图有自己的 worker，互不共享热态）；任何一张抛异常就原样抛出。

    `bind`：线程池里的线程没有 request context，也不继承 `_BOUND_CTX`，不绑定会落到默认项目
    （AGENTS.md：后台线程必须 `app.bound_project(ctx)`）。engine 不 import app，由调用方传进来。"""
    if len(panels) <= 1:
        return [fn(p) for p in panels]
    if bind is not None:
        inner = fn

        def fn(p: Panel) -> object:  # noqa: F811 — 同名包一层
            with bind():
                return inner(p)

    with ThreadPoolExecutor(
        max_workers=min(8, len(panels)), thread_name_prefix="quicklayout"
    ) as ex:
        return list(ex.map(fn, panels))


def _clear_of(boxes: list[list[float]], fixed: list[list[float]], gap: float) -> float:
    """整版要往下让多少 mm 才不盖住任何固定的盒子（0 = 本来就不碰）。"""
    down = 0.0
    while True:
        hit = [
            float(f[1]) + float(f[3]) + gap - (b[1] + down)
            for b in boxes
            for f in fixed
            if b[0] < f[0] + f[2] and f[0] < b[0] + b[2]
            and b[1] + down < f[1] + f[3] and f[1] < b[1] + down + b[3]
        ]  # fmt: skip
        if not hit:
            return down
        down += max(hit)


#: 求解器给的图框比文字外沿四周各大这么多（mm）；在框里整理时按它当留白，外层量的图间距才不变
FRAME_PAD_MM = 0.5
#: 图内整理与外层排位来回核对的次数上限（实测一两次就不动了）
TIDY_ROUNDS = 3


def _center_delta(panels: list[Panel], labels: list[dict], label_pt: float, height: float):
    """固定纸面不能裁短。按整理完成后的实际墨迹居中，图框也不得推出纸面。

    组图内部有形变上限，分到的图框很高时，末行下面可能仍空了几厘米。
    只给整组一个共同位移，不改变图内坐标、间距和分隔线比例。
    """
    marks = [_page_rect(p, _ink(p.manifest or {})) for p in panels]
    _, lh = layoutframe.label_size(label_pt)
    marks.extend([0, t["y"], 0, t["y"] + lh] for t in labels)
    above = min(mark[1] for mark in marks)
    below = height - max(mark[3] for mark in marks)
    dy = (below - above) / 2
    if dy > 0:
        dy = min(dy, max(0, height - max(p.box[1] + p.box[3] for p in panels)))
    else:
        dy = max(dy, -max(0, min(p.box[1] for p in panels)))
    return round(dy, 3) if abs(dy) > 0.25 else 0.0


def _frame_mm(p: Panel) -> list[float]:
    x0, y0, x1, y1 = _box_rect(p)
    w, h = p.box[2:]
    return [round(v, 4) for v in (x0 * w, y0 * h, (1 - x1) * w, (1 - y1) * h)]


def _alignment_geometry(p: Panel) -> list[float]:
    """整页收尾要比较的落位。外框不动时，换了刻度精度仍能让整列轴一起横移。

    普通轴再量绘图区左上角。右、下留白可由图内保持比例而来，不能要求内部填满。
    等比例图不参加外层轴对齐，仍只比较外框。
    """
    return [*p.box, *([0.0, 0.0] if p.equal_aspect else _frame_mm(p)[:2])]


def _movable_grid(manifest: dict) -> quicklayoutfig.Analysis | None:
    """只对能逐一挪动的二维主轴做局部修整。其余继续走完整的图内求解。"""
    return layoutframe.movable_grid(manifest)


def _frame_margins(p: Panel) -> list[float] | None:
    """局部试排不能把缺测时的占位墨迹当作一次真实量测。"""
    ink = _measured_ink(p.manifest or {})
    if ink is None:
        return None
    x, y, r, b = ink
    w, h = p.size_mm
    if x >= r or y >= b or min(w, h) <= 0 or not _finite(w, h, *p.box[2:]):
        return None
    if any(abs(a - v) > BOX_STABLE_MM for a, v in zip(p.box[2:], (w, h), strict=True)):
        return None
    margins = [x * w, y * h, (1 - r) * w, (1 - b) * h]
    return margins if _finite(*margins) else None


def _image_frame(p: Panel, frame: list[float], label_pt: float) -> list[float]:
    """等比图的框边不参与跨图轴对齐。按图上实测文字和外部序号留空。

    原框到轴线的距离含两部分，文字等装饰需要保留，墨迹以外的空白可用于
    放大各格。这里仅给图内试排一个边距下限，最后仍要通过整页验收。
    """
    margins = _frame_margins(p)
    if margins is None:
        return frame
    width, height = layoutframe.label_size(label_pt)
    # 左侧已经容下序号且顶部空间不足时，沿用原来的一侧，避免两边都留。
    if margins[0] >= width + FRAME_PAD_MM and margins[1] < height + FRAME_PAD_MM:
        reserve = (width + layoutframe.CLEARANCE_MM, 0, 0, 0)
    else:
        reserve = (0, height + layoutframe.CLEARANCE_MM, 0, 0)
    return [
        round(max(FRAME_PAD_MM, edge - margin + FRAME_PAD_MM + extra), 4)
        for edge, margin, extra in zip(frame, margins, reserve, strict=True)
    ]


def _verified_frame(
    p: Panel,
    had: dict,
    candidate: list,
    check: Callable[[list[float]], bool],
) -> bool | None:
    """只接受实测边距合格且没有新增碰撞的一帧。渲染失败返回 None，不能缓存。"""
    prior = _clashes(p.manifest)
    before = p.patches
    accepted = False
    try:
        _render(p, candidate)
        margins = _frame_margins(p)
        if margins is not None and check(margins):
            now = _clashes(p.manifest)
            if not _fresh(now, prior) and not _fresh(now, had):
                p.patches = candidate
                accepted = True
        return accepted
    except QuickLayoutError as exc:
        LOG.info("一键排版：%s 图内避让未通过，放回原位（%s）", p.key, exc)
        return None
    finally:
        if not accepted:
            # 回滚渲染不能吞掉。此时继续会把局部失败的一帧当作可用底稿。
            _render(p, before)


def _fit_frame(p: Panel, had: dict, label_pt: float, compact: bool = False) -> bool:
    """只试一次最少改动，放不下恢复原热态。返回 False 表示渲染失败、可以重试。"""
    label = layoutframe.label_size(label_pt)
    margins = _frame_margins(p)
    if margins is None or layoutframe.room(margins, label, FRAME_PAD_MM, BOX_STABLE_MM):
        return True
    motion = layoutframe.propose(p.manifest, margins, label, FRAME_PAD_MM)
    padding = None
    if not motion and compact:
        motion, padding = layoutframe.compact_motion(
            p.manifest, p.patches, margins, label, FRAME_PAD_MM, BOX_STABLE_MM
        )
    if not motion:
        return True
    signature = _inside_input(p, list(label))
    if signature is not None and signature == p.frame_miss:
        return True
    candidate = padding.apply(p.patches) if padding else p.patches
    for gid, box in motion.boxes.items():
        position = quicklayoutfig.position_value(box, motion.size)
        candidate = _upsert(candidate, gid, "position", position)

    def matches(after):
        return (
            layoutframe.room(after, label, FRAME_PAD_MM, BOX_STABLE_MM)
            and motion.matched(p.manifest, BOX_STABLE_MM)
            and (padding is None or padding.matches(p.manifest))
        )

    status = _verified_frame(p, had, candidate, matches)
    p.frame_miss = signature if status is False else None
    return status is not None


def _corner(p: Panel, mark: dict) -> bool:
    """组件给的常规左上角序号。定制落点和图内编号不参与。"""
    return (
        p.equal_aspect
        and not any(e.get("role") == "axes3d" for e in (p.manifest or {}).get("elements") or [])
        and all(
            abs(mark[key] - p.box[i] - FRAME_PAD_MM) <= BOX_STABLE_MM
            for i, key in enumerate(("x", "y"))
        )
    )


def _match_row_labels(panels, refs, labels, label_pt, had):
    """同一排的等比图和普通图都溢出时，把能省出的纵轴标题空隙交给下一轮。

    等比图在确定图框后单独处理。普通轴需要先量一次，否则组件仍按原来的
    标题宽度留白，再点一次才把空间用上。
    """
    size = layoutframe.label_size(label_pt)
    affected = []
    for mark in labels:
        p = refs[mark["ref"]]
        if not _corner(p, mark):
            continue
        margins = _frame_margins(p)
        if margins is None or margins[0] >= FRAME_PAD_MM:
            continue
        axes = layoutframe.movable_grid(p.manifest, for_label=True)
        if not axes or len(axes.mains) != 1 or axes.colorbars:
            continue
        if layoutframe.propose(p.manifest, margins, size, FRAME_PAD_MM):
            continue
        # 即使本图的两处默认间距和邻图让出的空间都能用上，仍放不下
        # 时不让同行的其他图跟着重画。真正落位时只用重画后的实测边距。
        extra = layoutframe.PAD_SAVING_MM
        left, top, right, bottom = margins
        possible = [left + extra, top, right + extra, bottom + 2 * extra]
        if layoutframe.propose(p.manifest, possible, size, FRAME_PAD_MM):
            affected.append(p)
    if not affected:
        return
    for p in panels:
        if p.equal_aspect or len(_main_axes(p.manifest or {})) != 1:
            continue
        if not any(
            max(abs(p.box[d] - q.box[d]) for d in (1, 3)) <= BOX_STABLE_MM for q in affected
        ):
            continue
        margins = _frame_margins(p)
        if margins is None or margins[0] >= FRAME_PAD_MM:
            continue
        trial = layoutframe.label_padding(p.manifest, p.patches, horizontal=True, vertical=False)
        if not trial:
            continue
        needed = margins[0] + layoutframe.PAD_SAVING_MM - BOX_STABLE_MM

        def recovered(actual, panel=p, target=needed, padding=trial):
            return actual[0] >= target and padding.matches(panel.manifest)

        _verified_frame(p, had[p.key], trial.apply(p.patches), recovered)


def _near_ink(labels: list[dict], refs: dict[str, Panel], label_pt: float) -> list[dict]:
    """等比图在框里可能留下很宽的空隙。收尾时只移动画布序号，不再改轴。"""
    result = []
    size = layoutframe.label_size(label_pt)
    for mark in labels:
        p = refs[mark["ref"]]
        if _corner(p, mark) and _frame_margins(p) is not None:
            ink = _page_rect(p, _ink(p.manifest))
            xy = layoutframe.near_ink(p.box, ink, (mark["x"], mark["y"]), size)
            if xy:
                mark = {**mark, "x": xy[0], "y": xy[1]}
        result.append(mark)
    return result


def _inward_shift(low: float, high: float) -> float | None:
    """沿一个方向只移动越线的一边。必须能在另一边也留下安全距离。"""
    if min(low, high) >= EDGE_MIN_MM:
        return 0.0
    if low + high < 2 * FRAME_PAD_MM:
        return None
    return FRAME_PAD_MM - low if low < EDGE_MIN_MM else high - FRAME_PAD_MM


def _moved_together(
    a: quicklayoutfig.Analysis, measured: quicklayoutfig.Analysis, dx: float, dy: float
) -> bool:
    """逐个对照改动前后的绘图区和序号。只看外接框会漏掉中间的轴或留在原地的文字。"""
    if a.size != measured.size or a.group_of != measured.group_of:
        return False

    def bounds(grid):
        plots = {m.gid: m.plot for m in grid.mains}
        plots.update({(lab.gid, lab.letter, lab.group): lab.rect for lab in grid.numbering})
        return plots

    old, new = bounds(a), bounds(measured)
    return old.keys() == new.keys() and all(
        abs(v + shift - u) <= BOX_STABLE_MM
        for gid, rect in old.items()
        for v, shift, u in zip(rect, (dx, dy, dx, dy), new[gid], strict=True)
    )


def _translate_compound(p: Panel, had: dict) -> None:
    """固定画布上，等比组图的墨迹一侧出框、另一侧有空时，先整组平移一次。

    图幅、各轴大小和相对位置都不能变。自动布局、锚点或取整使落位有偏差时，
    真的在热态里放回原样。外层还会核对整页的间距、标签和页边。
    """
    w, h = p.size_mm
    x, y, right, bottom = _ink(p.manifest or {})
    dx = _inward_shift(x * w, (1 - right) * w)
    dy = _inward_shift(y * h, (1 - bottom) * h)
    if dx is None or dy is None or not (dx or dy):
        return
    a = _movable_grid(p.manifest or {})
    if a is None:
        return
    # 平移只修正图边。原有的跨轴干涉还要在图内整理，整页交付前仍和脚本原样比。
    prior = _clashes(p.manifest)
    if any(kind != interference.CHECK_TEXT_OVER_AXES for kind, _ in _fresh(prior, had)):
        return
    positions = {}
    for m in a.mains:
        left, top, right, bottom = m.plot
        shifted = [left + dx, top + dy, right + dx, bottom + dy]
        positions[m.gid] = quicklayoutfig.position_value(shifted, a.size)
    before = p.patches
    _carry_texts(p, p.size_mm, positions)
    for gid, value in positions.items():
        p.patches = _upsert(p.patches, gid, "position", value)
    try:
        _render(p, p.patches)
        measured = _movable_grid(p.manifest or {})
        x, y, right, bottom = _ink(p.manifest or {})
        if (
            measured is not None
            and _moved_together(a, measured, dx, dy)
            and min(x * w, y * h, (1 - right) * w, (1 - bottom) * h) >= EDGE_MIN_MM
            and not _fresh(_clashes(p.manifest), prior)
        ):
            return
    except QuickLayoutError as exc:
        LOG.info("一键排版：%s 整组平移未通过，放回原位（%s）", p.key, exc)
    p.patches = before
    _render(p, before)


#: 与整页的小图提示共用同一参考值。不是期刊验收线，不强制加宽页面。
SMALL_PLOT_MM = 8.0
#: 只在横轴数字挤到一起时，试把纵轴主刻度文字的默认间距从 3.5 pt 收到 1.5 pt。
#: 四列之间最多可省约 2.1 mm。
COMPACT_TICK_PAD_PT = 1.5


def _compact_row(p: Panel, a: quicklayoutfig.Analysis, fresh: set[tuple]) -> tuple[list, bool]:
    """返回同排能借宽的纵轴间距覆盖，以及是否应先试这一版。不动脚本定制过的间距。"""
    pairs = [
        pair for kind, pair in fresh if kind == interference.CHECK_TEXT_OVERLAP and len(pair) == 2
    ]
    manifest = p.manifest or {}
    narrow = quicklayoutfig.tick_minimums(a, manifest, pairs)
    if not narrow:
        return [], False
    ticks = {e["gid"]: e for e in manifest.get("elements") or [] if e.get("role") == "ticks"}
    fixed = {x["gid"] for x in [*p.base, *p.patches] if x.get("prop") == "tick_label_pad"}
    selected, tight = set(), set()
    for m in a.mains:
        if m.gid not in narrow:
            continue
        row = [
            other
            for other in a.mains
            if abs(other.plot[1] - m.plot[1]) <= BOX_STABLE_MM
            and abs(other.plot[3] - m.plot[3]) <= BOX_STABLE_MM
        ]
        if len(row) < 2:
            continue
        # 每一条有字的纵轴都得能安全地挪。保留左右两侧的排版一致性。
        group = {ax.gid + ".yticks" for ax in row} & ticks.keys()
        if not group or group & fixed or any(ticks[g].get("tick_pad_pt") != 3.5 for g in group):
            continue
        selected.update(group)
        # 除开每条列缝两侧实测文字和图内间距，连排开横轴数字并给其余图各留
        # 8 mm 都做不到时先试紧凑间距，避免反复重绘一个肯定挤的候选。
        row.sort(key=lambda ax: ax.plot[0])
        free = row[-1].plot[2] - row[0].plot[0]
        for left, right in zip(row, row[1:], strict=False):
            free -= left.ink[2] - left.plot[2] + INNER_GAP_MM + right.plot[0] - right.ink[0]
        if free < sum(max(SMALL_PLOT_MM, narrow.get(ax.gid, 0)) for ax in row):
            tight.update(group)
    patches = [
        {"gid": gid, "prop": "tick_label_pad", "value": COMPACT_TICK_PAD_PT}
        for gid in sorted(tight or selected)
    ]
    return patches, bool(tight)


def _try_inside(
    p: Panel,
    had: dict,
    profile: dict,
    label_pt: float,
    solver,
    frame: list[float] | None,
    extra: list,
) -> None:
    """在独立 Panel 试排，只有图内验收过了才把结果接回来。"""
    q = Panel(
        key=p.key,
        rel_id=p.rel_id,
        base=[*p.patches, *extra],
        box=list(p.box),
        render=p.render,
        manifest=p.manifest,
        size_mm=list(p.size_mm),
        equal_aspect=p.equal_aspect,
        initial_plots=p.initial_plots,
        legacy=p.legacy,
        keep_content=p.keep_content,
        svg_path=p.svg_path,
        pristine=p.pristine,
    )
    if extra:
        _render(q, q.base)
    plan_figure(
        q,
        page={"w": p.box[2], "h": p.box[3], "margin": FRAME_PAD_MM},
        target="page",
        canvas="keep" if frame is not None else "fit",
        profile=profile,
        label_pt=label_pt,
        fix_spec=False,
        solver=solver,
        inside={"frame": frame or [FRAME_PAD_MM] * 4, "had": had},
    )
    p.patches, p.manifest, p.svg_path = q.patches, q.manifest, q.svg_path
    p.size_mm, p.equal_aspect = q.size_mm, q.equal_aspect


def _layout_inside(
    p: Panel, had: dict, profile: dict, label_pt: float, solver, *, frame: list[float] | None
) -> None:
    """只有固定框里出现新干涉时才试第二种排法。宽度足够时先试原有间距。

    此处失败后由调用方回滚热态。两次尝试都从相同的外层结果出发，调用方仍用
    最初的图框、清单和覆盖判断重试是否重复。
    """
    first = (frame, [])
    fallback = None
    fresh = _fresh(_clashes(p.manifest), had) if frame is not None else set()
    if not p.legacy and fresh and frame is not None and (a := _movable_grid(p.manifest or {})):
        if p.equal_aspect:
            # 等比组图不参加外层轴对齐。只借绘图区边距，保留外框和整页验收。
            if max(frame) > FRAME_PAD_MM:
                fallback = ([FRAME_PAD_MM] * 4, [])
        else:
            extra, tight = _compact_row(p, a, fresh)
            if extra:
                fallback = (frame, extra)
                if tight:
                    first, fallback = fallback, first
    try:
        _try_inside(p, had, profile, label_pt, solver, *first)
        return
    except QuickLayoutError as exc:
        if not fallback or exc.code not in ("not_converged", "page_too_small"):
            raise
    # 第二次有间距覆盖时 _try_inside 会直接画出新起点。否则先恢复外层的热态，
    # 即使下一次求解直接接受起点，也不能留下上次试排的轴位或刻度。
    if not fallback[1]:
        _render(p, p.patches)
    _try_inside(p, had, profile, label_pt, solver, *fallback)


def _refit_compound(p: Panel, had: dict, profile: dict, label_pt: float, solver) -> bool:
    """等比图不参与外层的轴对齐。占满一行仍然出框或挤到文字时，量一次图内需要的高度。"""
    x, y, right, bottom = _ink(p.manifest or {})
    w, h = p.size_mm
    edge = min(x * w, y * h, (1 - right) * w, (1 - bottom) * h)
    if edge >= EDGE_MIN_MM and not _new_overlaps(p, had):
        return False
    before = p.patches
    try:
        _layout_inside(p, had, profile, label_pt, solver, frame=None)
        return True
    except QuickLayoutError:
        p.patches = before
        _render(p, before)
        return False


def _pinned_compound(p: Panel, patches: list, *, reuse=False) -> bool:
    """组图自己画的标签和轴都有明确位置，且当前尺寸下图内验收通过。

    等比图再次按上次留下的绘图区内接，会把留白一轮轮算进去。没有自编号
    时只在覆盖未变、包含二维等比轴、图内也没有读图档位差的情况下复用。
    """
    try:
        a = quicklayoutfig.analyze(p.manifest or {})
    except ValueError:
        return False
    if not a.numbering and not (
        reuse
        and len(a.mains) > 1
        and any(m.equal for m in a.mains)
        and not a.shared
        and _same_placement(p.base, patches, a.size)
        and layoutframe.movable_grid(p.manifest, for_label=True) is not None
        and not layoutdemand.measure(p.manifest, _main_axes(p.manifest)).axes
    ):
        return False
    return _pinned_figure(
        a,
        patches,
        gap=INNER_GAP_MM,
        padding=FRAME_PAD_MM,
        classes=quicklayoutfig.column_classes(a),
        subrows=quicklayoutfig.find_subrows(a.mains),
    )


def _local_digest(value) -> bytes | None:
    """仅用于比较本次操作中相邻的试排。不可序列化的输入不作相同处理。"""
    try:
        return hashlib.sha256(json.dumps(value, allow_nan=False).encode()).digest()
    except (TypeError, ValueError, RecursionError, OverflowError):
        return None


def _inside_input(p: Panel, frame: list[float]) -> bytes | None:
    """固定框内排版的局部输入。图框在整页的 x、y 不参与，宽高、文字和数据都参与。

    只在图内求解失败和重试这张图时计算。保留摘要，避免为每张图再留一份完整清单。
    输入无法无损序列化就照常试排。摘要只活在一次收尾中，不写日志、文件或组件请求。
    """
    local = (p.box[2:], list(map(float, p.size_mm)), p.equal_aspect, frame, p.patches, p.manifest)
    return _local_digest(local)


def _tidy_insides(
    panels: list[Panel],
    labels: list[dict],
    had: dict[str, dict],
    *,
    tw: float,
    gap_mm: float,
    padding: float,
    profile: dict,
    label_pt: float,
    page_h: float | None,
    solver: Callable[[dict], dict] | None,
    bind: Callable[[], AbstractContextManager] | None,
    clearance: dict[str, list[float]],
    misses: dict[str, bytes] | None = None,
    automatic: bool = False,
) -> bool:
    """外层排好之后，把本身含多个子图的图各自在**自己的框里**整理一遍（外层只把里面整体平移缩放）。

    始终保留外框。等比例组图可在外框里重分配原有留白，仍要验收整页间距和标签。
    整理不成（组件太旧、放不下、验收不过）的那张退回外层的结果，不影响别的图。返回是否有布局变化或量到了需要外层预留的空间。"""

    def tidy(p: Panel) -> bool:
        if len(_inner_widths(p.manifest)) < 2:
            return False
        # 等比组图不用对齐外部轴。已在当前图幅排好时，避免在更紧的内框中重复挪动。
        if (
            not p.legacy
            and p.equal_aspect
            and _pinned_compound(p, p.patches, reuse=True)
            and not _clashes(p.manifest)
        ):
            return False
        before = list(p.patches)
        reflow = False
        frame = _frame_mm(p)
        view = numbered = None
        if automatic and p.equal_aspect:
            if not _has_own_labels(p.manifest):
                view = layoutframe.grid_view(p.manifest or {}, allow_mixed=True)
            elif p.box[2] < tw - 2 * padding + 2 * FRAME_PAD_MM - WIDTH_TOL_MM:
                # 整行成稿的高度由 _refit_compound 回报。和其它图共用一行时，
                # 等比轴不参与外部对齐，原轴框内接留下的空白无需第二次扣掉。
                numbered = layoutassembly.numbered_view(p.manifest or {})
        if view is not None:
            frame = _image_frame(p, frame, label_pt)
        elif numbered is not None:
            frame = [FRAME_PAD_MM] * 4
        if misses is not None and p.key in misses:
            if misses[p.key] == _inside_input(p, frame):
                return False
            del misses[p.key]
        arranged = False
        try:
            _layout_inside(p, had[p.key], profile, label_pt, solver, frame=frame)
            arranged = True
            if numbered is not None and layoutassembly.numbered_view(p.manifest or {}) != numbered:
                raise QuickLayoutError("not_converged", "numbered_axes")
            if (
                view is not None
                and layoutframe.grid_view(p.manifest or {}, allow_mixed=True) != view
            ):
                raise QuickLayoutError("not_converged", "axis_view")
            bad = check(panels, tw, gap_mm, padding, labels, label_pt, page_h=page_h)
            if bad and not _negligible(bad):
                # 刻度换了精度、外侧的共享标题多占了空间。内部可放下，外面却失去了
                # 对齐时，仅把新增的物理边距带到下一轮。失败的候选仍原样撤回。
                if not p.legacy and any(b["metric"].startswith("align_") for b in bad):
                    previous = clearance.get(p.key, [0.0] * 4)
                    current = [
                        max(limit, new) if new > old + BOX_STABLE_MM else limit
                        for limit, old, new in zip(previous, frame, _frame_mm(p), strict=True)
                    ]
                    if current != previous:
                        clearance[p.key] = current
                        reflow = True
                raise QuickLayoutError(
                    "not_converged", ",".join(sorted({b["metric"] for b in bad}))
                )
        except QuickLayoutError as exc:
            LOG.info("一键排版：%s 的内部没有整理成（%s），保留整体摆放", p.key, exc)
            # _layout_inside 在独立 Panel 上试，成功才接回。只记图内几何未通过的输入。
            # 整页验收失败可能由邻图造成，组件与渲染出错也不能在这里判定重试无效。
            if (
                not arranged
                and misses is not None
                and exc.code in ("not_converged", "page_too_small")
            ):
                signature = _inside_input(p, frame)
                if signature is not None:
                    misses[p.key] = signature
            p.patches = before
            _render(p, before)
            return reflow
        # 这里的临时留宽来自一轮失去对齐的试排。该图现已连同整页通过验收，
        # 让下一轮外层按当前墨迹和共享标题实测，避免复点时才收回多留的边距。
        if not p.legacy:
            clearance.pop(p.key, None)
        return True

    # 逐张来：每张整理完都要拿全部图一起验收，并行会量到别的图的中间状态
    done = False
    for p in panels:
        with bind() if bind is not None else nullcontext():
            done = tidy(p) or done
    return done


class _EdgeHistory:
    """同一栏宽下，文字占位在两档间来回跳，且一档被切掉时按较大那档留空。

    每张图只保留前两次实测的毫米数。只对单轴矩形图生效，既有共享标题等明确
    要求的边距优先。不跨试列或事务，也不改主轴、刻度或文字。
    """

    def __init__(self):
        self.tracks = {}

    def observe(self, panel: dict) -> dict:
        ref = panel["ref"]
        axes = [e for e in panel["elements"] if e.get("main")]
        if len(axes) != 1 or panel["equal_aspect"] or panel.get("edge_clearance_mm"):
            self.tracks.pop(ref, None)
            return panel
        axis = axes[0]
        w, h = panel["size_mm"]
        key = (axis["ref"], w)
        if ref not in self.tracks or self.tracks[ref][0] != key:
            self.tracks[ref] = key, [], [0.0] * 4
        _, recent, limits = self.tracks[ref]
        x, y, width, height = axis["bbox"]
        plot = (x, y, 1 - x - width, 1 - y - height)
        left, top, right, bottom = panel["ink_bbox"]
        edges = (left, top, 1 - right, 1 - bottom)
        current = []
        for i, size in enumerate((w, h, w, h)):
            needed = max(0.0, (plot[i] - edges[i]) * size) + FRAME_PAD_MM
            clipped = edges[i] < 0
            current.append((needed, clipped))
            if len(recent) == 2:
                old, middle = (v[i] for v in recent)
                if (
                    abs(needed - old[0]) <= BOX_STABLE_MM
                    and abs(needed - middle[0]) > EDGE_MIN_MM
                    and (clipped or old[1] or middle[1])
                ):
                    limits[i] = max(limits[i], old[0], middle[0], needed)
            if limits[i]:
                limits[i] = max(limits[i], needed)
        recent[:] = [*recent[-1:], current]
        if not any(limits):
            return panel
        return {**panel, "edge_clearance_mm": [round(v, 4) for v in limits]}


def _tick_floor(p: Panel, had: dict) -> list[float]:
    """只反馈原来没有或排后明显加重的数字相撞，判据同验收（布局框擦到、字没碰到的不算）。不给求解端传刻度文字。"""
    now = p.manifest or {}
    pairs = sorted(
        g for k, g in _new_overlaps(p, had) if k == interference.CHECK_TEXT_OVERLAP and len(g) == 2
    )
    if not pairs:
        return [0.0, 0.0]
    a = quicklayoutfig.analyze(now)
    return [
        max(quicklayoutfig.tick_minimums(a, now, pairs, vertical=vertical).values(), default=0.0)
        for vertical in (False, True)
    ]


def _page_height_limit(profile: dict, width_mm: float) -> float:
    """这一页排多高就算太高：`MAX_PAGE_H_MM` 与期刊最大图高里较小的。判法与容差同预检 `page-height`，
    免得刚排完就提示「图高超过上限」，也免得预检不报的页高白加一列。"""
    found = preflight_mod.page_height_cap(profile, width_mm)
    if found is None:
        return MAX_PAGE_H_MM
    return min(MAX_PAGE_H_MM, found[1] + preflight_mod.height_tolerance(profile))


def _height_advice(page: dict, profile: dict, canvas: str) -> dict:
    """适应内容时优先保留可读的图。仍然过高，给出建议值；预检容差不算进文案。"""
    if canvas != "fit" or page["h"] <= _page_height_limit(profile, page["w"]):
        return {}
    found = preflight_mod.page_height_cap(profile, page["w"])
    return {"height_advice_mm": min(MAX_PAGE_H_MM, found[1]) if found else MAX_PAGE_H_MM}


def _small_plot_advice(panels: list[Panel], limit: float = SMALL_PLOT_MM) -> dict:
    """在最终图框里量主绘图区。8 mm 只作可读性提示，不改变栏宽或期刊验收。点名最小的那张。"""
    shortest, key = min(
        (
            (min(p.box[2] * e["bbox"][2], p.box[3] * e["bbox"][3]), p.key)
            for p in panels
            for e in _main_axes(p.manifest or {})
        ),
        default=(0.0, ""),
    )
    mm = round(shortest, 1)
    return {"small_plot_mm": mm, "small_plot_ref": key} if 0 < mm < limit else {}


def _assembly_sizes(p: Panel, a, boxes: dict, first: dict, target: float):
    """首次和复点用同一口径的原稿量，均乘未舍入的缩放系数。"""
    if boxes:
        return _source_axes(p, a, boxes)
    # 复点的 value_original 来自预缩前的可编辑字段（0.1 mm），与预缩后
    # 清单顶层的实绘图幅（0.01 mm）不同。微小误差也会使两套切法交换名次。
    size = quicklayoutfig._editable(_figure(first), "size_mm")
    if not (isinstance(size, list) and len(size) == 2 and _finite(*size) and min(size) > 0):
        return _source_axes(p, a, boxes)
    w, h = size
    scale = _downscale_factor(first, w, target, original=True)
    sizes = {
        ax["gid"]: [round(ax["bbox"][2] * w * scale, 4), round(ax["bbox"][3] * h * scale, 4)]
        for ax in _main_axes(first)
    }
    if sizes.keys() != {m.gid for m in a.mains}:
        return _source_axes(p, a, boxes)
    return sizes


def _reserve_assembly_legends(p: Panel) -> None:
    """只给已经遮挡的轴内图例留位置。与首次重绘一起应用，下一轮按实测外沿排。"""
    man = p.manifest or {}
    if not any(e.get("role") == "legend" for e in man.get("elements") or []):
        return
    for gid in sorted({it["legend"] for it in legend_issues(man)}):
        if any(x.get("gid") == gid and x.get("prop") in POS_PROPS for x in p.base):
            continue
        props = (_legend_el(man, gid) or {}).get("editable") or []
        if any(x.get("prop") in ("loc_anchor", "loc_frac") and x.get("value") for x in props):
            continue
        # 有轴标题时优先用上方的第二条锚点。列数、条目、字号均沿用原稿。
        for candidate in reversed(_legend_candidates(man, gid)):
            if any(x["prop"] == "loc_anchor" and x["value"] for x in candidate):
                p.patches = _with_pos(p.patches, gid, candidate)
                break


def _try_assembly(
    refs: dict[str, Panel],
    ask,
    page,
    tw,
    gap,
    padding,
    label_pt,
    canvas,
    max_h,
    profile,
    fix_spec,
    had,
    original,
    font_targets,
    taken,
    bind,
    *,
    spacing=False,
    corner=False,
):
    """先在独立面板试联合方案。失败时恢复热态，再让原有外框排版从原稿起步。"""
    sources, trials = {}, {}
    for ref, p in refs.items():
        manifest = p.manifest or {}
        a = layoutframe.independent_axes(manifest)
        if not a or not _measured_ink(manifest):
            return None
        boxes = _script_boxes(p, tw)
        moved = {x.get("gid") for x in p.base if x.get("prop") == "position"}
        if moved and (not boxes or moved != {m.gid for m in a.mains}):
            return None
        sizes = _assembly_sizes(p, a, boxes, original[p.key], tw)
        source = layoutassembly.source(
            a, manifest, boxes, sizes, _main_axes(manifest), INNER_GAP_MM, spacing=spacing
        )
        if not source:
            return None
        if (
            moved
            and source.flow
            and not (
                source.flow.readable(a, locked_pair=True)
                and layoutassembly.sliced(a, source.rows, INNER_GAP_MM)
            )
        ):
            return None
        sources[ref] = source
        trials[ref] = Panel(
            key=p.key,
            rel_id=p.rel_id,
            base=p.base,
            box=list(p.box),
            render=p.render,
            patches=list(p.patches),
            manifest=p.manifest,
            svg_path=p.svg_path,
            pristine=p.pristine,
            size_mm=list(p.size_mm),
            equal_aspect=p.equal_aspect,
            keep_content=p.keep_content,
        )
    if not any(s.flow for s in sources.values()):
        return None
    by_ref = {ref: p.key for ref, p in trials.items()}
    trial_panels = list(trials.values())
    page_h = float(page["h"]) if canvas == "keep" else None
    target = {
        "width_mm": tw,
        "gap_mm": float(gap),
        "padding_mm": padding,
        "inner_gap_mm": INNER_GAP_MM,
        "label_h_mm": layoutframe.label_size(label_pt)[1],
    }
    changed = set()
    drew = False

    def inputs():
        panels = []
        for ref, p in trials.items():
            item = _panel_input(ref, p, per_axis=True)
            # 每轮都按参与排版前的面板位置认读序。
            item["box"] = list(map(float, refs[ref].box))
            item["assembly"] = sources[ref].request(
                p.manifest or {}, {g: r for r, g in p.gid_of.items()}
            )
            if not item["assembly"]:
                return None
            panels.append(item)
        return panels

    measured = inputs()
    compact = {}
    pending = set()
    for rnd in range(1, 5):
        if rnd == 4 and not compact:
            break
        if not measured:
            break
        payload = {
            "round": rnd,
            "assembly": True,
            "target": target,
            "page": {k: float(page[k]) for k in ("w", "h", "margin") if k in page},
            "arrange": {
                "canvas": canvas,
                "height_limit_mm": max_h,
                **({"end_corner": True} if corner else {}),
            },
            "label": {"pt": float(label_pt)},
            "panels": measured,
            "fixed": [],
        }
        try:
            result = ask(payload)
        except prohost.ProUnavailable as exc:
            raise QuickLayoutError("unavailable", exc.code) from None
        if not isinstance(result, dict) or result.get("assembly") is not True:
            raise QuickLayoutError("invalid_plan", "assembly reply")
        if result.get("error") == "page_too_small" and not result.get("ops"):
            if compact or rnd >= 3:
                break
            measured, compact = layoutassembly.compact(measured, trials)
            pending.update(compact)
            for p in trial_panels:
                if p.key in compact:
                    p.patches = compact[p.key].apply(p.patches)
            continue
        ops = result.get("ops")
        if result.get("error") or not layoutassembly.complete(ops, trials, sources):
            raise QuickLayoutError("invalid_plan", "incomplete assembly")
        before = {p.key: list(p.patches) for p in trial_panels}
        labels = _apply_ops(ops, trials, page, digits=6)["labels"]
        grid = result.get("grid")
        if not layoutassembly.grid_ok(
            grid, trials, labels, gap, FRAME_PAD_MM, label_pt, corner=corner
        ):
            raise QuickLayoutError("invalid_plan", "assembly grid")
        delivered = _grid_out(grid, by_ref)
        if not delivered or set(delivered["cells"]) != set(by_ref.values()):
            raise QuickLayoutError("invalid_plan", "assembly grid")

        def paint(p, initial=not drew, previous=before):
            if initial:
                _reserve_assembly_legends(p)
            if initial and fix_spec:
                was = {(x.get("gid"), x.get("prop")): x.get("value") for x in p.patches}
                _spec_with_fonts(p, profile, font_targets.get(p.key, {}), had[p.key])
                # 大幅预缩与规范字号可能把同一个原稿拐角先缩开再放大。
                # 必须在量第二轮边沿之前处理，否则复点时才会多出一截。
                _untangle_ticks(p, had[p.key])
                return {
                    SPEC_CATEGORY.get(x.get("prop")) or "other"
                    for x in p.patches
                    if was.get((x.get("gid"), x.get("prop"))) != x.get("value")
                }
            if p.patches != previous[p.key] or p.key in pending:
                _render(p, p.patches)
            return set()

        drew = True
        for kinds in _each(trial_panels, paint, bind):
            changed.update(kinds)
        pending.clear()
        if any(p.key in compact and not compact[p.key].matches(p.manifest) for p in trial_panels):
            break
        numbers = _number_page(
            trial_panels, [{"key": by_ref[x["ref"]]} for x in labels], delivered, taken
        )
        latest = inputs()
        if not latest:
            break
        if [p["assembly"] for p in measured] != [p["assembly"] for p in latest]:
            measured = latest
            continue
        bad = check(trial_panels, tw, gap, padding, labels, label_pt, page_h=page_h or max_h)
        if bad or any(
            not _measured_ink(p.manifest or {}) or _new_overlaps(p, had[p.key])
            for p in trials.values()
        ):
            break
        if not layoutassembly.filled(
            latest, trials, sources, grid, INNER_GAP_MM, FRAME_PAD_MM, target["label_h_mm"]
        ):
            break
        for ref, p in refs.items():
            q = trials[ref]
            p.manifest, p.box, p.patches = q.manifest, q.box, q.patches
            p.svg_path = q.svg_path
            p.size_mm, p.equal_aspect = q.size_mm, q.equal_aspect
            p.specfix_ok, p.pending_margin = q.specfix_ok, q.pending_margin
        return labels, grid, numbers, changed
    if drew:
        _each(list(refs.values()), lambda p: _render(p, p.patches), bind)
    return None


def plan(
    panels: list[Panel],
    fixed: list[dict],
    *,
    page: dict,
    target: str,
    gap_mm: float,
    profile: dict,
    label_pt: float,
    fix_spec: bool = True,
    match_axis_text: bool = False,
    columns: int | None = None,
    canvas: str = "fit",
    ratios: dict | None = None,
    solver: Callable[[dict], dict] | None = None,
    bind: Callable[[], AbstractContextManager] | None = None,
    intent: dict | None = None,
    pro_api: int | None = None,
    pro_caps: frozenset[str] | None = None,
    figure_solver: Callable[[dict], dict] | None = None,
    taken: set[int] | None = None,
) -> dict:
    """一键排版事务本体。成功返回 `{ok: True, panels: [{key, patches, box}], labels: [...], notes: [...]}`；
    失败抛 `QuickLayoutError`（调用方把每张图渲回 B0）。

    `taken` = 不参与排版的图已用掉的字母（`used_letters`），新编的序号跳过它们。

    `intent`（多图排版助手，ADR 0235 第 3 期）= `{order?: [面板 key], compare?: [[key]], emphasis?: key | None}`：
    组件 `pro_api ≥ 2`（`pro_api` 没给就问组件）原样带 `order` / `groups` / `span`（档 2）；否则把意图翻成目标骨架再按位置排（档 1，
    `layoutintent.tier1`）。意图不合规（`layoutintent.check`）或组件排不下 = 退回按位置排，结果里 `intent: {applied, tier, reason?, dropped?}` 如实说。

    主图的大小 `span` 与方位 `placement`（ADR 0235 2026-12-09 修订）：大小照用户的发；方位只在组件报了 `layout_placement`
    （`pro_caps`，没给就问组件）时作为 `span.side` 发，否则不发、`dropped` 记 `placement`。排完后 `intent.layout` 是按**求解结果**
    算的版面事实（`layoutintent.describe`），界面 / 插件据它说一句版面，不用模型事先写的话；要的方位没落实（结果里主图不贴那一边）
    同样记进 `dropped`。"""
    if not licensed():
        raise QuickLayoutError("not_licensed")
    if len(panels) < 2:
        raise QuickLayoutError("too_few")
    if target not in TARGETS or not _finite(gap_mm) or not (0 <= gap_mm <= 30):
        raise QuickLayoutError("invalid_plan", "bad options")
    if canvas not in CANVAS_MODES or (columns is not None and not (1 <= columns <= MAX_COLUMNS)):
        raise QuickLayoutError("invalid_plan", "bad options")
    # 保持画布：在用户定好的画布里排，页宽就是画布宽；跟着内容：页宽 = 期刊栏宽
    tw = float(page["w"]) if canvas == "keep" else target_width(profile, target, page)
    # 用户设了安全边距就用它，否则默认 2 mm（文字外沿到页边）
    padding = float(page.get("margin") or 0.0) or DEFAULT_PADDING_MM
    if tw <= 2 * padding + 10:
        raise QuickLayoutError("invalid_plan", "page too narrow")
    spec_changed: set[str] = set()
    ask = solver or (lambda payload: prohost.call("quick_layout.plan", payload, feature=FEATURE))
    refs = {f"p{i + 1}": p for i, p in enumerate(panels)}
    by_short = {ref: p.key for ref, p in refs.items()}
    intent_info: dict | None = None
    intent_fields: dict = {}
    clean_intent: dict | None = None  # 核对过的意图（短号）：排完按它说版面
    api = 1
    if intent:
        by_key = {p.key: ref for ref, p in refs.items()}
        asked = _intent_refs(intent, by_key)
        clean, why = (
            layoutintent.check(asked, list(refs))
            if asked is not None
            else (None, "intent_bad_shape")
        )
        clean_intent = clean
        if clean is None:
            intent_info = {
                "applied": False,
                "tier": 0,
                "reason": "bad_shape" if why is None else why,
            }
        else:
            try:
                api = (
                    pro_api
                    if pro_api is not None
                    else (1 if solver is not None else prohost.pro_api(FEATURE))
                )
            except prohost.ProUnavailable as exc:
                raise QuickLayoutError("unavailable", exc.code) from None
            if api >= 2:
                placement_ok = False
                # 用户给了大小或方位都要问组件：大小要带 `explicit`（上限三分之二），方位要带 `side`；
                # 只给大小时 `sidecar_fields` 不发 side，旧组件没这项能力时也不记 dropped（没丢什么）
                if clean.get("placement") or clean.get("span"):
                    try:
                        got_caps = (
                            pro_caps
                            if pro_caps is not None
                            else (frozenset() if solver is not None else prohost.caps(FEATURE))
                        )
                    except prohost.ProUnavailable as exc:
                        raise QuickLayoutError("unavailable", exc.code) from None
                    placement_ok = layoutintent.CAP_PLACEMENT in got_caps
                intent_fields = layoutintent.sidecar_fields(
                    clean, len(refs), placement_ok=placement_ok
                )
                intent_info = {"applied": True, "tier": 2}
            else:
                t1 = layoutintent.tier1(
                    clean,
                    list(refs),
                    {ref: (float(p.box[2]), float(p.box[3])) for ref, p in refs.items()},
                    tw,
                )
                for ref, box in t1["boxes"].items():
                    refs[ref].box = list(box)
                columns = t1["columns"]
                intent_info = {"applied": True, "tier": 1}
                if t1["dropped"]:
                    intent_info["dropped"] = t1["dropped"]
    # 计时：每个阶段的渲染次数与耗时（只写本地日志）
    stats: dict[str, list[float]] = {}
    stats_lock = threading.Lock()
    phase_of: dict[int, str] = {}
    for p in panels:
        raw = p.render

        def timed(patches: list, raw=raw, key=id(p)) -> dict:
            t = time.perf_counter()
            try:
                return raw(patches)
            finally:
                with stats_lock:
                    stats.setdefault(phase_of.get(key, "?"), []).append(time.perf_counter() - t)

        p.render = timed
    t_all = time.perf_counter()
    modern = _modern(pro_caps, solver)
    for p in panels:
        p.legacy = not modern
        p.keep_content = not fix_spec

    def first_render(p: Panel) -> set[str]:
        phase_of[id(p)] = "b0"
        p.patches = list(p.base)
        p.pending_margin = None
        p.frame_miss = None
        _render(p, p.patches)
        had[p.key] = _clashes(p.manifest)
        original[p.key] = p.pristine = p.manifest
        changed = _downscale(p, tw)
        had[p.key] = _untangle_ticks(p, had[p.key])
        # 等比组图在外层只改图幅，不改轴位置。清单此时没有 position 原值。
        # 留住首次测量，供图内整理时使用，避免每次点击采用不同的形变参考。
        p.initial_plots = {}
        if p.equal_aspect:
            w, h = p.size_mm
            for ax in _main_axes(p.manifest or {}):
                p.initial_plots[ax["gid"]] = (ax["bbox"][2] * w, ax["bbox"][3] * h)
        start[p.key] = list(p.patches)
        return changed

    had: dict[str, dict] = {}  # 各图原来就有的重叠
    original: dict[str, dict | None] = {}  # 各图原样的 manifest
    start: dict[str, list] = {}  # 各图的起点：原来的覆盖，大图幅的另加等比缩小
    _each(panels, first_render, bind)
    base_box = {p.key: list(p.box) for p in panels}
    base_inner = {
        p.key: _inner_widths(p.manifest) if p.legacy else _initial_widths(p, tw) for p in panels
    }
    source_plots = (
        {p.key: _source_plot(p, tw) for p in panels}
        if modern and columns is None and not ratios and not intent
        else {}
    )
    own_labels = {p.key for p in panels if _has_own_labels(p.manifest)}
    needs = _space_needs(original, fit=canvas == "fit") if source_plots else {}
    font_targets = (
        _match_axis_fonts(panels, profile, after_downscale=modern)
        if fix_spec and match_axis_text
        else {}
    )

    # 一张含等比例轴的组图占了整行时，外层只会按原始宽高比缩放，可能挤掉
    # 多排坐标轴之间的刻度和序号。只在自动适应内容时允许它按需回报高度。
    whole_width = tw - 2 * padding + 2 * FRAME_PAD_MM
    compounds = set()
    if source_plots and canvas == "fit" and (solver is None or figure_solver is not None):
        for p in panels:
            if not p.equal_aspect or p.key not in own_labels:
                continue
            compounds.add(p.key)
            if (
                p.base
                and not had[p.key]
                and abs(p.size_mm[0] - whole_width) <= WIDTH_TOL_MM
                and _pinned_compound(p, p.base)
            ):
                source_plots[p.key] = _compound_reference(p, source_plots[p.key], needs)

    def squeezed() -> bool:
        """有没有哪张多子图的图，里面的子图被挤得太窄。"""
        for p in panels:
            now, was = _inner_widths(p.manifest), base_inner[p.key]
            if len(was) >= 2 and any(
                now.get(g, w) < min(MIN_INNER_SHRINK * w, READABLE_INNER_MM) for g, w in was.items()
            ):
                return True
        return False

    spec_done: dict[str, list] = {}
    room: tuple[list[float], set[int]] | None = None  # 只差图例没处放时，哪几行该加高
    max_h = _page_height_limit(profile, tw)

    clearance: dict[str, list[float]] = {}
    rewound = False
    edges = _EdgeHistory() if modern and source_plots and canvas == "fit" else None

    def attempt(
        cols: int | None,
        do_spec: bool,
        auto: bool = False,
        rows_mm: list[float] | None = None,
        *,
        increasing=False,
    ):
        """按给定列数跑到收敛 / 停滞，返回最好的一轮 `((不合格?, 差多少), 没过的条目, 标签, 网格, {key: (覆盖, 摆放)})`。"""
        nonlocal intent_info, spec_changed, rewound, room, edges
        room = None
        if cols is not None:
            edges = None
        labels: list[dict] = []
        best = None
        stalled = 0
        prev_geo: dict[str, list[float]] | None = None
        verified: dict[str, list] = {}
        reuse_geometry = False
        last_failure = None
        tick_floors: dict[str, list] = {}
        tick_retry = 0
        for rnd in range(1, MAX_ROUNDS + 1):
            payload = {
                "round": rnd,
                # 旧判据这一遍要组件也给 1.0.2 的解（真 1.0.2 组件不认这个字段）
                **({} if modern else {"baseline": True}),
                "keep_order": True,
                "page": {k: float(page[k]) for k in ("w", "h", "margin") if k in page},
                "target": {"width_mm": tw, "gap_mm": float(gap_mm), "padding_mm": padding},
                "label": {"pt": float(label_pt)},
                "arrange": {
                    "columns": cols,
                    # 加列时只试尚未量过的列数，防止把同一个超高的版面反复交给宿主。
                    **({"min_columns": cols} if increasing and modern else {}),
                    "canvas": canvas,
                    "ratios": {"rows_mm": rows_mm} if rows_mm else _clean_ratios(ratios),
                    **({"height_limit_mm": max_h} if source_plots and canvas == "fit" else {}),
                    # 张数填不满网格时每行各自撑满栏宽（ADR 0199 2026-12-14 修订）：用户没指定列数、或自动减 / 加列数重排
                    # （此时列数只是「每行至多几张」）才带；用户自己指定的列数不带，组件照旧。旧组件不认这个字段 = 照旧排
                    **({"fill_rows": True} if auto or cols is None else {}),
                },
                "panels": [
                    {
                        **_panel_input(ref, p, clearance.get(p.key), per_axis=bool(needs)),
                        **({"source_plot_mm": source_plots[p.key]} if source_plots else {}),
                        **({"detail_level": needs[p.key]} if needs else {}),
                        **({"own_labels": True} if p.key in own_labels else {}),
                        **({"tick_min_mm": tick_floors[p.key]} if p.key in tick_floors else {}),
                    }
                    for ref, p in refs.items()
                ],
                "fixed": [
                    {"ref": f"f{i + 1}", "box": [float(v) for v in f["box"]]}
                    for i, f in enumerate(fixed)
                ],
                **intent_fields,
            }
            request = payload
            if edges is not None and (rnd > 1 or edges.tracks):
                original_panels = payload["panels"]
                adjusted = [edges.observe(p) for p in original_panels]
                if adjusted != original_panels:
                    request = {**payload, "panels": adjusted}
            t_s = time.perf_counter()
            try:
                result = ask(request)
                if request is not payload and result.get("error") == "page_too_small":
                    # 留宽是可选提示。放不下就按同轮原始测量再求一次，不增加渲染。
                    edges = None
                    result = ask(payload)
            except prohost.ProUnavailable as exc:
                raise QuickLayoutError("unavailable", exc.code) from None
            stats.setdefault(f"sidecar{rnd}", []).append(time.perf_counter() - t_s)
            if result.get("error") == "page_too_small":
                raise QuickLayoutError("page_too_small")
            grid = result.get("grid") if isinstance(result.get("grid"), dict) else None
            if intent_info is not None and api >= 2:
                said = result.get("intent")
                if isinstance(said, dict) and said.get("applied") is True:
                    intent_info = {"applied": True, "tier": 2}
                else:  # 组件说没排成（或这个组件根本不认）：退回按位置排，原因照实带上
                    reason = said.get("reason") if isinstance(said, dict) else "pro_outdated"
                    intent_info = {
                        "applied": False,
                        "tier": 2,
                        "reason": reason if isinstance(reason, str) else "bad_shape",
                    }
            rewound = False
            out = _apply_ops(result.get("ops"), refs, page)
            # 脚本里已经画了 a / b / c 的多子图：外面不再加一个标签（会与图里的重复，还会压在一起）
            labels = [x for x in out["labels"] if by_short[x["ref"]] not in own_labels] or labels
            corners = (
                {by_short[m["ref"]] for m in labels if _corner(refs[m["ref"]], m)}
                if source_plots and rnd >= 2
                else set()
            )
            retry_frame = False

            def advance(p: Panel, rnd: int = rnd) -> set[str]:
                nonlocal retry_frame
                changed: set[str] = set()

                def spec_fix(*, initial=False) -> None:
                    phase_of[id(p)] = "spec"
                    before = {(x.get("gid"), x.get("prop")): x.get("value") for x in p.patches}
                    targets = font_targets.get(p.key) if initial else None
                    if initial and not targets and needs.get(p.key, 5) <= 2:
                        _spec_fix(p, profile, wait_for_axis=True)
                    else:
                        _spec_with_fonts(p, profile, targets or {}, had[p.key])
                    if initial:
                        _untangle_ticks(p, had[p.key])
                    for x in p.patches:
                        k = (x.get("gid"), x.get("prop"))
                        if k not in before or before[k] != x.get("value"):
                            changed.add(SPEC_CATEGORY.get(str(x.get("prop"))) or "other")

                # 只复用同一次试排中，上一轮整页已经通过且覆盖逐项相同的当前热态。
                # 即使只差千分之一毫米也照常重画。盒子、序号和整页验收仍每轮重做。
                if verified.get(p.key) == p.patches:
                    return changed
                if (
                    reuse_geometry
                    and prev_geo
                    and p.key in verified
                    and _roundoff(p, verified[p.key], prev_geo[p.key])
                ):
                    # 不把未画过的近似值交给前端。保留新放置点，恢复已验证的宽高。
                    p.box[2:] = prev_geo[p.key][2:4]
                    p.patches = list(verified[p.key])
                    return changed

                def respec(*, initial=False) -> None:
                    spec_fix(initial=initial)
                    if p.legacy:  # 旧组件：照原来的做法，修完一律重画一次再量
                        _render(p, p.patches)

                if rnd == 1 and do_spec:
                    respec(initial=True)
                else:
                    phase_of[id(p)] = f"round{rnd}"
                    _render(p, p.patches)
                # 字号修到规范后图例变宽、被挤出轴外压住刻度，或本来就压着数据：先给图例换位置，挪不开留给 `check` 判（ADR 0199 §六）。
                # 放在每一轮渲染之后：换到轴外上方会多占一条装饰，下一轮求解器按真实占位重排
                phase_of[id(p)] = f"legend{rnd}"
                _fix_legends(p, grow=True, compact_spacing=do_spec)
                if rnd == 1 and do_spec and p.specfix_ok is False:
                    # 规范修正没修成：多半是「字号提上去图例会压住数据」被它自己的核对拦下。图例先停到轴外上方（不压数据）、
                    # 让规范修正放开手脚，修完再给图例找位置（先试放回原位）
                    parked = _park_legends(p)
                    if parked:
                        respec()
                        _fix_legends(p, force=parked, grow=True, compact_spacing=True)
                if modern and p.equal_aspect:
                    _fit_projection(p, had[p.key], layoutframe.label_size(label_pt)[1])
                    if solver is None or figure_solver is not None:
                        if canvas == "keep":
                            _translate_compound(p, had[p.key])
                        if p.key in corners and not _fit_frame(
                            p, had[p.key], label_pt, canvas == "keep"
                        ):
                            retry_frame = True
                    if (
                        rnd == 1
                        and p.key in compounds
                        and abs(p.size_mm[0] - whole_width) <= WIDTH_TOL_MM
                        and _refit_compound(p, had[p.key], profile, label_pt, figure_solver)
                    ):
                        # panel.box 保持原计划。下一轮重新给所有行分配空间，仍由整页验收兜底。
                        source_plots[p.key] = list(p.size_mm)
                if rnd == 1:
                    spec_done[p.key] = list(p.patches)
                return changed

            # 各张图有各自的 worker：按图并行（ADR 0199 §二「提速」）
            for changed in _each(panels, advance, bind):
                spec_changed |= changed
            bad = check(
                panels,
                tw,
                float(gap_mm),
                padding,
                labels,
                label_pt,
                page_h=float(page["h"]) if canvas == "keep" else None,
            )
            # 盒子与图幅相比上一轮各边变了多少（第 1 轮没有上一轮 = 还没稳）
            geo = {p.key: [*map(float, p.box), *map(float, p.size_mm)] for p in panels}
            move = (
                max(abs(a - b) for k, v in geo.items() for a, b in zip(v, prev_geo[k], strict=True))
                if prev_geo is not None
                else math.inf
            )
            prev_geo = geo
            if (
                not bad
                and source_plots
                and canvas == "fit"
                and not increasing
                and tick_retry < 2
                and rnd < MAX_ROUNDS
            ):
                # 单张图的刻度放不下，先给这一排多一点空间。重画后仍有冲突，
                # check_singles 会照旧拒绝或整版减列。旧组件不认提示时也有轮数上限。
                before = tick_floors.copy()
                for p in panels:
                    if len(base_inner[p.key]) != 1 or p.equal_aspect:
                        continue
                    limits = _tick_floor(p, had[p.key])
                    if max(limits) > 0:
                        old = tick_floors.get(p.key, [0.0, 0.0])
                        tick_floors[p.key] = [max(x, y) for x, y in zip(limits, old, strict=True)]
                if before != tick_floors:
                    tick_retry += 1
                    reuse_geometry = False
                    verified = {p.key: list(p.patches) for p in panels}
                    continue
            stable = move <= BOX_STABLE_MM
            # 先看合不合格、再看稳不稳、再看差多少：合格线按指标各有容差（间距差 0.2 mm 合格、对齐差 0.04 mm 不合格），只比总分会把合格的一轮扔掉；
            # 合格但还在漂的一轮比不上合格且稳的（再点一次一键排版会再变）；都在漂时「漂得少」算有进展，不被当成停滞
            failed = bool(bad) and not _negligible(bad)
            # 看最近一轮：第 1 轮还没对齐轴线，图例没压着不算数，排名却可能把它当最好的
            room = _legend_rows(bad, grid, refs) if failed and not squeezed() else None
            rank = (failed, not failed and not stable, _badness(bad), move)
            if best is None or _better(rank, best[0]):
                best = (
                    rank,
                    bad,
                    labels,
                    grid,
                    {p.key: (list(p.patches), list(p.box)) for p in panels},
                )
                stalled = 0
            else:
                stalled += 1
            if (not bad and stable) or stalled >= STALL_ROUNDS:
                break
            if (
                rnd == 1
                and failed
                and source_plots
                and canvas == "keep"
                and not fixed
                and (solver is None or figure_solver is not None)
            ):
                _match_row_labels(panels, refs, labels, label_pt, had)
            # 极小的固定页可能连续压住同一组轴标题。和图内求解一样，首轮
            # 不比较，两次都重画过且前后完全相同才停。失败结果仍然不复用。
            failure = None
            if failed and stable and corners and canvas == "keep" and not retry_frame:
                drawn = [(p.box, p.size_mm, p.patches, p.manifest) for p in panels]
                failure = _local_digest((request | {"round": 0}, result, drawn, labels, bad))
                if failure is not None and failure == last_failure:
                    break
            last_failure = failure
            verified = {} if bad else {p.key: list(p.patches) for p in panels}
            reuse_geometry = bool(
                modern
                and rnd >= 2
                and verified
                and cols is None
                and rows_mm is None
                and source_plots
                and not fixed
                and not ratios
                and not intent_fields
                and not increasing
            )
        # 最好的一轮不是最后一轮：热态要停在回给前端的那份列表上
        assert best is not None
        for p in panels:
            patches, box = best[4][p.key]
            p.box = list(box)
            if p.patches != patches:
                p.patches = list(patches)
                _render(p, p.patches)
        return best

    def rewind(p: Panel) -> None:
        """换列数重来：回到原来的摆放与图幅，保留已经按规范修好的样式（不再重修一遍）。"""
        phase_of[id(p)] = "rewind"
        p.box = list(base_box[p.key])
        # 图幅、子图位置、钉住的文字、图例的摆法都回到起点：只退图幅的话，子图还留着上一次列数下的比例，画出来被拉变形；
        # 图例留在轴外，第一轮就按它的占位把子图压矮
        p.patches = [
            x
            for x in spec_done.get(p.key, start[p.key])
            if x.get("prop") not in GEOMETRY_PROPS and not _row_patch(p, x)
        ] + [x for x in start[p.key] if x.get("prop") in GEOMETRY_PROPS]
        p.legend_over.clear()
        p.legend_cols.clear()
        p.compact_legends.clear()
        _render(p, p.patches)

    def rewind_all() -> None:
        # 还未落下任何操作就被判定放不下，面板已经在起点，避免按每个列数再画一遍。
        nonlocal rewound
        if not rewound:
            _each(panels, rewind, bind)
            rewound = True

    def clashes(p: Panel) -> bool:
        return bool(_new_overlaps(p, had[p.key]))

    def check_singles(result):
        # 多子图的序号可以在后面的图内整理时挪开，单轴图到这里已定型。
        # 柱顶数字还能抬起来，先试这一招。若仍压着，按既有规则自动少排一列。
        bad = result[1]
        if modern and (not bad or _negligible(bad)):
            for p in panels:
                if len(base_inner[p.key]) != 1 or not clashes(p):
                    continue
                if _lift_bar_labels(p, had[p.key]) and not clashes(p):
                    continue
                bad.append({"metric": CROWDED, "ref": p.key})
        return result

    def page_height() -> float:
        """页高 = 最低的文字外沿 + 留白（含原地不动的固定盒子）；热态停在哪一轮就按哪一轮量。"""
        bottoms = [_page_rect(p, _ink(p.manifest or {}))[3] for p in panels]
        bottoms += [f["box"][1] + f["box"][3] for f in fixed]
        return max(bottoms) + padding

    def settle(cols: int | None, do_spec: bool, auto: bool = False, *, increasing=False):
        """排一次；只差「图例压着数据、哪儿都放不下」时，把那几行加高一点再排：差一两毫米不该换来更少的列或整页拒绝。

        压没压仍由 `check` 判，加高后还压就原样交回（热态也退回不加高的那份）。加高不许把本来没超上限的页撑过上限。
        用户定过行高、画布或列宽比例时不替他改；子图已经挤得太窄时加高没有用。"""
        got = attempt(cols, do_spec, auto, increasing=increasing)
        if canvas != "fit" or ratios or room is None or not got[0][0]:
            return got
        heights, short = room
        # 不加高就已经超上限（一列叠很多张）的页本来就超了，不拿它当理由拒绝
        limit = math.inf if page_height() > max_h else max_h
        for k in LEGEND_ROOM_STEPS:
            _each(panels, rewind, bind)
            taller = [round(h * k, 4) if r in short else h for r, h in enumerate(heights)]
            try:
                again = attempt(
                    cols,
                    fix_spec and len(spec_done) < len(panels),
                    auto,
                    taller,
                    increasing=increasing,
                )
            except QuickLayoutError as exc:
                if exc.code not in ("invalid_plan", "page_too_small"):
                    raise
                break
            if page_height() > limit:
                break
            if not again[1] or _negligible(again[1]):
                return again
        for p in panels:  # 加高也没救：热态退回 `got` 那一份，后面的报错按它判
            patches, box = got[4][p.key]
            p.patches, p.box = list(patches), list(box)
        _each(panels, lambda p: _render(p, p.patches), bind)
        return got

    joined = None
    if (
        source_plots
        and not fixed
        and 2 <= len(panels) <= 6
        and sum(len(base_inner[p.key]) for p in panels) <= 36
        and padding >= FRAME_PAD_MM
        and any(p.equal_aspect and len(base_inner[p.key]) >= 4 for p in panels)
    ):
        try:
            caps = (
                pro_caps
                if pro_caps is not None
                else (frozenset() if solver is not None else prohost.caps(FEATURE))
            )
        except prohost.ProUnavailable as exc:
            raise QuickLayoutError("unavailable", exc.code) from None
        if layoutassembly.CAP in caps:
            joined = _try_assembly(
                refs,
                ask,
                page,
                tw,
                gap_mm,
                padding,
                label_pt,
                canvas,
                max_h,
                profile,
                fix_spec,
                had,
                original,
                font_targets,
                taken,
                bind,
                spacing=layoutassembly.CAP_SPACING in caps,
                corner=len(refs) == 3 and layoutassembly.CAP_CORNER in caps,
            )

    first_error: QuickLayoutError | None = None
    best = None
    tried = columns
    if joined:
        best = (None, [], joined[0], joined[1], {})
        spec_changed.update(joined[3])
    else:
        try:
            best = check_singles(settle(columns, fix_spec))
        except QuickLayoutError as exc:
            if exc.code not in ("invalid_plan", "page_too_small"):
                raise
            first_error = exc  # 列太窄，轴被挤得没有地方
    # 用户没指定列数、页高跟着内容：这个列数放不下就减一列再排，不把「放不下」直接丢给用户
    may_reduce = not joined and columns is None and canvas == "fit" and not ratios and not intent
    reduced: int | None = None
    used: tuple[int | None, bool] = (columns, False)  # 最后采用的那一版是按几列排的

    def restore(kept) -> None:
        for p in panels:
            patches, box = kept[4][p.key]
            p.box = list(box)
            p.patches = list(patches)
        _each(panels, lambda p: _render(p, p.patches), bind)

    if may_reduce and (best is None or not _passes(best[1])):
        tried = layoutintent.grid_columns(best[3]) if best else math.ceil(math.sqrt(len(panels)))
        #: 列数最多、只差单图文字拥挤的那一版 `(结果, 列数, 页高)`
        crowded = None
        if best is not None and _acceptable(best[1]):
            crowded = (best, None, page_height())
        for cols in range(tried - 1, 0, -1):
            rewind_all()
            try:
                got = check_singles(settle(cols, fix_spec and len(spec_done) < len(panels), True))
            except QuickLayoutError as exc:
                if exc.code not in ("invalid_plan", "page_too_small"):
                    raise
                continue
            if _passes(got[1]):
                if crowded and page_height() > min(max_h, crowded[2] * CROWDED_GROWTH):
                    break  # 再减只会更高
                best, reduced, crowded = got, cols, None
                used = (cols, True)
                break
            if crowded is None and _acceptable(got[1]):
                crowded = (got, cols, page_height())
            if best is None:
                best = got
        if crowded:
            best, reduced = crowded[0], crowded[1]
            used = (reduced if reduced else columns, reduced is not None)
            restore(best)
    if best is None:
        raise first_error or QuickLayoutError("invalid_plan", "no plan")

    # 页高越过上限（四张宽图排成 4 行 1 列曾到约 470 mm）：加一列重排，取第一个合格且不超限的；都不行就留原结果（宁可高也不排坏）。
    # 前提与减列相同；减过列的不再加（更多列已经试过、放不下）
    cur_cols = layoutintent.grid_columns(best[3])
    if (
        may_reduce
        and reduced is None
        and cur_cols
        and _acceptable(best[1])
        and page_height() > max_h
    ):
        kept = best
        for cols in range(cur_cols + 1, min(MAX_COLUMNS, len(panels)) + 1):
            rewind_all()
            try:
                got = check_singles(
                    settle(cols, fix_spec and len(spec_done) < len(panels), True, increasing=True)
                )
            except QuickLayoutError as exc:
                if exc.code not in ("invalid_plan", "page_too_small"):
                    raise
                continue
            if _acceptable(got[1]) and page_height() <= max_h and not squeezed():
                best = got
                used = (cols, True)
                break
        else:
            for p in panels:  # 一列都没有更好：热态回到原来那份
                patches, box = kept[4][p.key]
                p.box = list(box)
                p.patches = list(patches)
            _each(panels, lambda p: _render(p, p.patches), bind)
    _rank, bad, labels, grid, _state = best
    # 固定画布里字挤在一起 = 放不下，走「让画布随内容调整」；别处照排、事后点名
    bad = [b for b in bad if b["metric"] != CROWDED or (canvas == "keep" and columns is None)]
    LOG.info(
        "一键排版计时 总 %.2fs：%s",
        time.perf_counter() - t_all,
        "，".join(f"{k} {len(v)}次 {sum(v):.2f}s" for k, v in stats.items()),
    )
    if bad and not _negligible(bad):
        # 等比例轴的图本来就不计对齐（`check` 已排除），所以这里任何一条没过都是真没排好
        refs_bad: list[str] = []
        # 图例挪不开（图内重叠是硬条件）：只点名这几张图，界面换一句「图例压住了……」（`why`）
        # 停在轴外上方、最后还是没腾出地方（出图框）的，根子同样是图例放不下
        stuck = {
            p.key
            for p in panels
            if any(
                not _legend_inside_figure(p.manifest, x["gid"])
                for x in p.patches
                if x.get("prop") == "loc_anchor" and x.get("value")
            )
        }
        legend_refs = tuple(
            dict.fromkeys(
                b["ref"]
                for b in bad
                if b["metric"] == "legend_overlap" or (b["metric"] == "edge" and b["ref"] in stuck)
            )
        )
        if legend_refs:
            raise QuickLayoutError(
                "not_converged", "legend_overlap", legend_refs, why="legend_overlap"
            )
        if modern and canvas == "keep":
            # 固定画布里排不下：走「放不下」那条，界面给「让画布随内容调整」
            raise QuickLayoutError("page_too_small", ",".join(sorted({b["metric"] for b in bad})))
        for b in bad:
            for k in [b.get("ref"), *(b.get("refs") or [])]:
                k = by_short.get(k, k)
                if k and k not in refs_bad:
                    refs_bad.append(k)
        raise QuickLayoutError(
            "not_converged", ",".join(sorted({b["metric"] for b in bad})), tuple(refs_bad)
        )

    numbers: dict[str, int] = joined[2] if joined else {}

    def number_current_grid() -> dict[str, int]:
        return _number_page(
            panels,
            [{"key": by_short[x["ref"]]} for x in labels],
            _grid_out(grid, by_short),
            taken,
            column_major=bool(grid and grid.get("column_major") is True),
        )

    def finish() -> list[Panel]:
        """外层摆好之后的收尾。返回排完反而多出重叠的那几张图（空 = 可以交出去）。"""
        nonlocal labels, grid, numbers
        # 每张图的框定好了，再把本身就是多子图的那几张在自己框里整理一遍（ADR 0199 2026-12-25 修订）
        if solver is None or figure_solver is not None:
            misses: dict[str, bytes] = {}

            def tidy_all() -> bool:
                # 图内的最小间距也要按整页字母核对。比如 (a) 改成 (m)，
                # 一次点击就应给右侧刻度留够地方。外层若重新分栏也同步更新。
                if source_plots and own_labels:
                    number_current_grid()
                return _tidy_insides(
                    panels, labels, had, tw=tw, gap_mm=float(gap_mm), padding=padding, profile=profile,
                    label_pt=label_pt, page_h=float(page["h"]) if canvas == "keep" else None, solver=figure_solver, bind=bind, clearance=clearance, misses=misses,
                    automatic=bool(source_plots),
                )  # fmt: skip

            # 图内动过，占位就变了：外层再核一遍，直到框不再动——否则用户再点一次，版面会变
            for _ in range(TIDY_ROUNDS):
                if not tidy_all():
                    break
                kept_state = {p.key: (list(p.patches), list(p.box)) for p in panels}
                geometry = _alignment_geometry if modern else lambda p: p.box
                aligned = {p.key: list(geometry(p)) for p in panels}
                was_clear = not any(clashes(p) for p in panels)
                got = None
                try:
                    got = attempt(used[0], False, used[1], increasing=used[1] and reduced is None)
                except QuickLayoutError as exc:
                    if exc.code not in ("invalid_plan", "page_too_small"):
                        raise
                moved = max(
                    abs(x - y)
                    for p in panels
                    for x, y in zip(geometry(p), aligned[p.key], strict=True)
                )
                if (
                    got is None
                    or (got[1] and not _negligible(got[1]))
                    or moved <= BOX_STABLE_MM
                    or (modern and was_clear and any(clashes(p) for p in panels))
                ):
                    # 内部已经排清楚，外层再对齐却挤到了序号或共享标题，也保留上一份合格的结果。
                    for p in panels:
                        patches, box = kept_state[p.key]
                        p.box = list(box)
                        # attempt 正常返回且验收通过时，当前热态已是该轮的最佳覆盖。
                        # 中断、验收有偏差、覆盖不完全相同，都要真正重放上一份。
                        if not modern or got is None or got[1] or p.patches != patches:
                            p.patches = list(patches)
                            _render(p, p.patches)
                    break
                _rank, _bad, labels, grid, _state = got
            else:
                tidy_all()
        # 图框都定了再抬柱顶数字：只在子图里面挪，不影响外层的占位
        _each(panels, lambda p: _lift_bar_labels(p, had[p.key]), bind)
        # 编号也在验收之前：(a) 换成更宽的 (m) 可能撞上别的文字、伸出图外，页高也要按换过的量
        numbers = number_current_grid()
        # 换过字母再挪：挪多少按最后那个字的宽窄算
        _each(panels, lambda p: _clear_letters(p, had[p.key]), bind)
        return [
            p
            for p in panels
            if len(base_inner[p.key]) >= 2
            and (_new_overlaps(p, had[p.key]) or (numbers and not _letters_inside(p.manifest)))
        ]  # fmt: skip

    worse = [] if joined else finish()
    # 子图被压得太矮，轴标题顶到序号这类：外层的对齐看不出来，同样减一列再排。加过列的也可以退回来（宁可高也不排坏）
    if worse and may_reduce:
        for cols in range(layoutintent.grid_columns(grid) - 1, 0, -1):
            rewind_all()
            try:
                got = settle(cols, fix_spec and len(spec_done) < len(panels), True)
            except QuickLayoutError as exc:
                if exc.code not in ("invalid_plan", "page_too_small"):
                    raise
                continue
            if got[1] and not _negligible(got[1]):
                continue
            _rank, _bad, labels, grid, _state = got
            used = (cols, True)
            reduced = cols
            if not finish():
                worse = []
                break
    if worse:  # 原图没有、排完才出现的重叠：不当成功交出去
        if modern and canvas == "keep":
            raise QuickLayoutError("page_too_small", "clash")
        raise QuickLayoutError("not_converged", "clash", tuple(p.key for p in worse))
    if source_plots and labels and any(p.equal_aspect for p in panels):
        adjusted = _near_ink(labels, refs, label_pt)
        if adjusted != labels and not check(
            panels,
            tw,
            float(gap_mm),
            padding,
            adjusted,
            label_pt,
            page_h=float(page["h"]) if canvas == "keep" else None,
        ):
            labels = adjusted
    # 固定不动的东西（锁定 / 旋转 / 位图，以及没选中的图）不许被盖住：整版一起往下让，图与图的相对位置不变
    down = _clear_of([p.box for p in panels], [f["box"] for f in fixed], float(gap_mm))
    if down and canvas == "keep":
        raise QuickLayoutError("figure_obstacle", "fixed boxes")
    if canvas == "keep" and (needs or joined) and not fixed:
        down = _center_delta(panels, labels, label_pt, float(page["h"]))
    if down:
        for p in panels:
            p.box = [p.box[0], round(p.box[1] + down, 4), *p.box[2:]]
        labels = [{**x, "y": round(x["y"] + down, 3)} for x in labels]
    for p in panels:
        if _check_margin(p, profile):
            spec_changed.add("other")
    crossed = _each(panels, _clear_notes, bind) if modern else [set()] * len(panels)
    notes = [{"code": "columns_reduced", "ref": "", "count": reduced}] if reduced else []
    notes += [{"code": "equal_aspect", "ref": p.key} for p in panels if p.equal_aspect]
    # 已有的干涉不一定能全部移开。保留作者的覆盖，点名提醒检查。
    notes += [
        {"code": CROWDED, "ref": p.key}
        for p, hits in zip(panels, crossed, strict=True)
        if modern and (hits or _new_overlaps(p, {}))
    ]
    # 免费的「按期刊修正」自己判了不改（比如字号提上去图例会压住数据）：照实说，不绕过它的判断
    notes += [{"code": "spec_not_fixed", "ref": p.key} for p in panels if p.specfix_ok is False]
    by_ref = {ref: p.key for ref, p in refs.items()}
    # 一键排版的结果就是最终那张图：页宽 = 目标宽度；页高收紧到「最低的文字外沿 + 留白」（含原地不动的固定盒子）
    page_out = (
        {"w": round(float(page["w"]), 3), "h": round(float(page["h"]), 3)}
        if canvas == "keep"
        else {"w": round(tw, 3), "h": round(page_height(), 3)}
    )
    grid_out = _grid_out(grid, by_ref)
    labels = [{"key": by_ref[lab["ref"]], "x": lab["x"], "y": lab["y"]} for lab in labels]
    # 前端按返回的顺序落标签；带了 `index` 就按它取字母（没带 = 从前那样按顺序）
    labels = [{**lab, **({"index": numbers[lab["key"]]} if numbers else {})} for lab in labels]
    if intent_info is not None and clean_intent is not None:
        intent_info = _with_layout(intent_info, clean_intent, grid_out, by_ref)
    return {
        "ok": True,
        "page": page_out,
        **_height_advice(page_out, profile, canvas),
        **_small_plot_advice(panels),
        "panels": [
            {
                "key": p.key,
                "patches": p.patches,
                "box": [round(v, 3) for v in p.box],
                **({"index": numbers[p.key]} if p.key in numbers else {}),
            }
            for p in panels
        ],
        "labels": labels,
        "notes": notes,
        "grid": grid_out,
        # 按规范修了哪几类（`fix_spec` 关着时为空）
        "spec_changes": sorted(spec_changed),
        "unchanged": all(_looks_same(p, original[p.key]) for p in panels),
        **({"intent": intent_info} if intent_info is not None else {}),
    }


# ---------------------------------------------------------------------------
# 图内排版（ADR 0199 §十二）：作用范围里只有一张可排的图、它有 ≥ 2 个主坐标轴
# ---------------------------------------------------------------------------
FIGURE_CMD = "quick_layout.plan_figure"
CAP_SOLO = "layout_solo"
#: 图内相邻两个坐标轴文字外沿之间的默认空隙（维护者 2026-11-26 定）
INNER_GAP_MM = 1.5
FIGURE_OPS = frozenset({"figure.size", "axes.position", "text.place", "label.place"})


def _inner_widths(manifest: dict | None) -> dict[str, float]:
    """这张图各主坐标轴绘图区的宽（mm）；认不出 = 空。"""
    try:
        return {m.gid: m.plot[2] - m.plot[0] for m in quicklayoutfig.analyze(manifest or {}).mains}
    except ValueError:
        return {}


def _initial_widths(p: Panel, target: float) -> dict[str, float]:
    """加列的半宽下限以脚本为准。上次已经缩窄的图不能再按现宽减半。"""
    measured = _inner_widths(p.manifest)
    if len(measured) < 2:
        return measured
    boxes = _source_boxes(p, target)
    if not all(gid in boxes for gid in measured):
        return measured
    return {gid: boxes[gid][2] for gid in measured}


def _numbered_labels(manifest: dict | None) -> list[quicklayoutfig.Label]:
    """整页编号、跳过固定图和排版验收使用同一份识别结果。"""
    try:
        a = quicklayoutfig.analyze(manifest or {})
    except ValueError:
        return []
    return a.numbering if len(a.mains) >= 2 else []


def own_letters(manifest: dict | None) -> list[int]:
    """这张图里脚本自己画的序号（0 = a）；认不出 = 空。"""
    return sorted(x.letter for x in _numbered_labels(manifest))


def used_letters(boxes: list[list[float]], fixed: list[dict], marks: list[dict] | None) -> set[int]:
    """不参与排版的图（锁定、没选中……）已经占用的字母（维护者 2026-12-26 定：其余的图跳过它们，这些图本身不动）。

    `fixed[].letters` = 图里脚本自带的（调用方渲过才有）；`marks` = 画布上的「(a)」形文字 `{text, x, y}`，取排完仍会留着、
    又在某张固定的图旁边的（留不留与 `layoutarrangeapply.apply_plan_to_canvas` 同一判据）。`boxes` = 参与排版的图的框。"""

    def near(m: dict, b: list[float], pad: float) -> bool:
        return (
            b[0] - pad <= m["x"] <= b[0] + b[2] + pad and b[1] - pad <= m["y"] <= b[1] + b[3] + pad
        )

    out = {int(n) for f in fixed for n in f.get("letters") or []}
    for m in marks or []:
        found = quicklayoutfig.LABEL_RE.match(str(m.get("text") or "").strip())
        if not found:
            continue
        inside = any(near(m, f["box"], 0) for f in fixed) and not any(near(m, b, 0) for b in boxes)
        beside = any(near(m, f["box"], LABEL_NEAR_MM) for f in fixed)
        if inside or (beside and not any(near(m, b, LABEL_NEAR_MM) for b in boxes)):
            out.add(ord(found.group(1).lower()) - 97)
    return out


def _free_block(start: int, size: int, used: set[int]) -> int:
    """从 `start` 起第一段连着 `size` 个都没被占用的字母。一张图自带的序号必须连着，否则下次排版认不出。"""
    while any(n in used for n in range(start, start + size)):
        start += 1
    return start


def _number_page(
    panels: list[Panel],
    labels: list[dict],
    grid: dict | None,
    used: set[int] | None = None,
    *,
    column_major: bool = False,
) -> dict[str, int]:
    """整页序号连续（维护者 2026-12-26 定）：按阅读顺序，画布上加序号的图占一个字母，自带序号的图有几个占几个。

    自带的写成 `text` 覆盖，括号、大小写照原来的写法；脚本不动。返回 `{图: 第一个字母的序号}`。一张自带序号的都没有、或者超过
    `quicklayoutfig.MAX_LETTERS` 个 = 空，什么都不改。`labels` 的 `key` 已是画布对象 id。
    `used` = 不参与排版的图已占的字母（`used_letters`），跳过。"""
    used = used or set()
    own: dict[str, list] = {}
    for p in panels:
        if marked := _numbered_labels(p.manifest):
            own[p.key] = sorted(marked, key=lambda x: x.letter)
    outside = {x["key"] for x in labels}
    if not own and not used:
        return {}
    cells = (grid or {}).get("cells") or {}
    if all(p.key in cells for p in panels):
        # 错开横分隔线的整列版式按列编号。只有求解器明确说明时才换读序，
        # 不从字典键的顺序或上一次画布的列数猜。旧版和普通网格仍按行。
        order = sorted(panels, key=lambda q: cells[q.key][::-1] if column_major else cells[q.key])
    else:  # 没有网格：先按上沿归行（容差与对齐验收相同），行内从左到右
        order = [q for row in _groups(panels, 1) for q in sorted(row, key=lambda q: q.box[0])]
    first: dict[str, int] = {}
    n = 0
    for p in order:
        if p.key not in own and p.key not in outside:
            continue
        size = len(own.get(p.key, [0]))
        first[p.key] = _free_block(n, size, used)
        n = first[p.key] + size
    if n > quicklayoutfig.MAX_LETTERS:
        return {}
    for p in order:
        if p.key not in own:
            continue
        n = first[p.key]
        patches = p.patches
        texts = {e.get("gid"): e for e in (p.manifest or {}).get("elements") or []}
        for lab in own[p.key]:
            was = next(
                str(f["value"]) for f in texts[lab.gid]["editable"] if f.get("prop") == "text"
            )
            text = quicklayoutfig.renumber(was, n)
            if text != was:
                patches = _upsert(patches, lab.gid, "text", text)
            n += 1
        if patches is not p.patches:
            p.patches = patches
            _render(p, patches)
    return first


def _letters_inside(manifest: dict | None) -> bool:
    """自带的序号都完整落在图幅里。"""
    try:
        a = quicklayoutfig.analyze(manifest or {})
    except ValueError:
        return True
    w, h = a.size
    return all(
        x.rect[0] >= -0.05 and x.rect[1] >= -0.05 and x.rect[2] <= w + 0.05 and x.rect[3] <= h + 0.05
        for x in a.numbering
    )  # fmt: skip


def _has_own_labels(manifest: dict | None) -> bool:
    """脚本自己给各子图画了 a / b / c（认得出、一一对应，判据唯一出处 `quicklayoutfig.analyze`）。"""
    return bool(_numbered_labels(manifest))


def figure_main_axes(manifest: dict) -> int:
    """这张图有几个主坐标轴（去 twin、色条、inset；判据唯一出处 `quicklayoutfig.analyze`）。"""
    try:
        return len(quicklayoutfig.analyze(manifest).mains)
    except ValueError:
        return 0


def _ask_figure(solver, payload: dict) -> dict:
    if solver is not None:
        return solver(payload)
    try:
        return prohost.call(FIGURE_CMD, payload, feature=FEATURE)
    except prohost.ProUnavailable as exc:
        # 组件活着、认得 quick-layout，但不认这条命令 = 旧版组件（不靠 pro_api 升版区分，免得旧版的多图排版也用不了）
        if exc.code == "unsupported" and str(exc) == f"unsupported: {FIGURE_CMD}":
            raise QuickLayoutError("pro_outdated") from None
        raise QuickLayoutError("unavailable", exc.code) from None


def _figure_ops(ops: object, mains: dict[str, str], labels: dict[str, str]) -> dict:
    """校验图内排版的操作（ADR 0199 §十二，闭集）。任何一条不合规 = 整份作废。"""
    if not isinstance(ops, list):
        raise QuickLayoutError("invalid_plan", "ops not a list")
    size = None
    pos: dict[str, list[float]] = {}
    moves: dict[str, list[float]] = {}
    canvas: list[list[float]] = []
    for op in ops:
        if not isinstance(op, dict) or op.get("op") not in FIGURE_OPS or op.get("ref") != "f":
            raise QuickLayoutError("invalid_plan", "unknown op")
        kind = op["op"]
        if kind == "figure.size":
            w, h = op.get("w"), op.get("h")
            if not _finite(w, h) or not (5 <= w <= 1000 and 5 <= h <= 1000):
                raise QuickLayoutError("invalid_plan", "bad size")
            size = (round(float(w), 3), round(float(h), 3))
        elif kind == "axes.position":
            er = op.get("element_ref")
            x, y, w, h = (op.get(k) for k in ("x", "y", "w", "h"))
            if (
                er not in mains
                or not _finite(x, y, w, h)
                or w <= 0
                or h <= 0
                or x < -0.01
                or y < -0.01
                or x + w > 1.01
                or y + h > 1.01
            ):
                raise QuickLayoutError("invalid_plan", "bad axes position")
            pos[mains[er]] = [float(x), float(y), float(w), float(h)]
        elif kind in ("text.place", "label.place"):
            x, y = op.get("x"), op.get("y")
            if not _finite(x, y) or not (-1 <= x <= 1000 and -1 <= y <= 1000):
                raise QuickLayoutError("invalid_plan", "bad label")
            if kind == "text.place":
                er = op.get("element_ref")
                # 只许挪认出来的子图标签
                if er not in labels:
                    raise QuickLayoutError("invalid_plan", "text.place outside labels")
                moves[labels[er]] = [float(x), float(y)]
            else:
                canvas.append([float(x), float(y)])
    if size is None or set(pos) != set(mains.values()):
        raise QuickLayoutError("invalid_plan", "incomplete plan")
    return {"size": size, "pos": pos, "moves": moves, "canvas": canvas}


def plan_figure(
    panel: Panel,
    *,
    page: dict,
    target: str,
    profile: dict,
    label_pt: float,
    gap_mm: float = INNER_GAP_MM,
    fix_spec: bool = True,
    match_axis_text: bool = False,
    canvas: str = "fit",
    fixed: list[dict] | None = None,
    outer_gap_mm: float = 3.0,
    solver: Callable[[dict], dict] | None = None,
    pro_caps: frozenset[str] | None = None,
    inside: dict | None = None,
    taken: set[int] | None = None,
) -> dict:
    """图内排版事务本体（ADR 0199 §十二）。**只算不写**，结果形状与 `plan()` 相同（`panels` 只有这一张）。

    排的单位是主坐标轴；twin、色条、共享轴标题按开源侧的确定规则跟着走（`quicklayoutfig.follow`），子图标签：
    脚本里画了就挪（`pos_frac`），没画或认不出就在画布上加（`labels`）；`fixed`：范围里固定不动的盒子（页面 mm），
    排好的图不许盖住它们（`outer_gap_mm`：放到它们下方时空出的图间距）。按规范修图时先按候选图幅和轴位置试修，
    再用实测文字外沿重排。失败抛 `QuickLayoutError`（调用方渲回 B0）。

    `inside`（`_tidy_insides` 用）= `{"frame": 绘图区整体到图框四边的 mm, "had": 原图就有的重叠}`：在外层定好的框里整理，
    四边停在 `frame`，不在画布上加标签（外层已经给这张图留了一个）。"""
    if not licensed():
        raise QuickLayoutError("not_licensed")
    if (
        target not in TARGETS
        or canvas not in CANVAS_MODES
        or not _finite(gap_mm)
        or not (0 <= gap_mm <= 30)
    ):
        raise QuickLayoutError("invalid_plan", "bad options")
    tw = float(page["w"]) if canvas == "keep" else target_width(profile, target, page)
    padding = float(page.get("margin") or 0.0) or DEFAULT_PADDING_MM
    if tw <= 2 * padding + 10:
        raise QuickLayoutError("invalid_plan", "page too narrow")
    t_all = time.perf_counter()
    panel.patches = list(panel.base)
    if not inside:
        if pro_caps is None and solver is None:
            try:
                pro_caps = prohost.caps(FEATURE)
            except prohost.ProUnavailable as exc:
                raise QuickLayoutError("unavailable", exc.code) from None
        panel.legacy = not _modern(pro_caps, solver)
        panel.keep_content = not fix_spec
    if not inside or panel.manifest is None:
        _render(panel, panel.patches)
    a = quicklayoutfig.analyze(panel.manifest or {})
    solo = len(a.mains) == 1
    if inside and solo:
        raise QuickLayoutError("too_few")
    if not a.mains:
        # 旧组件下照原来的提示；新组件单张图就能排，缺的是坐标轴
        why = "" if panel.legacy else "no_axes"
        raise QuickLayoutError("too_few", why=why)
    if solo:
        # 旧组件拒绝一个主轴，先看握手再发请求。开发用的本地求解器也要明确声明。
        if pro_caps is None:
            try:
                pro_caps = frozenset() if solver is not None else prohost.caps(FEATURE)
            except prohost.ProUnavailable as exc:
                raise QuickLayoutError("unavailable", exc.code) from None
        if CAP_SOLO not in pro_caps:
            # 旧组件下单图保持原来的提示：新版组件还没发布时，「请更新」是让人去找一个不存在的版本
            raise QuickLayoutError("too_few")
    if a.locked:
        raise QuickLayoutError("figure_obstacle", "locked axes")
    original = panel.manifest

    def arrange(width, initial, trial):
        return _arrange_figure(
            panel, initial, tw=width, padding=padding, page=page, profile=profile, label_pt=label_pt,
            gap_mm=gap_mm, fix_spec=fix_spec, canvas=canvas, fixed=fixed, outer_gap_mm=outer_gap_mm,
            solver=solver, inside=inside, started=t_all, taken=taken, flow_trial=trial,
            match_axis_text=match_axis_text,
            flow_compare=bool(pro_caps and layoutflow.CAP_COMPARE in pro_caps),
        )  # fmt: skip

    def at_width(width):
        trial = layoutflow.Trial()
        prior = panel.specfix_ok
        try:
            return arrange(width, a, trial)
        except QuickLayoutError as exc:
            if not trial.source or exc.code not in ("page_too_small", "not_converged"):
                raise
        # 换行引起刻度换档或标签碰撞时，仍应能用原网格。不可把已挪动的
        # 轴当成原稿，也不在组件协议、渲染或重新加载出错后继续试排。
        panel.patches = list(panel.base)
        panel.specfix_ok = prior
        _render(panel, panel.patches)
        result = arrange(width, quicklayoutfig.analyze(panel.manifest or {}), None)
        if layoutframe.data_view(panel.manifest or {}) != trial.source.view:
            raise QuickLayoutError("not_converged", "axis_view")
        return result

    if target != "auto" or canvas != "fit":
        return at_width(tw)
    own = a.size[0]
    preserve = (
        _rule_width(profile, "double") is None
        and KEEP_WIDTH_MM[0] <= own <= KEEP_WIDTH_MM[1]
        and own > 2 * padding + 10
    )
    first, second = (own if preserve else tw), tw
    if preserve and not panel.legacy and own < tw and quicklayoutfig.crowded_subrow(a, gap_mm):
        first, second = tw, own
    if solo and not panel.legacy and not fixed and not inside:
        level = layoutdemand.measure(original, _main_axes(original)).panel
        if level in (1, 2):
            # 一张简单图不必占双栏。单栏真实重画后刻度太挤，再退回宽栏。
            compact = target_width(profile, "single", page)
            if 2 * padding + 10 < compact < tw:
                first, second = min(first, compact), tw
        elif level in (4, 5) and first < tw:
            first, second = tw, first
    try:
        return at_width(first)
    except QuickLayoutError as exc:
        if (
            first == second
            or (first > tw and second == tw)
            or exc.code
            not in (
                "page_too_small",
                "not_converged",
            )
        ):
            raise
        if panel.manifest is not original or panel.patches != panel.base:
            panel.patches = list(panel.base)
            _render(panel, panel.patches)
            a = quicklayoutfig.analyze(panel.manifest or {})
    return at_width(second)


def _same_placement(base: list, proposed: list, size) -> bool:
    """图幅量到 0.01 mm，轴位置只写四位小数。让重复点击保留这一档以内的原值。"""
    if not base or len(base) != len(proposed):
        return False
    previous = {(p.get("gid"), p.get("prop")): p.get("value") for p in base}
    if len(previous) != len(base):
        return False
    for patch in proposed:
        prop, value = patch["prop"], patch["value"]
        key = patch["gid"], prop
        if key not in previous:
            return False
        old = previous.pop(key)
        if old == value:
            continue
        if (
            prop not in ("size_mm", "position")
            or not isinstance(old, list)
            or not isinstance(value, list)
        ):
            return False
        scale = (1, 1) if prop == "size_mm" else (*size, *size)
        if len(old) != len(scale) or len(value) != len(scale) or not _finite(*old, *value):
            return False
        if prop == "size_mm" and value[0] != old[0]:
            return False
        if any(abs(a - b) * k > 0.015 for a, b, k in zip(old, value, scale, strict=True)):
            return False
    return True


def _pinned_figure(a, base, **checks) -> bool:
    """再点一次时，位置已全写在图内的合格版面也可作为复核失败时的备选。"""
    keys = {(p.get("gid"), p.get("prop")) for p in base}
    return (
        ("figure", "size_mm") in keys
        and all((m.gid, "position") in keys for m in a.mains)
        and all((lab.gid, "pos_frac") in keys for lab in a.labels)
        and not quicklayoutfig.check(a, label_grid=True, **checks)
    )


#: 固定画布里某个子图（按面积开方）缩到原来的几分之几以下，就按放不下处理
KEEP_MIN_SCALE = 0.5


def _shrunk_away(original: dict | None, a: quicklayoutfig.Analysis, page: dict) -> bool:
    """固定画布里「排成了」但子图缩得看不清（手摆的色条占掉位置时，实测缩到约 14 mm）。

    原样按画布能容下的比例缩小后作参照，和组件自己「绘图区压到一半以下就放不下」的口径一致。"""
    before = quicklayoutfig.analyze(original or {})
    scale = min(1.0, page["w"] / before.size[0], page["h"] / before.size[1])
    now = {m.gid: m.plot for m in a.mains}
    for m in before.mains:
        x0, y0, x1, y1 = m.plot
        if m.gid not in now:
            continue
        u0, v0, u1, v1 = now[m.gid]
        was = (x1 - x0) * (y1 - y0) * scale * scale
        if was > 0 and (u1 - u0) * (v1 - v0) < was * KEEP_MIN_SCALE**2:
            return True
    return False


def _arrange_figure(
    panel: Panel,
    a: quicklayoutfig.Analysis,
    *,
    tw: float,
    padding: float,
    page: dict,
    profile: dict,
    label_pt: float,
    gap_mm: float,
    fix_spec: bool,
    canvas: str,
    fixed: list[dict] | None,
    outer_gap_mm: float,
    solver: Callable[[dict], dict] | None,
    inside: dict | None,
    started: float,
    taken: set[int] | None,
    flow_trial: layoutflow.Trial | None,
    match_axis_text: bool = False,
    flow_compare: bool = False,
) -> dict:
    """从已经渲好的原图尝试指定宽度。首轮改图幅，后续轮按渲染验收。"""
    solo = len(a.mains) == 1
    modern = not panel.legacy  # 旧组件：下面新增的提示、复核与调整一律不做
    had = inside["had"] if inside else _clashes(panel.manifest)
    original = panel.pristine = panel.manifest
    # 原图里字形真的相压的那些（布局框擦到不算）。趁还没缩图时量，SVG 与清单对得上。
    real = _new_overlaps(panel, {}) if modern and had and not inside else set()
    # tight_layout / constrained_layout 会随字号重新布置主轴，参考比例应来自缩放前。
    # 已定框的组图也要给原始宽高。外框、顺序和分组照当前图走，
    # 否则等比例图旁的普通轴每点一次就以上次变形后的尺寸为基准。
    script_boxes = _script_boxes(panel, tw) if modern else {}
    source_plots = _source_axes(panel, a, _source_boxes(panel, tw)) if modern else {}
    may_flow = bool(flow_trial and not (inside or fixed or solo))
    demand = layoutdemand.Demand()
    if modern and not solo:
        mains = _main_axes(original)
        demand = (
            layoutdemand.measure(original, mains, spacing=True, comparing=True)
            if flow_compare and may_flow
            else layoutdemand.measure(original, mains)
        )
    needs = demand.axes
    peers = (
        layoutpeers.identify(a, original, source_plots, demand) if flow_compare and may_flow else ()
    )
    flow = (
        layoutflow.source(
            a,
            original,
            script_boxes,
            source_plots,
            demand.comparison if peers else needs,
            flexible=bool(demand.spacing or peers),
            peers=peers,
        )
        if may_flow and (needs or peers)
        else None
    )
    if flow and peers:
        needs = flow.needs
    # 组图也要看当前期刊的物理图高上限。上次自动缩过的画布高度不能充当上限。
    height_limit = (
        _page_height_limit(profile, tw)
        if needs
        and canvas == "fit"
        and (any(m.equal for m in a.mains) or (flow and (demand.spacing or peers)))
        else None
    )
    fitted = {}
    if (
        solo
        and a.mains[0].projected
        and not had
        and abs(tw - a.size[0]) <= WIDTH_TOL_MM
        and (canvas == "fit" or abs(a.size[1] - page["h"]) <= WIDTH_TOL_MM)
        and any(p.get("gid") == a.mains[0].gid and p.get("prop") == "position" for p in panel.base)
    ):
        fitted[a.mains[0].gid] = a.mains[0].plot[2] - a.mains[0].plot[0]
    downscaled = _downscale(panel, tw)
    combine_ticks = (
        modern and fix_spec and match_axis_text and not inside and not solo and bool(had)
    )
    if modern and had and not inside and not solo and not combine_ticks:
        had = _untangle_ticks(panel, had)
    if downscaled or panel.manifest is not original:
        a = quicklayoutfig.analyze(panel.manifest or {})
    main_set = {m.gid for m in a.mains}
    # 原来的列组只认一次。旧组件不认 `col_class` 时，列数相同就逐列对齐，验收也照旧。
    original_classes = quicklayoutfig.column_classes(a, script_boxes)
    opposed = quicklayoutfig.opposing_columns(a, source_plots, needs)
    if flow and peers and flow.labels == "canvas":
        opposed = None
    classes = opposed or original_classes
    subrows = quicklayoutfig.find_subrows(a.mains) if modern else []
    min_width: dict[str, float] = {}
    min_height: dict[str, float] = {}
    if modern and had and not inside and not solo:
        # 原图已撞上的横刻度不触发 fresh。仍可用实测宽度帮助首轮分列。
        conflicts = [
            g
            for k, g in had
            if k == interference.CHECK_TEXT_OVERLAP and len(g) == 2 and (k, g) in real
        ]
        if conflicts:
            min_width.update(quicklayoutfig.tick_minimums(a, panel.manifest or {}, conflicts))
    projections: dict[str, float] = {}
    projection_tries: dict[str, int] = {}
    label_mode = a.label_mode
    spec_changed: set[str] = set()
    bad: list[dict] = []
    canvas_rects: list[list[float]] = []
    canvas_xy: list[list[float]] = []
    varied = False
    last_failure = None
    accepted = None

    def view_kept() -> bool:
        """当前这一帧的轴限与原稿一致；标题收紧过的按收紧后的预期核对。"""
        end = panel.manifest or {}
        if title_padding:
            return title_padding.view == title_view and title_padding.matches(end)
        return layoutframe.data_view(end) == title_view

    projection_growth = False
    clearance: dict[str, list[float]] = {}
    title_padding = None
    title_view = None
    if (
        label_mode == "attached"
        and not inside
        and not subrows
        and needs.keys() == main_set
        and any(v >= 4 for v in needs.values())
        and any(v <= 2 for v in needs.values())
    ):
        title_view = layoutframe.data_view(panel.manifest or {})
    verify_titles = False
    released = False
    refinements = 0
    lw, lh = layoutframe.label_size(label_pt)
    no_labels = solo or label_mode == "attached" or (inside and label_mode == "canvas")
    sent_mode = "none" if no_labels else label_mode
    if (
        modern
        and a.numbering
        and panel.base
        and not (inside or had or fix_spec or downscaled)
        and abs(a.size[0] - tw) <= WIDTH_TOL_MM
        and (canvas == "fit" or abs(a.size[1] - page["h"]) <= WIDTH_TOL_MM)
        and _pinned_figure(
            a, panel.base, gap=gap_mm, padding=padding, classes=classes, subrows=subrows
        )
    ):
        accepted = (list(panel.base), [])
    if sent_mode != "canvas":
        lh = 0.0
    for rnd in range(1, MAX_ROUNDS + 1):
        if opposed and (min_width or min_height):
            # 实测刻度拥挤后不再按疏密拆列。退回原列组，让同一列的其他行
            # 一起为刻度留量；验收也不再要求参照图比相邻的重点图窄。
            classes, opposed = original_classes, None
        refs = {m.gid: f"e{i + 1}" for i, m in enumerate(a.mains)}
        lab_refs = {lab.gid: f"l{i + 1}" for i, lab in enumerate(a.labels)}
        groups = {g: i for i, g in enumerate(dict.fromkeys(a.group_of[m.gid] for m in a.mains))}
        w0, h0 = a.size
        # 子图标签那条带（总标题要摞在它上面）：画布上加的按字号算，挪脚本里的按最高那个
        band = quicklayoutfig.LABEL_PAD_MM + (
            lh
            if label_mode == "canvas"
            else max((lab.rect[3] - lab.rect[1] for lab in a.labels), default=0.0)
        )
        if solo or label_mode == "attached":
            band = 0.0
        payload = {
            "round": rnd,
            **({"baseline": True} if panel.legacy else {}),
            # 任何情况都不换位：组件只对齐尺寸
            "keep_order": True,
            "figure": {"size_mm": [round(w0, 4), round(h0, 4)]},
            "target": {
                "width_mm": tw,
                "gap_mm": float(gap_mm),
                "padding_mm": padding,
                **({"frame_mm": inside["frame"]} if inside else {}),
            },
            "arrange": {
                "canvas": canvas,
                "page_h": float(page["h"]),
                **({"height_limit_mm": height_limit} if height_limit is not None else {}),
                **({"solo": True} if solo else {}),
            },
            "label": {
                "mode": sent_mode,
                "pt": float(label_pt),
                "items": [
                    {
                        "ref": lab_refs[lab.gid],
                        "group": groups[lab.group],
                        "w_mm": round(lab.rect[2] - lab.rect[0], 4),
                        "h_mm": round(lab.rect[3] - lab.rect[1], 4),
                    }
                    for lab in a.labels
                ],
            },
            "axes": quicklayoutfig.solver_input(a, refs, band, classes, clearance),
            # 认不出归属的图级元素（含认不出的疑似标签）：只给外框比例与短号，不给文字（ADR 0198 §三）；
            # 旧组件不认这个字段 = 不绕，结果照样由下面的验收判
            "obstacles": [
                {
                    "ref": f"o{i + 1}",
                    **({"side": a.edge_legends[gid]} if gid in a.edge_legends else {}),
                    "bbox": [
                        round(r[0] / w0, 6),
                        round(r[1] / h0, 6),
                        round((r[2] - r[0]) / w0, 6),
                        round((r[3] - r[1]) / h0, 6),
                    ],
                }
                for i, (gid, r) in enumerate(a.obstacles)
            ],
        }
        if subrows:
            payload["subrows"] = [[refs[g] for g in group] for group in subrows]
        titles = (
            layouttitles.measure(
                a,
                panel.manifest or {},
                gap_mm,
                padding,
                flow.rows if flow else None,
                paired=bool(flow and (peers and layoutpeers.columns(a.mains, layoutflow.TOL_MM))),
                flexible=bool(flow and (demand.spacing or peers)),
            )
            if title_view
            else None
        )
        near = ()
        if flow and not (opposed or subrows) and (sent_mode == "canvas" or titles):
            payload["flow_rows"] = flow.request(refs)
            if peers:
                payload["compare_groups"] = [[refs[g] for g in group] for group in peers]
                # 组件只在明确收到 false 时换位
        spans = (
            layoutflow.centered_spans(a, panel.manifest or {})
            if "flow_rows" in payload and (demand.spacing or peers)
            else {}
        )
        for ax, m in zip(payload["axes"], a.mains, strict=True):
            if m.gid in spans:
                ax["centered_span_mm"] = spans[m.gid]
            if titles:
                ax["left_title_mm"] = titles.bounds[m.gid]
            if m.gid in source_plots:
                ax["source_plot_mm"] = source_plots[m.gid]
            if m.gid in needs:
                ax["detail_level"] = needs[m.gid]
            if (
                "compare_groups" in payload
                and sent_mode == "canvas"
                and m.gid in demand.patterns
                and not any(m.gid in family for family in near)
                and any(len(g) > 2 and m.gid in g for g in peers)
            ):
                ax["comparison_profile"] = list(demand.patterns[m.gid])
            if "flow_rows" in payload and m.gid in demand.spacing:
                ax["readouts"] = list(demand.readouts[m.gid])
                ax["trace_spacing"] = list(demand.spacing[m.gid])
            if m.gid in min_width:
                ax["min_width_mm"] = min_width[m.gid]
            if m.gid in min_height:
                ax["min_height_mm"] = min_height[m.gid]
            if m.gid in projections:
                ax["projection_max_mm"] = projections[m.gid]
        result = _ask_figure(solver, payload)
        flowing = result.get("flow_layout") is True
        matched = result.get("matched_flow") is True
        column_flow = result.get("column_flow") is True
        if column_flow and not matched:
            raise QuickLayoutError("invalid_plan", "unexpected column flow")
        if matched and (not flowing or not payload.get("compare_groups")):
            raise QuickLayoutError("invalid_plan", "unexpected comparison groups")
        if result.get("paired_flow") is True:  # 邻图换位：任何情况都不接受
            raise QuickLayoutError("invalid_plan", "unexpected paired flow")
        if flowing:
            if not flow_trial or not flow or "flow_rows" not in payload:
                raise QuickLayoutError("invalid_plan", "unexpected flow")
            flow_trial.source = flow
        elif flow_trial and flow_trial.source:
            # 后一轮如果不再识别原分组，不能把中间稿交给普通排版继续放大。
            if accepted is not None:
                break
            raise QuickLayoutError("not_converged", "flow_lost")
        if inside and not result.get("error") and result.get("frame") is not True:
            # 旧组件不认「四边停在哪」：照它排会挪动外层已对齐的位置，反复点会越排越高
            raise QuickLayoutError("unavailable", "frame_unsupported")
        if result.get("error") in ("page_too_small", "figure_obstacle"):
            if accepted is not None:
                break
            raise QuickLayoutError(result["error"])
        # 求解器说个别标签为了绕开障碍物偏移不同：只放宽「标签偏移一致」这一条，重叠照样判
        varied = any(
            isinstance(n, dict) and n.get("code") == "label_offset_varied"
            for n in result.get("notes") or []
        )
        plan_ops = _figure_ops(
            result.get("ops"),
            {v: k for k, v in refs.items()},
            {v: k for k, v in lab_refs.items()},
        )
        if (solo or label_mode == "attached") and (plan_ops["canvas"] or plan_ops["moves"]):
            raise QuickLayoutError("invalid_plan", "unexpected label on a numbered or single plot")
        if flowing and sent_mode == "canvas" and len(plan_ops["canvas"]) != len(main_set):
            raise QuickLayoutError("invalid_plan", "missing flow label")
        nw, nh = plan_ops["size"]
        patches = _upsert(list(panel.patches), "figure", "size_mm", [nw, nh])
        if not modern and rnd == 1 and fix_spec:
            # 旧组件：第 1 轮只定图幅就按规范修，轴位置从第 2 轮起写
            panel.patches = patches
            before = {(x.get("gid"), x.get("prop")): x.get("value") for x in panel.patches}
            _spec_fix(panel, profile)
            for x in panel.patches:
                k = (x.get("gid"), x.get("prop"))
                if k not in before or before[k] != x.get("value"):
                    spec_changed.add(SPEC_CATEGORY.get(str(x.get("prop"))) or "other")
            _render(panel, panel.patches)
            a = quicklayoutfig.analyze(panel.manifest or {})
            if {m.gid for m in a.mains} != main_set:
                raise QuickLayoutError("not_converged", "axes changed")
            continue
        new_plot = {
            gid: [x * nw, y * nh, (x + w) * nw, (y + h) * nh]
            for gid, (x, y, w, h) in plan_ops["pos"].items()
        }
        bar_before = layoutframe.bar_margins(a) if modern and solo and canvas == "keep" else ()
        follow_axes, follow_texts = quicklayoutfig.follow(a, new_plot, band)
        # 拖过的 inset（有 position 覆盖，locator 已脱开）不会自己跟宿主走：按宿主的同一仿射写新 position；
        # 没拖过的由 locator 跟着宿主走，不写（写了反而把 locator 脱开）
        by_main = {m.gid: m for m in a.mains}
        dragged = {x.get("gid") for x in patches if x.get("prop") == "position"}
        for gid, r, host in a.insets:
            if gid in dragged:
                follow_axes[gid] = quicklayoutfig.map_inset(r, by_main[host].plot, new_plot[host])
        for gid, r in {**new_plot, **follow_axes}.items():
            patches = _upsert(patches, gid, "position", quicklayoutfig.position_value(r, (nw, nh)))
        by_shared = {s.gid: s for s in a.shared}
        for gid, r in follow_texts:
            s = by_shared[gid]
            patches = _upsert(
                patches,
                gid,
                "pos_frac",
                quicklayoutfig.anchor_for(s.rect, s.anchor, a.size, r, (nw, nh)),
            )
        by_label = {lab.gid: lab for lab in a.labels}
        for gid, (x, y) in plan_ops["moves"].items():
            lab = by_label[gid]
            r = [x, y, x + lab.rect[2] - lab.rect[0], y + lab.rect[3] - lab.rect[1]]
            patches = _upsert(
                patches,
                gid,
                "pos_frac",
                quicklayoutfig.anchor_for(lab.rect, lab.anchor, a.size, r, (nw, nh)),
            )
        measured_titles = titles if result.get("title_bounds") is True else None
        verify_titles = verify_titles or measured_titles is not None
        if modern and rnd == 1 and fix_spec:
            # 按候选图幅和落位一起试规范。只缩图幅会让原来的轴和色条挤到一起，
            # 把暂时的冲突算到字号头上，还会逐条反复试。修完按新字宽重新排、重新验收。
            panel.patches = patches
            before = {(x.get("gid"), x.get("prop")): x.get("value") for x in panel.patches}
            # 单稿组图的协调也和规范修正共用试画。外层组稿已处理过的稿件不再投票。
            targets = (
                _match_axis_fonts([panel], profile, after_downscale=True).get(panel.key, {})
                if match_axis_text and not solo and not inside
                else {}
            )
            if combine_ticks:
                had = _untangle_ticks(panel, had, spec=(profile, targets))
            else:
                _spec_with_fonts(panel, profile, targets, had)
            # 原稿上的大字可能让拐角重叠超过可安全避让的范围。按规范修正和
            # 协调字号后重新量一次，仍在第 2 轮用调整后的真实边距定图幅。
            if had and not inside and not solo:
                had = _untangle_ticks(panel, had)
            if flowing and layoutframe.data_view(panel.manifest or {}) != flow.view:
                raise QuickLayoutError("not_converged", "axis_view")
            if verify_titles and layoutframe.data_view(panel.manifest or {}) != title_view:
                raise QuickLayoutError("not_converged", "axis_view")
            for x in panel.patches:
                k = (x.get("gid"), x.get("prop"))
                if k not in before or before[k] != x.get("value"):
                    spec_changed.add(SPEC_CATEGORY.get(str(x.get("prop"))) or "other")
            a = quicklayoutfig.analyze(panel.manifest or {})
            if {m.gid for m in a.mains} != main_set:
                raise QuickLayoutError("not_converged", "axes changed")
            continue
        if solo and _same_placement(panel.base, patches, (nw, nh)):
            patches = list(panel.base)
        # 首次验收前，原始帧或规范修正刚画过的帧仍在同一会话里。覆盖完全一致时
        # 直接量这一帧。后续重试及外层传来的图一律重画，碰撞与边距仍逐项验收。
        first_check = rnd == (2 if fix_spec else 1)
        if (
            measured_titles is not None
            and not title_padding
            and accepted is None
            and measured_titles.preferred > tw - BOX_STABLE_MM
            and measured_titles.tight_minimum <= tw
        ):
            title_padding = layoutframe.label_padding(
                panel.manifest or {}, patches, horizontal=True, vertical=False
            )
            if title_padding:
                patches = title_padding.apply(patches)
                clearance.clear()
        if not modern or inside or not first_check or patches != panel.patches:
            panel.patches = patches
            _render(panel, panel.patches)
        if verify_titles:
            # 原稿的轴限始终是核对基准。首轮规范修正、后几轮挪动和标题
            # 收紧均可能触发重画，不能改用中途某一帧的轴限。
            if not view_kept():
                if accepted is not None:
                    break
                raise QuickLayoutError("not_converged", "axis_view")
        a = quicklayoutfig.analyze(panel.manifest or {})
        fresh = _new_overlaps(panel, had)
        if fresh and legend_issues(panel.manifest) and _fix_legends(panel):
            # 图例换了位置，占位变了：按新的占位再量（不合格就再排一轮）
            a = quicklayoutfig.analyze(panel.manifest or {})
            fresh = _new_overlaps(panel, had)
        if _lift_bar_labels(panel, had):
            a = quicklayoutfig.analyze(panel.manifest or {})
            fresh = _new_overlaps(panel, had)
        if modern and _clear_tick_corners(panel, fresh):
            a = quicklayoutfig.analyze(panel.manifest or {})
            fresh = _new_overlaps(panel, had)
        if {m.gid for m in a.mains} != main_set or a.label_mode != label_mode:
            if accepted is not None:
                break
            raise QuickLayoutError("not_converged", "axes changed")
        canvas_xy = plan_ops["canvas"] if sent_mode == "canvas" else []
        canvas_xy = quicklayoutfig.drop_labels_on(
            canvas_xy, a, quicklayoutfig.legend_only(panel.manifest or {}, a)
        )
        canvas_rects = [[x, y, x + lw, y + lh] for x, y in canvas_xy]
        checked_classes = classes if result.get("col_class") is True else None
        if flowing:
            checked_classes = flow.measure(
                a, panel.manifest or {}, matched=matched, columns=column_flow
            )
            if checked_classes is None or (
                height_limit and a.size[1] > height_limit + WIDTH_TOL_MM
            ):
                # 复核没通过不等于排不下：前一轮验收过的分栏还在，退回那一份
                if accepted is not None:
                    break
                raise QuickLayoutError("not_converged", "flow_geometry")
        if (
            matched
            and not column_flow
            and sent_mode == "canvas"
            and not layoutflow.labels_match(
                [[m for c in r for m in c] for r in quicklayoutfig.layout_of(a.mains)], canvas_xy
            )
        ):
            raise QuickLayoutError("not_converged", "flow_order")
        tiers = layoutpeers.columns(a.mains, layoutflow.TOL_MM) if column_flow else None
        if tiers and sent_mode == "canvas" and not layoutflow.labels_match(tiers, canvas_xy):
            if accepted is not None:
                break
            raise QuickLayoutError("not_converged", "flow_numbering")
        bad = quicklayoutfig.check(
            a,
            gap=float(gap_mm),
            padding=padding,
            canvas_labels=canvas_rects,
            uniform_labels=not varied,
            classes=checked_classes,
            opposed=bool(opposed),
            label_grid=result.get("label_grid") is True,
            subrows=subrows if result.get("subrows") is True else None,
            tiers=tiers,
        )
        # 图铺满页宽：图幅宽 = 目标宽度（保持画布时 = 画布宽），不信求解器自己的
        if abs(a.size[0] - tw) > WIDTH_TOL_MM:
            bad.append({"metric": "width", "mm": round(a.size[0], 3)})
        # 原图没有、排完才出现的重叠 = 排坏了（原图本来就有的不算在排版头上）
        if fresh:
            bad.append({"metric": "clash", "count": len(fresh)})
            pairs = [g for k, g in fresh if k == interference.CHECK_TEXT_OVERLAP and len(g) == 2]
            if modern and pairs and result.get("col_class") is True:
                for vertical, required in ((False, min_width), (True, min_height)):
                    if vertical and canvas == "keep":
                        continue
                    for gid, length in quicklayoutfig.tick_minimums(
                        a, panel.manifest or {}, pairs, vertical=vertical
                    ).items():
                        required[gid] = max(required.get(gid, 0.0), length)
            readable = (
                {g: m.plot[2] - m.plot[0] for g, m in by_main.items() if m.projected}
                if accepted is not None and not projections
                else {}
            )
            suggestions = (
                quicklayoutfig.projection_widths(
                    a, pairs, projection_tries, readable=readable, fitted=fitted
                )
                if modern
                else {}
            )
            if (
                suggestions
                and solo
                and not projection_growth
                and not projection_tries
                and accepted is None
            ):
                # 投影放大时数字可能收进坐标框，新的实际宽度已能多容下一个刻度。
                # 先按新外沿试一次，再考虑往回缩。
                m = a.mains[0]
                old = by_main[m.gid]
                before = old.ink[2] - old.ink[0] - (old.plot[2] - old.plot[0])
                after = m.ink[2] - m.ink[0] - (m.plot[2] - m.plot[0])
                if before - after > 0.2 and rnd < MAX_ROUNDS:
                    projection_growth = True
                    continue
            for gid, width in suggestions.items():
                projections[gid] = width
                projection_tries[gid] = 1 + projection_tries.get(gid, 0)
            if suggestions and readable and rnd < MAX_ROUNDS:
                continue
        # 至少两轮未通过才合并文字外沿，避免保留缩放前过大的原始边距。
        reserve = (
            modern
            and not solo
            and accepted is None
            and last_failure is not None
            and any(b["metric"] in ("gap", "edge") for b in bad)
        )
        shifted = (
            # 外层只量整张组图的框，看不出内部两根轴之间的文字变宽。
            # 内框第一次通过时最多复核一次，额外试排失败就退回这一份。
            modern
            and (not inside or (not bad and not refinements))
            and result.get("col_class") is True
            and quicklayoutfig.ink_shifted(a, by_main, clearance if reserve else None)
        )
        if bar_before and result.get("col_class") is True:
            # 固定页上的等比图可能因为色条刻度换档而改变居中位置。复用同一
            # 复核预算，第二次实测仍不合格时照旧恢复到上次通过的覆盖。
            bar_after = layoutframe.bar_margins(a)
            if bar_after:
                shifted |= any(
                    abs(x - y) > BOX_STABLE_MM for x, y in zip(bar_before, bar_after, strict=True)
                )
        if not bad:
            # 为摆脱两档刻度振荡而多留的空隙不写回文件。第一次通过后用当前
            # 文字再试一次，避免下次点击又换版。与普通复核共用预算和回退。
            if (
                modern
                and clearance
                and sent_mode == "canvas"
                and not refinements
                and not varied
                and rnd + 2 <= MAX_ROUNDS
                and quicklayoutfig.has_spare_clearance(a, clearance, band)
            ):
                clearance.clear()
                shifted = released = True
            # 自动刻度换了精度时，轴仍可能通过验收，序号却按上一次量到的字宽落位。
            # 只在外沿确实发生变化时多核一轮。
            # 第一次修正有时会触发另一个轴换档。最多复核两次，保留最近一次合格的候选。
            if shifted and not varied and refinements < 2 and rnd < MAX_ROUNDS:
                refinements += 1
                accepted = (list(panel.patches), canvas_xy)
                continue
            # 单图排好后若仅剩原稿角上的一对数字重叠，尝试多留一点间距。
            # 保留已经验收的结果，只有重排后完全消除碰撞且仍通过验收才采用。
            if (
                solo
                and had
                and rnd < MAX_ROUNDS
                and not a.mains[0].projected
                and not any(pt.get("prop") == "tick_label_pad" for pt in panel.patches)
            ):
                candidate = list(panel.patches)
                remaining = _clashes(panel.manifest)
                if len(remaining) == 1 and _clear_tick_corners(panel, set(remaining)):
                    accepted = (candidate, canvas_xy)
                    had = {}
                    a = quicklayoutfig.analyze(panel.manifest or {})
                    continue
            accepted = None
            break
        if accepted is not None:
            # 复核时自动刻度换档，实测宽度变了才有必要用新外沿修正一次。
            # 再失败仍回到已通过的候选，绝不放宽间距或越界验收。
            if (
                shifted
                and refinements < 2
                and rnd < MAX_ROUNDS
                and any(
                    b["metric"] in ("gap", "edge") or (released and b["metric"] == "overlap")
                    for b in bad
                )
            ):
                refinements += 1
                continue
            break
        # 连续两轮输入、计划、实际覆盖和验收反馈完全一样才停。仍有进展的慢收敛图跑满轮数。
        # 首轮会改图幅或规范，跟后续轮的职责不同。停在失败上仍按原判据报错。
        if modern and rnd > 1:
            failure = (payload | {"round": 0}, plan_ops, panel.patches, bad, fresh)
            if failure == last_failure:
                break
            last_failure = failure
    if accepted is not None:
        # 复核没得到更好的可用解，保留已验收的图、画布序号以及对应的热态。
        patches, canvas_xy = accepted
        if patches != panel.patches:
            panel.patches = patches
            _render(panel, patches)
        reflowed = flow_trial.source if flow_trial else None
        if (verify_titles and not view_kept()) or (
            reflowed and layoutframe.data_view(panel.manifest or {}) != reflowed.view
        ):
            raise QuickLayoutError("not_converged", "axis_view")
        a = quicklayoutfig.analyze(panel.manifest or {})
        bad, varied = [], False
    LOG.info("图内排版 总 %.2fs：%s", time.perf_counter() - started, bad or "ok")
    if modern and canvas == "keep" and not inside and not bad and _shrunk_away(original, a, page):
        raise QuickLayoutError("page_too_small", "shrunk")
    if bad:
        code = "figure_obstacle" if any(b["metric"] == "obstacle" for b in bad) else "not_converged"
        if [b["metric"] for b in bad] == ["clash"] and legend_issues(panel.manifest):
            raise QuickLayoutError(code, "legend_overlap", (panel.key,), why="legend_overlap")
        if modern and canvas == "keep" and not inside and code == "not_converged":
            raise QuickLayoutError("page_too_small", ",".join(sorted({b["metric"] for b in bad})))
        raise QuickLayoutError(code, ",".join(sorted({b["metric"] for b in bad})))
    w, h = a.size
    # 图铺满页宽（缩放 = 1）：画布上的框与图幅等大，先试页面左上角；与范围里固定不动的盒子（位图、旋转 / 锁定的图）
    # 重叠就放到它们并集的下方（空一个图间距）。任何情况都不许静默盖住它们
    boxes = [[float(v) for v in f["box"]] for f in fixed or []]

    def hits(b: list[float]) -> bool:
        return any(
            b[0] < f[0] + f[2] and f[0] < b[0] + b[2] and b[1] < f[1] + f[3] and f[1] < b[1] + b[3]
            for f in boxes
        )

    box = [0.0, 0.0, w, h]
    if hits(box):
        box = [0.0, max(f[1] + f[3] for f in boxes) + float(outer_gap_mm), w, h]
    if hits(box):
        raise QuickLayoutError("figure_obstacle", "fixed boxes")
    # 保持画布：图（连同落位）必须在画布里，超出 = 放不下，不让导出把底部裁掉
    if canvas == "keep" and (
        box[3] > float(page["h"]) + WIDTH_TOL_MM
        or box[1] + box[3] > float(page["h"]) + WIDTH_TOL_MM
    ):
        raise QuickLayoutError("page_too_small")
    panel.box = box
    crossings = _clear_notes(panel) if modern and not inside else set()
    bx, by = box[0], box[1]
    # 画布上新加的序号跳过别的图已用的字母；脚本自带的不改（只整理这一张，不动它的编号）
    first = _free_block(0, len(canvas_xy), taken) if taken and canvas_xy else 0
    numbered = 0 < first <= quicklayoutfig.MAX_LETTERS - len(canvas_xy)
    # 等比例轴（示意图、imshow）只参与排位、不计轴线对齐：图内排版里常见（实例里上面那排示意图），不另说
    notes = [] if solo else [{"code": "in_figure", "ref": panel.key}]
    if modern and not inside and (crossings or _new_overlaps(panel, {})):
        notes.append({"code": CROWDED, "ref": panel.key})
    if varied:
        notes.append({"code": "label_offset_varied", "ref": panel.key})
    if panel.specfix_ok is False:
        notes.append({"code": "spec_not_fixed", "ref": panel.key})
    # 页面跟着内容：包住排好的图与固定盒子。
    page_out = (
        {"w": round(float(page["w"]), 3), "h": round(float(page["h"]), 3)}
        if canvas == "keep"
        else {
            "w": round(max([w] + [f[0] + f[2] for f in boxes]), 3),
            "h": round(max([by + h] + [f[1] + f[3] for f in boxes]), 3),
        }
    )
    return {
        "ok": True,
        "mode": "figure",
        "page": page_out,
        **_height_advice(page_out, profile, canvas),
        **(_small_plot_advice([panel]) if not inside else {}),
        "panels": [
            {"key": panel.key, "patches": panel.patches, "box": [round(v, 3) for v in panel.box]}
        ],
        "labels": [
            {
                "key": panel.key,
                "x": round(bx + x, 3),
                "y": round(by + y, 3),
                **({"index": first + i} if numbered else {}),
            }
            for i, (x, y) in enumerate(canvas_xy)
        ],
        "notes": notes,
        "grid": None,
        "spec_changes": sorted(spec_changed),
        "unchanged": _looks_same(panel, original),
    }
