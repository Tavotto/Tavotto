"""Override 应用层（worker 子进程内使用）。

设计：文档每次发来**全量** override 列表（[{gid, prop, value}...]），
worker 维护每张图的 applied / originals 两张表：
  - 新列表缺少上次已应用的 (gid,prop) → 用 originals 恢复原值（支持 undo）
  - 首次修改某 (gid,prop) 时先记录原值
坐标约定：前端发来的位置一律是 figure 分数坐标、y 轴向下（top-origin），
worker 在此转换为各 artist 自己的坐标系。
"""

from __future__ import annotations

import contextlib
import contextvars
import copy
import filecmp
import hashlib
import json
import math
import numbers
import os
import re
import sys
import weakref

import matplotlib as mpl
import matplotlib.colors as mcolors
import matplotlib.patheffects as mpatheffects
import numpy as np
from matplotlib.artist import Artist
from matplotlib.axes import Axes
from matplotlib.axes._base import _AxesBase
from matplotlib.collections import (
    Collection,
    LineCollection,
    PathCollection,
    PolyCollection,
    QuadMesh,
    TriMesh,
)
from matplotlib.figure import Figure
from matplotlib.image import AxesImage
from matplotlib.layout_engine import ConstrainedLayoutEngine, TightLayoutEngine
from matplotlib.legend import Legend
from matplotlib.lines import Line2D
from matplotlib.markers import MarkerStyle
from matplotlib.offsetbox import AnchoredOffsetbox, AnnotationBbox
from matplotlib.patches import BoxStyle, FancyArrowPatch, FancyBboxPatch, Patch, Rectangle
from matplotlib.table import Cell, Table
from matplotlib.text import Annotation, Text
from matplotlib.transforms import ScaledTranslation
from mpl_toolkits.mplot3d import art3d, proj3d

import colorbarmodel
import glyphbox
import legendmodel
import pathgeom
import spinemodel
import tickmodel
from axestraversal import ordered_axes
from colorbarmodel import ColorbarProxy
from facemetadata import (
    _decode_sfnt_name as _decode_sfnt_name,
    _family_records,
    _freetype_ascii as _freetype_ascii,
    _true_name,
    entry_face_index,
    font_display_labels as font_display_labels,
    font_face_index,
    font_file_key,
)
from tickmodel import TickLabel, TickSet


def _layout_only_image_draw(self, renderer, *args, **kwargs):  # noqa: ANN001, ARG001
    self.stale = False


def _layout_only_make_image(self, renderer, magnification=1.0, unsampled=False):  # noqa: ANN001, ARG001
    # 合成路径（`_draw_list_compositing_images` / `composite_images`）直接调 make_image：
    # 回 None = 「这张图什么都不画」，matplotlib 本来就这么处理空图
    return None, 0, 0, None


def _defining_module(cls, name):
    """沿 MRO 找到**定义** `name` 的那个类，回它的模块。看类而不看函数：`functools.wraps(AxesImage.draw)`
    会把函数的 `__module__` 抄成 matplotlib 的，按函数判就把用户的重写认成了原版（Codex #535）。"""
    for klass in cls.__mro__:
        if name in vars(klass):
            return klass.__module__
    return None


@contextlib.contextmanager
def image_pixels_skipped(fig):
    """「只为布局」的那几次 draw 期间，**这张 figure 里**的图片元素不做像素重采样。

    manifest 进来先 `fig.canvas.draw()`、几何 override 应用完 `draw_without_rendering()`——
    两次 draw 要的都只是布局（apply_aspect、刻度、图例偏移、文字包围盒），图片元素的包围盒
    由 extent 决定，与像素无关；而 `_ImageBase.draw` 每次都把源数组重采样到目标分辨率
    （2340×1920 的 PNG 按 lanczos 一次 185ms，2026-09-23 实测一张用户图：热态 448ms 里它占
    三遍中的两遍，`draw_without_rendering()` 照样重采样，省不掉）。预览 SVG / 导出不走这里，
    像素一个不少。

    换的是**实例**属性，不是类：同一进程里别的线程正在导出的 figure 不受影响；出来时删掉实例
    属性，回到类上的实现。**只换 matplotlib 自己的实现**：实例上被换过 `draw` / `make_image` 的，
    或者子类在**类上**重写了它们的（自定义 artist 的正常写法，可能在 draw 里更新 extent 之类的几何），
    一律原样跑——跳过它的 draw，manifest 报的就是旧几何，而随后的 SVG / 导出跑的是真实现（Codex #526）。
    """
    from matplotlib.image import _ImageBase

    patched = []
    try:
        for im in fig.findobj(match=_ImageBase):
            if "draw" in vars(im) or "make_image" in vars(im):
                continue
            if not all(
                _defining_module(type(im), name) == "matplotlib.image"
                for name in ("draw", "make_image")
            ):
                continue
            im.draw = _layout_only_image_draw.__get__(im)
            im.make_image = _layout_only_make_image.__get__(im)
            patched.append(im)
        yield
    finally:
        for im in patched:
            vars(im).pop("draw", None)
            vars(im).pop("make_image", None)


class _TableLayout:
    """Table._update_positions rescales cells and can only shrink their type."""

    def __init__(self, table: Table):
        self.table = table
        self.cells = [
            (
                key,
                cell,
                cell.get_xy(),
                cell.get_width(),
                cell.get_height(),
                cell.get_fontsize(),
                cell.get_text().get_position(),
            )
            for key, cell in table.get_celld().items()
            if type(cell) is Cell
        ]

    def restore(self) -> None:
        cells = self.table.get_celld()
        for key, cell, xy, width, height, size, pos in self.cells:
            if cells.get(key) is not cell:
                continue
            if cell.get_xy() != xy:
                cell.set_xy(xy)
            if cell.get_width() != width:
                cell.set_width(width)
            if cell.get_height() != height:
                cell.set_height(height)
            if cell.get_fontsize() != size:
                cell.set_fontsize(size)
            if cell.get_text().get_position() != pos:
                cell.get_text().set_position(pos)


class FigState:
    """一张常驻内存 Figure 的可变状态。"""

    def __init__(self, fig: Figure):
        self.fig = fig
        # Composite furniture can expose its actually drawn stroke for native picking.
        self.stroke_sources = {}

        self.elements: list[dict] = []  # manifest.instrument 填充（含 artist 引用）
        self.index: dict[str, object] = {}  # gid -> artist（"figure" -> Figure）
        self.applied: dict[tuple, object] = {}  # (gid,prop) -> 请求值
        self.originals: dict[tuple, object] = {}  # (gid,prop) -> 原生值
        # (gid,prop) -> 同一份「脚本原样」**按 manifest 字段的口径**读出来的值（`value_original`，
        # ADR 0081 §十三）。`originals` 存的是 getter 的原始对象（元组、Colormap、哨兵……），
        # 前端拿它没法与 manifest 的 `value` 比；这一份在采 originals 的**同一时刻**、用 manifest
        # 自己的字段读法（`set_original_reader`）读，与 originals 同生同灭。读不出的不记 = 不知道。
        self.original_values: dict[tuple, object] = {}
        # gid -> 该元素各字段的「脚本原样」：Figure **还没被任何 override 动过**时 build_manifest
        # 顺手记下（那一轮的字段读数本来就要读）。采 `original_values` 优先取这里：元素之间有联动
        # （图例句柄跟着柱子 facecolor、花纹颜色跟着 edgecolor），热会话里一个元素第一次被采样时，
        # 别的 override 可能**前几轮**就把它的读数改掉了，而全量重放每次都从原样起步——两边的
        # `value_original` 就对不上（lab 放宽种子 InvCont-s18/s29）。没有（还没出过原样的 manifest、
        # 后来才出现的元素）就照旧当场读。
        self.pristine_fields: dict[str, dict] | None = None
        # 由**广播型 prop** 代为采下的「脚本原样」（见 ALIAS_GROUPS）。它们
        # 是 originals 里没有对应 applied 条目的那些，单独记一笔才能在广播
        # 撤销之后跟着清掉——否则 originals 里会留下永远没人回收的条目。
        self.alias_seeded: set[tuple] = set()
        # **还原失败、仍欠着的键**（它们照旧留在 applied / originals 里）。撤掉一条 override
        # 时还原抛了，Figure 就停在半改状态；把它当成已还原删掉账，之后每一次全量重放都不会
        # 再碰它，图永久与文档不一致而再没有任何 warning（Codex #549 第八轮 P1）。留账的话
        # 下一次 apply 自动重试，每失败一次报一次 warning（写回遇 warning 即阻断）；重试成功
        # 或同一个键重新被应用成功才清掉。`snapshot` 不把它们算作「已应用」。
        self.unrestored: set[tuple] = set()
        #: 这一轮 apply 里**这一版认不出的 prop**（`gid.prop`）：更新的 Tavotto 写下的 override。
        #: 不应用、不报 warning（旧版本照样平稳打开项目），原样留在项目文件里；写回见 `app` 的
        #: `WriteBackFutureError`。每次 `_apply` 开头清空重算
        self.future_props: list[str] = []
        self.colorbar_axes: set = set()  # 承载色条的轴（manifest 标记用）
        # 宿主 axes gid -> 拖动它时应当一起走的其他 axes gid（色条轴 / 孪生轴）
        self.axes_follow: dict[str, list[str]] = {}
        # 画在图上、却没进元素表的 artist（manifest.census 填充，诊断用）
        self.unregistered: list[dict] = []
        # 本次 apply 的**全量** patch 表 {(gid, prop): value}，只在 apply() 期间有值。
        # 结构性 setter（色条方向）要按「这一次改完之后」的落位算几何，而不是
        # 按此刻的实况——热会话里 position 可能已经先改过，全量重放里它还没轮到，
        # 只看实况两条路就会算出不同的位置。
        self.pending: dict[tuple, object] = {}
        # 元素表换过对象的代号：族模块重建（图例重排）换掉 artist 并接回 index /
        # elements 之后加一。apply 里按对象身份反查 gid 的缓存认它——不认的话，重建
        # 之后的新对象反查不到，别名组的组员静默变空（撤销图例字号冲掉单条字号）。
        self.index_generation = 0
        # gid -> 目标身份（ADR 0083）。**在 baseline 那一刻采**（`manifest.instrument`
        # 登记时），不随 override 变：label 本身就是可编辑的 prop，改过之后再采，
        # 采到的是用户的编辑而不是脚本里的那个对象。没有身份的元素不在表里。
        self.identity: dict[str, str] = {}
        # (gid, prop) -> 这条已应用 override 带来的目标身份（ADR 0083）。`applied` 只存值；
        # 会话快照（`FigSession.snapshot`）要把身份一起交出去——native 屏障离开时存的就是
        # 那份快照，下一个屏障 rebase 重放它，丢了身份就又按位置落到别的对象上。
        self.applied_identity: dict[tuple, str] = {}
        self.source_format: str | None = None  # defining savefig, before overrides (ADR 0098)
        self.title_metrics: tuple[tuple, dict[int, tuple[float, float]]] | None = None
        self.table_inputs: list[_TableLayout] = []
        # 持久 tight 会把每次试排的边距写回 subplotpars。全量撤销时恢复下一次
        # draw 的输入，不能让上一次缩图的刻度和边距决定脚本的第一帧。
        self.tight_start = None
        engine = fig.get_layout_engine() if isinstance(fig, Figure) else None
        if type(engine) is TightLayoutEngine:
            params = ("left", "right", "top", "bottom", "wspace", "hspace")
            self.tight_start = (
                engine,
                {k: getattr(fig.subplotpars, k) for k in params},
                [
                    (weakref.ref(a), a.get_position(original=True).bounds)
                    for a in ordered_axes(fig)[0]
                ],
            )

    def restore_tight_inputs(self) -> None:
        original, params, boxes = self.tight_start
        engine = self.fig.get_layout_engine()
        if isinstance(engine, PinnedTightLayoutEngine):
            engine = engine._inner  # noqa: SLF001
        if engine is not original:
            return
        self.fig.subplotpars.update(**params)
        for ref, bounds in boxes:
            ax = ref()
            if ax is not None and ax.get_figure() is not None:
                # 与 subplots_adjust 同一写法，不能把轴踢出自动排版。
                ax._set_position(bounds)  # noqa: SLF001

    def remember_table(self, table: Table) -> None:
        if type(table) is Table and all(type(c) is Cell for c in table.get_celld().values()):
            self.table_inputs.append(_TableLayout(table))

    def restore_table_inputs(self) -> None:
        for layout in self.table_inputs:
            layout.restore()

    def fitted_tables(self) -> list[_TableLayout]:
        return [_TableLayout(layout.table) for layout in self.table_inputs]

    @property
    def pdf_text_metrics(self) -> bool:
        """Use the source PDF's text dimensions for SVG painting and picking."""
        return self.source_format == "pdf"

    def index_ids(self) -> set[int]:
        """已登记 artist 的 `id()` 集合（伪元素也在，它们不是真 artist 但不碍事）。"""
        return {id(a) for a in self.index.values()}

    def resolve(self, gid: str):
        """gid → artist / 伪元素。查不到就试着**按需现解**刻度标签。

        刻度标签不是常驻 artist：改 xlim、换 locator、翻转色条方向都会让整组
        重来，`index` 里那一份只是上一次渲染留下的快照。全量重放时
        「先把主刻度改成 0.05 间隔，再改第 22 条刻度的文字」这种组合里，第 22
        条在登记表建立的那一刻还不存在——只查表就会报「元素不存在」，而热
        会话里它明明改得动，两条路当场分岔（而分岔的表现是写回被 409 拦住，
        用户完全看不出为什么）。

        现解不出来（轴没了 / 序号越界 / 那条刻度没有文字）才是真的不存在，
        照旧回 None → warning → 界面上的孤儿 override。
        """
        artist = self.index.get(gid)
        if artist is not None:
            return artist
        m = tickmodel.TICKLABEL_GID.match(gid)
        if m is None:
            return None
        i, which, j = int(m.group(1)), m.group(2), int(m.group(3))
        # **序号是 `axestraversal.ordered_axes` 编的**，它在 `len(fig.axes)` 之后继续
        # 给子 axes 编号。拿 `fig.axes` 去索引，插图的刻度文字 gid 会越界 → 回 None
        # → apply 报「元素不存在」，而**一条 warning 就阻断写回**。
        # 这条只在索引里还没有它时才走到（CLAUDE.md 记的「先改刻度定位、再改
        # 新出现的那条刻度」在全量重放里的情形），但那正是写回那条路。
        axes = ordered_axes(self.fig)[0]
        if not 0 <= i < len(axes):
            return None
        ax = axes[i]
        if getattr(ax, f"{which}axis", None) is None:
            return None
        try:
            labels = getattr(ax, f"get_{which}ticklabels")()
        except Exception:  # noqa: BLE001 — 取不到就当它不存在
            return None
        if j >= len(labels) or not labels[j].get_text():
            return None
        return TickLabel(ax, which, j)

    def has_handler(self, artist, prop: str) -> bool:
        """这个 artist 所属的 family 有没有 `prop` 的 handler（族模块经协议问，不 import 表）。

        色阶兄弟只收**原样采得到**的：别名组替兄弟代采原样走的正是这张表，查不到的
        （没有数组、归 `linecoll` 族的 LineCollection 却传了共用的 norm）采不到，
        撤销时只能拿 mappable 的原样冒充——那就不该算进组。
        """
        return (_cls_key(artist), prop) in HANDLERS

    def reapply(self, artist, prop: str, value) -> None:
        """把一条已应用的 override 值按 `HANDLERS` 落到（新的）artist 上。

        给族模块用的分发入口：图例重建会扔掉旧文字对象，`legendmodel._reindex_legend_children`
        接回新对象后要把 `applied` 里的值重放上去——查表（`_cls_key` + `HANDLERS`）是分发层的事，
        族模块只说「把这个值放到这个 artist 上」。查不到 handler 就什么都不做（与搬出前同）。
        """
        handler = HANDLERS.get((_cls_key(artist), prop))
        if handler is not None:
            if prop == "fontfamily" and isinstance(value, dict):
                gid = next((g for g, item in self.index.items() if item is artist), None)
                original = self.originals.get((gid, prop)) if gid is not None else None
                _apply_family_selection(artist, value, original or handler[0](artist))
            else:
                handler[1](artist, value)


#: 目标身份的方案前缀（ADR 0083）。`l1` = 脚本给这个对象起的 label 的摘要。
#: 不认识的前缀**不核对**（老构建写不出、新方案的文档落到这一版上时退回
#: 按位置匹配），认识的前缀对不上一律不应用——绝不「成功」套到另一个对象上。
IDENTITY_SCHEME = "l1:"


def artist_identity(artist) -> str | None:
    """一个可编辑元素的目标身份：脚本显式给的 label 的摘要；没有就是 None。

    **只认用户显式起的名字**（`label=` 那个，图例里显示的那个），不认位置、
    不认数据：gid 本身就是位置，拿位置核位置等于没核；数据点数 / 数据摘要在
    用户换了一批数据重跑时会变，那时编辑本该跟着同一条曲线走，按数据核会把
    正确的编辑也拒掉。`_` 开头的是 matplotlib 自动起的（`_child3` 按加入顺序
    编号、`_nolegend_`），本质上还是位置，同样不算。

    存的是摘要不是原文：文档与诊断包里只会出现这串十六进制，label 原文不出门。
    """
    owner = artist.container if isinstance(artist, SeriesGroup) else artist
    get_label = getattr(owner, "get_label", None)
    if get_label is None:
        return None
    try:
        label = get_label()
    except Exception:  # noqa: BLE001 — 取不到就当没有名字（退回按位置匹配）
        return None
    if not isinstance(label, str) or not label or label.startswith("_"):
        return None
    digest = hashlib.sha256(label.encode("utf-8")).hexdigest()[:16]
    return IDENTITY_SCHEME + digest


class SeriesGroup:
    """一组同质 artist 的伪元素（柱形系列 / 误差棒），属性统一应用、按成员还原。

    kind="bar_series":  artists = [Rectangle...]
    kind="errorbar":    artists = {"line": Line2D|None, "caps": [Line2D], "bars": [LineCollection]}
    kind="stem_series": artists = {"marker": Line2D|None, "stems": [LineCollection]}
    """

    def __init__(self, kind: str, artists, container=None):
        self.kind = kind
        self.artists = artists
        self.container = container

    def set_gid(self, gid) -> None:
        """伪元素不进 SVG；前端命中靠 manifest 的并集 bbox。"""

    def members(self) -> list:
        if self.kind == "errorbar":
            line = self.artists.get("line")
            return (
                ([line] if line is not None else []) + self.artists["caps"] + self.artists["bars"]
            )
        if self.kind == "stem_series":
            # baseline **不进成员**：它是零线，不是这条系列的一部分，仍以普通
            # 曲线（axes_i.lines_j）的身份单独可编辑
            m = self.artists.get("marker")
            return ([m] if m is not None else []) + self.artists["stems"]
        return list(self.artists)


def annotation_fraction(t: Annotation, coords) -> bool:
    """脚本可以直接把本轴或本图的分数变换交给 annotate。只认同一个对象。

    轴范围是 0 到 1 时 transData 的数值可能与 transAxes 一样，缩放后就不一样了。
    """
    if isinstance(coords, str):
        return coords in ("axes fraction", "figure fraction", "subfigure fraction")
    return (t.axes is not None and coords is t.axes.transAxes) or (
        t.figure is not None and coords is t.figure.transFigure
    )


def annotation_text_draggable(t) -> bool:
    """这段文字的 `pos_frac` 能不能**可靠地**落到写下的 figure 分数上。

    **manifest 的 `draggable` 与 setter 共用这一份判据**（QA 2026-09-24 GEO-B1）：不是注释的
    文字一律能拖；注释的文字位置是 `xyann`，按它自己的 `textcoords`（`anncoords`）解释，
    只有这套坐标系**可逆、且与 dpi / 字号无关**时才宣称可拖——判据与纯箭头注释的端点
    同一张表（`_ann_coords_invertible`）：'data'、figure / subfigure / axes 的 points /
    fraction，以及相对 `xy` 的 'offset points'（这时 `xy` 的坐标系也得可逆，偏移的原点
    要从它算）。**'pixels' / 'fontsize' / 可调用对象 / Artist 坐标不宣称**：前两种写进去的值
    随导出 dpi / 之后改的字号漂走，后两种的原点取决于别的 artist 的排版——宣称可拖
    就是静默落错，不宣称至少说的是真话。
    """
    if not isinstance(t, Annotation):
        return True
    if not (
        annotation_fraction(t, t.anncoords) or _ann_coords_invertible(t.anncoords, text_end=True)
    ):
        return False
    coords = t.anncoords if isinstance(t.anncoords, tuple) else (t.anncoords,)
    if any(isinstance(c, str) and c.startswith("offset") for c in coords):
        return annotation_fraction(t, t.xycoords) or _ann_coords_invertible(
            t.xycoords, text_end=False
        )
    return True


def _place_text(t: Text, value) -> None:
    """把文字落到 figure 分数（top-origin）`value`：按**此刻**的变换换算进它自己的坐标系。

    轴标签 / 标题被 matplotlib 每次 draw 自动重定位，需分别走 set_label_coords /
    关闭 _autotitlepos，否则 set_position 会被覆盖（manifest.instrument 在这些 artist
    上打了 _mm_drag 标记）。

    **注释不能用 `get_transform()`**（GEO-B1）：注释的 transform 是**上一次 draw 那一刻**
    `update_positions` 按当时的 dpi / 子图框现算、再冻成一个 Affine2D 挂上去的快照。
    预览 SVG 按 72 dpi 画、manifest 按 figure dpi 画，拿 72 dpi 的快照去逆算 figure dpi
    下的 display 像素，'axes fraction' / 'offset points' / 'figure fraction' 的注释
    就按 dpi 之比落到别处（实测 0.09–0.33 figure 分数，能跑出图外）。这里按注释自己的
    `anncoords` **现算**一份（与纯箭头注释的端点同一个算法）。
    """
    fig = t.get_figure()
    disp = pathgeom.frac_to_display(fig, float(value[0]), float(value[1]))
    kind, ax = getattr(t, "_mm_drag", (None, None))
    if kind in ("xlabel", "ylabel"):
        axis = ax.xaxis if kind == "xlabel" else ax.yaxis
        fx, fy = ax.transAxes.inverted().transform(disp)
        axis.set_label_coords(float(fx), float(fy))
        return
    if kind == "title":
        ax._autotitlepos = False  # noqa: SLF001
    if isinstance(t, Annotation):
        if not annotation_text_draggable(t):
            raise ValueError(f"注释文字的坐标系 {t.anncoords!r} 不支持拖动定位")
        tr = t._get_xy_transform(None, t.anncoords)  # noqa: SLF001
        x, y = tr.inverted().transform(disp)
        t.xyann = (float(x), float(y))
        return
    t.set_position(tuple(t.get_transform().inverted().transform(disp)))


# ---------------------------------------------------------------------------
# 布局引擎下拖过的文字（QA 2026-09-24 GEO-B2）
#
# `layout="constrained"` / `"tight"` 的图在**每次 draw 的最前面**重排子图，而重排的输入
# 里有标题、轴标签、子图里的文字（它们的包围盒决定边距）。setter 把 figure 分数换算进
# 文字的本地坐标（transAxes / transData）之后：① 文字挪了 → 边距变了 → 子图被挪 →
# 跟着子图走的文字又被带走，y 分量等于没写（实测误差 ≈ 请求的 Δy）；② 之后改图幅，
# 布局重排一次，锚点再漂一次。
#
# 修法与 `PinnedTightLayoutEngine` 同一个思路：**布局的输入必须与「没拖过」逐位相同**。
# 布局引擎 `execute` 的前后各做一步——之前把拖过的文字放回脚本原样（自动定位照开），
# 让引擎照常算；之后按排好的子图把它们重新落到写下的 figure 分数上。于是
# * 拖过的文字每一次 draw 都精确落在写下的位置上（与 draw 次数、图幅、字号无关）；
# * 没拖过的元素与「什么都没拖」的对照组逐位相同——拖一个标题不会让子图跳；
# * 热态与重放走同一个 execute，布局不追着文字跑，所以收敛到同一张图。
# 没有布局引擎的图不装这层（没有东西会在 draw 时挪子图），行为与从前逐位相同。
# ---------------------------------------------------------------------------


def _text_pins(fig) -> "weakref.WeakKeyDictionary":
    """根 Figure 上「拖过的东西 → (写下的位置, 脚本原样)」表。弱引用：被删了不续命。

    名字沿用最早的主语（文字）；ADR 0100 起同一张表还收锚定框、图例、形状、独立箭头与
    constrained 图上的子图——排版前放回原样、排完落回去，各自怎么放、怎么落在
    `_pin_put_native` / `_pin_place` 一处分派。"""
    root = pathgeom.root_figure(fig)
    pins = root.__dict__.get("_mm_text_pins")
    if pins is None:
        pins = weakref.WeakKeyDictionary()
        root._mm_text_pins = pins  # noqa: SLF001
    return pins


def _text_native_state(t: Text):
    """文字交给自动定位时的样子（第一次拖之前采）：位置、transform、自动定位开关。"""
    kind, ax = getattr(t, "_mm_drag", (None, None))
    if kind in ("xlabel", "ylabel"):
        axis = ax.xaxis if kind == "xlabel" else ax.yaxis
        return (t.get_position(), t.get_transform(), axis._autolabelpos)  # noqa: SLF001
    if kind == "title":
        return (t.get_position(), ax._autotitlepos)  # noqa: SLF001
    return (t.get_position(),)


def _put_text_native(t: Text, native) -> None:
    kind, ax = getattr(t, "_mm_drag", (None, None))
    if kind in ("xlabel", "ylabel"):
        axis = ax.xaxis if kind == "xlabel" else ax.yaxis
        t.set_transform(native[1])
        axis._autolabelpos = native[2]  # noqa: SLF001
    elif kind == "title":
        ax._autotitlepos = native[1]  # noqa: SLF001
    t.set_position(tuple(native[0]))


def _ensure_text_pin_hook(fig) -> None:
    """给这张图的布局引擎包上「先放回原样、排完再落回去」那一层（幂等）。

    包的是**当前那个引擎实例**的 `execute`（实例属性），不换引擎：换引擎会改变
    colorbar / subplots_adjust 的行为（`PinnedTightLayoutEngine` 的注释）。之后引擎被
    `ensure_pinnable_layout_engine` 包进可钉的那一版时，新实例没有这层——但换引擎只
    发生在 `axes.position` 落下时，那是几何键，frac 锚定 prop 随即全部重放，这里会在
    新实例上再装一次（内层那份照旧幂等地跑，不改变结果）。
    """
    root = pathgeom.root_figure(fig)
    engine = root.get_layout_engine()
    if engine is None or engine.__dict__.get("_mm_text_pin_hook"):
        return
    native_execute = engine.execute

    def execute(f):
        pins = [
            (t, v, n) for t, (v, n) in list(_text_pins(f).items()) if t.get_figure() is not None
        ]
        # 子图先落位：文字 / 锚定框按「此刻」的子图框把 figure 分数换算进自己的坐标系，
        # 子图在它们之后才挪的话它们就被带走了
        pins.sort(key=lambda p: not isinstance(p[0], _AxesBase))
        try:
            # 放回在 try 里：半路抛的话已放回的也一定落回去（落回对没放回的也是幂等的），
            # 不留下停在「脚本原样」的对象，图例暂存的整份位置模型也不会滞留（`put_legend_frac`）
            for t, _v, native in pins:
                _pin_put_native(t, native)
            native_execute(f)
        finally:
            settled: set[int] = set()
            for t, v, _native in pins:
                ax = None if isinstance(t, _AxesBase) else getattr(t, "axes", None)
                if ax is not None and id(ax) not in settled:
                    # 排版之后、画之前，`Axes.draw` 还会按长宽比（`imshow` 的 equal、饼图……）
                    # 把子图框收一次。按 transAxes / transData 换算的东西要在**收过之后**的框里
                    # 算，不然一画就跟着框走（ADR 0100 排查：带位图的子图上拖出去的图例差 4 mm）。
                    # 这里先替它收一次——draw 里那一次按同样的输入再算，结果逐位相同
                    settled.add(id(ax))
                    loc = ax.get_axes_locator()
                    try:
                        ax.apply_aspect(loc(ax, f._get_renderer()) if loc else None)  # noqa: SLF001
                    except Exception:  # noqa: BLE001 — 收不了就按排版给的框落，draw 照常
                        pass
                _pin_place(t, v)

    engine.execute = execute
    engine._mm_text_pin_hook = True  # noqa: SLF001


def _frame_mode(value) -> str:
    if value not in ("savefig", "figsize"):
        raise ValueError(f"frame 只能是 'savefig' 或 'figsize': {value!r}")
    return value


def _drag_value(value, n: int) -> list[float]:
    """拖动类 prop 的值：恰好 `n` 个有限数（figure / 图幅分数）。

    拖动 setter **第一步**调它，校验完才动任何状态（Codex #681）：抛在半路的话 `apply` 把它收成
    warning、不记进 applied，之后的空列表还不回来——图例的位置模型槽位留着坏值、之后改任何一条
    位置 prop 都重抛；NaN / inf 则一声不响落进 artist，下一次排版整张图画不出来。pin 表里的值
    只在 setter 成功之后登记，`_pin_put_native` / `_pin_place` 拿到的都已过这一关。

    形状也要对，不靠 `float()` 兜：它会迭代任何可迭代对象、收数字字符串与布尔值——
    `"12"` 成了 `[1.0, 2.0]`、`[true, false]` 成了 `[1.0, 0.0]`，对象跳到意外位置还被持久化。
    只收 list / tuple（前端 / MCP 的 JSON 数组、pin 表的元组），元素是实数且不是布尔
    （`numbers.Real` 认 int / float 与 numpy 的数值标量；`np.bool_` 不是 `Real`，也拒）。
    """
    if not isinstance(value, (list, tuple)) or not all(
        isinstance(x, numbers.Real) and not isinstance(x, bool) for x in value
    ):
        raise ValueError(f"拖动位置要 {n} 个数的数组: {value!r}")
    vals = [float(x) for x in value]
    if len(vals) != n or not all(math.isfinite(x) for x in vals):
        raise ValueError(f"拖动位置要 {n} 个有限数: {value!r}")
    return vals


def _pin_put_native(a, native) -> None:
    """布局引擎排版之前把拖过的东西放回脚本原样：文字、锚定框、constrained 图上的子图
    （ADR 0100）各有各的原样。"""
    if isinstance(a, Text):
        _put_text_native(a, native)
    elif isinstance(a, Legend):
        legendmodel.put_legend_frac(a, None)
    elif isinstance(a, FancyArrowPatch):
        if native is not None:
            a.set_positions(native[0], native[1])
    elif isinstance(a, Patch):
        a.set_transform(_patch_base_transform(a))
        native = getattr(a, "_mm_size_native", None)
        if native is not None:
            a.set_bounds(*native)
    elif isinstance(a, Line2D):
        a.set_transform(_patch_base_transform(a))
        native = getattr(a, "_mm_points_native", None)
        if native is not None:
            a.set_data(native[:, 0], native[:, 1])
    elif isinstance(a, (Collection, AxesImage, Table)):
        tr, off = _translated_bases(a)
        a.set_transform(tr)
        if off is not None:
            a.set_offset_transform(off)
    elif isinstance(a, _AxesBase):
        # 子图的「原样」：参与排版，色条轴还有被解开的长宽比。constrained 按网格算位置、
        # 按装饰物的大小算边距，与它此刻摆在哪无关——两样放回去，排出来的就与「没拖过」
        # 逐位相同（长宽比不放回的话色条按解开后的宽度算边距，邻居子图宽度差 1.3 mm）
        a.set_in_layout(a.__dict__.get("_mm_in_layout0", True))
        colorbarmodel._cb_restore_aspect(a)
    else:
        _put_offsetbox_native(a, native)


def _pin_place(a, value) -> None:
    """排完之后按排好的子图把它落回写下的 figure 分数。"""
    if isinstance(a, Text):
        _place_text(a, value)
    elif isinstance(a, Legend):
        legendmodel.put_legend_frac(a, list(value))
    elif isinstance(a, FancyArrowPatch):
        _place_arrow(a, value)
    elif isinstance(a, Patch):
        _place_patch(a, value)
    elif isinstance(a, Line2D):
        if isinstance(value, tuple) and len(value) == 2 and value[0] == _POINTS_PIN:
            _place_points(a, value[1])
        else:
            _place_line(a, value)
    elif isinstance(a, (Collection, AxesImage, Table)):
        _place_translated(a, value)
    elif isinstance(a, _AxesBase):
        # pin 里是根图幅（frame）的分数；SubFigure 此刻已排好，按它换算回子图幅
        a.set_position(pathgeom.axes_rect_to_figsize(a.get_figure(), value))
        # 色条轴：排版前放回的长宽比、`reposition_colorbar` 按 `_colorbar_info['aspect']`
        # 装回去的长宽比，都要再解开一次（位置归用户，厚度也归用户）
        colorbarmodel._cb_release_aspect(a)
    else:
        _place_offsetbox(a, value)


def _set_text_pos_frac(t: Text, value, state=None) -> None:
    """拖动文字：落到 figure 分数 `value`，并登记成「拖过的」（布局引擎下见上面那段）。

    **可能失败的那一步（`_place_text`）排在登记之前**：坏值 / 不支持的坐标系抛出去时
    表里不留半条，布局那一层不会在之后每一次 draw 里拿它重抛。"""
    value = _drag_value(value, 2)
    pins = _text_pins(t.get_figure())
    prev = pins.get(t)
    native = prev[1] if prev is not None else _text_native_state(t)
    if prev is None and state is not None and isinstance(t, Annotation):
        native = (_anchor_original(state, t, "pos_frac", native[0]),)
    _place_text(t, value)
    pins[t] = (tuple(value), native)
    _ensure_text_pin_hook(t.get_figure())


def _set_text_pos_data(t: Text, value) -> None:
    if getattr(t, "_tavotto_data_axes", None) is None:
        raise ValueError("Text has no data anchor")
    t.set_position(_drag_value(value, 2))


_set_text_pos_frac._needs_state = True  # noqa: SLF001


def text_offset(t: Text) -> list[float]:
    """`offset_pt` 此刻的值（pt，x 向右、y 向上）；没挪过 = [0, 0]。"""
    return list(getattr(t, "_tavotto_offset", (None, [0.0, 0.0]))[1])


def _set_text_offset(t: Text, value) -> None:
    """文字相对自己原来的锚点平移几 pt：锚点不动，所以改坐标范围、改图幅后仍跟着数据走（柱顶数字）。

    叠在脚本原样的 transform 上（`_tavotto_offset` 记着它），重放不会越叠越远；[0, 0] = 放回原样的 transform。
    注释自己的偏移由 `xytext` 管，坐标系也不走 `transform`，不收。"""
    if isinstance(t, Annotation) or t.get_figure() is None:
        raise ValueError("Text cannot be offset")
    dx, dy = _drag_value(value, 2)
    base = getattr(t, "_tavotto_offset", (t.get_transform(), None))[0]
    if dx or dy:
        fig = t.get_figure()
        t.set_transform(base + ScaledTranslation(dx / 72, dy / 72, fig.dpi_scale_trans))
        t._tavotto_offset = (base, [dx, dy])  # noqa: SLF001
    elif hasattr(t, "_tavotto_offset"):
        t.set_transform(base)
        del t._tavotto_offset


def _get_text_pos(t: Text):
    kind, _ax = getattr(t, "_mm_drag", (None, None))
    if kind in ("xlabel", "ylabel"):
        # set_label_coords 会同时替换 transform，恢复时两者都要还原
        return (t.get_position(), t.get_transform())
    return t.get_position()


def _restore_text_pos(t: Text, orig) -> None:
    fig = t.get_figure()
    if fig is not None:
        _text_pins(fig).pop(t, None)
    kind, ax = getattr(t, "_mm_drag", (None, None))
    if kind in ("xlabel", "ylabel"):
        axis = ax.xaxis if kind == "xlabel" else ax.yaxis
        pos, trans = orig
        t.set_transform(trans)
        t.set_position(tuple(pos))
        axis._autolabelpos = True  # noqa: SLF001 — 恢复自动定位
        return
    if kind == "title":
        ax._autotitlepos = True  # noqa: SLF001
    t.set_position(tuple(orig))


#: matplotlib 的**通用族别名**。`font.<别名>` 是一张候选字体名清单。
_GENERIC_FONT_FAMILIES = ("serif", "sans-serif", "cursive", "fantasy", "monospace")


def _mathtext_font_name(fam: str, *, style=None, weight=None) -> str | None:
    """把字面字体族名换成安全的 mathtext Fontconfig 模式；换不出来返回 None。

    `mathtext.rm` 这几个 rcParam 走的是 FontconfigPattern 语法，只吃**具体
    字体名**——喂 `"sans-serif"` 会当场抛：

        Key mathtext.rm: sans-serif
                             ^
        ParseException: Expected end of text, found '-' (at char 4)

    而 `sans-serif` 正是我们在检查器里列出来的选项之一。于是用户点一下
    「无衬线」→ `apply` 报「应用失败」→ **一条 warning 就阻断写回**。
    通用族别名要先经 `font.<别名>` 那张候选清单解析成真实字体名，
    matplotlib 自己也是这么做的。
    """
    from matplotlib.font_manager import FontProperties

    if fam in _GENERIC_FONT_FAMILIES:
        names = list(mpl.rcParams.get(f"font.{fam}") or [])
        if not names:
            return None
        fam = str(names[0])
    # UI/document values are literal family names, not Fontconfig programs.
    # A raw ':file=…' suffix must never become a file selector in mathtext.
    # Delegate escaping and all property syntax to Matplotlib itself; emitting
    # styles separately also avoids duplicate attributes hiding italic/bold.
    props = FontProperties(family=[_CHART_SUBSTITUTES.get().get(fam, fam)])
    if style is not None:
        props.set_style(style)
    if weight is not None:
        props.set_weight(weight)
    return props.get_fontconfig_pattern()


#: 字体回退尾巴里**平台无关**的那一段：正文那张脸缺字形时，逐字形先退到这里。
#:
#: **只有 DejaVu Sans 一个**，理由是三条同时成立：matplotlib 自己就带着它
#: （我们不新增、不捆绑任何字体，见 `tests/test_font_provenance.py`），它在每个
#: 平台上都在（这一段的回退结果因此是确定的），而且实测它盖住了科学文本里
#: 那一批 base-14 缺的字符（`⁵` `⁻` `₂` `μ` `≤` `Å` …）。
#:
#: **中日韩不在它的覆盖里**。汉字由后面那段**按平台探测**出来的尾巴
#: （`cjk_fallback_tail()`）接住，见 ADR 0045。
FONT_FALLBACK_TAIL = ("DejaVu Sans",)

#: 中日韩回退候选，**按平台分组、组内按偏好排序**（ADR 0045）。这是候选名单，
#: 不是承诺：进链的只有 `findfont(fallback_to_default=False)` 真解析得到的那些，
#: 所以链上每一环都画得出来，不会产生 matplotlib 的 "Font family not found"。
#: 本平台那组排最前，其它平台的名字跟在后面——Noto / 思源这类跨平台字体装在
#: 哪台机器上都该认。名字全是系统自带或用户自装的；它们**合起来画不全 GBK 范围内的字**（一张都没装、或装的缺字）时，
#: 随包的 Noto Sans / Serif SC 排在它们后面补缺（`_decide_bundled`，ADR 0045 §8，修订了「不给 matplotlib 分发任何字体」）。
#:
#: 组内顺序的理由：无衬线优先（与 matplotlib 默认的 DejaVu Sans 一致），
#: 简体优先，操作系统自带的排在需要另装的前面。
#: macOS 上 `PingFang SC` 只在部分系统版本里被 matplotlib 扫得到（.ttc 只读
#: 第一张脸，不少版本上那张脸叫 PingFang HK），所以紧跟着 Hiragino Sans GB。
CJK_FALLBACK_CANDIDATES: dict[str, tuple[str, ...]] = {
    "darwin": (
        "PingFang SC",
        "Hiragino Sans GB",
        "STHeiti",
        "Heiti SC",
        "Songti SC",
        "Arial Unicode MS",
        # 繁体 / 日 / 韩：macOS 自带（本机 font_manager 列表实测有），排在简体名单之后，不改变任何已有选择
        "PingFang TC",
        "PingFang HK",
        "Hiragino Sans",
        "Apple SD Gothic Neo",
    ),
    "win32": (
        "Microsoft YaHei",
        "SimHei",
        "DengXian",
        "SimSun",
        "KaiTi",
        # 繁体 / 日 / 韩：Microsoft 的 Windows 10 / 11 字体清单里都有（learn.microsoft.com/typography/fonts/windows_11_font_list）；
        # 个别版本把它们放在按需安装包里，没装就不进链（探测只认真解析得到的）
        "Microsoft JhengHei",
        "Yu Gothic",
        "Malgun Gothic",
    ),
    "linux": (
        "Noto Sans CJK SC",
        "Source Han Sans SC",
        "Source Han Sans CN",
        "WenQuanYi Zen Hei",
        "WenQuanYi Micro Hei",
        "Noto Serif CJK SC",
        "Source Han Serif SC",
        "Droid Sans Fallback",
        "AR PL UMing CN",
        # 用户自己装了 Google 的 Noto Sans / Serif SC（非随包那份）：同样是系统字体，优先于随包的
        "Noto Sans SC",
        "Noto Serif SC",
    ),
}

#: 设成 `0` 关掉中日韩尾巴（只留 DejaVu Sans）。这是**诊断 / 测试开关**：
#: 「方框要被报成问题」那一族用例需要一个确定没有中文字体的世界，而 CI 机器
#: 装没装 Noto CJK 我们说了不算。它不是产品设置，界面上没有它。
CJK_FALLBACK_ENV = "TAVOTTO_CJK_FALLBACK"


def cjk_fallback_candidates() -> tuple[str, ...]:
    """本平台那组在前、其它平台的跟在后面，去重、保序。"""
    here = sys.platform if sys.platform in CJK_FALLBACK_CANDIDATES else "linux"
    seen: dict[str, None] = {}
    for plat in (here, *(p for p in CJK_FALLBACK_CANDIDATES if p != here)):
        for name in CJK_FALLBACK_CANDIDATES[plat]:
            seen.setdefault(name, None)
    return tuple(seen)


# ---------------------------------------------------------------------------
# 字体的中文名（name 表）
#
# matplotlib 给字体登记的名字是 FreeType 的 `family_name`，而 FreeType 把 name 表
# 记录转成 ASCII 时每个非 ASCII 码元都换成 `?`。于是：
#   * 同时有英文名的字体（Songti SC / 宋体-简）登记成英文名——能用，但下拉里认不出；
#   * 只有中文名的字体（狮尾、方正、汉仪……）登记成 `??????SC`——下拉不列
#     （`manifest.installed_font_families`），按名字也分不清是哪一张。
# 两件事都从 name 表的原始记录解决：前者给英文名配一个中文显示名（只用于显示，
# 值仍是 matplotlib 认的那个名字），后者用 FreeType 本来想用的那条记录**正确解码**
# 出的真名给同一批脸补登记一个别名，按真名就选得中、画得出。
# ---------------------------------------------------------------------------


def _font_face(entry):
    """注册表里这一条登记对应的那张脸（打开字体只经 `open_font_face` 一处）。"""
    return open_font_face(str(entry.fname), entry_face_index(entry))


#: (哪一个 `fontManager`, 它的 `ttflist` 里已经看过的条数)。`addfont` 只往尾部追加，
#: 脚本自己注册的字体（重跑时也会）从这里接着补，已看过的不再读 name 表。游标只对
#: **那一个**注册表有效：用户代码重载 / 替换了 `font_manager.fontManager`（或
#: `_load_fontmanager` 重建），新表从头扫——只认长度的话，新表条数不超过旧游标就整份
#: 跳过，只有中文名的族一直是 `??`。与 `font_generation` 同一口径：认对象本身。
_ALIAS_CURSOR: tuple[object | None, int] = (None, 0)


def register_font_name_aliases() -> int:
    """给登记名被 FreeType 读成 `?` 的脸补登记真名（幂等、增量）。返回补了几条。

    别名是同一张脸的**另一条登记**（`dataclasses.replace(entry, name=真名)`），
    字重 / 字形 / 文件 / 面索引全部照抄，所以按真名解析与按 `??` 名解析落到同一个
    文件。写回不改脚本，override 里存的就是这个真名；热会话、一次性重放 worker 与
    native bridge 都在第一次问字体之前调到这里（`font_installed` /
    `manifest.installed_font_families` / `figsession.instrument_all`），同一台机器
    上三处解析一致。换一台没有这个字体的机器，真名照样报「未安装」。
    """
    global _ALIAS_CURSOR
    import dataclasses

    from matplotlib import font_manager

    ensure_bundled_cjk()  # 随包中文字体要不要注册，在第一次读注册表之前定下来（见该函数）
    fm = font_manager.fontManager
    owner, seen = _ALIAS_CURSOR
    if owner is not fm:
        seen = 0
    if seen >= len(fm.ttflist):
        return 0
    fresh = fm.ttflist[seen:]
    added = []

    def key_of(e) -> tuple[str, int]:
        return (str(e.fname), entry_face_index(e))

    registered: dict[tuple[str, int], set[str]] = {}
    for entry in fm.ttflist:
        registered.setdefault(key_of(entry), set()).add(str(entry.name))
    # 一张脸只认**第一条**登记（FreeType 的 family_name）。matplotlib 3.11 自己会按
    # 英文语言 ID 的记录补登记别名（`_get_font_alt_names`）——那条记录里装的若本来
    # 就是中文，它已经登记了一个正确的 Unicode 名，再补一个同一个文件就会在下拉里
    # 出现两个名字，这种脸跳过
    names: dict[tuple[str, int], tuple[str, str | None]] = {}
    for entry in fresh:
        key = key_of(entry)
        if key in names:
            first, true = names[key]
            if str(entry.name) == first and true:
                added.append(dataclasses.replace(entry, name=true))
            continue
        true = None
        if "?" in str(entry.name):
            try:
                records = _family_records(_font_face(entry))
            except (OSError, RuntimeError, ValueError):
                records = []
            decoded = {r[3] for r in records if any(ord(c) > 127 for c in r[3])}
            if not (decoded & registered[key]):
                true = _true_name(str(entry.name), records)
            if true and "?" in true:
                true = None
        names[key] = (str(entry.name), true)
        if true:
            added.append(dataclasses.replace(entry, name=true))
    if added:
        fm.ttflist.extend(added)
        fm._findfont_cached.cache_clear()
        _FONT_PRESENT.clear()
    _ALIAS_CURSOR = (fm, len(fm.ttflist))
    return len(added)


def font_display_names(families, *, read_labels=None) -> dict[str, str]:
    """{matplotlib 认的族名: 中文显示名}——只收有中文名且与原名不同的。

    只用于**显示**：写进 override、交给 `set_fontfamily` 的仍是原名（英文名才是
    matplotlib 按名字找得到的那个）。每个族读一张脸的 name 表（本机 758 个族约
    0.2 s），调用方按进程缓存。
    """
    from matplotlib import font_manager

    # ttflist 来自无序的系统文件集合。同一个族的多个字重可能有不同的中文
    # name 记录。只为下拉取一张直立、接近常规字重的代表脸，平局按文件与
    # 集合索引稳定选取。绝不重排真实注册表或改变绘制时的 Matplotlib 匹配。
    def display_order(entry):
        try:
            weight = font_manager.fontManager.score_weight("normal", entry.weight)
        except (AttributeError, KeyError, TypeError, ValueError):
            weight = 1.0
        return (
            getattr(entry, "style", None) != "normal",
            weight,
            str(entry.fname),
            entry_face_index(entry),
        )

    wanted = set(families)
    entries = (e for e in font_manager.fontManager.ttflist if str(e.name) in wanted)
    out: dict[str, str] = {}
    done: set[str] = set()
    for entry in sorted(entries, key=display_order):
        name = str(entry.name)
        if name in done:
            continue
        done.add(name)
        try:
            labels = (
                read_labels(entry)
                if read_labels is not None
                else font_display_labels(_font_face(entry))
            )
            zh = labels.get(name)
        except (OSError, RuntimeError, ValueError):
            continue
        if zh:
            out[name] = zh
    return out


#: 探测结果按进程缓存，随字体注册表的代次失效（`sync_font_caches`）。
#: （`manifest._font_installed` 读的也是这一张表——「这个名字画不画得出」
#: 全 worker 只有一个判据。）
_FONT_PRESENT: dict[str, bool] = {}

#: 下面这些派生缓存上次对齐时的字体注册表代次（`font_generation`）。
_FONT_GEN: tuple | None = None


def font_generation() -> tuple:
    """matplotlib 字体注册表此刻的「代次」：注册表对象本身 + 登记了多少张脸。

    认的是**对象本身**，不是 `id()`：旧注册表被回收后新对象可能拿到同一个 id，
    按 id 比就会把新表当成旧表。代次里持着对象，旧表在下一次对齐之前不会被回收。

    字体装没装**不是**一个 worker 生命周期里的常量：脚本自己 `addfont`、fname 放开时
    我们替它 `addfont`（`_face_of_font_file`）、native 会话两次 `plt.show()` 之间引入
    项目字体，都会让注册表变长；`_load_fontmanager` 重建则换掉整个对象。matplotlib
    自己的 `findfont` 缓存在 `addfont` 里清掉了，我们从它派生的缓存只认这一个代次。
    """
    from matplotlib import font_manager

    fm = font_manager.fontManager
    return (fm, len(fm.ttflist), len(fm.afmlist))


def sync_font_caches() -> tuple:
    """以 `fontManager` 为数据源的派生缓存的**唯一**失效点：代次变了就全部作废。

    名单：本模块的 `_FONT_PRESENT`（画不画得出）、`_CJK_TAIL`（回退尾巴）、
    `_FILE_FACE`（fname 反查，结论取决于同族还登记了哪些脸）；`manifest` 的
    `installed_font_families` / `installed_font_display_names` 按代次作缓存键。每个读缓存
    的入口先调这里。
    """
    global _FONT_GEN, _CJK_TAIL
    gen = font_generation()
    if gen != _FONT_GEN:
        _FONT_GEN = gen
        _FONT_PRESENT.clear()
        _CJK_TAIL = None
        _FILE_FACE.clear()
    return gen


def font_installed(name: str) -> bool:
    """这个运行时**画得出来**这个字体名吗？

    走 matplotlib 自己的解析路径，所以「列出来的」== 「画得出来的」。
    `fallback_to_default=False` 是关键：默认的回退会让任何名字都「成功」，
    正是它让 playground 里选 Times New Roman 静默变成 DejaVuSans——链路全通、
    override 记下了、图重绘了，只有字形没变，界面还报告成功。
    """
    register_font_name_aliases()  # 只有中文名的字体按真名才找得到（补登记会让代次变）
    sync_font_caches()
    hit = _FONT_PRESENT.get(name)
    if hit is None:
        # 下拉首选项也会包含本机没有的具体字体。用与 CJK 候选相同的判据
        # 避免逐个穷举所有字重；仍按原来的注册表代次失效，绝不把“在表里”
        # 当作“画得出来”。通用族、用户自定的解析器照常实际查询。
        registered = _registered_font_names()
        if registered is not None and type(name) is str and name.lower() not in registered:
            _FONT_PRESENT[name] = False
            return False
        from matplotlib import font_manager

        try:
            # **列表形式**，不是裸字符串：`FontProperties(family="DFYanKaiW7-B5")`
            # 只给 family 一个参数时会被当成 fontconfig 模式来解析，连字符是它的
            # 分隔符，当场 ParseException——装得好好的字体被判成「没装」。
            # `set_fontfamily` 存的本来就是列表，这里问的要与画的时候同一条路。
            font_manager.findfont(
                font_manager.FontProperties(family=[name]), fallback_to_default=False
            )
            hit = True
        except (ValueError, RuntimeError):
            hit = False
        _FONT_PRESENT[name] = hit
    return hit


_CJK_TAIL: tuple[str, ...] | None = None

#: 随包的中文字体（ADR 0045 §8）：allowlist（`rendercore/fonts_allowlist.json`，字体政策的唯一权威）里 `family`
#: 为 `cjk` / `cjk-serif` 的那几张脸 → matplotlib 登记的族名。**系统中文字体画不全 GBK 范围内的字时**才注册、
#: 才排在回退链最后（`_decide_bundled`）；系统字体永远在它前面。
BUNDLED_CJK_FAMILIES = {"cjk": "Noto Sans SC", "cjk-serif": "Noto Serif SC"}
#: 字体目录的排他覆盖，与 `rendercore.fonts.ENV_FONTS_DIR` 同名同义（worker 继承父进程环境；两边字面相同由
#: `tests/test_cjk_bundled_fonts.py` 看护）。
BUNDLED_FONTS_ENV = "TAVOTTO_FONTS_DIR"

_BUNDLED_CJK: tuple[str, ...] | None = None
#: 做决定那一刻**真正是系统字体**的候选。随包的族名（`Noto Sans SC` / `Noto Serif SC`）也在候选表里（用户自己装了
#: Noto SC 的情形），注册之后 `font_installed` 对它们也说「有」——靠这一份分得清哪些本来就是系统的。
_SYSTEM_AT_DECISION: frozenset[str] = frozenset()


def _bundled_paths() -> tuple[str, str]:
    """(字体目录, allowlist 文件)。本文件在 `<包>/engine/`，所以两者与父进程 `rendercore.fonts` 看到的是同一处：
    源码树 / wheel / PyInstaller 的 `_MEIPASS/tavotto/` 里布局一致（`tavotto.spec` 的 datas）。"""
    pkg = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    override = os.environ.get(BUNDLED_FONTS_ENV)
    return (
        override if override else os.path.join(pkg, "resources", "fonts"),
        os.path.join(pkg, "rendercore", "fonts_allowlist.json"),
    )


def _sha256_of(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _bundled_faces(families=BUNDLED_CJK_FAMILIES) -> dict[str, list[str]]:
    """随包字体 → 每族**已核过字节**的文件路径；不注册、不读注册表。

    只认 allowlist 里登记的字节（`rendercore/fonts.py` 的规则 1）：逐张核 sha256，不符的整族不要——
    把别的字体拷进目录不会让它变成回退字体。常规与粗体两个字重都要在（轴标题是粗体，与 `pick_fonts` 同一条要求），
    缺一个整个族都不用，不让粗体悄悄落到别的脸上。目录缺 / allowlist 读不了就是空表。
    """
    out: dict[str, list[str]] = {}
    try:
        fonts_dir, allowlist = _bundled_paths()
        with open(allowlist, encoding="utf-8") as fh:
            faces = list(json.load(fh)["faces"].values())
        for key, name in families.items():
            mine = [f for f in faces if f.get("family") == key]
            slants = (False,) if key in BUNDLED_CJK_FAMILIES else (False, True)
            if {(f.get("bold"), f.get("italic")) for f in mine} != {
                (bold, italic) for bold in (False, True) for italic in slants
            }:
                continue
            paths = []
            for f in mine:
                path = os.path.join(fonts_dir, *str(f["file"]).split("/"))
                if not os.path.isfile(path) or _sha256_of(path) != f["sha256"]:
                    break
                paths.append(path)
            else:
                out[name] = paths
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}
    return out


def _gbk_chars() -> frozenset[int]:
    """GBK 双字节编码里的全部字符：GB 2312 的 6763 个汉字、日常的全角标点与符号、GBK 扩展的汉字。
    用 Python 自带的编码表，不另存名单。「一台机器的中文字体够不够用」按它量（`_needed_bundled_faces`）。"""
    out: set[int] = set()
    for hi in range(0x81, 0xFF):
        for lo in range(0x40, 0xFF):
            if lo == 0x7F:
                continue
            try:
                text = bytes((hi, lo)).decode("gbk")
            except UnicodeDecodeError:
                continue
            if len(text) == 1:
                out.add(ord(text))
    return frozenset(out)


def _charmap_of(path, index: int = 0) -> set[int]:
    return set(open_font_face(str(path), index).get_charmap())


def _needed_bundled_faces(system: tuple[str, ...]) -> dict[str, list[str]]:
    """仅在系统字体缺少 GBK 字符时检查随包字体能否补足其中的字形。"""
    if not system:
        return _bundled_faces()
    from matplotlib import font_manager

    # 原判据是 (随包覆盖 ∩ GBK) − 系统覆盖。先求 GBK − 系统覆盖，
    # 已为空时就无需读取四个大字体。集合按实际解析到的文件和面逐张扣。
    missing = set(_gbk_chars())
    for name in system:
        try:
            path = font_manager.findfont(
                font_manager.FontProperties(family=[name]), fallback_to_default=False
            )
            missing.difference_update(_charmap_of(path, font_face_index(path)))
        except (OSError, RuntimeError, ValueError):
            continue
        if not missing:
            return {}

    # 有缺口仍先核对两种字重的 SHA-256，只有经过核验的脸才参与判定及注册。
    faces = _bundled_faces()
    try:
        if any(not missing.isdisjoint(_charmap_of(paths[0])) for paths in faces.values()):
            return faces
    except (OSError, RuntimeError, ValueError, IndexError):
        return faces  # 与原来一样，读不出随包字形表时交给注册步骤处理
    return {}


def _decide_bundled(system: tuple[str, ...]) -> tuple[str, ...]:
    """随包中文字体注册不注册——**每进程只定一次**，之后的回退尾巴与注册表都按这一次的结论。

    系统中文字体画得全（`_needed_bundled_faces` 返回空表）就什么都不注册：这台机器的行为与没有随包字体时逐字相同。
    一张系统字体都没有、或有但缺字，就注册随包的 Noto Sans / Serif SC；它们排在系统字体**后面**（`cjk_fallback_tail`），
    系统字体画得出的字照旧由它画，只有它缺的字才由 Noto 接手（matplotlib 逐字形回退）。
    """
    global _BUNDLED_CJK, _SYSTEM_AT_DECISION
    if _BUNDLED_CJK is not None:
        return _BUNDLED_CJK
    _SYSTEM_AT_DECISION = frozenset(system)
    found: list[str] = []
    faces = _needed_bundled_faces(system)
    if faces:
        try:
            from matplotlib import font_manager

            for name, paths in faces.items():
                for path in paths:
                    font_manager.fontManager.addfont(path)
                found.append(name)
        except (OSError, RuntimeError, ValueError):
            found = []
    sync_font_caches()  # 注册让代次变了：派生缓存先作废，下面的探测才读得到新脸
    _BUNDLED_CJK = tuple(n for n in found if font_installed(n))
    return _BUNDLED_CJK


def bundled_cjk_families() -> tuple[str, ...]:
    """这个进程里**已注册**的随包中文字体族名（无衬线在前）；还没定（没算过回退尾巴）时先定。"""
    if _BUNDLED_CJK is None:
        cjk_fallback_tail()
    return _BUNDLED_CJK or ()


_BUNDLED_DECIDED = False


def ensure_bundled_cjk() -> None:
    """在**第一次读字体注册表之前**决定随包中文字体注册不注册（每进程一次）。

    注册是懒的（只有算回退尾巴时才发生），而 manifest 的 `font_families` 等是读注册表的：先读的那份 manifest 没有
    Noto、后读的有，同一张图的两次渲染（编辑后写回再还原、预览与导出）就不相等。所以所有读注册表的入口
    （`font_installed` / `manifest.installed_font_families` / `figsession.instrument_all`，都先经
    `register_font_name_aliases`）先过这里；系统中文字体画得全时这里什么都不注册。"""
    global _BUNDLED_DECIDED
    if _BUNDLED_DECIDED:
        return
    _BUNDLED_DECIDED = True
    cjk_fallback_tail()


def _registered_font_names() -> set[str] | None:
    """原版解析器的实际注册名和通用族。只用于排除不可能命中的名字。"""
    from matplotlib import font_manager as fm

    manager = fm.fontManager
    aliases = getattr(fm, "font_family_aliases", None)

    # 自定义解析器或没有公开族名清单的旧版本仍逐个问。具体名字来自
    # FontProperties(family=[name])，通用族还要查 rcParams，不能排除。
    def stock(owner, method: str) -> bool:
        fn = getattr(owner, method, None)
        cls = "FontManager" if owner is manager else "FontProperties"
        return (
            (owner is not manager or getattr(fn, "__self__", None) is manager)
            and getattr(fn, "__module__", None) == fm.__name__
            and getattr(fn, "__qualname__", None) == f"{cls}.{method}"
        )

    if not (
        type(manager) is fm.FontManager
        and fm.findfont == manager.findfont
        and aliases is not None
        and getattr(fm.FontProperties, "__module__", None) == fm.__name__
        and all(
            stock(fm.FontProperties, method) for method in ("__init__", "set_family", "get_family")
        )
        and all(
            stock(manager, method)
            for method in ("findfont", "_findfont_cached", "score_family", "get_font_names")
        )
    ):
        return None
    names = {name.lower() for name in manager.get_font_names()}
    names.update(aliases)
    return names


def _installed_cjk_candidates() -> tuple[str, ...]:
    """先排除注册表中不存在的具体族名，剩下的逐一经 findfont 最终确认。"""
    from matplotlib import font_manager as fm

    register_font_name_aliases()
    candidates = cjk_fallback_candidates()
    manager = fm.fontManager
    registry = manager.ttflist
    generation = font_generation()
    names = _registered_font_names()
    if names is None:
        return tuple(n for n in candidates if font_installed(n))
    # findfont 遇到已移走的字体文件时可能原地重建管理器、替换整个
    # ttflist。此后不再用这份名单，也不跨调用缓存任何未命中。
    return tuple(
        n
        for n in candidates
        if (
            n.lower() in names or registry is not manager.ttflist or generation != font_generation()
        )
        and font_installed(n)
    )


def cjk_fallback_tail() -> tuple[str, ...]:
    """这台机器上**画得出**的中日韩候选，按偏好顺序：系统候选在前，随包的 Noto Sans / Serif SC（若注册了）在最后。

    随包字体只**补缺**：系统字体画得全就不注册（见 `_decide_bundled`）；画不全就排在系统字体之后，matplotlib
    逐字形回退，系统字体能画的字保持原样。没有一张可用就是空元组。

    进程内缓存，随字体注册表的代次失效：它跟在每一段文字的族列表后面，一次 build
    要问几百遍。（「随包字体注册不注册」不随代次重算，只定一次。）
    """
    global _CJK_TAIL
    sync_font_caches()
    if _CJK_TAIL is None:
        if os.environ.get(CJK_FALLBACK_ENV, "").strip() == "0":
            _CJK_TAIL = ()
        else:
            if _BUNDLED_CJK is None:
                # 先看**真正的**系统字体：随包的族名也在候选表里（用户自己装了 Noto SC 的情形），注册之后再问就分不出来了
                _decide_bundled(_installed_cjk_candidates())
            bundled = _BUNDLED_CJK or ()
            # 注册进来的随包族名不按候选表的位置排（Linux 组在候选表最前，会跳到别的系统字体前面）：
            # 本来就是系统字体的照旧按候选顺序，随包的一律在最后
            system = tuple(
                n
                for n in _installed_cjk_candidates()
                if n not in bundled or n in _SYSTEM_AT_DECISION
            )
            _CJK_TAIL = (*system, *(n for n in bundled if n not in system))
    return _CJK_TAIL


def fallback_tail() -> tuple[str, ...]:
    """完整的回退尾巴：平台无关的 DejaVu Sans，再接本机探测到的中日韩脸。"""
    return (*FONT_FALLBACK_TAIL, *cjk_fallback_tail())


#: 名字里带这些词的拉丁 / 中文字体算衬线（PANOSE 没填时的后备；`_is_serif_family`）
_SERIF_NAME = re.compile(
    r"(?<!sans )(?<!sans-)serif|times|stix|roman|georgia|garamond|palatino|cambria|tinos|minion|charter|song|ming|mincho",
    re.I,
)


def _is_serif_family(name: str) -> bool:
    """这个正文族是衬线吗：通用族按名字；具体字体先看 OS/2 的 PANOSE（字体自己填的，`bSerifStyle` 2–10 衬线、
    11–15 无衬线），没填（全 0 / 非拉丁文本类）再按名字。只用来给随包中文字体挑 Serif / Sans 哪张在前。"""
    low = name.lower()
    if low == "serif":
        return True
    if low in ("sans-serif", "sans", "monospace", "cursive", "fantasy"):
        return False
    try:
        from matplotlib import font_manager

        path = font_manager.findfont(
            font_manager.FontProperties(family=[name]), fallback_to_default=False
        )
        table = open_font_face(str(path), font_face_index(path)).get_sfnt_table("OS/2")
        panose = bytes((table or {}).get("panose") or b"")
        if len(panose) >= 2 and panose[0] == 2:
            if 2 <= panose[1] <= 10:
                return True
            if 11 <= panose[1] <= 15:
                return False
    except (ValueError, RuntimeError, OSError):
        pass
    return _SERIF_NAME.search(name) is not None


_CHART_SUBSTITUTES = contextvars.ContextVar("chart_substitutes", default={})


@contextlib.contextmanager
def _chart_faces(needed):
    """Temporarily extend the serial chart worker's font list, even across a failed draw."""
    global _ALIAS_CURSOR
    from matplotlib import font_manager

    fm = font_manager.fontManager
    original, cursor = fm.ttflist, _ALIAS_CURSOR
    fm.ttflist = original.copy()
    try:
        for paths in _bundled_faces(needed).values():
            start = len(fm.ttflist)
            try:
                for path in paths:
                    fm.addfont(path)
            except (OSError, RuntimeError, ValueError):
                # A partially registered family could silently lose bold or italic.
                del fm.ttflist[start:]
        yield
    finally:
        fm.ttflist, _ALIAS_CURSOR = original, cursor
        fm._findfont_cached.cache_clear()
        sync_font_caches()


@contextlib.contextmanager
def chart_font_substitutes(equivalents):
    """Resolve missing chart faces before measuring anything, including unpatched labels."""
    missing = {name: pair for name, pair in equivalents.items() if not font_installed(name)}
    needed = {key: alt for key, alt in missing.values() if not font_installed(alt)}
    with _chart_faces(needed) if needed else contextlib.nullcontext():
        token = _CHART_SUBSTITUTES.set(
            {name: alt for name, (_, alt) in missing.items() if font_installed(alt)}
        )
        try:
            yield
        finally:
            _CHART_SUBSTITUTES.reset(token)


def chart_font_family(family: str) -> list[str]:
    """Keep the requested name for the inspector even when a substitute is used."""
    alternate = _CHART_SUBSTITUTES.get().get(family)
    return [family, alternate] if alternate else [family]


def _family_chain(fam) -> list[str]:
    """正文族（一个名字或一条链）+ 回退尾巴。已经点了名的不重复加。

    用户 / 脚本给的名字**原样留在最前**：`get_fontfamily()[0]` 仍然是它，
    manifest 与预检报的都是它；尾巴只在正文那张脸缺字形时逐字形接手。
    """
    head = [str(f) for f in fam] if isinstance(fam, (list, tuple)) else [str(fam)]
    if len(head) == 1:
        head = chart_font_family(head[0])
    tail = list(fallback_tail())
    sans, serif = BUNDLED_CJK_FAMILIES["cjk"], BUNDLED_CJK_FAMILIES["cjk-serif"]
    if sans in tail and serif in tail and tail.index(sans) < tail.index(serif):
        # 随包的中文字体两张都在：衬线正文配衬线中文、无衬线配无衬线（第一个画得出的正文族说了算）
        lead = next((f for f in head if f in _GENERIC_FONT_FAMILIES or font_installed(f)), None)
        if lead is not None and _is_serif_family(lead):
            i, j = tail.index(sans), tail.index(serif)
            tail[i], tail[j] = serif, sans
    return head + [f for f in tail if f not in head]


#: worker 这一侧认的字体文件扩展名：TrueType / OpenType 及它们的字体集。fname 放开
#: （`_face_of_font_file`）只认这一份；字体集 `.ttc` / `.otc` 与 `manifest._ft_font`
#: 按面索引读字体集是同一套认法（父进程 `rendercore/fonts.py` 的批准字体扫描是另一个
#: 进程，名单与这里相同）。
FONT_FILE_SUFFIXES = (".ttf", ".otf", ".ttc", ".otc")

#: 字体文件身份（`font_file_key`）→ 能把它原样找回来的 (族名, style, variant, weight,
#: stretch)；`None` 表示按名字找不回同一个文件，只能留着 fname。按进程缓存。
_FILE_FACE: dict[tuple, tuple | None] = {}


def _same_file(a, b) -> bool:
    try:
        return os.path.samefile(os.fspath(a), os.fspath(b))
    except (OSError, TypeError):
        return False


def open_font_face(path: str, index: int):
    """打开字体文件里的**这一张脸**。索引非 0 只可能来自 3.11+ 的 `FontPath`，那些版本一定
    有 `face_index` 关键字；旧版走无关键字那支，签名与从前逐字相同。**不吞 TypeError**：
    真出现了「有索引却传不进去」，宁可当场炸，也不要退回去读错的那张脸。"""
    from matplotlib.ft2font import FT2Font

    return FT2Font(path, face_index=index) if index else FT2Font(path)


def _face_of_font_file(path: str) -> tuple | None:
    """`FontProperties(fname=…)` 指向的那个文件，按名字怎么点才能**找回它本身**。

    只认 `FONT_FILE_SUFFIXES`。fname 渲染时读的是路径带的那张脸（`font_face_index`：
    3.11+ 的 `FontPath` 可以指向字体集里第 N 张，更早恒为第 0 张），这里读、验证的也是它。
    没注册过的（脚本自带的字体文件）先 `addfont` 注册。按族名 + 字重 / 字形反查
    必须解析回**同一个文件（或字节相同的拷贝）的同一张脸**才算数——同名但版本
    不同的另一份、字重对不上的兄弟文件都会让正文那张脸变样，那种宁可不接回退，
    也不换掉拉丁字的脸（manifest 仍按那个文件照实报缺字）。

    字重 / 字形**先归一到界面的词表**再反查：「粗细」只认 normal / bold、「字形」
    只认 normal / italic（manifest 报的是 `str(get_fontweight())` /
    `str(get_fontstyle())`），Light 的 300、Oblique 写进 Text 会让下拉一项都选不中。
    归一之后仍然解析回同一个文件才放——同族里另有 Regular 的 Light 文件，按
    normal 找到的是 Regular，于是留着 fname。
    """
    sync_font_caches()
    key = font_file_key(path)
    if key in _FILE_FACE:
        return _FILE_FACE[key]
    path, index = key[0], key[-1]
    hit = None
    if os.path.splitext(path)[1].lower() in FONT_FILE_SUFFIXES:
        from matplotlib import font_manager

        try:
            entry = font_manager.ttfFontProperty(open_font_face(path, index))
            fm = font_manager.fontManager
            if not any(_same_file(e.fname, path) for e in fm.ttflist):
                fm.addfont(path)
            w = entry.weight  # 新版是数值，老版可能是 'light' 这样的名字
            w = font_manager.weight_dict.get(w, 400) if isinstance(w, str) else int(w)
            weight = "bold" if w >= 600 else "normal"
            style = "normal" if entry.style == "normal" else "italic"
            face = (entry.name, style, entry.variant, weight, entry.stretch)
            probe = font_manager.FontProperties(
                family=[face[0]], style=face[1], variant=face[2], weight=face[3], stretch=face[4]
            )
            found = font_manager.findfont(probe, fallback_to_default=False)
            # 同一份字节算同一张脸：项目里自带一份 times.ttf、系统里也装着 Times 时，
            # 按名字找到的是系统那份——画出来一个像素都不差
            same = _same_file(found, path) or filecmp.cmp(found, path, shallow=False)
            if same and font_face_index(found) == index:
                hit = face
        except (OSError, RuntimeError, ValueError):  # 坏字体文件：留着 fname，照旧渲染
            hit = None
    _FILE_FACE[key] = hit
    return hit


def _release_font_file(t: Text) -> bool:
    """脚本用 `FontProperties(fname=…)` 锁了单个字体文件的文字：换成等价的族名。

    matplotlib 里 fname 一旦有值，族列表**整个被忽略**，所有字形只从那一个文件
    里找——回退尾巴接上了也不起作用。实测（用户反馈，Windows）：改图助手把全局
    字体改成 `fname="times.ttf"` 之后，数字与拉丁字母正常、汉字全是方框；
    manifest 按族列表算 face / 缺字，于是还报「中文由回退链画出、没有缺字」，
    问题面板对方框一盏灯都不亮，下拉里改字体也改不动它（fname 照样压着）。

    换成「那个文件的族名 + 同样的字重 / 字形」之后，正文仍然是那一个文件（反查
    验证过），缺的字形才轮到尾巴。找不回同一个文件时原样不动。返回是否动过。
    """
    fp = t.get_fontproperties()
    path = fp.get_file()
    if path is None:
        return False
    face = _face_of_font_file(path)  # 原样传：`FontPath` 的面索引不许在这里丢掉
    if face is None:
        return False
    name, style, variant, weight, stretch = face
    fp = fp.copy()
    fp.set_file(None)
    fp.set_family([name])
    fp.set_style(style)
    fp.set_variant(variant)
    fp.set_weight(weight)
    fp.set_stretch(stretch)
    t.set_fontproperties(fp)
    return True


def ensure_text_fallback(t: Text) -> bool:
    """给一个 Text 的族列表补上回退尾巴；已经齐了就什么都不动。返回是否动过。

    脚本用 fname 锁了字体文件的，先换成族名（`_release_font_file`）——否则尾巴不起作用。
    """
    released = _release_font_file(t)
    fams = [str(f) for f in (t.get_fontfamily() or [])]
    chain = _family_chain(fams) if fams else _family_chain(list(mpl.rcParams["font.family"]))
    if chain == fams:
        return released
    t.set_fontfamily(chain)
    return True


def ensure_figure_fallback(fig) -> int:
    """脚本跑完、采 baseline 之前：给图上**已经存在**的每一段文字补尾巴。

    为什么在这个时刻、而不是在脚本跑之前改 rcParams：脚本自己会改
    `font.family`（中文用户最常见的写法 `rcParams['font.family'] = 'SimHei'`
    会整个覆盖掉我们事先放进去的列表），也会给单个 Text 传
    `fontfamily=`——那两种都只有事后逐个补才管用。返回补过的个数。
    """
    n = 0
    for t in fig.findobj(Text):
        if ensure_text_fallback(t):
            n += 1
    return n


def ensure_rcparams_fallback(figures=()) -> None:
    """给 rcParams 的 `font.family` 补尾巴：之后**才**用默认 FontProperties 新建的
    Text 读的是它。幂等。

    这是兜底，不是兑现点：懒建的刻度标签从模板 tick 拷字体属性、图例重建
    （`rebuild_legend`）从旧文字拷，都不经 rcParams。今天没有哪条产品路径
    依赖它——`test_cjk_figure_text.py` 的变异反证里拿掉它不会红，那是已知的。

    **有 TeX 文字时不动**（`rcParams["text.usetex"]` 开着，或 `figures` 里任何一段 Text 的
    `get_usetex()` 为真）：TeX 管理器只认长度为 1 的 `font.family`，多一条尾巴就退成
    `serif`，所有 TeX 文字的度量随之变了——零编辑的导出就和脚本自己的第一次保存对不上
    （Celerite `sho.py`：x 轴下方整体上移 0.44 pt）。TeX 文字的字形由 TeX 出，逐字形
    回退本来就够不着，补了没有收益。同图里 `usetex=False` 的 CJK 文字走的是逐个 Text
    那一条（`ensure_figure_fallback`），不靠 rcParams。
    """
    tex = bool(mpl.rcParams["text.usetex"])
    if not tex:
        for fig in figures:
            try:
                tex = any(t.get_usetex() for t in fig.findobj(Text))
            except Exception:  # noqa: BLE001 — 用户的 artist 遍历时什么都可能抛
                # 这张图判不出有没有 TeX 文字：宁可不补 rcParams（逐 Text 兜底照常），异常也不能
                # 逃出去拖垮整批——这张图自己的坏会在逐图隔离块里（`ensure_figure_fallback`）照常记账
                tex = True
            if tex:
                break
    cur = [str(f) for f in mpl.rcParams["font.family"]]
    added = _RC_FAMILY_ADDED
    if tex:
        # 之前（脚本还没有 TeX 文字时）补进去的尾巴要**撤回**：native 脚本在两个屏障之间才开
        # usetex，留着多项族 TexManager 照样退成 serif。只撤我们追加的那一份——现值必须恰好
        # 等于我们写进去的链；脚本后来自己改过 `font.family` 的，那是脚本的值，不碰
        restore_rcparams_fallback()
        return
    if added and cur == added[1]:
        return  # 已经是我们补过的那份
    chain = _family_chain(cur)
    if chain != cur:
        mpl.rcParams["font.family"] = chain
        added[:] = [list(cur), list(chain)]
    else:
        added.clear()


def restore_rcparams_fallback() -> None:
    """撤回 `ensure_rcparams_fallback` 追加的尾巴：现值恰好等于我们写入的链才恢复补之前的值
    （脚本自己改过的不碰）。没补过就什么都不做。幂等。native 离开屏障时也走这里——
    尾巴只存在于屏障内，脚本接着跑时看到的是它自己的 `font.family`。"""
    added = _RC_FAMILY_ADDED
    if added and [str(f) for f in mpl.rcParams["font.family"]] == added[1]:
        mpl.rcParams["font.family"] = list(added[0])
    added.clear()


#: 我们往 `rcParams["font.family"]` 里追加过尾巴的记录 `[补之前的值, 补之后的值]`；空表示没补过。
#: 进程级，与 rcParams 同寿命（worker / native 一个进程一份脚本）。
_RC_FAMILY_ADDED: list = []


def _set_text_fontfamily(t: Text, v) -> None:
    """改字体连同 mathtext 一起改。set_fontfamily 只影响正文，$…$ 里的上下标
    仍按 mathtext 字体集渲染——同一个文字框里两种字体。把该 artist 的
    math_fontfamily 切到指向同一字体的公式字体集（`_mathtext_font_set`），正文与
    上下标才一致；只影响这一个 artist，多个文字可以各用各的。

    **正文字体按回退链设**（`_family_chain`）：只设一个名字时，那个字体缺的
    字形会画成方框；带上尾巴之后 matplotlib 逐字形退到 DejaVu Sans。用户选的
    那个族仍然是 `get_fontfamily()[0]`，manifest 与预检报的都是它。

    **正文字体优先落地**：mathtext 那一步是「让上下标跟着一起换」的加分项，
    换不成也不该把整条编辑拖失败——失败的表现是 warning，而一条 warning 就
    阻断写回。换不成时 `$…$` 留在默认字体集里，用户看得见（正文变了、公式
    没变），不是静默的。
    """
    fam = str(v[0]) if isinstance(v, (list, tuple)) else str(v)
    # **按回退链设，不按单个名字设**：matplotlib 3.6 起 family 是一条逐字形
    # 回退链，只给一个名字时缺的字形画成 .notdef 方框（实测 Times New Roman
    # 画 `×10⁵` 的 `⁵` `⁻` 是三个一模一样的空心框；任何拉丁字体画汉字都是）。
    # `get_fontfamily()[0]` 仍然是用户选的那个，manifest / 预检报的都是它。
    t.set_fontfamily(_family_chain(fam))
    math_set = _mathtext_font_set(fam)
    if math_set is None:
        return  # 正文已经改好；上下标留在默认字体集
    t.set_math_fontfamily(math_set)


def _get_text_fontfamily(t: Text):
    # 原生状态 = (family, math_fontfamily)，恢复时两者都要还原
    return (t.get_fontfamily(), t.get_math_fontfamily())


def _restore_text_fontfamily(t: Text, orig) -> None:
    fam, math = orig
    t.set_fontfamily(fam)
    t.set_math_fontfamily(math)


#: 本进程登记过的公式字体集名 → 它的 rm / it / bf / sf 四个 Fontconfig 模式。
_MATH_SETS: dict[str, dict[str, str]] = {}


def _mathtext_font_set(fam: str) -> str | None:
    """给 `set_math_fontfamily` 用的公式字体集名，指向 `fam`；指不过去回 None。

    正常是这个字体专属的一套（`_register_math_set`），只影响设了它名字的 artist。用到的
    matplotlib 私有接口缺失或形状不符时退回写进程级 `rcParams["mathtext.*"]` 并回 `"custom"`
    （多处改成不同字体时最后一次赢），不报错、不少字。同源：`scriptadjust._math_set` /
    `_math_custom`，两边同一套判据。
    """
    math_name = _mathtext_font_name(fam)
    if not math_name:
        return None
    patterns = {
        "rm": math_name,
        "it": _mathtext_font_name(fam, style="italic"),
        "bf": _mathtext_font_name(fam, weight="bold"),
        "sf": math_name,
    }
    key = f"tavotto-custom:{math_name}"
    if _register_math_set(key, patterns):
        return key
    try:
        for name, pattern in patterns.items():
            mpl.rcParams[f"mathtext.{name}"] = pattern
    except (ValueError, KeyError):
        return None
    return "custom"


def _register_math_set(key: str, patterns: dict[str, str]) -> bool:
    """把 `key` 登记成 matplotlib 认得的公式字体集：`custom` 集，rm / it / bf / sf 固定。

    **不写 rcParams 的 `mathtext.*`**：那是进程级的，改一处会带动别处用 custom 集的文字，
    撤销也还原不回来。名字进 `FontProperties` 的哈希，mathtext 的解析缓存按文字分得开。
    没有 artist 带这个名字时登记项不起任何作用：撤销（含 native 放行前的 `apply([])`）写回
    原字体集即完全还原。私有接口在这里按需取用，排一次试算核对形状；任何一步不成回 False，
    登记过的撤回。
    """
    try:
        from matplotlib._mathtext import UnicodeFonts
        from matplotlib.font_manager import FontProperties, findfont
        from matplotlib.mathtext import MathTextParser
        from matplotlib.rcsetup import _validators

        table = MathTextParser._font_type_mapping
        valid = _validators["mathtext.fontset"].valid
        if table["custom"] is not UnicodeFonts:
            return False
        if key not in table:

            class _FamilyFonts(UnicodeFonts):
                def __init__(self, *args, **kwargs):
                    super().__init__(*args, **kwargs)
                    for name, pattern in patterns.items():
                        self.fontmap[name] = findfont(pattern)

            try:
                table[key] = _FamilyFonts
                valid[key] = key
                MathTextParser("path").parse("$a$", prop=FontProperties(math_fontfamily=key))
            except Exception:
                table.pop(key, None)
                valid.pop(key, None)
                raise
    except Exception:  # noqa: BLE001 — 私有接口换了形状的任何表现都退回 rcParams 做法
        return False
    _MATH_SETS[key] = patterns
    return True


def mathtext_roman_pattern(math_family: str) -> str | None:
    """这个公式字体集画正体字用的模式（manifest 报 `math_face`）；内置集回 None。"""
    if math_family in _MATH_SETS:
        return _MATH_SETS[math_family]["rm"]
    if math_family == "custom":
        return str(mpl.rcParams.get("mathtext.rm") or "")
    # 导出的脚本只向 Matplotlib 登记。_math_custom 把已转义的正体模式用作键的后缀。
    prefix = "tavotto-custom:"
    if math_family.startswith(prefix):
        try:
            from matplotlib._mathtext import UnicodeFonts
            from matplotlib.font_manager import FontProperties
            from matplotlib.mathtext import MathTextParser
            from matplotlib.rcsetup import _validators

            fonts = MathTextParser._font_type_mapping.get(math_family)
            if (
                _validators["mathtext.fontset"].valid.get(math_family) == math_family
                and isinstance(fonts, type)
                and issubclass(fonts, UnicodeFonts)
            ):
                pattern = math_family[len(prefix) :]
                if pattern and FontProperties(pattern).get_file() is None:
                    return pattern
        except (ImportError, AttributeError, KeyError, TypeError, ValueError):
            return None
    return None


def _get_ticks_fontfamily(ts: "TickSet"):
    """脚本原样 = (第一条刻度标签的族链, 它的 mathtext 字体集, 逐条的原样)。

    前两项与 text 同一形状，供 `_apply_family_selection` 接后备字体；还原只认第三项——脚本可能
    给某一条刻度单独设过字体，拿第一条的写回去会把它们刷成一样。

    没有一条标签时按 rcParams 的族链算（`ensure_rcparams_fallback` 之后那份），
    还原时写回去的仍是这条链，所以「没标签 → 改 → 撤销」不会留下第二种状态。
    """
    labs = ts.labels
    if labs:
        first = (list(labs[0].get_fontfamily() or []), labs[0].get_math_fontfamily())
    else:
        first = (list(mpl.rcParams["font.family"]), str(mpl.rcParams["mathtext.fontset"]))
    return (*first, tickmodel.label_family_snapshot(ts))


def _label_axis(t):
    """轴标题归哪条轴（3D 的 `_mm_axis` / 2D 的 `_mm_pad_axis`，manifest 登记时打的标记）。"""
    return getattr(t, "_mm_axis", None) or t._mm_pad_axis


def _set_ticks_fontfamily(ts: "TickSet", v) -> None:
    """改整条轴的刻度文字字体（2026-09-13，保留式规范化补的一格）。

    刻度标签每次 draw 由 locator 现建，属性只有经 `tick_params` 才留得住：
    `labelfontfamily`（matplotlib ≥ 3.7，本仓库下界 3.8.4）写进
    `_major_tick_kw` / `_minor_tick_kw`，已有的与之后新建的标签都吃它。
    族按回退链设（`_family_chain`），理由同 `_set_text_fontfamily`。

    **mathtext 那一半只盖得住已经存在的标签**：对数轴的 `10^4` 由 mathtext
    字体集画，`tick_params` 没有 math 家族的键，只能逐条
    `set_math_fontfamily`；刻度**数量增长**后新建出来的那几条标签
    仍在默认字体集上。这是明示的边界——manifest 的 `math_face` 与最终产物的
    字体清单（`engine/artifactcheck.py`）都量得出它，不会被报成「已换字体」。
    """
    fam = str(v[0]) if isinstance(v, (list, tuple)) else str(v)
    ts.tick_params(labelfontfamily=_family_chain(fam))
    math_set = _mathtext_font_set(fam)
    if math_set is None:
        return
    for t in ts.labels:
        t.set_math_fontfamily(math_set)


def _apply_family_selection(artist, value: dict, original) -> None:
    """Apply an optional preferred fallback against the original family chain.

    The original is captured before any override so hot edits and a fresh replay
    always resolve the same chain. Keep every existing family in its order.
    """
    if set(value) != {"primary", "fallback"}:
        raise ValueError("invalid font family selection")
    primary, fallback = value["primary"], value["fallback"]
    if isinstance(primary, list) and primary and all(isinstance(f, str) for f in primary):
        # Existing list-valued overrides historically use their first entry.
        # Retain the list in the document so returning to auto restores it.
        primary = primary[0]
    if primary is not None and (not isinstance(primary, str) or not primary):
        raise ValueError("invalid primary font family")
    if not isinstance(fallback, str) or not fallback:
        raise ValueError("invalid fallback font family")
    families, math = original[:2]
    labels = artist.labels if isinstance(artist, TickSet) else [artist]
    if any(t.get_usetex() or t.get_fontproperties().get_file() is not None for t in labels):
        raise ValueError("font fallback is unavailable for TeX or a locked font file")
    chain = list(families)
    if not chain:
        chain = list(mpl.rcParams["font.family"])
    if primary is not None:
        chain[0] = primary
    if font_installed(fallback) and fallback not in chain[:1]:
        chain = [chain[0], fallback, *(f for f in chain[1:] if f != fallback)]
    if isinstance(artist, TickSet):
        artist.tick_params(labelfontfamily=chain)
        labels = artist.labels
    else:
        artist.set_fontfamily(chain)
    math_set = math if primary is None else _mathtext_font_set(primary)
    if math_set is not None:
        for t in labels:
            t.set_math_fontfamily(math_set)


def _restore_ticks_fontfamily(ts: "TickSet", orig) -> None:
    tickmodel.restore_label_family(ts, orig[2])


# ---------------------------------------------------------------------------
# 图内独立箭头（FancyArrowPatch）：端点拖动 + 箭头样式
# ---------------------------------------------------------------------------
_ARROWSTYLES = [
    "-",
    "->",
    "-|>",
    "<-",
    "<|-",
    "<->",
    "<|-|>",
    "|-|",
    "]-[",
    "simple",
    "fancy",
    "wedge",
]


def _arrowstyle_name(a) -> str:
    """当前 ArrowStyle 的注册名；识别不出（带参数的自定义写法）报 'custom'，
    前端把它放进选项里，选它 = 保持脚本原样。"""
    from matplotlib.patches import ArrowStyle

    st = a.get_arrowstyle()
    for name, cls in ArrowStyle._style_list.items():  # noqa: SLF001
        if type(st) is cls:
            return name
    return "custom"


def _set_arrowstyle(a, v) -> None:
    if str(v) == "custom":
        return  # 占位项：脚本用了带参数的自定义样式，选它就是不动
    a.set_arrowstyle(str(v))


class _SolidHeadRenderer:
    """转给真 renderer；一次 draw 里**第二个起**的不同 path 对象（箭头头 / 括号）改用实线画。

    `FancyArrowPatch.draw` 把 ArrowStyle 给出的 `[杆, 头A?, 头B?]` 逐个 `draw_path`，同一个 gc、同一套
    虚线。按 path 对象认（不按调用次数）：路径效果会把同一条 path 画好几遍。间隙色那一遍（gc 上是
    反相虚线）对头整个跳过——头是实线，没有间隙。`simple` / `fancy` / `wedge` 杆头是一条轮廓，
    只有一个 path，原样虚线。
    """

    def __init__(self, renderer, arrow):
        self._renderer = renderer
        self._arrow = arrow
        self._paths: list = []

    def __getattr__(self, name):
        return getattr(self._renderer, name)

    def draw_path(self, gc, path, transform, rgbFace=None):  # noqa: N803
        if not any(p is path for p in self._paths):
            self._paths.append(path)
        offset, dashes = gc.get_dashes()
        if self._paths[0] is path or dashes is None:
            return self._renderer.draw_path(gc, path, transform, rgbFace)
        main = getattr(self._arrow, "_dash_pattern", None)
        if main is not None and (offset, dashes) != tuple(main):
            return None  # 间隙色那一遍
        gc.set_dashes(0, None)
        try:
            return self._renderer.draw_path(gc, path, transform, rgbFace)
        finally:
            gc.set_dashes(offset, dashes)


_NO_INSTANCE_DRAW = object()


def _install_solid_head_draw(a) -> None:
    """箭头改虚线时只虚杆、头保持实线（PowerPoint 的画法）。实例级 draw 钩子，同 `_install_patch_resize_draw_hook`：
    只装一次，开关是 `_mm_solid_head`；脚本自己画的虚线箭头不碰（没走这个 setter）。"""
    a._mm_solid_head = True  # noqa: SLF001
    if a.__dict__.get("_mm_solid_head_hook") is not None:
        return
    native_draw = a.draw
    # 脚本自己挂在实例上的 draw（若有）：还原时原样放回，不是删掉（Codex #1848）
    a._mm_solid_head_prev = a.__dict__.get("draw", _NO_INSTANCE_DRAW)  # noqa: SLF001

    def solid_head_draw(renderer, *args, **kwargs):
        if getattr(a, "_mm_solid_head", False):
            renderer = _SolidHeadRenderer(renderer, a)
        return native_draw(renderer, *args, **kwargs)

    a._mm_solid_head_hook = solid_head_draw  # noqa: SLF001
    a.draw = solid_head_draw


def _set_arrow_linestyle(a, v) -> None:
    a.set_linestyle(str(v))
    _install_solid_head_draw(a)


def _restore_arrow_linestyle(a, orig) -> None:
    a.set_linestyle(orig)
    a._mm_solid_head = False  # noqa: SLF001
    hook = a.__dict__.pop("_mm_solid_head_hook", None)
    prev = a.__dict__.pop("_mm_solid_head_prev", _NO_INSTANCE_DRAW)
    # 钩子之后又被别的实例钩子包过：只关开关，不拆链
    if hook is not None and a.__dict__.get("draw") is hook:
        if prev is _NO_INSTANCE_DRAW:
            a.__dict__.pop("draw")
        else:
            a.draw = prev


class _ArrowPaint(tuple):
    """箭头 `color` 的「脚本原样」：`(边色规格, 填充规格)`。

    setter 用 `set_color` 一次写两色，原样却不能只记边色：脚本常把杆与帽配成两种颜色
    （`arrowprops=dict(fc=…, ec=…)`），撤销时拿边色 `set_color` 回去，填充就被盖成了边色。
    记的是 matplotlib 自己留着的**请求规格**（`_original_edgecolor` / `_original_facecolor`），
    不是烘过 alpha 的 RGBA：与 alpha override 谁先撤谁后撤，还原出来都是同一个颜色。
    """

    __slots__ = ()


def _get_arrow_paint(a) -> _ArrowPaint:
    return _ArrowPaint(
        (
            getattr(a, "_original_edgecolor", a.get_edgecolor()),
            getattr(a, "_original_facecolor", a.get_facecolor()),
        )
    )


def _restore_arrow_paint(a, orig: _ArrowPaint) -> None:
    a.set_edgecolor(orig[0])
    a.set_facecolor(orig[1])


def _linestyle_name(a) -> str:
    ls = a.get_linestyle()
    named = {"solid": "-", "dashed": "--", "dashdot": "-.", "dotted": ":"}
    if isinstance(ls, str):
        return named.get(ls, ls)
    return "-"  # (offset, seq) 自定义虚线：显示成实线占位，用户改了才覆盖


#: annotate 锚点坐标系里「拖完能逆算回去」的那几种：与 renderer 无关、变换可逆、
#: **与 dpi 无关**。其余写法（Artist / 可调用对象 / Transform / Bbox / 'polar'）一律
#: 不出端点——判不出能不能写回，就不宣称这项能力。'offset …' 只对文字那一端
#: （textcoords）成立。
#: **没有 'pixels'**（#552 评审）：像素单位的锚点是按应用那一刻的 figure dpi 逆算出来
#: 的原始像素值，导出 / 预览换一个 dpi（`savefig(dpi=600)`）像素值不变、图幅变了，
#: 箭头落到别处——热态 manifest ≠ 导出件。
#: **也没有 'fontsize'**（#552 第三轮评审）：这类变换按注释**当前字号**缩放，而字号是
#: 另一条 override——端点先落、字号后改时锚点跟着字号漂离请求的位置，`_must_replay`
#: 只在几何档变化时重放端点，字号不在其中。纯箭头注释的字号用户看不见也极少去改，
#: 为它把字号拉进「几何」档、牵动全部 figure 锚定 prop 的重放不值得。
#: 剩下 points / fraction：物理量或比例，与 dpi、字号都无关。
_ANN_COORD_BASES = ("figure", "subfigure", "axes")
_ANN_COORD_UNITS = ("points", "fraction")


def _ann_coords_invertible(coords, *, text_end: bool) -> bool:
    if isinstance(coords, tuple):
        return len(coords) == 2 and all(
            _ann_coords_invertible(c, text_end=text_end) for c in coords
        )
    if not isinstance(coords, str):
        return False
    if coords == "data":
        return True
    parts = coords.split()
    if len(parts) != 2 or parts[1] not in _ANN_COORD_UNITS:
        return False
    return parts[0] in _ANN_COORD_BASES or (text_end and parts[0] == "offset")


def annotation_arrow_owner(a, text: str | None = None):
    """这支箭头若是**纯箭头注释**（`annotate("", xy=…, xytext=…, arrowprops=…)`）
    且两端坐标系都可逆，回它的 Annotation；否则 None。

    只收空文字：有字的注释，箭尾从文字框算（`_arrow_relpos`），拖尾巴等于拖字——
    字自己已经能拖（`pos_frac`），两条 override 写同一个 `xyann` 只会互相盖写。
    `text` 给了就按它判（setter 用：这一轮 apply **将要**落成的文字，见
    `_annotation_text_after_apply`），否则看注释此刻的文字（manifest 用）。
    """
    ann = getattr(a, "_mm_annotation", None)
    if ann is None or ann.axes is None:
        return None
    if (ann.get_text() if text is None else text) != "":
        return None
    if not _ann_coords_invertible(ann.xycoords, text_end=False):
        return None
    if not _ann_coords_invertible(ann.anncoords, text_end=True):
        return None
    return ann


def _unit_scalar(v) -> float:
    """单位换算结果 → 一个 float。分类轴（坐标写成组名）的换算在 matplotlib 3.8 上回的是
    **只有一个元素的数组**：直接 `float()` 在 NumPy ≥ 1.25 给 DeprecationWarning、将来报错
    ——到那时图里只要有这样一根纯箭头注释，manifest 就建不出来。先取出唯一的元素。"""
    return float(np.asarray(v, dtype=float).reshape(-1)[0])


def _ann_point_display(ann, xy, coords):
    """注释的一个锚点 → display 像素。与 `Annotation._get_xy` 同一算法（'data'
    分量先过单位换算），只用于可逆坐标系（见 `_ann_coords_invertible`），
    所以 renderer 传 None。"""
    x, y = xy
    xc, yc = coords if isinstance(coords, tuple) else (coords, coords)
    if xc == "data":
        x = _unit_scalar(ann.convert_xunits(x))
    if yc == "data":
        y = _unit_scalar(ann.convert_yunits(y))
    return ann._get_xy_transform(None, coords).transform((x, y))  # noqa: SLF001


def annotation_arrow_display(ann):
    """纯箭头注释的 (箭尾, 箭头) display 坐标：箭尾 = `xyann`（空文字的文字框
    退化成一个点，`update_positions` 的 arrow_begin 就是它），箭头 = `xy`。
    与独立箭头的 `_posA_posB` 同口径：未扣 shrinkA / shrinkB。"""
    head = _ann_point_display(ann, ann.xy, ann.xycoords)
    tail = _ann_point_display(ann, ann.xyann, ann.anncoords)
    return tail, head


class _AnnAnchors(tuple):
    """纯箭头注释的原样：(xy, xyann, annotation_clip)。与独立箭头的端点对区分开，
    还原时认得出该写回哪一边。只活在 originals 里，不过 JSON。"""


def _set_annotation_arrow(ann, da, db) -> None:
    """把纯箭头注释的两端挪到 display 点 da（尾）/ db（头）：改的是**注释本身**
    的 `xy` / `xyann`——箭头 patch 每次 draw 都按这两个锚点重定位，直接改 patch
    下一帧就弹回。先写 xy：'offset …' 的 textcoords 以 xy 为原点。"""
    head = ann._get_xy_transform(None, ann.xycoords).inverted().transform(db)  # noqa: SLF001
    ann.xy = (float(head[0]), float(head[1]))
    tail = ann._get_xy_transform(None, ann.anncoords).inverted().transform(da)  # noqa: SLF001
    ann.xyann = (float(tail[0]), float(tail[1]))
    # 'data' 锚点落到子图范围外时 matplotlib 默认整条注释不画（`_check_xy`）。端点
    # 是 figure 锚定的：拖到哪就画在哪，不因为离开了数据范围凭空消失
    ann.set_annotation_clip(False)


def _annotation_text_after_apply(a, state) -> str | None:
    """这一轮 apply 结束时注释会是什么文字：`state.pending` 里有这条注释的 `text`
    就是它，否则是此刻的文字（不在新列表里的 text 已在还原段放回脚本原样）。
    与列表序无关——同一批 patch 里 text 排在端点前后，判出来都一样。"""
    ann = a._mm_annotation  # noqa: SLF001
    gid = a.get_gid() or ""
    key = (gid.removesuffix(".arrow"), "text")
    pending = getattr(state, "pending", None) or {}
    if key in pending:
        v = pending[key]
        return "" if v is None else str(v)
    return ann.get_text()


def _annotation_endpoints_live(a, state) -> bool:
    """这一轮 apply 之后，注释箭头上的端点 override 该不该生效（= 注释是纯箭头）。"""
    text = _annotation_text_after_apply(a, state) if state is not None else None
    return annotation_arrow_owner(a, text) is not None


def _set_arrow_endpoints(a, value, state=None) -> None:
    """拖动图内箭头。值为 figure 分数（top-origin）的 [ax, ay, bx, by]（A = 尾、
    B = 头），换算回箭头自己的坐标后落位——数据坐标里落点跟着数据范围走，figure
    分数才是「屏幕上挪到哪就是哪」。独立箭头（add_patch）`set_positions`；纯箭头
    注释改注释的两个锚点（`_set_annotation_arrow`）。

    **可拖始终绑在「此刻是纯箭头注释」上**（#552 评审）：有字的注释先被清空、拖了箭头、
    再把字恢复——端点那条 override 还留在列表里，但注释已经不是纯箭头了，此时它**不生效**，
    锚点放回脚本原样（不给 warning：warning 会阻断写回，而这条 override 只是失效、不是
    错误；manifest 同一时刻也不再出端点）。判据用这一轮将要落成的文字
    （`_annotation_text_after_apply`），所以热态与全量重放判出同一个结果；这条 prop
    在注释箭头上**裁决一变就重放**（`_must_replay`：上次落下的裁决记在 `_mm_endpoints_live`），
    文字变了而端点值没变时也会被重新裁决。不是每轮都重放：constrained / tight 布局下锚点
    落位后布局会重排，热态每轮重算会一路追着布局走，与只算一次的全量重放分岔（写回像素门
    实测 409）。"""
    ann = getattr(a, "_mm_annotation", None)
    if ann is not None:
        live = _annotation_endpoints_live(a, state)
        if not live:
            orig = None if state is None else state.originals.get((a.get_gid(), "endpoints_frac"))
            if isinstance(orig, _AnnAnchors):
                _put_ann_anchors(ann, orig)
                # The inactive arrow must not erase a still-requested text drag.
                text_key = (ann.get_gid(), "pos_frac")
                if text_key in state.pending:
                    _set_text_pos_frac(ann, state.pending[text_key], state)
            # 「失效」这个裁决要**留着**（#552 第五轮评审）：清掉它，下一轮无变化的渲染里
            # `_must_replay` 会把 None ≠ False 当成裁决变了、再撤一次——而那时 xyann 已是
            # 恢复文字后用户拖过的位置，字被拽回去、没变的 pos_frac 又被跳过
            a._mm_endpoints_live = False  # noqa: SLF001
            return
        a._mm_endpoints_live = True  # noqa: SLF001
    fig = a.get_figure() if ann is None else ann.get_figure()
    value = _drag_value(value, 4)  # 校验在记原样 / 落位之前（NaN 会一声不响落进 artist）
    da = pathgeom.frac_to_display(fig, value[0], value[1])
    db = pathgeom.frac_to_display(fig, value[2], value[3])
    if ann is not None:
        _set_annotation_arrow(ann, da, db)
        return
    # 独立箭头：与形状同一个理由挂进布局引擎的 pin 表（ADR 0100），排版前放回脚本原样、
    # 排完按排好的子图再落一次
    a.__dict__.setdefault("_mm_arrow_native", _get_arrow_endpoints(a))
    _place_arrow(a, value)
    _text_pins(fig)[a] = (tuple(value), a._mm_arrow_native)  # noqa: SLF001
    _ensure_text_pin_hook(fig)


def _place_arrow(a, value) -> None:
    fig = a.get_figure()
    da = pathgeom.frac_to_display(fig, float(value[0]), float(value[1]))
    db = pathgeom.frac_to_display(fig, float(value[2]), float(value[3]))
    inv = a.get_transform().inverted()
    a.set_positions(tuple(inv.transform(da)), tuple(inv.transform(db)))


_set_arrow_endpoints._needs_state = True  # noqa: SLF001


def _get_arrow_endpoints(a):
    ann = getattr(a, "_mm_annotation", None)
    if ann is not None:
        return _AnnAnchors((ann.xy, ann.xyann, ann.get_annotation_clip()))
    pts = getattr(a, "_posA_posB", None)
    return None if pts is None else (tuple(pts[0]), tuple(pts[1]))


def _put_ann_anchors(ann, orig: _AnnAnchors) -> None:
    ann.xy, ann.xyann = orig[0], orig[1]
    ann.set_annotation_clip(orig[2])


def _restore_arrow_endpoints(a, orig) -> None:
    """端点 override 被撤掉（不在新列表里）：锚点回原样，裁决记号一并清掉。"""
    a.__dict__.pop("_mm_endpoints_live", None)
    if isinstance(orig, _AnnAnchors):
        _put_ann_anchors(a._mm_annotation, orig)  # noqa: SLF001
        return
    fig = a.get_figure()
    if fig is not None:
        _text_pins(fig).pop(a, None)
    a.__dict__.pop("_mm_arrow_native", None)
    if orig is not None:
        a.set_positions(orig[0], orig[1])


def _annotation_anchor_owner(artist, prop):
    if prop == "pos_frac" and isinstance(artist, Annotation):
        return artist
    if prop == "endpoints_frac":
        return getattr(artist, "_mm_annotation", None)
    return None


def _anchor_original(state, artist, prop, value):
    """Text position and arrow endpoints share Annotation.xyann, hence its original."""
    ann = _annotation_anchor_owner(artist, prop)
    if ann is None:
        return value
    if prop == "pos_frac" and ann.arrow_patch is not None:
        peer = state.originals.get((ann.arrow_patch.get_gid(), "endpoints_frac"))
        return peer[1] if isinstance(peer, _AnnAnchors) else value
    peer_key = (ann.get_gid(), "pos_frac")
    if isinstance(value, _AnnAnchors) and peer_key in state.originals:
        return _AnnAnchors((value[0], state.originals[peer_key], value[2]))
    return value


def _patch_base_transform(p):
    """独立形状**没被我们挪过**时的 artist 级 transform（通常是 `transData`）。

    第一次挪动时记在 artist 上：拖第二次、几何变动后的重放、还原，都要从这个
    基准重新算，而不是在上一次的偏移上再叠一层——叠层的后果是热态与全量重放
    各叠各的，落成两个位置。
    """
    base = getattr(p, "_mm_pos_base", None)
    if base is None:
        base = Artist.get_transform(p)
        p._mm_pos_base = base  # noqa: SLF001
    return base


def _get_patch_size(p):
    """可回灌的脚本原样；尺寸与平移共用的 transform 不属于尺寸这一项。"""
    native = getattr(p, "_mm_size_native", None)
    if native is not None:
        return native
    return tuple(float(v) for v in (p.get_x(), p.get_y(), p.get_width(), p.get_height()))


def _patch_resize_model(p):
    """原生矩形能否按外框改宽高。manifest 与 setter 只认这一份能力判据。

    先收窄到有稳定原生 bounds 的矩形、标准 round / square 框；柱子仍是数据。
    旋转、剪切、非仿射或固定像素坐标不宣称支持。最后一段变换必须归图幅 / 子图 /
    英寸管，导出换 dpi 才能保持尺寸。用户子类继承原生实现可用，改了 draw / 几何的不可用。
    """
    if not isinstance(p, (Rectangle, FancyBboxPatch)) or getattr(p, "_mm_bar", False):
        return None
    methods = ("draw", "get_path", "get_patch_transform", "set_bounds", "get_window_extent")
    # Our own temporary draw hook is the sole permitted instance override.
    # All user-provided geometry/draw overrides remain unsupported.
    own_hook = vars(p).get("_mm_size_draw_hook")
    own_draw = own_hook is not None and vars(p).get("draw") is own_hook
    if any(
        (name in vars(p) and (name != "draw" or not own_draw))
        or _defining_module(type(p), name) != "matplotlib.patches"
        for name in methods
    ):
        return None
    try:
        native = _get_patch_size(p)
        if not all(math.isfinite(v) for v in native) or not native[2] or not native[3]:
            return None
        pad_x = pad_y = radius_x = radius_y = 0.0
        if isinstance(p, FancyBboxPatch):
            style = p.get_boxstyle()
            if type(style) not in (BoxStyle.Round, BoxStyle.Square):
                return None
            scale, aspect = float(p.get_mutation_scale()), float(p.get_mutation_aspect())
            pad = float(style.pad)
            rounding = float(getattr(style, "rounding_size", None) or pad)
            if (
                not all(math.isfinite(v) for v in (scale, aspect, pad, rounding))
                or scale <= 0
                or aspect <= 0
                or min(pad, rounding, native[2], native[3]) < 0
            ):
                return None
            pad_x, pad_y = pad * scale, pad * scale * aspect
            if type(style) is BoxStyle.Round:
                radius_x, radius_y = rounding * scale, rounding * scale * aspect
        elif p.get_angle() != 0:
            return None
        base = getattr(p, "_mm_pos_base", None)
        base = Artist.get_transform(p) if base is None else base
        if not base.is_affine:
            return None
        matrix = base.get_matrix()
        sx, sy = float(matrix[0, 0]), float(matrix[1, 1])
        if (
            not np.isfinite(matrix).all()
            or matrix[0, 1] != 0
            or matrix[1, 0] != 0
            or sx == 0
            or sy == 0
        ):
            return None
        fig = pathgeom.root_figure(p.get_figure())
        bases = [fig.transFigure, fig.dpi_scale_trans]
        ax = getattr(p, "axes", None)
        if ax is not None:
            bases.extend((ax.transData, ax.transAxes))
        if not any(base.contains_branch(b) for b in bases):
            return None
        # 正内框 + 圆角不得相交。保留脚本的 pad / radius，不为缩小而改写样式。
        minimum = (max(2 * pad_x, 2 * radius_x) + 1e-9, max(2 * pad_y, 2 * radius_y) + 1e-9)
        return native, (abs(sx), abs(sy)), (pad_x, pad_y), minimum
    except (AttributeError, TypeError, ValueError, OverflowError):
        return None


def patch_resize_geometry(p):
    """只读未裁剪外框与最小尺寸（根图幅分数）；不改变用于命中 / 描边的 bbox。"""
    model = _patch_resize_model(p)
    if model is None:
        return None
    _, scales, _, minimum = model
    fig = pathgeom.root_figure(p.get_figure())
    width, height = (v * float(fig.dpi) for v in pathgeom.frame_size_inches(fig))
    bb = p.get_window_extent()
    # 此函数也被未进入 in_frame 的 original-value 读取使用；统一经已有换算找原点。
    ox, oy = pathgeom.frac_to_display(fig, 0, 1)
    bounds = [(bb.x0 - ox) / width, 1 - (bb.y1 - oy) / height, bb.width / width, bb.height / height]
    limits = [minimum[0] * scales[0] / width, minimum[1] * scales[1] / height]
    if not all(math.isfinite(v) for v in (*bounds, *limits)) or min(bounds[2:]) <= 0:
        return None
    return bounds, limits


def _resized_patch_bounds(p, value):
    model = _patch_resize_model(p)
    if model is None:
        raise ValueError("当前形状的变换或框样式不支持调整宽高")
    native, scales, padding, minimum = model
    fig = pathgeom.root_figure(p.get_figure())
    frame = pathgeom.frame_size_inches(fig)
    outer = [value[i] * frame[i] * float(fig.dpi) / scales[i] for i in range(2)]
    if not all(math.isfinite(v) for v in outer) or any(outer[i] < minimum[i] for i in range(2)):
        raise ValueError("图框宽高必须大于零，且不能小于原有内边距和圆角")
    sizes = [math.copysign(outer[i] - 2 * padding[i], native[i + 2]) for i in range(2)]
    return (*native[:2], *sizes)


def _install_patch_resize_draw_hook(p) -> None:
    """Re-place only an edited patch *after* Axes.draw applies its aspect/locator.

    On a figure without a layout engine there is no layout pin hook.  Axis limits,
    locators and export DPI can change transData inside Axes.draw after apply() has
    calculated native bounds.  Hook this one artist, not Figure/Axes globally;
    the original class draw still runs exactly once and there is no nested draw.
    """
    if p.__dict__.get("_mm_size_draw_hook") is not None:
        return
    native_draw = p.draw

    def resized_draw(renderer):
        if getattr(p, "_mm_size_frac", None) is not None:
            _place_patch(p, _patch_position(p))
        return native_draw(renderer)

    p._mm_size_draw_hook = resized_draw  # noqa: SLF001
    p.draw = resized_draw


def _remove_patch_resize_draw_hook(p) -> None:
    hook = p.__dict__.pop("_mm_size_draw_hook", None)
    # Do not delete an unrelated draw callback that might have replaced ours.
    if hook is not None and p.__dict__.get("draw") is hook:
        p.__dict__.pop("draw")


def _patch_position(p):
    """pin 表的位置槽是平移的唯一请求值；只有尺寸时为 None。"""
    return _text_pins(p.get_figure()).get(p, (None, None))[0]


def _set_patch_size_frac(p, value) -> None:
    value = _drag_value(value, 2)
    # 校验完才碰原生 bounds / transform / pin。坏尺寸不能撤掉用户已有的尺寸或位置。
    _resized_patch_bounds(p, value)
    native = _get_patch_size(p)
    pos = _patch_position(p)
    p._mm_size_native = native  # noqa: SLF001
    p._mm_size_frac = tuple(value)  # noqa: SLF001
    _place_patch(p, pos)
    _text_pins(p.get_figure())[p] = (pos, None)
    _ensure_text_pin_hook(p.get_figure())
    _install_patch_resize_draw_hook(p)


def _restore_patch_size(p, orig) -> None:
    _remove_patch_resize_draw_hook(p)
    pos = _patch_position(p)
    p.set_bounds(*orig)
    p.__dict__.pop("_mm_size_frac", None)
    p.__dict__.pop("_mm_size_native", None)
    p.__dict__.pop("_mm_size_error", None)
    if pos is not None:
        _place_patch(p, pos)
    else:
        _text_pins(p.get_figure()).pop(p, None)
        p.set_transform(_patch_base_transform(p))
        p.__dict__.pop("_mm_pos_base", None)


def _set_patch_pos_frac(p, value) -> None:
    """拖动独立形状（Rectangle / FancyBboxPatch / Circle / Polygon / Wedge …）。

    值是 figure 分数（top-origin）的 [x, y]：形状**包围盒左下角**该落到哪
    （manifest 的 `anchor` 与此同源——`Patch.get_window_extent()` 不需要
    renderer，两边算的是同一个框）。Patch 族没有统一的「位置」setter
    （Rectangle 是 `set_xy`、Circle 是 `set_center`、Polygon 是顶点数组、
    FancyBboxPatch 是 `set_x/set_y`），所以不逐类写：把平移**叠在 artist 级
    transform 上**，一份实现盖住整族与用户自己的子类。

    平移量以**英寸**记在 `dpi_scale_trans` 上，不是像素：导出时 dpi 会变
    （`savefig(dpi=600)`），钉像素的话预览里挪了 3 mm、导出里只挪 1 mm。
    """
    # 先校验：`_place_patch` 第一步就把形状放回基准 transform，坏值抛在那之后的话，拖过的
    # 形状当场弹回原处，而 applied 里还是拖过的那一版
    value = _drag_value(value, 2)
    _place_patch(p, value)
    # 布局引擎下挂进 pin 表（ADR 0100）：基准 transform 多半是 transData，而子图框随排版
    # 按 dpi 微调（字形度量取整），只在 apply 那一刻换算一次的话，预览（72 dpi）与
    # manifest（图的 dpi）两次排版之间形状差 0.1 mm；每次排完按排好的子图再落一次
    _text_pins(p.get_figure())[p] = (tuple(value), None)
    _ensure_text_pin_hook(p.get_figure())


def _place_patch(p, value) -> None:
    fig = pathgeom.root_figure(p.get_figure())  # SubFigure 里也按根 Figure 的分数算
    base = _patch_base_transform(p)
    p.set_transform(base)  # 先回到基准再量：这一段要幂等（重放 / 二次拖动）
    native = getattr(p, "_mm_size_native", None)
    if native is not None:
        p.set_bounds(*native)
    bb = p.get_window_extent()
    tx, ty = bb.x0, bb.y0  # 只有尺寸时，固定脚本原始外框的左下角
    size = getattr(p, "_mm_size_frac", None)
    if size is not None:
        try:
            p.set_bounds(*_resized_patch_bounds(p, size))
            bb = p.get_window_extent()
            p.__dict__.pop("_mm_size_error", None)
        except ValueError as exc:
            # 原来可改宽高，后来切成 log / 改了子图尺寸使圆角装不下：只让尺寸失效，
            # 原生 bounds 已放回；平移照常应用。否则热态留着上次的原生宽高，冷重放
            # 却从脚本原样起步，两者静默不同。apply 收尾如实报告，不把失败藏成成功。
            p._mm_size_error = str(exc)  # noqa: SLF001
    # 值已由调用方校验过（`_set_patch_pos_frac` 第一步、pin 表只收校验过的值）
    if value is not None:
        tx, ty = pathgeom.frac_to_display(fig, float(value[0]), float(value[1]))
    dpi = float(fig.dpi)
    shift = ScaledTranslation((tx - bb.x0) / dpi, (ty - bb.y0) / dpi, fig.dpi_scale_trans)
    p.set_transform(base + shift)


def _get_patch_pos(p):
    """原样 = 基准 transform（还原就是把它放回去）。"""
    return _patch_base_transform(p)


def _restore_patch_pos(p, orig) -> None:
    fig = p.get_figure()
    if getattr(p, "_mm_size_frac", None) is not None:
        # 只撤平移时，尺寸仍生效，回脚本原点；两条 property 不互相撤销。
        _place_patch(p, None)
        _text_pins(fig)[p] = (None, None)
        return
    if fig is not None:
        _text_pins(fig).pop(p, None)
    p.set_transform(orig)
    # 基准记号一并清掉：下一次拖动从实况重新采（脚本原样不会变，清不清结果
    # 相同；清掉是为了不让一个「我们挪过」的记号留在还原后的 artist 上）
    p.__dict__.pop("_mm_pos_base", None)


def _set_line_pos_frac(ln, value) -> None:
    """拖动挂在整张图（或 SubFigure）上的线：分隔线、跨子图的连线（`fig.add_artist(Line2D(...,
    transform=fig.transFigure))`），以及子图里位置不是数据的线（`transform=ax.transAxes` 的引线，
    `manifest._layout_anchored_line`）。数据坐标的曲线不宣称可拖。

    与形状同一套：值是包围盒左下角的 figure 分数（top-origin），平移以英寸叠在 artist 级
    transform 上（导出换 dpi 不变），基准 transform 记在 `_mm_pos_base`，每次先回基准再量，
    重放 / 二次拖动幂等；原样 = 基准 transform。"""
    value = _drag_value(value, 2)
    if getattr(ln, "_mm_points_active", False):
        # 这条线已经逐点编辑过：`points_frac` 写的是每个顶点的最终位置，位置归它一条说了算——整条平移
        # 在它面前不起作用、也不碰 pin 表（共用那一格，换掉就丢了拐点，Codex #2060）。两条的先后无关：
        # pos 先应用的话随后的 points 会把平移放回基准，结果相同
        return
    _place_line(ln, value)
    _text_pins(ln.get_figure())[ln] = (tuple(value), None)
    _ensure_text_pin_hook(ln.get_figure())


def _place_line(ln, value) -> None:
    fig = pathgeom.root_figure(ln.get_figure())  # SubFigure 里也按根 Figure 的分数算
    base = _patch_base_transform(ln)
    ln.set_transform(base)  # 先回到基准再量：幂等
    bb = ln.get_window_extent()
    tx, ty = pathgeom.frac_to_display(fig, float(value[0]), float(value[1]))
    dpi = float(fig.dpi)
    ln.set_transform(
        base + ScaledTranslation((tx - bb.x0) / dpi, (ty - bb.y0) / dpi, fig.dpi_scale_trans)
    )


def _restore_line_pos(ln, orig) -> None:
    if getattr(ln, "_mm_points_active", False):
        return  # 逐点编辑在生效：整条平移本来就没起作用，撤掉它不动线、不动 pin
    fig = ln.get_figure()
    if fig is not None:
        _text_pins(fig).pop(ln, None)
    ln.set_transform(orig)
    ln.__dict__.pop("_mm_pos_base", None)


#: 逐点编辑的上限：引线、分隔线是几个到几十个顶点；更长的是曲线，按段拖没有意义
LINE_POINTS_MAX = 64
#: 同一条线上互相盖着的两种位置 override：撤掉一条，另一条要重放（`apply` 的 `_mark_restored`）
_LINE_POSITION_PEER = {"pos_frac": "points_frac", "points_frac": "pos_frac"}
#: pin 表里逐点编辑那一项的标记（与整条平移的 `pos_frac` 共用同一张表、同一个 key = 这条线）
_POINTS_PIN = "points"


def _line_native_points(ln):
    """脚本原样的顶点（线自己的坐标系里）：第一次逐点编辑时记在 artist 上。"""
    native = getattr(ln, "_mm_points_native", None)
    if native is None:
        native = np.array(ln.get_xydata(), dtype=float, copy=True)
        ln._mm_points_native = native  # noqa: SLF001
    return native


def _points_value(ln, value) -> list[tuple[float, float]]:
    """2 到 `LINE_POINTS_MAX` 个顶点（加 / 删拐点会改个数，2026-11-19），每个两个有限数。"""
    _line_native_points(ln)  # 第一次逐点编辑前记下脚本原样（撤销、排版前放回都靠它）
    n = len(value) // 2 if isinstance(value, (list, tuple)) else 0
    if not 2 <= n <= LINE_POINTS_MAX or len(value) != 2 * n:
        raise ValueError(f"顶点要 2 到 {LINE_POINTS_MAX} 个（每个两个数）: {value!r}")
    flat = _drag_value(value, 2 * n)
    return [(flat[2 * i], flat[2 * i + 1]) for i in range(n)]


def _place_points(ln, pts) -> None:
    """顶点落到写下的 figure 分数（top-origin）上。

    先放回基准 transform（整条平移叠的英寸平移一并去掉：逐点编辑写的就是每个点的最终位置），
    再按基准 transform 的逆把显示坐标换回线自己的坐标系（transAxes / transFigure……）写进数据。
    幂等：重放 / 二次拖动都从基准算。"""
    fig = pathgeom.root_figure(ln.get_figure())
    base = _patch_base_transform(ln)
    ln.set_transform(base)
    disp = np.array([pathgeom.frac_to_display(fig, x, y) for x, y in pts], dtype=float)
    local = base.inverted().transform(disp)
    ln.set_data(local[:, 0], local[:, 1])


def _set_line_points_frac(ln, value) -> None:
    """逐点 / 逐段编辑位置不是数据的线（引线、分隔线；ADR 0100 修订 2026-11-19）。

    值是**全部**顶点的 figure 分数（top-origin），摊平成 [x0, y0, x1, y1, …]，2 到 `LINE_POINTS_MAX` 个
    （拖一段 = 那一段的两个端点一起走，相邻段跟着伸缩；拖一个点 = 只动那一个；双击一段加拐点、双击拐点
    删掉它会改个数）。线的 marker 跟着顶点走；逐点的样式（markevery 之类）按新个数由 matplotlib 照常处理。整条平移也写它
    （所有点同一位移），所以一条线只会有这一条位置 override——与 `pos_frac` 混写时后写的 setter
    把前一条的效果放回基准，热态与重放落在同一处。**两条同时在时位置只归 `points_frac`**：它写的是绝对位置，
    `pos_frac` 在它面前不起作用（`_mm_points_active`）；撤掉 `points_frac` 时 `pos_frac` 被标脏重放、重新生效。布局引擎下挂进 pin 表，排完按排好的子图再落一次。"""
    pts = _points_value(ln, value)
    _place_points(ln, pts)
    ln._mm_points_active = True  # noqa: SLF001 — 位置归它（见 `_set_line_pos_frac`）
    _text_pins(ln.get_figure())[ln] = ((_POINTS_PIN, tuple(pts)), None)
    _ensure_text_pin_hook(ln.get_figure())


def _get_line_points(ln):
    """原样 = (基准 transform, 脚本原样的顶点)。"""
    return (_patch_base_transform(ln), _line_native_points(ln).copy())


def _restore_line_points(ln, orig) -> None:
    fig = ln.get_figure()
    if fig is not None:
        _text_pins(fig).pop(ln, None)
    tr, pts = orig
    ln.set_transform(tr)
    ln.set_data(pts[:, 0], pts[:, 1])
    ln.__dict__.pop("_mm_pos_base", None)
    ln.__dict__.pop("_mm_points_native", None)
    ln.__dict__.pop("_mm_points_active", None)


def _translated_bases(a):
    """集合 / 位图**没被我们挪过**时的 (artist transform, offset transform)；offset 只有集合有。

    与 `_patch_base_transform` 同一个用意（每次从基准重算，热态与全量重放不各叠各的），但要记
    两条：散点的落位在 offset transform 上（路径 transform 是 marker 的像素尺），线组 / 图形集合
    的落位在路径 transform 上。另起属性名，不与形状 / 线的 `_mm_pos_base`（单个 transform）混用。"""
    bases = getattr(a, "_mm_pos_bases", None)
    if bases is None:
        off = a.get_offset_transform() if isinstance(a, Collection) else None
        bases = (Artist.get_transform(a), off)
        a._mm_pos_bases = bases  # noqa: SLF001
    return bases


def _place_translated(a, value) -> None:
    fig = pathgeom.root_figure(a.get_figure())
    tr, off = _translated_bases(a)
    a.set_transform(tr)  # 先回到基准再量：幂等
    if off is not None:
        a.set_offset_transform(off)
    bb = pathgeom.layout_extent(a)
    if bb is None:
        raise ValueError("这个元素量不出位置，没法挪")
    tx, ty = pathgeom.frac_to_display(fig, float(value[0]), float(value[1]))
    dpi = float(fig.dpi)
    shift = ScaledTranslation((tx - bb.x0) / dpi, (ty - bb.y0) / dpi, fig.dpi_scale_trans)
    if off is not None and pathgeom.collection_uses_offsets(a):
        a.set_offset_transform(off + shift)
    else:
        a.set_transform(tr + shift)


def _set_translated_pos_frac(a, value) -> None:
    """拖动子图里 / 图上位置不是数据的集合与位图（ADR 0100 修订 2026-11-18）：`transform=ax.transAxes`
    手画的图例点、线组、图形集合、贴在子图框里的图片。

    与形状 / 线同一套：值是包围盒左下角的 figure 分数（top-origin），平移以英寸叠在落位用的那条
    transform 上（导出换 dpi 不变），布局引擎下挂 pin 表、排完再落一次。量框只有
    `pathgeom.layout_extent` 一处，manifest 的 anchor 用的是同一个函数。"""
    value = _drag_value(value, 2)
    _place_translated(a, value)
    _text_pins(a.get_figure())[a] = (tuple(value), None)
    _ensure_text_pin_hook(a.get_figure())


def _get_translated_pos(a):
    """原样 = 两条基准 transform。"""
    return _translated_bases(a)


def _restore_translated_pos(a, orig) -> None:
    fig = a.get_figure()
    if fig is not None:
        _text_pins(fig).pop(a, None)
    tr, off = orig
    a.set_transform(tr)
    if off is not None:
        a.set_offset_transform(off)
    a.__dict__.pop("_mm_pos_bases", None)


# ---------------------------------------------------------------------------
# 锚定框与图片 / 文字插框的拖动（ADR 0100）
#
# `AnchoredText`（「(a)」这类角标最常见的画法）、比例尺 `AnchoredSizeBar`、
# `AnchoredOffsetbox`（图例式的文字 / 图块框）与 `AnnotationBbox`（图里贴的图片 / 文字框）
# 都经 `ax.add_artist` 进 `ax.artists`。它们从前按「认不出来的 Artist」登记，只开
# visible / zorder：选得中、拖不动，而且拖的时候什么提示都没有。
#
# 落位写法与文字同一套：`pos_frac` = **框的左下角**该落到的 figure 分数（top-origin），
# manifest 的 `anchor` 与 setter 量的是同一个框（`offsetbox_frame`）。
#
# 拖过之后框改成**以左下角挂在那个点上**：
# * AnchoredOffsetbox：`loc` 换成 lower left、`borderpad` 归零、锚框换成 figure 分数里的
#   那一个点；
# * AnnotationBbox：`box_alignment` 换成 (0, 0)、`xybox` 按它自己的 `boxcoords` 逆算那个点
#   ——与注释文字 `xyann` 同一个算法、同一张可逆表（`_ann_coords_invertible`）；
#   'offset pixels' 这类随 dpi 漂的不宣称可拖。箭头尖仍指 `xy`。
# 不保留原来的挂点（右上角 / 中心）再平移锚框，是因为框的像素宽高随 dpi 不成比例地变
# （字形度量取整）：预览按 72 dpi、manifest 按图的 dpi 画，挂在右上角的框左下角两边差
# 0.1–0.3 mm（本 ADR 排查实测）。挂在左下角，写下的点就是量到的点。
#
# 两者都先放回脚本原样再落（幂等：重放 / 二次拖动 / 布局引擎每次 draw 都从同一个基准算），
# 布局引擎下挂进文字那张 pin 表（`_text_pins`）：排版的输入与「没拖过」逐位相同。
# ---------------------------------------------------------------------------


def offsetbox_draggable(a) -> bool:
    """这个锚定框 / 插框能不能**可靠地**拖到写下的 figure 分数上。

    manifest 的 `draggable` 与 setter 共用这一份判据（与 `annotation_text_draggable` 同理）。

    落位要动几个**私有**属性（见 `_OFFSETBOX_PRIVATE`）。3.8.4 / 3.10.8 / 3.11.1 / 3.11.2 上逐个
    实测都在；将来哪一版改了名，这里回 False——manifest 不宣称可拖、前端拖起来说「暂不支持」，
    而不是在 setter 里抛出 AttributeError（那会变成阻断写回的 warning，甚至让 manifest 建不出来）。"""
    if not _offsetbox_api_ok(a):
        return False
    if isinstance(a, AnchoredOffsetbox):
        return True
    if not _ann_coords_invertible(a.boxcoords, text_end=True):
        return False
    coords = a.boxcoords if isinstance(a.boxcoords, tuple) else (a.boxcoords,)
    if any(isinstance(c, str) and c.startswith("offset") for c in coords):
        return _ann_coords_invertible(a.xycoords, text_end=False)
    return True


#: 锚定框 / 插框落位要读写的私有 API（公开的 setter 覆盖不了「原样放回」那一步）
_OFFSETBOX_PRIVATE = {
    AnchoredOffsetbox: ("loc", "borderpad", "_bbox_to_anchor", "_bbox_to_anchor_transform"),
    AnnotationBbox: ("_box_alignment", "_get_xy_transform", "boxcoords", "xybox", "offsetbox"),
}


def _offsetbox_api_ok(a) -> bool:
    """这一版 matplotlib 上，拖动要用的属性是不是都在（缺一个就不宣称可拖）。"""
    for cls, names in _OFFSETBOX_PRIVATE.items():
        if isinstance(a, cls):
            return hasattr(Figure, "_get_renderer") and all(hasattr(a, n) for n in names)
    return False


def offsetbox_frame(a, renderer):
    """拖动量的那个框（display 像素）：锚定框是它自己的外框；AnnotationBbox 量里面那个框
    （图片 / 文字本身），不含外框的留白与指向 `xy` 的箭头——箭头尖不跟着走，含进来的话
    左下角会随箭头方向乱跳；外框开不开都是同一把尺。"""
    if isinstance(a, AnnotationBbox):
        a.update_positions(renderer)
        return a.offsetbox.get_window_extent(renderer)
    return a.get_window_extent(renderer)


def _offsetbox_native_state(a):
    if isinstance(a, AnchoredOffsetbox):
        return (a.loc, a.borderpad, a._bbox_to_anchor, a._bbox_to_anchor_transform)  # noqa: SLF001
    return (tuple(a.xybox), tuple(a._box_alignment))  # noqa: SLF001


def _put_offsetbox_native(a, native) -> None:
    if isinstance(a, AnchoredOffsetbox):
        # 锚框直接放回属性：原锚框多半是个 TransformedBbox，交给 `set_bbox_to_anchor` 会被
        # 再包一层变换（与 `legendmodel.legend_pos_cfg` 的 orig 同一个坑）
        a.loc, a.borderpad, a._bbox_to_anchor, a._bbox_to_anchor_transform = native  # noqa: SLF001
    else:
        a.xybox, a._box_alignment = native  # noqa: SLF001
    a.stale = True


def _place_offsetbox(a, value) -> None:
    """把框的左下角挂到 figure 分数 `value`（top-origin）上（见本节开头）。"""
    if not offsetbox_draggable(a):
        raise ValueError(f"{type(a).__name__} 的坐标系不支持拖动定位")
    fig = pathgeom.root_figure(a.get_figure())
    # 可能失败的都在前面（坏值：长度不对、不是数、不是有限数、逆算不出来），**先算完再动
    # artist**：抛在半路的话 apply 把它收成 warning、不记进 applied，之后的空列表也还不回来，
    # 热态留着半截改动而干净重放没有（与 `_set_axes_position` 的顺序不变式同一条）
    x, y = _drag_value(value, 2)
    disp = pathgeom.frac_to_display(fig, x, y)
    if isinstance(a, AnchoredOffsetbox):
        fx, fy = (float(v) for v in fig.transFigure.inverted().transform(disp))
    else:
        tr = a._get_xy_transform(fig._get_renderer(), a.boxcoords)  # noqa: SLF001
        fx, fy = (float(v) for v in tr.inverted().transform(disp))
    a.__dict__.setdefault("_mm_offsetbox_native", _offsetbox_native_state(a))
    if isinstance(a, AnchoredOffsetbox):
        a.loc = 3  # lower left
        a.borderpad = 0.0
        a.set_bbox_to_anchor((fx, fy), transform=fig.transFigure)
    else:
        a._box_alignment = (0.0, 0.0)  # noqa: SLF001
        a.xybox = (fx, fy)
    a.stale = True


def _set_artist_pos_frac(a, value) -> None:
    """`artist` 角色的拖动：表格（`ax.table`）按 transform 平移，其余是锚定框 / 插框。

    表格每次 draw 按 `loc` / `bbox` 在子图框坐标里重排格子（`Table._update_positions`），
    格子与字都画在表格自己的 transform 上——平移叠在这条 transform 上，整张表连字一起走，
    与位置不是数据的集合 / 位图同一套（`_set_translated_pos_frac`）。"""
    if isinstance(a, Table):
        return _set_translated_pos_frac(a, value)
    return _set_offsetbox_pos_frac(a, value)


def _get_artist_pos(a):
    return _get_translated_pos(a) if isinstance(a, Table) else _get_offsetbox_pos(a)


def _restore_artist_pos(a, orig) -> None:
    if isinstance(a, Table):
        return _restore_translated_pos(a, orig)
    return _restore_offsetbox_pos(a, orig)


def _set_offsetbox_pos_frac(a, value) -> None:
    """拖动锚定框 / 插框；布局引擎下登记进 pin 表（见 `_ensure_text_pin_hook`）。"""
    x, y = _drag_value(value, 2)
    _place_offsetbox(a, [x, y])
    fig = a.get_figure()
    _text_pins(fig)[a] = ((x, y), a._mm_offsetbox_native)  # noqa: SLF001
    _ensure_text_pin_hook(fig)


def _get_offsetbox_pos(a):
    """原样 = 脚本给的锚框 / `xybox`（还原就是放回去）。"""
    return a.__dict__.get("_mm_offsetbox_native") or _offsetbox_native_state(a)


def _restore_offsetbox_pos(a, orig) -> None:
    fig = a.get_figure()
    if fig is not None:
        _text_pins(fig).pop(a, None)
    _put_offsetbox_native(a, orig)
    a.__dict__.pop("_mm_offsetbox_native", None)


# ---------------------------------------------------------------------------
# 文字背景框（Text.set_bbox 的 FancyBboxPatch）与描边（path_effects.withStroke）
# ---------------------------------------------------------------------------
#: 文字背景框的默认值 —— **全仓库唯一一处**。三处消费它，少一处对齐就出问题：
#:
#:   1. `_BBOX_CREATE`：首次改任何背景属性时现建的那个 patch 长什么样；
#:   2. `_bbox_handler` 的 default：还原时写回去的值；
#:   3. `manifest._text_fields`：**还没有框**时检查器显示什么。
#:
#: 三处曾经各写各的，代价是「开一次框再关掉」之后 manifest 的值漂一格
#: （手写的 `#FFFFFF` vs `to_hex` 的 `#ffffff`）——画面一个像素没变，热态却
#: 已经 ≠ 全量重放。颜色一律经 `mcolors.to_hex`，别手写十六进制字面量。
BBOX_DEFAULTS = {
    "bbox_visible": False,
    "bbox_facecolor": mcolors.to_hex("white"),
    "bbox_edgecolor": mcolors.to_hex("black"),
    "bbox_linewidth": 0.0,
    "bbox_alpha": 1.0,
    "bbox_pad": 0.3,
    "bbox_rounded": False,
    # ADR 0241：`glyph` 按字形上下居中 / `layout` matplotlib 原样。缺省 = 脚本原样；项目级默认是图级的
    # `figure.text_box_centering`（`_default_centering_apply`），单个框的这一条盖它
    "bbox_centering": "layout",
}

#: 现建的框**不可见**：显隐只归 `bbox_visible` 管（见 `_bbox_handler` 抬头的「语义」）。
_BBOX_CREATE = dict(
    visible=BBOX_DEFAULTS["bbox_visible"],
    boxstyle=f"square,pad={BBOX_DEFAULTS['bbox_pad']}",
    facecolor=BBOX_DEFAULTS["bbox_facecolor"],
    edgecolor=BBOX_DEFAULTS["bbox_edgecolor"],
    linewidth=BBOX_DEFAULTS["bbox_linewidth"],
    alpha=BBOX_DEFAULTS["bbox_alpha"],
)


def _bbox_ensure(t: Text):
    """拿到（必要时现建）这个 Text 的背景框 patch。

    现建时在 artist 上留一个记号 `_mm_bbox_created`——**还原要靠它，靠
    `originals` 靠不住**：bbox_* 是六条 prop 写**同一个 patch**，谁先被应用
    谁就把框建出来了，于是后一条 prop 的「脚本原样」是在**框已经存在之后**
    采的（读到 `bool(patch.get_visible())` 而不是「本来没有框」）。这与
    ALIAS_GROUPS 那条「广播端要在动手之前替组员采原样」是同一个坑，只是这里
    的组小到不必上那套机制：记一个「这框是我们建的」就够了。
    """
    patch = t.get_bbox_patch()
    if patch is None:
        t._mm_bbox_created = True  # noqa: SLF001 — 见上
        t.set_bbox(dict(_BBOX_CREATE))
        patch = t.get_bbox_patch()
        if styles := getattr(t, _LINE_BOX_STYLES, None):
            patch.set_boxstyle(styles[1](BBOX_DEFAULTS["bbox_pad"], text=t))
    # 按字形居中的框样式要量**这段文字**（`_boxstyle_set`）：patch 自己不知道它属于哪个 Text
    setattr(patch, _BBOX_TEXT, t)
    return patch


#: Text 上的记号：框按行高画时用的 `(圆角样式, 方角样式)`（`chartlinebox.fit`，只有图表渲染端给）。
_LINE_BOX_STYLES = "_tavotto_box_styles"
#: 框上记它所属的 Text（见 `_bbox_ensure`）。
_BBOX_TEXT = "_mm_bbox_text"


class _NoBbox:
    """哨兵：这个 Text **原本没有背景框**。

    `originals` 只活在 worker 进程里、不落盘也不过 JSON，所以可以用对象身份
    表示「没有」。用一个普通默认值表示不行——那个值与「有一个 patch，而它的
    facecolor 恰好是白色」在数值上完全一样，还原时分不出该不该把框摘掉。
    """

    __slots__ = ()

    def __repr__(self) -> str:  # 诊断里要看得懂
        return "<no bbox>"


_NO_BBOX = _NoBbox()


def _text_has_bbox_left(t: Text, state: "FigState") -> bool:
    """这个 Text 上**还剩**几条 bbox_* override 生效（含正在还原的那一条）。

    `apply` 的还原循环是先调 restore、再把 key 从 `state.applied` 里弹出去，
    所以正在还原的这条此刻仍在表里：只剩它一条（≤1）时才轮到摘框。
    多条一起还原时，前几条数出 >1 不动手，最后一条数出 1 才摘——顺序无关。
    """
    n = 0
    for gid, prop in state.applied:
        if not prop.startswith("bbox_"):
            continue
        try:
            if state.resolve(gid) is t:
                n += 1
        except Exception:  # noqa: BLE001 — 解析不出就不算
            continue
    return n > 1


def _bbox_handler(read, write, default) -> tuple:
    """背景框子属性：setter 按需建 patch，但**建出来的是不可见的**。

    ## 语义（#412）：显隐只由 `bbox_visible` 决定，其它 bbox_* 只改样式

    `bbox_visible = true` 显示；显式 `false` 或**不在列表里** = 脚本原样（脚本自己
    `set_bbox` 过就显示，没有就不显示）。`bbox_facecolor` 那五条落下时框要是还没有
    就现建一个**不可见**的，把样式写进去等开关来开——它们**永远不改显隐**。

    第一版是「首次改任何背景属性即出现背景框」：现建的 patch 可见。于是同一份
    override 列表两条路两张图——热态里用户撤掉 / 关掉 `bbox_visible`，其它样式值
    没变被跳过，框留在隐藏；清空重放时 `bbox_edgecolor` 的 setter 又把框建出来
    并露出来（序列 harness 抓到的 A1 / A2，`FIXED` 里钉着）。而前端早已把
    `bbox_visible` 做成这一组的开关（`web/src/lib/textEffects.ts`：从属字段只在
    开关开着时渲染、关掉时连从属 override 一起清），引擎是唯一还按旧语义办事的
    一侧。

    ## 还原必须能把「本来就没有框」这个状态还回去

    老实现的 getter 在没有 patch 时回 `default`，还原时又把 `default` 写进一个
    **`_bbox_ensure` 现建出来的** patch——而新建的 patch 是可见的。于是：

        文字本来没有背景框 → 用户只改了「背景色」 → 撤销 →
        底色是还原了，**框还在**（`bbox_visible` 从 False 变成 True，
        而且再也回不去）

    这条比看上去严重：它让**热态 ≠ 全量重放**（全新 worker 重放同一组 patch
    时那个 Text 上根本没有 patch），而 manifest 里 `bbox_visible` 真的变了值
    ——写回自检只比几何，看不见。之所以一直没被用例逮到，是因为扫描顺序
    恰好先把 `bbox_visible` 设成 True 建了框，后面每一条都落在「框已存在」
    的分支上——**另一道防线恰好挡住了它**，测试全绿。换个顺序就现形。

    修法：没有 patch 时 getter 回哨兵 `_NO_BBOX`，还原看到哨兵就
    `set_bbox(None)` 把框整个摘掉。**但要先确认这个 Text 上没有别的 bbox_*
    还生效**——那几条 prop 写的是同一个 patch，摘早了会把仍然生效的背景色
    一起摘掉（与 ALIAS_GROUPS 处理的是同一类重叠，只是这里的「组」小到可以
    就地数清楚）。
    """

    def g(t):
        p = t.get_bbox_patch()
        return read(p) if p is not None else _NO_BBOX

    def s(t, v):
        if v is _NO_BBOX:
            return  # 还原路径专用，见下面的 restore
        write(_bbox_ensure(t), v)

    def r(t, orig, state):
        if _text_has_bbox_left(t, state):
            # 同一个 patch 上还有别的 bbox_* 生效，框得留着——但**这一条**必须
            # 写回去。少了这一句，「只撤掉背景色」会把颜色留在 patch 上，而
            # 调用方看到的是「撤了却没变」。原样采晚了（`_NO_BBOX`）就写默认。
            write(_bbox_ensure(t), default if orig is _NO_BBOX else orig)
            return
        if getattr(t, "_mm_bbox_created", False):
            # 这一族的最后一条也撤了，而这个框**是我们建的** → 整个摘掉。
            # 判据用记号而不是 `orig is _NO_BBOX`：后者会因为采样时机而失真
            # （见 `_bbox_ensure`）。
            t.set_bbox(None)
            t._mm_bbox_created = False  # noqa: SLF001
            return
        if orig is not _NO_BBOX:
            write(_bbox_ensure(t), orig)

    r._needs_state = True  # noqa: SLF001
    return (g, s), r


def _boxstyle_info(p) -> tuple[float, bool]:
    bs = p.get_boxstyle()
    return float(getattr(bs, "pad", 0.3)), isinstance(bs, BoxStyle.Round)


#: 框上记一份**脚本原样**的框样式与**我们最后写上去的**那个：`(原样, 已写)`。`_boxstyle_set` 一律从原样派生。
#: 框上此刻的样式两者都不是 = 脚本自己又 `set_boxstyle` 过（native 会话里脚本继续跑、rebase 重新插桩后重放）：
#: 那才是新的脚本原样，旧记录作废——不然重放会把脚本新设的样式换回旧的（Codex #2935 P1）。
_SCRIPT_BOXSTYLE = "_mm_script_boxstyle"


def _script_boxstyle(p):
    """这个框脚本原样的框样式（记录失效或没记过就取此刻的，并记下）。图内副本建框时也取它（`_ensure_copy`）。"""
    cur = p.get_boxstyle()
    orig, written = getattr(p, _SCRIPT_BOXSTYLE, None) or (None, None)
    if orig is None or (cur is not orig and cur is not written):
        orig = cur
        setattr(p, _SCRIPT_BOXSTYLE, (orig, None))
    return orig


def _script_boxstyle_peek(p):
    """只读版 `_script_boxstyle`：不在框上记任何东西（manifest 用，读不能改图）。"""
    cur = p.get_boxstyle()
    orig, written = getattr(p, _SCRIPT_BOXSTYLE, None) or (None, None)
    return cur if orig is None or (cur is not orig and cur is not written) else orig


def centering_row(t) -> str | None:
    """属性栏「文字上下居中」这一行此刻的值；这个框不给开关就回 None。

    只给脚本原样**确切是** round / square 的框（与项目默认同一条判据 `_DEFAULT_CENTERED_STYLES`）：自定义样式
    （`BoxStyle` 子类、larrow 等）换成居中样式会改掉形状，按 ADR 0241「自定义的框不动」不给开关。还没有框时
    给的是这张图的项目默认——现建的框是方框，落下之后项目默认就会带上它，显示的必须是那时的样子。"""
    p = t.get_bbox_patch()
    if p is None:
        fig = pathgeom.root_figure(t.figure)
        return getattr(fig, _FIG_CENTERING, "layout") if fig is not None else "layout"
    if type(_script_boxstyle_peek(p)) not in _DEFAULT_CENTERED_STYLES and not getattr(
        t, _LINE_BOX_STYLES, None
    ):
        return None
    return _boxstyle_centering(p)


def _boxstyle_centering(p) -> str:
    """`glyph`（引擎的按字形居中样式）/ `layout`（matplotlib 原样的排版框）。"""
    return "glyph" if isinstance(p.get_boxstyle(), glyphbox.GLYPH_STYLES) else "layout"


def _boxstyle_set(p, pad=None, rounded=None, centering=None) -> None:
    """改内边距 / 圆角 / 上下居中（TVM-R4SA、ADR 0241）。三条写的是同一个框样式，终态只由
    （脚本原样，pad，圆角，居中）决定：没给的两条取框上此刻的值（上一条写下的），所以落下与还原的先后不影响终态。

    * 居中（`glyph`）：引擎的 `GlyphRound` / `GlyphSquare`，绑这个框的文字（`_bbox_ensure` 记在框上）。
    * 不居中、圆角与脚本原样相同：**保留脚本原样的框样式类型**，只换 `pad`——脚本自定义的 `BoxStyle.Round`
      子类（如按字形居中的框）、`larrow` 等形状，改一下内边距不能被冲成普通 round / square。
    * 其余：普通 `round` / `square`。

    **从脚本原样派生、不从此刻派生**：否则「关圆角 → 再开圆角」在热态落成普通 round，冷重放（只有终值）却留着
    自定义样式——热态 ≠ 全量重放。改的是拷贝，原样对象不动（图内副本按引用共用它）。同源：`scriptadjust._bbox`。"""
    base = _script_boxstyle(p)
    cur_pad, cur_round = _boxstyle_info(p)
    pad = cur_pad if pad is None else max(0.0, float(pad))
    rounded = cur_round if rounded is None else bool(rounded)
    centering = _boxstyle_centering(p) if centering is None else str(centering)
    text = getattr(p, _BBOX_TEXT, None)
    if centering == "glyph" and text is not None:
        p.set_boxstyle(
            glyphbox.GlyphRound(pad, text=text) if rounded else glyphbox.GlyphSquare(pad, text=text)
        )
    elif styles := getattr(text, _LINE_BOX_STYLES, None):
        p.set_boxstyle(styles[not rounded](pad, text=text))
    elif rounded == isinstance(base, BoxStyle.Round) and hasattr(base, "pad"):
        kept = copy.copy(base)
        kept.pad = pad
        p.set_boxstyle(kept)
    else:
        p.set_boxstyle(("round" if rounded else "square") + f",pad={pad}")
    setattr(p, _SCRIPT_BOXSTYLE, (base, p.get_boxstyle()))


def _centering_value(v) -> str:
    if v not in glyphbox.CENTERINGS:
        raise ValueError(f"bbox_centering 只收 {glyphbox.CENTERINGS}，收到 {v!r}")
    return v


def _set_bbox_visible(t: Text, v) -> None:
    if not v and t.get_bbox_patch() is None:
        # 本来就没有背景框，无需为「关」建 patch。#412 之后现建的框本来就不可见，
        # 所以这一句只省一个对象与一个「我们建的」记号，不再承担任何语义——变异
        # 掉它没有用例会红，是设计上的冗余，不是漏看护。
        return
    _bbox_ensure(t).set_visible(bool(v))


def text_linespacing(t) -> float:
    """行距的**显示**值：命名值（'normal'）按传统默认 1.2 计。

    只给 manifest 用。**还原不能用它**——见 `_get_text_linespacing`。
    """
    v = getattr(t, "_linespacing", 1.2)
    try:
        return float(v)
    except (TypeError, ValueError):
        return 1.2


class _Autoscale:
    """哨兵：这条轴的「脚本原样」是**自动缩放**，不是某一对具体的上下限。

    只活在 `state.originals` 里（worker 进程内），永远不进 patch、不过 JSON、
    不到 patchspec —— 与 `_NO_BBOX` 同一条纪律。
    """

    __slots__ = ()

    def __repr__(self) -> str:
        return "<autoscale>"


_AUTOSCALE = _Autoscale()


class _AutoscaleAt(_Autoscale):
    """坐标范围的原样 = 「自动缩放开着」+ **当时的范围**（2026-11-19，CompatBench 拖动阶段在 seaborn 上抓到）。

    只记「自动缩放开着」不够：seaborn 的分类轴写的是 `ax.set_xlim(-.5, n - .5, auto=None)`——范围是显式的、
    自动缩放的开关却没关。撤销对它的 xlim 改动时按 `_AUTOSCALE` 重新自动缩放，得到的是 matplotlib 默认边距
    的范围，不是 seaborn 写下的那个：柱 / 小提琴整体变宽，热态 ≠ 全新重放（写回会按 divergence 拦下）。
    原样两半都记：撤销时把范围放回去、再把自动缩放打开——之后会触发重新缩放的 prop（换 log 轴）照常缩放，
    `_AUTOSCALE` 那条理由仍然成立。与 `_AUTOSCALE` 一样只活在 `state.originals` 里，不进 patch、不过 JSON。
    """

    __slots__ = ("lim", "scale")

    def __init__(self, lim, scale: str) -> None:
        self.lim = (float(lim[0]), float(lim[1]))
        #: 记下时这条轴的刻度类型。撤销时轴已经换了 scale（「ylim → 再换 log → 撤掉 ylim」）的话，当时的范围在新
        #: scale 下没有意义——全新重放是「脚本范围 → 换 log 时自动缩放」，这时照 `_AUTOSCALE` 重新缩放才相同
        self.scale = scale

    def __repr__(self) -> str:
        return f"<autoscale at {self.lim} ({self.scale})>"


class _PatchEdge:
    """Patch 边色的**可回灌**表示（#423）：原始设定 + ≤3.10 的花纹颜色快照。

    `Patch.get_edgecolor()` 回的是解析后的 RGBA；脚本原样却常常是 **`None`（没设）**这个
    模式——`_original_edgecolor is None` 时 matplotlib 按 `patch.force_edgecolor` / 有没有
    面自己决定画不画边，花纹颜色停在 `rcParams['hatch.color']`。按值写回 `(0, 0, 0, 0)`
    把模式换成了「显式透明」，而 3.10 及以前 `_set_edgecolor` 顺手把 `_hatch_color` 也
    写成同一个值——之后再加花纹，斜线是透明的：热态 ≠ 只见最终列表的全新 worker
    （manifest 相同，像素不同；序列 harness 24 条种子抓到）。

    还原「没设」这个模式（`set_edgecolor(None)`）**也救不回花纹颜色**：模式回去了，
    `_hatch_color` 仍停在上一次显式的颜色（`color is None and fill` 那条路刻意不动它）。
    所以 ≤3.10 要连 `_hatch_color` 一起快照 / 写回；3.11 起花纹颜色是独立属性
    （`set_hatchcolor`，`_original_hatchcolor`），边色不再碰它，快照留 None。
    与 `_get_coll_edgecolor` 是同一个坑（那次是 colormap 被永久关掉）；与 `_AUTOSCALE` /
    `_NO_BBOX` 同一条纪律：只活在 `originals` 里，不进 patch、不过 JSON。
    """

    __slots__ = ("original", "hatch", "alpha")

    def __init__(self, original, hatch, alpha=None) -> None:
        self.original = original
        self.hatch = hatch
        self.alpha = alpha  # 采样那一刻的 patch alpha：hatch 的 RGBA 是按它合成的

    def __repr__(self) -> str:
        return f"<patch edge {self.original!r} hatch={self.hatch!r}>"

    def __eq__(self, other) -> bool:  # 诊断 / 对拍里会比两次采到的原样
        return isinstance(other, _PatchEdge) and _same_value(self.original, other.original)

    __hash__ = None  # 可变成员（RGBA 数组）——不进集合


def _same_value(a, b) -> bool:
    try:
        return (
            bool(np.array_equal(np.asarray(a), np.asarray(b)))
            if a is not None and b is not None
            else a is b
        )
    except Exception:  # noqa: BLE001 — 比不了就当不同
        return False


class _PatchFace:
    """Patch 面色的可回灌表示：`_original_facecolor`（None = 没设，按 `patch.facecolor` 走）。

    与 `_PatchEdge` 同一个坑的面那一半。按值写回 `get_facecolor()` 看似无害（像素相同），
    但 `_original_facecolor` 从 None 变成一个 RGBA：`fill` 关着时 alpha 已被清零，写回去的
    就是一个透明色——manifest 按「开了会画的那个色」报 facecolor（#427）时，撤销前后读到
    的不再是同一个值，不变式 2「逐字还原」当场红。模式只有原样回灌才留得住。
    """

    __slots__ = ("original",)

    def __init__(self, original) -> None:
        self.original = original

    def __repr__(self) -> str:
        return f"<patch face {self.original!r}>"

    def __eq__(self, other) -> bool:
        return isinstance(other, _PatchFace) and _same_value(self.original, other.original)

    __hash__ = None


def _get_patch_facecolor(p):
    if not hasattr(p, "_original_facecolor"):
        return p.get_facecolor()
    return _PatchFace(p._original_facecolor)  # noqa: SLF001


#: 给 manifest 用的同一个读法（`_script_bar_colors`）：与 `originals` 里存的那份同形
script_patch_face = _get_patch_facecolor


def _set_patch_facecolor(p, v) -> None:
    p.set_facecolor(v.original if isinstance(v, _PatchFace) else v)


def _get_patch_edgecolor(p):
    _remember_hatch_color(p)  # ≤3.10：边色 setter 会改写 `_hatch_color`，先采创建时的值（#874）
    if not hasattr(p, "_original_edgecolor"):
        return p.get_edgecolor()  # 认不出的实现：退回按值（老行为）
    hatch = None if hasattr(p, "set_hatchcolor") else getattr(p, "_hatch_color", None)
    return _PatchEdge(p._original_edgecolor, hatch, getattr(p, "_alpha", None))  # noqa: SLF001


def _set_patch_edgecolor(p, v) -> None:
    """吃用户的颜色（改的），或 `_PatchEdge`（还原时喂回来的）。"""
    if isinstance(v, _PatchEdge):
        p.set_edgecolor(v.original)
        if v.hatch is not None and not hasattr(p, "set_hatchcolor"):
            # ≤3.10 没有公开入口，见类注释。快照里的花纹色带着**采样那一刻**的 alpha；
            # 之后用户若改过不透明度，`set_edgecolor(original)` 刚按**当前** alpha 重算过
            # 一遍——这里必须按当前 alpha 重新合成（matplotlib 自己就是 `to_rgba(color, alpha)`），
            # 否则热态停在旧不透明度，全新重放带着保留的 alpha（#861）
            p._hatch_color = _hatch_rgba_with_alpha(v.hatch, p, v.alpha)  # noqa: SLF001
        return
    p.set_edgecolor(v)


def _hatch_rgba_with_alpha(rgba, p, src_alpha=None):
    """把快照里的花纹 RGBA 按 patch **当前生效的** alpha 重新合成。

    与 matplotlib 同一条路径：`Patch._set_edgecolor`（≤3.10）是
    `colors.to_rgba(color, self._alpha)`——`_alpha` 非 None 时覆盖颜色自带的 alpha。
    `_alpha is None` 时 alpha 不被覆盖：快照也是在 `_alpha is None` 时采的（`src_alpha is None`），
    它的 alpha 就是颜色自带的，原样用；否则快照的 alpha 是旧不透明度合成出来的，颜色自带的
    已无从恢复，按不透明（matplotlib 对没有 alpha 的颜色也是这么补的）。
    """
    if isinstance(rgba, str):
        return rgba
    alpha = getattr(p, "_alpha", None)
    if alpha is None:
        return tuple(rgba) if src_alpha is None else mcolors.to_rgba(tuple(rgba)[:3], 1.0)
    return mcolors.to_rgba(tuple(rgba)[:3], alpha)


#: 「没有值」——不能用 None，None 本身可以是一个合法的原样。
_NOTHING = object()


#: 脚本原样的轴方向（x, y），instrument 时采一次——**那一刻才是脚本原样**。
#:
#: 为什么不能从 originals 里的 lim 反推：`ax.invert_yaxis()` **不关自动缩放**
#: （三个 matplotlib 版本实测一致），于是 getter 回 `_AUTOSCALE`，而这个哨兵
#: 只记了「范围是自动的」那一半——方向是与它正交的另一半事实，端点序里一点
#: 信息都没有。这与 §3.5 那一类是同一个形状：原样是个**模式**，而这个模式
#: 又不止一个维度。
_ORIG_DIR = "_mm_orig_inverted"


def remember_axis_directions(ax) -> None:
    """记下脚本原样的两条轴方向。instrument 调用，重复调用不覆盖。"""
    if not hasattr(ax, _ORIG_DIR):
        dirs = [bool(ax.xaxis_inverted()), bool(ax.yaxis_inverted())]
        if hasattr(ax, "zaxis_inverted"):  # mplot3d：第三条轴同样要记脚本原样
            dirs.append(bool(ax.zaxis_inverted()))
        setattr(ax, _ORIG_DIR, tuple(dirs))


def _orig_inverted(ax, axis: str) -> bool:
    d = getattr(ax, _ORIG_DIR, None)
    if d is None:  # 没经过 instrument（手工构造）→ 退回实况
        return bool(getattr(ax, f"{axis}axis_inverted")())
    idx = "xyz".index(axis)
    return bool(d[idx]) if idx < len(d) else bool(getattr(ax, f"{axis}axis_inverted")())


def _pending_inverted(ax, axis: str, state):
    """这一次的 patch 表里对这条轴的方向**有没有明确表态**。没表态回 `None`。

    「明确表态」与「没表态」必须分得开，不能压成一个布尔：

      * 没表态（`None`）→ 端点顺序自己说话，只是要保住**脚本原样**的方向
        （升序输入 + 脚本本来就翻转 → 仍然翻转）；
      * 明确表态 → **两个方向都归一化**。`invert_y=False` 配上降序端点时，
        不把端点扶正的话 `set_ylim(60, 2)` 当场又把轴翻回去，manifest 报
        `invert_y=True`，而幸存的 patch 明明写着 False——用户去掉勾、勾自己
        弹回来。

    绝不读轴的实况：实况带着上一次 patch 的残留，而全量重放是从脚本原样起步的。
    """
    if state is None:
        return None
    want = f"invert_{axis}"
    for (gid, prop), val in state.pending.items():
        if prop == want and state.index.get(gid) is ax:
            return bool(val)
    return None


def _get_axes_lim(axis: str):
    """坐标范围的**可回灌**表示。脚本没设过范围时回 `_AUTOSCALE` 哨兵。

    这是「真正的原样是一个**模式**，不是一个值」的第三个入口（前两个是
    `_NO_BBOX` 与 marker 颜色的 `'auto'`），而这一个的后果最重：**它会让写回
    被拦下来**。

    `ax.set_ylim(...)` 有个副作用——把 `autoscaley_on` 关掉。撤销时我们把
    `get_ylim()` 当原样回灌，数字是对了，**自动缩放却再也回不来**。于是后面
    任何一个会触发重新缩放的 prop（`set_yscale("log")` 就是）在热会话里不再
    缩放，而全新 worker 重放同一串 patch 时会缩放：

        热态   ylim → 撤销 → yscale=log   幸存 patch 列表 = [yscale=log]
        重放   全新 worker，[yscale=log]
        实测   ylim 热态 [2.0, 104.95] vs 重放 [0.794, 125.893]，像素不同

    **`HOT(P) == REPLAY(P)` 破了**，而幸存的那串 patch 与「只设过 yscale」
    的那串**逐字节相同**。这条与本轮那四条颜色缺陷不同：写回自检**看得见**
    它（几何真的变了，实测 8 处分歧），所以它不会静默写坏文件——它的代价是
    把一次完全正当的编辑序列**拦下来**，而用户屏幕上那张图确实不等于
    「脚本 + 这串 patch」应有的样子。

    判据 `get_autoscale[xy]_on()` 是运行时实况，不是类名。manifest 那边照旧
    读 `ax.get_[xy]lim()` 报具体数字（`_axes_fields`），检查器里仍然是两个能
    改的数——显示与回灌本来就是两个口径。
    """

    def get(ax):
        on = getattr(ax, f"get_autoscale{axis}_on", None)
        if on is not None and on():
            # 模式与当时的范围都记：见 `_AutoscaleAt`（seaborn 分类轴是「开着自动缩放的显式范围」）
            return _AutoscaleAt(
                getattr(ax, f"get_{axis}lim")(),
                getattr(ax, f"get_{axis}scale")(),
            )
        return getattr(ax, f"get_{axis}lim")()

    return get


def _positive_log_range(ax, axis: str, lo: float, hi: float) -> tuple[float, float]:
    """对数轴上不存在 ≤0 的端点：把它换成按数据与 scale 算出的那一端（不经当前刻度定位器）。

    不处理的话 `set_[xy]lim(0, 40)` 在 log 轴上被 matplotlib "忽略"，而忽略成
    什么取决于轴此前停在哪：热会话停在上一次的范围，全新 worker 重放则从脚本
    原样起步——同一份 patch 表，热 / 冷两个范围（QA-WIN-37）。自动缩放只看
    数据与 scale，不看历史，所以两条路径必然一致。保持用户给的先后顺序
    （降序仍表达翻转）。
    """
    # mplot3d 没有对数轴（zz_dataLim 也不在 dataLim 里）：范围原样交给 set_[xyz]lim
    if getattr(ax, f"get_{axis}scale")() != "log" or hasattr(ax, "get_zlim"):
        return lo, hi
    a, b = min(lo, hi), max(lo, hi)
    if a > 0 and b > 0:
        return lo, hi
    # 只依赖数据与 scale：不能走 `autoscale_view()`——它会问当前装着的主刻度
    # 定位器 `nonsingular()`，而热态可能已被「固定刻度」换成 FixedLocator，冷重放
    # 时（刻度档晚于范围档）还是 LogLocator，退化数据（全是 10）扩出的范围不同。
    import numpy as np  # noqa: PLC0415
    from matplotlib.ticker import LogLocator  # noqa: PLC0415

    # 共享轴（sharex / sharey）的范围是兄弟子图一起定的：数据要合起来看
    sibs = ax._shared_axes[axis].get_siblings(ax)  # noqa: SLF001
    highs: list[float] = []
    poss: list[float] = []
    for sib in sibs:
        lim = sib.dataLim
        d0, d1 = lim.intervalx if axis == "x" else lim.intervaly
        mp = lim.minposx if axis == "x" else lim.minposy
        if np.isfinite(d0) and np.isfinite(d1):
            highs.append(float(max(d0, d1)))
        if np.isfinite(mp) and mp > 0:
            poss.append(float(mp))
    lo_d = min(poss) if poss else 1.0
    hi_d = max(highs) if highs else 0.0
    if hi_d <= 0:
        hi_d = lo_d * 10.0
    fresh = LogLocator()  # 全新的，不碰轴上装着的那个
    fresh.set_axis(ax.xaxis if axis == "x" else ax.yaxis)
    auto_lo, auto_hi = fresh.nonsingular(lo_d, max(hi_d, lo_d))
    auto_lo, auto_hi = min(auto_lo, auto_hi), max(auto_lo, auto_hi)
    if a <= 0:
        a = auto_lo
    if b <= 0:
        b = auto_hi
    if a >= b:
        a, b = auto_lo, auto_hi
    return (b, a) if lo > hi else (a, b)


def _set_axes_lim(axis: str):
    """坐标范围：吃一对数字（用户改的）或 `_AUTOSCALE`（还原时喂回来的）。

    ## 范围与方向是两条**正交**的 prop，只是共用了 `set_[xy]lim` 这一个入口

    matplotlib 用**端点顺序**表达翻转：`set_ylim(2, 60)` 升序 = 不翻转，
    而这会把之前 `invert_yaxis()` 的效果**当场抹掉**。于是「同时设了范围和
    翻转」这个组合坏在一处谁都想不到的地方：

        只 invert_y      ylim [104.95, -3.95]   invert_y True
        ylim + invert_y  ylim [2.0, 60.0]       invert_y **False**   ← 被吃掉

    用户勾了「翻转 Y 轴」、又把范围设成 2..60，界面显示没翻、画面也没翻，
    而 patch 列表里 `invert_y=true` 明明还在。**两个列表序都坏**——
    `_alias_same_element` 把 `ylim` 声明成 `invert_y` 的窄端，`_rank` 于是
    保证 invert 先、lim 后，把「可能被抹掉」变成了「必然被抹掉」。

    所以 lim 只管**范围大小**，方向交给 `invert_*`：写之前先问这一次的 patch
    表（`state.pending`）里有没有对这条轴的 `invert_<axis>`，有就按它排端点；
    没有就沿用轴当前的方向（脚本原样，或已经应用过的 override）。
    看 `pending` 而不是只看轴的实况，是因为**这一次改完之后**才是要落的状态
    ——与色条方向那条结构性 setter 是同一条纪律（见 `FigState.pending`）。

    用户直接把范围写成降序（`[60, 2]`）仍然表达翻转：那时 `pending` 里没有
    `invert_*`，端点顺序照旧说了算。
    """

    def put(ax, v, state=None):
        if v is _AUTOSCALE:
            ax.autoscale(enable=True, axis=axis)
            ax.autoscale_view()
            return
        if isinstance(v, _AutoscaleAt) and v.scale != getattr(ax, f"get_{axis}scale")():
            # 撤销时 scale 已经换过：当时的范围在新 scale 下不成立，照「只记模式」那样重新自动缩放
            ax.autoscale(enable=True, axis=axis)
            ax.autoscale_view()
            return
        auto_after = isinstance(v, _AutoscaleAt)
        if auto_after:
            # 原样：范围放回脚本当时的那一对（方向照下面同一套判据，翻转 override 还在时不被抹掉），
            # 再把自动缩放打开（`set_[xy]lim` 会把它关掉）
            v = v.lim
        lo, hi = float(v[0]), float(v[1])
        lo, hi = _positive_log_range(ax, axis, lo, hi)
        # **方向由「这一次该是什么方向」说了算，端点顺序只表达「范围是这两个数」。**
        #
        # 判据是 `_requested_inverted`：这一次的 patch 表里有 `invert_<axis>`
        # 就按它，没有就按**脚本原样**——**绝不读轴的实况**。
        #
        # 曾经这里读的就是实况（`ax.<axis>axis_inverted()`），理由写的是
        # 「不依赖 invert 与 lim 谁先应用，两条路殊途同归」。那句话对，但它
        # 只覆盖了「同一次 apply 里两条 patch 的先后」，漏掉了**跨两次 apply**：
        # 热会话里轴还带着上一次 patch 留下的翻转，而全量重放是从脚本原样起步的。
        # 把降序改成升序、这一次又没有 `invert_*` 时，热态停在 `(10, 0)`、
        # 重放是 `(0, 10)`——写回自检会当 divergence 拦下来，用户看到的是
        # 「改了没反应」。当初那版查 `pending` 的实现被删掉，正是因为夹具里
        # 只有一次 apply，抽掉它一条用例都不红。**空门禁的另一种长法：不是
        # 用例没写，是场景少了一维。**
        #
        # 用户直接把范围写成降序（`[60, 2]`）仍然表达翻转：那时 `lo < hi` 为
        # 假，这里不动手，端点顺序自己说话。
        inv = _pending_inverted(ax, axis, state)
        if inv is None:
            # 没表态：端点顺序说了算，只把**脚本原样**的翻转保住。
            # 用户直接写降序（`[60, 2]`）仍然表达翻转——那时 `lo < hi` 为假。
            if lo < hi and _orig_inverted(ax, axis):
                lo, hi = hi, lo
        elif inv:
            if lo < hi:
                lo, hi = hi, lo
        elif lo > hi:
            # **明确要求不翻转**：降序端点也要扶正，否则 set_[xy]lim 当场
            # 又把轴翻回去，而幸存的 patch 写着 False。
            lo, hi = hi, lo
        getattr(ax, f"set_{axis}lim")(lo, hi)
        if auto_after:
            getattr(ax, f"set_autoscale{axis}_on")(True)

    put._needs_state = True  # noqa: SLF001
    return put


def _refill_marker(a, fillstyle: str) -> None:
    """只换填充方式，标记自己的变换与端点样式照旧（`Line2D.set_fillstyle` 会丢掉它们）。"""
    ms = a._marker  # noqa: SLF001
    a.set_marker(
        MarkerStyle(
            ms.get_marker(),
            fillstyle,
            transform=ms.get_user_transform(),
            capstyle=ms._user_capstyle,  # noqa: SLF001
            joinstyle=ms._user_joinstyle,  # noqa: SLF001
        )
    )


def _set_marker_face(a, v) -> None:
    """标记填充色。脚本用 `fillstyle="none"` 画的空心标记不理会填充色，给它颜色时要先换成实心。"""
    none = isinstance(v, str) and v.lower() == "none"
    if not none and a.get_fillstyle() == "none":
        _refill_marker(a, "full")
        a._tavotto_hollow = True  # noqa: SLF001
    elif none:
        _hollow_again(a)
    a.set_markerfacecolor(v)


def _hollow_again(a) -> None:
    if getattr(a, "_tavotto_hollow", False):
        _refill_marker(a, "none")
        a._tavotto_hollow = False  # noqa: SLF001


def _restore_marker_face(a, orig) -> None:
    _hollow_again(a)
    a.set_markerfacecolor(orig)


def _get_marker_color(attr: str, getter_name: str):
    """marker 颜色的**可回灌**表示：`_marker*color` 原样（多半是 `'auto'`）。

    与 `_get_linecoll_ls` / `_get_coll_edgecolor` / `_get_text_linespacing`
    是同一个坑的第五、六个入口，而这一次坏的东西多一样：**联动关系**。

    Line2D 的 `_markerfacecolor` / `_markeredgecolor` 默认是字符串
    `'auto'`，`get_marker*color()` 会把它**解析成当前的 `color`**。于是

        原始：color=#1f77b4, _markerfacecolor='auto'（marker 跟着线走）
        改 color=#ff0000 → 再改 markerfacecolor  →  撤销

    时，`markerfacecolor` 的「脚本原样」是在 color 已经改过之后采的，采到的是
    **解析值 `#ff0000`**。撤销之后 marker 永久停在红色（实测 386 px 与原样
    不同，而这次编辑本身只动了 1008 px）。`marker='x'` 这类不填充的 marker 在
    `markeredgecolor` 上同样成立（189 px）。

    **修法不是把它加进 ALIAS_GROUPS**。试过：那样像素能还原，但还原写进去的是
    解析后的具体颜色，`'auto'` 这个**模式**丢了——之后用户再单独改线的颜色，
    marker 不再跟着走。与 `_NO_BBOX` 那条是同一个道理：**真正的原样是一个模式，
    不是一个值**，而模式只有原样回灌才留得住。

    manifest 那边照旧显示 `to_hex(get_marker*color())`（解析后的具体色），
    检查器里仍然是一个能点的色块——显示与回灌本来就该是两个口径。
    """

    def get(a):
        raw = getattr(a, attr, None)
        return raw if raw is not None else getattr(a, getter_name)()

    return get


def _get_text_linespacing(t):
    """行距的**可回灌**表示：`_linespacing` 原样（可能是字符串 `'normal'`）。

    与 `_get_linecoll_ls`、`_get_coll_edgecolor` 是同一个坑的第四个入口——
    **getter 回的形状 ≠ setter 吃的形状**，而这一次的代价是几何漂移。

    matplotlib **3.11 起** Text 的默认 `_linespacing` 是字符串 `'normal'`，
    而 `'normal'` 与数值 `1.2` **不是同一个排版**（实测 3.11.1，一个标题的
    `get_window_extent().y0`）：

        默认（'normal'）      268.3294
        set_linespacing(1.2)  268.8333   ← 差 0.5px，而且回不去
        set_linespacing('normal') 268.3294  ← 只有原样回灌才回得去

    把它读成 1.2 再回灌，撤销之后整块文字挪半个像素。**这不只是难看**：
    多行文字所在的图例整块跟着重排，实测 legend 与三条图例项的 bbox 一起
    偏移最多 0.73% figure 分数——而写回自检 `_compare_manifests` 的容差是
    0.5%，也就是说它足以在 3.11 上把一次正常的写回**误判成 replay 分歧**
    而阻断。3.10 / 3.8 上默认是数值，不受影响，所以这条只在 CI 钉着的那个
    版本上现形（本地跑 3.10 全绿）。

    `set_linespacing` 在 3.11 上认 `'normal'`，在 3.10 / 3.8 上不认——但那两版
    的原样本来就是数值，回灌的是数值，碰不到这一支。
    """
    return getattr(t, "_linespacing", 1.2)


def _set_text_linespacing(t: Text, v) -> None:
    """行距：吃数值（用户改的）或命名值（还原时喂回来的 `'normal'`）。

    两种形状都要认——`originals` 里存的正是 `_get_text_linespacing` 回的那份。
    """
    if isinstance(v, str):
        t.set_linespacing(v)
        return
    t.set_linespacing(float(v))


def _stroke_state(t: Text) -> dict:
    """当前描边三元组，缓存在 artist 上；脚本自带 withStroke 时读入其参数。"""
    st = getattr(t, "_mm_stroke", None)
    if st is None:
        st = {"enabled": False, "color": "#FFFFFF", "width": 1.5}
        for eff in t.get_path_effects() or []:
            if isinstance(eff, mpatheffects.withStroke):
                kw = getattr(eff, "_gc", {})
                st = {
                    "enabled": True,
                    "color": to_hex(kw.get("foreground", "#FFFFFF")),
                    "width": float(kw.get("linewidth", 1.5)),
                }
                break
        t._mm_stroke = st  # noqa: SLF001
    return st


def _stroke_set(t: Text, key: str, v) -> None:
    _stroke_state(t)[key] = v
    st = t._mm_stroke  # noqa: SLF001
    rest = [e for e in (t.get_path_effects() or []) if not isinstance(e, mpatheffects.withStroke)]
    if st["enabled"]:
        rest = [
            mpatheffects.withStroke(linewidth=float(st["width"]), foreground=st["color"])
        ] + rest
    t.set_path_effects(rest)


# ---------------------------------------------------------------------------
# 轴网格 / spine / 刻度样式辅助
# ---------------------------------------------------------------------------
def _gridline0(ax: Axes):
    for axis in (ax.xaxis, ax.yaxis):
        gl = axis.get_gridlines()
        if gl:
            return gl[0]
    return None


def _grid_visible(ax: Axes, which: str) -> bool:
    axis = ax.xaxis if which == "x" else ax.yaxis
    gl = axis.get_gridlines()
    return bool(gl and gl[0].get_visible())


def _grid_prop(read, default):
    """manifest 的**读数**（x 优先、取第一根线）；还原不许用它当「原样」，见 `_GridOriginal`。"""

    def g(ax):
        gl = _gridline0(ax)
        return read(gl) if gl is not None else default

    return g


#: 网格线样式四键 → (tick kw 键, rcParams 键)。网格线的样式活在每根轴、每档（major / minor）
#: 各自的 tick kw 里：`ax.grid(axis="x", linewidth=…)` 只写 x 轴的那一份。
_GRID_KW = {
    "grid_color": "grid.color",
    "grid_linestyle": "grid.linestyle",
    "grid_linewidth": "grid.linewidth",
    "grid_alpha": "grid.alpha",
}
_GRID_ABSENT = object()


class _GridOriginal(dict):
    """`{(轴名 "x"/"y", "major"/"minor"): (kw 里的值 | _GRID_ABSENT, [已建刻度线的实际值…])}`。只活在 `originals` 里。

    为什么不读 `gridlines[0]` 一根线当「原样」：setter 一次写**两条轴 × 两档**（`tick_params(axis="both",
    which="both")`），还原却只拿到第一条**画着**的那根线的值写回去——没画的那一向（脚本只开了
    x 网格，y 的线宽 / 颜色 / 线型 / 透明度是 rcParams 默认）被写成 x 的样式，之后再打开 y 网格
    就带着 x 的样式出来，与全新重放不同。所以逐轴逐档各记各的，含「脚本没表态」（ABSENT）。

    **ABSENT 时不能回头查 rcParams**：脚本在 `rc_context` / 临时 style 里建图，上下文退出后已建的
    刻度线带着当时解析出的值（红色网格），kw 里却没有这个键；还原时再读 rcParams 读到的是 worker 的
    全局默认，与全新重放（同一段脚本、同一个上下文）不同。所以**首次捕获时**就把已建刻度线逐根的
    实际值记下，还原时写回这些值。"""


_GRID_READ = {
    "grid_color": lambda ln: ln.get_color(),
    "grid_linestyle": lambda ln: _get_line_ls(ln),
    "grid_linewidth": lambda ln: float(ln.get_linewidth()),
    "grid_alpha": lambda ln: ln.get_alpha(),
}
_GRID_WRITE = {
    "grid_color": lambda ln, v: ln.set_color(v),
    "grid_linestyle": lambda ln, v: ln.set_linestyle(v),
    "grid_linewidth": lambda ln, v: ln.set_linewidth(v),
    "grid_alpha": lambda ln, v: ln.set_alpha(v),
}


def _built_ticks(axis, which):
    """已经建出来的刻度。**不碰** `axis.majorTicks` / `minorTicks`：它们是惰性列表，一访问就现建一根，
    而全新重放里那根要到绘制时才建（用当时的 kw / rcParams）。没建过 = 空。"""
    return list(axis.__dict__.get("majorTicks" if which == "major" else "minorTicks") or [])


def _grid_original(kw_key):
    read = _GRID_READ[kw_key]

    def g(ax):
        snap = _GridOriginal()
        for name, axis in (("x", ax.xaxis), ("y", ax.yaxis)):
            for which, attr in (("major", "_major_tick_kw"), ("minor", "_minor_tick_kw")):
                snap[(name, which)] = (
                    getattr(axis, attr, {}).get(kw_key, _GRID_ABSENT),
                    [read(t.gridline) for t in _built_ticks(axis, which)],
                )
        return snap

    return g


def _grid_restore(kw_key):
    """tick kw 与已建刻度线是**两份互相独立的状态**，各自还原（脚本可以 `ax.grid(color="red")` 之后
    `plt.setp(gridlines, color="blue")`：kw 是 red、线是 blue）。

    * kw：捕获时有值就写回那个值，没表态就删键（以后新建的刻度回到当时的 rcParams，与重放一致）。
    * 已建的刻度线：**不管 kw 是什么**，一律写回逐根捕获的实际值。
    * 捕获之后才建出来的刻度（setter 触发的惰性建刻度、轴范围变化多出来的）：重放里它们要到绘制时才建，
      matplotlib 建新刻度会从第一根刻度拷贝线样式（`_copy_tick_props`）——所以沿用捕获的第一根；捕获时
      这一档一根线都没有，新刻度按 kw 建（kw 有值用 kw 值，没表态才是 rcParams）。"""
    write = _GRID_WRITE[kw_key]

    def r(ax, orig):
        for (name, which), (value, actual) in orig.items():
            axis = ax.xaxis if name == "x" else ax.yaxis
            kw = getattr(axis, "_major_tick_kw" if which == "major" else "_minor_tick_kw")
            if value is _GRID_ABSENT:
                kw.pop(kw_key, None)
            else:
                ax.tick_params(axis=name, which=which, **{kw_key: value})
            if actual:
                fallback = actual[0]
            elif value is not _GRID_ABSENT:
                fallback = value
            else:
                fallback = mpl.rcParams[_GRID_KW[kw_key]]
            for i, t in enumerate(_built_ticks(axis, which)):
                write(t.gridline, actual[i] if i < len(actual) else fallback)

    return r


# ---------------------------------------------------------------------------
# 3D 轴（Axes3D）：视角 / 轴线 / 背景面板 / 网格
# ---------------------------------------------------------------------------
def _axes3d_axes(a):
    return [a.xaxis, a.yaxis, a.zaxis]


class _AxisArrow3D(FancyArrowPatch):
    """带箭头的 3D 轴线替身。

    mplot3d 的轴线每帧按投影重画、没有箭头样式；这里在每次投影时用
    axis3d 自己的几何助手现算它当前选用的盒边，把箭头画在完全相同的
    位置上、指向坐标增大的一端——视角怎么转都自动跟随（大幅跨象限
    旋转换边也没问题，因为每帧重算）。
    """

    def __init__(self, axis, index: int, overhang: float = 0.06, **kw):
        super().__init__((0, 0), (0, 0), shrinkA=0, shrinkB=0, clip_on=False, **kw)
        self._mm_axis3d = axis
        self._mm_index = index  # 0/1/2 = x/y/z
        self._mm_overhang = overhang

    def do_3d_projection(self, renderer=None):
        axis = self._mm_axis3d
        try:
            mins, maxs, _tc, highs = axis._get_coord_info()[:4]  # noqa: SLF001
        except TypeError:  # 旧版 matplotlib 需要 renderer
            mins, maxs, _tc, highs = axis._get_coord_info(renderer)[:4]  # noqa: SLF001
        minmax = np.where(highs, maxs, mins)
        maxmin = np.where(~highs, maxs, mins)
        p1, p2 = axis._get_axis_line_edge_points(minmax, maxmin)  # noqa: SLF001
        i = self._mm_index
        if p1[i] > p2[i]:
            p1, p2 = p2, p1  # 箭头指向坐标增大的一端（含反转轴也语义正确）
        p2 = p2 + (p2 - p1) * self._mm_overhang
        xs, ys, zs = proj3d.proj_transform(
            (p1[0], p2[0]), (p1[1], p2[1]), (p1[2], p2[2]), self.axes.M
        )
        self.set_positions((xs[0], ys[0]), (xs[1], ys[1]))
        return min(zs)


_ARROW_STYLE_DEFAULT = {"color": "#000000", "width": 0.8, "head": 6.0}


def _arrow_style(a) -> dict:
    """3D 轴箭头样式，缓存在 axes 上；开关与样式旋钮共用（先调色后开启也生效）。"""
    st = getattr(a, "_mm_arrow_style", None)
    if st is None:
        st = dict(_ARROW_STYLE_DEFAULT)
        a._mm_arrow_style = st  # noqa: SLF001
    return st


def _axis_arrows_on(a) -> bool:
    return bool(getattr(a, "_mm_axis_arrows", None))


def _set_axis_arrows(a, v) -> None:
    """开 = 隐藏原生轴线 + 挂三支 _AxisArrow3D；关 = 移除并恢复原生轴线。"""
    on = bool(v)
    cur = getattr(a, "_mm_axis_arrows", None)
    if on and not cur:
        st = _arrow_style(a)
        arrows = []
        for i, axis in enumerate(_axes3d_axes(a)):
            axis.line.set_visible(False)
            arr = _AxisArrow3D(
                axis,
                i,
                arrowstyle="-|>",
                mutation_scale=float(st["head"]),
                lw=float(st["width"]),
                color=st["color"],
                zorder=60,
            )
            a.add_artist(arr)
            arrows.append(arr)
        a._mm_axis_arrows = arrows  # noqa: SLF001
    elif not on and cur:
        for arr in cur:
            arr.remove()
        for axis in _axes3d_axes(a):
            axis.line.set_visible(True)
        a._mm_axis_arrows = None  # noqa: SLF001


def _mk_arrow_style_handler(key: str, apply):
    """样式旋钮：写进缓存，并即时作用到已存在的箭头上。"""

    def g(a):
        return _arrow_style(a)[key]

    def s(a, v) -> None:
        st = _arrow_style(a)
        st[key] = v
        for arr in getattr(a, "_mm_axis_arrows", None) or []:
            apply(arr, v)

    return (g, s)


def _view3d_get(which: str):
    def g(a):
        v = getattr(a, which, 0.0)
        return 0.0 if v is None else float(v)

    return g


def _view3d_set(which: str):
    """view_init 未传的角度会被重置回初始视角，所以每次都全量带上现值。"""

    def s(a, v) -> None:
        kw = {"elev": a.elev, "azim": a.azim}
        if hasattr(a, "roll"):
            kw["roll"] = a.roll
        kw[which] = float(v)
        a.view_init(**kw)
        a.stale = True

    return s


def _tri_handler(get1, set1):
    """x/y/z 三条 3D 轴的同名属性：getter 收集各轴原值，统一应用、按轴还原。"""

    def g(a):
        return [get1(ax) for ax in _axes3d_axes(a)]

    def s(a, v):
        [set1(ax, v) for ax in _axes3d_axes(a)]

    def r(a, orig):
        [set1(ax, o) for ax, o in zip(_axes3d_axes(a), orig)]

    return (g, s), r


# ---------------------------------------------------------------------------
# 系列伪元素：统一应用、按成员列表还原
# ---------------------------------------------------------------------------
def _bar_handler(get1, set1):
    """柱形系列：getter 收集每根柱的原值列表，setter 统一应用，restore 逐柱还原。"""

    def g(grp):
        return [get1(r) for r in grp.artists]

    def s(grp, v):
        [set1(r, v) for r in grp.artists]

    def r(grp, orig):
        [set1(rct, o) for rct, o in zip(grp.artists, orig)]

    return (g, s), r


def _bar_width_get(rect: Rectangle):
    return (rect.get_x(), rect.get_width())


def _bar_width_set(rect: Rectangle, v) -> None:
    if isinstance(v, (tuple, list)):  # restore 路径：(x, width) 原样放回
        rect.set_x(float(v[0]))
        rect.set_width(float(v[1]))
        return
    cx = rect.get_x() + rect.get_width() / 2  # 保持柱中心不动
    rect.set_x(cx - float(v) / 2)
    rect.set_width(float(v))


def _bar_thickness_get(rect: Rectangle):
    return (rect.get_y(), rect.get_height())


def _bar_thickness_set(rect: Rectangle, value) -> None:
    if isinstance(value, (tuple, list)):
        rect.set_y(float(value[0]))
        rect.set_height(float(value[1]))
        return
    centre = rect.get_y() + rect.get_height() / 2
    rect.set_y(centre - float(value) / 2)
    rect.set_height(float(value))


def _eb_handler(getter_each, setter_each, members_fn=None):
    """误差棒：作用于 members()（或指定子集），原值按成员列表还原。"""

    def pick(grp):
        return members_fn(grp) if members_fn else grp.members()

    def g(grp):
        return [getter_each(a) for a in pick(grp)]

    def s(grp, v):
        [setter_each(a, v) for a in pick(grp)]

    def r(grp, orig):
        [setter_each(a, o) for a, o in zip(pick(grp), orig)]

    return (g, s), r


def _eb_caps(grp):
    return grp.artists["caps"]


# 脚本没画线帽（`capsize=0`）的误差棒：matplotlib 不建任何线帽对象，改「端帽长度」没有对象可写。
# 这里**不往 Axes 里添对象**（那会挪动 `lines_N` 编号、参与 relim / 自动范围），而是记两个值在容器上，
# 在最后一组误差竖线画完之后顺手画出线帽——绘制次序与 matplotlib 原生 `capsize=N` 相同，颜色 / 透明度 /
# 可见性 / zorder 每次绘制时从竖线取，所以改色、撤销都不用同步。撤销 = 删掉那两个记号。
# 记下的长度与脚本自带线帽同一口径：就是线帽的 `markersize`（= matplotlib `capsize=` 的两倍）。
# 同源对：导出脚本的 `scriptadjust._drawn_caps` / `_hook_caps`。


def errorbar_can_draw_caps(grp) -> bool:
    """脚本没画线帽、但可以由我们补画：直角坐标轴 + 误差线是线段集合（误差带是多边形，不算）。"""
    bars = grp.artists["bars"]
    return (
        not grp.artists["caps"]
        and grp.container is not None
        and bool(bars)
        and all(isinstance(b, LineCollection) and b.axes is not None for b in bars)
        and bars[-1].axes.name == "rectilinear"
    )


def errorbar_drawn_caps(container) -> list[Line2D]:
    """此刻该画的线帽，顺序与 matplotlib 一致（先 x 后 y，每维先下端后上端）。"""
    size = getattr(container, "_tv_capsize", None)
    if not size or size <= 0:
        return []
    thickness = getattr(container, "_tv_capthick", None)
    if thickness is None:
        thickness = mpl.rcParams.get("errorbar.capthick")  # 3.10 及更早没有这个键
    if thickness is None:
        thickness = mpl.rcParams["lines.markeredgewidth"]
    bars = container.lines[2]
    caps = []
    for index, coll in enumerate(bars):
        along_x = container.has_xerr and index == 0
        segments = [seg for seg in coll.get_segments() if len(seg) == 2]
        if not segments or not coll.get_visible():
            continue
        colour = tuple(coll.get_color()[0])
        for end in (0, 1):
            cap = Line2D(
                [seg[end][0] for seg in segments],
                [seg[end][1] for seg in segments],
                linestyle="none",
                marker="|" if along_x else "_",
                markersize=size,
                markeredgewidth=thickness,
                color=colour,
                markeredgecolor=colour,
                alpha=coll.get_alpha(),
                zorder=coll.get_zorder(),
            )
            cap.set_figure(coll.figure)
            cap.axes = coll.axes
            cap.set_transform(coll.get_transform())
            cap.set_clip_path(coll.axes.patch)
            cap.set_clip_on(coll.get_clip_on())
            cap.set_rasterized(coll.get_rasterized())
            caps.append(cap)
    return caps


def _hook_drawn_caps(container) -> None:
    last = container.lines[2][-1]
    if not getattr(last, "_tv_caps_hooked", False):
        draw_bars = last.draw

        def draw(renderer):
            draw_bars(renderer)
            for cap in errorbar_drawn_caps(container):
                cap.draw(renderer)

        last.draw = draw
        last._tv_caps_hooked = True  # noqa: SLF001
    last.stale = True


def _eb_cap_handler(recorded: str, getter_each, setter_each):
    """脚本画了线帽：改线帽对象，按成员列表还原；没画：记到容器上，撤销即删记号。"""

    def g(grp):
        return [getter_each(c) for c in grp.artists["caps"]]

    def s(grp, v):
        if grp.artists["caps"]:
            [setter_each(c, v) for c in grp.artists["caps"]]
        elif errorbar_can_draw_caps(grp):
            setattr(grp.container, recorded, float(v))
            _hook_drawn_caps(grp.container)

    def r(grp, orig):
        if grp.artists["caps"]:
            [setter_each(c, o) for c, o in zip(grp.artists["caps"], orig)]
        elif grp.container is not None and grp.container.__dict__.pop(recorded, None) is not None:
            grp.artists["bars"][-1].stale = True

    return (g, s), r


def _eb_color_handler():
    """误差棒整个系列改色。三类成员各按自己的颜色模型改，**不按此刻的颜色现判**：

    * 数据线（`fmt='o'` 那条）：只 `set_color`。它的 marker 边色 / 面色若是 `auto` 会自己跟着走；
      脚本显式设的（`mec='red'`、`mfc='none'`，哪怕恰好等于线色）是脚本的样式，不动——按渲染出的
      颜色相等去判「跟不跟」会把显式同色的边当成跟随（#556 评审）。原始模式因此从不被改写。
    * 横杠：画出来的颜色在 **marker 边色**上，而那是 errorbar 自己显式设成 ecolor 的（与竖线组同属
      「误差」那一部分）——系列改色时一起改；只 `set_color` 的话横杠留在原色。
    * 竖线组：`set_color`。

    还原按快照逐项放回，横杠存的是**原始**边色值（`_markeredgecolor`，可能是 `auto`），不是解析后的
    颜色。没有任何按会话缓存的判据，native 会话换基线后照样成立。"""

    def g(grp):
        line = grp.artists.get("line")
        return {
            "line": None if line is None else line.get_color(),
            "caps": [
                (c.get_color(), getattr(c, "_markeredgecolor", c.get_markeredgecolor()))
                for c in grp.artists["caps"]
            ],
            "bars": [b.get_color() for b in grp.artists["bars"]],
        }

    def s(grp, v):
        line = grp.artists.get("line")
        if line is not None:
            line.set_color(v)
        for c in grp.artists["caps"]:
            c.set_color(v)
            c.set_markeredgecolor(v)
        for b in grp.artists["bars"]:
            b.set_color(v)

    def r(grp, orig):
        line = grp.artists.get("line")
        if line is not None and orig.get("line") is not None:
            line.set_color(orig["line"])
        for c, (color, edge) in zip(grp.artists["caps"], orig.get("caps", [])):
            c.set_color(color)
            c.set_markeredgecolor(edge)
        for b, color in zip(grp.artists["bars"], orig.get("bars", [])):
            b.set_color(color)

    return (g, s), r


def _eb_ecolor_handler():
    """带数据线的误差棒单独改误差线（竖线组 + 横杠）的颜色，数据线不动。

    与整条的 `color` 写的是同一批成员：`color` 是广播、这条是窄的（`ALIAS_GROUPS`），两条都设过时这条说了算。"""

    def g(grp):
        return {
            "caps": [
                (c.get_color(), getattr(c, "_markeredgecolor", c.get_markeredgecolor()))
                for c in grp.artists["caps"]
            ],
            "bars": [b.get_color() for b in grp.artists["bars"]],
        }

    def s(grp, v):
        for c in grp.artists["caps"]:
            c.set_color(v)
            c.set_markeredgecolor(v)
        for b in grp.artists["bars"]:
            b.set_color(v)

    def r(grp, orig):
        for c, (color, edge) in zip(grp.artists["caps"], orig["caps"]):
            c.set_color(color)
            c.set_markeredgecolor(edge)
        for b, color in zip(grp.artists["bars"], orig["bars"]):
            b.set_color(color)

    return (g, s), r


def errorbar_linewidth_members(grp):
    """The data line and interval strokes. Cap thickness is a separate field."""
    line = grp.artists.get("line")
    return ([line] if line is not None else []) + grp.artists["bars"]


# ---------------------------------------------------------------------------
# axes / image / collection / colorbar 零散 setter
# ---------------------------------------------------------------------------
def _mk_set_invert(which: str):
    def s(a: Axes, v) -> None:
        cur = a.xaxis_inverted() if which == "x" else a.yaxis_inverted()
        if bool(v) != bool(cur):
            (a.invert_xaxis if which == "x" else a.invert_yaxis)()

    return s


def _set_aspect(a: Axes, v) -> None:
    v = str(v)
    a.set_aspect(v if v in ("auto", "equal") else float(v))
    # matplotlib 把 "equal" 存成 1.0，`get_aspect()` 再也分不出「等比例」与「自定义 1」：记下
    # 这一次是不是 equal，manifest 的显示值靠它（`aspect_text`）。撤销走 getter 回的数字，记号随之清掉
    if v == "equal":
        a.__dict__["_mm_aspect_equal"] = True
    else:
        a.__dict__.pop("_mm_aspect_equal", None)


def aspect_text(a: Axes) -> str:
    """`aspect` 字段的显示值：要能原样喂回 `_set_aspect`，且与前端 `AspectControl` 的三档对得上。

    写进 "equal" 就读回 "equal"（#2005：以前读回 "1.0"，控件从「等比例」跳成「自定义 1.0」）。
    其余照旧——脚本原样里的 equal 与 `set_aspect(1)` 本来就分不开，不在这里猜，基线一个字节不动；
    用户选「自定义」起点 1 也照旧是数字，数字框不会被收成「等比例」。"""
    aspect = a.get_aspect()
    if isinstance(aspect, str):
        return aspect
    if a.__dict__.get("_mm_aspect_equal") and float(aspect) == 1.0:
        return "equal"
    return str(round(float(aspect), 3))


def _set_image_origin(im: AxesImage, v) -> None:
    im.origin = str(v)
    im.stale = True


def on_axes3d(artist) -> bool:
    """这个 artist 住在 3D 轴上。**唯一出处**——manifest 的 3D 分支（zorder / 面状代理 / 取色）
    与 handler 的 3D 分支问的是同一件事（ADR 0135）。"""
    return getattr(getattr(artist, "axes", None), "name", "") == "3d"


def collection_sizes(coll):
    """Collection 的标记大小（pt²）**按脚本给的顺序**。

    `Path3DCollection.do_3d_projection` 每帧把 `_sizes` 重排成深度序（多于一个值时），所以 `get_sizes()`
    读到的是上一帧的排序、不是脚本的顺序：拿它当「脚本原样」撤销，逐点大小会被打乱。mplot3d 为此另存
    了一份 `_sizes3d`（`set_sizes` 在 draw 之外都会更新它），读它。2D 与不带这份缓存的一律走
    `get_sizes()`。manifest 的字段值与 handler 的 getter 共用这一个函数。"""
    if isinstance(coll, art3d.Path3DCollection):
        return np.array(coll._sizes3d, dtype=float).ravel()  # noqa: SLF001
    return coll.get_sizes().copy()


def collection_linewidths(coll):
    """同 `collection_sizes`：`Path3DCollection` 的 `_linewidths` 每帧被重排，脚本顺序在 `_linewidths3d`。"""
    if isinstance(coll, art3d.Path3DCollection):
        return np.array(coll._linewidths3d, dtype=float).ravel()  # noqa: SLF001
    return coll.get_linewidths().copy()


def _refresh_mapped_colors(coll) -> None:
    """映射中的集合先让色图把颜色算出来（`update_scalarmappable`，draw 里同一句）。

    `Axes3D.draw` 不画**隐藏**的集合，隐藏期间 `set_cmap` 改了、`_facecolors` 还停在上一次画它时的映射色，
    边色是 `'face'` 时读到的面色就是过期的——热态（隐藏前换过色图）与冷启动读出两个颜色。"""
    if getattr(coll, "_A", None) is not None:
        coll.update_scalarmappable()


def collection_face_rgba(coll):
    """面色数组，**脚本的顺序、没有深度着色**。

    3D 集合的 `get_facecolor()` 返回的是按深度排好序、再乘过深度 alpha（`depthshade`）的数组，
    `[0]` 随视角变；读 `Collection.get_facecolor` 拿到的是未排序的原始 `_facecolors`。
    2D 集合原样走 `get_facecolor()`。"""
    if isinstance(coll, (art3d.Path3DCollection, art3d.Poly3DCollection)):
        _refresh_mapped_colors(coll)
        return Collection.get_facecolor(coll)
    return coll.get_facecolor()


def collection_edge_rgba(coll):
    """边色数组，口径同 `collection_face_rgba`（边色是 `'face'` 时跟着面色走）。"""
    if isinstance(coll, (art3d.Path3DCollection, art3d.Poly3DCollection)):
        _refresh_mapped_colors(coll)
        if isinstance(coll._edgecolors, str) and coll._edgecolors == "face":  # noqa: SLF001
            return collection_face_rgba(coll)
        return np.asarray(coll._edgecolors)  # noqa: SLF001
    return coll.get_edgecolor()


def _set_member_cmap(a, v, state) -> None:
    """色阶组里**任一成员**改色图 = 整组改（ADR 0135 修订，用户裁决 2026-10-18）。

    组 = 与它共用同一份 norm 对象的全部已登记 mappable（`colorbarmodel.scale_siblings`）；
    登记不了的独立 `ScalarMappable` 色条在 `_sync_standalone_colorbars` 里跟上。写的是
    各成员自己的 `set_cmap`（cmap 是各拿各的引用，共用 norm 不会让它们自动一起换）。
    vmin / vmax 本来就经共用的 norm 联动，不在这里。"""
    colorbarmodel.set_member_cmap(a, v)
    for sib in colorbarmodel.scale_siblings(state, a):
        colorbarmodel.set_member_cmap(sib, v)


_set_member_cmap._needs_state = True  # noqa: SLF001


def _restore_member_cmap(a, orig, state) -> None:
    """撤销：自己放回自己的原样；**被这次广播带着变、却没有自己 override 的兄弟**也放回各自的原样
    （原样由别名组在动手之前代采，`alias_seeded`）。兄弟若有自己的 override，轮到它时它自己还原
    （或随脏组重放），这里不碰——否则会把别人的编辑踩掉。"""
    a.set_cmap(orig)
    for el in state.elements:
        sib = el["artist"]
        key = (el["gid"], "cmap")
        if (
            sib in colorbarmodel.scale_siblings(state, a)
            and key in state.originals
            and key not in state.applied
        ):
            sib.set_cmap(state.originals[key])


_restore_member_cmap._needs_state = True  # noqa: SLF001


def _standalone_sm_of(state, gid):
    """这个 gid 若是独立 `ScalarMappable` 的色条，返回那个 mappable（带 `_mm_orig_cmap` 的）。"""
    p = state.index.get(gid)
    if not isinstance(p, ColorbarProxy):
        return None
    sm = p.cb.mappable
    if isinstance(sm, Artist) or not hasattr(sm, "_mm_orig_cmap"):
        return None
    return sm


def _sync_standalone_colorbars(state, *, record_only: bool = False) -> None:
    """独立 `ScalarMappable` 的色条跟着它所在的色阶组走。

    它不是 Artist、没有 gid，成员改色图时 `_set_member_cmap` 够不着它。规矩只有一条：组里**有任何
    一条 cmap override 在生效**时，它的色图 = 组里已登记成员此刻的色图（成员已按文档序「后者胜」
    落定，见 `ALIAS_GROUPS`）；一条都没有时放回脚本原样（首次应用前记在 `_mm_orig_cmap` 上）。
    `record_only` 只记原样，在这一轮任何 setter 动手之前调。"""
    for el in state.elements:
        p = el["artist"]
        if not isinstance(p, ColorbarProxy):
            continue
        sm = p.cb.mappable
        if isinstance(sm, Artist) or not hasattr(sm, "set_cmap"):
            continue
        if not hasattr(sm, "_mm_orig_cmap"):
            sm._mm_orig_cmap = sm.get_cmap()  # noqa: SLF001
        if record_only:
            continue
        norm = getattr(sm, "norm", None)
        members = [
            e
            for e in state.elements
            if norm is not None
            and not isinstance(e["artist"], ColorbarProxy)
            and getattr(e["artist"], "norm", None) is norm
            and state.has_handler(e["artist"], "cmap")
        ]
        gids = {e["gid"] for e in members} | {
            c_el["gid"]
            for c_el in state.elements
            if isinstance(c_el["artist"], ColorbarProxy)
            and getattr(c_el["artist"].cb.mappable, "norm", None) is norm
        }
        if not any((g, "cmap") in state.applied for g in gids):
            sm.set_cmap(sm._mm_orig_cmap)  # noqa: SLF001
            # 回到脚本原样就丢掉这份缓存：它只在有 override 作用时才有意义。native 屏障放行时的
            # `apply(state, [])` 正好走到这里，下一个屏障再碰它时采到的才是脚本**此刻**的色图——
            # 留着的话，脚本在两个屏障之间换的色图会在清掉编辑时被换回旧值（#1159 评审）
            del sm._mm_orig_cmap  # noqa: SLF001
        elif members:
            sm.set_cmap(members[0]["artist"].get_cmap())
        # 组里只有几条独立色条（没有已登记图元）：色图已由 `_set_cb_cmap` 按文档序写到组里每条色条上，
        # 最后一条生效的就是终值，这里不用再动（#1159 评审）


def _set_collection_sizes(coll, v) -> None:
    if setter := getattr(coll, "_tavotto_set_bound_area", None):
        setter(v)
        return
    if isinstance(v, dict):
        # `{"scale": s}`：整组同乘一个倍数，点与点的大小关系（常常就是数据）不变。总是从脚本原样算，重复应用不累乘
        if not hasattr(coll, "_mm_orig_sizes"):
            coll._mm_orig_sizes = collection_sizes(coll)  # noqa: SLF001
        coll.set_sizes(coll._mm_orig_sizes * float(v["scale"]))  # noqa: SLF001
        return
    if isinstance(v, (int, float)):
        if not hasattr(coll, "_mm_orig_sizes"):
            coll._mm_orig_sizes = collection_sizes(coll)  # noqa: SLF001
        coll.set_sizes([float(v)])
        return
    coll.set_sizes(v)  # 撤销：放回脚本原样，缓存一并作废
    if hasattr(coll, "_mm_orig_sizes"):
        del coll._mm_orig_sizes  # noqa: SLF001


def _set_scatter_marker(coll, v) -> None:
    """换散点 marker：PathCollection 的路径可以整体替换（并非烘焙死）。
    首次修改前缓存原始路径列表；选 "original" 放回原样。"""
    if not hasattr(coll, "_mm_orig_paths"):
        coll._mm_orig_paths = list(coll.get_paths())  # noqa: SLF001
    v = str(v)
    if v in ("original", ""):
        coll.set_paths(coll._mm_orig_paths)  # noqa: SLF001
        coll._mm_marker = None  # noqa: SLF001
        return
    ms = MarkerStyle(v)
    coll.set_paths([ms.get_path().transformed(ms.get_transform())])
    coll._mm_marker = v  # noqa: SLF001


def _restore_scatter_marker(coll, orig) -> None:
    coll.set_paths(list(orig))
    coll._mm_marker = None  # noqa: SLF001


def _set_collection_lw(coll, v) -> None:
    coll.set_linewidth(float(v) if isinstance(v, (int, float)) else v)
    _heal_zero_dashes(coll)


def _heal_zero_dashes(coll) -> None:
    """线宽为 0 的集合上，虚线按线宽缩放成全 0，矢量后端的 `set_dashes` 当场抛 ValueError。

    `Collection._bcast_lwls` 把 dash 乘以线宽：`linewidth=0` + `linestyle="--"` 得到 `(0, (0, 0))`。
    Agg 的 C++ 路径不检查，**SVG / PDF 的 `draw_path_collection` 走 `gc.set_dashes`，
    "At least one value in the dash list must be positive"**——预览 SVG 画不出来，整张图的渲染失败。
    必须有花纹 + 边色 + 虚线 + 线宽 0 才触发（plain mpl 里 2D 的 `fill_between` 与 3D 曲面逐位同样复现），
    但 3D 曲面惯用 `linewidth=0`，用户在检查器里先选虚线、再调线宽就会踩到。

    线宽 0 时那条边本来就不画，虚线没有可见效果：把缩放成全 0 的 dash 退成实线。`_us_linestyles`
    （未缩放规格）原样保留，线宽再设回正数时 matplotlib 自己重新缩放，撤销回的还是脚本原样。"""
    ls = getattr(coll, "_linestyles", None)
    if not ls:
        return
    healed = [
        (0, None)
        if seq is not None and len(seq) and not any(float(x) > 0 for x in seq)
        else (off, seq)
        for off, seq in ls
    ]
    if any(a is not b and a != b for a, b in zip(healed, ls)):
        coll._linestyles = healed  # noqa: SLF001
        coll.stale = True


def _heal_zero_dash_strokes(fig) -> None:
    """`_heal_zero_dashes` 的 Line2D / Patch 版：matplotlib ≤3.10 里，这两类线宽 0 + 虚线在
    任何后端（含 Agg）画图都抛同一个 ValueError。

    整图扫而不是挂在各个 setter 上：网格线（`tick_params`）、图例示意线、bbox / 箭头色块、组级键
    落到的对象太多。只改缩放后的 `_dash_pattern`，`_unscaled_dash_pattern` 与 `get_linestyle()`
    原样，线宽调回正数时 `set_linewidth` 自己重新缩放。`findobj` 不进 `Text` 的 bbox 与标注箭头，
    所以单独取。"""
    for artist in fig.findobj(lambda a: isinstance(a, (Line2D, Patch, Text))):
        if isinstance(artist, Text):
            strokes = (artist.get_bbox_patch(), getattr(artist, "arrow_patch", None))
        else:
            strokes = (artist,)
        for stroke in strokes:
            seq = getattr(stroke, "_dash_pattern", (0, None))[1]
            if seq is not None and len(seq) and not any(x > 0 for x in seq):
                stroke._dash_pattern = (0, None)  # noqa: SLF001
                stroke.stale = True


def _set_linestyle(a, v) -> None:
    """线型 setter，**两种输入都要吃**。

    用户发来的是名字（"--"），还原路径放回来的却是 matplotlib 自己的 dash
    规格——Collection 的 `get_linestyle()` 回的是 `[(0.0, None)]`，Patch 上
    也可能是 `(offset, seq)`。无脑 `str(v)` 把它 stringify 成
    `"[(np.float64(0.0), None)]"`，`set_linestyle` 当场抛 ValueError：
    **用户按了撤销，线型回不去，而且只在改过线型的元素上发作**。
    """
    a.set_linestyle(v if isinstance(v, (list, tuple)) else str(v))


#: 四种命名线型的**未缩放** dash 规格（`Collection._us_linestyles` 的形状）。
#: 用来把当前线型反查成界面上那个枚举名。数值取自 matplotlib 自己的
#: `_get_dash_pattern`，两个版本（3.8.4 / 3.11.1）实测一致。
_LC_DASHES = {
    (): "-",
    (3.7, 1.6): "--",
    (6.4, 1.6, 1.0, 1.6): "-.",
    (1.0, 1.65): ":",
}


def _linecoll_linestyle_name(coll) -> str:
    """LineCollection 当前线型 → 枚举名；认不出的按实线占位。

    与 `_linestyle_name`（Line2D 那条）同一个产品约定：自定义 dash 显示成
    实线占位，用户改了才覆盖。反查用的是**未缩放**规格——`get_linestyle()`
    回的是按线宽缩放过的那份，同一个 "--" 在 lw=1.5 与 lw=3 下数值不同，
    拿它当键必然认不出来。
    """
    us = getattr(coll, "_us_linestyles", None)  # noqa: SLF001 — 见 _get_linecoll_ls
    if not us:
        return "-"
    _offset, seq = us[0]
    return _LC_DASHES.get(tuple(seq) if seq else (), "-")


def _get_line_ls(ln):
    """`Line2D` 的线型，**可回灌**：自定义虚线回未按线宽缩放的 `(offset, seq)`，其余回名字。

    `get_linestyle()` 对任何自定义虚线都只回 `'--'`，拿它当原样，撤销后脚本的虚线就成了标准虚线
    （与 `_get_linecoll_ls` 同一个坑）。标准 `'--'` 的节奏从同一份 rc 下新建的线上读，不照抄数字。"""
    name = ln.get_linestyle()
    pattern = getattr(ln, "_unscaled_dash_pattern", None)
    if name != "--" or pattern is None or pattern[1] is None:
        return name
    # 脚本给 NumPy 数组时（`ls=(0, np.array([5, 1]))`）序列原样留在线上，直接 `==` 是逐元素比较
    spec = pattern[0], tuple(pattern[1])
    default = getattr(Line2D([], [], linestyle="--"), "_unscaled_dash_pattern", None)
    if default is not None and spec == (default[0], tuple(default[1])):
        return name
    return spec


def _get_linecoll_ls(coll):
    """线型的**可回灌**表示：未缩放规格 `_us_linestyles`。

    **不能用 `get_linestyle()`**：它回的是按线宽缩放之后的 dash 序列，
    而 `set_linestyle()` 会把喂进去的值再缩放一遍。实测（两个 matplotlib
    版本都一样）：`--` 在 lw=1.5 下是 `[(0.0, [5.55, 2.4])]`，把这个值原样
    回灌得到 `[(0.0, [8.325, 3.6])]`——**撤销之后线型不是原来那条**，而且
    每撤销一次就再放大一次。`_us_linestyles` 是 matplotlib 自己为这件事保留
    的未缩放副本，回灌它得到逐位相同的结果（有实测用例看护）。

    私有属性不在时退回 `get_linestyle()`：那时至少不会崩，代价是自定义
    dash 的还原会有缩放偏差——总比整个属性不可用好。

    ## 这是正确性，不是显示精度——别把它当优化删掉

    `overrides` 是**全量列表**语义：撤销 = 用空列表全量重放，而重放必须落回
    脚本原样。这里回不去的话，**没有任何下游门禁拦得住**——实测过，不是推的：

    * 写回事务的 `app._compare_manifests` **只比几何**（bbox / anchor /
      size_mm，它自己的 docstring 写着）。dash 变了不动任何包围盒：同一张图
      上人为制造这个偏差之后，它比过 19 个元素、报 **0 处分歧**。所以写回
      **不会**回 409 `replay_divergence`，坏状态直接写进用户的原件。
    * 四路等价性矩阵那三条腿用的是同一个比较器，同样看不见。
    * `apply` 也不会报 warning：setter 没抛，它就是成功。

    更难查的是它**同时把界面也带偏**：双重缩放之后的 dash 在
    `_LC_DASHES` 里查不到，`_linecoll_linestyle_name` 退回实线占位——检查器
    显示「实线」，画面上却是一条比原来更疏的虚线。**界面说的和画出来的不是
    一回事**，而这正是这套东西最不能接受的一种失败。

    而且它是复利的：每撤销一次再放大一次，每次 ×1.5
    （实测 5.55 → 8.325 → 12.488 → 18.731）。

    浏览器 playground 走的是**同一份 `overrides.apply`**（`browser.py` 平铺
    import 的就是这个模块），所以 /try 里一模一样地发作。
    """
    us = getattr(coll, "_us_linestyles", None)  # noqa: SLF001
    return list(us) if us else coll.get_linestyle()


def _set_linecoll_ls(coll, v) -> None:
    """线型：吃枚举名（用户改的）或未缩放规格（还原时喂回来的那份）。

    两种形状都要认——`originals` 里存的正是 `_get_linecoll_ls` 回的那份。
    """
    coll.set_linestyle(v)
    _heal_zero_dashes(coll)


class PinnedTightLayoutEngine(TightLayoutEngine):
    """持久 tight 布局下把「用户摆过的子图」钉住，其余照旧自动排版（issue #162）。

    ## 为什么要有它

    Tavotto 落 `axes.position` override 的方式是 `ax.set_position(v)`。图上挂着
    **持久的** `TightLayoutEngine` 时（`plt.subplots(layout="tight")` /
    `tight_layout=True`），它会在紧随其后的那次绘制里把位置整个算回去——文档里
    记着 override、画面上什么都没发生。#140 的处理是**不宣称这条能力**（界面
    置灰 + reason），silent wrong 是没了，但这么写图的用户从此拖不动子图、
    不能多选对齐、不能改 mm 宽高、不能成组缩放。这个类是把能力拿回来的那一步。

    ## 三条路各自的实测结论（3.9.4 / 3.10.8 / 3.11.1，三版一致）

    | 做法 | 结论 |
    |---|---|
    | `ax.set_in_layout(False)` | **无效**，挡不住 TightLayoutEngine |
    | 应用前 `fig.set_layout_engine("none")` | 能 work，但同时关掉这张图对**其它**元素的自动排版，副作用面比现状更糟 |
    | 自定义引擎（本类） | 成立，见下面的量法 |

    ## 关键在于「什么时候盖回去」，不只是「盖不盖」

    最直觉的写法——`super().execute(fig)` 之后把 pin 过的位置盖回去——**是错
    的**，而且错得不显眼：它算得出正确的画面，却让「热态所见 == 重开后重放
    出来的」当场破掉。原因在 `matplotlib._tight_layout.get_tight_layout_figure`
    里：它拿 `ss.get_position(fig)`（**gridspec 该给这个格子的位置**）当 ax_bbox，
    却拿 axes **当前**的 tight bbox 当 tight_bbox，两者相减得到边距。被 pin 的
    轴一旦离开自己的格子，这个差就不再是「装饰物探出去多少」，于是每次 draw
    都算出一组新的边距——实测 10 次 draw 都没收敛，而且「先画两次再 pin」与
    「一次性 pin 再画」收敛到**不同**的结果（三版一致）。写回自检只比几何，
    这种分歧正好落在它量得到的那一维上：409，或者更坏——用户所见与写进文件的
    不是一张图。

    所以这里的顺序是：**先把被 pin 的轴放回 gridspec 该给它的格子 → 让 tight
    照常算 → 再盖回 pin**。tight 的输入于是与「一条 override 都没有」时逐位
    相同，实测结果也逐位相同（`others_match_native` 在 10 次 draw 上全 True，
    三版一致）：

    * 被 pin 的轴每一次 draw 都精确落在请求的位置上（与 draw 次数无关）；
    * **没被 pin 的轴一动不动**——「我拖了 A，B 不该跟着跳」；
    * 热态（逐步 pin）与重放（一次性 pin）在同一 draw 序号上逐位相同；
    * pin 表为空时，像素与位置与原生 `TightLayoutEngine` **逐字节相同**——
      所以在 `instrument()` 里无条件换上它不改变任何没被编辑过的图。

    ## 为什么是 TightLayoutEngine 的子类

    `_adjust_compatible` / `_colorbar_gridspec` 直接继承（`fig.colorbar` 靠
    后者决定怎么抠空间，`fig.subplots_adjust` 靠前者决定要不要执行），
    `set()` / `get()` 的 pad/h_pad/w_pad/rect 也照旧。代价是 `isinstance(...,
    TightLayoutEngine)` 对它为真——**判据必须自己排除掉它**，见
    `figure_layout_engine_eats_position`。
    """

    #: 与 `TightLayoutEngine` 相同；写出来是因为它们决定 `fig.colorbar` 与
    #: `fig.subplots_adjust` 的行为，继承来的默认值不该靠读父类才知道。
    _adjust_compatible = True
    _colorbar_gridspec = True

    #: 在 `super().__init__()` 跑完之前 `set()` 就会被调用一次，那时还没有 inner。
    _inner = None

    def __init__(self, inner):
        """`inner` 是被接管的那个引擎**实例本身**，不是它的参数。

        **不用 `PinnedTightLayoutEngine(**inner.get())` 重建**：用户脚本可以挂一个
        自己的 `TightLayoutEngine` 子类（`isinstance` 判据同样选中它），重建会把它
        重写过的 `execute()` 与全部子类状态**静默丢掉**，把每一个没被 pin 的轴的
        落位一起改掉；而子类的 `get()` 多回一个键时，重建会当场 TypeError、这条编辑
        直接失败。包住原件再委派，两种都不会发生（Codex 在 PR #262 上指出）。
        """
        super().__init__()
        self._inner = inner
        # 这两个决定 `fig.colorbar` 怎么抠空间、`fig.subplots_adjust` 要不要执行。
        # **跟着被接管的那个走**，不是照抄 TightLayoutEngine 的类属性——自定义子类
        # 可以改它们。
        self._adjust_compatible = inner.adjust_compatible
        self._colorbar_gridspec = inner.colorbar_gridspec
        #: axes → figure 分数坐标 (x0, y0, w, h)。弱引用：被 pin 的轴
        #: `ax.remove()` 掉之后不该被这张表续命。
        self._pinned: "weakref.WeakKeyDictionary" = weakref.WeakKeyDictionary()

    def set(self, *, pad=None, w_pad=None, h_pad=None, rect=None) -> None:
        """pad / h_pad / w_pad / rect 归被接管的那个引擎管。

        **签名必须与 `TightLayoutEngine.set` 逐字相同**：上游那份的实现是
        `for td in self.set.__kwdefaults__`，而 `self.set` 解析到的是**这里这个
        override**。写成 `**kwargs` 的话 `__kwdefaults__` 是 None，第一次建引擎就
        `TypeError: 'NoneType' object is not iterable`（实测）。
        """
        if self._inner is None:  # super().__init__() 期间：还没有 inner
            super().set(pad=pad, w_pad=w_pad, h_pad=h_pad, rect=rect)
        else:
            self._inner.set(pad=pad, w_pad=w_pad, h_pad=h_pad, rect=rect)

    def get(self) -> dict:
        return self._inner.get() if self._inner is not None else super().get()

    def pin(self, ax, bounds) -> None:
        """这个 axes 的位置由用户说了算，tight 不许再算它。"""
        self._pinned[ax] = tuple(float(v) for v in bounds)

    def unpin(self, ax) -> None:
        """撤销一条 position override：把这个 axes 还给 tight。"""
        self._pinned.pop(ax, None)

    def is_pinned(self, ax) -> bool:
        return ax in self._pinned

    def _live_pins(self) -> list:
        """还挂在图上的 pin。`ax.remove()` 过的轴留在弱引用表里也没用了。"""
        return [(ax, b) for ax, b in self._pinned.items() if ax.get_figure() is not None]

    def execute(self, fig) -> None:
        live = self._live_pins()
        # 1) 放回格子：tight 的输入必须与「没有任何 override」时一样，否则它
        #    算出来的边距会随 pin 的位置漂（见类注释）。没有 SubplotSpec 的轴
        #    （`fig.add_axes`）本来就不参与 tight 计算，跳过。
        for ax, _bounds in live:
            get_ss = getattr(ax, "get_subplotspec", None)
            ss = get_ss() if get_ss is not None else None
            if ss is not None:
                ax.set_position(ss.get_position(fig))
        # 2) 让被接管的那个引擎照常算它自己那份。**调 `inner.execute` 而不是
        #    `super().execute`**：原件可能是用户自己的 `TightLayoutEngine` 子类，
        #    它重写过的排版必须原样跑（见 `__init__`）。
        self._inner.execute(fig)
        # 3) 再把用户摆过的位置盖回去——这一步必须在最后：`subplots_adjust`
        #    会把每一个有 SubplotSpec 的轴按格子重新落位。
        for ax, bounds in live:
            ax.set_position(list(bounds))


def pinnable_layout_engine(fig):
    """这张图上装着的 Tavotto 可钉引擎（没有就 None）。"""
    try:
        engine = fig.get_layout_engine()
    except Exception:
        return None
    return engine if isinstance(engine, PinnedTightLayoutEngine) else None


def ensure_pinnable_layout_engine(fig):
    """持久 tight 引擎 → 换成可钉的那一版。已经换过 / 用不上则原样返回。

    **热态与重放必须在同一时刻做这一步**，否则「所见 == 所写 == 重开后重放出来
    的」当场破掉：换引擎会改变没被 pin 的轴的落位收敛过程，只在一侧做就等于两侧
    跑的是两套布局。做到这一点的办法不是「两边各调一次」，而是**只有一个调用点**
    ——`_set_axes_position`。它是热态与重放**共用的同一条代码路径**：两侧都在
    `overrides.apply()` 里、在同一个规范顺序档位上、在这张图的第一条 position
    override 落下的那一刻走到它。

    曾经在 `manifest.instrument()` 里也调过一次（想让 manifest 建好之前就换掉）。
    变异反证证明那一次是**杀不死的**：把它删掉，整套用例全绿——因为 setter 这条
    路已经覆盖了同一件事。同一条保证实现两遍，坏掉一份另一份会替它兜住，于是两条
    变异一起存活。删掉之后 setter 那条变异当场变红。

    换上去是无条件的：pin 表为空时它与原生 `TightLayoutEngine` 逐字节相同
    （实测），所以没被编辑过的图不受任何影响。
    """
    if fig is None:
        return None
    if not figure_layout_engine_eats_position(fig):
        # 「换不换」只有 `figure_layout_engine_eats_position` 一份判据——这里**不**
        # 再写一次「是不是已经换过了」的早退。写两遍的话，其中一份坏掉时另一份
        # 会替它兜住，变异反证于是两条一起存活（实测：早退在时，把判据里排除自己
        # 子类那半段删掉，整套用例全绿）。
        return pinnable_layout_engine(fig)
    engine = PinnedTightLayoutEngine(fig.get_layout_engine())
    fig.set_layout_engine(engine)
    return engine


def figure_layout_engine_eats_position(fig) -> bool:
    """这张图的布局引擎会不会把 `set_position` 整个算回去？

    问的是「**还没被 Tavotto 接管**的持久 tight 引擎」——它现在只有一个消费者
    `ensure_pinnable_layout_engine`，回答的是「要不要换成可钉的那一版」。
    #140 时代它还兼着「要不要把 position 能力藏起来」，那一层已经由
    `PinnedTightLayoutEngine` 取代（issue #162）。

    三个版本上逐个量过（3.9.4 / 3.10.8 / 3.11.1，结果完全一致）：

    | 建图方式 | layout engine | set_position 之后再 draw |
    |---|---|---|
    | `plt.subplots()` | None | 保住 ✅ |
    | `fig.tight_layout()` 调一次 | PlaceHolderLayoutEngine | 保住 ✅ |
    | `plt.subplots(layout='tight')` | TightLayoutEngine | **被吃掉** ❌ |
    | `plt.subplots(tight_layout=True)` | TightLayoutEngine | **被吃掉** ❌ |
    | `layout='constrained'` / `constrained_layout=True` | ConstrainedLayoutEngine | 保住 ✅ |
    | `layout='compressed'` | ConstrainedLayoutEngine | 保住 ✅ |

    两条实测结论值得记下来：**constrained 不受影响**（曾被与 tight 并列写进
    #137 的剩余风险，那一半是错的）；**最常见的 `fig.tight_layout()` 调用也不
    受影响**——它执行完会把引擎换成 `PlaceHolderLayoutEngine`。中招的只有
    「把 tight 设成常驻引擎」这一种写法。

    还量了一条否定结论：`ax.set_in_layout(False)` **挡不住** TightLayoutEngine
    （三个版本上都不行），所以救不回来的不是它——救回来的是自定义引擎。

    判据用 `isinstance` 而不是类名字符串：`PlaceHolderLayoutEngine` 与
    `ConstrainedLayoutEngine` 都**不是** `TightLayoutEngine` 的子类（实测
    `issubclass` 为 False），所以 isinstance 不会误伤它们。**但
    `PinnedTightLayoutEngine` 是**，所以它必须被显式排除——不排除的话
    `ensure_pinnable_layout_engine` 会在每次调用时再换一次引擎，把上一版的
    pin 表连同用户摆过的每一个位置一起丢掉。
    """
    try:
        engine = fig.get_layout_engine()
        return isinstance(engine, TightLayoutEngine) and not isinstance(
            engine, PinnedTightLayoutEngine
        )
    except Exception:
        return False


def _set_axes_position(a, v) -> None:
    """落 `axes.position`——持久 tight 布局下顺手把这个 axes 钉住。

    这是 `ensure_pinnable_layout_engine` 的**第二个消费点**。`instrument()`
    那边已经在建 manifest 之前把引擎换成可钉的那一版了，但「instrument 换过」
    挡不住两种来路：一份 1.0 之前存下的旧文档，以及一个直接调 API / MCP 的
    调用——它们可能落在一个没走过 instrument 的 FigState 上。共用同一份实现
    是有意的（见 CLAUDE.md「共享判据修一处不算修完」）。

    引擎装不上（不是持久 tight 的图）时 `engine` 为 None，那正是**绝大多数**
    图的情形：位置照旧只靠 `set_position`，没有任何东西会算回去。

    **撤销那条路不走这里**（`_RESTORE` 里另有一条）：还原不只是把数字写回去,
    还要把这个 axes 还给 tight，否则撤销之后它会被钉在「脚本原样」那个数上，
    再也不跟着字号 / 标签变化重排——那是一个不声不响的语义降级。
    """
    # 值是图幅（frame，ADR 0098）里的分数——manifest 报的、前端写的都是它；落到 matplotlib
    # 之前换成 figsize 的分数（没有 frame 时原样）。还原走 `_restore_axes_position`，那边
    # 拿的是 getter 记下的 figsize 原值，不经这道换算。
    frame_rect = _drag_value(v, 4)
    bounds = pathgeom.axes_rect_to_figsize(a.get_figure(), frame_rect)
    # **顺序是这条函数的不变式**：可能失败的那一步（`set_position` 会对长度不是 4 的
    # bounds 抛 TypeError）必须排在**不可逆**的几步（换引擎、落 pin、解开色条轴的
    # 长宽比）之前。
    #
    # 反过来写会烧掉一张图：pin 已经落下而 setter 抛了异常，于是 `apply` 把它收成一条
    # warning、**不记进 `state.applied`**；后续任何一次全量列表里都没有这个 key，
    # 还原那条路（`_RESTORE`）就永远不会跑，也就永远不会 `unpin`。坏 bounds 从此留在
    # 引擎里，而 `Figure.draw` 只吞 `ValueError`——`Bbox.from_bounds()` 抛的是
    # **TypeError**，它会一路冒出去：**这张图再也画不出来，且撤销不回来**
    # （三个版本实测一致）。
    #
    # 这与 #190 那一族是同一句话：不可逆的那一步排在了可能失败的那一步之前。
    # 校验长度只挡得住这一种坏输入，换顺序挡得住 `set_position` 的**每一种**失败。
    in_layout = a.get_in_layout()
    a.set_position(bounds)
    # `set_position` 顺手把这个轴踢出布局（matplotlib：「外部调用的不参与排版」）。脚本
    # 原样记在 artist 上，撤销时还回去——否则 constrained 图上拖一下子图再撤销，它从此
    # 不参与排版，整张图与重开后重放出来的差 0.3 mm（ADR 0100 排查实测）
    a.__dict__.setdefault("_mm_in_layout0", in_layout)
    _release_axes_locator(a)
    fig = getattr(a, "get_figure", lambda: None)()
    engine = ensure_pinnable_layout_engine(fig)
    if engine is not None:
        engine.pin(a, bounds)
    colorbarmodel._cb_release_aspect(a)
    if fig is not None and isinstance(
        pathgeom.root_figure(fig).get_layout_engine(), ConstrainedLayoutEngine
    ):
        # constrained 图：`set_position` 把这个轴踢出了排版，于是整张图按「少了一个子图」
        # 重排——拖 A、B 跳（ADR 0100 排查实测 7.8 mm）；色条轴则被 `reposition_colorbar`
        # 按网格拽回去、长宽比按成 0 当场抛。与持久 tight 的 `PinnedTightLayoutEngine`
        # 同一个思路：排版时放回布局、排完再钉回写下的位置（挂在文字那张 pin 表上）
        # pin 记的是**根图幅**里的值，排完再换算：SubFigure 的框也是 constrained 排出来的，
        # 按排版之前的子图幅换算的 bounds 落下去会跟着子图幅一起偏（ADR 0100 修订 2026-11-13）
        _text_pins(fig)[a] = (tuple(frame_rect), None)
        _ensure_text_pin_hook(fig)


def _release_axes_locator(a) -> None:
    """落位由定位器（axes locator）每次 draw 重算的轴：把定位器摘下来，位置才钉得住。

    插图（`ax.inset_axes`）、`mpl_toolkits` 的 `inset_axes`、`make_axes_locatable` /
    `ImageGrid` 分出来的轴都靠定位器落位——`set_position` 之后 draw 一次就被算回去：
    拖了、画面也跟手了、松手弹回原处，而且什么都不说（ADR 0100 排查：误差 2–4 mm，
    正好是整段位移）。摘下来之后这个轴的落位就是写下的 figure 分数，与拖过的文字、
    锚定框同一语义；原定位器记在 artist 上，撤销时放回去（`_restore_axes_position`）。

    色条轴的 `_ColorbarAxesLocator` 不摘：它负责 extend 三角与长宽比，自己在
    `_orig_locator` 缺席时就按 `get_position(original=True)` 落位——摘的是它包着的那个
    原定位器（插图里的色条、`append_axes` 出来的色条）。
    """
    loc = a.get_axes_locator()
    if loc is None:
        return
    if not hasattr(loc, "_orig_locator") and colorbarmodel._colorbar_of_axes(a) is not None:
        # 色条轴的定位器认不出内层（`_orig_locator` 是私有名，3.8.4–3.11.2 实测都在）：
        # 不摘——整个摘掉会连 extend 三角与长宽比一起丢。落位照旧只靠 set_position
        return
    if hasattr(loc, "_orig_locator"):
        if loc._orig_locator is None:  # noqa: SLF001
            return
        a.__dict__.setdefault("_mm_locator0", ("inner", loc._orig_locator))  # noqa: SLF001
        loc._orig_locator = None  # noqa: SLF001
    else:
        a.__dict__.setdefault("_mm_locator0", ("outer", loc))
        a.set_axes_locator(None)


def _restore_axes_position(a, orig) -> None:
    """撤销一条 position override：先把 axes 还给布局引擎，再写回脚本原样。

    `unpin` 不能省。position 的「脚本原样」在持久 tight 图上是一组**算出来的**
    数字，不是用户或脚本表过的态——留着 pin 就等于把那次计算的结果冻成了永久
    设置（见 CLAUDE.md「getter 必须回可回灌的形式」的同一族问题）。unpin 之后
    tight 会在下一次 draw 里重新算它，实测逐位回到「从没被 override 过」的位置。
    色条轴另有一件要还的：`_cb_release_aspect` 解开的长宽比（见那里）。
    """
    fig = getattr(a, "get_figure", lambda: None)()
    engine = pinnable_layout_engine(fig)
    if engine is not None:
        engine.unpin(a)
    if fig is not None:
        _text_pins(fig).pop(a, None)
    colorbarmodel._cb_restore_aspect(a)
    a.set_position([float(x) for x in orig])
    # 定位器与「参不参与排版」一并还回去（见 `_set_axes_position` / `_release_axes_locator`）
    kind, loc = a.__dict__.pop("_mm_locator0", (None, None))
    if kind == "outer":
        a.set_axes_locator(loc)
    elif kind == "inner":
        a.get_axes_locator()._orig_locator = loc  # noqa: SLF001
    if "_mm_in_layout0" in a.__dict__:
        a.set_in_layout(a.__dict__.pop("_mm_in_layout0"))


# ---------------------------------------------------------------------------
# 坐标轴 scale：选项必须与真实 handler 完全一致
# ---------------------------------------------------------------------------
#: 我们支持的刻度类型（按界面里的排列顺序）。真正出不出某一项，看当前
#: matplotlib 有没有注册它——列一个 `set_[xy]scale` 吃不下的假选项，
#: 用户点了只会得到一次渲染失败。
_SCALE_CHOICES = ("linear", "log", "symlog", "logit")


def scale_options(current: str, ax=None, which: str = "") -> list[str]:
    """`ax` / `which` 给了的话，再按**这根轴此刻的范围**筛一遍（见 `_logit_fits`）。"""
    import matplotlib.scale as mscale  # noqa: PLC0415 — worker 侧才有科学栈

    have = set(mscale.get_scale_names())
    opts = [s for s in _SCALE_CHOICES if s in have]
    if ax is not None and str(current) != "logit" and not _logit_fits(ax, which):
        opts = [s for s in opts if s != "logit"]
    return ([str(current)] if str(current) not in opts else []) + opts


def _logit_fits(ax, which: str) -> bool:
    """这根轴换成 logit 之后**画得出来**吗。

    logit 只定义在 (0, 1) 上。范围越界时 matplotlib 不报在 `set_[xy]scale` 上，而是炸在下一次
    draw 的 `LogitLocator.tick_values`（`log10(1 - vmax)` 出 NaN / inf，`int()` 抛 ValueError /
    OverflowError）——一次渲染失败，不是一条 warning。实测（3.11）：`imshow` 的固定范围
    `-0.5..511.5`、自动缩放的折线 `-2..3` 都炸。两种情况看的范围不同：

    * 自动缩放开着：matplotlib 按 `limit_range_for_scale` 把**数据范围**夹进 (0, 1)，数据落在
      [0, 1] 里才夹得出一个正常区间；
    * 范围是定死的（脚本 `set_xlim`、`imshow`）：范围原样留着，两端都得严格落在 (0, 1) 里。
    """
    try:
        if getattr(ax, f"get_autoscale{which}_on")():
            lo, hi = getattr(ax.dataLim, f"interval{which}")
            return bool(0.0 <= min(lo, hi) and max(lo, hi) <= 1.0 and lo != hi)
        lo, hi = getattr(ax, f"get_{which}lim")()
        return bool(0.0 < min(lo, hi) and max(lo, hi) < 1.0)
    except Exception:  # noqa: BLE001 — 判不了就不给，宁可少一个选项也不给一次渲染失败
        return False


def _mk_scale_handlers(which: str):
    def get(ax: Axes) -> tickmodel.AxisScaleBaseline:
        return tickmodel.axis_scale_original(ax, which)

    def set_scale(ax: Axes, value) -> None:
        tickmodel.set_axis_scale(ax, which, str(value))
        # A declared numeric scale can have a fixed linear view through zero.
        # Ensure its new locator sees valid endpoints even while applying the
        # tick styles that precede an explicit range edit in the same replay.
        axis = getattr(ax, which + "axis")
        if value == "log" and getattr(axis, "_tavotto_scale_defaults", None):
            lo, hi = axis.get_view_interval()
            if min(lo, hi) <= 0:
                getattr(ax, f"set_{which}lim")(*_positive_log_range(ax, which, lo, hi))

    def restore(ax: Axes, original: tickmodel.AxisScaleBaseline) -> None:
        tickmodel.restore_axis_scale(ax, which, original)

    return (get, set_scale), restore


_X_SCALE, _RESTORE_X_SCALE = _mk_scale_handlers("x")
_Y_SCALE, _RESTORE_Y_SCALE = _mk_scale_handlers("y")


def legend_handle_props(h) -> tuple[str, ...]:
    """这一种示意线支持哪几条 handle_* prop（manifest 与 handler 共用）。

    色图**正在**决定颜色的 Collection 示意线（映射散点的图例）不给 `handle_color`
    ——`set_facecolor` 设得进去，下一次 draw `update_scalarmappable()` 原样
    覆盖回来，那是一个改了没反应的控件（判据与散点本体同一个：
    `color_mapping_is_live`）。
    """
    if isinstance(h, Line2D):
        return legendmodel.LEGEND_ENTRY_STYLE_PROPS
    if isinstance(h, Patch):
        return ("handle_color",)
    if isinstance(h, Collection):
        # 面 / 散点 / 线组的示意线只给颜色：它们的「线宽」是边宽，而边色
        # 默认与面同色（fill_between 的示意矩形），改了 0.5 pt 在像素上
        # 量不出——一个改了看不见的控件不如不摆
        return () if color_mapping_is_live(h) else ("handle_color",)
    return ()


# ---------------------------------------------------------------------------
# (artist 类别, prop) → (getter, setter)
# getter 返回原生值（仅用于恢复）；setter 接受请求值
# ---------------------------------------------------------------------------
def _cls_key(artist) -> str | None:
    if isinstance(artist, TickLabel):
        return "ticklabel"
    if isinstance(artist, TickSet):
        return "ticks"
    if isinstance(artist, SeriesGroup):
        return artist.kind  # "bar_series" | "errorbar"
    if isinstance(artist, ColorbarProxy):
        return "colorbar"
    if isinstance(artist, Figure):
        return "figure"
    if isinstance(artist, Text):
        # 图例项的文字带条目模型标记：它既是一段文字（全部 text handler 照用），
        # 又是一个「条目」（示意线样式 / 绑定 / 隐藏挂在它上面）。图例标题
        # 没有这个标记，仍是普通文字。
        return "legend_text" if getattr(artist, "_mm_legend_entry", None) else "text"
    if isinstance(artist, FancyArrowPatch):
        return "arrowpatch"
    if isinstance(artist, Line2D):
        return "line"
    if isinstance(artist, Legend):
        return "legend"
    # **`_AxesBase` 而不是 `Axes`**：`secondary_[xy]axis` 建出来的
    # `SecondaryAxis` 直接从 `_AxesBase` 派生，**不是 `Axes` 的子类**
    # （实测 mro = [SecondaryAxis, _AxesBase, Artist]）。只判 `Axes` 的话它
    # 拿不到任何容器级字段——visible / grid / spines 一个都出不来，而它的
    # 轴标签与刻度是独立元素、照常可编辑，于是界面上出现「这条轴的字能改、
    # 轴本身点了没反应」这种说不通的半吊子。
    # 私有基类是有意为之：matplotlib 没有公开的「Axes 类容器」抽象。
    # `test_secondary_axis_detection_still_works` 看着这条依赖。
    if isinstance(artist, _AxesBase):
        return "axes"
    if isinstance(artist, AxesImage):
        return "image"
    if isinstance(artist, Rectangle) and getattr(artist, "_mm_bar", False):
        return "bar"
    # Patch family：`ax.fill()` 的 Polygon、手搓的 PathPatch，以及 pie 的
    # Wedge、axhspan 的 Rectangle、Circle / Ellipse / Arc / FancyBboxPatch /
    # StepPatch，还有用户自己继承出来的子类——**按 family 认，不逐个列类名**。
    # 必须排在 FancyArrowPatch / bar 之后：它们也是 Patch，各有各的契约。
    if isinstance(artist, Patch):
        return "patch"
    # 线组：hlines / vlines 的参考线、stem 的竖线、eventplot 的事件线、
    # streamplot 的流线、violinplot 的极值线——全是 LineCollection（含它的
    # 子类 EventCollection）。**刻意不并进 `line`**：Line2D 的 getter 回标量、
    # LineCollection 回数组，setter 也各吃各的，硬合成一族迟早分叉。
    # 也**刻意不并进下面的 `collection`**：它对外的 prop 是 `color`，而
    # Collection 族给的是 facecolor / edgecolor——两套命名都已经发出去了。
    if is_linecoll_family(artist):
        return "linecoll"
    # Collection family：散点（PathCollection）与填充（PolyCollection）之外
    # 还有 QuadMesh / ContourSet / Quiver / Barbs…
    # **能改什么由 `collection_caps()` 按真实 getter 实况决定**，不按类名——
    # 所以这里一个 key 就够，manifest 那边再决定 advertise 哪几条。
    if isinstance(artist, Collection):
        return "collection"
    # 认不出来的 Artist：不是「不支持」，是「只支持得起两条」。
    # `_GENERIC_CAPS` 只给 visible / zorder——它们由 draw 的公共机制兑现，
    # 任何子类都逃不掉。别在这里加 alpha：那要靠每个 artist 自己在 draw 里读。
    if isinstance(artist, Artist):
        return "artist"
    return None


def _get_coll_edgecolor(coll):
    """边色的**可回灌**表示：`_original_edgecolor`，不是解析出来的 RGBA 数组。

    与 `_get_linecoll_ls` 是同一个坑的第三个入口——**getter 回的形状 ≠ setter
    吃的形状**，而这一次的代价不是「值不一样」，是**能力被永久杀掉**。

    matplotlib 判「边归不归 colormap 管」用的是 `_set_mappable_flags()`，
    而它只看两个原始值（实测读的就是这段源码）：

        if self._A is not None:
            if not _str_equal(self._original_facecolor, 'none'):
                self._face_is_mapped = True
            else:
                if self._original_edgecolor is None:      # <── 就是这一句
                    self._edge_is_mapped = True

    `set_edgecolor(c)` 把 `_original_edgecolor` 从 `None` 换成 `c`。**没有面的
    映射集合**（LineCollection、`contour`）的颜色正是走边这条通道，于是：

        改一次边色 → 撤销（回灌解析出来的 RGBA 数组）→ 像素**看着回去了**，
        `_original_edgecolor` 却再也不是 None → 这条元素的 colormap **永久失效**，
        之后改 cmap / vmin / vmax 一个像素都不动，而且不报错。

    实测（3.10.8，映射的 LineCollection）：改 cmap 单独跑动 3278 px；走一遍
    「改边色再撤销」之后，同一句 `set_cmap` 变成 **0 px**。撤销把像素还了，
    把能力吞了——界面上那三个色图控件从此是死的。

    回灌 `_original_edgecolor`（映射态下就是 `None`）能让 matplotlib 自己把
    标志位重新算对。有面的那些（pcolormesh / 映射散点）不受影响：它们的
    mapping 走 face 通道，边色本来就是用户的。
    """
    return getattr(coll, "_original_edgecolor", coll.get_edgecolor())


def _set_coll_color(coll, setter: str, v) -> None:
    """Collection 面色 / 边色的唯一 setter 入口：3D 曲面改完要按「原始设定 + 此刻 alpha」重建，
    不依赖它与 alpha 谁先谁后（`_canonical_poly3d_colors`）。2D 集合只改 RGB 时保留源颜色自带的
    逐元素 alpha（`_rgb_keeping_source_alpha`）；3D 集合原样透传。"""
    _remember_poly3d_native(coll)
    spec = _get_coll_facecolor(coll) if setter == "set_facecolor" else _get_coll_edgecolor(coll)
    getattr(coll, setter)(_rgb_keeping_source_alpha(coll, spec, v))
    _canonical_poly3d_colors(coll)


def _rgb_only(v) -> bool:
    """`v` 是不是一个**不带 alpha** 的单色：`'#rrggbb'` / `'#rgb'` / 颜色名 / `(r, g, b)`。

    `'#rrggbbaa'`、`(r, g, b, a)`、`(颜色, alpha)`、`'none'` 与任何数组都算用户**显式**给了透明度
    （或给了一整套逐元素颜色），原样交给 matplotlib。"""
    if isinstance(v, str):
        s = v.strip().lower()
        hex_alpha = s.startswith("#") and len(s) in (5, 9)
        return s != "none" and not hex_alpha and mcolors.is_color_like(s)
    return (
        isinstance(v, (tuple, list))
        and len(v) == 3
        and all(isinstance(c, numbers.Real) for c in v)
        and mcolors.is_color_like(tuple(v))
    )


def _rgb_keeping_source_alpha(coll, spec, v):
    """用户只换 RGB 时，把源颜色设定 `spec` 自带的逐元素 alpha 留下来。

    matplotlib 的 `set_color` / `set_facecolor` / `set_edgecolor` 是**整体替换**：
    `to_rgba_array('#d62728', self._alpha)` 在 `_alpha is None` 时把每一段都补成不透明。于是
    `LineCollection(segs, colors=[(r,g,b,.25),(r,g,b,.6),(r,g,b,1)])` 改一次颜色，三段一起变实心——
    用户只想换色，透明度被顺手抹了（科研绘图仓库实测，3.11.2）。

    三种透明度各归各位，与 matplotlib 语义一致：
      * **源 RGBA 的 alpha**（`spec` 的 alpha 列）：保留，只换 RGB；
      * **Artist 全局 alpha**（`_alpha`）：不碰。它照常在合成时覆盖颜色自带的 alpha——用户改
        alpha 滑块改的就是它，清掉 alpha 编辑后逐元素透明度原样回来；`alpha=数组` 时 matplotlib
        本来就按数组广播，这里同样不插手；
      * **用户显式给的 alpha**（`v` 带 alpha，见 `_rgb_only`）：原样用，不保留源的。

    结果成为新的 `_original_*` 设定，热态累加与冷启动一次重放走同一个函数、同一个输入；撤销靠
    getter 回灌的源设定。源颜色全不透明 / 是 `'none'` / `'face'` / 没有设定（映射中）/ 3D 集合
    （mplot3d 自己按深度改写颜色，见 `_canonical_poly3d_colors`）时原样透传，行为与以前逐字相同。
    """
    if not _rgb_only(v) or spec is None:
        return v
    if isinstance(
        coll,
        (
            art3d.Poly3DCollection,
            art3d.Line3DCollection,
            art3d.Path3DCollection,
            art3d.Patch3DCollection,
        ),
    ):
        return v
    if isinstance(spec, str) and spec.lower() in ("none", "face"):
        return v
    try:
        src = np.array(mcolors.to_rgba_array(spec), dtype=float)
    except (TypeError, ValueError):
        return v
    if src.ndim != 2 or len(src) == 0 or bool(np.all(src[:, 3] == 1.0)):
        return v
    src[:, :3] = mcolors.to_rgb(tuple(v) if isinstance(v, list) else v)
    return src


def _get_coll_facecolor(coll):
    """面色的可回灌表示。理由同 `_get_coll_edgecolor`：`_set_mappable_flags()`
    读的是 `_original_facecolor`，回灌解析后的数组会让 `'none'` 这个**字符串
    语义**丢失（数组不等于 'none'），于是本来没有面的集合被判成有面。"""
    return getattr(coll, "_original_facecolor", coll.get_facecolor())


# ---------------------------------------------------------------------------
# Artist family 能力层（2026-08-21）
#
# 一条 prop 只写一次、注册给整个 family。`("patch","alpha")` 与
# `("bar","alpha")` 曾经是两份逐字相同的 lambda，`("scatter","facecolor")`
# 与 `("fill","facecolor")` 也是。重复本身不致命，**分叉**才是：改了一处忘了
# 另一处，同一个属性在两种元素上行为不同，而没有任何东西会报出来。
#
# 能力**按真实 getter 实况判，不按类名**。`pcolor()` 出的 PolyQuadMesh 是
# PolyCollection 的子类，却永远按 cmap 上色——给它开 facecolor，用户点了颜色、
# `Collection.update_scalarmappable()` 在下一次 draw 里原样覆盖回去，屏幕上
# 一个像素都不变（mpl 3.10.8 / 3.11.1 实测一致）。「界面说改了、画面没动」
# 是最坏的一种假支持，所以 fill 能力的判据是「此刻真的有 facecolors **且**
# 没在做颜色映射」，不是「它是不是 PolyCollection」。
#
# 反过来 stroke（edgecolor / linewidth / linestyle）对任何 Collection 都成立
# ——此刻没有边不代表加不上边，`pcolormesh` 加网格线正是常见需求。
# ---------------------------------------------------------------------------
#: Collection / Patch 通用的「安全 setter」——都是 Artist 基类或 family 基类
#: 上的公开 API，子类没有一个重定义成别的语义。
#: 记在 artist 上的 (创建时已解析的花纹色, 我们上次写完之后它的样子)。第二项用来识别「中间被别人
#: 动过」：native 会话里用户的 Python 在屏障之间可以改 rcParams、再 `set_alpha`，那之后记着的
#: 创建时的值就过期了，必须按此刻的实况重新记。
_HATCH_BASE = "_mm_hatch_base"


def _hatch_resolved(a):
    resolved = getattr(a, "_hatchcolors", None)  # Collection：'edge' 或 RGBA 数组
    return getattr(a, "_hatch_color", None) if resolved is None else resolved


def _hatch_base(a):
    """这个 artist「脚本创建时」解析出来的花纹色（`'edge'` 或 RGBA）。

    记着的创建时的值（`_HATCH_BASE`）若与「我们上次写完的样子」对不上，说明中间有别人动过，按实况。
    """
    cur = _hatch_resolved(a)
    rec = getattr(a, _HATCH_BASE, None)
    return rec[0] if rec is not None and _same_value(rec[1], cur) else cur


def _fresh_copy(v):
    """与 `v` 相等、但**不是同一个对象**的副本（matplotlib 的 `set_hatchcolor` 原样存引用，不转换）。
    字符串 / 元组可能被解释器复用同一对象，所以重新拼一个。"""
    if isinstance(v, str):
        return "".join(list(v))
    if isinstance(v, tuple):
        return tuple(list(v))
    return v.copy() if hasattr(v, "copy") else v


def _with_hatch_pinned(a, fn) -> None:
    """跑 `fn()`（会让 matplotlib ≥3.11 重解析花纹色的 setter），期间把花纹色钉在创建时的值（#874）。

    3.11 起 `Patch` / `Collection` 的 `set_alpha`（Patch 还有 `set_fill`）会把
    `_original_hatchcolor is None` 的花纹色按**此刻**的 `rcParams['hatch.color']` 重新解析；
    脚本若在 `rc_context` / `style.context` 里临时改过 `hatch.color`，创建时解析出来的 red /
    `'edge'` / 半透明 RGBA 就被环境值（3.11 默认 `'edge'`）盖掉，撤销也回不去，而只见最终列表
    的全新 worker 没经历过这一步——热态 ≠ 重放（manifest 相同、像素不同）。

    钉法：`set_hatchcolor(创建时已解析的值)` → 跑 `fn` → **把模式还原成 None**。`'edge'` 哨兵、RGBA
    （含自带 alpha）在 `fn` 期间是显式设定，重解析读的是它而不是环境；`fn` 之后模式回到「未设」，
    `_hatch_color` 是按当前 alpha 合成出来的值，不再带着我们的钉。所以**任何时刻**（含 native 屏障
    释放 `apply([])` 之后、用户恢复运行的 Python 再改 rc 并 `set_alpha`）这个 artist 的模式都与没被
    Tavotto 编辑过的一样，用户后续脚本照常跟随新的 rc（Codex #950 r4245786615）。

    创建时的值另记在 artist 上（`_HATCH_BASE`）而不是读当下的 `_hatch_color`：撤销要把内在 alpha
    （`rc_context` 里的 `(1,0,0,.25)`）找回来，当下的值已经被 alpha 编辑合成过了。记的值若与
    「我们上次写完的样子」对不上，说明中间有别人动过，按实况重记。判据是真实 setter 在不在，不是
    版本号；脚本显式给过 hatchcolor（`_original_hatchcolor` 不是 None）的 artist 原样跑 `fn`。

    还原只在 `fn` 跑完后模式**仍是我们钉完那一刻实际存进去的那个对象**时才做（身份比较，钉的是独有副本；
    比钉完后读回的对象而不是传入的参数，子类 `set_hatchcolor` 可能复制后再存，Codex #950 r4246402299）：用户子类若
    重写 `set_alpha` / `set_fill` 并在里面调 `set_hatchcolor`，那是它有意装的模式，保留（Codex #950
    r4246080546）；`fn` 抛异常时规则相同。
    """
    pin = getattr(a, "set_hatchcolor", None)
    if pin is None or getattr(a, "_original_hatchcolor", 0) is not None:
        fn()
        return
    base = _hatch_base(a)
    if base is None:
        fn()
        return
    pin(_fresh_copy(base))  # 钉进去的是一个独有的对象：身份比较才分得出「仍是我们钉的」
    # 比的是钉完后**实际存进去**的那个对象：子类的 `set_hatchcolor` 可能先复制 / 规范化再存
    # （Codex #950 r4246402299），那时存进去的与传进去的相等但不是同一个
    token = getattr(a, "_original_hatchcolor", 0)  # noqa: SLF001
    try:
        fn()
    finally:
        if getattr(a, "_original_hatchcolor", 0) is token:  # noqa: SLF001
            # 仍是我们钉的：还原模式本身，不重解析
            a._original_hatchcolor = None  # noqa: SLF001
            setattr(a, _HATCH_BASE, (base, _hatch_resolved(a)))
        # 否则是用户子类的 set_alpha / set_fill 自己调了 `set_hatchcolor`，那个模式是它有意装的，
        # 原样留下（setter 抛异常时同样适用；Codex #950 r4246080546）


def _set_alpha_pinned(a, v) -> None:
    """所有 Patch / Collection 的 alpha 编辑唯一入口（#874 / #956）：新增 alpha handler 若作用于
    可能带花纹的 artist，必须走这里，不得直接 `set_alpha`（`tests/test_hatch_alpha_consumers.py` 扫源码）。"""
    _remember_poly3d_native(a)
    _with_hatch_pinned(a, lambda: a.set_alpha(None if v is None else float(v)))
    _canonical_poly3d_colors(a)


#: 记在 `Poly3DCollection` 上的「脚本原样」：首次被我们的 setter 碰之前的原始设定 + 四份颜色数组。
_POLY3D_NATIVE = "_mm_poly3d_native"


def _remember_poly3d_native(a) -> None:
    """首次改面色 / 边色 / alpha **之前**，记下 mplot3d 此刻（脚本留下的）原样。"""
    if not isinstance(a, art3d.Poly3DCollection) or hasattr(a, _POLY3D_NATIVE):
        return

    def dup(v):
        return v.copy() if isinstance(v, np.ndarray) else v

    setattr(
        a,
        _POLY3D_NATIVE,
        {
            "alpha": dup(a.get_alpha()),
            "face": dup(getattr(a, "_original_facecolor", None)),
            "edge": dup(getattr(a, "_original_edgecolor", None)),
            "arrays": {
                k: dup(getattr(a, k, None))
                for k in ("_facecolors", "_edgecolors", "_facecolor3d", "_edgecolor3d")
            },
        },
    )


def _canonical_poly3d_colors(a) -> None:
    """`Poly3DCollection` 的面色 / 边色 / alpha **与应用顺序无关**，且撤干净就是脚本原样（ADR 0135）。

    mplot3d 把颜色另存一份 `_facecolor3d` / `_edgecolor3d`（深度排序前的原序），而三个 setter 各动
    各的，结果依赖谁先谁后：

    * `set_alpha(a)` 把 alpha 烤进 `_facecolor3d`、**不碰** `_edgecolor3d`；`set_alpha(None)` 清不掉
      已烤进去的 alpha（`to_rgba_array(旧数组, None)` 保留数组自带的 alpha 列）；
    * `set_edgecolor(c)` 用**当时的** `_alpha` 合成边色——先 alpha 后边色，边是半透明的；先边色后
      alpha，边仍不透明（3.8.4 / 3.10.9 / 3.11.2 同一份代码，实测像素差 3431）。

    热会话逐步累加（边色早就落了、alpha 后来才加）与冷启动一次性重放（按列表序）因此画出两张图，
    写回的像素门会 409。规范化分两档：

    * **三者的设定都回到脚本原样**（原始设定与 alpha 都与首次触碰前相同）：把首次触碰前记下的四份数组
      原样放回——撤销**逐位**回到 mplot3d 自己留下的状态，哪怕那状态带着 mplot3d 的怪癖（脚本事后
      `set_alpha` 留下的不透明边、`set_edgecolor("face")` 抄来的深度序面色）；
    * 否则按 2D `Collection.set_alpha` 的口径从**原始设定**重建——`_set_facecolor(_original_facecolor)` /
      `_set_edgecolor(_original_edgecolor)`（都按当前 `_alpha` 合成，alpha 同时落在面与边上，与 2D
      一致），再回写 `_facecolor3d` / `_edgecolor3d`。重建只依赖「原始设定 + 此刻的 alpha」，不依赖历史；
      alpha 变回 None 也就真的清干净。映射中的面色每帧由 `do_3d_projection` 回写，与 2D 同一做法。"""
    if not isinstance(a, art3d.Poly3DCollection):
        return
    snap = getattr(a, _POLY3D_NATIVE, None)
    if (
        snap is not None
        and _same_value(a.get_alpha(), snap["alpha"])
        and _same_value(getattr(a, "_original_facecolor", None), snap["face"])
        and _same_value(getattr(a, "_original_edgecolor", None), snap["edge"])
    ):
        for k, v in snap["arrays"].items():
            setattr(a, k, v.copy() if isinstance(v, np.ndarray) else v)
        a.stale = True
        # 三项设定都回到脚本原样 = 不再有我们的编辑：丢掉快照，下次被碰时按脚本**此刻**的状态重新记。
        # native 屏障放行时的 `apply(state, [])` 正好走到这里——留着的话，脚本在两个屏障之间改的
        # alpha / 颜色会在下次清掉编辑时被这份旧快照覆盖（#1159 评审）
        delattr(a, _POLY3D_NATIVE)
        return
    try:
        Collection._set_facecolor(a, a._original_facecolor)  # noqa: SLF001
        Collection._set_edgecolor(a, a._original_edgecolor)  # noqa: SLF001
    except Exception:  # noqa: BLE001 — 私有重建失败就保留 mplot3d 自己的结果（旧行为）
        return
    a._facecolor3d = Collection.get_facecolor(a)  # noqa: SLF001
    # 边色是 `'face'` 时 `Collection.get_edgecolor` 会回 3D 子类的 `get_facecolor()`——深度排序后的
    # `_facecolors2d`，与 `_edgecolor3d` 要的脚本顺序对不上（逐面着色的曲面上边色会被打乱）
    a._edgecolor3d = collection_edge_rgba(a)  # noqa: SLF001
    a.stale = True


# 图例族模块是叶子、不能 import 本模块：把钉住入口交给它（#956）
legendmodel.install_alpha_setter(_set_alpha_pinned)

_CAP_ALPHA = (lambda a: a.get_alpha(), _set_alpha_pinned)

#: ≤3.10 的 `Patch.set_fill`：无边色时 `set_fill(False)` 把 `_hatch_color` 改成 `patch.edgecolor`，
#: `set_fill(True)` 因边色回到 'none' 不再写它——花纹色停在改过的值，撤销回不去（#874）。
#: 创建时的花纹色记在 artist 上（首次触碰前采；边色 getter 也会采，见 `_get_patch_edgecolor`）。
_ORIG_HATCH = "_mm_orig_hatch_color"
#: 与 ≥3.11 的 `_HATCH_BASE` 第二项同义：每次 `apply` 收尾时 `_hatch_color` 的样子（#951）。
#: native 屏障之间用户的 Python 可以直接改 `_hatch_color`（≤3.10 没有公开入口），那之后创建时的
#: 记录就过期了：下一次 fill 编辑发现此刻的值与「上次写完的样子」对不上，就把此刻的值当新基准。
_LAST_HATCH = "_mm_last_hatch_color"


def _remember_hatch_color(p) -> None:
    if hasattr(p, "set_hatchcolor") or not hasattr(p, "_hatch_color"):
        return
    if _hatch_changed_externally(p):
        setattr(p, _ORIG_HATCH, p._hatch_color)  # noqa: SLF001 — 中间被别人动过：按实况重记
    elif not hasattr(p, _ORIG_HATCH):
        setattr(p, _ORIG_HATCH, p._hatch_color)  # noqa: SLF001


def _hatch_changed_externally(p) -> bool:
    last = getattr(p, _LAST_HATCH, None)
    return last is not None and not _same_value(last, p._hatch_color)  # noqa: SLF001


def _adopt_external_hatch_colors(state) -> None:
    """`apply` 入口：屏障之间用户改过的花纹色当场采纳为新基准（Codex #993 r4259898020）。

    只在 fill 编辑里才重记会漏掉「这一批没有 fill 编辑」的情形：收尾盖章会把用户的值盖成「写完的样子」，
    之后再切 fill 就认不出它是外部改的。所以在任何编辑落下之前先过一遍。"""
    for el in state.elements:
        a = el.get("artist")
        if a is not None and hasattr(a, _ORIG_HATCH) and hasattr(a, "_hatch_color"):
            if _hatch_changed_externally(a):
                setattr(a, _ORIG_HATCH, _fresh_copy(a._hatch_color))  # noqa: SLF001


def _stamp_hatch_colors(state) -> None:
    """`apply` 收尾：给记着创建时花纹色的 ≤3.10 patch 盖上「写完的样子」（见 `_LAST_HATCH`）。"""
    for el in state.elements:
        a = el.get("artist")
        if a is not None and hasattr(a, _ORIG_HATCH) and hasattr(a, "_hatch_color"):
            setattr(a, _LAST_HATCH, _fresh_copy(a._hatch_color))  # noqa: SLF001


def _set_patch_fill(p, v) -> None:
    _remember_hatch_color(p)
    _with_hatch_pinned(p, lambda: p.set_fill(bool(v)))
    if (
        bool(v)
        and not hasattr(p, "set_hatchcolor")
        and getattr(p, "_original_edgecolor", 0) is None
        and hasattr(p, _ORIG_HATCH)
    ):
        p._hatch_color = getattr(p, _ORIG_HATCH)  # noqa: SLF001


class _HatchUnset:
    """`hatchcolor` 的脚本原样 = 「脚本没设」（`_original_hatchcolor is None`，跟随 rc / 边框），不是某个值（#874）。

    与 `_PatchEdge` 同一个坑：按值写回创建时解析出的 RGBA 会把模式换成「显式」，之后 native 屏障里
    用户的 Python 改 rc 再 `set_alpha` 就不再跟随（Codex #950 r4245786615）。所以 getter 在「未设」
    模式下回这个哨兵，带着创建时的解析值 `base`（还原时重算当前 alpha 用）；它只活在 `originals` 里，不过 JSON。
    """

    __slots__ = ("base",)

    def __init__(self, base) -> None:
        self.base = base

    def __repr__(self) -> str:
        return f"<hatchcolor unset base={self.base!r}>"

    def __eq__(self, other) -> bool:
        return isinstance(other, _HatchUnset) and _same_value(self.base, other.base)

    __hash__ = None


def _get_hatchcolor(p):
    """显式模式回 `_original_hatchcolor` 的副本（RGBA / 颜色名 / `'edge'`，setter 吃得回去）；
    「未设」模式回 `_HatchUnset`。没有 `set_hatchcolor` 的版本（≤3.10）不发这条 prop，这里回 None。"""
    if not hasattr(p, "set_hatchcolor"):
        return None
    mode = getattr(p, "_original_hatchcolor", None)
    return _HatchUnset(_fresh_copy(_hatch_base(p))) if mode is None else _fresh_copy(mode)


def _restore_hatch_unset(p, base) -> None:
    """显式模式 → 回到「未设」：花纹色按创建时的 `base` 与**当前** alpha 重新合成，再把模式还原成 None。"""
    if getattr(p, "_original_hatchcolor", 0) is None:
        return
    if base is not None:
        # `set_hatchcolor` 自己按**当前** alpha 合成（`to_rgba(color, self._alpha)`），不用再 `set_alpha` 一遍
        # （试过加：变异后全部用例照绿，是等价变异）
        p.set_hatchcolor(_fresh_copy(base))
    p._original_hatchcolor = None  # noqa: SLF001
    if base is not None:
        setattr(p, _HATCH_BASE, (base, _hatch_resolved(p)))


def _set_hatchcolor(p, v) -> None:
    """吃 `'#rrggbb'` / `'edge'`（改的），或 getter 回的 RGBA / `_HatchUnset`（还原时喂回来的）。

    设显式值**不需要**钉住（`set_hatchcolor(颜色)` 不读 rc）：与 alpha / fill 的应用顺序无关靠的是——先 alpha 后
    hatchcolor 时 alpha 已按钉住的规则收尾（模式回到 None），再显式设；先 hatchcolor 后 alpha 时
    `_original_hatchcolor` 已是显式，`_with_hatch_pinned` 见到显式模式原样放行，花纹色以显式色配当前 alpha。
    （试过把它也包进 `_with_hatch_pinned`：变异后全部用例照绿，是等价变异，故不留死分支。）
    """
    if not hasattr(p, "set_hatchcolor") or v is None:
        return
    if isinstance(v, _HatchUnset):
        _restore_hatch_unset(p, v.base)
        return
    p.set_hatchcolor(_fresh_copy(v))


_CAP_HATCHCOLOR = (_get_hatchcolor, _set_hatchcolor)

_CAP_VISIBLE = (lambda a: a.get_visible(), lambda a, v: a.set_visible(bool(v)))
_CAP_ZORDER = (lambda a: float(a.get_zorder()), lambda a, v: a.set_zorder(float(v)))
_CAP_LABEL = (lambda a: str(a.get_label()), lambda a, v: a.set_label(str(v)))
_CAP_HATCH = (
    lambda a: a.get_hatch(),
    lambda a, v: a.set_hatch(None if v in (None, "", "none") else str(v)),
)


def _get_hatch_linewidth(p):
    get = getattr(p, "get_hatch_linewidth", None)
    return None if get is None else float(get())


def _set_hatch_linewidth(p, v) -> None:
    # 每个 Patch 自己的花纹线宽是 matplotlib 3.10 才有的（≤3.9 只认 rcParams['hatch.linewidth']，
    # 绘制时全局读取）。旧版本上不发字段；这里留成空操作，旧版本重放新存的 override 不炸
    if hasattr(p, "set_hatch_linewidth") and v is not None:
        p.set_hatch_linewidth(float(v))


#: 颜色映射（ScalarMappable / ColorizingArtist）：Collection 与 AxesImage 共享。
#: 原生值存 Colormap 对象本身，`set_cmap` 两种都吃。
_CAP_CMAP = (lambda a: a.get_cmap(), lambda a, v: a.set_cmap(v))
_CAP_VMIN = (
    lambda a: a.get_clim()[0],
    lambda a, v: a.set_clim(vmin=(None if v is None else float(v))),
)
_CAP_VMAX = (
    lambda a: a.get_clim()[1],
    lambda a, v: a.set_clim(vmax=(None if v is None else float(v))),
)

#: 花纹的可选项。`""` = 不用花纹（黑白印刷时区分同色区块的标准手段）。
HATCHES = [
    *("", "/", "\\", "|", "-", "+", "x", "o", "O", ".", "*"),
    *("//", "\\\\", "xx", "..", "++"),
    *("///", "\\\\\\", "xxx", "+++"),
]

# ---------------------------------------------------------------------------
# 渐变色带填充（2026-11-03，用户同门的 XPS 分峰图）
#
# 科研图里的「渐变填充峰」常见写法是一个 `PolyCollection`：几十到几百条**轴对齐**的长条（横条叠成
# 竖向渐变、竖条排成横向渐变），每条一个颜色，再 `set_clip_path` 裁成峰形。逐条颜色对检查器来说是
# 一个「填充颜色」字段只说得出第一条——改它就把整个渐变压成纯色。这里把它当成**一个渐变**来编辑：
#
# * `gradient_detect`：是不是渐变色带（≥ `_GRAD_MIN_STRIPES` 条、同向排列的轴对齐矩形、逐条一个颜色、
#   颜色真的在变），方向与「起端」（屏幕上的上 / 左）。
# * `gradient_stops`：此刻起端、止端的颜色。
# * `_gradient_apply`：保留原渐变的**深浅节奏**换两端颜色——每一条在原两端连线上的位置 `s`（sRGB 投影，
#   夹到 [0, 1]）不变，新颜色 = 新起端 + s·(新止端 − 新起端)。三段以上的多色渐变改完是两色渐变；
#   「恢复脚本原样」回到原来那一份逐条颜色。
#
# 原始逐条颜色第一次改之前记在 artist 上（`_GRAD_BASE`），之后每次都从它算，不在改过的颜色上叠加
# ——热态与全量重放逐位相同。alpha 列原样保留。
# ---------------------------------------------------------------------------
#: 少于这么多条不算渐变（两三块并排的色块是分组填充，不是渐变）
_GRAD_MIN_STRIPES = 8
#: 原始逐条颜色（N×4 RGBA）与条带在起端→止端方向上的次序
_GRAD_BASE = "_mm_gradient_base"


def _gradient_stripe_boxes(coll) -> np.ndarray | None:
    """每条路径的外包框（数据坐标，N×4：x0 y0 x1 y1）；任何一条不是轴对齐矩形就回 None。"""
    boxes = []
    for p in coll.get_paths():
        v = np.asarray(p.vertices, dtype=float)
        if len(v) < 4 or not np.isfinite(v).all():
            return None
        lo, hi = v.min(axis=0), v.max(axis=0)
        on_x = np.isclose(v[:, 0], lo[0]) | np.isclose(v[:, 0], hi[0])
        on_y = np.isclose(v[:, 1], lo[1]) | np.isclose(v[:, 1], hi[1])
        if not bool(np.all(on_x & on_y)):
            return None
        boxes.append((lo[0], lo[1], hi[0], hi[1]))
    return np.asarray(boxes, dtype=float) if boxes else None


def gradient_detect(coll) -> dict | None:
    """渐变色带的形状事实；不是就回 None。

    返回 `{"direction": "vertical"|"horizontal", "order": 起端→止端的条带下标}`。「起端」按
    **屏幕**定：竖向渐变是上端、横向是左端（y 轴反转 / x 轴反转的图照样对）。
    """
    if (
        not isinstance(coll, PolyCollection)
        or getattr(coll, "get_array", lambda: None)() is not None
    ):
        return None
    paths = coll.get_paths()
    if len(paths) < _GRAD_MIN_STRIPES:
        return None
    fc = _gradient_base_colors(coll)
    if fc.ndim != 2 or len(fc) != len(paths):
        return None
    if np.ptp(fc[:, :3], axis=0).max() < 1e-3:
        return None  # 逐条颜色都一样：那是纯色，不是渐变
    boxes = _gradient_stripe_boxes(coll)
    if boxes is None:
        return None
    # 横条（各条同宽、按 y 叠）= 竖向渐变；竖条（同高、按 x 排）= 横向渐变
    same_x = np.allclose(boxes[:, 0], boxes[0, 0]) and np.allclose(boxes[:, 2], boxes[0, 2])
    same_y = np.allclose(boxes[:, 1], boxes[0, 1]) and np.allclose(boxes[:, 3], boxes[0, 3])
    if same_x and not same_y:
        direction, axis = "vertical", 1
    elif same_y and not same_x:
        direction, axis = "horizontal", 0
    else:
        return None
    centers = np.column_stack([(boxes[:, 0] + boxes[:, 2]) / 2, (boxes[:, 1] + boxes[:, 3]) / 2])
    try:
        disp = coll.get_transform().transform(centers)
    except Exception:  # noqa: BLE001 — 变换不可用（还没进 axes）就按数据坐标
        disp = centers
    key = disp[:, axis]
    # display 的 y 向上：竖向渐变的「上端」是 y 最大的那条；横向的「左端」是 x 最小的
    order = np.argsort(-key if axis == 1 else key, kind="stable")
    # 屏幕起端对应数据坐标的哪一头——写回 override 时一起记下，重放不再依赖当时的坐标变换
    dkey = centers[:, axis]
    screen_start = "high" if dkey[order[0]] > dkey[order[-1]] else "low"
    return {
        "direction": direction,
        "order": order,
        "screen_start": screen_start,
        "data_order": np.argsort(dkey, kind="stable"),  # 数据坐标升序，与任何变换无关
    }


def _gradient_base_colors(coll) -> np.ndarray:
    """脚本原样的逐条颜色（N×4）：取**源设定**而不是 `get_facecolor()`——后者已经和 Artist 级 alpha
    合成过，把「透明度」滑块的值烤进基准，之后单独清掉 alpha 也回不去（热态 ≠ 重放）。"""
    base = getattr(coll, _GRAD_BASE, None)
    if base is not None:
        return base
    return _gradient_source_colors(coll)


def _gradient_source_colors(coll) -> np.ndarray:
    spec = _get_coll_facecolor(coll)
    try:
        arr = np.array(mcolors.to_rgba_array(spec), dtype=float)
    except (TypeError, ValueError):
        arr = np.array(coll.get_facecolor(), dtype=float)
    return arr


def gradient_stops(coll, info: dict | None = None) -> tuple[str, str] | None:
    """此刻起端、止端的颜色（`#rrggbb`）。"""
    info = info or gradient_detect(coll)
    if info is None:
        return None
    fc = np.asarray(coll.get_facecolor(), dtype=float)
    order = info["order"]
    if len(fc) <= int(order.max()):
        return None
    return mcolors.to_hex(fc[order[0]][:3]), mcolors.to_hex(fc[order[-1]][:3])


def _gradient_current(coll):
    """override 的原样（还原用）：逐条颜色的**源设定**（拷贝），不是合成了 Artist alpha 的数组。"""
    spec = _get_coll_facecolor(coll)
    if isinstance(spec, np.ndarray):
        return np.array(spec, copy=True)
    if isinstance(spec, (list, tuple)):
        try:
            return np.array(mcolors.to_rgba_array(spec), dtype=float)
        except (TypeError, ValueError):
            pass
    return spec


def _gradient_recolor(base: np.ndarray, rows: np.ndarray, new0, new1) -> np.ndarray:
    """`rows`（起端→止端）这几条按新的两端重新配色，回这几条的 RGBA（alpha 用 base 的）。

    每一条在**原**两端连线上的位置 `s`（sRGB 投影，夹到 [0, 1]）不变——原渐变的深浅节奏原样保留。"""
    sub = base[rows]
    a0, a1 = sub[0, :3], sub[-1, :3]
    span = a1 - a0
    denom = float(np.dot(span, span))
    if denom < 1e-12:
        s = np.linspace(0.0, 1.0, len(rows))
    else:
        s = np.clip(((sub[:, :3] - a0) @ span) / denom, 0.0, 1.0)
    n0 = np.asarray(mcolors.to_rgba(new0), dtype=float)[:3]
    n1 = np.asarray(mcolors.to_rgba(new1), dtype=float)[:3]
    rgb = n0 + s[:, None] * (n1 - n0)
    return np.column_stack([np.clip(rgb, 0.0, 1.0), sub[:, 3]])


def _remember_base(coll) -> np.ndarray:
    """第一次改之前记下脚本原样的逐条颜色（**源设定**，不是合成了 Artist alpha 的数组，Codex #1692）。"""
    if getattr(coll, _GRAD_BASE, None) is None:
        setattr(coll, _GRAD_BASE, _gradient_source_colors(coll))
    return getattr(coll, _GRAD_BASE)


# ---- 图例色块跟着改（ADR 0167 修订 2026-11-03）----
#
# 脚本自己用色带画的图例方块（不是 matplotlib 图例）：同一个子图里另一个 PolyCollection 中的一小摞逐条一色的
# 长条。引擎不知道它对应哪个峰，只能**按颜色配对**：方块两端与峰两端的原始颜色都在 `_GRAD_MATCH_TOL` 以内才算
# 候选；**互相唯一**（这个峰只匹配这一块、这一块也只匹配这个峰）才自动配上，否则不猜，交给界面让用户挑。
# 配对写进 override 的值（`legend: [集合序号, 色块序号]` / `null` = 不跟）：重放按记下的配对来，不再重新猜。
#: 一小摞至少这么多条才算渐变色块
_GRAD_SWATCH_MIN = 4
#: 两端颜色「相同」的容差（每通道，0–1）：峰的端条取的是色阶上离端点半条的位置，与色块端点差一点点
_GRAD_MATCH_TOL = 8 / 255
#: 峰身上记着「我此刻跟着哪一块、新两端是什么」：(色块序号, 屏幕起端次序, 新起端, 新止端) 或 None
_GRAD_LINKED = "_mm_gradient_linked"


def gradient_swatch_groups(coll) -> list[np.ndarray]:
    """一个 PolyCollection 里的渐变色块：每块是一摞**同宽、首尾相接**的轴对齐长条，回**数据 y 升序**的条带下标。
    两列并排的图例方块会分成各自的一块。块的次序与下标都只按数据坐标定（与坐标变换无关——它们写进 override，
    反转坐标轴前后必须指着同一块）。不是轴对齐矩形的集合回空。"""
    if not isinstance(coll, PolyCollection) or color_mapping_is_live(coll):
        return []
    boxes = _gradient_stripe_boxes(coll)
    if boxes is None or len(boxes) < _GRAD_SWATCH_MIN:
        return []
    base = _gradient_base_colors(coll)
    if len(base) != len(boxes):
        return []
    groups: list[np.ndarray] = []
    cols: dict[tuple, list[int]] = {}
    for i, (x0, _y0, x1, _y1) in enumerate(boxes):
        cols.setdefault((round(float(x0), 9), round(float(x1), 9)), []).append(i)
    for idx in cols.values():
        idx = sorted(idx, key=lambda k: boxes[k, 1])
        run = [idx[0]]
        for k in idx[1:]:
            if np.isclose(boxes[k, 1], boxes[run[-1], 3]):
                run.append(k)
                continue
            groups.append(np.asarray(run))
            run = [k]
        groups.append(np.asarray(run))
    out = [
        g
        for g in groups
        if len(g) >= _GRAD_SWATCH_MIN and np.ptp(base[g, :3], axis=0).max() >= 1e-3
    ]
    out.sort(key=lambda g: (-float(boxes[g, 1].mean()), float(boxes[g[0], 0])))
    return out


def _is_peak_band(coll) -> bool:
    """被裁成峰形的渐变色带（自己就是一个峰，不当别人的图例候选）"""
    return gradient_detect(coll) is not None and coll.get_clip_path() is not None


def _ends_match(base_a: np.ndarray, rows_a, base_b: np.ndarray, rows_b) -> bool:
    """两端原色都对得上（不论哪头朝上：色块按数据顺序、峰按屏幕顺序给，方向可能相反）。"""

    def close(i, j) -> bool:
        return bool(np.abs(base_a[i, :3] - base_b[j, :3]).max() <= _GRAD_MATCH_TOL)

    a0, a1, b0, b1 = rows_a[0], rows_a[-1], rows_b[0], rows_b[-1]
    return (close(a0, b0) and close(a1, b1)) or (close(a0, b1) and close(a1, b0))


def gradient_legend_candidates(coll) -> dict | None:
    """这个渐变峰在同一个子图里的图例色块候选与自动配对。

    回 `{"candidates": [(集合序号, 色块序号), …], "auto": (…) | None}`；序号是 `ax.collections` 里的下标（与
    `axes_i.fill_j` 的 j 同一个口径）和 `gradient_swatch_groups` 的下标。不是渐变峰回 None。"""
    info = gradient_detect(coll)
    ax = getattr(coll, "axes", None)
    if info is None or ax is None:
        return None
    me = _gradient_base_colors(coll)
    order = info["order"]
    peaks = [c for c in ax.collections if c is not coll and _is_peak_band(c)]
    cands: list[tuple[int, int]] = []
    for ci, other in enumerate(ax.collections):
        if other is coll or _is_peak_band(other):
            continue
        ob = _gradient_base_colors(other)
        for gi, rows in enumerate(gradient_swatch_groups(other)):
            if _ends_match(me, order, ob, rows):
                cands.append((ci, gi))
    auto = None
    if len(cands) == 1:
        ci, gi = cands[0]
        other = ax.collections[ci]
        rows = gradient_swatch_groups(other)[gi]
        ob = _gradient_base_colors(other)
        rivals = [
            p
            for p in peaks
            if p is not other
            and _ends_match(_gradient_base_colors(p), gradient_detect(p)["order"], ob, rows)
        ]
        if not rivals:
            auto = cands[0]
    return {"candidates": cands, "auto": auto}


def gradient_legend_linked(coll):
    """此刻跟着这个峰改的那一块：改过就是记下的那块，没改过就是自动配对的那块（可能是 None）。"""
    linked = getattr(coll, _GRAD_LINKED, None)
    if linked is not None:
        return linked[0]
    if getattr(coll, "_mm_gradient_explicit_off", False):
        return None
    info = gradient_legend_candidates(coll)
    return info["auto"] if info else None


#: 子图身上记着「上次被峰改过色的色块」：{(集合序号, 色块序号)}——刷新时先把它们全部还原再重画
_GRAD_TOUCHED = "_mm_gradient_touched_swatches"


def _swatch_rows(coll, ref):
    """`ref` 指的那块色块：回 (所在集合, 条带下标)；指不到回 None。"""
    ax = getattr(coll, "axes", None)
    if ax is None or not isinstance(ref, (list, tuple)) or len(ref) != 2:
        return None
    ci, gi = int(ref[0]), int(ref[1])
    if not (0 <= ci < len(ax.collections)) or ax.collections[ci] is coll:
        return None
    other = ax.collections[ci]
    groups = gradient_swatch_groups(other)
    if not (0 <= gi < len(groups)):
        return None
    return other, groups[gi]


def _gradient_refresh_swatches(ax) -> None:
    """图例色块的颜色是**派生状态**：每个峰各自记着「我跟哪一块、新两端是什么」（`_GRAD_LINKED`），
    色块此刻的颜色 = 脚本原色 + 按峰在 `ax.collections` 里的升序依次重画（同一块被几个峰跟，后者赢）。
    每次有峰改了或还原都整体重算，所以热态 == 全量重放，与 override 应用 / 撤销的先后无关。"""
    touched = set(getattr(ax, _GRAD_TOUCHED, None) or ())
    peaks = [
        (c, getattr(c, _GRAD_LINKED))
        for c in ax.collections
        if getattr(c, _GRAD_LINKED, None) is not None
    ]
    touched |= {tuple(int(v) for v in st[0]) for _c, st in peaks}
    for ci, gi in touched:
        if not (0 <= ci < len(ax.collections)):
            continue
        other = ax.collections[ci]
        groups = gradient_swatch_groups(other)
        base = getattr(other, _GRAD_BASE, None)
        if base is None or not (0 <= gi < len(groups)):
            continue
        fc = _gradient_source_colors(other)
        if len(fc) == len(base):
            rows = groups[gi]
            fc[rows] = base[rows]
            other.set_facecolor(fc)
    painted: set[tuple[int, int]] = set()
    for coll, (ref, peak_order, new0, new1) in peaks:
        if _gradient_paint(coll, peak_order, ref, new0, new1):
            painted.add((int(ref[0]), int(ref[1])))
    setattr(ax, _GRAD_TOUCHED, painted)


def _gradient_paint(coll, peak_order, ref, new0, new1) -> bool:
    """把 `ref` 那块色块按峰的新两端画上。哪头对哪头**按原色**认：色块上与峰起端原色更近的那头取新起端
    （与坐标变换无关，反转坐标轴前后热态 == 重放）。"""
    hit = _swatch_rows(coll, ref)
    if hit is None:
        return False
    other, rows = hit
    base = _remember_base(other)
    fc = _gradient_source_colors(other)
    if len(fc) != len(base):
        return False
    start = _gradient_base_colors(coll)[peak_order[0], :3]
    if np.abs(base[rows[-1], :3] - start).sum() < np.abs(base[rows[0], :3] - start).sum():
        rows = rows[::-1]
    fc[rows] = _gradient_recolor(base, rows, new0, new1)
    other.set_facecolor(fc)
    return True


def _gradient_apply(coll, value) -> None:
    """`value` = `{"stops": [起端, 止端], "legend": [集合, 色块] | null}`：保留深浅节奏换两端颜色，跟着改的图例色块
    一起换（`legend` 缺席 = 自动配对）；数组（还原）原样写回，并清掉这个峰的跟随状态。
    色块颜色随后按子图整体重算（`_gradient_refresh_swatches`）。"""
    setattr(coll, _GRAD_LINKED, None)
    ax = getattr(coll, "axes", None)
    if not isinstance(value, dict):
        coll.set_facecolor(value)
        coll._mm_gradient_explicit_off = False
        if ax is not None:
            _gradient_refresh_swatches(ax)
        return
    info = gradient_detect(coll)
    pair = value.get("stops")
    if info is None or not isinstance(pair, (list, tuple)) or len(pair) != 2:
        if ax is not None:
            _gradient_refresh_swatches(ax)
        return
    base = _remember_base(coll)
    ss = value.get("screen_start")
    if ss in ("high", "low"):
        # 与此刻的坐标变换无关：按数据坐标升序，「high」= 屏幕起端在数据大的那头
        asc = info["data_order"]
        order = asc[::-1] if ss == "high" else asc
    else:
        order = info["order"]  # 旧形状 override：退回此刻变换下的屏幕次序
    fc = np.array(base, copy=True)
    fc[order] = _gradient_recolor(base, order, pair[0], pair[1])
    coll.set_facecolor(fc)
    if "legend" in value:
        ref = value["legend"]
        coll._mm_gradient_explicit_off = ref is None
    else:
        cand = gradient_legend_candidates(coll)
        ref = cand["auto"] if cand else None
        coll._mm_gradient_explicit_off = False
    if ref is not None and _swatch_rows(coll, ref) is not None:
        setattr(coll, _GRAD_LINKED, (tuple(int(v) for v in ref), order, pair[0], pair[1]))
    if ax is not None:
        _gradient_refresh_swatches(ax)


#: Collection family（PathCollection / PolyCollection / LineCollection /
#: QuadMesh / ContourSet / EventCollection / Quiver …）。颜色与线宽都是
#: **逐元素数组**，原生值必须 `.copy()`——不拷贝的话 restore 拿到的是同一个
#: 数组对象，setter 就地改完原值也跟着变，还原等于什么都没做。
_COLLECTION_CAPS: dict[str, tuple] = {
    "label": _CAP_LABEL,
    # face / edge 的 getter 回的是**原始设定**（`_original_*`），不是解析出来
    # 的 RGBA 数组：matplotlib 判「这条通道归不归 colormap 管」只看那两个值，
    # 回灌数组会把映射永久关掉（详见 `_get_coll_edgecolor`）。
    "facecolor": (_get_coll_facecolor, lambda a, v: _set_coll_color(a, "set_facecolor", v)),
    "edgecolor": (_get_coll_edgecolor, lambda a, v: _set_coll_color(a, "set_edgecolor", v)),
    # 渐变色带的两端颜色（只在 `gradient_detect` 认出来的集合上出字段）；还原值是逐条颜色数组
    "gradient": (_gradient_current, _gradient_apply),
    "linewidth": (collection_linewidths, _set_collection_lw),
    # 线型的 getter 走**未缩放**规格（`_us_linestyles`）而不是
    # `get_linestyle()`：后者回的是按线宽缩放过的 dash，`set_linestyle()` 会
    # 把喂进去的值再缩放一遍，撤销一次线型就疏一档、复利放大。整个
    # Collection 族都是这个毛病，不只线组——判据与理由见 `_get_linecoll_ls`。
    "linestyle": (_get_linecoll_ls, _set_linecoll_ls),
    "hatch": _CAP_HATCH,
    "size": (collection_sizes, _set_collection_sizes),
    "marker": (lambda a: list(a.get_paths()), _set_scatter_marker),
    "cmap": (lambda a: a.get_cmap(), _set_member_cmap),
    "vmin": _CAP_VMIN,
    "vmax": _CAP_VMAX,
    "alpha": _CAP_ALPHA,
    "visible": _CAP_VISIBLE,
    "zorder": _CAP_ZORDER,
}

#: Patch family（Rectangle / Polygon / PathPatch / Wedge / Circle / Ellipse /
#: Arc / FancyBboxPatch / StepPatch / Annulus …，以及用户自己继承的子类）。
#: 这些 getter/setter 全在 `Patch` 基类上，子类一个都没改语义。
_PATCH_CAPS: dict[str, tuple] = {
    # 面色 / 边色的 getter 回的是**模式**（`_PatchFace` / `_PatchEdge`），不是解析出来的
    # RGBA：脚本原样常常是「没设」，按值写回会把模式换成一个具体值（面：fill 关着时是
    # 透明色；边：花纹颜色跟着改掉，#423）
    "facecolor": (_get_patch_facecolor, _set_patch_facecolor),
    # 边色的 getter 回的是**模式**（`_PatchEdge`），不是解析出来的 RGBA：脚本原样常常是
    # 「没设」，按值写回会把花纹颜色一起改掉（#423，见 `_PatchEdge`）
    "edgecolor": (_get_patch_edgecolor, _set_patch_edgecolor),
    "linewidth": (lambda a: float(a.get_linewidth()), lambda a, v: a.set_linewidth(float(v))),
    "linestyle": (lambda a: a.get_linestyle(), _set_linestyle),
    "hatch": _CAP_HATCH,
    "hatch_linewidth": (_get_hatch_linewidth, _set_hatch_linewidth),
    "hatchcolor": _CAP_HATCHCOLOR,
    "fill": (lambda a: bool(a.get_fill()), _set_patch_fill),
    "alpha": _CAP_ALPHA,
    "visible": _CAP_VISIBLE,
    "zorder": _CAP_ZORDER,
}

#: 认不出来的 Artist 只开这两条。两者都由 `Axes.draw` / `Artist.draw` 的
#: 公共机制兑现，任何 Artist 子类都逃不掉；`alpha` **刻意不给**——它要靠每个
#: artist 自己在 draw 里读，基类不保证，给了就是又一个「点了没反应」的开关。
_GENERIC_CAPS: dict[str, tuple] = {
    "visible": _CAP_VISIBLE,
    "zorder": _CAP_ZORDER,
}


def _len0(seq) -> int:
    """长度；拿不到长度的（None / 标量）算 0。"""
    try:
        return len(seq)
    except TypeError:
        return 0


def is_color_mapped(artist) -> bool:
    """这个 artist **带不带**数值→颜色的映射（`get_array()` 非空）。

    判据是数组在不在，不是类名：同一个 PathCollection，`scatter(x, y)` 不带、
    `scatter(x, y, c=z)` 带；而 `pcolor()` 出的 PolyQuadMesh 是 PolyCollection
    的子类却**永远**带。

    ## 这条问的是「身份」，不是「此刻生不生效」

    它决定 **family**（`is_linecoll_family` → gid 前缀 → handler 家族），
    所以**必须在一次会话里恒定**。数组是脚本给的，用户的 override 动不了它。

    「此刻那套色图控件生不生效」是另一个问题，问 `color_mapping_is_live()`
    ——那个会随用户改边色而变。两者**不能合并**：合了的话，用户给一条映射的
    线组设了边色之后 `_cls_key` 会当场从 `collection` 翻成 `linecoll`，
    于是下一次 apply 按线组去查 handler、`HANDLERS[("linecoll","cmap")]` 不
    存在，好端端的元素开始报「不支持的属性」。gid 与 family 的稳定性优先。
    """
    get = getattr(artist, "get_array", None)
    if get is None:
        return False
    try:
        return get() is not None
    except Exception:  # noqa: BLE001 — 探针失败一律当「没在映射」
        return False


def _is_none_color(v) -> bool:
    return isinstance(v, str) and v.lower() == "none"


def color_mapping_is_live(artist) -> bool:
    """色图**此刻真的在决定颜色**吗——决定要不要给 cmap / vmin / vmax 控件。

    「有数组」不等于「在映射」。matplotlib 的 `Collection._set_mappable_flags()`
    是这么判的（照抄它的规则，这里不重新发明）：

        if self._A is not None:
            if not _str_equal(self._original_facecolor, 'none'):
                self._face_is_mapped = True         # 面在映射
            else:
                if self._original_edgecolor is None:
                    self._edge_is_mapped = True     # 面是 none 时才轮到边

    两种情况会让数组在、映射却不在（**实测两条都让 cmap 一个像素都改不动**）：

      * 脚本自己写死了颜色 —— `LineCollection(..., colors="red", array=z)`：
        面是 `'none'`、边被显式设过，两个标志都是 False；
      * **用户设过我们自己开放的 `edgecolor`** —— 映射的线组被设了边色之后
        进入同一个状态。那时还把 cmap / vmin / vmax 摆在界面上，就是三个
        设得进状态、画面纹丝不动的控件。撤掉边色 override 之后它们自然回来
        （`_get_coll_edgecolor` 回灌的是 `_original_edgecolor`）。

    **不读 `_face_is_mapped` / `_edge_is_mapped` 那两个标志**：它们要等
    `update_scalarmappable()`（即一次 draw）之后才有值，而 `instrument()` 跑在
    第一次 draw 之前——那时读到的是 `None`，判据会随「问得早还是问得晚」变。
    照抄规则是纯函数，什么时候问都一样。
    """
    if not is_color_mapped(artist):
        return False
    if not isinstance(artist, Collection):
        # AxesImage 这类：**只有二维数组才走色图**。`imshow` 吃的
        # `(M, N, 3)` / `(M, N, 4)` 是已经成色的 RGB(A) 位图，`get_array()`
        # 照样非空，但 `set_cmap` 一个像素都不动（实测：灰度 23409，
        # RGB 与 RGBA 都是 0）。今天没有用户可见后果——`manifest._image_fields`
        # 另有一道 `arr.ndim == 2` 的闸，色图字段本来就不出——但这条谓词写着
        # 「有数组就是按它上色」是**假的**，下一个拿它当判据的人会踩空。
        arr = getattr(artist, "get_array", lambda: None)()
        return getattr(arr, "ndim", 0) == 2
    orig_fc = getattr(artist, "_original_facecolor", None)
    if not _is_none_color(orig_fc):
        return True  # 面在映射（facecolor 没被写死成 'none'）
    return getattr(artist, "_original_edgecolor", None) is None


def is_linecoll_family(artist) -> bool:
    """归不归**线组**那一族。`manifest.instrument` 与 `_cls_key` 的**唯一判据**。

    两处必须问同一个函数：登记时按它挑 gid 前缀与 role，dispatch 时按它挑
    handler 家族与字段表。分开写必然漂开，而漂开的表现是「manifest 说这是个
    映射色的通用 collection、检查器却按线组给了 `color`」——界面上那个控件
    改不动任何东西，因为 `HANDLERS[("linecoll", …)]` 根本不在这个元素上。

    **标量映射的不算线组**：那时颜色由 colormap 每次 draw 重算，线组对外的
    `color` 是个单值，表达不了逐条颜色。它们走通用 Collection 族，由
    `collection_caps()` 按实况给出 cmap / vmin / vmax 与描边。
    """
    return isinstance(artist, LineCollection) and not is_color_mapped(artist)


def colorbar_mapping_is_live(cb) -> bool:
    """**色条**那一侧该不该给 cmap / vmin / vmax。

    不能直接用 `color_mapping_is_live(cb.mappable)`：那条判据问的是「映射此刻
    还在不在决定**这个 artist 的颜色**」，而 `fig.colorbar(ScalarMappable(
    norm=…, cmap=…), ax=ax)` 里那个 mappable **根本没有数据数组**（三个版本
    实测 `get_array()` 都是 None），于是被判成「映射不在」，色条的三个控件
    全被摘掉——可 `set_cmap` 明明改得动色条本身。又一次「能改却不宣称」。

    真正的区分点不是「有没有数组」，是**图上有没有一个会与色标对不上的
    artist**：

      * 独立 mappable **不是 Artist**（3.8.4 / 3.10.8 / 3.11.1 实测一致，
        `_ScalarMappable` 不继承 Artist）——图上没有对应的图元，色条就是它
        唯一的呈现，改 cmap 不存在「色标变了、数据没变」的风险 → **给**。
      * 真正的图元（AxesImage / Collection）→ 仍然按
        `color_mapping_is_live` 判。映射的线组被设过 edgecolor 之后，
        映射不再决定线的颜色，那时给 cmap 就是让色标与数据脱节 → **不给**。
        （那条闸是上一轮修的，必须原样留着。）
    """
    m = getattr(cb, "mappable", None)
    if m is None:
        return False
    if not isinstance(m, Artist):
        return True
    return color_mapping_is_live(m)


def honours_faces(coll) -> bool:
    """这个 Collection 上 `set_facecolor` 到底**能不能把面涂成你要的颜色**。

    判据**不是「此刻有没有面色」**。`scatter(facecolors="none")` 的
    `get_facecolor()` 长度为 0，而 marker 路径是闭合可填的：实测
    `set_facecolor("#FF00FF")` 改 1197 像素，且 draw 之后 `get_facecolor()[0]`
    **精确等于品红**。那是「能改却不宣称」——与「宣称却改不动」同样是能力
    不真实，只是方向相反，而这一条还是本次 family 重构**引入的回归**
    （旧的散点契约是无条件给 facecolor 的）。

    实测表（三个 matplotlib 版本逐格一致，`set_facecolor("#FF00FF")`）：

        scatter facecolors="none"  长度 0   1197 px   draw 后**是品红**   → 给
        scatter 默认                长度 1   1120 px   draw 后**是品红**   → 给
        scatter marker="x"         长度 1    569 px   draw 后**是品红**   → 给
        LineCollection             长度 0      0 px                      → 不给
        contour（映射）             长度 0  48654 px   draw 后**是 viridis** → 不给
        fill_between               长度 1  30061 px   draw 后**是品红**   → 给

    **contour 那一格是这条判据最容易踩的坑**：它像素变了整整 48654 个，
    只看「像素变没变」会判成「能改」。但那不是你设的颜色——`set_facecolor`
    只是把原本 `none` 的面打开，随后 `update_scalarmappable()` 用映射色重画。
    像素变了 ≠ 变成了你要的。（映射中的那些由 `color_mapping_is_live` 挡在
    更上游，这里只是把理由记清楚。）
    """
    if isinstance(coll, PathCollection):
        # marker 路径天然可填，与此刻是不是空心无关。
        return True
    try:
        return bool(_len0(coll.get_facecolor()))
    except Exception:  # noqa: BLE001
        return False


def honours_stroke(coll) -> bool:
    """这个 Collection 的 draw 认不认**描边本身**（边色 / 线宽）。

    `TriMesh`（`tripcolor(..., shading="gouraud")`）不认。它整块交给
    `renderer.draw_gouraud_triangles`——那个渲染原语只接**顶点颜色**，
    连边都不画。实测（同一张图，先设 `edgecolor="#ff00ff"` 再加 `linewidth=3`，
    数变化的像素）：

        TriMesh(gouraud)      edgecolor     0   +linewidth     0
        QuadMesh(pcolormesh)  edgecolor  4086   +linewidth  8010
        PolyCollection        edgecolor  1834   +linewidth  3175

    注意 `QuadMesh` 与 `TriMesh` 在这里**分家**：网格类不认花纹与线型
    （见 `honours_stroke_style`），但 `QuadMesh` 是认边色与线宽的（给
    pcolormesh 加网格线是常见需求）。所以这是**两条**判据，不是一条。

    ## 这条是怎么漏掉的

    `honours_stroke_style` 那张实测表**把描边当成了基线**：它先设
    `edgecolor` + `linewidth`，再量加上 hatch / linestyle 之后的增量。基线
    本身有没有效果，那张表从来没问过——于是 TriMesh 的 `edgecolor` 与
    `linewidth` 一路是「宣称了、设得进去、画面纹丝不动」。
    现在探针把描边的像素数也一并报出来，用例两头都断言（认的必须 >0，
    不认的必须 ==0），基线不再是没人验的那一半。
    """
    return not isinstance(coll, TriMesh)


def honours_stroke_style(coll) -> bool:
    """这个 Collection 的 draw 认不认 `hatch` / `linestyle`。

    **网格类不认**。`QuadMesh`（`pcolormesh`）与 `TriMesh`（`tripcolor(...,
    shading="gouraud")`）不走 Collection 的通用绘制路径，而是把整块网格交给
    `renderer.draw_quad_mesh` / `draw_gouraud_triangles`——那两个渲染原语只接
    边色与线宽，**花纹和虚线在参数里根本不存在**。setter 照收、getter 照回、
    manifest 照报，画面一个像素都不动。

    实测（3.10.8，同一张图、都先设了 `edgecolor="#ff00ff"` + `linewidth=2`，
    数的是变化的像素数）：

        QuadMesh(pcolormesh)          hatch      0   linestyle      0
        TriMesh(tripcolor gouraud)    hatch      0   linestyle      0
        PolyQuadMesh(pcolor)          hatch  10692   linestyle   1100
        PolyCollection(fill_between)  hatch   8304   linestyle   2616
        PathCollection(scatter)       hatch   5036   linestyle   3560
        EllipseCollection             hatch   1202   linestyle    771
        RegularPolyCollection         hatch   1952   linestyle   1063
        CircleCollection              hatch   2787   linestyle   1290
        PatchCollection               hatch   4585   linestyle   1589
        hexbin(PolyCollection)        hatch  11017   linestyle   2088

    注意 `pcolor` 与 `pcolormesh` 落在**两侧**：前者出 `PolyQuadMesh`，走通用
    路径，两条都认。所以这不是「网格图不支持」，是「那两个渲染原语不支持」。

    ## 为什么这里仍然是 isinstance

    matplotlib 没有公开的「你的 draw 认不认 hatch」谓词，而 `draw` 被
    `@allow_rasterization` 包过，按字节码反查用的哪个渲染原语拿到的是包装器的
    code——试过，`co_names` 里什么都没有。

    但**这条例外与 `Arc` 那条不是一回事**：Arc 那次是照着注释推理、没做同类
    对比（漏了 `fill` 默认为 False），而这张表是同条件量出来的，并且由
    `tests/test_invariants_engine.py::test_the_mesh_stroke_style_table_still_holds`
    **每次跑都重新渲染一遍**。哪天 matplotlib 给 `draw_quad_mesh` 补上花纹，
    那条用例会红，我们跟着放开——例外不会悄悄过期。
    """
    return not isinstance(coll, (QuadMesh, TriMesh))


def collection_caps(coll) -> frozenset[str]:
    """这个 Collection 上**真正改得动**的能力集。manifest 与 handler 共用它。

    * ``stroke``  边线：多数 Collection 都能加/改边（现在没有边 ≠ 加不上），
                  但 `TriMesh` 走 `draw_gouraud_triangles`、**连边都不画**
                  （实测 edgecolor / linewidth 各 0 像素）。判据
                  `honours_stroke`
    * ``stroke_style`` 花纹与线型：**网格类不认**（`QuadMesh` / `TriMesh` 交给
                  `draw_quad_mesh` / `draw_gouraud_triangles`，那两个渲染原语
                  只接边色与线宽）。判据见 `honours_stroke_style` 的实测表
    * ``faces``   **有面可画**：`get_facecolor()` 非空。这与 `fill` 是两件事
                  ——映射的 QuadMesh / contourf / hexbin 有面（花纹画得上）
                  但 facecolor 不归用户改；而 LineCollection 与 `contour`
                  的 facecolor 是 `'none'`，**连面都没有**，给花纹就是给一个
                  设得进状态、画面上一个像素都不变的开关（实测：面向的
                  `get_facecolor()` 长度 pcolormesh 36 / contourf 7 /
                  fill_between 1，而 contour 与 LineCollection 都是 0）
    * ``fill``    填充：有面 **且**没在做颜色映射（见本节抬头）
    * ``mapped``  颜色映射：cmap / vmin / vmax
    * ``sizes``   标记大小：`_CollectionWithSizes` 且此刻真的有 sizes
    * ``marker``  标记形状整体替换：**只有 PathCollection**。`set_paths` 对
                  散点是换 marker，对 PolyCollection 是把用户的多边形几何整个
                  换掉——那是改数据，不是改样式。
    """
    caps = {"base"}
    if honours_stroke(coll):
        caps.add("stroke")
    if honours_stroke_style(coll):
        # `stroke_style` = 花纹与线型。与 `stroke`（边色 / 线宽）分开，因为
        # 网格类认后者不认前者——见 `honours_stroke_style` 的实测表。
        caps.add("stroke_style")
    if honours_faces(coll):
        caps.add("faces")
    # **判据是「此刻在不在映射」，不是「带不带数组」**：脚本写死了颜色、或者
    # 用户设过我们开放的 edgecolor 之后，数组还在、映射已经不在了——那时
    # cmap/vmin/vmax 是三个设得进状态、画面纹丝不动的控件（实测 0 像素）。
    # 反过来，映射不在了 facecolor 就重新归用户管，`fill` 该给就给。
    if color_mapping_is_live(coll):
        caps.add("mapped")
    elif "faces" in caps:
        caps.add("fill")
    get_sizes = getattr(coll, "get_sizes", None)
    if get_sizes is not None:
        try:
            if _len0(get_sizes()):
                caps.add("sizes")
                if isinstance(coll, PathCollection):
                    caps.add("marker")
        except Exception:  # noqa: BLE001
            pass
    return frozenset(caps)


def _install_caps(key: str, caps: dict[str, tuple]) -> None:
    """把一族能力注册到 HANDLERS[(key, prop)]。

    `setdefault` 是有意的：族里已经有的**专用**实现永远优先（色条的 label、
    柱的 bar_width…）。能力层是补齐重复的那一层，不是推翻既有裁决的那一层。
    """
    for prop, handler in caps.items():
        HANDLERS.setdefault((key, prop), handler)


# ---------------------------------------------------------------------------
# 单色渐变位图（imshow 渐变 + set_clip_path 裁剪，是「形状渐变填充」的标准画法）
# ---------------------------------------------------------------------------
def _gradient_decompose(a: np.ndarray):
    """RGB(A) 数组 → (基色 rgb, 每像素与白的混合系数 s)；解不出返回 None。

    这种图的每个像素都是 `base·(1−s) + 白·s` 的凸组合（s∈[0,1]）：
    基色取离白最远的像素，逐通道反解 s 并要求通道间一致。满足者可整体换
    基色而完全保留渐变形状与 alpha；不满足（真实照片、多色图）绝不硬套。"""
    if a.ndim != 3 or a.shape[2] not in (3, 4):
        return None
    rgb = a[..., :3].astype(float)
    if rgb.size == 0:
        return None
    if a.dtype.kind in "ui" or float(np.nanmax(rgb)) > 1.0001:
        rgb = rgb / 255.0
    flat = rgb.reshape(-1, 3)
    dist = ((1.0 - flat) ** 2).sum(axis=1)
    if float(dist.max()) < 1e-3:  # 全白：没有可辨识的基色
        return None
    base = flat[int(np.argmax(dist))]
    ok = np.abs(1.0 - base) > 1e-3  # 基色为 1 的通道恒等于 1，解不出 s
    if not ok.any():
        return None
    s = (flat[:, ok] - base[ok]) / (1.0 - base[ok])
    if s.shape[1] > 1:
        spread = s.max(axis=1) - s.min(axis=1)
        if float(np.mean(spread > 0.04)) > 0.02:
            return None  # 通道间不一致 → 不是单色渐变
    sm = s.mean(axis=1)
    if float(sm.min()) < -0.04 or float(sm.max()) > 1.04:
        return None
    return base, np.clip(sm, 0.0, 1.0)


def gradient_base_hex(im) -> str | None:
    """渐变位图的基色 '#rrggbb'；不是单色渐变返回 None（字段就不出现）。

    先抽样（≤64×64）做门槛判定——真照片级 imshow 不必逐像素扫，也过不了
    一致性检查；判定通过再在**全量**数组上取精确基色：抽样步长会漏掉渐变
    最深的那一行，基色差一档，界面里显示的就不是脚本写的那个色号。"""
    a = np.asarray(im.get_array())
    if a.ndim != 3:
        return None
    sub = a[:: max(1, a.shape[0] // 64), :: max(1, a.shape[1] // 64)]
    if _gradient_decompose(np.asarray(sub)) is None:
        return None
    dec = _gradient_decompose(a)
    if dec is None:
        return None
    return mcolors.to_hex(dec[0])


def _set_image_gradient(im, v) -> None:
    """整体换渐变基色：从**原始**数组解 s 再套新基色（首改前缓存原数组——
    对着改过的数组反解，用户一旦选了近白色 s 就会退化、渐变形状回不去了）。"""
    orig = getattr(im, "_mm_gradient_orig", None)
    if orig is None:
        orig = np.array(im.get_array(), copy=True)
        im._mm_gradient_orig = orig
    a = np.asarray(orig)
    dec = _gradient_decompose(a)
    if dec is None:
        return
    _base, s = dec
    new = np.asarray(mcolors.to_rgb(v), dtype=float)
    out = (new[None, :] * (1.0 - s[:, None]) + s[:, None]).reshape(a.shape[:2] + (3,))
    if a.dtype.kind in "ui":
        result = a.copy()
        result[..., :3] = np.clip(np.rint(out * 255.0), 0, 255).astype(a.dtype)
    else:
        result = a.astype(float, copy=True)
        result[..., :3] = out
    im.set_data(result)


def _restore_image_gradient(im, orig) -> None:
    im.set_data(orig)
    if hasattr(im, "_mm_gradient_orig"):
        del im._mm_gradient_orig


HANDLERS: dict[tuple[str, str], tuple] = {
    ("text", "text"): (lambda a: a.get_text(), lambda a, v: a.set_text(str(v))),
    ("text", "fontsize"): (lambda a: a.get_fontsize(), lambda a, v: a.set_fontsize(float(v))),
    ("text", "color"): (lambda a: a.get_color(), lambda a, v: a.set_color(v)),
    ("text", "weight"): (lambda a: a.get_fontweight(), lambda a, v: a.set_fontweight(v)),
    ("text", "style"): (lambda a: a.get_fontstyle(), lambda a, v: a.set_fontstyle(v)),
    ("text", "rotation"): (lambda a: a.get_rotation(), lambda a, v: a.set_rotation(float(v))),
    ("text", "visible"): (lambda a: a.get_visible(), lambda a, v: a.set_visible(bool(v))),
    ("text", "pos_frac"): (_get_text_pos, _set_text_pos_frac),
    ("text", "pos_data"): (lambda t: t.get_position(), _set_text_pos_data),
    # 只有一键排版写（柱顶数字让开误差棒），界面不发这个字段
    ("text", "offset_pt"): (text_offset, _set_text_offset),
    ("text", "alpha"): (
        lambda a: a.get_alpha(),
        lambda a, v: a.set_alpha(None if v is None else float(v)),
    ),
    ("text", "fontfamily"): (_get_text_fontfamily, _set_text_fontfamily),
    ("text", "ha"): (lambda a: a.get_ha(), lambda a, v: a.set_ha(v)),
    ("text", "va"): (lambda a: a.get_va(), lambda a, v: a.set_va(v)),
    # getter 回**可回灌**的原样（可能是 `'normal'`），不是显示用的 1.2
    ("text", "linespacing"): (_get_text_linespacing, _set_text_linespacing),
    # 3D 轴标签（manifest 打了 _mm_axis 标记）：沿投影轴推远/拉近；2D 轴标题（_mm_pad_axis）只有排版缩图时写
    ("text", "labelpad"): (
        lambda a: float(_label_axis(a).labelpad),
        lambda a, v: setattr(_label_axis(a), "labelpad", float(v)),
    ),
    ("text", "zorder"): (lambda a: float(a.get_zorder()), lambda a, v: a.set_zorder(float(v))),
    # 背景框那一族的注册在下面（`_BBOX_PROPS`）——它们共用一个 patch，
    # 还原要能把「本来就没有框」整个还回去，所以 handler 与 restore 成对登记。
    ("text", "stroke_enabled"): (
        lambda a: bool(_stroke_state(a)["enabled"]),
        lambda a, v: _stroke_set(a, "enabled", bool(v)),
    ),
    ("text", "stroke_color"): (
        lambda a: _stroke_state(a)["color"],
        lambda a, v: _stroke_set(a, "color", v),
    ),
    ("text", "stroke_width"): (
        lambda a: float(_stroke_state(a)["width"]),
        lambda a, v: _stroke_set(a, "width", float(v)),
    ),
    # 图内独立箭头（FancyArrowPatch：脚本 add_patch 的与 annotate 的 arrow_patch
    # 同一个类）。set_color 同时写 edge+face——"-|>" 这类实心帽两者必须一致，
    # 分开暴露只会做出「帽黑杆红」的半成品。原样两色都记，撤销走 `_restore_arrow_paint`
    ("arrowpatch", "color"): (_get_arrow_paint, lambda a, v: a.set_color(v)),
    ("arrowpatch", "linewidth"): (
        lambda a: a.get_linewidth(),
        lambda a, v: a.set_linewidth(float(v)),
    ),
    ("arrowpatch", "mutation_scale"): (
        lambda a: a.get_mutation_scale(),
        lambda a, v: a.set_mutation_scale(float(v)),
    ),
    ("arrowpatch", "alpha"): (lambda a: a.get_alpha(), _set_alpha_pinned),
    ("arrowpatch", "visible"): (lambda a: a.get_visible(), lambda a, v: a.set_visible(bool(v))),
    ("arrowpatch", "zorder"): (
        lambda a: float(a.get_zorder()),
        lambda a, v: a.set_zorder(float(v)),
    ),
    # 端点与样式：位置对独立箭头与纯箭头注释开放（manifest 侧把关：有字的注释、
    # 坐标系逆算不回去的注释不出端点），样式两类都能改。原生值分别是 transform
    # 坐标的端点对（注释是 `_AnnAnchors`）/ ArrowStyle 对象 / linestyle 原值，
    # 恢复走 _RESTORE 里的专用函数
    ("arrowpatch", "endpoints_frac"): (_get_arrow_endpoints, _set_arrow_endpoints),
    # 独立形状的拖动：figure 分数（top-origin）的包围盒左下角；平移叠在 artist 级
    # transform 上（一份实现盖住整个 Patch family），原样是基准 transform。
    # **不给 `bar`**：柱是数据，位置由 x 与宽度决定，挪一根柱等于改数据。
    ("patch", "pos_frac"): (_get_patch_pos, _set_patch_pos_frac),
    ("line", "pos_frac"): (_get_patch_pos, _set_line_pos_frac),
    ("line", "points_frac"): (_get_line_points, _set_line_points_frac),
    ("collection", "pos_frac"): (_get_translated_pos, _set_translated_pos_frac),
    ("linecoll", "pos_frac"): (_get_translated_pos, _set_translated_pos_frac),
    ("image", "pos_frac"): (_get_translated_pos, _set_translated_pos_frac),
    ("patch", "size_frac"): (_get_patch_size, _set_patch_size_frac),
    # 锚定框 / 插框（ADR 0100）：cls_key 仍是 `artist`，setter 自己认类型，认不出来就抛
    ("artist", "pos_frac"): (_get_artist_pos, _set_artist_pos_frac),
    ("arrowpatch", "arrowstyle"): (lambda a: a.get_arrowstyle(), _set_arrowstyle),
    # 虚线只作用在杆上，头保持实线（`_SolidHeadRenderer`）
    ("arrowpatch", "linestyle"): (lambda a: a.get_linestyle(), _set_arrow_linestyle),
    ("line", "color"): (lambda a: a.get_color(), lambda a, v: a.set_color(v)),
    ("line", "linewidth"): (lambda a: a.get_linewidth(), lambda a, v: a.set_linewidth(float(v))),
    ("line", "linestyle"): (_get_line_ls, lambda a, v: a.set_linestyle(v)),
    ("line", "marker"): (lambda a: a.get_marker(), lambda a, v: a.set_marker(v)),
    ("line", "markersize"): (lambda a: a.get_markersize(), lambda a, v: a.set_markersize(float(v))),
    ("line", "visible"): (lambda a: a.get_visible(), lambda a, v: a.set_visible(bool(v))),
    # ---- legend: 显隐 / 边框 / 字号 / 图幅分数位置（模型在 legendmodel）----
    **legendmodel.HANDLERS_BASIC,
    # 坐标范围的 getter 回**可回灌**的表示：脚本没有显式设过范围时，那个
    # 「原样」不是一对数字，而是「自动缩放」这个**模式**。见 `_get_axes_lim`。
    ("axes", "xlim"): (_get_axes_lim("x"), _set_axes_lim("x")),
    ("axes", "ylim"): (_get_axes_lim("y"), _set_axes_lim("y")),
    # mplot3d 的第三条轴；Axes3D 上的 get/set_[xy]lim 就是 3D 版本，x / y 同一对处理器通吃
    ("axes", "zlim"): (_get_axes_lim("z"), _set_axes_lim("z")),
    # 脚本原样记 **original** 而不是画出来的 active：`aspect="equal"` 的子图与
    # 带 box_aspect 的色条轴（`fig.colorbar(im, ax=ax)`），active 是 `apply_aspect`
    # 每次 draw 从 original 现算出来的一个**结果**，不是脚本表过的态——把它回灌
    # 成 original 之后再改图幅，`apply_aspect` 会从这个已经收窄的框再算一次，
    # 与从没改过 position 的全新重放分岔（实测 6×4 改 4×6：色条轴高度 0.77 →
    # 0.34）。`set_position` 两份一起写，回灌 original 之后 active 自然重算回来。
    ("axes", "position"): (
        lambda a: list(a.get_position(original=True).bounds),
        _set_axes_position,
    ),
    ("axes", "visible"): (lambda a: a.get_visible(), lambda a, v: a.set_visible(bool(v))),
    ("image", "visible"): (lambda a: a.get_visible(), lambda a, v: a.set_visible(bool(v))),
    # 原生值 = 整个像素数组（恢复走 set_data，见 _restore_image_gradient）
    ("image", "gradient_color"): (
        lambda a: np.array(a.get_array(), copy=True),
        _set_image_gradient,
    ),
    # 单条刻度文字 + 刻度组的字号 / 颜色 / 朝向 / 显隐（模型在 tickmodel）
    **tickmodel.HANDLERS_TEXT,
    ("ticks", "fontfamily"): (_get_ticks_fontfamily, _set_ticks_fontfamily),
    # 值是**这张图对外的尺寸**：脚本按 `bbox_inches` 存盘的图是图幅（frame）的尺寸，改它 = G
    # 按同样的差值变、四边外伸不变（ADR 0098 §二）；没有 frame 时与 `set_size_inches` 逐位相同。
    # 撤销按原生英寸恢复 figsize。即使没有裁切框，英寸转毫米再转回来也可能改变末位，
    # 进而影响后续自动布局。对外编辑值仍用毫米，原值由 manifest 独立采集。
    ("figure", "size_mm"): (
        lambda f: tuple(f.get_size_inches()),
        lambda f, v: pathgeom.set_frame_size_inches(f, float(v[0]) / 25.4, float(v[1]) / 25.4),
    ),
    # 图幅用哪一个（ADR 0098 §三）：`"savefig"` = 脚本存盘时的裁切框（有的话），`"figsize"` =
    # 按 figsize。升级前就在版面上的面板带着 `"figsize"`，保持它们导出过的样子不变
    ("figure", "frame"): (
        lambda f: "figsize" if pathgeom.frame_suppressed(f) else "savefig",
        lambda f, v: pathgeom.suppress_frame(f, _frame_mode(v) == "figsize"),
    ),
    ("figure", "facecolor"): (
        lambda f: f.patch.get_facecolor(),
        lambda f, v: f.patch.set_facecolor(v),
    ),
    ("figure", "transparent"): (
        lambda f: not f.patch.get_visible(),
        lambda f, v: f.patch.set_visible(not bool(v)),
    ),
    # ---- axes: 比例 / 反转 / 缩放 / 网格 / spine / 底色 ----
    ("axes", "xscale"): _X_SCALE,
    ("axes", "yscale"): _Y_SCALE,
    ("axes", "invert_x"): (lambda a: bool(a.xaxis_inverted()), _mk_set_invert("x")),
    ("axes", "invert_y"): (lambda a: bool(a.yaxis_inverted()), _mk_set_invert("y")),
    ("axes", "aspect"): (lambda a: a.get_aspect(), _set_aspect),
    **spinemodel.HANDLERS_STYLE,
    # A waterfall layer paints its brush on the back wall, so that patch owns the colour.
    ("axes", "facecolor"): (
        lambda a: getattr(a, "tv_back_wall", a.patch).get_facecolor(),
        lambda a, v: getattr(a, "tv_back_wall", a).set_facecolor(v),
    ),
    ("axes", "grid_x"): (
        lambda a: _grid_visible(a, "x"),
        lambda a, v: a.grid(visible=bool(v), axis="x"),
    ),
    ("axes", "grid_y"): (
        lambda a: _grid_visible(a, "y"),
        lambda a, v: a.grid(visible=bool(v), axis="y"),
    ),
    ("axes", "grid_color"): (
        _grid_original("grid_color"),
        lambda a, v: a.tick_params(axis="both", which="both", grid_color=v),
    ),
    ("axes", "grid_linestyle"): (
        _grid_original("grid_linestyle"),
        lambda a, v: a.tick_params(axis="both", which="both", grid_linestyle=str(v)),
    ),
    ("axes", "grid_linewidth"): (
        _grid_original("grid_linewidth"),
        lambda a, v: a.tick_params(axis="both", which="both", grid_linewidth=float(v)),
    ),
    ("axes", "grid_alpha"): (
        _grid_original("grid_alpha"),
        lambda a, v: a.tick_params(
            axis="both", which="both", grid_alpha=(None if v is None else float(v))
        ),
    ),
    # ---- axes: 刻度线四边开关（issue #92；机制在 tickmodel）----
    **tickmodel.HANDLERS_SIDES,
    # 边框显隐 + 颜色 / 线宽的「全部」档（模型在 spinemodel，应用顺序不影响结果）
    **spinemodel.HANDLERS_VISIBILITY,
    # ---- axes3d: 视角 / 网格（manifest 只对 3D 轴放出这些字段）----
    ("axes", "angular_axis_position"): (
        lambda a: a.angular_axis_position,
        lambda a, v: a.set_angular_axis_position(v),
    ),
    ("axes", "elev"): (_view3d_get("elev"), _view3d_set("elev")),
    ("axes", "azim"): (_view3d_get("azim"), _view3d_set("azim")),
    ("axes", "roll"): (_view3d_get("roll"), _view3d_set("roll")),
    ("axes", "grid_visible"): (
        lambda a: (
            _grid_visible(a, "x")
            if getattr(a, "shared_major_grid", False)
            else bool(getattr(a, "_draw_grid", True))
        ),
        lambda a, v: a.grid(bool(v)),
    ),
    ("axes", "proj_type"): (
        lambda a: str(getattr(a, "_proj_type", "persp")),
        lambda a, v: a.set_proj_type(str(v)),
    ),
    # ---- axes3d: 轴箭头（隐藏原生轴线，按当前投影的盒边画带箭头的轴）----
    ("axes", "axis_arrows"): (_axis_arrows_on, _set_axis_arrows),
    ("axes", "arrow_color"): _mk_arrow_style_handler("color", lambda p, v: p.set_color(v)),
    ("axes", "arrow_width"): _mk_arrow_style_handler(
        "width", lambda p, v: p.set_linewidth(float(v))
    ),
    ("axes", "arrow_head"): _mk_arrow_style_handler(
        "head", lambda p, v: p.set_mutation_scale(float(v))
    ),
    # ---- image: 颜色映射 / 显示 ----
    ("image", "cmap"): (lambda a: a.get_cmap(), _set_member_cmap),
    ("image", "vmin"): (
        lambda a: a.get_clim()[0],
        lambda a, v: a.set_clim(vmin=(None if v is None else float(v))),
    ),
    ("image", "vmax"): (
        lambda a: a.get_clim()[1],
        lambda a, v: a.set_clim(vmax=(None if v is None else float(v))),
    ),
    ("image", "interpolation"): (
        lambda a: a.get_interpolation(),
        lambda a, v: a.set_interpolation(str(v)),
    ),
    ("image", "alpha"): (
        lambda a: a.get_alpha(),
        lambda a, v: a.set_alpha(None if v is None else float(v)),
    ),
    ("image", "origin"): (lambda a: a.origin, _set_image_origin),
    ("image", "zorder"): (lambda a: float(a.get_zorder()), lambda a, v: a.set_zorder(float(v))),
    # ---- line: 标签 / 透明度 / 层级 / marker 颜色 ----
    ("line", "label"): (lambda a: str(a.get_label()), lambda a, v: a.set_label(str(v))),
    ("line", "alpha"): (
        lambda a: a.get_alpha(),
        lambda a, v: a.set_alpha(None if v is None else float(v)),
    ),
    ("line", "zorder"): (lambda a: float(a.get_zorder()), lambda a, v: a.set_zorder(float(v))),
    # marker 的两个颜色：getter 回**原始设定**（可能是 `'auto'`），不是
    # `get_marker*color()` 解析出来的那个具体色，见 `_get_marker_color`。
    ("line", "markerfacecolor"): (
        _get_marker_color("_markerfacecolor", "get_markerfacecolor"),
        _set_marker_face,
    ),
    ("line", "markeredgecolor"): (
        _get_marker_color("_markeredgecolor", "get_markeredgecolor"),
        lambda a, v: a.set_markeredgecolor(v),
    ),
    # ---- collection / patch / bar 的通用属性走能力层（见 _install_caps 那一节）；
    # 这里只留族里的**专用**契约 ----
    # ---- 线组 LineCollection（hlines/vlines、stem、eventplot、streamplot）----
    # 它**不**走能力层：对外那套 prop 名（`color` 而不是 edgecolor）是已经
    # 发出去的契约，与 Collection 族并不同名。
    #
    # **只开样式，不开数据**：几条线、落在哪，是脚本的数据，改它该回代码
    # （与 3D 盒内属性、散点数据同一条产品边界）。
    #
    # getter 一律 `.copy()`：`get_color()` / `get_linewidths()` **把内部对象
    # 本身交出来**（实测 `get_color() is get_color()` 为 True，两个 matplotlib
    # 版本一致），存进 `originals` 就是存了一个活引用。**今天还咬不到人**
    # ——`set_color` / `set_linewidth` 是整个替换那个数组而不是原地改，所以
    # 拿未拷贝的旧引用还原，结果目前是对的（也实测过）。但那是 matplotlib 的
    # 实现细节、不是它承诺的契约（那个数组 `flags.writeable` 是 True），而
    # `originals` 存错一次的后果是撤销回不到原样。拷一份的代价是几个浮点数。
    # 与 `_COLLECTION_CAPS` 那一族的 `.copy()` 同一个理由。
    #
    # 只改 RGB 时保留源颜色的逐段 alpha（`_rgb_keeping_source_alpha`）。它读的是颜色**设定**
    # （`_original_edgecolor`），所以 getter 回灌的也必须是设定而不是解析后的数组：脚本带标量
    # alpha 时 `get_color()` 已被 `_alpha` 抹平，回灌它，撤销后逐段 alpha 就再也找不回来了。
    ("linecoll", "color"): (
        lambda a: _fresh_copy(_get_coll_edgecolor(a)),
        lambda a, v: a.set_color(_rgb_keeping_source_alpha(a, _get_coll_edgecolor(a), v)),
    ),
    ("linecoll", "linewidth"): (lambda a: a.get_linewidths().copy(), _set_collection_lw),
    ("linecoll", "linestyle"): (_get_linecoll_ls, _set_linecoll_ls),
    # LineCollection 是 Collection：`set_alpha` 同样重解析花纹色（#956）
    ("linecoll", "alpha"): (lambda a: a.get_alpha(), _set_alpha_pinned),
    ("linecoll", "zorder"): (lambda a: float(a.get_zorder()), lambda a, v: a.set_zorder(float(v))),
    ("linecoll", "visible"): (lambda a: a.get_visible(), lambda a, v: a.set_visible(bool(v))),
    # ---- legend: 预设位置 / 外侧锚点 / 标题 / 边框样式（模型在 legendmodel）----
    **legendmodel.HANDLERS_LAYOUT,
    # ---- ticks: 方向 / 长度 / 线宽 / 数字格式（模型在 tickmodel）----
    **tickmodel.HANDLERS_MARKS,
    # ---- colorbar（ColorbarProxy 伪元素；模型在 colorbarmodel）----
    **colorbarmodel.HANDLERS,
}

# 系列伪元素：统一应用、按成员还原（restore 函数暂存，随后并入 _RESTORE）
_PENDING_RESTORES: dict[tuple[str, str], object] = {}

for _prop, _g1, _s1 in [
    ("facecolor", _get_patch_facecolor, _set_patch_facecolor),  # 模式而非值，见 `_PatchFace`
    ("edgecolor", _get_patch_edgecolor, _set_patch_edgecolor),  # 模式而非值，见 `_PatchEdge`
    ("linewidth", lambda r: float(r.get_linewidth()), lambda r, v: r.set_linewidth(float(v))),
    ("hatch", _CAP_HATCH[0], _CAP_HATCH[1]),
    ("hatch_linewidth", _get_hatch_linewidth, _set_hatch_linewidth),
    ("hatchcolor", _get_hatchcolor, _set_hatchcolor),
    ("alpha", _CAP_ALPHA[0], _CAP_ALPHA[1]),  # 柱是 Patch：同样要在重解析前钉住花纹色
    ("visible", lambda r: r.get_visible(), lambda r, v: r.set_visible(bool(v))),
    ("zorder", lambda r: float(r.get_zorder()), lambda r, v: r.set_zorder(float(v))),
    ("bar_width", _bar_width_get, _bar_width_set),
    ("bar_shape", lambda r: r.get_bar_shape(), lambda r, v: r.set_bar_shape(v)),
    ("bar_thickness", _bar_thickness_get, _bar_thickness_set),
]:
    _h, _r = _bar_handler(_g1, _s1)
    HANDLERS[("bar_series", _prop)] = _h
    _PENDING_RESTORES[("bar_series", _prop)] = _r
HANDLERS[("bar_series", "label")] = (
    lambda g: str(g.container.get_label()) if g.container is not None else "",
    lambda g, v: g.container.set_label(str(v)) if g.container is not None else None,
)

for _prop, _pair in [
    ("color", _eb_color_handler()),
    ("ecolor", _eb_ecolor_handler()),
    (
        "linewidth",
        _eb_handler(
            lambda a: a.get_linewidth(), lambda a, v: a.set_linewidth(v), errorbar_linewidth_members
        ),
    ),
    (
        "capsize",
        _eb_cap_handler(
            "_tv_capsize",
            lambda a: float(a.get_markersize()),
            lambda a, v: a.set_markersize(float(v)),
        ),
    ),
    (
        "cap_thickness",
        _eb_cap_handler(
            "_tv_capthick",
            lambda a: float(a.get_markeredgewidth()),
            lambda a, v: a.set_markeredgewidth(float(v)),
        ),
    ),
    (
        "alpha",
        _eb_handler(
            lambda a: a.get_alpha(), lambda a, v: a.set_alpha(None if v is None else float(v))
        ),
    ),
    ("visible", _eb_handler(lambda a: a.get_visible(), lambda a, v: a.set_visible(bool(v)))),
]:
    HANDLERS[("errorbar", _prop)] = _pair[0]
    _PENDING_RESTORES[("errorbar", _prop)] = _pair[1]


# ---------------------------------------------------------------------------
# stem 系列（StemContainer）：markerline(Line2D) + stemlines(LineCollection)
#   + baseline(Line2D)。三个成员两种类型，但用到的 setter 全是 Artist 或
# 两族的公共 API（set_color / set_linewidth / set_alpha / set_visible），所以
# 复用误差棒那套「统一应用、按成员列表还原」的组合器就够——不需要为它再写
# 一个 handler 家族。
#
# 为什么必须做成容器而不是让成员各自登记：`ax.stem()` 在用户眼里是**一个**
# 数据系列。不消费成员的话 markerline 与 baseline 会变成两条无名「曲线」、
# 而 stemlines 那条 LineCollection 是茎本身——三样东西各改各的，改完还对不齐。
# ---------------------------------------------------------------------------
def _stem_stems(grp):
    return grp.artists["stems"]


def _stem_markers(grp):
    m = grp.artists.get("marker")
    return [m] if m is not None else []


def _stem_marker_get(a):
    return str(a.get_marker())


for _prop, _pair in [
    ("color", _eb_handler(lambda a: a.get_color(), lambda a, v: a.set_color(v))),
    (
        "linewidth",
        _eb_handler(lambda a: a.get_linewidth(), lambda a, v: a.set_linewidth(v), _stem_stems),
    ),
    # 茎是 LineCollection，所以线型必须走**未缩放**规格：`get_linestyle()` 回的
    # 是按线宽缩放过的 dash，`set_linestyle()` 会再缩一遍，每撤销一次疏一档
    # （实测 `ax.stem(..., linefmt="--")` 在默认 lw=1.5 下 5.55 → 8.325 → 12.49）。
    # 判据与理由在 `_get_linecoll_ls`——那一族已经修过，这里是同一个坑的第二个入口。
    ("linestyle", _eb_handler(_get_linecoll_ls, _set_linecoll_ls, _stem_stems)),
    ("marker", _eb_handler(_stem_marker_get, lambda a, v: a.set_marker(str(v)), _stem_markers)),
    (
        "markersize",
        _eb_handler(
            lambda a: float(a.get_markersize()),
            lambda a, v: a.set_markersize(float(v)),
            _stem_markers,
        ),
    ),
    (
        "alpha",
        _eb_handler(
            lambda a: a.get_alpha(), lambda a, v: a.set_alpha(None if v is None else float(v))
        ),
    ),
    ("visible", _eb_handler(lambda a: a.get_visible(), lambda a, v: a.set_visible(bool(v)))),
    ("zorder", _eb_handler(lambda a: float(a.get_zorder()), lambda a, v: a.set_zorder(float(v)))),
]:
    HANDLERS[("stem_series", _prop)] = _pair[0]
    _PENDING_RESTORES[("stem_series", _prop)] = _pair[1]

HANDLERS[("stem_series", "label")] = (
    lambda g: str(g.container.get_label()) if g.container is not None else "",
    lambda g, v: g.container.set_label(str(v)) if g.container is not None else None,
)

# ---- 能力层落地：一族一份实现，注册给对应的 family key ----
# `_install_caps` 用 setdefault，所以上面所有**专用**契约（色条的 label、
# 柱的 bar_width、箭头的端点…）都优先，这一步只补齐族里通用的那些。
_install_caps("collection", _COLLECTION_CAPS)
for _k in ("patch", "bar"):
    _install_caps(_k, _PATCH_CAPS)
_install_caps("artist", _GENERIC_CAPS)

# 3D 轴线 / 背景面板：作用于 x/y/z 三条轴，原值按轴列表还原
for _prop, _g3, _s3 in [
    ("axline_color", lambda ax: ax.line.get_color(), lambda ax, v: ax.line.set_color(v)),
    (
        "axline_width",
        lambda ax: float(ax.line.get_linewidth()),
        lambda ax, v: ax.line.set_linewidth(float(v)),
    ),
    (
        "pane_visible",
        lambda ax: bool(ax.pane.get_visible()),
        lambda ax, v: ax.pane.set_visible(bool(v)),
    ),
    ("pane_color", lambda ax: ax.pane.get_facecolor(), lambda ax, v: ax.pane.set_facecolor(v)),
]:
    _h3, _r3 = _tri_handler(_g3, _s3)
    HANDLERS[("axes", _prop)] = _h3
    _PENDING_RESTORES[("axes", _prop)] = _r3

# 恢复原值时 pos_frac / loc_frac 的原生值需要走原生 setter。
# 标了 `_needs_state` 的 restore 函数额外收一个 state（与 setter 同一约定）。
_RESTORE: dict[tuple[str, str], object] = {
    ("collection", "marker"): _restore_scatter_marker,
    ("arrowpatch", "endpoints_frac"): _restore_arrow_endpoints,
    ("patch", "pos_frac"): _restore_patch_pos,
    ("line", "pos_frac"): _restore_line_pos,
    ("line", "markerfacecolor"): _restore_marker_face,
    ("line", "points_frac"): _restore_line_points,
    ("collection", "pos_frac"): _restore_translated_pos,
    ("linecoll", "pos_frac"): _restore_translated_pos,
    ("image", "pos_frac"): _restore_translated_pos,
    ("patch", "size_frac"): _restore_patch_size,
    ("artist", "pos_frac"): _restore_artist_pos,
    ("arrowpatch", "arrowstyle"): lambda a, orig: a.set_arrowstyle(orig),
    ("arrowpatch", "linestyle"): _restore_arrow_linestyle,
    ("arrowpatch", "color"): _restore_arrow_paint,
    ("text", "pos_frac"): _restore_text_pos,
    ("text", "fontfamily"): _restore_text_fontfamily,
    ("ticks", "fontfamily"): _restore_ticks_fontfamily,
    ("image", "gradient_color"): _restore_image_gradient,
    # 位置模型的三条：见 legendmodel.RESTORE（随下面的 _RESTORE.update 并入）
    # 还原脚本原样：不过 `_set_axes_position` 的 guard——tight 引擎下还原是无害
    # 的（它本来就要把位置算回去），在 undo 路上抛只会平白多一条 warning
    ("axes", "position"): _restore_axes_position,
    ("axes", "xscale"): _RESTORE_X_SCALE,
    ("axes", "yscale"): _RESTORE_Y_SCALE,
    ("figure", "size_mm"): lambda f, v: f.set_size_inches(v, forward=False),
}
_RESTORE.update(tickmodel.RESTORE)
_RESTORE.update(colorbarmodel.RESTORE)
_RESTORE[("collection", "cmap")] = _restore_member_cmap
_RESTORE[("image", "cmap")] = _restore_member_cmap
_RESTORE.update(legendmodel.RESTORE)
_RESTORE.update(spinemodel.RESTORE)
for _gk in _GRID_KW:
    _RESTORE[("axes", _gk)] = _grid_restore(_gk)


# 图例拖动（`loc_frac`）挂进布局引擎那张 pin 表（ADR 0100）：条目模型本身在
# `legendmodel`（族模块是叶子，不认识布局引擎），登记与撤销在这里包一层
_legend_frac_get, _legend_frac_set = HANDLERS[("legend", "loc_frac")]
_legend_frac_restore = _RESTORE[("legend", "loc_frac")]


def _set_legend_loc_frac(leg, v) -> None:
    # 先校验再进位置模型：`_legend_frac_set` 先把值写进槽位、清掉锚框，才在取第二个坐标时抛
    x, y = _drag_value(v, 2)
    _legend_frac_set(leg, [x, y])
    fig = leg.get_figure()
    if fig is not None:
        _text_pins(fig)[leg] = ((x, y), None)
        _ensure_text_pin_hook(fig)


def _restore_legend_loc_frac(leg, orig) -> None:
    fig = leg.get_figure()
    if fig is not None:
        _text_pins(fig).pop(leg, None)
    _legend_frac_restore(leg, orig)


HANDLERS[("legend", "loc_frac")] = (_legend_frac_get, _set_legend_loc_frac)
_RESTORE[("legend", "loc_frac")] = _restore_legend_loc_frac
# ---------------------------------------------------------------------------
# 背景框（bbox_*）：六条 prop 写的是**同一个 patch**，而那个 patch 可能是被
# 第一条 override 现建出来的。所以 handler 与 restore 必须成对登记——
# 详见 `_bbox_handler` 的抬头。
# ---------------------------------------------------------------------------
#: prop → (读, 写)。**默认值不在这儿**，在 `BBOX_DEFAULTS`（唯一出处）。
_BBOX_PROPS = {
    "bbox_visible": (lambda p: bool(p.get_visible()), lambda p, v: p.set_visible(bool(v))),
    "bbox_facecolor": (lambda p: p.get_facecolor(), lambda p, v: p.set_facecolor(v)),
    "bbox_edgecolor": (lambda p: p.get_edgecolor(), lambda p, v: p.set_edgecolor(v)),
    "bbox_linewidth": (lambda p: float(p.get_linewidth()), lambda p, v: p.set_linewidth(float(v))),
    # 背景框是 FancyBboxPatch：3.11 的 `Patch.set_alpha` 会按此刻的 rc 重解析花纹色（#956）
    "bbox_alpha": (lambda p: p.get_alpha(), _set_alpha_pinned),
    "bbox_pad": (lambda p: _boxstyle_info(p)[0], lambda p, v: _boxstyle_set(p, pad=v)),
    "bbox_rounded": (lambda p: _boxstyle_info(p)[1], lambda p, v: _boxstyle_set(p, rounded=v)),
    "bbox_centering": (
        _boxstyle_centering,
        lambda p, v: _boxstyle_set(p, centering=_centering_value(v)),
    ),
}
for _bp, (_bread, _bwrite) in _BBOX_PROPS.items():
    _bpair, _brestore = _bbox_handler(_bread, _bwrite, BBOX_DEFAULTS[_bp])
    HANDLERS[("text", _bp)] = _bpair
    _RESTORE[("text", _bp)] = _brestore
# `bbox_visible=False` 不该为了「关」而现建一个 patch（本来就没有框时它是
# no-op）。其余五条落下时现建的框**不可见**，显隐只有这一条开关管（#412）。
HANDLERS[("text", "bbox_visible")] = (HANDLERS[("text", "bbox_visible")][0], _set_bbox_visible)

# ---------------------------------------------------------------------------
# 项目级「文字上下居中」（ADR 0241 分期 3）：图级 override `figure.text_box_centering`。新建项目的前端给每张图
# 落一条 `glyph`；没有这条 = 旧项目，什么都不变。它不是别名组：要管的是「此刻图里所有脚本原样是 round / square
# 的框」，组员随文字、图例重建、图内副本、现建的框而变，按此刻的图现算最直接。
#
# **每轮 apply 都从「没有项目默认」的样子起算**：开头把上一轮默认带上的框撤回（`_default_centering_clear`），
# 整轮落定之后再按此刻的图与这一轮的 patch 表重新带上（`_default_centering_apply`）。于是单个框的
# `bbox_centering` 采原样时永远采到脚本原样（与冷重放同一个值），撤掉它也自然回到项目默认——热态 == 全量重放。
# 同源：块 `scriptadjust._bbox_default`。
# ---------------------------------------------------------------------------
_FIG_CENTERING = "_mm_text_box_centering"
#: 框上的记号：这一份居中是项目默认带上的（不是单个框的 override）。
_IMPLICIT_CENTERING = "_mm_implicit_centering"
#: 项目默认只管脚本原样就是这两种的框（**确切类型**：子类、larrow 等自定义样式是用户自己处理过的，不动）。
_DEFAULT_CENTERED_STYLES = (BoxStyle.Round, BoxStyle.Square)
#: 图上的记号：上一轮项目默认带上过至少一个框（没有就不必遍历去撤）。
_IMPLICIT_ANY = "_mm_implicit_centering_any"


def _figure_texts(fig) -> list:
    """图里全部 `Text`（`findobj` 与块同一种遍历）。**只在用到项目默认时才走**：遍历会调用脚本可能改写过的
    `get_children`（ADR 0150 的配对判定要求零 override 时不碰它们）；改写坏了的遍历会抛——那就当没有可管的框，
    块里同样退回（`scriptadjust._bbox_default`）。"""
    try:
        return fig.findobj(Text)
    except Exception:  # noqa: BLE001 — 脚本的 Artist 子类坏了不该让整张图画不出来
        return []


HANDLERS[("figure", "text_box_centering")] = (
    lambda f: getattr(f, _FIG_CENTERING, "layout"),
    lambda f, v: setattr(f, _FIG_CENTERING, _centering_value(v)),
)


def _default_centering_clear(fig) -> None:
    """撤回上一轮项目默认带上的居中（框回到脚本原样的样式类型，内边距 / 圆角不动）。"""
    if not getattr(fig, _IMPLICIT_ANY, False):
        return
    setattr(fig, _IMPLICIT_ANY, False)
    for t in _figure_texts(fig):
        p = t.get_bbox_patch()
        if p is not None and getattr(p, _IMPLICIT_CENTERING, False):
            setattr(p, _IMPLICIT_CENTERING, False)
            _boxstyle_set(p, centering="layout")


def _default_centering_apply(state, new: dict) -> None:
    """项目默认是 `glyph` 时，给图里每个脚本原样是 round / square、且这一轮没有单个框 `bbox_centering` 的框带上居中。"""
    fig = state.fig
    if getattr(fig, _FIG_CENTERING, "layout") != "glyph":
        return
    own = {
        id(a)
        for gid, prop in new
        if prop == "bbox_centering" and (a := state.resolve(gid)) is not None
    }
    for t in _figure_texts(fig):
        p = t.get_bbox_patch()
        if p is None or id(t) in own:
            continue
        if type(_script_boxstyle(p)) not in _DEFAULT_CENTERED_STYLES:
            continue
        setattr(p, _BBOX_TEXT, t)
        _boxstyle_set(p, centering="glyph")
        setattr(p, _IMPLICIT_CENTERING, True)
        setattr(fig, _IMPLICIT_ANY, True)


# ---------------------------------------------------------------------------
# 图例项（legend_text）= 一段文字 + 一个条目。文字那半**逐条镜像** text 的
# handler / restore（同一份实现，不抄第二遍）；条目那半是自己的：示意线
# 样式、绑定、隐藏。`visible` 被条目级的实现盖掉——隐藏一个图例项是把整项
# 从图例盒里拿掉（示意线与文字一起），不是只让文字消失、留一个空行。
# ---------------------------------------------------------------------------
for (_k, _p), _h in list(HANDLERS.items()):
    if _k == "text":
        HANDLERS.setdefault(("legend_text", _p), _h)
for (_k, _p), _r in list(_RESTORE.items()):
    if _k == "text":
        _RESTORE.setdefault(("legend_text", _p), _r)
HANDLERS[("legend_text", "visible")] = (
    legendmodel._entry_visible_get,
    legendmodel._entry_visible_set,
)
HANDLERS[("legend_text", "binding")] = (
    legendmodel._entry_binding_get,
    legendmodel._entry_binding_set,
)
for _p in legendmodel.LEGEND_ENTRY_STYLE_PROPS:
    HANDLERS[("legend_text", _p)] = legendmodel._mk_entry_handle_handler(_p)

_RESTORE.update(_PENDING_RESTORES)


# ---------------------------------------------------------------------------
# 图内副本（ADR 0207）：`{gid: "<宿主>.copy_<8 位>", prop: "copy_of", value: {src, text, at}}`
#
# 这是 override 里唯一**新增** artist 的一类（3D 轴箭头是改造已有的轴）。副本 = 一段普通 `Text`：
# `Text(*at, text)` + `update_from(源)` + 宿主的变换（子图 `transAxes` / 整图 `transFigure`），
# `set_clip_on(False)` + `set_in_layout(False)`（不参与布局引擎，布局输入与没有副本时逐位相同），
# 私有标记 `_mm_copy = gid`。之后对副本 gid 的一切修改都是普通 text override，走既有 HANDLERS。
#
# **为什么不走 `_apply` 里「先 resolve 再找 handler」的常规路**：副本的 gid 在它被创建之前解不出对象。
# `_apply` 在 resolve 之前对 `copy_of` 单走 `_ensure_copy`（创建 / 复用 / 值变了就重建），随后与别的
# prop 一样经 `HANDLERS` → `state.applied` / `originals` 记账；还原走 `_RESTORE`（`_restore_copy`）。
#
# **加进宿主的方式**：`host.add_artist(t)`（公开 API，3D 轴箭头同一先例）。子图里它仍出现在
# `ax.texts`（按类型过滤）、排在脚本的文字之后；整图上它进 `fig.artists` 而不是 `fig.texts`——
# 所以 `fig.texts_j` 的序号永远不被副本挤动，用 `fig.texts.append` 反而要手补 `_remove_method` 与
# figure 归属这两件私有的事。`instrument` 的按序登记跳过带 `_mm_copy` 的 artist（见 manifest）。
# ---------------------------------------------------------------------------
COPY_PROP = "copy_of"
#: 副本登记名的尾巴（`manifest._relabel` 换字时保留它）
COPY_LABEL_SUFFIX = " 的副本"
_COPY_GID = re.compile(r"^(axes_\d+|fig)\.copy_[a-z0-9]{8}$")
#: 元素表登记函数（`manifest._register`）：manifest 在 import 时登记进来（反过来 import 会成环）
_ELEMENT_REGISTRAR = None


def set_element_registrar(registrar) -> None:
    global _ELEMENT_REGISTRAR
    _ELEMENT_REGISTRAR = registrar


def _copy_value(value) -> dict:
    """规范化 `copy_of` 的值；形状不对就抛（落成「应用失败」warning）。"""
    if not isinstance(value, dict):
        raise ValueError("copy_of 的值必须是 {src, text, at}")
    src, text, at = value.get("src"), value.get("text"), value.get("at")
    if not isinstance(src, str) or not src or not isinstance(text, str):
        raise ValueError("copy_of 需要字符串 src 与 text")
    if not (
        isinstance(at, (list, tuple))
        and len(at) == 2
        and all(
            isinstance(v, numbers.Real) and not isinstance(v, bool) and math.isfinite(v) for v in at
        )
    ):
        raise ValueError("copy_of.at 必须是两个有限数 [x, y]")
    return {"src": src, "text": text, "at": [float(at[0]), float(at[1])]}


def _copy_source_supported(host_gid: str, src_gid: str) -> bool:
    """第一期能当源的 gid 形状：宿主子图的标题 / 轴标题 / `ax.texts`，或整图的 `fig.texts`。"""
    if host_gid == "fig":
        return re.fullmatch(r"fig\.texts_\d+", src_gid) is not None
    pat = re.escape(host_gid) + r"\.(?:title|title_left|title_right|xlabel|ylabel|texts_\d+)"
    return re.fullmatch(pat, src_gid) is not None


def _drop_copy(state: FigState, gid: str, *, purge: bool = False) -> None:
    """摘掉副本：从图上 `remove()`，并从 index / 元素表 / identity 摘掉。

    `purge=True`（值变了要重建）时连这个 gid 上所有已应用修改的账一起清：新对象是全新的，
    旧对象上的 applied / originals 对它不再成立。还原路径不清（`_apply` 的还原循环自己销账）。"""
    t = state.index.pop(gid, None)
    if t is not None:
        t.remove()
        state.elements[:] = [e for e in state.elements if e["artist"] is not t]
    state.identity.pop(gid, None)
    if state.pristine_fields is not None:
        state.pristine_fields.pop(gid, None)
    state.index_generation += 1
    if purge:
        for k in [k for k in state.applied if k[0] == gid]:
            _forget_key(state, k)


def _forget_key(state: FigState, key: tuple) -> None:
    state.applied.pop(key, None)
    state.originals.pop(key, None)
    state.original_values.pop(key, None)
    state.alias_seeded.discard(key)
    state.unrestored.discard(key)


def _ensure_copy(state: FigState, gid: str, value, warnings: list[str]):
    """让 `gid` 这个副本按 `value` 存在于图上。返回 `(artist | None, created)`。

    已存在且值相同 → 原样复用；值不同 → 摘掉重建。不支持 / 源不在 → 记 warning 返回 `(None, False)`，
    不抛（与别的 prop 同一出口：一条 warning 阻断写回，界面列为失效修改）。"""
    cur = state.index.get(gid)
    spec = _copy_value(value)
    if cur is not None and getattr(cur, "_mm_copy", None) == gid:
        if getattr(cur, "_mm_copy_value", None) == spec:
            return cur, False
        _drop_copy(state, gid, purge=True)
    m = _COPY_GID.match(gid)
    host_gid = m.group(1) if m else ""
    host = state.fig if host_gid == "fig" else state.index.get(host_gid)
    if m is None or (host_gid != "fig" and not isinstance(host, Axes)):
        if m is not None and host is None:
            warnings.append(f"元素不存在（脚本可能已改动）: {gid}")
        else:
            warnings.append(f"属性不支持: {gid}.{COPY_PROP}")
        return None, False
    if host_gid != "fig" and (getattr(host, "name", "") == "3d" or host in state.colorbar_axes):
        warnings.append(f"属性不支持: {gid}.{COPY_PROP}")
        return None, False
    src_gid = spec["src"]
    if not _copy_source_supported(host_gid, src_gid):
        warnings.append(f"属性不支持: {gid}.{COPY_PROP}")
        return None, False
    src = state.index.get(src_gid)
    if src is None:
        warnings.append(f"元素不存在（脚本可能已改动）: {src_gid}")
        return None, False
    if _cls_key(src) != "text" or getattr(src, "_mm_copy", None):
        warnings.append(f"属性不支持: {gid}.{COPY_PROP}")
        return None, False

    # `instrument` 重跑（native 屏障 rebase）清空了登记表、而副本还画在图上：再建一个之前先把这个 gid 的旧副本摘干净，
    # 不然同一个 gid 在图上有两段字
    for old in [c for c in host.get_children() if getattr(c, "_mm_copy", None) == gid]:
        old.remove()
    t = Text(spec["at"][0], spec["at"][1], spec["text"])
    t.update_from(src)  # 字体 / 颜色 / 对齐 / 转角 / 可见 / alpha / 描边特效（样式按引用）
    # `update_from` 不管的几项：轴标题的 `rotation_mode='anchor'` 不抄的话竖排标题的锚点语义变了
    t.set_rotation_mode(src.get_rotation_mode())
    t.set_zorder(src.get_zorder())
    t.set_wrap(src.get_wrap())
    t.set_parse_math(src.get_parse_math())
    t.set_label("")  # `update_from` 把源的 label 也抄了过来
    t.set_path_effects(list(src.get_path_effects()))
    bp = src.get_bbox_patch()
    # 底框同口径：源上的底框若是 Tavotto 现建的（`_mm_bbox_created`）= 脚本原样没有，副本也不带
    if bp is not None and not getattr(src, "_mm_bbox_created", False):
        t.set_bbox(
            {
                # 脚本原样的框样式：热会话里源的样式可能已被改过（冷重放里副本先于样式修改建出）
                "boxstyle": _script_boxstyle(bp),
                "facecolor": bp.get_facecolor(),
                "edgecolor": bp.get_edgecolor(),
                "linewidth": bp.get_linewidth(),
                "linestyle": bp.get_linestyle(),
                "alpha": bp.get_alpha(),
                # 脚本写了 `bbox=dict(visible=False)` 的底框是藏着的：不抄这一项，副本会凭空多出一个看得见的框，
                # 而且「先把源的底框打开、再加副本」在热态（原样落回副本）与冷重放（副本先建）间分岔（Codex #2152）
                "visible": bp.get_visible(),
            }
        )
    # **样式按引用的是「脚本原样的源」，不是此刻的源**：冷重放里 `copy_of`（`_RANK_COPY`）先于源上的样式修改，
    # 副本抄到的是脚本原样；热会话里源可能早被改过，`update_from` 抄到的是改过的样子。把源上已应用的文字样式
    # 按它们各自记下的原样落回副本（`text` 副本自己有、`pos_frac` 位置归 `at`），两边就是同一个副本。
    for (g, prop), orig in list(state.originals.items()):
        if (
            g != src_gid
            or (g, prop) not in state.applied
            or prop in ("text", COPY_PROP, "pos_frac")
        ):
            continue
        if prop in _BBOX_PROPS:
            # 底框六条写同一个 patch，还原函数要数「源上还剩几条」（状态耦合）——这里只把脚本原样的值写回副本自己的框
            if t.get_bbox_patch() is not None and orig is not _NO_BBOX:
                _BBOX_PROPS[prop][1](t.get_bbox_patch(), orig)
            continue
        restore = _RESTORE.get(("text", prop))
        fn = restore if restore is not None else HANDLERS[("text", prop)][1]
        if getattr(fn, "_needs_state", False):
            fn(t, orig, state)
        else:
            fn(t, orig)
    t.set_transform(state.fig.transFigure if host_gid == "fig" else host.transAxes)
    host.add_artist(t)
    t.set_clip_on(False)  # `add_artist` 会补上子图的裁剪路径；副本可以落在子图外
    t.set_in_layout(False)
    t._mm_copy = gid  # noqa: SLF001
    t._mm_copy_value = spec  # noqa: SLF001
    role = next((e["role"] for e in state.elements if e["artist"] is src), "text")
    src_label = next((e["label"] for e in state.elements if e["artist"] is src), "文字")
    if _ELEMENT_REGISTRAR is None:
        raise RuntimeError("元素登记函数未接线（manifest 没有 import）")
    _ELEMENT_REGISTRAR(state, gid, t, role, f"{src_label}{COPY_LABEL_SUFFIX}", draggable=True)
    state.index_generation += 1
    return t, True


def _get_copy(a):
    return dict(a._mm_copy_value)  # noqa: SLF001


def _set_copy(a, v) -> None:
    """创建在 `_ensure_copy`；到这里只核对「解出来的就是按这个值建的那个副本」。"""
    if getattr(a, "_mm_copy_value", None) != _copy_value(v):
        raise RuntimeError("副本与 copy_of 的值不一致")


def _restore_copy(a, orig, state: FigState) -> None:
    """撤销 / 删掉 `copy_of` = 把副本摘掉。这个 gid 上其余修改的账由还原循环自己销。"""
    _drop_copy(state, a._mm_copy)  # noqa: SLF001


_restore_copy._needs_state = True  # noqa: SLF001
HANDLERS[("text", COPY_PROP)] = (_get_copy, _set_copy)
_RESTORE[("text", COPY_PROP)] = _restore_copy


#: manifest 里颜色字段的「没有颜色」取值：alpha 为 0 的颜色（`'none'`、没设边色的 patch、
#: `fill=False` 的面、空心 marker）**不显示成它的 RGB**。`mcolors.to_hex` 默认丢掉 alpha，
#: 于是透明黑变成 `#000000`——检查器摆出一条并不存在的黑边（#427），一个语义错的精确值。
#: 前端 `ColorField` 认这个串（画成「无」色块）；setter 也吃它（`set_*color("none")` 是
#: matplotlib 自己的写法）。**只有 alpha == 0 算「无」**：半透明仍报 RGB，alpha 另有字段。
NO_COLOR = "none"


def to_hex(color) -> str:
    try:
        rgba = mcolors.to_rgba(color)
    except (ValueError, TypeError):
        return "#000000"
    return NO_COLOR if rgba[3] == 0 else mcolors.to_hex(rgba)


# figure 锚定的 prop：setter 在应用那一刻把 figure 分数换算进 artist 的本地
# 坐标（transData / transAxes / legend loc）。几何（图幅、子图 position）随后
# 再变，artist 会跟着几何一起漂走，声明的 figure 位置就不再成立——所以几何
# 一变必须重放它们，否则「写回时看到的」与「重开后重放出来的」不是同一张图
# （FigS3 文字全体错位就是这么来的）。
_FRAC_ANCHORED = {"pos_frac", "loc_frac", "endpoints_frac", "size_frac", "points_frac"}
#: 值以图幅为基准的 prop（ADR 0098）：`figure.frame` 这一轮换了，它们的值没变也要重放——
#: 同一个数在另一个图幅里是另一个位置 / 尺寸，跳过它们热态就与全量重放分岔
_FRAME_RELATIVE = _FRAC_ANCHORED | {"size_mm", "position"}


def _is_geometry_key(prop: str, artist) -> bool:
    """会改变 figure 分数 ↔ 本地坐标换算关系的 prop。

    **判据是「这条 prop 在规范顺序里排在 figure 锚定 prop 之前」**，不是「它动没动
    几何」：xlim / invert 也让数据锚定的 artist 挪位，但它们与 pos_frac 同档、按列表
    序应用，热会话与全量重放走的是同一个顺序，分歧不出来。`[xy]scale` 不同——它被
    `_apply_rank` 钉在第 4 档、永远排在 pos_frac 之前：热会话里先拖后换 log 轴时
    pos_frac「值没变」被跳过，形状 / 文字带着线性轴下算出的本地坐标随对数轴漂走；
    全量重放里 log 先于 pos_frac，落在声明的锚点上（2026-09-21 #472 评审实测，
    文字与形状同样中招）。第 0–4 档里只有它不算几何，补上之后档位与判据一致。
    """
    if prop in ("size_mm", "frame"):
        return isinstance(artist, Figure)
    if isinstance(artist, ColorbarProxy) and prop in ("orientation", "extend"):
        # 长短边互换 / 给延伸三角让地方，两者都让色条轴换了一块地方
        return True
    return prop in ("position", "xscale", "yscale", "zscale") and isinstance(artist, Axes)


def _position_twins(ax):
    """set_position 同步写入的孪生轴。普通 sharex / sharey 子图的位置各自独立。"""
    twins = getattr(ax, "_twinned_axes", None)
    if twins is None:
        return []
    return [peer for peer in twins.get_siblings(ax) if peer is not ax]


def _must_replay(prop: str, artist, state=None) -> bool:
    """每次 apply 都必须重放的 prop（「值没变就跳过」那条捷径对它们是错的）。

    刻度定位与单条刻度文字都是「按当前状态重算」的：改 xlim、换 scale、
    翻转色条方向都会让 matplotlib 把 locator/formatter 或整组刻度换掉，而
    `applied` 表里的值一个字节没变。跳过它们，热会话就停在旧刻度上，与
    全量重放当场分岔（分岔的表现是写回自检 409，或者更糟——没被发现）。
    重放的代价是每次渲染多几次 locator 赋值，与 draw 相比可以忽略。
    """
    if isinstance(artist, TickSet):
        return (
            prop in tickmodel._TICK_MODEL_PROPS
            or prop in tickmodel.TICK_LINE_PROPS
            or prop in ("weight", "style")
        )
    # 孪生轴共用一个位置。只交换两条覆盖的先后，最后生效的值也会变。
    if prop == "position" and _position_twins(artist):
        return True
    # 注释箭头的端点：它生不生效取决于注释**这一轮**的文字（见 `_set_arrow_endpoints`）。
    # 文字 override 撤掉 / 加上而端点值没变时，跳过它热态就停在上一次的裁决上——所以
    # **裁决变了**就重放。裁决没变不重放：布局会在锚点落下后重排，每轮重算会追着布局走
    if prop == "endpoints_frac" and getattr(artist, "_mm_annotation", None) is not None:
        live = _annotation_endpoints_live(artist, state)
        return live != getattr(artist, "_mm_endpoints_live", None)
    return isinstance(artist, TickLabel) and prop == "text"


# ---------------------------------------------------------------------------
# 别名组：广播型 prop 与它会盖掉的窄 prop
#
# 「广播型」= setter 一次写**一组** artist，而那组 artist **本身也是登记元素**
# （各有自己的 gid 和同名 prop）。两者叠加时 `originals` 的快照是顺序相关的：
# 先改整体、再改单条，单条那次记下的「原样」已经是被整体改过的值，撤销就回
# 不到脚本原样。实测五组全中（下表），所以这不是图例特有的毛病，必须有表。
#
# 表要**显式**、单一出处：靠 setter 里顺手记一笔那种隐式做法，下一个人加
# handler 时必然漏掉，而漏掉的症状是「撤销少还原一个」——没有报错。
# ---------------------------------------------------------------------------
def _alias_by_artists(pick, narrow_prop: str):
    """广播端直接写的那批 artist —— 按**对象身份**反查它们的 gid。

    刻意不拼 gid 字符串：`axes_0.legend.texts_j` 这类命名规则一旦变，或者
    某个成员根本没被登记（空文字的图例项就不登记），拼出来的 gid 会指向不
    存在的元素，而症状是撤销时静默少还原一个。身份反查天然只命中真的登记
    过的那些。
    """

    def resolve(state: "FigState", rev: dict, artist) -> list[tuple]:
        try:
            members = pick(artist)
        except Exception:  # noqa: BLE001 — 结构不符就当没有
            return []
        out = []
        for m in members:
            gid = rev.get(id(m))
            if gid is not None:
                out.append((gid, narrow_prop))
        return out

    return resolve
    # 这里**刻意不再筛一遍**「窄端那一族有没有这条 prop」。组里确实会混进解析
    # 不出 handler 的键（`("stem_series","marker")` 的成员含 stemlines，而
    # `("linecoll","marker")` 不存在），但下游两条路径都已经挡住了：采「脚本
    # 原样」那段查不到 handler 就 `continue`，还原那段只走 `state.applied` 里
    # 真的应用过的键——幽灵键一个都不在里面。**试过在这儿加一道过滤，拿掉它
    # 之后没有任何用例变红**（regression proof 跑过），那就是一道空门禁：
    # 读的人会以为它在挡什么，而它什么都没挡。表本身的自洽由
    # `tests/test_invariants_engine.py` 静态核对。


def _alias_colorbar_mappable(narrow_prop: str):
    """色条的 `cmap` / `vmin` / `vmax` 写的是 **`cb.mappable`**——而那个
    mappable 自己也是元素表里的一条（imshow 的 AxesImage、pcolormesh 的
    QuadMesh、scatter(c=z) 的 PathCollection…）。两个 gid 指着同一份状态。

    不把它们连成一组的话（实测，`imshow` + colorbar）：

    * 两条都设过、只撤掉 mappable 那条 → 还原把色图写回脚本原样，色条那条
      「值没变」于是被跳过，**热态回到 viridis、全量重放却是 magma**；
    * 两条**全撤** → 后采的那份 originals 记的是「已经被另一条改过之后」的
      值，于是撤销回到的是**中间态**（实测停在 plasma，回不到 viridis）。
      用户按了撤销、图还是花的，而且再也回不去。

    第二条比第一条更要命，也正是广播端「动手之前先把组员的脚本原样采下来」
    那段逻辑存在的理由。
    """

    def resolve(state: "FigState", rev: dict, artist) -> list[tuple]:
        m = getattr(getattr(artist, "cb", None), "mappable", None)
        if m is None:
            return []
        # 色阶兄弟（与 mappable 共用同一份 norm 对象的已登记 mappable，
        # `colorbarmodel.scale_siblings`）也是组员：cmap 由色条的 setter 逐个写，
        # vmin / vmax 经共用的 norm 天然一起变——两种都是「色条一动它们就被盖掉」，
        # 原样必须在色条动手之前替它们采下来
        siblings = [
            (sg, narrow_prop)
            for sib in colorbarmodel.scale_siblings(state, m)
            if (sg := rev.get(id(sib))) is not None
        ]
        if narrow_prop == "cmap":
            # 组里**其它色条**也是组员：色条的 cmap 由 `_set_cb_cmap` 写到组里每条色条的 mappable 上。
            # 组里一个已登记图元都没有（只有几条独立 ScalarMappable 色条共用 norm）时它们是唯一的
            # 同伴——不进组的话，热态先有 B 的 override、再加 A 的，A 动手后 B 不会被重放，
            # 文档序靠后的 B 反而输了（#1159 评审）
            siblings += [
                (pg, narrow_prop)
                for peer in colorbarmodel.scale_colorbars(state, m)
                if peer is not artist and (pg := rev.get(id(peer))) is not None
            ]
        gid = rev.get(id(m))
        if gid is None:
            # **独立 mappable**（`fig.colorbar(ScalarMappable(...), ax=ax)`）：
            # 它不属于任何 axes，不在元素表里，也**不该**被塞进 `state.index`
            # ——它不是可编辑元素，塞进去会被「不许静默消失」那条正确地抓成
            # 孤儿（试过，用例当场红）。
            #
            # 这里要的只是一个**分组令牌**：同一个 mappable 的两条色条算出同一
            # 个字符串，它们就落进同一个别名组。令牌只活在本次会话的
            # `owner` / `originals` / `alias_seeded` 里，**不进 manifest、不进
            # patch、不跨进程**，所以拿对象身份当键是安全的。
            #
            # 顺带一提：这个窄成员**采不到原样**——`ScalarMappable` 不是
            # Artist，`HANDLERS` 里没有它的 cmap，`state.resolve` 也回 None。
            # 共享原样因此走「对等广播端」那条回退（见 `apply` 里采 originals
            # 那一段）。分组令牌照样是需要的：没有它连组都不成立。
            return [(f"mappable#{id(m):x}", narrow_prop), *siblings]
        return [(gid, narrow_prop), *siblings]

    # 色条这条 prop 的「原样」**就是**组员的原样（色条没有自己的状态）：cmap 只与
    # 它的 mappable（组员表第一个）同值——兄弟各拿各的色图；vmin / vmax 与**全部**
    # 组员同值——norm 是共用的那一份。`apply` 采色条的原样时据此优先复用组员已经
    # 采下的那份，而不是读 getter：getter 读的是此刻的实况，组员先被 override 过
    # 的话实况已经是改过的值（实测：先改 mappable 色图再改色条、全撤，热态停在
    # 中间态；先改兄弟 vmin 再改色条 vmin、全撤，norm 停在 0.2）。
    resolve._shared_value = "primary" if narrow_prop == "cmap" else "all"  # noqa: SLF001
    return resolve


def _alias_scale_group(state: "FigState", rev: dict, artist) -> list[tuple]:
    """色阶组里的成员改 cmap = 整组改（用户裁决 2026-10-18，ADR 0135 修订）：这条 cmap 会盖掉
    组里**其它**已登记成员与全部色条（含独立 `ScalarMappable` 的）上的 cmap override。

    与 `_alias_colorbar_mappable` 互为镜像——两个方向都是广播，所以组里任何两条 cmap override
    谁在**文档序**里靠后谁赢（同一档位、`sorted` 稳定；见 `_rank`），热态逐步累加与冷启动重放
    同序。原样由动手之前的代采兜住，撤销各回各的（`_restore_member_cmap` / `_restore_cb_cmap`）。"""
    out = [
        (gid, "cmap")
        for sib in colorbarmodel.scale_siblings(state, artist)
        if (gid := rev.get(id(sib))) is not None
    ]
    for p in colorbarmodel.scale_colorbars(state, artist):
        gid = rev.get(id(p))
        if gid is not None:
            out.append((gid, "cmap"))
    return out


def _alias_colorbar_ticks(narrow_prop: str):
    """色条的 `tick_*` 写的是 `cb.ax.tick_params(...)`（默认 axis="both"），
    盖掉的是**色条轴自己那两组刻度**的同名 prop。

    刻度组是伪元素（`TickSet`），不在广播端写的 artist 列表里，只能按结构找
    ——这也是别名解析要做成函数而不是静态映射的原因。
    """

    def resolve(state: "FigState", rev: dict, artist) -> list[tuple]:
        cb_ax = getattr(getattr(artist, "cb", None), "ax", None)
        if cb_ax is None:
            return []
        return [
            (el["gid"], narrow_prop)
            for el in state.elements
            if isinstance(el["artist"], TickSet) and el["artist"].ax is cb_ax
        ]

    resolve._tick_aligned = True  # 原样 = 逐轴的刻度组原样（见 `colorbarmodel._cb_tick_original`）
    return resolve


def _alias_same_element(narrow_prop: str):
    """广播端与窄端**在同一个元素上**（同一个 gid，两条 prop）。

    既有的别名组都是「一个 prop 写一批**别的** artist」（图例字号 → 每条图例
    项、色条 cmap → 它的 mappable）。这一类不是——它是「同一个 artist 上，
    A 的 setter 顺手改变了 B 的可读状态」，而 `originals` 又是**按需、在应用
    那一刻**采的：先应用 A 再应用 B，B 采到的「脚本原样」已经被 A 污染了。

    `bbox_*` 那一组是同一个形状（当时用记号 `_mm_bbox_created` 单独解决的）。
    机制其实早就在——广播端「动手之前先把组员的脚本原样采下来」那段逻辑不关心
    组员是不是同一个 artist，反查表 `rev[id(artist)]` 回的正是它自己的 gid。
    缺的只是这张表里的条目。
    """

    def resolve(state: "FigState", rev: dict, artist) -> list[tuple]:
        gid = rev.get(id(artist))
        return [(gid, narrow_prop)] if gid is not None else []

    return resolve


#: 广播端 `(cls_key, prop)` → 解析出「它会盖掉哪些 (窄 gid, 窄 prop)」的函数。
#:
#: **不在表里的，各有各的理由**（往里加之前先确认narrow 端真的是登记元素）：
#:   * `spine_*` 与 `ticks` 的模型类 prop —— 它们是「写进 cfg 再整体重建」的
#:     路数，撤销一条 = 退回未表态，天然没有快照问题；
#:   * `errorbar.*`（`color` 除外，见下面同元素那一组）—— 它写的成员（line / caps / bars）
#:     **没有单独登记**，不存在能和它打架的窄 gid；
#:   * 3D 的 `axline_* / pane_*` —— 同上，x/y/z 轴对象不是登记元素；
#:   * `ticks.*` → `ticklabel.text` —— 刻度文字只暴露 `text` 一个 prop，与
#:     刻度模型不同名，而且它俩的先后已经由 `_RANK_TICK_TEXT` + `_must_replay`
#:     管住了（刻度文字永远最后、且每次重放）。
ALIAS_GROUPS: dict[tuple[str, str], object] = {
    # 一键排版同时移动主轴和右轴。趁第一条还没应用，先记下所有兄弟的脚本原位，
    # 否则撤销时第二条会把刚恢复的主轴又推回试排位置。
    ("axes", "position"): _alias_by_artists(_position_twins, "position"),
    # 图例整体字号 → 每一条图例项的字号
    # 组员 = 全部图例项（含隐藏的）：整组字号连隐藏项一起写（见 `legendmodel._set_legend_fontsize`），
    # 隐藏项上的单条字号被盖掉之后也要进脏组重放
    ("legend", "fontsize"): _alias_by_artists(legendmodel.legend_entry_texts, "fontsize"),
    # 图例标题字号 → 图例标题那个 Text（它不在 get_texts() 里，单独一条）
    ("legend", "title_fontsize"): _alias_by_artists(lambda leg: [leg.get_title()], "fontsize"),
    # 色条刻度 → 色条轴上的刻度组（tick_params 默认写 x/y 两条）
    ("colorbar", "tick_fontsize"): _alias_colorbar_ticks("fontsize"),
    ("colorbar", "tick_color"): _alias_colorbar_ticks("color"),
}
# 柱形系列的样式 prop → 每一根柱的同名 prop。`bar_width` 与 `label` 不在此列：
# 前者窄端没有对应 prop（`bar` 不暴露宽度），后者写的是 container 不是柱。
for _bprop in (
    "facecolor",
    "edgecolor",
    "linewidth",
    "hatch",
    "hatch_linewidth",
    "hatchcolor",
    "alpha",
    "visible",
):
    ALIAS_GROUPS[("bar_series", _bprop)] = _alias_by_artists(lambda g: list(g.artists), _bprop)
    ALIAS_GROUPS[("bar_series", _bprop)]._member_aligned = True  # 见 apply() 里代采原样那段
# stem 系列 → 被它消费掉的成员。这里的「窄端」不是界面上的另一个条目，而是
# 那些成员的**旧 gid 别名**（`manifest._alias_consumed_member`）：容器化之前
# markerline 是一条普通曲线（`axes_i.lines_k`）、stemlines 是一条线组
# （`axes_i.linecoll_j`），历史文档里可能有针对它们的 override，两个 gid 落在
# 同一个 artist 上。走别名组的机制，撤销任一侧都会让另一侧重放。
#
for _sprop in ("color", "alpha", "visible", "zorder", "marker", "markersize"):
    ALIAS_GROUPS[("stem_series", _sprop)] = _alias_by_artists(lambda g: g.members(), _sprop)
# `linewidth` / `linestyle` **也是别名组，但窄端只有茎**：它们经 `_stem_stems`
# 只写 stemlines，markerline 一个字节都不碰。而茎自己也有旧 gid 别名
# （`axes_i.linecoll_j`，容器化之前的登记名，见 `manifest._alias_consumed_member`）
# ——所以照样是「两个 gid 一份状态」，别名一加重叠就成立了。
#
# **组员必须与 setter 真正写的那批 artist 逐一对上**，不能图省事写
# `g.members()`：那会把 markerline 也声明成组员，而广播端根本不写它。声明一个
# 不存在的重叠不会当场出错，却会让 `alias_seeded` 替 markerline 采一份没人用
# 的「脚本原样」、并在撤销时把它算进 `dirty_groups` 白重放一轮——别名表是
# 「谁会盖掉谁」的事实表，不是「谁跟谁沾边」。
for _sprop in ("linewidth", "linestyle"):
    ALIAS_GROUPS[("stem_series", _sprop)] = _alias_by_artists(_stem_stems, _sprop)
# 色条 ↔ 它的 mappable：同一份色图与 clim，两个 gid。**这条不是本次新开的
# 重叠**——`("image", "cmap")` 与 `("colorbar", "cmap")` 一直都在同一个
# AxesImage 上；Collection 族开放 cmap/vmin/vmax 只是把它扩到了
# pcolormesh / contour / scatter(c=z)。既然机制在这儿，一起收了。
# 谁在前：mappable 那条排在色条之后（`_rank` 的组内次序），所以两条都设过时
# 图元自己那条说了算——色条是 mappable 的一个视图，不是反过来。
for _cprop in ("cmap", "vmin", "vmax"):
    ALIAS_GROUPS[("colorbar", _cprop)] = _alias_colorbar_mappable(_cprop)
# 反方向：色阶组的成员改 cmap 也是广播（只有 cmap；vmin / vmax 经共用 norm 本来就联动）
for _mkey in ("collection", "image"):
    ALIAS_GROUPS[(_mkey, "cmap")] = _alias_scale_group

# ---------------------------------------------------------------------------
# **同一个元素上的重叠**（广播端与窄端同 gid）。全部实测过，三条各有各的机制：
#
#   * `fill` → `facecolor`：`Patch.set_fill(False)` 把 `_facecolor` 的 **alpha
#     清零、RGB 留着**。于是 `get_facecolor()` 之后回的是一个 alpha=0 的四元组
#     ——`facecolor` 采到它当原样，撤销之后那个面**永久透明**。
#     **manifest 看不见**：`_fields_for` 经 `to_hex()` 报颜色，而 to_hex 丢掉
#     alpha，前后都读成 `#3366cc`。实测走真 worker：manifest 逐字节相同，
#     画面差 16236 像素（占整帧 5.64%），warnings 为空。这是本轮最安静的一条。
#     邻居都干净（fill→edgecolor / linewidth / alpha 实测均可还原），所以组就
#     是 `{fill → facecolor}` 这一对。
#
#   * `[xy]scale` → `[xy]lim`：`set_yscale("log")` 会重新自动缩放，于是 `ylim`
#     的原样是在坐标范围已经变过之后采的。**两个列表序都坏**——`_apply_rank`
#     把 scale（第 4 档）钉死在 lim（「其余」档）之前，规范顺序把「可能被污染」
#     变成了「必然被污染」。实测 yscale+ylim 撤销后 20 处 manifest 字段不同
#     （含 ylim、刻度值、刻度文字与一串 bbox），xscale+xlim 12 处；**各自单独
#     应用则完全干净**。
#
#   * `invert_[xy]` → `[xy]lim`：翻转把上下限对调，`get_[xy]lim()` 回的是调过
#     的那个元组，回灌它等于**再翻一次**。实测撤销后 `ylim` 从 [-0.2, 2.4]
#     变成 [2.4, -0.2]、`invert_y` 从 False 变成 True，15 处字段不同。
#
# 这三条**写回自检都拦不住**：`app._compare_manifests` 只比几何，颜色差它看不见；
# 而 scale / invert 那两条虽然动几何，热态与重放是**一起**跑偏的，比不出分歧。
# ---------------------------------------------------------------------------
for _fkey in ("patch", "bar"):
    ALIAS_GROUPS[(_fkey, "fill")] = _alias_same_element("facecolor")
# 误差棒整条的 `color` 连误差线一起写，`ecolor` 只写误差线
ALIAS_GROUPS[("errorbar", "color")] = _alias_same_element("ecolor")
ALIAS_GROUPS[("errorbar", "color")]._part_of_original = True  # 见 apply() 里代采原样那段
for _axis in ("x", "y"):
    ALIAS_GROUPS[("axes", f"{_axis}scale")] = _alias_same_element(f"{_axis}lim")
    ALIAS_GROUPS[("axes", f"invert_{_axis}")] = _alias_same_element(f"{_axis}lim")

#: 广播端 prop 名的集合。`apply` 拿它做**廉价预筛**：不在表里的 patch 连
#: `state.resolve()` 都不用付。随着别名组覆盖到线组、色条 ↔ mappable，这张表
#: 已经收进了 color / alpha / visible / zorder / cmap 这些**很常见**的名字，
#: 预筛能挡掉的比当初少了不少——它挡的是 prop 名，不是元素。真正的花销仍然
#: 由 `_alias_members` 里那句 `ALIAS_GROUPS.get((_cls_key(artist), prop))` 兜住
#: （查不到就立刻回空，反查表也不会被建起来）。
_BROADCAST_PROPS = frozenset(prop for _cls, prop in ALIAS_GROUPS)


def state_reverse_index(state: "FigState") -> dict[int, str]:
    """`id(artist)` → gid，别名组解析器（`ALIAS_GROUPS`）的反查表；`apply` 与 manifest 的
    `alias_covers` 共用这一份口径。"""
    rev = {id(el["artist"]): el["gid"] for el in state.elements}
    # **别名 gid 也算组员**。容器消费掉的成员（stem 的 markerline）只在
    # `state.index` 里留了一条旧 gid 别名，元素表里没有它——而别名与
    # 系列指着**同一个 artist**。不算进来的话：历史文档里那条
    # `axes_i.lines_k` 被撤掉时，成员被还原成脚本原样，系列那条值没变
    # 于是走了「跳过」的捷径，结果是**茎还是新颜色、marker 却退回原色**，
    # 而全量重放两者都是新颜色——热态 ≠ 重放，写回自检又只比几何、
    # 看不见颜色，坏状态会直接写进用户的原件。
    # 元素表里已有的 gid 优先（setdefault）：别名是补充，不是改名。
    for _gid, _artist in state.index.items():
        rev.setdefault(id(_artist), _gid)
    return rev


#: 广播端里**纯别名**的那些 `(cls_key, prop)`：广播端的全部状态就是窄端成员的同名 prop，setter 与窄端 setter
#: 是同一个调用、没有任何额外状态（不改容器自身属性、不重建布局、不给「以后新建的子对象」留默认值）。
#: 只有纯别名的两个地址才可互换——前端据此才敢在写窄端时删掉广播端那条 override（`alias_pure`）。
#: **拿不准的一律不进表**；往里加之前逐个读过 setter，并在这里写依据。
#:
#:   * `(legend, title_fontsize)`：setter = `leg.get_title().set_fontsize(v)`，窄端 `(text, fontsize)` =
#:     同一个 Text 上的 `set_fontsize(v)`；不碰 `Legend._fontsize`、不重建图例。
#:   * `(colorbar, vmin / vmax)`：setter = `cb.mappable.set_clim(vmin=…/vmax=…)`，窄端 `(image|collection,
#:     vmin / vmax)` = 同一个 mappable 上的同一句 `set_clim`（norm 本就共用，兄弟联动两边一样）。
#:
#: **明确不纯**：
#:   * `(legend, fontsize)`：`_set_legend_fontsize` 还改 `Legend._fontsize` 并 `rebuild_legend`（示意线长、内边距、
#:     文字间距都以它为单位），窄端存不下这些；
#:   * `(colorbar, tick_fontsize / tick_color)`：`cb.ax.tick_params(...)` 会给之后新生成的刻度留默认值（
#:     `_major_tick_kw`），且盖着 x / y 两组刻度；窄端只改现有刻度；
#:   * `bar_series` / `stem_series` 的各 prop：系列 setter 按成员分发、读第一根（`_member_aligned`）、stem 还有
#:     旧 gid 别名与 restore 次序，没有逐个确认过「与窄端同一个调用」，按不纯。
ALIAS_PURE: frozenset[tuple[str, str]] = frozenset(
    {("legend", "title_fontsize"), ("colorbar", "vmin"), ("colorbar", "vmax")}
)


def alias_pure(artist, covers: dict) -> list[str]:
    """`covers`（`alias_covers` 的结果）里属于纯别名的广播 prop，排序；manifest 的 `alias_pure`。"""
    key = _cls_key(artist)
    return sorted(prop for prop in covers if (key, prop) in ALIAS_PURE)


def alias_covers(
    state: "FigState", rev: dict, artist, gid: str, registered: frozenset[str]
) -> dict[str, dict[str, list[str]]]:
    """这个元素的广播型 prop 各自**会盖掉谁**：`{prop: {窄 prop: [窄 gid, ...]}}`。

    manifest 元素上的 `alias_covers`（前端「一个量只留一个 override 地址」的唯一事实来源）。
    与 `apply` 同一张 `ALIAS_GROUPS` 和同一份反查口径；排除与自身同 gid 的项（`fill→facecolor`
    等同元素别名不是「同一个量」）和 `cmap`（色阶组另有 `cmap_group_gids`）。没有就返回空 dict。

    **只发元素表里登记的 gid**（`registered`）：反查表里还混着 `state.index` 的旧 gid 别名与独立
    `ScalarMappable` 的合成 gid（`mappable#<对象 id>`，每个进程都不同）——它们不是用户能选中、
    能写 override 的元素，发出去会让热态 manifest ≠ 冷启动重放。prop 按名字排序，输出与迭代序无关。
    """
    out: dict[str, dict[str, list[str]]] = {}
    key = _cls_key(artist)
    for prop in sorted(_BROADCAST_PROPS):
        if prop == "cmap":
            continue
        resolver = ALIAS_GROUPS.get((key, prop))
        if resolver is None:
            continue
        for ngid, nprop in resolver(state, rev, artist):
            if ngid == gid or ngid not in registered:
                continue
            gids = out.setdefault(prop, {}).setdefault(nprop, [])
            if ngid not in gids:
                gids.append(ngid)
    return out


#: 应用顺序的**规范档位**。同档内保持列表序（sorted 稳定），跨档必须按这里
#: 的先后，否则同一组 patch 在热会话与全量重放里会落成两张不同的图。
#:
#:   0 图幅       size_mm 一变，所有分数坐标的物理落点全变
#:   1 色条方向   长短轴互换、整块地方换位置，还要重设 box_aspect 基线
#:   2 色条 extend 延伸三角要占地方；必须**在方向之后**，因为方向要拿色条
#:                当前的矩形反解厚度与间距
#:   3 子图落位   axes position
#:   4 刻度类型   set_[xy]scale 会把 locator/formatter 整套换掉，必须先于 7
#:   5 图内副本   `copy_of`（ADR 0207）：几何组之后、其余之前——副本落在宿主的 transAxes /
#:                transFigure 上，宿主先到位；对副本 gid 的其它修改都在「其余」档，创建总先于改样式
#:   6 其余       列表序
#:   7 刻度定位   locator / formatter 模型（依赖 4 与 6 的 xlim）
#:   8 刻度文字   冻结整条轴，必须最后（先冻的会被后来的 locator 换掉）
#: 图幅语义（`figure.frame`）排在一切之前：图幅尺寸、子图 position、figure 分数的换算都以它为准
_RANK_FRAME = -1
_RANK_FIGURE_SIZE, _RANK_CB_ORIENT, _RANK_CB_EXTEND = 0, 1, 2
_RANK_POSITION, _RANK_SCALE = 3, 4
_RANK_COPY = 5
_RANK_REST, _RANK_TICK_MODEL, _RANK_TICK_TEXT = 6, 7, 8
#: 文字平移换的是 transform：排在 `pos_frac` 之前，之后再拖动，文字才落在松手的地方
_RANK_TEXT_OFFSET = 5.5


def _apply_rank(prop: str, artist, gid: str = "") -> float:
    # 刻度文字按 **gid 形状** 归档，不按解出来的对象：排序发生在整轮 apply
    # 之前，而「先改刻度定位、再改新出现的那条刻度」里那条刻度**此刻还不存在**
    # ——按对象归档会把它错排到刻度定位前面，于是永远解不出来
    if prop == "text" and tickmodel.TICKLABEL_GID.match(gid or ""):
        return _RANK_TICK_TEXT
    # 副本按 **prop 名** 归档：排序发生在整轮 apply 之前，这条 gid 此刻还解不出对象（副本还没建）
    if prop == COPY_PROP:
        return _RANK_COPY
    if prop == "offset_pt":
        return _RANK_TEXT_OFFSET
    if prop == "frame" and isinstance(artist, Figure):
        return _RANK_FRAME
    if prop == "size_mm" and isinstance(artist, Figure):
        return _RANK_FIGURE_SIZE
    if prop == "orientation" and isinstance(artist, ColorbarProxy):
        return _RANK_CB_ORIENT
    if prop == "extend" and isinstance(artist, ColorbarProxy):
        return _RANK_CB_EXTEND
    if prop == "position" and isinstance(artist, Axes):
        return _RANK_POSITION
    if prop in ("xscale", "yscale") and isinstance(artist, Axes):
        return _RANK_SCALE
    if isinstance(artist, TickSet) and prop in tickmodel._TICK_MODEL_PROPS:
        return _RANK_TICK_MODEL
    if isinstance(artist, TickLabel) and prop == "text":
        return _RANK_TICK_TEXT
    return _RANK_REST


#: 按 manifest 字段口径读一个元素此刻各字段值的函数：`(state, gid) -> {prop: value}`。
#: manifest 在模块层 import 本模块（反过来会成环），所以由它在 import 时登记进来
#: （`set_original_reader`）；没登记（只用 overrides 的场合）就不记 `original_values`。
_ORIGINAL_READER = None


def set_original_reader(reader) -> None:
    global _ORIGINAL_READER
    _ORIGINAL_READER = reader


def snapshot(state: FigState) -> list[dict]:
    """当前已应用的 override，全量列表形状——**「会话此刻是哪份列表」的唯一出处**。

    还原失败、欠着账的键（`state.unrestored`）不算：用户已经把它撤了，它留在 applied
    里只是为了下一次 apply 重试还原。把它算进来的话，状态中立的预览在收尾时会把它
    **重新应用**回去，屏障离开时保存的列表也会把它带进下一次 rebase 的重放。

    带着目标身份（ADR 0083，`state.applied_identity`）：native 屏障离开时存的正是这份快照，
    下一个屏障 rebase 按它重放——只存 gid / prop / value 的话，脚本在两个屏障之间删 / 插 /
    重排带 label 的对象，编辑又会按位置静默落到别的对象上（#602 评审 P1）。
    """
    out: list[dict] = []
    for key, v in state.applied.items():
        if key in state.unrestored:
            continue
        entry = {"gid": key[0], "prop": key[1], "value": v}
        ident = state.applied_identity.get(key)
        if ident is not None:
            entry["identity"] = ident
        out.append(entry)
    return out


class PreviewSnapshot:
    """Restore the displayed fit as well as the patches after a temporary draw.

    Replaying patches resets the cells to their original inputs. The next PNG
    draw would otherwise start from that unfitted table and can differ from
    the SVG already on screen, even with the very same size override.
    """

    def __init__(self, state: FigState):
        self.state = state
        self.patches = snapshot(state)
        self.tables = state.fitted_tables()

    def apply(self, patches: list[dict]) -> list[str]:
        warnings = apply(self.state, patches)
        if self.tables:
            # Like the live SVG's initial Agg layout, size the columns before
            # output. Table fits the type *before* scaling cells to its bbox.
            # Only text metrics are needed, never allocate a full image here.
            from matplotlib.backends.backend_agg import RendererAgg  # noqa: PLC0415

            renderer = RendererAgg(1, 1, self.state.fig.dpi)
            for layout in self.tables:
                ax = layout.table.axes
                if ax is not None and ax.get_visible() and layout.table.get_visible():
                    layout.table.get_window_extent(renderer)
        return warnings

    def restore(self) -> None:
        try:
            apply(self.state, self.patches)
        finally:
            for layout in self.tables:
                layout.restore()


_KNOWN_PROPS: frozenset[str] | None = None


def known_props() -> frozenset[str]:
    """这一版认得的全部 prop 名（任一类元素有 handler 的）。

    `HANDLERS` 在模块各处陆续登记（族能力、系列组、图例、文字底框……），所以第一次用时才收，
    不在模块顶层冻结。判据只看名字：认得名字、只是这一类元素没有的，是「属性不支持」，照旧报。"""
    global _KNOWN_PROPS
    if _KNOWN_PROPS is None:
        _KNOWN_PROPS = frozenset(prop for _cls, prop in HANDLERS)
    return _KNOWN_PROPS


def apply(state: FigState, patches: list[dict]) -> list[str]:
    """`_apply` 加收尾：盖上 ≤3.10 花纹色的「写完的样子」（#951）。"""
    if state.table_inputs:
        state.restore_table_inputs()
    _adopt_external_hatch_colors(state)
    # 仅整张图幅还原才回放脚本的第一帧。单独拖轴仍按布局引擎原来的迭代顺序走。
    undo_layout = state.tight_start and not patches and ("figure", "size_mm") in state.applied
    try:
        warnings = _apply(state, patches)
        if undo_layout and not state.applied and not warnings:
            state.restore_tight_inputs()
        return warnings
    finally:
        _stamp_hatch_colors(state)


def _settle_aspects(fig) -> None:
    """不画图，只把每个子图的长宽比落到轴框上（与 `Figure.draw` 开头那一步相同）。

    冷重放里 `aspect="equal"` 刚写下、还没画过，轴框仍是原来的宽度；热会话早已画过。不先落实的话，
    两边按不同的轴长数自动刻度，同一份修改冻出两套刻度。撤掉长宽比时同理：先放回原来的轴框。
    """
    renderer = fig._get_renderer()  # noqa: SLF001
    for ax in ordered_axes(fig)[0]:
        try:
            locator = ax.get_axes_locator()
            ax.apply_aspect(locator(ax, renderer) if locator else None)
        except Exception:  # noqa: BLE001 — 落不下的留给真正 draw 时报
            continue


def _apply(state: FigState, patches: list[dict]) -> list[str]:
    """把全量 patch 列表同步到 Figure。返回 warning 列表（孤儿 gid 等）。

    应用顺序是**规范化**的，各档位（-1 起）见 `_apply_rank` 的表：图幅 → 结构改造
    （色条方向）→ 子图 position → 刻度类型 → 图内副本 → 其余（列表序）→ 刻度定位 →
    刻度文字。figure 锚定的 prop 依赖应用那一刻的几何，只有先把几何放到位、
    且几何变过就重放它们，热会话的增量应用才与冷启动的全量重放收敛到同一
    状态——「所见 == 文档重放 == 写回 == 重开」这条链靠它成立。

    **入口守卫**：`ticklabel_memo()` 的前提是「作用域里没有任何东西会改刻度」，
    而那条前提只写在 docstring 里——前提失效时不会有任何信号，表现是记忆表回旧
    的刻度文字、manifest 描述一个已经不存在的状态：不报错、不变红，**只是所见
    不等于所写**。所以这里当场炸：`apply` 落进 `build_manifest` 的作用域是**唯一**
    能让前提失效的改法（改刻度的路全从这里走），把它钉成断言，前提就有人守着，
    而不是靠下一个人记得读那段 docstring。
    """
    if getattr(tickmodel._ticklabel_memo, "table", None) is not None:
        raise RuntimeError(
            "apply() 跑在 ticklabel_memo() 作用域里——记忆表的前提（作用域内不改刻度）"
            "已经不成立。别放宽这条断言：要在 build_manifest 里改图，先把记忆表关掉。"
        )
    warnings: list[str] = []
    future: list[str] = []
    state.future_props = future
    new: dict[tuple, object] = {}
    # 目标身份核对（ADR 0083）：带着 `identity` 的 patch 只落在**写它时那个对象**上。
    # 脚本重排 / 插入 / 删除曲线或子图之后，同一个位置式 gid 指向了别的对象——
    # 对不上就当这条 patch 不在列表里（上次应用过的照常还原），并报一条 warning：
    # 写回一条 warning 即阻断，界面把它列为失效修改。没带 `identity` 的（旧文档、
    # 跨图同步这类有意按位置映射的）照旧按位置匹配。last-wins 与 patchspec 同语义：
    # 同一 (gid, prop) 以最后一条为准，最后一条被拒就是整个 key 不应用。
    refused: dict[tuple, None] = {}
    carried: dict[tuple, str] = {}
    for p in patches:
        key = (str(p["gid"]), str(p["prop"]))
        want = p.get("identity")
        # 带了却不是非空字符串 = 脏数据：patchspec 把它记成 `bad_identity` 剔除，
        # 这里同样不应用（不许退回按位置匹配——那正是这道核对要堵的路）
        malformed = "identity" in p and (not isinstance(want, str) or not want)
        if malformed or (
            isinstance(want, str)
            and want.startswith(IDENTITY_SCHEME)
            and state.resolve(key[0]) is not None
            and state.identity.get(key[0]) != want
        ):
            new.pop(key, None)
            refused[key] = None
            continue
        refused.pop(key, None)
        new[key] = p["value"]
        if isinstance(want, str):
            carried[key] = want
        else:
            carried.pop(key, None)
    for gid, prop in refused:
        warnings.append(f"编辑的对象已找不到（脚本结构可能已改动，未应用）: {gid}.{prop}")

    geometry_moved = False
    # 结构性 setter 要按「这一次改完之后」的落位算几何，见 FigState.pending。
    # 出口处一定要清掉（下面 try/finally），不然下一次 apply 会拿着上一批的
    # patch 表去算落位
    state.pending = new
    _sync_standalone_colorbars(state, record_only=True)
    # 图幅语义这一轮换没换（ADR 0098）：要在下面的还原循环把它从 applied 里摘掉**之前**比
    _frame_key = ("figure", "frame")
    frame_toggled = state.applied.get(_frame_key, _NOTHING) != new.get(_frame_key, _NOTHING)

    # ---------------- 别名组（见 ALIAS_GROUPS）----------------
    # 反查表按需建：它是 O(元素数) 的，而绝大多数 apply 一个广播型 prop 都
    # 没碰到，不该为它们付这笔钱。
    # 缓存认 `state.index_generation`：同一次 apply 里图例重建会换掉文字对象，旧表里
    # 查不到新对象（图例字号的 setter / 撤销都会重建）。
    _rev: dict[int, str] = {}
    _rev_gen: int | None = None

    def _reverse_index() -> dict:
        nonlocal _rev, _rev_gen
        if _rev_gen != state.index_generation:
            _rev = state_reverse_index(state)
            _rev_gen = state.index_generation
        return _rev

    def _alias_members(key: tuple, artist) -> list[tuple]:
        """这个 key 如果是广播型的，它会盖掉哪些窄 key。"""
        if key[1] not in _BROADCAST_PROPS or artist is None:
            return []
        resolver = ALIAS_GROUPS.get((_cls_key(artist), key[1]))
        return resolver(state, _reverse_index(), artist) if resolver else []

    # 窄 key → 盖着它的广播 key。只对这一轮真的会碰到的广播 prop 展开。
    #
    # **值是一个列表，不是一个 key**：同一个窄 key 可以有**多个**广播端。
    # 一个 mappable 交给 `fig.colorbar()` 两次时，两条色条的 cmap 都解析到
    # 同一个 `(mappable, "cmap")`——只存得下最后一个的话，撤掉第一条时另一条
    # 不进 dirty_groups、不重放，热态于是回到脚本原样，而全新重放里第二条
    # 还在生效（实测热态 viridis vs 重放 cividis）。
    owner: dict[tuple, list[tuple]] = {}
    for _bkey in dict.fromkeys(list(new) + list(state.applied)):
        if _bkey[1] not in _BROADCAST_PROPS:
            continue
        for _nkey in _alias_members(_bkey, state.resolve(_bkey[0])):
            owner.setdefault(_nkey, []).append(_bkey)
    #: 这一轮被动过的组（组 id = 广播 key）。组里任何一个成员被应用或还原，
    #: 都会把同组其他成员盖掉，所以整组都要重放——「值没变就跳过」那条捷径
    #: 对它们是错的，与 `_must_replay` 同一个道理。
    dirty_groups: set[tuple] = set()
    dirty_annotation_anchors: set[Annotation] = set()

    def _mark_restored(key: tuple, artist) -> None:
        """还原（或半路抛了的还原）动过这个键：几何标记与别名组标脏。"""
        nonlocal geometry_moved
        if _is_geometry_key(key[1], artist):
            geometry_moved = True
        if key[1] in ("xscale", "yscale") and isinstance(artist, Axes):
            which = key[1][0]
            siblings = {id(member) for member in tickmodel.shared_scale_axes(artist, which)}
            dependent = (key[1], f"{which}lim", f"invert_{which}")
            dirty_groups.update(
                other
                for other in new
                if other[1] in dependent and id(state.resolve(other[0])) in siblings
            )
        # 同一条线的两种位置 override 共用基准 transform 与 pin 表那一格：撤掉其中一条会把线放回脚本
        # 原样、摘掉 pin，另一条值没变也必须重放，否则热态停在脚本原位而全量重放落在它写下的位置
        # （Codex #2060 P1：先整条平移、再加拐点、撤销加拐点 → 线跳回脚本原位）
        peer = _LINE_POSITION_PEER.get(key[1])
        if peer is not None and isinstance(artist, Line2D):
            dirty_groups.add((key[0], peer))
        ann = _annotation_anchor_owner(artist, key[1])
        if ann is not None:
            dirty_annotation_anchors.add(ann)
        # 还原一个组员会把同组其他成员一起盖掉（广播还原写的是整组，
        # 窄的还原写的是广播本该管着的那一个）——整组标脏，下面重放。
        if key in owner:
            dirty_groups.update(owner[key])
        else:
            _members = _alias_members(key, artist)
            if _members:
                dirty_groups.add(key)
                # **对等的广播端也要标脏**。撤掉的这条把共享的那份状态
                # 还原成了脚本原样，而另一条色条的 override 还在生效——
                # 它的值一个字节没变，走「值没变就跳过」的捷径就永远
                # 不会被重放，热态于是停在脚本原样，而全新重放里它还在
                # （实测热态 viridis vs 重放 cividis）。
                for _nk in _members:
                    dirty_groups.update(owner.get(_nk, ()))

    # 项目默认的居中先撤回，整轮落定后再按这一轮重新带上（见 `_default_centering_apply`）
    _default_centering_clear(state.fig)

    # 上次应用、这次不在 → 恢复原值（originals 存的是本地坐标，与几何无关）。
    # 上一轮还原失败的键（`state.unrestored`）还在 applied 里，于是这里天然重试
    for key in list(state.applied):
        if key in new:
            continue
        artist = state.resolve(key[0])
        orig = state.originals.get(key)
        if artist is None and key in state.unrestored:
            # 欠着还原的元素这一轮解不出来：还不回去，也不许悄悄销账
            warnings.append(f"还原失败 {key[0]}.{key[1]}: 元素不存在")
            continue
        if artist is not None and key in state.originals:
            ck = _cls_key(artist)
            try:
                restore = _RESTORE.get((ck, key[1]))
                if restore is not None:
                    if getattr(restore, "_needs_state", False):
                        restore(artist, orig, state)
                    else:
                        restore(artist, orig)
                else:
                    setter = HANDLERS[(ck, key[1])][1]
                    if getattr(setter, "_needs_state", False):
                        setter(artist, orig, state)
                    else:
                        setter(artist, orig)
            except Exception as exc:  # noqa: BLE001 — 单条失败不拖垮整次渲染
                warnings.append(f"还原失败 {key[0]}.{key[1]}: {exc}")
                # **不销账**：applied / originals / alias_seeded 原样留着，下一次 apply
                # 接着重试。半路抛的还原可能已经写了一部分（几何、组员），照样标脏
                _mark_restored(key, artist)
                state.unrestored.add(key)
                continue
            _mark_restored(key, artist)
        state.applied.pop(key)
        state.originals.pop(key, None)
        state.original_values.pop(key, None)
        state.alias_seeded.discard(key)
        state.unrestored.discard(key)

    # 广播 prop 代采的「脚本原样」：广播自己也退场了就跟着清掉，否则
    # `originals` 会攒下一堆没有 applied 条目、永远没人回收的记录。
    # 广播还在的（只撤了窄的那一条）要留着——用户再点回来时还要用它。广播**还原失败、
    # 欠着账**的也算还在：它下一轮重试时要把组员一起写回去，组员的原样现在删了就没了
    for _nkey in list(state.alias_seeded):
        if _nkey in state.applied:
            continue
        if any(_b in new or _b in state.unrestored for _b in owner.get(_nkey, ())):
            continue
        state.originals.pop(_nkey, None)
        state.original_values.pop(_nkey, None)
        state.alias_seeded.discard(_nkey)

    # 应用新值：规范档位顺序（见 `_apply_rank`；组内保持列表序，sorted 稳定）
    def _rank(item):
        (gid, prop), _value = item
        # 次序位：组内成员必须排在**它的广播 prop 之后**。同一组 patch 无论
        # 列表序怎么排都得落成同一张图——热会话与全量重放同序是写回自检的
        # 前提。默认 0，不影响任何非别名 prop 的既有相对顺序。
        return (_apply_rank(prop, state.resolve(gid), gid), 1 if (gid, prop) in owner else 0)

    # 按 manifest 的字段读法记下「脚本原样」（`value_original`）。**在这一轮任何 setter 动手之前**
    # 把这一轮要第一次采样的元素全读一遍：元素之间有联动（色条外框就是色条轴的边框，改
    # `spine_linewidth` 会顺手改掉 `outline_width` 的读数），边改边读的话，后读的那个采到的是
    # 被别的 override 改过的值（实测）。一个元素只读一次。
    _field_snap: dict[str, dict] = {}

    def _snapshot(gid: str) -> dict:
        fields = _field_snap.get(gid)
        if fields is None and _ORIGINAL_READER is not None and state.pristine_fields is not None:
            fields = state.pristine_fields.get(gid)
        if fields is None:
            sm, shown = _standalone_sm_of(state, gid), None
            try:
                if sm is not None and (gid, "cmap") not in state.applied:
                    # 独立 ScalarMappable 被组广播同步改过色图：「脚本原样」要按它的原样读
                    shown = sm.get_cmap()
                    sm.set_cmap(sm._mm_orig_cmap)  # noqa: SLF001
                fields = _ORIGINAL_READER(state, gid) if _ORIGINAL_READER is not None else {}
            except Exception:  # noqa: BLE001 — 读不出 = 不知道，前端按保守路径走
                fields = {}
            finally:
                if shown is not None:
                    sm.set_cmap(shown)
            _field_snap[gid] = fields
        return fields

    def _capture_original_value(k: tuple) -> None:
        fields = _snapshot(k[0])
        if k[1] in fields:
            state.original_values[k] = fields[k[1]]

    if _ORIGINAL_READER is not None:
        for _k in new:
            if _k not in state.originals:
                _snapshot(_k[0])

    drawn_after_geometry = False
    frames_settled = False
    try:
        for key, value in sorted(new.items(), key=_rank):
            gid, prop = key
            if prop == COPY_PROP:
                # 副本此刻还不存在：先建（或复用），随后与别的 prop 一样记账
                try:
                    artist, _created = _ensure_copy(state, gid, value, warnings)
                except Exception as exc:  # noqa: BLE001
                    warnings.append(f"应用失败 {gid}.{prop}: {exc}")
                    continue
                if artist is None:
                    continue
                if _created:
                    # 新对象是它自己的「脚本原样」：读一次、记进 pristine 与本轮快照，
                    # 热态（副本早已存在）与冷重放（本轮新建）的 `value_original` 才同一口径
                    _field_snap.pop(gid, None)
                    _snapshot(gid)
                    if state.pristine_fields is not None:
                        state.pristine_fields[gid] = _field_snap[gid]
            else:
                artist = state.resolve(gid)
            if artist is None:
                if _COPY_GID.match(gid):
                    # 副本没有了（`copy_of` 被去掉）而它的其它修改还在：旧账作废，下次副本回来时重新落
                    for _k in [k for k in state.applied if k[0] == gid]:
                        _forget_key(state, _k)
                warnings.append(f"元素不存在（脚本可能已改动）: {gid}")
                continue
            handler = HANDLERS.get((_cls_key(artist), prop))
            if handler is None:
                if prop not in known_props():
                    # 这一版没有任何一类元素认得这个 prop 名：是更新的 Tavotto 写下的（新的编辑方式），
                    # 不是写错。不应用、不报 warning——项目照样打开，元素停在脚本 / 别的修改给的位置；
                    # override 原样留在项目文件里，换回新版本还在（`future_props`）。认得这个名字、只是
                    # 这一类元素不支持的，照旧报「属性不支持」
                    future.append(f"{gid}.{prop}")
                    continue
                warnings.append(f"属性不支持: {gid}.{prop}")
                continue
            # 几何组应用完、进入其余 prop 之前强制一次布局：aspect="equal" 的
            # 子图只有 draw 才 apply_aspect，不刷新的话 figure 锚定的换算会拿着
            # 旧 transform 落错位置（AFM 方图上尤其明显）
            if geometry_moved and not drawn_after_geometry and not _is_geometry_key(prop, artist):
                drawn_after_geometry = True
                try:
                    with image_pixels_skipped(state.fig):
                        state.fig.draw_without_rendering()
                except Exception:  # noqa: BLE001 — 布局刷新失败不拦渲染
                    pass
            # 刻度两档要数「此刻有几条自动刻度」，条数随轴长变；长宽比却要到 draw 才收窄轴框
            if not frames_settled and _apply_rank(prop, artist, gid) >= _RANK_TICK_MODEL:
                frames_settled = True
                _settle_aspects(state.fig)
            # **判据是「上次应用过 **且** 值没变」，不是 `.get(key) == value`**：
            # 后者把「这个 key 从没应用过」（`.get` 回 None）与「这一次的值
            # 就是 null」当成了同一件事，于是任何 null 取值的 override 在
            # **第一次**就被跳过——setter 从没跑过、`applied` 里也没有它，
            # 表现是「改了没反应」，而且没有任何 warning。
            # `loc_anchor = null`（把外侧图例收回子图内）第一次就撞上它。
            if key in state.applied and state.applied[key] == value:
                # 值没变也要重放：① figure 锚定的位置（几何动过，本地坐标已失效）；
                # ② 刻度定位与刻度文字（它们按当前状态重算，见 `_must_replay`）；
                # ③ 别名组里被同组其他成员盖掉的（见 ALIAS_GROUPS / dirty_groups）
                if (
                    not (
                        geometry_moved
                        and (
                            prop in _FRAC_ANCHORED
                            # 裁切框的外伸固定为英寸：改 size_mm（含还原）后，F→G
                            # 的比例变了，旧 axes.position 的 G 分数必须重新换算。
                            # figsize / 无 frame 的换算是恒等，保留原来的跳过路径。
                            or (
                                prop == "position" and pathgeom.frame_outsets(state.fig) is not None
                            )
                        )
                    )
                    and not (frame_toggled and prop in _FRAME_RELATIVE)
                    and not _must_replay(prop, artist, state)
                    and key not in dirty_groups
                    and not dirty_groups.intersection(owner.get(key, ()))
                    and _annotation_anchor_owner(artist, prop) not in dirty_annotation_anchors
                    # ④ 上一轮撤掉它时还原失败、此刻又回到列表里：图上停的是半改状态，
                    #    不是 applied 里记的那个值
                    and key not in state.unrestored
                ):
                    continue
            elif _is_geometry_key(prop, artist):
                geometry_moved = True
            getter, setter = handler
            try:
                if key not in state.originals:
                    # **同名的对等广播共用一份「原样」**。两条色条指着同一个
                    # mappable 时，第二条的 cmap 原样是在第一条已经改过之后
                    # 采的——采到的是 plasma 而不是脚本的 viridis，于是「两条
                    # 都撤掉」之后热态停在中间态（实测 plasma vs 重放 viridis），
                    # 而 `_compare_manifests` 只比几何、看不见颜色，写回会
                    # 静默写出与用户所见不同的色图。
                    #
                    # 判据限得很窄：**窄成员的 prop 名与广播自己同名**——那才
                    # 是「两个 gid 指着同一个值」。`fill` → `facecolor` 这类
                    # 改名换型的别名不适用，照旧读实况。
                    _seeded = _NOTHING
                    _seeded_from = None
                    # 两条路都指向同一件事——「这个值的脚本原样已经有人采过了」：
                    #   ① 窄成员自己被采过（mappable 在元素表里的常规情形）；
                    #   ② 只有**对等的广播端**采过。独立 mappable
                    #      （`fig.colorbar(ScalarMappable(...), ax=ax)`）走的是
                    #      这一条：那个 mappable **不是 Artist**，`HANDLERS` 里
                    #      没有它的 cmap，窄成员根本采不了原样（`alias_seeded`
                    #      为空）。对等广播端的 getter 与自己是同一个，类型天然
                    #      一致。
                    # **只看组员表里的第一个**——它是这条广播「指着同一个值」的那个
                    # 窄成员（色条 → 它的 mappable；独立 mappable 是分组令牌）。后面的
                    # 组员是**色阶兄弟**（共用 norm、各拿各的 cmap），它们的原样不是
                    # 我的：两条色条各挂一块共用 norm 的网格、或独立 mappable 与登记
                    # 网格共用 norm 时，按「同名」去兄弟身上找会把别人的色图当成自己
                    # 的原样（#474 评审第八轮）。
                    _members = _alias_members(key, artist)
                    _prim = _members[0] if _members else None
                    # **判据不是「同名」**，是这条广播的 prop 与组员**指着同一个值**
                    # （resolver 上的 `_shared_value`，见 `_alias_colorbar_mappable`）。
                    # 柱系列的 `facecolor` 广播到每根柱子也是同名，但那是**容器 → 成员**：
                    # 每根柱子有自己的一份值，共用原样会拿错形状（实测：还原时报
                    # `Invalid RGBA argument: 0.1215…`，等价矩阵的 s8-alias-mixed-reversed
                    # 当场红）——那一族没有这个标记，照旧读 getter。
                    # 色条：cmap 只与它的 mappable（第一个组员）同值，vmin / vmax 与全部
                    # 组员同值（norm 是共用的一份）。组员里谁已经有原样记录（被自己的
                    # override 采过、或被另一条广播代采过），那份就是色条的原样；读 getter
                    # 读到的是**改过之后**的实况，全撤会停在中间态（第九轮评审两条 P2）。
                    _shared = getattr(
                        ALIAS_GROUPS.get((_cls_key(artist), key[1])), "_shared_value", None
                    )
                    if _shared is not None:
                        _cands = _members if _shared == "all" else _members[:1]
                        for _nk in _cands:
                            if _nk[1] == key[1] and _nk in state.originals:
                                _seeded = state.originals[_nk]
                                _seeded_from = _nk
                                break
                    if _seeded is _NOTHING and _prim is not None:
                        # ② 对等广播端采过：**它也得把同一个窄成员当第一个组员**——
                        # 独立 mappable 的两条色条共用一个令牌是这种；把兄弟当组员的
                        # 色条不是（它的第一个组员是它自己的 mappable）
                        for _b in owner.get(_prim, ()):
                            if _b == key or _b[1] != key[1] or _b not in state.originals:
                                continue
                            _bm = _alias_members(_b, state.resolve(_b[0]))
                            if _bm and _bm[0] == _prim:
                                _seeded = state.originals[_b]
                                _seeded_from = _b
                                break
                    if _seeded is _NOTHING:
                        _capture_original_value(key)
                        # 刻度线几项共用第一次改动前的原样。撤掉任一项先整组还原，
                        # 留下的项由 _must_replay 重放，否则逐项撤销会停在中间态。
                        if isinstance(artist, TickSet) and prop in tickmodel.TICK_LINE_PROPS:
                            peer = next(
                                (
                                    (gid, p)
                                    for p in tickmodel.TICK_LINE_PROPS
                                    if (gid, p) in state.originals
                                ),
                                None,
                            )
                            state.originals[key] = state.originals[peer] if peer else getter(artist)
                        else:
                            state.originals[key] = _anchor_original(
                                state, artist, prop, getter(artist)
                            )
                        # 柱系列：getter 读的是**此刻**每根柱的值，单柱若已先被改过（originals 里有它的脚本
                        # 原样），系列代采的那一份必须用单柱的原样，否则全撤时系列的还原把单柱的编辑写回
                        # （#968，Codex #972 r4250928441）。成员序与 getter 的列表序一致（同取 `grp.artists`）
                        if getattr(
                            ALIAS_GROUPS.get((_cls_key(artist), key[1])), "_member_aligned", False
                        ) and isinstance(state.originals[key], list):
                            _mem = _alias_members(key, artist)
                            if len(_mem) == len(state.originals[key]):
                                state.originals[key] = [
                                    state.originals.get(m, cur)
                                    for m, cur in zip(_mem, state.originals[key])
                                ]
                                # `value_original` 同理：系列字段的读数取自第一根柱（`_bar_series_fields` 的
                                # `rects[0]`），它若已被单柱先改过，快照里读到的是编辑后的值，要改借单柱那份
                                # （Codex #972 r4251097939）
                                if _mem and _mem[0] in state.original_values:
                                    state.original_values[key] = state.original_values[_mem[0]]
                        # 色条的刻度字号 / 颜色同理：刻度组若已先被改过，那条轴的原样借它采下的那一份
                        if getattr(
                            ALIAS_GROUPS.get((_cls_key(artist), key[1])), "_tick_aligned", False
                        ):
                            for m in _alias_members(key, artist):
                                if m in state.originals:
                                    axis = "xy".index(state.resolve(m[0]).which)
                                    state.originals[key][axis] = state.originals[m]
                                    if m in state.original_values:
                                        state.original_values[key] = state.original_values[m]
                        # 误差棒：整条的原样里含着误差线那一份。`ecolor` 先改过的话，此刻读到的误差线已是改后的
                        # 颜色，要换成它记下的脚本原样，否则两条都撤时误差线停在改后的颜色
                        if getattr(
                            ALIAS_GROUPS.get((_cls_key(artist), key[1])), "_part_of_original", False
                        ):
                            for m in _alias_members(key, artist):
                                state.originals[key] = {
                                    **state.originals[key],
                                    **state.originals.get(m, {}),
                                }
                    else:
                        # 借来的原样（对等广播端 / 组员采的，同名 prop、指着同一个值）：`value_original`
                        # 也借它那一份——此刻自己的实况已经被对方改过，读不得。不借的话热会话（先改了对方）
                        # 与全新重放（自己先采）报出两份不同的 manifest（`test_hot_equals_replay_after_removal`）
                        state.originals[key] = _seeded
                        if _seeded_from in state.original_values:
                            state.original_values[key] = state.original_values[_seeded_from]
                # 广播型 prop：**在自己动手之前**把组内窄 prop 的「脚本原样」
                # 一起采下来。等窄 prop 自己被应用时再采就晚了——那时读到的
                # 已经是被广播改过的值，撤销就回不到原样（这正是本 bug）。
                members = _alias_members(key, artist)
                if members:
                    dirty_groups.add(key)
                    for nkey in members:
                        if nkey in state.originals:
                            continue
                        nart = state.resolve(nkey[0])
                        nh = HANDLERS.get((_cls_key(nart), nkey[1])) if nart is not None else None
                        if nh is None:
                            continue
                        try:
                            _capture_original_value(nkey)
                            state.originals[nkey] = nh[0](nart)
                            state.alias_seeded.add(nkey)
                        except Exception:  # noqa: BLE001 — 采不到就退回旧行为
                            pass
                if prop == "fontfamily" and isinstance(value, dict):
                    _apply_family_selection(artist, value, state.originals[key])
                elif getattr(setter, "_needs_state", False):
                    setter(artist, value, state)
                else:
                    setter(artist, value)
                state.applied[key] = value
                ann = _annotation_anchor_owner(artist, prop)
                if ann is not None:
                    dirty_annotation_anchors.add(ann)
                # 重新落成了请求值：欠的还原一笔勾销（originals 一直留着，仍是脚本原样）
                state.unrestored.discard(key)
            except Exception as exc:  # noqa: BLE001
                warnings.append(f"应用失败 {gid}.{prop}: {exc}")
    finally:
        # 下一次 apply 绝不能拿着上一批的 patch 表去算落位
        state.pending = {}
        # 已应用的那些 key 各自带来的身份（快照原样交出去，见 FigState.applied_identity）
        state.applied_identity = {k: v for k, v in carried.items() if k in state.applied}

    # 图例项跟随源对象（派生显示，不进 applied）。放在整轮之后：源对象的
    # 改动与还原都已落定，此刻派生出来的才是「这一次改完之后」的样子。
    _sync_standalone_colorbars(state)
    legendmodel.sync_legends(state)
    # 图例重建换掉了文字对象：项目默认的居中要在它之后带上
    _default_centering_apply(state, new)

    # 矩形尺寸和位置是同一个几何模型。xlim / invert 与它们同档、顺序可能在后：
    # 在整轮落定后按当前轴重算一次，避免热态留着上一轮的宽高。布局引擎每次 draw
    # 仍走同一个 _place_patch，排版输入先放回脚本原样。
    pins = list(_text_pins(state.fig).items())
    gid_by_artist: dict[int, str] | None = None
    for artist, (pos, _native) in pins:
        if getattr(artist, "_mm_size_frac", None) is None:
            continue
        _place_patch(artist, pos)
        error = getattr(artist, "_mm_size_error", None)
        if error:
            if gid_by_artist is None:
                # 同一 artist 若在 index 中有多个别名，保留首次出现的 gid（与原线性扫描一致）
                gid_by_artist = {}
                for g, a in state.index.items():
                    gid_by_artist.setdefault(id(a), g)
            gid = gid_by_artist.get(id(artist), "patch")
            warnings.append(f"应用失败 {gid}.size_frac: {error}")

    # 只在改过线型 / 线宽时扫（放在最后：图例重建出来的示意线也要扫到）
    if any("linestyle" in prop or prop.endswith("width") for _gid, prop in state.applied):
        _heal_zero_dash_strokes(state.fig)

    return warnings
