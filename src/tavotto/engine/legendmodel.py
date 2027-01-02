"""图例（legend）族：loc 预设与位置模型、条目模型（稳定序号 / 源对象绑定 / 隐藏 / 重排）、
示意线读写、重建与重建后的接回，以及 `apply` 每轮末尾的同步。

2026-09-18 审计任务书 PR D 第二步的第四刀（`docs/architecture/figstate-dependencies.md` 的顺序：
spine → tick → colorbar → **legend**），从 `overrides.py` 按 artist family 切出来。只依赖标准库 +
matplotlib + 基座 `pathgeom`（`frac_to_display`）：不 import `overrides`，也不 import `manifest`——
`overrides.HANDLERS` 只登记这里导出的 getter / setter（`HANDLERS_BASIC` / `HANDLERS_LAYOUT` 按原位置
展开进去，顺序一个字节不变），撤销登记走 `RESTORE`，`legend_text` 那组镜像登记仍由 overrides 接线
（它是分发层的事）。正文逐字未改。

与 `overrides.FigState` 的关系是**协议**而不是 import（`RebuildState`）：重建后把新文字对象接回
`.index` / `.elements`，并按 `.applied` 用 `.reapply(artist, prop, value)` 重放已应用的 override——
分发（HANDLERS 查表）留在 overrides，族模块只提要求。
"""

from __future__ import annotations

import copy
import inspect
import math
import re
import sys
from collections import Counter
from typing import Protocol

import matplotlib.colors as mcolors
import numpy as np
from matplotlib.artist import Artist
from matplotlib.axes import Axes
from matplotlib.collections import Collection, LineCollection, PathCollection
from matplotlib.legend import Legend
from matplotlib.legend_handler import HandlerBase
from matplotlib.lines import Line2D
from matplotlib.offsetbox import HPacker, TextArea, VPacker
from matplotlib.patches import BoxStyle, Patch, Rectangle
from matplotlib.text import Text
from matplotlib.transforms import Affine2D, Bbox

import pathgeom
from axestraversal import ordered_axes


class RebuildState(Protocol):
    """图例族对 `overrides.FigState` 的全部要求——族模块不 import 它。"""

    fig: object
    index: dict
    elements: list
    applied: dict
    index_generation: int

    def reapply(self, artist, prop: str, value) -> None: ...


def _set_legend_fontsize(leg, value, state) -> None:
    """图例字号，**matplotlib 原生语义**（2026-09-25 用户拍板）：标量 = `ax.legend(fontsize=v)`。

    matplotlib 的图例盒里，边距 / 行距 / 示意线长 / 线字间距 / 列距与行高下限都以
    `Legend._fontsize` 为单位（构建期乘进去）。只改每条文字的字号的话，字变了、
    框的其余部分原样——拖角缩放图例时倍数与成图对不上、松手回弹（#575）。所以标量
    改的是 `_fontsize` 本身，再 `rebuild_legend` 重排整个盒；那几条间距仍是各自的
    override（「以字号为单位」的倍数），可以单独再调。标题字号不跟：原生
    `legend(fontsize=…)` 也不动标题（它归 `title_fontsize`）。

    序列那一支是给**撤销**用的：`originals` 里存的就是 getter 回的那份逐条列表，
    还原 = 盒按**脚本原样**的 `_fontsize` 重排 + 文字逐条放回（多余的忽略、缺的沿用
    最后一个）。脚本原样在第一次改动之前记在图例上（`_mm_script_fontsize`）——
    只把逐条字号写回去的话，框会停在改过的尺寸上，撤销不回来。
    """
    script = getattr(leg, "_mm_script_fontsize", None)
    if script is None:
        script = leg._mm_script_fontsize = float(leg._fontsize)  # noqa: SLF001
    if isinstance(value, (list, tuple)):
        if not value:
            return
        base, sizes = script, [float(v) for v in value]
    else:
        base, sizes = float(value), [float(value)]
    if base != leg._fontsize:  # noqa: SLF001
        # prop 可能是脚本传进来的那个 FontProperties 对象——拷一份再改，不碰脚本的
        leg.prop = leg.prop.copy()
        leg.prop.set_size(base)
        leg._fontsize = leg.prop.get_size_in_points()  # noqa: SLF001
        rebuild_legend(leg, state)
    # 重建把文字的样子从旧对象搬了过来、并重放了单条字号的 override；这里覆盖整组
    # （广播先于窄的，见 ALIAS_GROUPS）。**连隐藏着的项一起**：放出来时重建从它抄样子，
    # 只改显示着的那几条的话，放出来的那项是旧字号，而整组 override 值没变不重放——
    # 热态混着两种字号，全新重放全是新字号（#579 Codex P1）
    for i, t in enumerate(legend_entry_texts(leg)):
        t.set_fontsize(sizes[min(i, len(sizes) - 1)])


_set_legend_fontsize._needs_state = True  # noqa: SLF001


def legend_entry_texts(leg) -> list:
    """图例的**全部**项的 Text，按原始序号（重排 / 隐藏都不改顺序）。

    `leg.get_texts()` 只含显示着的、按显示顺序——拿它当 getter 的话，重排或隐藏之后
    撤销就逐条对不上。没有条目模型（没登记的图例）时退回它。
    """
    model = legend_entries(leg)
    return list(model.texts) if model is not None else list(leg.get_texts())


# ---------------------------------------------------------------------------
# 图例：loc 预设、条目模型（稳定序号 / 源对象绑定 / 隐藏 / 重排）与重建
# ---------------------------------------------------------------------------
_LEGEND_LOCS = [
    "best",
    "upper right",
    "upper left",
    "lower left",
    "lower right",
    "right",
    "center left",
    "center right",
    "lower center",
    "upper center",
    "center",
]


# ---------------------------------------------------------------------------
# 图例位置模型（2026-09-07，ADR 0034 修订：外侧锚点）
#
# 「图例摆在哪」有三条 prop，它们改的是**同一件事**：
#
#   loc         预设档位（九宫格 + best），matplotlib 的 `Legend.set_loc`
#   loc_frac    画布上拖出来的绝对位置（figure 分数，见 `_FRAC_ANCHORED`）
#   loc_anchor  锚点 `bbox_to_anchor`（父容器分数坐标）——把图例放到子图**外面**
#
# 三条各自当独立 setter 的话它们会互相盖写：`set_loc` 之前必须清锚框
# （否则 loc 被解释成相对锚框的位置，图例乱飞），而设锚框又不能动 loc。
# 于是**谁先谁后就是两张图**——而应用顺序在同一档里就是 patch 列表序，
# 热会话的增量应用与冷启动的全量重放会在这里分叉，写回自检报 divergence
# （运气不好时几何差在容差内，静默写出与用户所见不同的图）。
#
# 所以走边框 / 刻度那套路数：**三条 prop 各写自己的槽位，再整体重建**。
# 顺序从此不影响结果，撤销一条 = 那个槽位退回「未表态」（落回脚本原样），
# 而不是把当前推断出来的值钉死。
#
# 优先级（写在这里，不写在三个 setter 里）：
#   * 拖动过（loc_frac 在）→ 位置就是那个点，**锚框强制清掉**——拖动是绝对
#     定位，留着锚框的话那个点会被解释成相对锚框，图例飞出画面。
#   * 否则位置看 loc 槽、锚框看 anchor 槽；两个槽都空 = 脚本原样。
# 前端选预设时会把 loc_frac 那条 override 一起删掉（`setLegendPlacement`），
# 否则用户点了预设却看不见变化。
# ---------------------------------------------------------------------------

#: 「这个槽位没人表态」。**不能用 None 代替**：`loc_anchor` 的 `None` 是一个
#: 合法取值（「不要锚框，回到子图内侧」），与「没表态」（用脚本原样的锚框）
#: 是两个不同的答案——脚本自己写了 bbox_to_anchor 时两者画出来的图不一样。
_POS_UNSET = object()

_LEGEND_POS_SLOTS = ("loc", "loc_frac", "anchor")


def legend_pos_cfg(leg: Legend) -> dict:
    """取（必要时新建）一个图例的位置模型。

    `orig` 是**脚本原样**的 `(loc, 锚框)`——`_register_legend` 在 instrument
    时调一次，保证采的是任何 override 之前的样子。锚框存的是**原对象**：
    它多半是个 `TransformedBbox`，交给 `set_bbox_to_anchor` 会被再包一层
    变换，坐标当场爆炸，所以还原时只能直接放回属性。
    """
    cfg = getattr(leg, "_mm_pos_cfg", None)
    if cfg is None:
        cfg = {k: _POS_UNSET for k in _LEGEND_POS_SLOTS}
        cfg["orig"] = (leg._loc, leg._bbox_to_anchor)  # noqa: SLF001
        leg._mm_pos_cfg = cfg  # noqa: SLF001
    return cfg


def _legend_parent_transform(leg: Legend):
    """锚点坐标的参照系：Axes 图例是子图分数，figure 图例是图幅分数。

    与 `set_bbox_to_anchor(bbox, transform=None)` 的默认值（`BboxTransformTo`
    of `parent.bbox`）是同一个变换——`legend_anchor_state` 的同源判据就是拿它
    去比的。
    """
    parent = leg.parent  # Axes、Figure 或 SubFigure
    if isinstance(parent, Axes):
        return parent.transAxes
    # `transSubfigure` = 父容器自己的框：根图上它就是 `transFigure`；SubFigure 上 `transFigure`
    # 却是**根图**的变换，而图例的默认锚框是 SubFigure 自己的 bbox（拖动只走一半就是这么来的）
    return getattr(parent, "transSubfigure", parent.transFigure)


def apply_legend_pos_model(leg: Legend) -> None:
    """按 cfg **整体重建**图例的位置与锚框（优先级见本节顶部）。"""
    cfg = legend_pos_cfg(leg)
    orig_loc, orig_bbox = cfg["orig"]
    frac = cfg["loc_frac"]
    anchor = cfg["anchor"]

    if frac is not _POS_UNSET or anchor is None:
        leg.set_bbox_to_anchor(None)
    elif anchor is _POS_UNSET:
        leg._bbox_to_anchor = orig_bbox  # noqa: SLF001
    else:
        leg.set_bbox_to_anchor(
            (float(anchor[0]), float(anchor[1])), transform=_legend_parent_transform(leg)
        )

    if frac is not _POS_UNSET:
        fig = leg.get_figure()
        if hasattr(leg, "_tavotto_tab_rows"):
            # A text block can be anchored at its opposite edge. Round the
            # final draw coordinate on both paths so adding and subtracting
            # its height cannot straddle a glyph's SVG rounding boundary.
            frac = [round(float(v), 14) for v in frac]
        disp = pathgeom.frac_to_display(fig, float(frac[0]), float(frac[1]))
        leg.set_loc(tuple(_legend_parent_transform(leg).inverted().transform(disp)))
    elif cfg["loc"] is _POS_UNSET:
        leg.set_loc(orig_loc)
    else:
        leg.set_loc(str(cfg["loc"]))
    leg.stale = True


def put_legend_frac(leg: Legend, v) -> None:
    """布局引擎的 pin 层用（`overrides._pin_put_native` / `_pin_place`）：排版之前放回脚本
    原样（`v is None`）、排完再落回写下的点，各整体重建一次。图例的包围盒参与 constrained /
    tight 排版，拖出去之后按「拖过的」排，子图被挤开、跟着子图走的图例又被带走（ADR 0100
    排查实测 1.2–4.5 mm）。

    放回的是**整份位置模型**（loc / 锚点 / 拖动三个槽），不只是拖动那一槽：拖动在优先级上
    盖过另外两槽，只撤拖动就露出它们——先选「图外」预设再拖，排版按图外的边距预留，别的
    子图被挤开（Codex #681）。三槽原样暂存在模型上，落回时整份放回再写拖动的点；暂存只在
    头一次放回时取，放回之后没落回（排版半路抛）的话再放一次也不会拿「全空」盖掉它。
    """
    cfg = legend_pos_cfg(leg)
    if v is None:
        cfg.setdefault("pinned", {k: cfg[k] for k in _LEGEND_POS_SLOTS})
        for k in _LEGEND_POS_SLOTS:
            cfg[k] = _POS_UNSET
    else:
        cfg.update(cfg.pop("pinned", {}))
        cfg["loc_frac"] = v
    apply_legend_pos_model(leg)


def _mk_legend_pos_setter(slot: str):
    def setter(leg: Legend, v) -> None:
        legend_pos_cfg(leg)[slot] = v
        apply_legend_pos_model(leg)

    return setter


def _mk_legend_pos_restore(slot: str):
    """撤销一条位置 prop = 那个槽位**退回未表态**，整份模型重建一次。

    不是「把此刻推断出来的值钉死」：`loc` 撤掉之后该回到脚本原样的 loc，
    而不是回到「刚才那个锚点算出来的落位」。
    """

    def restore(leg: Legend, _orig) -> None:
        legend_pos_cfg(leg)[slot] = _POS_UNSET
        apply_legend_pos_model(leg)

    return restore


#: 锚点**表达不出来**的两种形状，各带一个 reason code（界面按 code 翻，
#: 出口 `web/src/components/inspector/UnsupportedProps.tsx`）。判不出就别判，
#: 把盲点写在明处——把一个 4 元组锚框显示成「没有锚点」是个语义错的精确值。
LEGEND_ANCHOR_UNSUPPORTED = ("legend_anchor_box", "legend_anchor_transform")


def _same_transform(a, b) -> bool:
    """两个变换在数值上是不是同一个（拿三个点量，不比对象身份）。"""
    pts = [(0.0, 0.0), (1.0, 1.0), (0.37, 0.62)]
    try:
        return bool(np.allclose(a.transform(pts), b.transform(pts), atol=1e-6))
    except Exception:  # noqa: BLE001 — 量不了就当不同源
        return False


def legend_anchor_state(leg: Legend) -> tuple[list[float] | None, str | None]:
    """`(锚点 [x, y] 或 None, 表达不出来的原因 code 或 None)`。

    只有**父容器分数坐标里的一个点**才是这个模型认的锚点。实测 3.10.8：

      * `bbox_to_anchor=(1.02, 1)` → `TransformedBbox(Bbox(1.02,1,1.02,1),
        BboxTransformTo(parent.bbox))`，零尺寸，逆变换回来就是 `[1.02, 1.0]`；
      * 4 元组 `(0.1, 0.1, 0.5, 0.5)` → 逆变换回来是个**有尺寸的框**，
        这个模型摆不出来（`legend_anchor_box`）；
      * `bbox_transform=fig.transFigure` / `ax.transData` → 逆变换回来的数字
        此刻落位正确，但它钉的是另一个参照系，改成子图分数就是**换了语义**
        （子图一动两者就分家）——照实说不支持（`legend_anchor_transform`）。

    这两种形状**不发字段**：脚本原样照常渲染（没人写 override 就没人动它），
    撤销也照常（模型里存着原对象）。少的只是「在这里改它」这个能力。
    """
    bbox = leg._bbox_to_anchor  # noqa: SLF001
    if bbox is None:
        return None, None
    trans = getattr(bbox, "_transform", None)
    if trans is None or not _same_transform(trans, _legend_parent_transform(leg)):
        return None, "legend_anchor_transform"
    inv = _legend_parent_transform(leg).inverted()
    try:
        (x0, y0), (x1, y1) = inv.transform([(bbox.x0, bbox.y0), (bbox.x1, bbox.y1)])
    except Exception:  # noqa: BLE001 — 算不出就当表达不出来
        return None, "legend_anchor_transform"
    if not all(math.isfinite(float(v)) for v in (x0, y0, x1, y1)):
        return None, "legend_anchor_transform"
    if abs(float(x1) - float(x0)) > 1e-6 or abs(float(y1) - float(y0)) > 1e-6:
        return None, "legend_anchor_box"
    return [round(float(x0), 4), round(float(y0), 4)], None


def _get_legend_loc(leg: Legend):
    """`state.originals` 里存的「脚本原样」。

    **撤销不走它**——三条位置 prop 的还原都是 `_mk_legend_pos_restore`
    （槽位退回未表态 + 整体重建），脚本原样存在模型的 `orig` 里。这里回同
    一个形状只是为了让 originals 表里那条记录说得出它记的是什么。
    """
    return (leg._loc, leg._bbox_to_anchor)  # noqa: SLF001


def _legend_loc_name(leg: Legend) -> str:
    loc = leg._loc  # noqa: SLF001
    if isinstance(loc, (tuple, list)):
        return "custom"
    inv = {v: k for k, v in Legend.codes.items()}
    return inv.get(loc, "best")


#: 图例项的绑定模式（ADR 0034）。`follow_source`：图例上那条示意线由图中
#: 源对象**派生**，源变它就变；`custom`：示意线自己是一份状态，源变它不动。
#: 「没有源」不是第三档——那时根本没有 `binding` 这条字段（见
#: `manifest._legend_entry_fields`），界面显示「未关联图中对象」。
LEGEND_BINDINGS = ("follow_source", "custom")
#: 图例项示意线的样式 prop。任何一条落在 `state.applied` 里，这一项就是
#: `custom`——判据是**文档里有没有这条 override**，不是「值和源一不一样」：
#: 用户把颜色改成与源相同的值，仍然是「我要自己管这一项」。
LEGEND_ENTRY_STYLE_PROPS = (
    "handle_color",
    "handle_linestyle",
    "handle_linewidth",
    "handle_marker",
    "handle_markersize",
)
#: 整个柱系列的修改里，图例示意要跟着变的那几项
_SERIES_SAMPLE_PROPS = frozenset(
    {"facecolor", "edgecolor", "linewidth", "linestyle", "alpha", "hatch"}
)
#: 条目的**状态类** prop：它们改的是条目模型（隐藏集 / 绑定表），不是某个
#: artist 的属性，重建后**不重放**（模型自己就是它们的落点）。
_LEGEND_ENTRY_STATE_PROPS = frozenset({"binding", "visible"})
#: `_init_legend_box` 里 handlebox 的几何（heuristic 与 matplotlib 逐字相同，
#: 3.10 `Legend._init_legend_box`）。改版时以它为准重对一次。
_LEGEND_HANDLE_MARKER_OPTS = ["None", "o", "s", "D", "^", "v", "<", ">", "x", "+", "*", "."]


def _layout_key(leg: Legend) -> tuple:
    """决定图例盒怎么排的全部构建期参数（字号 / 列数 / 各项间距）此刻的值。"""
    return (leg._fontsize, *(getattr(leg, attr) for attr in _LEGEND_LAYOUT_ATTRS.values()))  # noqa: SLF001


class ScriptLegendBox:
    """脚本自己建的那个图例盒，任何 override 之前留住。

    重建**不是**恒等：脚本建完图例再改它（逐条改行距，或改 `borderpad` / `_fontsize` 而盒子不会跟着动）时，
    按当前属性重排出来的盒与脚本画的不是同一个。所以撤销到底不能靠「再重建一次」，得把原来那个盒放回去；
    否则热态停在重建的样子，全新重放是脚本的样子，写回必然被几何门拦下。
    """

    _PARTS = ("_legend_box", "_legend_handle_box", "_legend_title_box", "legend_handles", "texts")

    def __init__(self, leg: Legend) -> None:
        self.key = _layout_key(leg)
        self.parts = {name: getattr(leg, name) for name in self._PARTS}
        self.looks = [(t, self._look(t)) for t in (*leg.get_texts(), leg.get_title())]

    @staticmethod
    def _look(t: Text) -> dict:
        # `set_fontsize` 之类就地改 FontProperties，浅拷贝留不住
        return {**vars(t), "_fontproperties": t.get_fontproperties().copy()}

    def applies(self, leg: Legend, model: LegendEntries) -> bool:
        """布局参数、顺序、显隐都回到脚本原样。图表脚手架的图例自带行布局，仍走重建。"""
        return (
            _layout_key(leg) == self.key
            and model.shown() == list(range(model.n))
            and len(self.parts["texts"]) == model.n
            and not any(name.startswith("_tavotto_") for name in vars(leg))
        )

    def put_back(self, leg: Legend, model: LegendEntries, labels: list[str]) -> None:
        """放回脚本的盒。盒里的对象可能在它还显示着时被 override 写过，先还原成脚本的样子。"""
        for name, part in self.parts.items():
            setattr(leg, name, part)
        for t, look in self.looks:
            vars(t).clear()
            vars(t).update(look, _fontproperties=look["_fontproperties"].copy())
        for t, label in zip(leg.get_texts(), labels):
            t.set_text(label)
        for j, pristine in enumerate(model.pristine):
            if model.effective_binding(j) == "follow_source":
                continue  # `sync_legends` 每轮都从源重新派生
            changed = legend_handle_fingerprint(model.handle_of(j)) != model.orig_fp[j]
            if changed or model.is_frozen(j):
                _legend_replace_handle(leg, j, model.base_of(j), copy_of=pristine)


class LegendEntries:
    """一个图例的**条目模型**（挂在 `leg._mm_entries` 上，`instrument` 时建）。

    条目按**原始序号** j 编号，`axes_i.legend.texts_j` 从此指的是原始第 j 项，
    不再是显示顺序的第 j 项——重排之后用户改过的那一项才不会「跟着位置跑」
    （改了第一项的字，再把它移到最后，字得跟着它走）。

    每一项记：源对象（图中那条曲线 / 散点 / 柱系列，找不到就是 None）、
    脚本原样的绑定（源找到且示意线与源一致 → follow_source；找到但脚本
    自己改过示意线 → custom）、当前 Text（隐藏的项保留最后那个 Text 对象，
    gid 与 override 都挂在它上面）、示意线的**脚本原样快照**（`pristine`）。

    **一个 custom 项「不带任何 handle_* override 时长什么样」= `pristine`，没有第二个
    答案（2026-09-19，#414）。** 第一版另有一份会话内的快照：从跟随状态脱开的项记成
    「脱开那一刻从源派生出来的样子」。那份样子**只活在会话里**——文档里只有
    `binding = custom`（或某条 handle_*），重放时脱开点落在源的所有 override 之后，
    源随后变过的话热态与重放就不是一张图（源改 marker 后脱开 vs 脱开后改 marker）。
    确定性只能来自文档：示意线 = 脚本原样 + 文档里的 handle_* override。界面上的
    「断开」把此刻的五条样式写成 override（`store/actions.detachLegendEntry`），所以
    用户看到的定格仍然成立——只是定格住的东西从此在文档里，不在进程里。
    """

    def __init__(self, leg: Legend, state: RebuildState) -> None:
        self.leg = leg
        self.state = state
        handles = [h for h in leg.legend_handles if h is not None]
        texts = list(leg.get_texts())
        n = min(len(handles), len(texts))
        self.n = n
        # 快照必须是**另一个对象**：handle_* override 改的是图例盒里那份活的
        # 示意线，而创建时那份正是它——不另存一份，「脚本原样」会被第一条
        # override 悄悄改掉，撤销就回不去了
        # 绑定用的指纹取自**创建时那份**示意线：误差棒的示意线是 LineCollection，
        # 快照只能造出 Line2D（HandlerLineCollection），拿快照比会永远对不上
        self.orig_fp: list[tuple] = [legend_handle_fingerprint(h) for h in handles[:n]]
        self.pristine: list = [self.snapshot(h) for h in handles[:n]]
        # 脚本自定义 handler 一格画了好几个 artist（色带 = 24 段矩形 + 描边）时，`pristine`
        # 只是其中第一个——重建只拿它就把整格画成一块纯色。这种格子原样定格一份（见
        # `FrozenLegendHandle`）；造不出定格的项是 None，照旧走 `pristine`
        boxes = _entry_boxes(leg)
        self.frozen: list = [
            _freeze_entry(leg, h, boxes[k][0]) if k < len(boxes) else None
            for k, h in enumerate(handles[:n])
        ]
        if any(f is not None for f in self.frozen):
            custom = dict(leg._custom_handler_map or {})  # noqa: SLF001
            custom[FrozenLegendHandle] = _FROZEN_HANDLER
            leg._custom_handler_map = custom  # noqa: SLF001
        self.orig_labels: list[str] = [t.get_text() for t in texts[:n]]
        self.texts: list = texts[:n]
        self.order: list[int] = list(range(n))
        self.hidden: set[int] = set()
        self.collapsed_handles: dict[int, object] = {}
        #: 手动隐藏的项此刻的示意线（脚本原样的副本 + 文档里的 handle_*），见 `_hidden_handle`
        self.hidden_handles: dict[int, object] = {}
        self.sources: list = [None] * n
        self.overlays: dict[int, list] = {}
        self.source_gids: list[str | None] = [None] * n
        #: 源是柱系列时：脚本原样里与第一根柱长得一样的那些柱（序号），见 `_bar_source`
        self.bar_peers: dict[int, list[int]] = {}
        #: 示意只说系列自己的样式（整个系列的修改），单根柱的样式与修改都不带进图例
        self.styled_by_series: set[int] = set()
        #: **确证来源**（ADR 0219 §一）：创建图例时这一项实际传入的那个 handle 对象，且它正是同一坐标轴（`fig.legend` 为所属 (Sub)Figure）里已登记、
        #: 确实画在坐标轴上的那个系列（`bind_verified_sources`）。与 `sources`（0034 的编辑绑定，可能按样式指纹 /
        #: 标签 / 位置猜出来）相互独立：样式一致性检查只认这一份，`sources` 不是来源证据
        self.verified_sources: list = [None] * n
        self.verified_gids: list[str | None] = [None] * n
        self.default_binding: list[str] = ["custom"] * n
        self.binding_override: dict[int, str] = {}
        #: 画的是某个映射图元色图的定格格子（色带）：它在色图上的位置，见 `ColormapRamp`
        self.ramps: list = [None] * n
        self.category_values: dict[int, int] = {}
        self.script_box = ScriptLegendBox(leg)
        for j, t in enumerate(self.texts):
            t._mm_legend_entry = (leg, j)  # noqa: SLF001

    def snapshot(self, h):
        """一份示意线的独立副本（按 matplotlib 自己的 handler 派生，再把
        markerscale 多乘的那一次放回）。造不出来就只能用原对象。"""
        try:
            c = legend_fresh_handle(self.leg, h)
        except Exception:  # noqa: BLE001
            c = None
        if c is None or type(c) is not type(h):
            # handler 造出来的不是同一种东西（误差棒示意线 LineCollection →
            # Line2D）：那就只能用原对象本身当快照。代价：这一项的 handle_*
            # override 会直接改到它——没有源的误差棒示意线撤销到底后样式回不
            # 到原样（有源的项走源派生，不受影响）
            return h
        if isinstance(c, Line2D) and isinstance(h, Line2D):
            c.set_markersize(h.get_markersize())
        return c

    def has_style_override(self, j: int) -> bool:
        gid = self.gid_of(j)
        return any((gid, p) in self.state.applied for p in LEGEND_ENTRY_STYLE_PROPS)

    def is_frozen(self, j: int) -> bool:
        """这一项是脚本（自定义 handler）画的整格示意、此刻又不跟随源：重建时原样复刻，
        不从单个示意线派生，也不摆 handle_* 控件（一格里没有「那一条」线的样式可改）。

        判据是**有效绑定**，不是「有没有源」：同名同类型的源找到了、指纹却对不上的项
        默认就是 custom（`bind_legend_entries` 第 3 条），它照样该从脚本原样复刻（#544 评审）。
        跟随中的项从源派生，照旧（有源的误差棒就是这样）。"""
        if self.frozen[j] is None:
            return False
        # 色带跟随的是源的**色图**，不是源派生出的示意线：跟随中也照样整格复刻、再按色图重着色
        return self.ramps[j] is not None or self.effective_binding(j) != "follow_source"

    def is_script_drawn(self, j: int) -> bool:
        """定格的这一格是**脚本自己画的**（自定义 handler：色带等；默认就不跟随源）。与之相对的是
        「本来跟随源派生、被断开了」的格子（有源的误差棒）：那种格子原本就有按示意线类型给的控件，
        断开后照旧给——改完控件消失是「宣称了却改不动」（不变式 capability truthfulness）。"""
        return self.is_frozen(j) and (
            self.ramps[j] is not None
            or not (self.sources[j] is not None and self.default_binding[j] == "follow_source")
        )

    def frozen_color_uniform(self, j: int) -> bool:
        """定格的整格在脚本原样里是不是**同一种颜色**（误差棒是，色带不是）。是的话「示意线
        颜色」有意义：改色落到整格每个 artist 上。判据取脚本原样，不取此刻（此刻可能已改过色）。"""
        f = self.frozen[j]
        if f is None:
            return False
        colors: set = set()
        for a in f.artists:
            c = _visible_colors(a)
            if c is None:
                return False
            colors |= c
        return len(colors) == 1

    def cell_color(self, j: int):
        """整格同色的定格项此刻那**唯一的可见颜色**（RGBA）；不是这种格子、或此刻不止一种颜色回 None。

        检查器显示的值与撤销存下的原样都取它，不取第一个 artist：第一个是只描边的形状时，它的
        面色是透明的——显示成 `none`，撤销时再把 `none` 写回整格就把所有描边抹掉了（#544 评审）。"""
        if not self.frozen_color_uniform(j):
            return None
        k = self.display_index(j)
        boxes = _entry_boxes(self.leg) if k is not None else []
        artists = boxes[k][0].get_children() if k is not None and k < len(boxes) else []
        colors: set = set()
        for a in artists or self.frozen[j].artists:
            c = _visible_colors(a)
            if c is None:
                return None
            colors |= c
        return next(iter(colors)) if len(colors) == 1 else None

    def base_of(self, j: int):
        """重建 / 同步时这一项该从谁派生：跟随的从源，定格的原样复刻，其余从脚本原样快照。"""
        if self.ramps[j] is not None:
            # 色带：整格复刻，颜色由 `sync_legends` 按源此刻的色图补上
            return self.frozen[j]
        if self.effective_binding(j) == "follow_source":
            if j in self.category_values:
                return Patch(facecolor=self.sources[j].to_rgba(self.category_values[j]))
            return self._bar_source(j)
        if self.is_frozen(j):
            return self.frozen[j]
        return self.pristine[j]

    def bind_source(self, j: int, gid: str, source) -> None:
        """记下这一项的源（instrument 时、改动之前）。"""
        from matplotlib.container import BarContainer

        self.sources[j], self.source_gids[j] = source, gid
        self.bar_peers.pop(j, None)
        if isinstance(source, BarContainer) and len(source.patches) > 1:
            looks = [(legend_handle_fingerprint(p), p.get_visible()) for p in source.patches]
            self.bar_peers[j] = [k for k, look in enumerate(looks) if look == looks[0]]

    #: 这一条在哪些图上生效：图表脚手架换成 chartlooks 的开关，重放旧存档时回到「跟第一根柱」
    follow_bar_group = staticmethod(lambda: True)

    def _bar_source(self, j: int):
        """源对象；柱系列的示意说的是**整组**，不是第一根柱。

        matplotlib 的 handler 只看容器里的第一个，于是只改 / 只隐藏第一根柱，图例也跟着变，改别的柱却不变。
        第一根被单独改过时，换一根没被单独改过、脚本里长得一样的来代表；一样的几根全被单独改过才仍取第一根。"""
        source, peers = self.sources[j], self.bar_peers.get(j, [])
        edited = {gid for gid, _prop in self.state.applied}
        free = [k for k in peers if f"{self.source_gids[j]}.bar_{k}" not in edited]
        if not free or free[0] == 0:
            return source
        if source in self.leg.get_legend_handler_map():
            return source  # 脚本给这一个对象指定了画法，换成别的对象就用不上它了
        if not self.follow_bar_group():
            return source
        k = free[0]
        bars = list(source.patches)
        return type(source)(
            [bars[k], *bars[:k], *bars[k + 1 :]],
            source.errorbar,
            orientation=source.orientation,
            label=source.get_label(),
        )

    def style_by_series(self, j: int, handle) -> None:
        """把示意改回脚本原样，再叠上对整个系列的修改（派生时它是照某一根柱画的）。"""
        for prop in _SERIES_SAMPLE_PROPS:
            getattr(handle, "set_" + prop)(getattr(self.pristine[j], "get_" + prop)())
        for (gid, prop), value in self.state.applied.items():
            if gid == self.source_gids[j] and prop in _SERIES_SAMPLE_PROPS:
                getattr(handle, "set_" + prop)(value)

    # ---- 视图 ----
    def shown(self) -> list[int]:
        """当前显示的原始序号，按显示顺序。"""
        return [j for j in self.order if j not in self.hidden]

    def display_index(self, j: int) -> int | None:
        shown = self.shown()
        return shown.index(j) if j in shown else None

    def handle_of(self, j: int):
        """手动隐藏的项取它自己那份副本，随源收起的项保留当次渲染的样式。"""
        k = self.display_index(j)
        if k is None:
            if j in self.collapsed_handles:
                return self.collapsed_handles[j]
            return self._hidden_handle(j)
        handles = [h for h in self.leg.legend_handles if h is not None]
        return handles[k] if k < len(handles) else self.pristine[j]

    def set_hidden(self, j: int, hidden: bool) -> None:
        """手动隐藏 / 恢复一项。副本随之作废：再要时按那一刻的文档重做。"""
        (self.hidden.add if hidden else self.hidden.discard)(j)
        self.hidden_handles.pop(j, None)

    def _hidden_handle(self, j: int):
        """隐藏着的项的示意线：脚本原样的**副本**，带上已应用的 handle_*。

        图例盒里没有它那一格，handle_* 只能写在这里。直接交出 `pristine` 的话，写入改掉的是
        脚本原样本身：撤销、重建与 `marker_original` 从此都以改过的样子为准。"""
        h = self.hidden_handles.get(j)
        if h is None:
            # 浅拷贝够用：示意线的 setter 都是换掉属性，不改原来那个值
            h = self.hidden_handles[j] = copy.copy(self.pristine[j])
            gid = self.gid_of(j)
            for (g, prop), value in self.state.applied.items():
                if g == gid and prop in LEGEND_ENTRY_STYLE_PROPS:
                    _handle_write(h, prop, value)
        return h

    def gid_of(self, j: int) -> str:
        return f"{self.leg.get_gid() or ''}.texts_{j}"

    def effective_binding(self, j: int) -> str | None:
        """None = 没有源；否则 follow_source / custom（见 LEGEND_BINDINGS）。"""
        if self.sources[j] is None:
            return None
        if self.has_style_override(j):
            return "custom"
        return self.binding_override.get(j) or self.default_binding[j]


def legend_entries(leg: Legend) -> LegendEntries | None:
    return getattr(leg, "_mm_entries", None)


def _entry_of(t: Text) -> tuple[LegendEntries, int]:
    leg, j = t._mm_legend_entry  # noqa: SLF001
    model = legend_entries(leg)
    if model is None:
        raise ValueError("图例项没有条目模型（instrument 没跑过）")
    return model, j


def _legend_handle_box_geometry(leg: Legend) -> tuple[float, float, float]:
    """(width, height, descent)：与 `Legend._init_legend_box` 同一套 heuristic。"""
    fontsize = leg._fontsize  # noqa: SLF001
    descent = 0.35 * fontsize * (leg.handleheight - 0.7)
    height = fontsize * leg.handleheight - descent
    return leg.handlelength * fontsize, height, descent


#: `Artist.get_figure()` 认不认 `root=` 关键字。**matplotlib 3.10 才加的**：
#: 3.10 起它默认回**根** figure，要拿 artist 自己所在的子图必须显式
#: `root=False`；3.8 / 3.9 没有这个形参，传了当场 `TypeError`。
#:
#: 直接写 `root=False` 的那一版在 pyproject 宣称的下界（`matplotlib>=3.8`）上
#: 把整个「图例项 ↔ 图中源对象」绑定**整片打掉**：`bind_legend_entries` 的
#: `except Exception: h = None` 把这个 TypeError 当成「这个候选造不出示意线」
#: 咽了，于是每一项的指纹都是 None、每一项都绑不上源。没有任何报错——只有
#: 撤销之后示意线换了个类（`LineCollection` → `Line2D`）这一个远端症状。
_GET_FIGURE_TAKES_ROOT = "root" in inspect.signature(Artist.get_figure).parameters


def _owning_figure(art: Artist):
    """artist 自己所在的那张（子）figure，跨 matplotlib 版本同义。"""
    return art.get_figure(root=False) if _GET_FIGURE_TAKES_ROOT else art.get_figure()


def legend_fresh_handle(leg: Legend, orig, box=None):
    """按 matplotlib 自己的 handler 从 `orig` 造一份图例示意线。

    这与 `Legend._init_legend_box` 每一项做的事逐字相同（同一个 handler、同样
    的 fontsize 与 handlebox 几何），所以「从源重新派生」得到的正是
    `ax.legend()` 此刻会画出来的那条。`box` 给了就画进它（替换式同步），
    不给就画进一个一次性的 DrawingArea（只为了拿指纹）。
    """
    from matplotlib.offsetbox import DrawingArea  # 只在这里用，别污染模块层

    handler = leg.get_legend_handler(leg.get_legend_handler_map(), orig)
    if handler is None:
        return None
    width, height, descent = _legend_handle_box_geometry(leg)
    if box is None:
        box = DrawingArea(width=width, height=height, xdescent=0.0, ydescent=descent)
        box.set_figure(_owning_figure(leg))
    fresh = handler.legend_artist(leg, orig, leg._fontsize, box)  # noqa: SLF001
    if _is_stock_hatch_handler(handler):
        _carry_hatch_linewidth(fresh, orig)
    return fresh


def _is_stock_hatch_handler(handler) -> bool:
    """handler 是 matplotlib 自带、且会丢掉 `_hatch_linewidth` 的那几个默认类。

    判据是**类型恰好等于**（`type(h) is C`，子类不算）：脚本注册的自定义 handler（含子类）
    故意让色块线宽异于源时，输出一律保留，不被源线宽覆盖。丢线宽的三个（3.10 / 3.11 源码
    `legend_handler.py` 核过）：`HandlerPatch`（经 `Patch.update_from`，柱 / 形状 / `BarContainer`
    的 `update_from_first_child`）、`HandlerStepPatch`（填充的 `stairs`，同走 `update_from`）、
    `HandlerPolyCollection`（`fill_between` / `stackplot`，`_update_prop` 只写颜色与
    线宽等私有属性）。`HandlerPatch(patch_func=…)` / 非默认 `update_func` 是脚本自己造色块，
    也不算默认。
    """
    from matplotlib import legend_handler as lh

    t = type(handler)
    if t is lh.HandlerPatch:
        return getattr(handler, "_patch_func", None) is None and getattr(
            handler, "_update_prop_func", None
        ) in (None, lh.update_from_first_child)
    if t is lh.HandlerStepPatch or t is lh.HandlerPolyCollection:
        return getattr(handler, "_update_prop_func", None) is None
    return False


def _carry_hatch_linewidth(fresh, orig) -> None:
    """把源 patch 的花纹线宽带到示意线上。

    matplotlib 3.10/3.11 的 `Patch.update_from` 复制花纹图案却**不复制** `_hatch_linewidth`，
    patch 示意线（柱 / 形状）于是永远画默认线宽，改了源的 `hatch_linewidth` 图例仍是旧粗细
    （图 ≠ 图例，违反跟随源契约）。≤3.9 没有 per-artist 线宽（绘制时读 rcParams），两头都没
    这个属性就什么都不做。源取 handler 同样的「第一个子 artist」（`BarContainer` → 首根柱）。
    """
    if not hasattr(fresh, "set_hatch_linewidth"):
        return
    src = orig
    if not hasattr(src, "get_hatch_linewidth"):
        kids = getattr(orig, "get_children", lambda: [])()
        src = kids[0] if len(kids) else None
    if src is None or not hasattr(src, "get_hatch_linewidth"):
        return
    fresh.set_hatch_linewidth(float(src.get_hatch_linewidth()))


def _rgba(c):
    try:
        return tuple(round(float(x), 4) for x in mcolors.to_rgba(c))
    except (ValueError, TypeError):
        return str(c)


def _first(seq, default=None):
    try:
        return seq[0] if len(seq) else default
    except TypeError:
        return default


def _dash_key(h: Line2D):
    """虚线的**节奏**（未按线宽缩放的 offset + on/off 序列）。`get_linestyle()` 对任何自定义
    虚线元组都只回 `'--'`：脚本特意给图例配的短虚线 `(0, (3, 2))` 与图中那条 `(0, (5, 3))`
    指纹相同，被当成「跟随源」，第一次 apply 就换回了源的长虚线。"""
    pattern = getattr(h, "_unscaled_dash_pattern", None)
    if not pattern:
        return None
    offset, seq = pattern
    return (
        round(float(offset or 0.0), 3),
        None if seq is None else tuple(round(float(x), 3) for x in seq),
    )


def _hatch_lw_key(h) -> tuple:
    """花纹线宽进指纹（3.10+ 才有 per-artist 属性）；没有该属性的版本不追加，指纹保持旧形状。

    指纹只活在内存里（`orig_fp` 每次建模型从活的图例重算，不入文件、前端也不比对），所以没有
    「旧文件里不含线宽的指纹」要迁移；旧版本（≤3.9）算出的仍是不含线宽的旧形状，判定不变。
    只有无花纹时线宽无意义，也记 `None`，避免默认线宽差异把无花纹条目拆开。"""
    get = getattr(h, "get_hatch_linewidth", None)
    if get is None:
        return ()
    if not h.get_hatch():
        return (None,)
    return (round(float(get()), 3),)


def legend_handle_fingerprint(h) -> tuple:
    """示意线的**样式指纹**：两份指纹相等 = 画出来一模一样。

    按 artist 类型取各自会被 `update_from` 复制的那几条；类型名进指纹，
    Line2D 与 Rectangle 永远不相等。
    """
    kind = type(h).__name__
    if isinstance(h, Line2D):
        return (
            kind,
            _rgba(h.get_color()),
            str(h.get_linestyle()),
            _dash_key(h),
            round(float(h.get_linewidth()), 3),
            str(h.get_marker()),
            round(float(h.get_markersize()), 3),
            _rgba(h.get_markerfacecolor()),
            _rgba(h.get_markeredgecolor()),
            round(float(h.get_markeredgewidth()), 3),
            h.get_alpha(),
        )
    if isinstance(h, Patch):
        return (
            kind,
            _rgba(h.get_facecolor()),
            _rgba(h.get_edgecolor()),
            round(float(h.get_linewidth()), 3),
            str(h.get_linestyle()),
            h.get_hatch(),
            h.get_alpha(),
            bool(h.get_fill()),
            *_hatch_lw_key(h),
        )
    if isinstance(h, Collection):
        fc = _first(h.get_facecolor())
        ec = _first(h.get_edgecolor())
        return (
            kind,
            None if fc is None else _rgba(fc),
            None if ec is None else _rgba(ec),
            round(float(_first(h.get_linewidth(), 0.0) or 0.0), 3),
            h.get_hatch(),
            h.get_alpha(),
            *_hatch_lw_key(h),
        )
    return (kind, id(h))


#: 图例示意线宽与曲线线宽差多少才算「不一致」：绝对差要超过 `max(0.25 pt, 较粗那条的 25%)`。
#: 布局里的线宽取整、脚本给图例线略加粗一点（1.0 → 1.2）都不该报；1.0 → 1.5 肉眼看得出来，报。
STYLE_MISMATCH_LW_ABS = 0.25
STYLE_MISMATCH_LW_REL = 0.25
#: `legend_style_mismatch` 里 `prop` 的闭集（与预检两侧、改图助手的事实行同一份；顺序即输出顺序）
STYLE_MISMATCH_PROPS = (
    "color",
    "linestyle",
    "linewidth",
    "marker",
    "markerfacecolor",
    "markeredgecolor",
    "facecolor",
    "edgecolor",
)
_NO_LINESTYLE = ("None", "none", "", " ")


def _rgb_hex(c) -> str | None:
    """看得见的颜色 → `#rrggbb`（不比透明度：图例与曲线透明度不同是常见的有意写法）；看不见（'none' / alpha 0）→ None。"""
    try:
        rgba = mcolors.to_rgba(c)
    except (ValueError, TypeError):
        return None
    if rgba[3] <= 0:
        return None
    return mcolors.to_hex(rgba, keep_alpha=False)


def _line_drawn(h: Line2D) -> bool:
    return str(h.get_linestyle()) not in _NO_LINESTYLE and float(h.get_linewidth()) > 0


def _marker_drawn(h: Line2D) -> bool:
    m = h.get_marker()
    return m is not None and str(m) not in _NO_LINESTYLE and float(h.get_markersize()) > 0


def _marker_face(h: Line2D) -> str | None:
    mk = getattr(h, "_marker", None)
    if mk is None or not mk.is_filled() or h.get_fillstyle() == "none":
        return None
    return _rgb_hex(h.get_markerfacecolor())


def _marker_edge(h: Line2D) -> str | None:
    if float(h.get_markeredgewidth()) <= 0:
        return None
    return _rgb_hex(h.get_markeredgecolor())


def _line_style_diffs(cur: Line2D, src: Line2D) -> list[dict]:
    """两条 Line2D（图例示意 vs 从曲线派生的那份）逐条比**两边都画出来**的样式；只一边画的不比（不误报优先）。"""
    out: list[dict] = []
    if _line_drawn(cur) and _line_drawn(src):
        a, b = _rgb_hex(cur.get_color()), _rgb_hex(src.get_color())
        if a and b and a != b:
            out.append({"prop": "color", "legend": a, "source": b})
        la, lb = str(cur.get_linestyle()), str(src.get_linestyle())
        if la != lb:
            out.append({"prop": "linestyle", "legend": la, "source": lb})
        wa, wb = float(cur.get_linewidth()), float(src.get_linewidth())
        if abs(wa - wb) > max(STYLE_MISMATCH_LW_ABS, STYLE_MISMATCH_LW_REL * max(wa, wb)):
            out.append({"prop": "linewidth", "legend": round(wa, 2), "source": round(wb, 2)})
    if _marker_drawn(cur) and _marker_drawn(src):
        ma, mb = str(cur.get_marker()), str(src.get_marker())
        if ma != mb:
            out.append({"prop": "marker", "legend": ma, "source": mb})
        else:
            for prop, get in (("markerfacecolor", _marker_face), ("markeredgecolor", _marker_edge)):
                a, b = get(cur), get(src)
                if a and b and a != b:
                    out.append({"prop": prop, "legend": a, "source": b})
    return out


def _patch_style_diffs(cur: Patch, src: Patch) -> list[dict]:
    out: list[dict] = []
    if cur.get_fill() and src.get_fill():
        a, b = _rgb_hex(cur.get_facecolor()), _rgb_hex(src.get_facecolor())
        if a and b and a != b:
            out.append({"prop": "facecolor", "legend": a, "source": b})
    if float(cur.get_linewidth()) > 0 and float(src.get_linewidth()) > 0:
        a, b = _rgb_hex(cur.get_edgecolor()), _rgb_hex(src.get_edgecolor())
        if a and b and a != b:
            out.append({"prop": "edgecolor", "legend": a, "source": b})
    return out


#: 代理句柄（没确证来源的 `plt.Line2D([], [], …)`）只比这两项：颜色与线型。线宽 / 标记常有意不同，不误报优先
PROXY_MISMATCH_PROPS = ("color", "linestyle")
#: 数据出图模板的 label 是「图元 | 分组 | …」（`make_label`）：同一个分组的线层、点层共用「分组」这一段
_LABEL_SEP = re.compile(r"(?<!\\) \| ")


def series_label_key(label) -> str | None:
    """系列 label 里「它是谁」的那一段：`line | treated` → `treated`，没有 ` | ` 的 label 就是它自己；
    空 / 以 `_` 开头（不进图例）→ None。同一个逻辑系列的线层与点层给出同一个 key。"""
    if not isinstance(label, str) or not label.strip() or label.startswith("_"):
        return None
    parts = _LABEL_SEP.split(label)
    key = " | ".join(parts[1:]) if len(parts) > 1 else label
    return key.strip() or None


def series_parts_index(elements) -> dict[str, list[tuple[str, object, str, int]]]:
    """`series_label_key` → 该系列的各部件 `[(gid, artist, role, 所在 axes 的 id)]`（只收看得见的线 / 散点）；
    不同子图里的同名系列不是同一个系列的部件，使用方按 axes 过滤。

    给两处用：代理图例句柄对上哪条系列（`proxy_series_match`），以及改系列样式时同一系列还有哪些部件
    （`manifest` 的 `same_label_gids`，改图方案据此判断图内改不全）。"""
    out: dict[str, list[tuple[str, object, str, int]]] = {}
    for el in elements:
        role = el.get("role")
        if role not in ("line", "scatter"):
            continue
        art = el["artist"]
        try:
            if not art.get_visible():
                continue
            key = series_label_key(art.get_label())
        except Exception:  # noqa: BLE001 — 用户的 artist：量不了就不进表
            continue
        if key:
            out.setdefault(key, []).append((el["gid"], art, role, id(getattr(art, "axes", None))))
    return out


def proxy_series_match(t: Text, index) -> tuple[str, list[dict]] | None:
    """代理图例句柄（没确证来源、示意线是 `Line2D`）按**文字**唯一对上哪条画出来的线（ADR 0219 修订 2026-12-14）。

    只在三件事都成立时给结果：这一项没有确证来源（确证了的归 `legend_style_mismatch`）；示意线画了线；图例文字
    恰好对上**一条**线系列（`series_parts_index` 里 role 为 line 的部件，点层不算候选——它们不是这根示意线的对象）。
    对不上 / 对上多条 → None（宁可不说）。结果 `(线的 gid, 颜色 / 线型不一致的几处)`，一致时第二项是空表；
    调用方用它既报不一致（`legend-handle-style-mismatch`），也知道改这条线时这根示意线不会跟着变。"""
    entry = getattr(t, "_mm_legend_entry", None)
    if entry is None:
        return None
    leg, j = entry
    model = legend_entries(leg)
    if model is None or not leg.get_visible() or j in model.hidden:
        return None
    if model.verified_sources[j] is not None or model.ramps[j] is not None or model.is_frozen(j):
        return None
    cur = model.handle_of(j)
    if not isinstance(cur, Line2D) or not _line_drawn(cur):
        return None
    text = " ".join(str(t.get_text()).split())
    ax = getattr(leg, "axes", None)
    lines = [
        (g, a)
        for g, a, role, axid in index.get(text, ())
        if role == "line" and (ax is None or axid == id(ax))
    ]
    if len(lines) != 1:
        return None
    gid, src = lines[0]
    if not isinstance(src, Line2D) or not _line_drawn(src):
        return None
    try:
        diffs = [d for d in _line_style_diffs(cur, src) if d["prop"] in PROXY_MISMATCH_PROPS]
    except Exception:  # noqa: BLE001 — 比不了就是没比
        return None
    return gid, diffs


def legend_style_mismatch(t: Text) -> list[dict] | None:
    """图例项 `t` 的示意与它代表的图中对象看得见的样式不一致的那几处（见 `legend_style_compared`）。

    **只在来源确证时比**（ADR 0219 §一）：0034 的编辑绑定（`sources[j]` / `follow_source`）按样式指纹、标签或位置猜，
    不是来源证据。没比 / 一致都回 None（键整个缺席）。
    """
    return legend_style_compared(t) or None


def legend_style_compared(t: Text) -> list[dict] | None:
    """图例项 `t` 的示意与它代表的图中对象**看得见的样式**哪里不一样（只读事实，不改图）。

    回 None = **没比**（来源未确证 / 认不准）；回空表 = 比过、一致（含跟随中的项）；非空 = 不一致的那几处。
    关系层（`figrelations`）靠这一区分只对真比过的项说「已核对」（ADR 0219 §三）；事实与预检走 `legend_style_mismatch`。

    **只在来源确证时比**（ADR 0219 §一）：源是 `verified_sources[j]`——创建图例时这一项实际传入、且就是同一坐标轴（`fig.legend` 为所属 (Sub)Figure）
    里那条已画系列的 artist。0034 的编辑绑定（`sources[j]` / `follow_source`）按样式指纹、标签或位置猜，不是来源
    证据：代理句柄（`Line2D([], [])` 没加进坐标轴）即使标签、长相都对得上同一条曲线，也不比、不报。

    比的是此刻的示意线（`handle_of`）与按 matplotlib 自己的 handler 从确证源**此刻**派生的那份
    （`legend_fresh_handle`，即「跟随这条源」会画出来的样子）。只在认得准时比：
    源是曲线（Line2D）且两边都是 Line2D，或源是形状 / 柱系列（Patch / BarContainer）且两边都是 Patch。
    误差棒、填充带（fill_between）、散点、色带 / 脚本画的整格、跟随中的项、隐藏的项 / 图例、
    看不见的源一律不比——回 None。一致也回 None（键整个缺席）。颜色按 `#rrggbb` 比（不比透明度）。
    """
    from matplotlib.container import BarContainer  # noqa: PLC0415  只在这里用

    entry = getattr(t, "_mm_legend_entry", None)
    if entry is None:
        return None
    leg, j = entry
    model = legend_entries(leg)
    if model is None or not leg.get_visible() or j in model.hidden:
        return None
    src = model.verified_sources[j]
    if src is None or model.ramps[j] is not None or model.is_frozen(j):
        return None
    # 0034 的编辑绑定是不是恰好落在确证的那一条上：是，「跟随」就是跟随它；不是（例如图例示意被脚本改成了另一条
    # 曲线的样子，0034 按指纹绑去了那条），跟随的是别人，不能当一致、也不能拿「恢复跟随」当改法
    same = model.sources[j] is src
    if not isinstance(src, (Line2D, Patch, BarContainer)):
        return None
    if isinstance(src, BarContainer):
        if not any(p.get_visible() for p in src.patches):
            return None
    elif not src.get_visible():
        return None
    if same and model.effective_binding(j) == "follow_source":
        return []  # 跟随中的项由 `sync_legends` 从确证源派生，按定义一致
    cur = model.handle_of(j)
    try:
        fresh = legend_fresh_handle(leg, src)
    except Exception:  # noqa: BLE001 — 造不出派生示意就是「认不准」
        return None
    if fresh is None or type(fresh) is not type(cur):
        return None
    if isinstance(src, Line2D) and isinstance(cur, Line2D):
        diffs = _line_style_diffs(cur, fresh)
    elif isinstance(src, (Patch, BarContainer)) and isinstance(cur, Patch):
        diffs = _patch_style_diffs(cur, fresh)
    else:
        return None
    if not diffs:
        return []
    follow = same and not model.has_style_override(j)
    for d in diffs:
        fix = _mismatch_fix(d, cur, fresh, follow=follow)
        if fix is not None:
            d["fix"] = fix
    return diffs


def _mismatch_fix(d: dict, cur, fresh, *, follow: bool) -> dict | None:
    """这一处不一致用哪条图例项属性改得掉（给改图助手；只说真改得掉的）。

    * 这一项没有任何 `handle_*` override、且 0034 的绑定就是确证的那条（`follow`）：`binding = follow_source`——
      重新跟随曲线，所有样式一起对上。（有 `handle_*` override 时绑定恒为 custom，写 binding 没用；绑定指向别的
      曲线时写 follow_source 会跟错，所以只给下面的逐属性改法，值取确证曲线派生的那份。）
    * 否则按属性：线色 / 线型 / 线宽 / 标记形状 → 对应的 `handle_*`（取值要在示意线控件的选项里）；
      标记的填充 / 描边只有在它此刻与示意线同色、曲线那边也与线同色时，`handle_color` 才带得动
      （`_line_set_color` 的规则）；色块的面色 → `handle_color`；色块边色改不了。改不掉 → None。
    """
    if follow:
        return {"prop": "binding", "value": "follow_source"}
    prop, want = d["prop"], d["source"]
    if prop == "color":
        return {"prop": "handle_color", "value": want}
    if prop == "linestyle":
        return (
            {"prop": "handle_linestyle", "value": want} if want in ("-", "--", ":", "-.") else None
        )
    if prop == "linewidth":
        return {"prop": "handle_linewidth", "value": round(float(want), 2)}
    if prop == "marker":
        return (
            {"prop": "handle_marker", "value": want} if want in _LEGEND_HANDLE_MARKER_OPTS else None
        )
    if prop in ("markerfacecolor", "markeredgecolor") and isinstance(cur, Line2D):
        line_cur, line_src = _rgb_hex(cur.get_color()), _rgb_hex(fresh.get_color())
        if d["legend"] == line_cur and want == line_src:
            return {"prop": "handle_color", "value": want}
        return None
    if prop == "facecolor":
        return {"prop": "handle_color", "value": want}
    return None


def _entry_boxes(leg: Legend) -> list[tuple]:
    """按显示顺序给出每一项的 (handlebox, textbox)。

    `_legend_handle_box` 是 HPacker(列) → VPacker(项) → HPacker([示意线, 文字])。
    示意线在前还是文字在前（`markerfirst`）matplotlib 没存下来，按类型认。
    """
    from matplotlib.offsetbox import DrawingArea, TextArea

    out = []
    for column in leg._legend_handle_box.get_children():  # noqa: SLF001
        for item in column.get_children():
            hb = tb = None
            for child in item.get_children():
                if isinstance(child, DrawingArea):
                    hb = child
                elif isinstance(child, TextArea):
                    tb = child
            if hb is not None and tb is not None:
                out.append((hb, tb))
    return out


def empty_caption_boxes(leg, renderer):
    """The displayed key slot identifies a legend row even when its caption is empty."""
    return {
        text: handlebox.get_window_extent(renderer)
        for handlebox, textbox in _entry_boxes(leg)
        for text in textbox.get_children()
        if isinstance(text, Text) and not text.get_text()
    }


def frame_key_ids(leg, fill_below_keys=lambda: True):
    """Identify the frame and every visible key artist after rebuilding the rows.

    ``fill_below_keys`` is asked only for a painted frame: archives saved before
    that rule keep their own order (chartlooks).
    """
    gid = leg.get_gid()
    frame = leg.get_frame()
    if not leg.get_visible() or not frame.get_visible():
        return None
    if not frame.get_facecolor()[3]:
        if not (frame.get_edgecolor()[3] and frame.get_linewidth()):
            return None
    # Origin 2027 draws the keys above a painted fill; only a bare outline
    # keeps its place over them.
    elif fill_below_keys():
        return None
    frame.set_gid(f"{gid}-frame")
    keys = set()
    for index, (area, _) in enumerate(_entry_boxes(leg)):
        for part, artist in enumerate(area.get_children()):
            if artist.get_visible():
                if not artist.get_gid():
                    artist.set_gid(f"{gid}-key-{index}-{part}")
                keys.add(artist.get_gid())
    return frame.get_gid(), keys


class FrozenLegendHandle:
    """脚本自定义 handler 画出来的一整格示意（多个 artist）的**定格副本**。

    matplotlib 不保存 `legend(handles, …)` 收到的原始 handle，也不保存 handler 画了几个
    artist——`legend_handles` 里只有 `legend_artist()` 回的第一个。所以重建（改内边距 /
    列数 / 顺序 / 隐藏……）拿不回脚本的自定义画法，只能原样复刻它当初画出的那一格：
    副本存在这里，`_FrozenHandler` 按新格子的尺寸把它们等比铺进去。
    """

    def __init__(self, artists: list, box, modes: list) -> None:
        self.artists = [copy.copy(a) for a in artists]
        #: 每个 artist 挂在这一格坐标上的是哪一个变换（`_cell_transform_mode`）：复刻时替换那一个
        self.modes = list(modes)
        self.x0, self.y0 = -float(box.xdescent), -float(box.ydescent)
        self.width, self.height = float(box.width), float(box.height)


class _FrozenHandler(HandlerBase):
    """把 `FrozenLegendHandle` 的副本铺进新的 handlebox（旧格 → 新格的仿射）。"""

    def legend_artist(self, legend, orig_handle, fontsize, handlebox):  # noqa: ARG002
        f = orig_handle
        sx = handlebox.width / f.width if f.width else 1.0
        sy = handlebox.height / f.height if f.height else 1.0
        place = (
            Affine2D()
            .translate(-f.x0, -f.y0)
            .scale(sx, sy)
            .translate(-handlebox.xdescent, -handlebox.ydescent)
        )
        out = []
        for a, mode in zip(f.artists, f.modes):
            c = copy.copy(a)
            cell = place + handlebox.get_transform()
            if mode in ("main", "both"):
                c.set_transform(cell)
            if mode in ("offset", "both"):
                c.set_offset_transform(cell)
            handlebox.add_artist(c)
            out.append(c)
        return out[0]


_FROZEN_HANDLER = _FrozenHandler()


def _freeze_entry(leg: Legend, h, box):
    """这一格要不要定格：脚本画出的 artist 比「从 `h` 按 matplotlib 默认 handler 重派生」
    多，就定格（重派生会丢东西）；一格只有一个 artist、或者某个 artist 不是画在这一格
    自己的坐标里（没法按新格子等比铺），就不定格。"""
    from matplotlib.offsetbox import DrawingArea  # 只在这里用，别污染模块层

    kids = list(box.get_children())
    if len(kids) <= 1:
        return None
    probe = DrawingArea(
        width=box.width, height=box.height, xdescent=box.xdescent, ydescent=box.ydescent
    )
    probe.set_figure(_owning_figure(leg))
    try:
        legend_fresh_handle(leg, h, probe)
    except Exception:  # noqa: BLE001 — 派生不出来就当它只能造出 0 个
        pass
    if len(probe.get_children()) >= len(kids):
        return None
    modes = [_cell_transform_mode(a, box) for a in kids]
    if any(m is None for m in modes):
        return None
    return FrozenLegendHandle(kids, box, modes)


class ColormapRamp:
    """图例里一格**色带**与它描述的那块映射图元（网格 / 位图）之间的关联（2026-09-26，用户 Figure2 (c)）。

    脚本用自定义 handler 画了一格色带（24 段矩形，颜色取自网格的色图），告诉读者「背景颜色 = 这个量」。
    在 Tavotto 里从色条 / 网格换色图，背景变了、色带还是脚本原来那组颜色，图例与背景就对不上了。
    matplotlib 不知道这格与网格有关（代理 handle 只是拿着同一个色图对象），关联只能按颜色认出来：
    格子里每一段看得见的填充色都落在某块映射图元的色图上（`_RAMP_TOL` 以内）、至少
    `_RAMP_MIN_STEPS` 个不同的位置、铺开色图全长的 `_RAMP_MIN_SPAN` 以上（`colormap_ramp`）。

    `positions` 与定格副本的 artist 一一对应：那一段在色图上的位置（按色图自己的第几格取中点），
    不是填充的（描边等）是 None。`cmap` 是绑定那一刻（脚本原样）的色图——源的色图与它相同时
    格子画脚本原件的颜色（逐字节原样），不同才按 `positions` 从新色图重新取色，透明度保留脚本的。
    """

    def __init__(self, cmap, positions: list) -> None:
        self.cmap = cmap
        self.positions = list(positions)


#: 色带的一段算「在色图上」：RGB 每个通道与色图某一格相差不超过这么多（8 位量化的两级）
_RAMP_TOL = 2.0 / 255.0
#: 至少这么多个不同的色图格——两三块同色系的纯色不是色带
_RAMP_MIN_STEPS = 3
#: 铺开色图全长的比例下限
_RAMP_MIN_SPAN = 0.25


def _fill_rgba(a):
    """artist 看得见的**单一**填充色（RGBA）；不填充、全透明、或一个 Collection 里不止一种面色回 None。"""
    if isinstance(a, Patch):
        if not a.get_fill():
            return None
        c = mcolors.to_rgba(a.get_facecolor())
    elif isinstance(a, Collection) and not isinstance(a, LineCollection):
        fc = np.asarray(a.get_facecolor(), dtype=float)
        if fc.ndim != 2 or len(fc) != 1:
            return None
        c = tuple(float(x) for x in fc[0])
    else:
        return None
    return c if c[3] > 0 else None


def colormap_ramp(frozen: FrozenLegendHandle, cmap) -> list | None:
    """定格的这一格是不是 `cmap` 的一段色带：是就回每个 artist 在色图上的位置（见 `ColormapRamp`）。"""
    n = int(getattr(cmap, "N", 0) or 0)
    if n < _RAMP_MIN_STEPS:
        return None
    lut = np.asarray(cmap(np.arange(n)), dtype=float)[:, :3]
    positions: list = []
    steps: set[int] = set()
    for a in frozen.artists:
        c = _fill_rgba(a)
        if c is None:
            positions.append(None)
            continue
        d = np.abs(lut - np.asarray(c[:3])).max(axis=1)
        i = int(d.argmin())
        if d[i] > _RAMP_TOL:
            return None  # 有一段不在这个色图上：不是它的色带（不伪造关联）
        positions.append((i + 0.5) / n)
        steps.add(i)
    if len(steps) < _RAMP_MIN_STEPS or (max(steps) - min(steps)) / (n - 1) < _RAMP_MIN_SPAN:
        return None
    return positions


def _same_cmap(a, b) -> bool:
    if a is b:
        return True
    try:
        return a.N == b.N and np.array_equal(a(np.arange(a.N)), b(np.arange(b.N)))
    except Exception:  # noqa: BLE001 — 比不出来就当不同（重新取色，结果仍是这个色图的颜色）
        return False


def bind_colormap_swatches(leg: Legend, candidates: list[tuple[str, object]]) -> None:
    """给没有源、定格了的格子找它画的是**谁的色图**（instrument 时跑一次，紧跟 `bind_legend_entries`）。

    `candidates` 是 (gid, 映射图元)：此刻真在按数组上色、色图可编辑的网格 / 位图 / 散点。
    认出来的项有了源（`source_gid` 指向那块图元）、脚本原样是 `follow_source`：界面上是一条普通的
    「链接到」，断开 = 色带回到脚本画的颜色、不再随色图变。几块图元都对得上、又不是同一个色阶
    （共用 norm 对象，见 `colorbarmodel.scale_siblings`）时不绑——绑错一条比不绑更坏。
    """
    model = legend_entries(leg)
    if model is None:
        return
    for j in range(model.n):
        if model.sources[j] is not None or model.frozen[j] is None:
            continue
        hits = []
        for gid, art in candidates:
            try:
                cmap = art.get_cmap()
                pos = colormap_ramp(model.frozen[j], cmap)
            except Exception:  # noqa: BLE001 — 认不出就不认
                pos = None
            if pos is not None:
                hits.append((gid, art, cmap, pos))
        if not hits or len({id(getattr(h[1], "norm", None)) for h in hits}) != 1:
            continue
        gid, art, cmap, pos = hits[0]
        model.sources[j] = art
        model.source_gids[j] = gid
        model.default_binding[j] = "follow_source"
        model.ramps[j] = ColormapRamp(cmap, pos)


def _sync_ramp(leg: Legend, k: int, model: LegendEntries, j: int) -> None:
    """色带那一格按源此刻的色图上色（跟随中）；断开了、或色图没变，就是脚本原件的颜色。

    派生显示，与 `sync_legends` 其余部分一样不进 applied：每轮 apply 的尾部从模型现算，
    热态与全量重放是同一个结果；撤销色图 / 断开之后退回原件颜色也走这一条。"""
    ramp, frozen = model.ramps[j], model.frozen[j]
    boxes = _entry_boxes(leg)
    if k >= len(boxes):
        return
    kids = list(boxes[k][0].get_children())
    if len(kids) != len(frozen.artists):
        return
    cmap = None
    if model.effective_binding(j) == "follow_source":
        cur = model.sources[j].get_cmap()
        if not _same_cmap(cur, ramp.cmap):
            cmap = cur
    for a, orig, t in zip(kids, frozen.artists, ramp.positions):
        if t is None:
            continue
        if cmap is None:
            a.set_facecolor(orig.get_facecolor())
        else:
            alpha = _fill_rgba(orig)[3]
            a.set_facecolor((*(float(x) for x in cmap(t)[:3]), alpha))


def _is_cell_transform(t, box) -> bool:
    """`t` 就是这一格的变换：`DrawingArea.get_transform()` 每次现拼 `dpi_transform + offset_transform`，
    按**对象身份**认这两个成员，不按数值比——定格判定跑在还没排版的图例上，那时格子变换在数值上
    恰好是单位阵，按值比会把 Collection 自带的 IdentityTransform 也认成「挂在格子上」（散点式示意
    的主变换被换掉，点被放大到格子外）。"""
    return (
        getattr(t, "_a", None) is box.dpi_transform
        and getattr(t, "_b", None) is box.offset_transform
    )


def _cell_transform_mode(a, box):
    """artist 靠哪一个变换画在这一格的坐标里：主变换（`main`）；Collection 也可以只靠**偏移**变换
    （`offset_transform=trans` 定位、marker 尺寸按点——散点式的示意）；两者都是（`both`）。都不是
    回 None：没法按新格子等比铺，这一格不定格（#544 评审：只认主变换会把用偏移定位的自定义
    handler 整格拒掉，重建时又塌成第一个 artist）。"""
    main = _is_cell_transform(Artist.get_transform(a), box)
    offset = False
    if isinstance(a, Collection):
        # 读**原始**属性，不调 `get_offset_transform()`：那个 getter 在属性为 None 时会顺手写进一个
        # IdentityTransform——判定跑在活的图例对象上，一读就改了原样（误差棒的竖线组当场画偏）
        offset = _is_cell_transform(getattr(a, "_offset_transform", None), box)
    if main and offset:
        return "both"
    if main:
        return "main"
    if offset:
        return "offset"
    return None


def _legend_replace_handle(leg: Legend, k: int, orig, copy_of=None) -> bool:
    """把显示位 k 的示意线换成从 `orig` 现派生的那份。

    只动 handlebox 里的子 artist 与 `legend_handles[k]`，布局盒、文字、
    定位回调一概不碰——所以它不改包围盒，只改示意线本身的样子。
    `copy_of` 给了表示 `orig` 本身已经是一份示意线（快照），派生会把
    markerscale 再乘一次，事后把 markersize 放回。
    """
    boxes = _entry_boxes(leg)
    if k >= len(boxes):
        return False
    box = boxes[k][0]
    old = list(box.get_children())
    box._children.clear()  # noqa: SLF001 — DrawingArea 没有 remove_artist
    fresh = legend_fresh_handle(leg, orig, box)
    if fresh is None:
        box._children.extend(old)  # noqa: SLF001 — handler 造不出来就保留原样
        return False
    if copy_of is not None and isinstance(fresh, Line2D) and isinstance(copy_of, Line2D):
        fresh.set_markersize(copy_of.get_markersize())
    idx = [i for i, h in enumerate(leg.legend_handles) if h is not None]
    if k < len(idx):
        leg.legend_handles[idx[k]] = fresh
    return True


def figure_level_legends(fig) -> list[Legend]:
    """`fig.legend()` 与每个 SubFigure（含嵌套）的 `sf.legend()`——与 `manifest._register_figure_level`
    登记的是同一批：登记了却不在这里，跟随源对象之类的派生就漏掉它们（#1887 评审）。"""
    out = list(getattr(fig, "legends", []) or [])
    for sub in getattr(fig, "subfigs", []) or []:
        out += figure_level_legends(sub)
    return out


def _all_legends(fig) -> list[Legend]:
    """figure 上全部图例：figure / SubFigure 级的 + 每个 axes 的（含插图 / 次坐标轴——
    `fig.axes` 里没有它们，遍历权威只有 `axestraversal.ordered_axes` 一处）。"""
    out = figure_level_legends(fig)
    for ax in ordered_axes(fig)[0]:
        leg = ax.get_legend()
        if leg is not None:
            out.append(leg)
    return out


def sync_legends(state: RebuildState) -> None:
    """让每个 `follow_source` 的图例项与它的源对象一致（在 `apply` 尾部跑）。

    派生显示：这一步**不写文档、不进 applied**，只把图中源对象此刻的样子
    重新派生到示意线上。源没变时派生结果与现状逐字节相同，所以无条件跑
    也是幂等的；有 handle_* override 的项（custom）不在这里被碰。
    """
    for leg in _all_legends(state.fig):
        _sync_row_padding(leg)
        model = legend_entries(leg)
        if model is None:
            continue
        if hasattr(leg, "_tavotto_tab_rows") and model.texts:
            # A tabbed key and its heading share a typeface. A font-size
            # edit still belongs exclusively to the heading or to the keys.
            family = model.texts[0].get_fontfamily()
            if all(text.get_fontfamily() == family for text in model.texts):
                leg.get_title().set_fontfamily(family)
        for k, j in enumerate(model.shown()):
            binding = model.effective_binding(j)
            try:
                if model.ramps[j] is not None:
                    _sync_ramp(leg, k, model, j)
                elif binding == "follow_source":
                    _legend_replace_handle(leg, k, model.base_of(j))
                    if j in model.styled_by_series:
                        model.style_by_series(j, model.handle_of(j))
                elif not model.has_style_override(j):
                    # custom 而没有 override：示意线该是脚本原样的样子（撤掉
                    # binding override 之后也退回脚本原样）。指纹相同就不动——
                    # 重派生不是免费的，也不该每一帧都换对象
                    base = model.pristine[j]
                    cur = model.handle_of(j)
                    if legend_handle_fingerprint(cur) != legend_handle_fingerprint(base):
                        _legend_replace_handle(leg, k, base, copy_of=base)
            except Exception as exc:  # noqa: BLE001 — 同步失败不拖垮渲染
                print(f"[legend] {model.gid_of(j)} 同步示意线失败: {exc}", file=sys.stderr)


def legend_proxy_names(fig) -> dict[int, str]:
    """{id(图中系列对象): 图例里与它**画得一模一样**的那个代理句柄的文字}（只用于显示名）。

    科研脚本常见写法：系列线 `ax.plot(..., color=c, marker=m)` 不写 label，图例另用
    `Line2D([], [], color=c, marker=m, label="pH=1")` 做代理句柄再 `ax.legend(handles=...)`
    （或多子图共用的 `fig.legend(handles=...)`）。线自己没有可显示的 label，元素树里就是一串
    「曲线 N」。这里在 instrument 时（脚本原样）把图例条目的文字借给样式精确一致的那条线。

    主语：**整张图**。图例 = 各子图的 `ax.get_legend()` + `fig.legends`；候选系列 = 全图所有子图里
    的曲线 / 散点（`ax.lines` / `ax.collections` 的活对象，按 `ordered_axes` 遍历）。任一张图例都可给
    任一子图里的系列命名（多子图常把共用图例挂在第一个子图上），**歧义一律按全图计数**——别的
    子图里有同样长相的系列（例如图例里那个句柄其实就是另一子图里带 label 的线），就说不清这个
    条目指的是谁（#1162 评审）。判据是两侧示意的 `_proxy_fingerprint`。

    保守到宁缺毋滥：
      - 同一指纹被全图多个系列对象命中（**含有自己 label 的**）→ 歧义，都不命名；
      - 同一系列在一张图例里命中多个条目、或撞上一格画了多个 artist 的条目 → 不命名；
      - 两张图例给同一系列的文字不同 → 不命名；
      - 不按位置 / 相邻猜。
    只改显示名，不动 gid、不动任何字段。
    """
    axes, _, _ = ordered_axes(fig)  # 与 instrument 同一个遍历权威
    series = [
        art
        for ax in axes
        for art in [*ax.lines, *ax.collections]
        if isinstance(art, Line2D | PathCollection)
    ]
    legends = [ax.get_legend() for ax in axes if ax.get_legend() is not None]
    legends += figure_level_legends(fig)
    named: dict[int, set[str]] = {}
    for leg in legends:
        for sid, text in _names_from_legend(leg, series).items():
            named.setdefault(sid, set()).add(text)
    return {sid: next(iter(texts)) for sid, texts in named.items() if len(texts) == 1}


def _names_from_legend(leg, series: list) -> dict[int, str]:
    """一张图例对全图候选系列的借名结果（歧义按全部候选计数）；`legend_proxy_names` 的单图例步。"""
    handles = [h for h in getattr(leg, "legend_handles", []) if h is not None]
    texts = [t.get_text() for t in leg.get_texts()]
    n = min(len(handles), len(texts))
    # 每一格**实际画了几个 artist**：`legend_handles` 只留每格的第一个，一格画多个（`HandlerTuple`、
    # 误差棒 / 茎叶的 handler、用户自定义 handler）时只比第一个会把长相不同的两格判成一样。
    # 按画出来的格数判，不按 handler 类型列名单（#1162 评审连报自定义 handler、HandlerTuple 两轮）。
    # 格子结构说不清（数目对不上）就整张不借名。
    counts = _legend_cell_artist_counts(leg)
    if counts is None or len(counts) < n:
        return {}
    entries: list[tuple[tuple, str, bool]] = []
    for h, text, k in zip(handles[:n], texts[:n], counts[:n], strict=True):
        entries.append((_proxy_fingerprint(h), text, k != 1))
    if not entries:
        return {}
    from matplotlib.offsetbox import DrawingArea  # noqa: PLC0415 — worker 侧有科学栈

    fp_of: dict[int, tuple] = {}
    multi_src: set[int] = set()
    width, height, descent = _legend_handle_box_geometry(leg)
    for art in series:
        # 派生进一个**自己的**格子再数：系列这一侧的 handler 也可能一格画多个 artist，
        # `legend_fresh_handle` 只回第一个。两侧都恰好一个 artist 才可能借名（#1162 评审）
        box = DrawingArea(width=width, height=height, xdescent=0.0, ydescent=descent)
        box.set_figure(_owning_figure(leg))
        try:
            fresh = legend_fresh_handle(leg, art, box)
        except Exception:  # noqa: BLE001 — 造不出示意线的对象不参与
            continue
        if fresh is not None:
            fp_of[id(art)] = _proxy_fingerprint(fresh)
            if len(box.get_children()) != 1:
                multi_src.add(id(art))  # 仍计入歧义计数，只是自己不借名
    out: dict[int, str] = {}
    for art in series:
        fp = fp_of.get(id(art))
        if fp is None or id(art) in multi_src:
            continue
        matched = [(text, multi) for efp, text, multi in entries if efp == fp]
        # 撞上一个多 artist 的格子 = 说不清它是不是这条系列的条目：歧义，不借名
        if len(matched) != 1 or matched[0][1]:
            continue
        if sum(1 for other in fp_of.values() if other == fp) != 1:
            continue
        out[id(art)] = matched[0][0]
    return out


#: `artist.properties()` 里**与示意长相无关**的键（`visible` 不在其中：`visible=False` 的代理在图例里只有字没有示意，长相不同；格内几何 `xydata` / `offsets` 也不在其中：两侧画进同样尺寸的格子，标准 handler 下逐位相同，自定义 handler 按源画出不同走向时据此分得开）：数据 / 位置 / 变换 / 裁剪 / 交互 / 身份 / 由数据
#: 派生的映射输入（映射结果已在 facecolor / edgecolor 里）。其余键一律参与比对——
#: matplotlib 以后新增的样式属性自动纳入，不用再逐维补（#1162 评审连报散点形状、半填充、
#: gapcolor / 线帽三轮后换成这个口径）。
_NON_GLYPH_PROPS = frozenset(
    {
        "agg_filter",
        "animated",
        "array",
        "axes",
        "bbox",
        "children",
        "clim",
        "clip_box",
        "clip_on",
        "clip_path",
        "cmap",
        "data",
        "datalim",
        "figure",
        "gid",
        "in_layout",
        "label",
        "markevery",
        "mouseover",
        "offset_transform",
        "path",
        "picker",
        "pickradius",
        "rasterized",
        "tightbbox",
        "transform",
        "transformed_clip_path_and_affine",
        "transforms",
        "url",
        "urls",
        "window_extent",
        "xdata",
        "ydata",
        "zorder",
    }
)


def _glyph_value(key: str, v):
    """把一个样式属性值规范成可比较的不可变值；认不出的对象回一个按身份的值（= 恒不相等，
    宁可不命名也不借错）。"""
    # 颜色先规范成 RGBA 再比：`"red"` 与 `"#ff0000"` 画出来一样（#1162 评审）
    if "color" in key and v is not None and not isinstance(v, bool):
        try:
            return tuple(np.round(mcolors.to_rgba_array(v), 4).ravel().tolist())
        except (ValueError, TypeError):
            pass
    if v is None or isinstance(v, bool | str | int):
        return v
    if isinstance(v, float):
        return round(v, 4)
    if isinstance(v, np.ndarray):
        return (v.shape, tuple(np.round(v.astype(float), 4).ravel().tolist()))
    if isinstance(v, list | tuple):
        return tuple(_glyph_value(key, x) for x in v)
    if hasattr(v, "vertices") and hasattr(v, "codes"):  # matplotlib Path
        codes = None if v.codes is None else tuple(int(c) for c in v.codes)
        return ("path", _glyph_value(key, v.vertices), codes)
    if hasattr(v, "get_marker") and hasattr(v, "get_fillstyle"):  # MarkerStyle
        return ("marker", _glyph_value(key, v.get_marker()), v.get_fillstyle())
    return ("object", id(v))


def _glyph_style(h) -> tuple:
    """示意的**全部可见样式**：`properties()` 去掉 `_NON_GLYPH_PROPS` 后逐键规范化。只给
    `legend_proxy_names` 用——不替换 `legend_handle_fingerprint`（它也是 `bind_legend_entries`
    的判据，换了会挪动存量图例的绑定）。两侧都是 matplotlib 同一个 handler 派生的示意，
    口径一致，可直接比。取不到属性就回按身份的值（恒不相等）。"""
    try:
        props = h.properties()
    except Exception:  # noqa: BLE001 — 说不清长相的示意不参与借名
        return (type(h).__name__, ("object", id(h)))
    return (
        type(h).__name__,
        tuple((k, _glyph_value(k, props[k])) for k in sorted(props) if k not in _NON_GLYPH_PROPS),
    )


def _legend_cell_artist_counts(leg) -> list[int] | None:
    """图例每一格（按条目顺序）画出来的 artist 个数；结构说不清返回 None。

    matplotlib 把条目按列依次排进 `_legend_handle_box`（HPacker → 每列一个 VPacker → 每项
    HPacker，内含一个 DrawingArea 与一个 TextArea——`markerfirst=False` 时文字在前），按列展开即
    条目顺序；DrawingArea 的 children 就是 handler 为这一格画的全部 artist（3.8.4 / 3.10.9 实测
    结构一致）。按**类型**取 DrawingArea，不按位置（#1162 评审）；一项里不是恰好一个就当说不清。"""
    from matplotlib.offsetbox import DrawingArea  # noqa: PLC0415 — worker 侧有科学栈

    try:
        counts = []
        for col in leg._legend_handle_box.get_children():
            for item in col.get_children():
                areas = [c for c in item.get_children() if isinstance(c, DrawingArea)]
                if len(areas) != 1:
                    return None
                counts.append(len(areas[0].get_children()))
        return counts
    except Exception:  # noqa: BLE001 — 私有布局变了就当说不清
        return None


def _proxy_fingerprint(h) -> tuple:
    """借名比对用的指纹 = 共享指纹 ∪ 全部可见样式。共享指纹里有 `properties()` 拿不到的私有事实
    （`_dash_key`：自定义虚线序列被 matplotlib 规范成 "--"），`_glyph_style` 覆盖其余所有可见
    属性；两者都相等才算长相一致（#1162 评审）。"""
    return (legend_handle_fingerprint(h), _glyph_style(h))


def _source_label(art) -> str:
    try:
        return str(art.get_label())
    except Exception:  # noqa: BLE001 — 没有 label 的对象就当空
        return ""


def bind_legend_entries(
    leg: Legend,
    candidates: list[tuple[str, object]],
    auto_handles: list,
    bars: list[tuple[str, object]] = (),
) -> None:
    """给一个图例的每一项找**源对象**（instrument 时跑一次，override 之前）。

    `candidates` 是 (gid, 图中对象) —— 曲线 / 散点 / 填充 / 柱系列容器 / 误差棒
    容器……；`auto_handles` 是 `get_legend_handles_labels()` 此刻会给出的那份
    （不带 handles 参数的 `ax.legend()` 就是按它的顺序建的）。

    判据（每一项独立）：先拿每个候选按 matplotlib 自己的 handler 派生一份示意
    线取指纹，再与图例上现有的示意线比：

      1. 指纹 + label 都相等且唯一 → follow_source；
      2. 只有指纹相等且唯一 → follow_source（脚本把 labels 单独传了）；
      3. 只有 label 相等且唯一（类型一致）→ custom：源找到了，但示意线与源
         不一致——脚本在 `legend()` 之后改过示意线，或改过源。这种项默认
         **不跟随**：跟随等于改掉脚本此刻画出来的东西；
      4. 多个候选并列 → 只在 `auto_handles` 位置对得上时选它，否则不绑
         （**不伪造绑定**：绑错一条比不绑更坏）。

    `bars` 是脚本逐柱分了颜色的柱组里的单根柱（ADR 0210 修订 2026-12-11，`manifest._legend_bar_candidates`）：一种颜色一项图例时，
    每一项说的是某一种颜色的柱，不是整条系列。它们排在 `candidates` 之后，只在两种情况下用，存量绑定不动：
    指纹 + label 与某一根柱都相等且唯一、而系列没有这样的（`ax.bar(..., label=[...])`）；或系列里**一个候选都没有**（几条并列分不清的不算，照旧不绑），
    而指纹与其中一种颜色的柱唯一相等（手写的 `Patch` 图例）。
    """
    model = legend_entries(leg)
    if model is None:
        return

    def _fresh(pairs) -> list[tuple[str, object, tuple | None]]:
        out: list[tuple[str, object, tuple | None]] = []
        for gid, art in pairs:
            try:
                h = legend_fresh_handle(leg, art)
            except Exception:  # noqa: BLE001 — handler 造不出来的候选不参与
                h = None
            out.append((gid, art, None if h is None else legend_handle_fingerprint(h)))
        return out

    fresh = _fresh(candidates)
    fresh_bars = _fresh(bars)
    auto_ids = [id(a) for a in auto_handles] if len(auto_handles) == model.n else []

    def _positional(pool, j):
        if j < len(auto_ids):
            hit = [c for c in pool if id(c[1]) == auto_ids[j]]
            if len(hit) == 1:
                return hit[0]
        return None

    for j in range(model.n):
        fp = model.orig_fp[j]
        label = model.orig_labels[j]
        by_fp = [c for c in fresh if c[2] == fp]
        by_label = [
            c
            for c in fresh
            if c[2] is not None and c[2][0] == fp[0] and _source_label(c[1]) == label
        ]
        both = [c for c in by_fp if c in by_label]
        pick, binding = None, "custom"
        if len(both) == 1:
            pick, binding = both[0], "follow_source"
        elif len(both) > 1:
            pick, binding = _positional(both, j), "follow_source"
        elif len(by_fp) == 1:
            pick, binding = by_fp[0], "follow_source"
        elif len(by_fp) > 1:
            pick, binding = _positional(by_fp, j), "follow_source"
        elif len(by_label) == 1:
            pick, binding = by_label[0], "custom"
        elif len(by_label) > 1:
            pick, binding = _positional(by_label, j), "custom"
        bar_fp = [c for c in fresh_bars if c[2] == fp]
        bar_both = [c for c in bar_fp if _source_label(c[1]) == label]
        if not both and len(bar_both) == 1:
            pick, binding = bar_both[0], "follow_source"
        elif not by_fp and not by_label and len(bar_fp) == 1:
            # 系列里一个都对不上才轮到单根柱；「有几条系列并列、分不清」不算没找到，照旧不绑
            pick, binding = bar_fp[0], "follow_source"
        if pick is None:
            continue
        model.bind_source(j, pick[0], pick[1])
        model.default_binding[j] = binding


def _on_axes(art) -> bool:
    """这个候选是不是**确实画在坐标轴上**的那个对象（不是只有样子的代理）。容器（柱系列 / 误差棒）看它在不在
    `ax.containers`；单个 artist 看它在不在所属坐标轴的子对象里。"""
    if isinstance(art, Artist):
        ax = getattr(art, "axes", None)
        return ax is not None and any(c is art for c in ax.get_children())
    for ax in _container_axes(art):
        if any(c is art for c in ax.containers):
            return True
    return False


def _container_axes(container) -> list:
    out: list = []
    try:
        for part in container:
            parts = part if isinstance(part, (list, tuple)) else [part]
            for a in parts:
                ax = getattr(a, "axes", None)
                if ax is not None and all(ax is not b for b in out):
                    out.append(ax)
    except TypeError:
        return []
    return out


def bind_verified_sources(leg: Legend, candidates: list[tuple[str, object]]) -> None:
    """**确证**每一项的来源（instrument 时跑一次，紧跟 `bind_legend_entries`；ADR 0219 §一「两档把握」）。

    依据只有一份：`figcapture.install_legend_capture` 在图例创建时记下的、这一项实际传入 matplotlib 的 handle
    对象。它按**对象身份**（`is`）恰好对上 `candidates` 里一个（与 0034 同一份候选：`ax.legend` 是**同一坐标轴**已登记的系列——twinx 另一根轴上的线不算；`fig.legend` / `sf.legend` 是该 (Sub)Figure 里的子图，见 `manifest._bind_legends`），
    且确实画在坐标轴上，才写 `verified_sources[j]` / `verified_gids[j]`。代理句柄（没加进坐标轴的
    `Line2D([], [])`）、tuple 句柄、别的面板的对象、没捕获到（老 worker / 观察失败 / 迭代器参数）一律不确证。
    **确证高于 0034 的猜测（ADR 0219 §四 修订 2026-12-02）**：0034 的编辑绑定（`sources` / `source_gids` / `default_binding`）
    是按样式指纹 / 标签 / 位置猜的；某项有确证来源、而 0034 绑的是**另一个对象**（或没绑）时，编辑绑定改指确证那条，
    `default_binding[j] = "custom"`——示意此刻并不跟确证来源一致（否则它就是同一条了），默认不跟随、外观保持脚本原样；
    之后「让图例跟随曲线」写入的 `binding = follow_source` 跟的才是核实过的那条曲线。典型：脚本在 `legend()` 之后把 A 的示意改成 B 的颜色，
    指纹把它猜成 B、`follow_source`，改 B 的颜色时 A 的示意跟着变。确证与 0034 是同一个对象时不动。
    色带（`ramps`）与定格的格子（`frozen`：脚本自己画的整格 / 有源的误差棒）的编辑绑定另有出处，**不改**（派生状态都留在原样，不留半截）。
    """
    model = legend_entries(leg)
    if model is None:
        return
    # 族模块不 import figcapture（`test_family_module_is_a_leaf`）：读函数从已加载的 figcapture 取——装捕获的那几处
    # （worker / bridge_runner / browser）都早已加载它；没加载（未装捕获）= 一律不确证
    pkg = __name__.rpartition(".")[0]  # worker 把引擎模块装在自己的包名下；平铺装载时没有包
    reader = getattr(
        sys.modules.get(f"{pkg}.figcapture" if pkg else "figcapture"),
        "captured_legend_handles",
        None,
    )
    if reader is None:
        return
    captured = reader(leg, [a for _g, a in candidates])
    if not isinstance(captured, tuple) or len(captured) != model.n:
        return
    for j, h in enumerate(captured):
        # 按身份比：脚本自己拼的 tuple 句柄（HandlerTuple）不会与任何候选是同一个对象
        hits = [] if h is None else [(g, a) for g, a in candidates if a is h]
        if len(hits) != 1 or not _on_axes(hits[0][1]):
            continue
        model.verified_sources[j] = hits[0][1]
        model.verified_gids[j] = hits[0][0]
        if (
            model.sources[j] is not hits[0][1]
            and model.ramps[j] is None
            and model.frozen[j] is None
            and j not in model.binding_override
        ):
            model.bind_source(j, *hits[0])
            model.default_binding[j] = "custom"


def legend_verified_gid(t: Text) -> str | None:
    """图例项 `t` 的确证来源 gid（见 `bind_verified_sources`）；没有确证 → None。"""
    entry = getattr(t, "_mm_legend_entry", None)
    if entry is None:
        return None
    model = legend_entries(entry[0])
    if model is None:
        return None
    return model.verified_gids[entry[1]]


_LEGEND_LAYOUT_ATTRS = {
    "ncol": "_ncols",
    "borderpad": "borderpad",
    "labelspacing": "labelspacing",
    "handlelength": "handlelength",
    "handletextpad": "handletextpad",
    "columnspacing": "columnspacing",
}


def _copy_text_look(dst: Text, src: Text) -> None:
    """把一段图例文字的**样子**（不含位置 / 变换）搬到新对象上。

    刻意不用 `Text.update_from`：它连 transform 一起抄，而图例文字的
    transform 属于它所在的 TextArea——抄过去整块图例文字会画到别处。
    """
    dst.set_color(src.get_color())
    dst.set_fontproperties(src.get_fontproperties().copy())
    dst.set_alpha(src.get_alpha())
    dst.set_visible(src.get_visible())
    dst.set_path_effects(src.get_path_effects())
    dst.set_linespacing(src._linespacing)  # noqa: SLF001


def _sync_row_padding(leg: Legend) -> None:
    if boxes := getattr(leg, "_tavotto_row_spaces", None):
        frame = leg.get_frame()
        painted = leg.get_frame_on() and (
            frame.get_facecolor()[3] > 0
            or (frame.get_edgecolor()[3] > 0 and frame.get_linewidth() > 0)
        )
        left, top, right, bottom = boxes
        edges = leg._tavotto_row_padding["painted" if painted else "clear"]
        left.width, top.height, right.width, bottom.height = (v * leg._fontsize for v in edges)


class _TypographicLegendRow(HPacker):
    """Reserve the selected font's vertical metrics while keeping larger labels and keys."""

    def __init__(self, leg, row, label, tabbed, measure):
        super().__init__(
            children=row.get_children(), pad=row.pad, sep=row.sep, align=row.align, mode=row.mode
        )
        self.leg = leg
        self.measure = measure
        self.label_area = label
        self.tabbed = tabbed
        self.set_figure(_owning_figure(row))

    def _get_bbox_and_child_offsets(self, renderer):
        _fit_row(self.leg, self)
        bbox, offsets = super()._get_bbox_and_child_offsets(renderer)
        label = self.label_area.get_children()[0]
        prop = label.get_fontproperties()
        ascent, descent = self.measure(prop)
        unit = renderer.points_to_pixels(prop.get_size_in_points())
        right = bbox.x1
        text = label.get_text()
        if self.tabbed and text.isprintable() and not label.get_usetex() and "$" not in text:
            # Tab stops and the frame reserve the sum of glyph advances. A
            # kerned pair such as "Ve" can use less ink than that allocation.
            advance = sum(
                renderer.get_text_width_height_descent(char, prop, ismath=False)[0] * count
                for char, count in Counter(text).items()
            )
            right += max(0, advance - self.label_area.get_bbox(renderer).width)
        return Bbox.from_extents(
            bbox.x0, min(bbox.y0, -unit * descent), right, max(bbox.y1, unit * ascent)
        ), offsets


class _FixedLineRow(HPacker):
    """Give a row the line its spacing was read against, whichever library draws it."""

    def __init__(self, leg, row, line):
        super().__init__(
            children=row.get_children(), pad=row.pad, sep=row.sep, align=row.align, mode=row.mode
        )
        self.leg = leg
        self.line = line
        self.set_figure(_owning_figure(row))

    def _get_bbox_and_child_offsets(self, renderer):
        bbox, offsets = super()._get_bbox_and_child_offsets(renderer)
        line = self.line * renderer.points_to_pixels(self.leg._fontsize)
        return Bbox.from_extents(bbox.x0, bbox.y0, bbox.x1, max(bbox.y1, bbox.y0 + line)), offsets


class _TabbedLegendRows(HPacker):
    """Line up keys at text tab stops, keeping the real cells and original entry indices."""

    def __init__(self, leg, box):
        columns = box.get_children()
        cells = [cell for column in columns for cell in column.get_children()]
        super().__init__(children=cells, pad=0, sep=box.sep)
        self.set_figure(leg.figure)
        self.line_gap = columns[0].sep if columns else 0
        model = legend_entries(leg)
        order = model.order if model else list(range(len(cells)))
        visible = model.shown() if model else order
        indices = {j: k for k, j in enumerate(visible)}
        # A hidden swatch closes the gap on its own line. It never draws
        # a key from a different line up into the vacant space.
        self.rows = [
            [indices[j] for j in row if j in indices]
            for row in leg._tavotto_tab_rows(order, leg._ncols)
            if any(j in indices for j in row)
        ]

    def _get_bbox_and_child_offsets(self, renderer):
        boxes = [cell.get_bbox(renderer) for cell in self.get_children()]
        if not boxes:
            return Bbox.from_bounds(0, 0, 0, 0), []
        gap = renderer.points_to_pixels(self.sep)
        step = renderer.points_to_pixels(self.line_gap)
        # Only labels followed by another key advance a tab stop. In an
        # uneven table a long final entry can extend under the next column.
        advance = [0.0] * max(map(len, self.rows))
        for row in self.rows:
            for column, k in enumerate(row[:-1]):
                advance[column] = max(advance[column], boxes[k].width + gap)
        top = max(boxes[k].y1 for k in self.rows[0])
        width, bottom = 0.0, top
        offsets = [None] * len(boxes)
        for row in self.rows:
            baseline = bottom - max(boxes[k].y1 for k in row)
            left = 0.0
            for column, k in enumerate(row):
                offsets[k] = (left - boxes[k].x0, baseline)
                width = max(width, left + boxes[k].width)
                left += advance[column]
            bottom = baseline + min(boxes[k].y0 for k in row) - step
        return Bbox.from_extents(0, bottom + step, width, top), offsets


class _LegendHeading(HPacker):
    """Align a title to the first text line, keeping its type independent of the keys."""

    def __init__(self, leg):
        super().__init__(children=[leg._legend_title_box], pad=0, sep=0, align="baseline")
        self.measure = leg._tavotto_measure
        self.body_size = leg._fontsize
        padding = getattr(leg, "_tavotto_row_padding", None)
        self.leading = padding["clear"][1] if padding else 0

    def get_visible(self):
        return self.get_children()[0].get_visible()

    def _get_bbox_and_child_offsets(self, renderer):
        bbox, offsets = super()._get_bbox_and_child_offsets(renderer)
        title = self.get_children()[0].get_children()[0]
        font = title.get_fontproperties()
        unit = renderer.points_to_pixels(max(self.body_size, font.get_size_in_points()))
        top, bottom = self.measure(font)
        # The first line's clear space was already measured in body units.
        # When a heading is larger, include only its additional leading.
        leading = (unit - renderer.points_to_pixels(self.body_size)) * self.leading
        return Bbox.from_extents(
            bbox.x0,
            min(bbox.y0, -unit * bottom),
            bbox.x1,
            max(bbox.y1, unit * top) + leading,
        ), offsets


#: The line of the face the native sample sizes were measured with (Arial): up, down, gap.
_MEASURED_LINE = (0.905, 0.212, 0.033)


def _label_line(leg: Legend, row):
    """The row's label font and its Windows line, when the face states one."""
    label = next((c for c in row.get_children() if isinstance(c, TextArea)), None)
    measure = getattr(leg, "_tavotto_line", None)
    if label is None or measure is None:
        return None, None
    prop = label.get_children()[0].get_fontproperties()
    return prop, measure(prop)


class _Offset(HPacker):
    """A row, or all rows, drawn aside inside the box as it was packed."""

    def __init__(self, leg, children, like, moves, *, lower=False):
        super().__init__(
            children=children,
            pad=like.pad if like else 0,
            sep=like.sep if like else 0,
            align=like.align if like else "baseline",
        )
        self.set_figure(_owning_figure(leg))
        self.leg = leg
        self.moves = moves
        self.lower = lower

    def _drop_change(self, renderer):
        """How much further down this face sits than the one the drop states."""
        columns = self.leg._legend_handle_box.get_children()
        row = next((r for column in columns for r in column.get_children()), None)
        prop, line = _label_line(self.leg, row) if row else (None, None)
        if line is None:
            return 0
        _, height, descent = renderer.get_text_width_height_descent("lp", prop, ismath=False)
        em = renderer.points_to_pixels(prop.get_size_in_points())
        ascent, below, _ = _MEASURED_LINE
        return ((line[0] - line[1]) - (ascent - below) - (height - 2 * descent) / em + 0.509) / 2

    def _get_bbox_and_child_offsets(self, renderer):
        if not self.lower:
            _fit_row(self.leg, self)
        bbox, offsets = super()._get_bbox_and_child_offsets(renderer)
        unit = renderer.points_to_pixels(self.leg._fontsize)
        offsets = list(offsets)
        for index, (dx, dy) in self.moves.items():
            x, y = offsets[index]
            if self.lower:
                dy -= self._drop_change(renderer)
            offsets[index] = (x + dx * unit, y + dy * unit)
        return bbox, offsets


def _fit_row(leg: Legend, row) -> None:
    """Draw the row's key at the source's sample size for the label's own face."""
    ink = getattr(leg, "_tavotto_sample_ink", None)
    spec = getattr(leg, "_tavotto_sample_box", None)
    if not (ink or spec):
        return
    _, line = _label_line(leg, row)
    face = sum(line) / sum(_MEASURED_LINE) if line else 1
    shift, stretch, high, *rise = spec or (0, 1, 0)
    shift *= leg._fontsize
    rise = sum(rise) * leg._fontsize
    for box in row.get_children():
        for artist in getattr(box, "get_children", list)():
            _fit_sample(leg, box, artist, shift, stretch, high * face, ink and ink * face, rise)


def _fit_sample(leg, box, artist, shift, stretch, high, ink, rise) -> None:
    """Resize one key artist from its packed geometry, without moving rows or names."""

    def across(x):
        return box.width / 2 + shift + (x - box.width / 2) * stretch

    if type(artist) is Rectangle:
        if not hasattr(artist, "_tavotto_full"):
            artist._tavotto_full = artist.get_bbox().bounds
        left, bottom, width, height = artist._tavotto_full
        new = high * leg._fontsize if high else height * (ink or 1)
        artist.set_bounds(across(left), bottom + (height - new) / 2 + rise, width * stretch, new)
    elif share := getattr(artist, "_tavotto_ring_share", None):
        # 同心椭圆：最外圈填满色块的位置，里面几圈按比例缩
        if not hasattr(artist, "_tavotto_full"):
            size = artist.get_width() / share, artist.get_height() / share
            artist._tavotto_full = (*artist.get_center(), *size)
        x, y, width, height = artist._tavotto_full
        new = high * leg._fontsize if high else height * (ink or 1)
        artist.set_center((across(x), y + rise))
        artist.set_width(width * stretch * share)
        artist.set_height(new * share)
    elif stretch != 1 and isinstance(artist, Line2D):
        if not hasattr(artist, "_tavotto_full"):
            artist._tavotto_full = list(artist.get_xdata())
        artist.set_xdata([across(x) for x in artist._tavotto_full])


def build_row_layout(leg: Legend) -> None:
    """Apply the declared line boxes and outer insets to a freshly constructed legend."""
    if hasattr(leg, "_tavotto_title_gap"):
        leg._legend_box.sep = leg._tavotto_title_gap * leg._fontsize
    tabbed = hasattr(leg, "_tavotto_tab_rows")
    if getattr(leg, "_tavotto_label_metrics", None) == "typographic":
        for column in leg._legend_handle_box.get_children():
            rows = column.get_children()
            for index, row in enumerate(rows):
                label = next(child for child in row.get_children() if isinstance(child, TextArea))
                rows[index] = _TypographicLegendRow(leg, row, label, tabbed, leg._tavotto_measure)

    if line := getattr(leg, "_tavotto_row_line", None):
        for column in leg._legend_handle_box.get_children():
            rows = column.get_children()
            for index, row in enumerate(rows):
                rows[index] = _FixedLineRow(leg, row, line)

    if getattr(leg, "_tavotto_stacked_keys", False):
        for column in leg._legend_handle_box.get_children():
            rows = column.get_children()
            for index, row in enumerate(rows):
                rows[index] = VPacker(
                    children=row.get_children(), align="left", pad=0, sep=0.1 * leg._fontsize
                )
                rows[index].set_figure(leg.figure)

    contents = leg._legend_handle_box
    if tabbed:
        if leg._ncols > 1:
            contents = _TabbedLegendRows(leg, contents)
        # Keep the actual title artist so set_title and the title inspector
        # still operate on the same TextArea through a body-size rebuild.
        leg._legend_box.get_children().remove(leg._legend_title_box)
        contents = VPacker(
            children=[_LegendHeading(leg), contents], align="left", pad=0, sep=leg._legend_box.sep
        )
    offset = getattr(leg, "_tavotto_row_offset", None)
    sampled = getattr(leg, "_tavotto_sample_ink", None) or getattr(leg, "_tavotto_sample_box", None)
    if offset or sampled:
        for column in leg._legend_handle_box.get_children():
            rows = column.get_children()
            for index, row in enumerate(rows):
                if type(row) is HPacker:
                    moves = {1: (offset[0], 0)} if offset else {}
                    rows[index] = _Offset(leg, row.get_children(), row, moves)
    if offset:
        contents = _Offset(leg, [contents], None, {0: (0, -offset[1])}, lower=True)

    if hasattr(leg, "_tavotto_row_padding"):
        from matplotlib.offsetbox import DrawingArea

        left, top, right, bottom = (DrawingArea(0, 0) for _ in range(4))
        rows = HPacker(children=[left, contents, right], align="baseline", pad=0, sep=0)
        contents = VPacker(children=[top, rows, bottom], align="left", pad=0, sep=0)
        leg._tavotto_row_spaces = (left, top, right, bottom)
        _sync_row_padding(leg)
    if contents is not leg._legend_handle_box:
        contents.set_figure(leg.figure)
        children = leg._legend_box.get_children()
        children[children.index(leg._legend_handle_box)] = contents


def source_visible(source) -> bool:
    """Read the series display state before masking any zero cells or whole layers."""
    from matplotlib.container import BarContainer, ErrorbarContainer

    if isinstance(source, BarContainer):
        return any(rect.get_visible() for rect in source.patches)
    if isinstance(source, ErrorbarContainer):
        return any(part.get_visible() for part in source.get_children())
    if isinstance(source, list):
        return any(source_visible(item) for item in source)
    return not hasattr(source, "get_visible") or source.get_visible()


def follow_visibility(leg: Legend, state: RebuildState) -> tuple[float, float] | None:
    """Collapse rows owned by hidden plots in a fresh declarative render.

    This is a derived view. A new replay starts with the authored rows and
    explicit entry edits, so a restored plot cannot undo a manually hidden row.
    """
    model = legend_entries(leg)
    if model is None:
        return
    hidden = {
        j
        for j in model.shown()
        if (source := model.sources[j]) is not None
        and not source_visible(source)
        and not source_visible(model.overlays.get(j, []))
    }
    if not hidden:
        return
    # Keep the already-synchronised handles for inspectors and replay, even
    # if an edit changed the ink and hid the plot in the same operation.
    model.collapsed_handles = {j: model.handle_of(j) for j in hidden}
    if len(hidden) == len(model.shown()):
        # Keep the dormant legend's geometry and its indexed text objects.
        # A zero-row rebuild can leave a zero-size box with no editable owner.
        model.hidden.update(hidden)
        leg.set_visible(False)
        return
    # A free legend is stored at its lower-left corner. Preserve the top
    # of the full set of rows as it shrinks. Named anchors already reflow.
    cfg = legend_pos_cfg(leg)
    frac = cfg["loc_frac"]
    import io

    from matplotlib.backends.backend_svg import RendererSVG

    width, height = leg.get_figure().get_size_inches() * 72
    renderer = RendererSVG(width, height, io.StringIO())
    full = leg.get_window_extent(renderer)
    model.hidden.update(hidden)
    rebuild_legend(leg, state)
    if frac is not _POS_UNSET:
        delta = leg.get_window_extent(renderer).height - full.height
        # Integer page coordinates and a dragged fraction can differ by
        # one floating-point bit at a glyph's SVG rounding boundary.
        cfg["loc_frac"] = [frac[0], round(frac[1] + delta / height, 14)]
        apply_legend_pos_model(leg)
    return full.width / width, full.height / height


def rebuild_legend(leg: Legend, state: RebuildState) -> None:
    """按条目模型重排图例盒（列数 / 间距 / 顺序 / 隐藏都走这一条）。

    素材：跟随的项拿**源对象**重新派生（与 `ax.legend()` 同一条路，误差棒
    仍是误差棒、markerscale 只乘一次）；其余拿它的脚本原样快照——快照
    上 markerscale 已经乘过，重派生会再乘一次，所以事后把 markersize 放回。
    文字对象整批换新：样子从旧对象搬过去，gid / 模型 / override 由
    `_reindex_legend_children` 接上。参数全回到脚本原样时放回脚本自己的盒（`ScriptLegendBox`）。
    """
    model = legend_entries(leg)
    if model is None:
        return
    restored = model.script_box.applies(leg, model)
    if restored and leg._legend_box is model.script_box.parts["_legend_box"]:  # noqa: SLF001
        return  # 脚本的盒还在用、参数也没变：没有要重排的
    shown = model.shown()
    handles = [model.base_of(j) for j in shown]
    labels = [model.texts[j].get_text() for j in shown]
    old_texts = {j: model.texts[j] for j in shown}
    if restored:
        # 旧对象里可能就是脚本盒自己的 Text（隐藏过的项一直留着它），`put_back` 会把它还原成
        # 脚本样子，整组广播的字号就丢了——先把此刻的样子另存一份
        for j, t in old_texts.items():
            old_texts[j] = Text()
            _copy_text_look(old_texts[j], t)
    title = leg.get_title()
    title_text = title.get_text()
    title_fp = title.get_fontproperties().copy()
    title_color, title_alpha = title.get_color(), title.get_alpha()
    title_spacing = title._linespacing  # noqa: SLF001
    if restored:
        model.script_box.put_back(leg, model, labels)
    else:
        leg._init_legend_box(handles, labels)  # noqa: SLF001
        build_row_layout(leg)
    # _init_legend_box 会换掉 _legend_box，定位回调必须重挂——
    # 否则图例内容画在默认偏移上（导出里整块消失）
    leg._legend_box.set_offset(leg._findoffset)  # noqa: SLF001
    # 标题：`set_title(prop=None)` 会让新标题退回默认字号，脚本的
    # title_fontsize 就丢了——把旧标题的字体属性一起带过去
    leg.set_title(title_text, prop=title_fp)
    leg.get_title().set_color(title_color)
    leg.get_title().set_alpha(title_alpha)
    leg.get_title().set_linespacing(title_spacing)
    new_handles = [h for h in leg.legend_handles if h is not None]
    for k, j in enumerate(shown if not restored else ()):
        if model.effective_binding(j) != "follow_source" and k < len(new_handles):
            fresh, copy = new_handles[k], model.pristine[j]
            if isinstance(fresh, Line2D) and isinstance(copy, Line2D):
                fresh.set_markersize(copy.get_markersize())
    for k, t in enumerate(leg.get_texts()):
        if k < len(shown):
            _copy_text_look(t, old_texts[shown[k]])
    _reindex_legend_children(leg, state)


def _legend_rebuild_setter(prop: str):
    """ncol / borderpad / labelspacing / handlelength / handletextpad /
    columnspacing 是构建期参数，改动需要重排整个图例盒。"""
    attr = _LEGEND_LAYOUT_ATTRS[prop]

    def setter(leg: Legend, v, state) -> None:
        setattr(leg, attr, int(v) if prop == "ncol" else float(v))
        rebuild_legend(leg, state)

    setter._needs_state = True  # noqa: SLF001
    return setter


def _legend_entry_order(leg: Legend) -> list[int]:
    model = legend_entries(leg)
    return list(model.order) if model is not None else list(range(len(leg.get_texts())))


def _set_legend_entry_order(leg: Legend, v, state) -> None:
    """图例条目重排：value 是原始序号的排列（缺漏的按原序补尾）。"""
    model = legend_entries(leg)
    if model is None:
        return
    n = model.n
    idx = []
    for i in v or []:
        i = int(i)
        if 0 <= i < n and i not in idx:
            idx.append(i)
    idx += [i for i in range(n) if i not in idx]
    model.order = idx
    rebuild_legend(leg, state)


_set_legend_entry_order._needs_state = True  # noqa: SLF001


def _frame_rounded(leg: Legend) -> bool:
    return isinstance(leg.get_frame().get_boxstyle(), BoxStyle.Round)


def _set_frame_rounded(leg: Legend, v) -> None:
    pad = getattr(leg, "_tavotto_frame_outset", 0)
    if bool(v):
        leg.get_frame().set_boxstyle("round", pad=pad, rounding_size=0.2)
    else:
        leg.get_frame().set_boxstyle("square", pad=pad)


# ---- 条目级 handler（挂在 legend_text 上）----
def _entry_visible_get(t: Text) -> bool:
    model, j = _entry_of(t)
    return j not in model.hidden


def _entry_visible_set(t: Text, v, state) -> None:
    model, j = _entry_of(t)
    model.set_hidden(j, not bool(v))
    rebuild_legend(model.leg, state)


_entry_visible_set._needs_state = True  # noqa: SLF001


def _entry_binding_get(t: Text):
    model, j = _entry_of(t)
    return model.binding_override.get(j)


def _entry_binding_set(t: Text, v) -> None:
    model, j = _entry_of(t)
    if v is None:
        model.binding_override.pop(j, None)
        return
    if v not in LEGEND_BINDINGS:
        raise ValueError(f"binding 只能是 {LEGEND_BINDINGS}，收到 {v!r}")
    if v == "custom" and model.effective_binding(j) == "follow_source":
        _detach_entry(model, j)
    model.binding_override[j] = str(v)


def _detach_entry(model: LegendEntries, j: int) -> None:
    """一个跟随中的项脱开：图例盒里那份活的示意线换成**脚本原样快照**的副本，
    随后落下的 handle_* override 写在它上面。

    不从源现派生（第一版的做法）：源此刻的样子不在文档里，重放时脱开点落在源的
    所有 override 之后，源随后变过的话热态 ≠ 重放（#414）。示意线 = 脚本原样 +
    文档里的 handle_*，两条路才是一张图；「定格此刻的样子」由前端在断开那一刻
    把五条样式写成 override 来兑现。
    """
    k = model.display_index(j)
    if k is not None:
        # 脚本原样是整格的（定格过）就换回整格；此刻绑定还没写成 custom，所以直接看 `frozen`
        base = model.frozen[j] if model.frozen[j] is not None else model.pristine[j]
        _legend_replace_handle(model.leg, k, base, copy_of=model.pristine[j])


def _entry_handle(t: Text):
    model, j = _entry_of(t)
    return model.handle_of(j)


def patch_ink(h: Patch):
    """色块示意的「颜色」：填充的取面色；不填充的（`histtype="step"`）取描边。"""
    return h.get_facecolor() if h.get_fill() else h.get_edgecolor()


def _handle_read(h, prop: str):
    """示意线的一条样式；类型不认这条 prop 就抛（manifest 不会发它）。"""
    if isinstance(h, Line2D):
        return {
            "handle_color": lambda: h.get_color(),
            "handle_linestyle": lambda: h.get_linestyle(),
            "handle_linewidth": lambda: float(h.get_linewidth()),
            "handle_marker": lambda: h.get_marker(),
            "handle_markersize": lambda: float(h.get_markersize()),
        }[prop]()
    if isinstance(h, Patch):
        return {"handle_color": lambda: patch_ink(h)}[prop]()
    if isinstance(h, Collection):
        return {
            "handle_color": lambda: (
                h.get_color() if isinstance(h, LineCollection) else h.get_facecolor()
            ),
        }[prop]()
    raise KeyError(prop)


def markers_in_line_color(h: Line2D) -> list[str]:
    """标记的填充 / 描边里，显式设过、且与此刻线色相同的那几条（`'auto'` / `'none'` 不算）。"""
    old = h.get_color()
    follow = []
    for name in ("markerfacecolor", "markeredgecolor"):
        raw = getattr(h, f"_{name}", None)
        if raw is None or (isinstance(raw, str) and raw.lower() in ("auto", "none")):
            continue
        try:
            if mcolors.same_color(raw, old):
                follow.append(name)
        except (ValueError, TypeError):
            continue
    return follow


def _line_set_color(h: Line2D, v) -> None:
    """示意线改色：显式设过、且与此刻线色相同的标记填充 / 描边跟着改；本来就不同的（白芯、'none'、另一种色）不动。
    以「此刻线色」为准所以撤销（新色 → 旧色）对称；'auto' 的本来就跟线走，不钉死。"""
    follow = markers_in_line_color(h)
    h.set_color(v)
    for name in follow:
        getattr(h, f"set_{name}")(v)


def _handle_write(h, prop: str, v) -> None:
    if isinstance(h, Line2D):
        {
            "handle_color": lambda: _line_set_color(h, v),
            "handle_linestyle": lambda: h.set_linestyle(v),
            "handle_linewidth": lambda: h.set_linewidth(float(v)),
            "handle_marker": lambda: h.set_marker(v),
            "handle_markersize": lambda: h.set_markersize(float(v)),
        }[prop]()
        return
    if isinstance(h, Patch):
        # 不填充的示意（`histtype="step"`）只有描边看得见
        {"handle_color": lambda: (h.set_facecolor if h.get_fill() else h.set_edgecolor)(v)}[prop]()
        return
    if isinstance(h, Collection):
        {
            "handle_color": lambda: (
                h.set_color(v) if isinstance(h, LineCollection) else h.set_facecolor(v)
            ),
        }[prop]()
        return
    raise KeyError(prop)


def _entry_handle_write(t: Text, prop: str, v) -> None:
    model, j = _entry_of(t)
    if model.effective_binding(j) == "follow_source":
        # 第一条 handle_* override 落下的这一刻它脱开跟随。`applied` 要到
        # setter 返回后才登记，所以这里还看得见「它刚才还在跟随」
        _detach_entry(model, j)
    if prop == "handle_color" and model.frozen_color_uniform(j):
        # 整格的（误差棒：竖线组 + 横杠 + 中线）：颜色落到这一格的每一个 artist 上，
        # 只改第一个的话其余几条退回脚本原色（#544 评审：先随源改色再断开）
        k = model.display_index(j)
        boxes = _entry_boxes(model.leg) if k is not None else []
        if k is not None and k < len(boxes):
            c = _single_color(v)
            for a in boxes[k][0].get_children():
                _recolor_cell_artist(a, c)
            return
    _handle_write(model.handle_of(j), prop, v)


def _single_color(v):
    """一种颜色。撤销时还原的是 `_handle_read` 存下的原样：示意线是 LineCollection（误差棒）时那是
    N×4 数组，整格里的 Line2D 吃不下——取第一行（#544 评审）。"""
    if isinstance(v, str):
        return v
    try:
        arr = np.asarray(v, dtype=float)
    except (TypeError, ValueError):
        return v
    if arr.ndim == 2 and len(arr):
        return tuple(arr[0])
    return v


def _visible(c) -> bool:
    """这一路颜色画出来看得见（alpha > 0）。"""
    rgba = _rgba(c)
    return isinstance(rgba, tuple) and rgba[3] > 0


def _recolor_cell_artist(a, v) -> None:
    """整格改色里的一个 artist：**只改看得见的那几路颜色**，看不见的（透明的面、`'none'` 的边）
    保持透明——只有描边的形状改完仍只有描边，只有面的仍没有边（#544 评审）。"""
    if isinstance(a, Line2D):
        a.set_color(v)
        if _visible(a.get_markeredgecolor()):
            a.set_markeredgecolor(v)
        if str(a.get_markerfacecolor()).lower() != "none" and _visible(a.get_markerfacecolor()):
            a.set_markerfacecolor(v)
    elif isinstance(a, LineCollection):
        a.set_color(v)
    elif isinstance(a, Patch):
        if a.get_fill() and _visible(a.get_facecolor()):
            a.set_facecolor(v)
        if _visible(a.get_edgecolor()):
            a.set_edgecolor(v)
    elif isinstance(a, Collection):
        if any(_visible(c) for c in a.get_facecolor()):
            a.set_facecolor(v)
        if any(_visible(c) for c in a.get_edgecolor()):
            a.set_edgecolor(v)


def _visible_colors(a) -> set:
    """一个 artist 画出来看得见的颜色（完全透明的不算）；认不出的类型回 None 当「不一致」。

    **透明度算在颜色里**（画出来的那个：artist 显式设了 alpha 就用它，否则用颜色自带的）：同一色相、透明度不同的一格（渐隐）
    不是「同一种颜色」——当成同色的话改色把每一段都变成不透明，撤销也还原不回各段的透明度（#544 评审）。"""
    out: set = set()
    art_alpha = a.get_alpha()

    def add(c) -> None:
        # 画出来的透明度按 Matplotlib 的规则算：artist 显式设了 alpha 就**替换**颜色自带的那个
        # （`to_rgba(color, alpha)`），不是相乘——相乘会凭空造出透明度差异（#544 评审）
        rgba = _rgba(c)
        if not isinstance(rgba, tuple):
            return
        alpha = rgba[3] if art_alpha is None else float(art_alpha)
        if alpha > 0:
            out.add((*rgba[:3], round(alpha, 4)))

    if isinstance(a, Line2D):
        add(a.get_color())
        if a.get_marker() not in (None, "None", "", " "):
            add(a.get_markeredgecolor())
            if str(a.get_markerfacecolor()).lower() != "none":
                add(a.get_markerfacecolor())
    elif isinstance(a, LineCollection):
        for c in a.get_colors():
            add(c)
    elif isinstance(a, Patch):
        if a.get_fill():
            add(a.get_facecolor())
        add(a.get_edgecolor())
    elif isinstance(a, Collection):
        for c in list(a.get_facecolor()) + list(a.get_edgecolor()):
            add(c)
    else:
        return None
    return out


def _mk_entry_handle_handler(prop: str) -> tuple:
    return (
        lambda t: _entry_handle_read(t, prop),
        lambda t, v: _entry_handle_write(t, prop, v),
    )


def _entry_handle_read(t: Text, prop: str):
    model, j = _entry_of(t)
    if prop == "handle_color":
        c = model.cell_color(j)
        if c is not None:
            return c
    return _handle_read(model.handle_of(j), prop)


def _reindex_legend_children(leg: Legend, state: RebuildState) -> None:
    """重建之后把新文字对象接回 gid / 条目模型 / state，并重放已应用的 override。

    gid 按**原始序号**：显示位 k 上的新 Text 属于 `model.shown()[k]` 那一项。
    隐藏中的项保留旧 Text（gid 与 override 都还挂在它上面，解除隐藏时重建
    会按它此刻的文字造新对象）。
    """
    leg_gid = leg.get_gid() or ""
    model = legend_entries(leg)
    if not leg_gid or model is None:
        return
    remap = {}
    shown = model.shown()
    for k, t in enumerate(leg.get_texts()):
        if k >= len(shown):
            break
        j = shown[k]
        t._mm_legend_entry = (leg, j)  # noqa: SLF001
        model.texts[j] = t
        remap[f"{leg_gid}.texts_{j}"] = t
    title = leg.get_title()
    if title is not None:
        remap[f"{leg_gid}.title"] = title
    # 换了对象：让按对象身份反查 gid 的缓存失效（overrides.apply 的别名组反查）
    state.index_generation += 1
    for gid, artist in remap.items():
        artist.set_gid(gid)
        if gid in state.index:
            state.index[gid] = artist
        for el in state.elements:
            if el["gid"] == gid:
                el["artist"] = artist
    # 重放这些 gid 上已应用的 override（旧对象被扔掉，效果要落到新对象上）。
    # 状态类 prop（隐藏 / 绑定）落在模型上，重建正是按模型做的，不重放。
    for (gid, prop), value in list(state.applied.items()):
        if gid in remap and prop not in _LEGEND_ENTRY_STATE_PROPS:
            state.reapply(remap[gid], prop, value)


#: 图例框（`FancyBboxPatch`）的 alpha 写入口。matplotlib ≥3.11 的 `Patch.set_alpha` 会按此刻的 rc 重解析
#: 花纹色（#874 / #956），钉住逻辑 `overrides._set_alpha_pinned` 在 overrides 里，而本族模块是叶子、
#: 不能 import 它：overrides 导入时 `install_alpha_setter` 把它交进来。没装就写会让框的花纹色悄悄
#: 漂移，所以宁可当场抛，也不退回裸 `set_alpha`。
_ALPHA_SETTER = None


def install_alpha_setter(fn) -> None:
    global _ALPHA_SETTER  # noqa: PLW0603
    _ALPHA_SETTER = fn


def _set_frame_alpha(leg, v) -> None:
    if _ALPHA_SETTER is None:
        raise RuntimeError("legendmodel.install_alpha_setter 未被 overrides 接线")
    _ALPHA_SETTER(leg.get_frame(), v)


#: `overrides.HANDLERS` 里图例的第一段（显隐 / 边框 / 字号 / 图幅分数位置），按原位置 `**` 展开。
HANDLERS_BASIC: dict[tuple[str, str], tuple] = {
    ("legend", "visible"): (lambda a: a.get_visible(), lambda a, v: a.set_visible(bool(v))),
    ("legend", "frameon"): (lambda a: a.get_frame_on(), lambda a, v: a.set_frame_on(bool(v))),
    # getter 回**一条一个**的列表（脚本可以把某一条设成别的字号，撤销时要能
    # 逐条还原回去），所以 setter 必须同时吃标量与序列——**restore 走的正是
    # `setter(artist, originals[key])`**，两边形状不一致的话「改了图例字号
    # 之后撤销不回来」，而且只在撤销那一刻才炸（`float() argument must be a
    # string or a real number, not 'list'`）。CompatBench 的 art_legend 就是
    # 这么把它抓出来的。
    ("legend", "fontsize"): (
        lambda a: [t.get_fontsize() for t in legend_entry_texts(a)],
        _set_legend_fontsize,
    ),
    ("legend", "loc_frac"): (_get_legend_loc, _mk_legend_pos_setter("loc_frac")),
}

#: 第二段：预设位置 / 外侧锚点 / 标题 / 边框样式 / 条目顺序 / 列数与间距（重建型 setter）。
HANDLERS_LAYOUT: dict[tuple[str, str], tuple] = {
    # 三条位置 prop 共用一个模型（见「图例位置模型」一节）：各写自己的槽位，
    # 再整体重建——应用顺序不影响结果。
    ("legend", "loc"): (_get_legend_loc, _mk_legend_pos_setter("loc")),
    # 锚点的 getter 回**当前可读的值**（[x, y] 或 None，界面用）；表达不出来的
    # 形状回 None + 一个 reason code，那时 manifest 根本不发这条字段。
    ("legend", "loc_anchor"): (
        lambda a: legend_anchor_state(a)[0],
        _mk_legend_pos_setter("anchor"),
    ),
    ("legend", "title"): (lambda a: a.get_title().get_text(), lambda a, v: a.set_title(str(v))),
    ("legend", "title_fontsize"): (
        lambda a: float(a.get_title().get_fontsize()),
        lambda a, v: a.get_title().set_fontsize(float(v)),
    ),
    ("legend", "facecolor"): (
        lambda a: a.get_frame().get_facecolor(),
        lambda a, v: a.get_frame().set_facecolor(v),
    ),
    ("legend", "framealpha"): (lambda a: a.get_frame().get_alpha(), _set_frame_alpha),
    ("legend", "edgecolor"): (
        lambda a: a.get_frame().get_edgecolor(),
        lambda a, v: a.get_frame().set_edgecolor(v),
    ),
    ("legend", "entry_order"): (_legend_entry_order, _set_legend_entry_order),
    ("legend", "ncol"): (lambda a: int(getattr(a, "_ncols", 1)), _legend_rebuild_setter("ncol")),
    ("legend", "borderpad"): (lambda a: float(a.borderpad), _legend_rebuild_setter("borderpad")),
    ("legend", "labelspacing"): (
        lambda a: float(a.labelspacing),
        _legend_rebuild_setter("labelspacing"),
    ),
    ("legend", "handlelength"): (
        lambda a: float(a.handlelength),
        _legend_rebuild_setter("handlelength"),
    ),
    ("legend", "handletextpad"): (
        lambda a: float(a.handletextpad),
        _legend_rebuild_setter("handletextpad"),
    ),
    ("legend", "columnspacing"): (
        lambda a: float(a.columnspacing),
        _legend_rebuild_setter("columnspacing"),
    ),
    ("legend", "frame_linewidth"): (
        lambda a: float(a.get_frame().get_linewidth()),
        lambda a, v: a.get_frame().set_linewidth(float(v)),
    ),
    ("legend", "frame_rounded"): (_frame_rounded, _set_frame_rounded),
}

#: 撤销：位置模型的三条——槽位退回未表态 + 整体重建（脚本原样存在模型的 orig 里）。
RESTORE: dict[tuple[str, str], object] = {
    ("legend", "loc_frac"): _mk_legend_pos_restore("loc_frac"),
    ("legend", "loc"): _mk_legend_pos_restore("loc"),
    ("legend", "loc_anchor"): _mk_legend_pos_restore("anchor"),
}
