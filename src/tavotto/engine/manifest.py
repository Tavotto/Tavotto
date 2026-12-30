"""元素清单（worker 子进程内使用）。

instrument(state)：build 后调用一次——走 Figure 的 artist 树，
按确定性树序赋 gid（axes_0.title / axes_0.texts_2 / fig.texts_0 …），
把可编辑元素登记进 FigState。

build_manifest(state)：每次渲染后调用——读取元素当前属性值与 bbox
（figure 分数坐标、top-origin），产出发给前端的 manifest dict。
"""

from __future__ import annotations

import hashlib
import math
import os
import re
import sys
import threading
import time
from contextlib import ExitStack, contextmanager, nullcontext
from contextvars import ContextVar
from functools import lru_cache, wraps

import matplotlib as mpl
from matplotlib import (
    cbook as mcbook,
    collections as mcollections,
    colors as mcolors,
    font_manager,
    text as mtext,
)
from matplotlib.axes import Axes
from matplotlib.axis import Axis
from matplotlib.collections import (
    Collection,
    LineCollection,
    PathCollection,
    PolyCollection,
    QuadMesh,
    TriMesh,
)
from matplotlib.container import BarContainer, ErrorbarContainer, StemContainer
from matplotlib.contour import ContourSet
from matplotlib.figure import SubFigure
from matplotlib.image import AxesImage, FigureImage
from matplotlib.lines import Line2D
from matplotlib.markers import MarkerStyle
from matplotlib.offsetbox import AnchoredOffsetbox, AnnotationBbox, OffsetBox, TextArea
from matplotlib.patches import ConnectionPatch, FancyArrowPatch, Patch
from matplotlib.path import Path
from matplotlib.table import Table
from matplotlib.text import Annotation, Text
from matplotlib.textpath import text_to_path
from matplotlib.transforms import Bbox, IdentityTransform

import facemetadata
import figrelations
import mixedtext
import pathgeom
import seriesrole
from axestraversal import axis_drawn, frame_drawn, ordered_axes
from colorbarmodel import (
    ColorbarProxy,
    _cb_axis,
    _cb_tick_color,
    _cb_tick_fontsize,
    adopt_equal_scales,
    bind_raster_fields,
    coincident_shared_axes_pairs,
    colorbar_host_count,
    colorbar_maps,
    colorbar_outer_box,
    declared_parents,
    field_image_of,
    follow_map,
    scale_colorbars,
    scale_gids,
    scale_siblings,
)
from colorscale import (
    CMAP_DEFINITION_ATTR,
    CMAPS,
    color_scale_fields,
    colorbar_layout_fields,
    colorbar_outline_fields,
    colorbar_tick_fields,
)
from legendmodel import (
    _LEGEND_HANDLE_MARKER_OPTS,
    _LEGEND_LOCS,
    LEGEND_BINDINGS,
    LegendEntries,
    _frame_rounded,
    _legend_entry_order,
    _legend_loc_name,
    bind_colormap_swatches,
    bind_legend_entries,
    bind_verified_sources,
    empty_caption_boxes,
    legend_anchor_state,
    legend_entries,
    legend_pos_cfg,
    legend_proxy_names,
    legend_style_mismatch,
    legend_verified_gid,
    markers_in_line_color,
    patch_ink,
    proxy_series_match,
    series_label_key,
    series_parts_index,
)
from manifest_fields import (
    AXIS_FRAME_SIDES,
    LEGEND_SPACING_LIMITS,
    axes_position_field,
    axis_aspect_field,
    axis_facecolor_field,
    axis_frame_fields,
    axis_grid_fields,
    axis_invert_field,
    axis_limits_field,
    axis_scale_field,
    axis_tick_side_fields,
    bar_paint_fields,
    bar_width_field,
    collection_stroke_fields,
    errorbar_cap_fields,
    errorbar_ecolor_field,
    errorbar_stroke_fields,
    fill_color_field,
    hatch_paint_fields,
    hatch_pattern_field,
    layer_order_field,
    legend_columns_field,
    legend_entry_order_field,
    legend_spacing_fields,
    marker_field as _marker_field,
    opacity_field,
    point_size_field,
    visibility_field,
)
from overrides import (
    _ARROWSTYLES,
    _FONT_PRESENT as _FONT_PRESENT,  # 测试要清的那张探测缓存（显式再导出）
    BBOX_DEFAULTS,
    COPY_LABEL_SUFFIX,
    HATCHES,
    LINE_POINTS_MAX,
    NO_COLOR,
    FigState,
    SeriesGroup,
    _arrow_style,
    _arrowstyle_name,
    _axis_arrows_on,
    _boxstyle_info,
    _cls_key,
    _grid_prop,
    _grid_visible,
    _linecoll_linestyle_name,
    _linestyle_name,
    _stroke_state,
    _unit_scalar,
    alias_covers,
    alias_pure,
    annotation_arrow_display,
    annotation_arrow_owner,
    annotation_fraction,
    annotation_text_draggable,
    artist_identity,
    aspect_text,
    centering_row,
    cjk_fallback_candidates,
    collection_caps,
    collection_edge_rgba,
    collection_face_rgba,
    collection_linewidths,
    collection_sizes,
    color_mapping_is_live,
    colorbar_mapping_is_live,
    entry_face_index,
    errorbar_can_draw_caps,
    errorbar_drawn_caps,
    errorbar_linewidth_members,
    fallback_tail,
    font_display_names,
    font_face_index,
    font_file_key,
    font_installed,
    gradient_base_hex,
    gradient_detect,
    gradient_legend_candidates,
    gradient_legend_linked,
    gradient_stops,
    gradient_swatch_groups,
    image_pixels_skipped,
    is_linecoll_family,
    legend_handle_props,
    mathtext_roman_pattern,
    offsetbox_draggable,
    offsetbox_frame,
    on_axes3d,
    open_font_face,
    patch_resize_geometry,
    register_font_name_aliases,
    remember_axis_directions,
    scale_options,
    script_patch_face,
    set_element_registrar,
    set_original_reader,
    state_reverse_index,
    sync_font_caches,
    text_linespacing,
    text_offset,
    to_hex,
)
from spinemodel import (
    spine_all_color,
    spine_all_width,
    spine_cfg,
    spine_side_color,
    spine_side_width,
)
from tickmodel import (
    _TICK_FORMATS,
    _TICK_MINOR_FORMATS,
    TickLabel,
    TickSet,
    _minor_tick_prop,
    _tick0,
    capture_axis_scale,
    drawn_tick_label_entries,
    tick_format_name,
    tick_major_mode,
    tick_major_step,
    tick_major_values,
    tick_mark_color,
    tick_minor_format,
    tick_minor_mode,
    tick_minor_step,
    tick_minor_visible,
    tick_side_visible,
    ticklabel_memo,
    uniform_tick_pad,
)

_SKIP_LABELS = ("_child", "_nolegend_")


#: 「存盘后脚本又改过这张图」的标记名——与 `figcapture.MODIFIED_AFTER_SAVE` 同一个字面量（manifest 不 import
#: figcapture；`tests/test_modified_after_save.py` 钉着两边相等）
MODIFIED_AFTER_SAVE_ATTR = "_mm_modified_after_save"
#: 保存瞬间快照的结论属性（同源对：figcapture.SAVE_MOMENT；`tests/test_save_moment.py` 钉相等）
SAVE_MOMENT_ATTR = "_mm_save_moment"


def _offsetbox_texts(art) -> list:
    """框（`AnnotationBbox` / `AnchoredText` / 自己拼的 `HPacker` …）里的每段文字，按绘制顺序。

    文字装在 OffsetBox 树里：`AnnotationBbox.offsetbox` → `HPacker` / `VPacker` → `TextArea._text`；
    `DrawingArea` / `AuxTransformBox`（`AnchoredDrawingArea` 一族）里则是 `add_artist` 进去的 `Text` 本身。
    只顺着 OffsetBox 一族往下走，叶子只收 `Text`（`DrawingArea` 里的图块不是文字）。
    """
    out: list = []
    seen: set[int] = set()

    def walk(box) -> None:
        if id(box) in seen:
            return
        seen.add(id(box))
        if isinstance(box, TextArea):
            t = getattr(box, "_text", None)
            if isinstance(t, Text):
                out.append(t)
            return
        for child in box.get_children():
            if isinstance(child, OffsetBox):
                walk(child)
            elif isinstance(child, Text) and id(child) not in seen:
                seen.add(id(child))
                out.append(child)

    root = art.offsetbox if isinstance(art, AnnotationBbox) else art
    if isinstance(root, OffsetBox):
        walk(root)
    return out


def _register_offsetbox_texts(state: FigState, parent_gid: str, art) -> None:
    """框里的文字登记成可编辑文字（用户反馈：`AnnotationBbox(HPacker([TextArea, TextArea]))` 的
    「98.8% (79/80)」右键只有隐藏，改不了字）。

    位置归打包器：每次 draw 都由 `HPacker` / `VPacker` / 锚定规则重排，写进去的落位一画就被顶掉，
    所以**不宣称可拖**（拖的是外面那个框，ADR 0100）；旋转 / 对齐在框里同样无意义，
    `_fields_for` 按 `_mm_offsetbox_box`（文字所在的外框）把它们拿掉。文字、字号、颜色、字重、字体照常走 text handler，
    框的大小随文字现量（TextArea 每次 draw 都重新测量）。
    """
    known = state.index_ids()
    for k, t in enumerate(_offsetbox_texts(art)):
        if id(t) in known or not t.get_text():
            continue
        # 记下外框：既当「这是框里的文字」的标记，也让 build_manifest 在外框隐藏时跳过它
        t._mm_offsetbox_box = art  # noqa: SLF001
        _register(state, f"{parent_gid}.texts_{k}", t, "text", f"文字 “{_snippet(t.get_text())}”")


def _register_figure_level(state: FigState, owner, prefix: str, counts: dict[str, int]) -> None:
    """登记直接挂在整张图（或 SubFigure）上的元素：`fig.texts` / `fig.legends` /
    `fig.artists` / `fig.patches` / `fig.lines` / `fig.images`，再递归进 `owner.subfigs`。

    从前只登记根图的文字、图例与锚定框，`fig.add_artist(Polygon(..., transform=fig.transFigure))`
    这类跨子图的连接梯形 / 分隔线 / 框，以及 SubFigure 里的 suptitle、文字、图例、形状**全部点不中**
    （普查只报一个「SubFigure × 2」）。图级元素与子图里的同族元素**同一套角色与 setter**：
    形状 `pos_frac` 按 transform 平移（`overrides._set_patch_pos_frac`，SubFigure 里也按根图分数算）、
    独立箭头 `endpoints_frac`、文字 `pos_frac`、线 / 线组 / 位图的样式字段，没有新机制。

    gid：根图沿用已发出的 `fig.texts_i` / `fig.legend_i` / `fig.artists_j`，新增
    `fig.patches_j` / `fig.lines_j` / `fig.images_j`；SubFigure 是 `fig.subfigs_k.<同上>`
    （k 是 `owner.subfigs` 下标，嵌套就再接一段）。序号都是所属列表的下标，补登记不挪已有名字。
    `counts` 是整张图共用的标签计数（「形状 3」不因换了个 SubFigure 又从 1 数起）。
    """
    known = state.index_ids()
    # 直接 `fig.patches.append(...)` / `fig.lines.append(...)`（没走 `add_artist`、构造时也没传
    # `figure=fig`）的那些 `get_figure()` 是 None：照样画得出来，但拖动要按所在的图换算。补上
    # `add_artist` 本来就会做的那一步（只设归属，不改样式与几何）
    for lst in ("patches", "lines", "images", "artists", "texts"):
        for art in getattr(owner, lst, []) or []:
            if getattr(art, "get_figure", None) is not None and art.get_figure() is None:
                art.set_figure(owner)

    def nth(kind: str) -> int:
        counts[kind] = counts.get(kind, 0) + 1
        return counts[kind]

    def register_text(gid: str, t) -> None:
        if t.get_text():
            _register(state, gid, t, "text", f"文字 “{_snippet(t.get_text())}”", draggable=True)

    def register_patch(gid: str, pt) -> None:
        if isinstance(pt, FancyArrowPatch):
            # 图级独立箭头（含 `ConnectionPatch`）：端点契约与 `ax.add_patch` 的同一份
            pt._mm_arrow_standalone = True  # noqa: SLF001
            _register(state, gid, pt, "arrow_patch", f"箭头 {nth('arrow')}")
        else:
            _register(state, gid, pt, "patch", f"形状 {nth('shape')}", draggable=True)

    def register_line(gid: str, ln) -> None:
        lab = str(ln.get_label())
        nice = f"曲线 “{_snippet(lab)}”" if lab and not lab.startswith("_") else None
        # 图级的线是排版（分隔线、跨子图的连线），位置不是数据：与形状一样可拖
        _register(state, gid, ln, "line", nice or f"曲线 {nth('line')}", draggable=True)

    for i, t in enumerate(owner.texts):
        if id(t) not in known and not getattr(t, "_mm_copy", None):
            register_text(f"{prefix}.texts_{i}", t)
    for i, leg in enumerate(getattr(owner, "legends", []) or []):
        if id(leg) not in known:
            _register_legend(state, f"{prefix}.legend_{i}", leg)
    for j, pt in enumerate(getattr(owner, "patches", []) or []):
        if id(pt) not in known:
            register_patch(f"{prefix}.patches_{j}", pt)
    for j, ln in enumerate(getattr(owner, "lines", []) or []):
        if id(ln) not in known:
            register_line(f"{prefix}.lines_{j}", ln)
    for j, im in enumerate(getattr(owner, "images", []) or []):
        if id(im) not in known:
            _register(state, f"{prefix}.images_{j}", im, "image", f"图像 {nth('image')}")
    # `fig.add_artist(...)` 不按类型改道（Axes 会把 Patch / Line2D 分进 patches / lines，Figure
    # 不会），所以这里什么都可能有：按族分派到与子图里同一套角色
    for j, art in enumerate(getattr(owner, "artists", []) or []):
        # 图内副本（ADR 0207）带着自己的 gid 由 `overrides._ensure_copy` 登记，不再以序号名登记一次
        if id(art) in known or getattr(art, "_mm_copy", None):
            continue
        gid = f"{prefix}.artists_{j}"
        if isinstance(art, (AnchoredOffsetbox, AnnotationBbox)):
            if isinstance(art, AnchoredOffsetbox):
                _svg_group(art)
            _register(
                state,
                gid,
                art,
                "artist",
                f"{type(art).__name__} {j + 1}",
                draggable=offsetbox_draggable(art),
            )
            _register_offsetbox_texts(state, gid, art)
        elif isinstance(art, Text):
            register_text(gid, art)
        elif isinstance(art, Patch):
            register_patch(gid, art)
        elif isinstance(art, Line2D):
            register_line(gid, art)
        elif isinstance(art, Collection):
            # 图上的集合位置都是排版（没有 transData）：与图级的形状、线一样可拖
            drag = _layout_anchored_artist(art)
            if is_linecoll_family(art):
                _register(state, gid, art, "linecoll", f"线组 {nth('linecoll')}", draggable=drag)
            else:
                _register(state, gid, art, "collection", _coll_label(art, j), draggable=drag)
        elif isinstance(art, (AxesImage, FigureImage)):
            _register(state, gid, art, "image", f"图像 {nth('image')}")
        else:
            # 认不出来的 Artist：与 `ax.artists` 同一口径，只开 visible / zorder
            _register(state, gid, art, "artist", f"{type(art).__name__} {j + 1}")
    for k, sub in enumerate(getattr(owner, "subfigs", []) or []):
        _register_figure_level(state, sub, f"{prefix}.subfigs_{k}", counts)


def _annotation_is_callout(text: Annotation) -> bool:
    """有箭头、依赖数据或不能确认定位方式的注释不作可挪动的子图序号。"""
    if text.arrow_patch is not None:
        return True

    target = text.anncoords
    offset = isinstance(target, str) and target == "offset points"
    return not (
        annotation_fraction(text, text.xycoords) and (offset or annotation_fraction(text, target))
    )


def _depends_on(t, node) -> bool:
    """`t` 是不是 `node`、或经 matplotlib 的 transform 依赖图挂在 `node` 上。

    沿 `node._parents` 往上走：`a + b`（Composite）、`blended_transform_factory`（Blended）、
    `TransformWrapper` 构造时都 `set_children`，依赖 `node` 的 transform 一律在这张图里。"""
    seen: set[int] = set()
    stack = [node]
    while stack:
        n = stack.pop()
        if n is t:
            return True
        if id(n) in seen:
            continue
        seen.add(id(n))
        for ref in list(getattr(n, "_parents", {}).values()):
            parent = ref()
            if parent is not None:
                stack.append(parent)
    return False


def _layout_anchored_transform(t, fig, ax=None) -> bool:
    """这条 transform 落的是不是排版坐标：不经过 `ax.transData`（有 ax 时），并且挂在认得的排版
    坐标系上（子图框 / 子图幅 / 图幅 / 英寸）。没登记依赖的自定义 transform 判不出来，按数据处理。"""
    if ax is not None and _depends_on(t, ax.transData):
        return False
    roots = [] if ax is None else [ax.transAxes]
    if fig is not None:
        roots.append(fig.transSubfigure)
        root = pathgeom.root_figure(fig)
        roots.extend((root.transFigure, root.dpi_scale_trans))
    return any(_depends_on(t, r) for r in roots)


def _layout_anchored_line(ln, ax) -> bool:
    """子图里这条线的位置是不是排版而不是数据（ADR 0100 修订 2026-11-18）。

    两条都要成立：x、y 都不经过 `transData`（`axhline` 一边是数据、`transData + 平移`
    整条是数据，都不算）；并且落在认得的排版坐标系上（子图框 / 图幅 / 英寸）——
    没登记依赖关系的自定义 transform 判不出来，按数据处理、不宣称可拖。"""
    return _layout_anchored_transform(ln.get_transform(), ax.get_figure(), ax)


def _layout_anchored_artist(a, ax=None) -> bool:
    """集合 / 位图的位置是不是排版（同一修订）。落位用的那条 transform 判排版坐标：散点是 offset
    transform（路径 transform 只是 marker 的像素尺，但也不许经过数据），线组 / 图形集合 / 位图是
    artist 自己的 transform；还要量得出位置（`pathgeom.layout_extent`，与拖动同一把尺）。

    等值线（`ContourSet`）不拖：它的 `clabel` 文字是另外的元素，不会跟着走。"""
    if isinstance(a, ContourSet):
        return False
    fig = a.get_figure()
    tr = a.get_transform()
    if isinstance(a, Collection) and pathgeom.collection_uses_offsets(a):
        if ax is not None and _depends_on(tr, ax.transData):
            return False
        pos = a.get_offset_transform()
    elif isinstance(a, (Collection, AxesImage, Table)):
        pos = tr
    else:
        return False
    if not _layout_anchored_transform(pos, fig, ax):
        return False
    return pathgeom.layout_extent(a) is not None


def _line_points_frac(ln, W: float, H: float) -> list[list[float]] | None:
    """可拖的线的每个顶点此刻落在哪（figure 分数、top-origin）：前端按段 / 按点拖它们，写
    `("line", "points_frac")`（ADR 0100 修订 2026-11-19）。2 到 `LINE_POINTS_MAX` 个、全是有限值才给；
    更长的是曲线，只整条平移。坐标与 `anchor` 同一套换算（显示像素 / 图幅）。"""
    try:
        disp = ln.get_transform().transform(ln.get_xydata())
    except Exception:  # noqa: BLE001
        return None
    if not 2 <= len(disp) <= LINE_POINTS_MAX or not all(
        math.isfinite(v) for row in disp for v in row
    ):
        return None
    return [[float(x) / W, 1.0 - float(y) / H] for x, y in disp]


def _snippet(text: str, n: int = 18) -> str:
    text = " ".join(text.split())
    return text if len(text) <= n else text[: n - 1] + "…"


def _legend_proxy_names_safe(fig) -> dict[int, str]:
    """`legendmodel.legend_proxy_names` 的护栏：显示名是锦上添花，算不出就当没有。"""
    try:
        return legend_proxy_names(fig)
    except Exception as exc:  # noqa: BLE001
        print(f"[legend] 代理句柄显示名推断失败: {exc}", file=sys.stderr)
        return {}


def _relabel(registered: str, text: str) -> str:
    """把登记名里引号中的那段换成当前文字（前缀是角色名，原样保留）。"""
    head = registered.split("“", 1)[0]
    # 图内副本（ADR 0207）的登记名以「 的副本」收尾：换字时尾巴保留，元素树里才分得清源与副本
    tail = COPY_LABEL_SUFFIX if registered.endswith(COPY_LABEL_SUFFIX) else ""
    return f"{head}“{_snippet(text)}”{tail}"


def _svg_group(art, *, image_scope: ExitStack | None = None) -> None:
    """让一个自己不开 SVG 组的 artist 按 gid 开一个（幂等）。

    `AnchoredOffsetbox.draw` 直接画外框与孩子、不 `open_group`，于是预览 SVG 里没有
    `id=<gid>` 的节点：拖动时前端的乐观预览（平移那个 `<g>`）找不到它，框不跟手、松手才跳
    过去（ADR 0100）。包一层实例级 draw：只在 SVG 里多一个 `<g>`，别的后端的
    `open_group` 是空操作，像素一个不变。
    """
    if art.__dict__.get("_mm_svg_group"):
        return
    native = art.draw
    image = image_scope is not None

    def draw(renderer, *args, **kwargs):
        gid = art.get_gid()
        if gid is None:
            return native(renderer, *args, **kwargs)
        renderer.open_group(type(art).__name__, gid=gid)
        try:
            if not image:
                return native(renderer, *args, **kwargs)
            # 部分 matplotlib 把 artist 的 gid 也写在内层 <image> 上。拖动目标是
            # 外组，把位图自己的 id 与它分开。两张内容相同的贴图也不能共用 id。
            art.set_gid(f"raster-{gid}")
            try:
                return native(renderer, *args, **kwargs)
            finally:
                art.set_gid(gid)
        finally:
            renderer.close_group(type(art).__name__)

    if image_scope is not None:
        # Keep a draggable picture separate from neighboring images. The
        # composite path would bypass its draw and lose the drag group.
        image_scope.enter_context(
            mcbook._setattr_cm(  # noqa: SLF001
                art, draw=draw, can_composite=lambda: False, _mm_svg_group=True
            )
        )
    else:
        art.draw = draw
        art._mm_svg_group = True  # noqa: SLF001


@contextmanager
def output_layers(state: FigState, fmt: str):
    """Apply temporary display methods only after export eligibility is known.

    The PDF/SVG pairing check must see the original draw and can_composite
    on every image (ADR 0150). A permanent override both hid user callbacks
    and made a stock layout image look like a custom artist. Never carry
    these methods into the next native barrier or an interrupted save.
    """
    with ExitStack() as changes:
        if str(fmt).lower() == "svg":
            changes.enter_context(svg_text_metrics(state))
        for el in state.elements:
            if el["role"] == "image" and el["draggable"]:
                _svg_group(el["artist"], image_scope=changes)
        yield


def _register(
    state: FigState, gid: str, artist, role: str, label: str, draggable: bool = False, **flags
) -> None:
    """登记一个可编辑元素。

    `flags` 是挂在元素上的**编辑能力标记**（`position_locked` /
    `limits_slaved`），由 `_fields_for` 与 `build_manifest` 读取。它们必须
    挂在元素上而不是现算：`_fields_for` 只拿得到 el 与 state，而「这个 axes
    是不是子 axes」是遍历时才知道的信息。`sync_tick_elements` 重建刻度伪元素时
    原样保留非 TickLabel 的元素对象，所以标记不会在同步中丢。
    """
    artist.set_gid(gid)
    state.index[gid] = artist
    # 目标身份（ADR 0083）：登记就是 baseline 那一刻（`instrument` 在任何 apply 之前跑，
    # native 屏障 rebase 前先 `apply([])` 退回脚本原样再重登记）。setdefault：万一将来
    # 有别的路在编辑之后补登记，也不许拿用户改过的 label 覆盖脚本里的那一个。
    ident = artist_identity(artist)
    if ident is not None:
        state.identity.setdefault(gid, ident)
    state.elements.append(
        {
            "gid": gid,
            "artist": artist,
            "role": role,
            "label": label,
            "draggable": draggable,
            **flags,
        }
    )


def _is_secondary_axis(ax) -> bool:
    """是不是 `secondary_[xy]axis()` 建出来的轴。

    **这一条只能按类判**，与 position 那条不同：position 的理由（落位由
    locator 每帧重算）对插图与次坐标轴是同一个，而「数据范围由父轴经换算
    函数每帧重算」只对次坐标轴成立。行为上没有公开的判据可用。

    `matplotlib.axes.SecondaryAxis` **不是公开名字**（3.8 上 import 得到、
    3.11 上 import 不到），所以走私有模块路径，再退回类名字符串。两条都
    失效时返回 False——那时最坏的后果是次坐标轴上多出一组会被顶回去的
    数据范围字段，不会崩。`test_secondary_axis_detection_still_works`
    看护这条依赖，matplotlib 升版把它弄坏时会当场红。
    """
    try:
        from matplotlib.axes._secondary_axes import SecondaryAxis
    except ImportError:  # pragma: no cover - 版本相关
        return type(ax).__name__ == "SecondaryAxis"
    return isinstance(ax, SecondaryAxis)


#: 双生轴的轴侧 → 中文标签片段。twinx 的 twin 挂在左右（几乎总是右），
#: twiny 的挂在上下。这里的中文是**引擎协议字面量**（与「子图 N」同一性质），
#: 前端 `roles/registry.ts` 按 pattern 翻成当前语言。
_TWIN_SIDE_NAMES = {"left": "左轴", "right": "右轴", "top": "上轴", "bottom": "下轴"}


def _twin_axes_labels(
    all_axes: list, child_ids: set, cbar_of_ax: dict, subplot_numbers: dict[int, int]
) -> dict[int, str]:
    """id(twin Axes) → 可区分标签（「子图 N（右轴）」）。

    twinx/twiny 的 twin 是 `fig.axes` 里一个**独立的** Axes，与宿主逐像素
    重叠，默认按遍历序拿到「子图 7」这类与宿主毫不相干的名字——六宫格图上
    第 2 格的右轴叫「子图 7」，元素树里根本猜不到它是谁，这正是「双纵轴
    无法分侧调整」的第一半根因（另一半是画布命中：两个同尺寸 bbox 评分
    打平，先登记的恒胜——issue #216 已修，画布上 ⌥ 点击在重叠候选之间轮换，
    这里发的标签正是那条 toast 说出「换到了谁」用的措辞）。gid 一个字节不动
    （存量文档的 axes_i 是数据），只改显示名。

    亲缘判据**只有 `overrides.coincident_shared_axes_pairs` 一份**（共享
    x/y + position 基本重合，公开 API）——`follow_map` 的「拖动时一起走」
    吃的是同一份，所以「标着（右轴）的」与「跟着宿主走的」永远是同一批。
    **轴侧按实况读**（`get_label_position()`），不按「twinx 必在右」的直觉
    ——脚本随后 `yaxis.set_label_position("left")` 的话，标出「右轴」就是
    说谎。宿主取簇内 `fig.axes` 序最小的**非子 axes**（insets 上开 twin 的
    极端形态挑不出宿主序号，放弃改名退回原标签，不猜）。同侧第二条带序号
    （「右轴 2」）。
    """
    pairs = coincident_shared_axes_pairs(all_axes, cbar_of_ax)
    if not pairs:
        return {}
    pos = {id(a): i for i, a in enumerate(all_axes)}
    adj: dict[int, set[int]] = {}
    by_id: dict[int, object] = {}
    for a, b in pairs:
        adj.setdefault(id(a), set()).add(id(b))
        adj.setdefault(id(b), set()).add(id(a))
        by_id[id(a)] = a
        by_id[id(b)] = b
    out: dict[int, str] = {}
    seen: set[int] = set()
    for ax in all_axes:  # 按遍历序起簇，结果确定
        if id(ax) not in adj or id(ax) in seen:
            continue
        # 连通分量 = 一簇孪生（base + twinx + twiny 经 base 连成一片）
        comp: list[int] = []
        stack = [id(ax)]
        while stack:
            i = stack.pop()
            if i in seen:
                continue
            seen.add(i)
            comp.append(i)
            stack.extend(adj[i] - seen)
        members = sorted((by_id[i] for i in comp), key=lambda s: pos[id(s)])
        base = next((s for s in members if id(s) not in child_ids), None)
        if base is None:
            continue
        side_count: dict[str, int] = {}
        for twin in members:
            if twin is base:
                continue
            try:
                # twinx 共 x 轴、各自的 y 在左右；twiny 反之。判「共了哪根轴」
                # 走公开的 shared grouper，轴侧读 twin 自己的实况。
                if twin.get_shared_x_axes().joined(twin, base):
                    side = str(twin.yaxis.get_label_position())
                elif twin.get_shared_y_axes().joined(twin, base):
                    side = str(twin.xaxis.get_label_position())
                else:
                    continue
            except Exception:  # noqa: BLE001 — 读不出轴侧就保持原标签
                continue
            name = _TWIN_SIDE_NAMES.get(side)
            if name is None:
                continue
            n = side_count.get(side, 0) + 1
            side_count[side] = n
            suffix = name if n == 1 else f"{name} {n}"
            out[id(twin)] = f"子图 {subplot_numbers[id(base)]}（{suffix}）"
    return out


#: Collection 的显示名。`isinstance` 链**只影响这行中文**，不影响能力——
#: 能改什么由 `collection_caps()` 按真实 getter 实况说了算。认不出来的类回落到
#: 类名本身：显示 "QuadMesh 3" 比显示「集合 3」有用得多，也不会假装认识它。
_COLL_NAMES = [
    ("QuadMesh", "彩色网格"),
    ("PolyQuadMesh", "彩色网格"),
    ("ContourSet", "等值线"),
    ("QuadContourSet", "等值线"),
    ("EventCollection", "事件标记"),
    ("LineCollection", "线集合"),
    ("Quiver", "矢量场"),
    ("Barbs", "风羽"),
    ("FillBetweenPolyCollection", "填充区域"),
    ("PolyCollection", "填充区域"),
]


def _coll_label(coll, j: int) -> str:
    names = {c.__name__ for c in type(coll).__mro__}
    for cls_name, nice in _COLL_NAMES:
        if cls_name in names:
            return f"{nice} {j + 1}"
    return f"{type(coll).__name__} {j + 1}"


def _is_seq(obj) -> bool:
    """是不是「一串 artist」。`StemContainer.stemlines` 在不同 matplotlib 版本
    上可能是一个 LineCollection，也可能是一串 Line2D（`use_line_collection=False`
    的旧写法），两种都要认。"""
    return isinstance(obj, (list, tuple))


def _container_member_ids(ax) -> set[int]:
    """容器（柱 / 误差棒 / 茎）的成员 id。**只给 3D 轴用**：3D 里容器暂不做语义系列
    （ADR 0135），它们的成员不当独立曲线 / 集合登记，留在 census 里如实报出来。
    2D 轴上成员由 `SeriesGroup` 代表，走的是 `instrument` 里自己那一支。"""
    ids: set[int] = set()
    for cont in getattr(ax, "containers", []) or []:
        members: list = []
        if isinstance(cont, BarContainer):
            members = list(cont.patches)
        elif isinstance(cont, ErrorbarContainer):
            line, caps, bars = cont.lines
            members = [line, *caps, *bars]
        elif isinstance(cont, StemContainer):
            stems = cont.stemlines
            # baseline（零线）也是这个容器的成员：2D 里它继续作为普通曲线单独可编辑（`instrument`
            # 那一支），3D 里容器整体不做语义系列，成员**全部**留在 unsupported，边界才一致
            members = [
                cont.markerline,
                *(stems if _is_seq(stems) else [stems]),
                getattr(cont, "baseline", None),
            ]
        ids.update(id(m) for m in members if m is not None)
    return ids


def _collection_gid_prefix(coll) -> str:
    """`ax.collections` 里的这一条对外用哪个 gid 前缀。**唯一出处**。

    三条兼容前缀（`scatter` / `fill` / `linecoll`）加一条通用的
    （`collections`）。登记循环按它编 gid，`_alias_consumed_member` 也按它
    还原「这个成员从前叫什么」——分开写的话，容器化一个成员时算出来的旧
    gid 会与当初真正发出去的那个不一样，而症状是历史 override 静默变成孤儿。
    """
    if isinstance(coll, PathCollection):
        return "scatter"
    if isinstance(coll, PolyCollection):
        return "fill"
    if is_linecoll_family(coll):
        return "linecoll"
    return "collections"


def _alias_consumed_member(state: FigState, ax, ax_gid: str, artist) -> None:
    """给被容器消费掉的成员登记它**从前**的 gid 别名（只进 index，不进 elements）。

    容器化是把「三个 artist」收成「一条系列」，代价是那几个成员从前各自的
    gid 不再出现在元素表里。历史文档里可能有针对它们的 override——别名让那些
    override 继续落在同一个 artist 上，而不是变成孤儿。

    **两条列表都要认**。`ax.stem()` 的成员横跨两处：markerline 在 `ax.lines`
    里（旧名 `axes_i.lines_k`），而 stemlines 是一条 **LineCollection**、在
    `ax.collections` 里（旧名 `axes_i.linecoll_j`）。只补前者的话，把茎的
    颜色/线宽/线型改过的历史文档一打开，那几条 override 指着一个再也解析不
    出来的 gid——worker 报「元素不存在」，而按写回事务的规矩**一条 warning
    就阻断写回**：用户的图从此写不回原件，提示还与真实原因毫不相干。

    别名只进 `state.index`：界面上不会多出条目，`_reverse_index()` 却认得出
    它与系列指着同一个 artist，于是撤掉任一侧都会让另一侧重放
    （见 `overrides.ALIAS_GROUPS` 与 `apply` 的 dirty_groups）。
    """
    if artist is None:
        return
    if isinstance(artist, Collection):
        try:
            j = list(ax.collections).index(artist)
        except ValueError:
            return
        state.index.setdefault(f"{ax_gid}.{_collection_gid_prefix(artist)}_{j}", artist)
        return
    try:
        k = list(ax.lines).index(artist)
    except ValueError:
        return
    state.index.setdefault(f"{ax_gid}.lines_{k}", artist)


def _tick_label_entries(ax, which: str, ax_gid: str) -> list[tuple]:
    """该轴上每个**画着字**的主刻度 → (gid, TickLabel 伪元素, 显示名)。

    序号 j 是 `get_[xyz]ticklabels()` 里的下标——`TickLabel.live()` 也按它取，
    两边必须是同一个口径，否则「第 j 个刻度」在登记与应用时指的不是同一条。
    只登记真的画出来的那些（判据唯一出处 `drawn_tick_label_entries`）：
    对数轴的 locator 会给出视区外的整套十年刻度，不过滤的话那些幽灵条目
    可点、可编辑，改完却在图上找不到自己——而它们的 bbox 落在子图外，
    正是「刻度点不中 / 对不齐」的来源。下标 j 保持原口径，过滤不挪身份。
    """
    return [
        (
            f"{ax_gid}.{which}ticklabels_{j}",
            TickLabel(ax, which, j),
            f"刻度 “{_snippet(t.get_text())}”",
        )
        for j, t in drawn_tick_label_entries(ax, which)
        if t.get_text()
    ]


def _sync_tick_labels(state: FigState, ax, which: str, ax_gid: str) -> None:
    for gid, tl, label in _tick_label_entries(ax, which, ax_gid):
        _register(state, gid, tl, "ticklabel", label)


def sync_tick_elements(state: FigState) -> None:
    """把 ticklabel 伪元素与**当前**刻度状态对齐（每次 build_manifest 里跑一次）。

    刻度不是常驻 artist：改 xlim、换 locator、翻转色条方向，都会让 matplotlib
    把整组刻度重来。`instrument` 只在 build 那一刻登记过一次，之后**新出现**
    的刻度既选不中也改不了，**消失**的那些则会把已有 override 静默吞掉。

    这里按当前状态重建每条轴的 ticklabel 块，并且是**就地替换**（插在它原来
    所属的刻度组后面），所以 manifest 的元素顺序不会因为同步而变——热会话与
    全量重放的元素顺序仍然逐位一致。已经不存在的 gid 从 `state.index` 里摘掉，
    它的 override 于是变成界面上可见、可清理的孤儿，而不是一条永远不生效
    却毫无提示的记录。
    """
    out: list[dict] = []
    for el in state.elements:
        if isinstance(el["artist"], TickLabel):
            continue  # 旧的一律丢掉，按当前状态重发
        out.append(el)
        ts = el["artist"]
        if isinstance(ts, TickSet):
            ax_gid = el["gid"].rsplit(".", 1)[0]
            for gid, tl, label in _tick_label_entries(ts.ax, ts.which, ax_gid):
                state.index[gid] = tl
                out.append(
                    {
                        "gid": gid,
                        "artist": tl,
                        "role": "ticklabel",
                        "label": label,
                        "draggable": False,
                    }
                )
    live = {el["gid"] for el in out}
    for gid in [g for g, a in state.index.items() if isinstance(a, TickLabel)]:
        if gid not in live:
            state.index.pop(gid, None)
    state.elements = out


def instrument(state: FigState) -> None:
    fig = state.fig
    state.elements.clear()
    state.index.clear()
    state.identity.clear()
    state.table_inputs.clear()
    # 重新 instrument = 脚本可能已经改了自己的值（rebase）：旧的「脚本原样」读数作废，
    # 下一次原样的 manifest 再记；记上之前 `overrides.apply` 照旧当场读。
    state.pristine_fields = None

    # figure 本体（点击空白处选中，可改尺寸）——不占用 artist gid
    state.index["figure"] = fig
    state.elements.append(
        {"gid": "figure", "artist": fig, "role": "figure", "label": "整张图", "draggable": False}
    )

    # 整张图 / SubFigure 上直接挂的元素（文字、图例、`fig.add_artist` 的形状 / 线 / 箭头、
    # `figimage` …）：一处登记、递归进 SubFigure，见 `_register_figure_level`
    _register_figure_level(state, fig, "fig", {})

    # 色条反查：mappable.colorbar → 宿主轴（与色条方向事务共用同一份实现）
    # **传 `axestraversal.ordered_axes` 的结果**：插图（`ax.inset_axes()`）只在 `child_axes`
    # 里，`fig.axes` 扫不到它，于是挂在插图上的色条整个不被认出来——连带那条
    # 色条的内部件（`cb.solids` / `cb.dividers`）会被当成用户图元登记，而它们
    # 每次 `_draw_all()` 都被删掉重建。遍历的权威只有 `axestraversal.ordered_axes` 一处。
    _all_axes_for_cbar, _, _ = ordered_axes(fig)
    # 图例代理句柄借来的显示名：按整张图算一次（图例与歧义计数都跨子图，见 legend_proxy_names）
    proxy_names = _legend_proxy_names_safe(fig)
    cbar_of_ax, host_of_cbax = colorbar_maps(fig, _all_axes_for_cbar)
    # 独立 mappable 的色条 ↔ 它画的那张已成色位图（`RasterField`）。绑上之后色条
    # 才有宿主（`cax=` 建的独立色条两条宿主判据都落空），所以绑完重查一遍——
    # `colorbar_maps` 的宿主回退认这份绑定，方向翻转后的重算也就认得出同一个宿主。
    adopt_equal_scales(cbar_of_ax, _all_axes_for_cbar)
    bind_raster_fields(cbar_of_ax, _all_axes_for_cbar)
    cbar_of_ax, host_of_cbax = colorbar_maps(fig, _all_axes_for_cbar)
    state.colorbar_axes = set(cbar_of_ax)
    state.axes_follow = follow_map(fig, cbar_of_ax, host_of_cbax, _all_axes_for_cbar)
    # `fig.axes` 之后再接子 axes（inset / secondary），编号继续往下走——
    # 存量文档里的 axes_i 因此一个字节不变，见 `axestraversal.ordered_axes`。
    all_axes, child_ids, parasite_ids = ordered_axes(fig)
    gid_of_ax = {ax: f"axes_{i}" for i, ax in enumerate(all_axes)}
    cbar_ordinal: dict[int, int] = {}
    # 插图与次坐标轴**各数各的**：共用一个计数器会让「只有一个次坐标轴」的图
    # 上出现「次坐标轴 2」，因为前面那个 1 被插图占掉了。
    child_ordinal: dict[str, int] = {"inset": 0, "secondary": 0}
    # twinx/twiny 的 twin 轴 → 「子图 N（右轴）」这类可区分标签，整轮算一次
    subplot_numbers = {
        id(ax): n for n, ax in enumerate((a for a in all_axes if a not in cbar_of_ax), 1)
    }
    twin_labels = _twin_axes_labels(all_axes, child_ids, cbar_of_ax, subplot_numbers)
    # 插图 → 它的宿主轴：宿主被拖时，**被挪过**的插图要一起走（前端 `axesCompanions`；
    # 没挪过的由定位器带着走，本来就跟着）
    parent_of = {id(c): p for p in all_axes for c in getattr(p, "child_axes", ()) or ()}
    for i, ax in enumerate(all_axes):
        is3d = getattr(ax, "name", "") == "3d"
        is_child = id(ax) in child_ids
        is_parasite = id(ax) in parasite_ids
        secondary = is_child and _is_secondary_axis(ax)
        # **次坐标轴的落位不给编辑**：它的位置由父级的 `_axes_locator` 每帧按
        # `set_location` 重算，那是一条「贴在父轴哪一边」的语义，不是排版位置。
        # 插图（`ax.inset_axes`）从前也锁在这里——`set_position` 一 draw 就被
        # 定位器顶回去；ADR 0100 起 `overrides._set_axes_position` 把定位器摘下来
        # （`_release_axes_locator`，撤销时放回去），插图的落位钉得住，于是放开。
        # 同一个摘法也修好了不是子 axes、却同样靠定位器落位的轴（mpl_toolkits 的
        # `inset_axes`、`make_axes_locatable` / `ImageGrid`）：它们从前宣称可拖、
        # 松手弹回原处。
        #
        # 寄生轴是**同一个形状、另一个机制**：它没有 locator，顶回落位的是宿主
        # 的 `HostAxesBase.draw`——`for ax in self.parasites: ax.apply_aspect(rect)`
        # 里的 rect 就是宿主此刻的 position，aspect='auto' 下 `apply_aspect` 直接
        # `_set_position(rect, which='active')`。实测（matplotlib 3.10.8）：
        # `set_position` 之后 `_originalPosition` 是新值、`_position` 一 draw 就被
        # 改回宿主的框，**画出来的像素一个都不动**。反过来这也意味着寄生轴天然
        # 跟着宿主走，不需要用户自己摆。
        #
        # **持久 tight 布局不再是第三个来源**（issue #162）：落 position 时
        # `overrides._set_axes_position` 把引擎换成 `PinnedTightLayoutEngine`，
        # 子图钉得住。**它与寄生轴这条规则不冲突，因为两者管的是不同的轴、
        # 且顺序天然是对的**：布局引擎在 `Figure.draw` 的最前面跑（钉住宿主），
        # 宿主的 `draw()` 随后把自己的 rect 推给寄生轴（寄生轴跟着宿主走）。
        # 所以「拖 tight 图上的 host_subplot」= 宿主到位、它的右轴跟着，而寄生轴
        # 自己的 position 照旧是死开关。看护见
        # `tests/test_layout_engine_pinning.py` 第 11 节。
        position_locked = secondary or is_parasite
        if is_child:
            kind = "secondary" if secondary else "inset"
            child_ordinal[kind] += 1
            label = (
                f"次坐标轴 {child_ordinal['secondary']}"
                if secondary
                else f"插图 {child_ordinal['inset']}"
            )
        else:
            label = (
                "色条轴"
                if ax in cbar_of_ax
                else twin_labels.get(id(ax)) or f"子图 {subplot_numbers[id(ax)]}"
            )
        # **脚本原样的轴方向要在这一刻采**：`ax.invert_yaxis()` 不关自动缩放，
        # 所以 lim 的 originals 里只会是 `_AUTOSCALE` 哨兵，方向那一半信息
        # 端点序里根本没有。晚一步采到的就是某次 override 之后的方向了。
        remember_axis_directions(ax)
        _register(
            state,
            f"axes_{i}",
            ax,
            "axes3d" if is3d else "axes",
            label,
            position_locked=position_locked,
            limits_slaved=secondary,
            colorbar_owned=ax in cbar_of_ax,
            inset_of=(gid_of_ax.get(parent_of.get(id(ax))) if is_child and not secondary else None),
            # 寄生轴的 `set_visible(False)` 同样是个死开关：宿主的 draw 无条件
            # 把 `ax.get_children()` 接过去画，**从不看寄生轴自己的 visible**
            # （实测像素一个都不变）。宁可不给这个控件，也不给一个按了没反应的。
            visible_locked=is_parasite,
            position_locked_reason=(
                "parasite_host_rect"
                if is_parasite
                else "child_axes_locator"
                if position_locked
                else ""
            ),
        )
        if ax in cbar_of_ax:
            host = host_of_cbax.get(ax)
            n = cbar_ordinal.get(id(host), 0)
            cbar_ordinal[id(host)] = n + 1
            proxy = ColorbarProxy(cbar_of_ax[ax], host, f"axes_{i}", gid_of_ax.get(host, ""), n)
            _register(state, f"axes_{i}.colorbar", proxy, "colorbar", "色条")
            # 语义身份也进 index：`axes_i.colorbar` 是按邻居排序编出来的名字，
            # 语义身份（宿主 + 序号）才是「这是谁的色条」。两个 gid 指同一个
            # 代理对象，旧文档与将来可能的重建都认得出同一条色条。
            state.index[proxy.identity] = proxy
        for suffix, t in (
            ("title", ax.title),
            ("title_left", getattr(ax, "_left_title", None)),
            ("title_right", getattr(ax, "_right_title", None)),
        ):
            if t is not None and t.get_text():
                t._mm_drag = ("title", ax)  # noqa: SLF001 — 拖动需绕过自动定位
                _register(
                    state,
                    f"axes_{i}.{suffix}",
                    t,
                    "title",
                    f"标题 “{_snippet(t.get_text())}”",
                    draggable=True,
                )
        label_axes = [("x", ax.xaxis), ("y", ax.yaxis)]
        if is3d and getattr(ax, "zaxis", None) is not None:
            label_axes.append(("z", ax.zaxis))
        for name, axis in label_axes:
            t = axis.label
            # **无条件登记**（此刻空着的也登记）：色条方向一翻，长轴标签就从
            # ylabel 搬到 xlabel 上，而 xlabel 在 build 那一刻是空的——只登记
            # 「现在有字的」会让翻转之后那行字整个从元素表里消失，选不中也改不了。
            # 当下真的没有文字的，build_manifest 量到零尺寸包围盒会自动丢掉，
            # 界面上不会凭空多出条目。
            if is3d and not t.get_text():
                continue
            if is3d:
                # mplot3d 每次 draw 按投影轴线重算标签位置，set_label_coords
                # 会被覆盖——3D 轴标签不可拖，位置微调走 labelpad（推远/拉近）
                t._mm_axis = axis  # noqa: SLF001 — labelpad 字段/handler 反查轴
                _register(
                    state,
                    f"axes_{i}.{name}label",
                    t,
                    "axis_label",
                    f"{name.upper()} 轴 “{_snippet(t.get_text())}”",
                )
            else:
                t._mm_drag = (f"{name}label", ax)  # noqa: SLF001
                t._mm_pad_axis = axis  # noqa: SLF001 — 等比缩小大图幅时连标题间距一起缩
                _register(
                    state,
                    f"axes_{i}.{name}label",
                    t,
                    "axis_label",
                    f"{name.upper()} 轴 “{_snippet(t.get_text())}”",
                    draggable=True,
                )
        for j, t in enumerate(ax.texts):
            # 图内副本（ADR 0207）：自己的 gid 在 `overrides._ensure_copy` 登记。序号照数（不因跳过而挪位）
            if getattr(t, "_mm_copy", None):
                continue
            if t.get_text():
                _register(
                    state,
                    f"axes_{i}.ring_{t._tavotto_ring_level}_label_{t._tavotto_sector_label_row}"
                    if hasattr(t, "_tavotto_ring_level")
                    else f"axes_{i}.sector_label_{t._tavotto_sector_label_row}"
                    if hasattr(t, "_tavotto_sector_label_row")
                    else f"axes_{i}.texts_{j}",
                    t,
                    "text",
                    f"文字 “{_snippet(t.get_text())}”",
                    # 注释文字按自己的 textcoords 落位：坐标系逆算不回去 / 随 dpi、
                    # 字号漂的不宣称可拖（与 setter 同一份判据，GEO-B1）
                    draggable=annotation_text_draggable(t),
                )
            # annotate(...) 的箭头单独成元素；`annotate("", …)` 纯箭头也要能选中
            ap = getattr(t, "arrow_patch", None)
            if ap is not None:
                # 箭头 patch 每次 draw 都按注释的 xy / xyann 重定位：拖动写的是注释本身
                # （`overrides._set_annotation_arrow`），从 patch 找得回它
                ap._mm_annotation = t  # noqa: SLF001
                _register(state, f"axes_{i}.texts_{j}.arrow", ap, "arrow_patch", "标注箭头")
        if not is3d:
            # 数据系列容器先注册（其成员不再作为独立曲线/集合重复注册）
            skip_ids: set[int] = set()
            for j, cont in enumerate(getattr(ax, "containers", []) or []):
                if isinstance(cont, BarContainer):
                    grp = SeriesGroup("bar_series", list(cont.patches), cont)
                    lab = str(cont.get_label() or "")
                    nice = (
                        f"柱形系列 “{_snippet(lab)}”"
                        if lab and not lab.startswith("_")
                        else f"柱形系列 {j + 1}"
                    )
                    _register(state, f"axes_{i}.barseries_{j}", grp, "bar_series", nice)
                    for k, rect in enumerate(cont.patches):
                        rect._mm_bar = True  # noqa: SLF001 — _cls_key 识别标记
                        skip_ids.add(id(rect))  # 柱也在 ax.patches 里，别再当独立形状登记
                        _register(
                            state, f"axes_{i}.barseries_{j}.bar_{k}", rect, "bar", f"柱 {k + 1}"
                        )
                elif isinstance(cont, ErrorbarContainer):
                    line, caps, bars = cont.lines
                    grp = SeriesGroup(
                        "errorbar", {"line": line, "caps": list(caps), "bars": list(bars)}, cont
                    )
                    name = "误差带" if getattr(cont, "_tavotto_error_band", False) else "误差棒"
                    _register(state, f"axes_{i}.errorbar_{j}", grp, "errorbar", f"{name} {j + 1}")
                    for m in grp.members():
                        skip_ids.add(id(m))
                elif isinstance(cont, StemContainer):
                    # 一次 `ax.stem()` 在用户眼里是**一条**系列，在 artist 树上
                    # 却是三样东西：markerline / stemlines / baseline。前两样
                    # 归这个容器，baseline（零线）继续以普通曲线的身份单独可编辑
                    grp = SeriesGroup(
                        "stem_series",
                        {
                            "marker": cont.markerline,
                            "stems": list(cont.stemlines)
                            if _is_seq(cont.stemlines)
                            else [cont.stemlines],
                        },
                        cont,
                    )
                    lab = str(cont.get_label() or "")
                    nice = (
                        f"茎叶系列 “{_snippet(lab)}”"
                        if lab and not lab.startswith("_")
                        else f"茎叶系列 {j + 1}"
                    )
                    _register(state, f"axes_{i}.stemseries_{j}", grp, "stem_series", nice)
                    for m in grp.members():
                        skip_ids.add(id(m))
                    # **旧 gid 别名**：容器化之前 markerline 是一条普通曲线
                    # （`axes_i.lines_k`）、stemlines 是一条线组
                    # （`axes_i.linecoll_j`），历史文档里可能有针对它们的
                    # override。**两个都要留**——只留 markerline 那条的话，
                    # 改过茎的颜色/线宽/线型的文档一打开就报「元素不存在」，
                    # 而那条 warning 会直接把写回整个阻断掉。
                    # 别名只进 index、不进 elements（ColorbarProxy 同样思路）。
                    for _m in grp.members():
                        _alias_consumed_member(state, ax, f"axes_{i}", _m)
        else:
            # 3D 轴：容器（误差棒 / 茎 / 柱）在 3D 里暂不做语义系列。它们的成员
            # （Line3D / Line3DCollection）既不当独立曲线登记，也不假装被代表了——
            # 留在 census 的 `unsupported` 里，如实说出来（ADR 0135）
            skip_ids = _container_member_ids(ax)
        # 曲线与 Collection 家族 **2D / 3D 共用同一段登记**：gid 前缀只有
        # `_collection_gid_prefix` 一处出处，3D 轴上的 `Poly3DCollection` /
        # `Path3DCollection` / `Line3DCollection` / `QuadContourSet3D` / `Line3D`
        # 与 2D 同族同前缀（它们是同一族的子类），能改什么由 `collection_caps()` 与
        # `_line_fields` 的 3D 实况说了算（ADR 0135）。2D 的 gid 一个都没动。
        for j, ln in enumerate(ax.lines):
            if id(ln) in skip_ids:
                continue
            lab = str(ln.get_label())
            if not lab or lab.startswith("_"):
                lab = proxy_names.get(id(ln), "")  # 图例代理句柄借来的显示名
            nice = f"曲线 “{_snippet(lab)}”" if lab and not lab.startswith("_") else f"曲线 {j + 1}"
            # 位置不是数据的线（`transform=ax.transAxes` 画的引线 / 标注线）是排版，与图级的线
            # 同一套 `("line", "pos_frac")` 可拖；数据坐标的曲线（含 axhline / 数据 + 平移）照旧不拖
            _register(
                state,
                f"axes_{i}.lines_{j}",
                ln,
                "line",
                nice,
                draggable=not is3d and ax not in cbar_of_ax and _layout_anchored_line(ln, ax),
            )
        if not is3d:
            for j, im in enumerate(ax.images):
                im_drag = ax not in cbar_of_ax and _layout_anchored_artist(im, ax)
                _register(
                    state, f"axes_{i}.images_{j}", im, "image", f"图像 {j + 1}", draggable=im_drag
                )
        # Collection family：三条 gid 分支的**唯一理由是向后兼容**——
        # `axes_i.scatter_j` 与 `axes_i.fill_j` 是已经发出去的名字，历史
        # 文档里有针对它们的 override，不能换。序号 j 是 `ax.collections`
        # 里的下标（不是每种角色各自计数），所以把从前没登记的那些补登记
        # 进来**不会挪动**已有 gid。能改什么全部由 `collection_caps()` 按
        # 真实 getter 实况决定，与这里挑哪个前缀无关。
        for j, coll in enumerate(ax.collections):
            # 色条轴上的 collection 不是用户的图元：`cb.solids` 是那条色带
            # 本身、`cb.dividers` 是分隔线，两者每次 `_draw_all()` 都被删掉
            # 重建（与 extend 的延伸三角同一类）。登记它们等于在元素表里放
            # 两个随时换身份的幽灵条目，而且与色条代理重复——色条轴对外
            # 只有一个元素，就是 `axes_i.colorbar`
            if id(coll) in skip_ids or ax in cbar_of_ax:
                continue
            # gid 前缀只有 `_collection_gid_prefix` 一处出处——
            # `_alias_consumed_member` 要按同一条规则还原「这个成员从前
            # 叫什么」，两边分开写会让历史 override 悄悄变成孤儿。
            prefix = _collection_gid_prefix(coll)
            gid = f"axes_{i}.{prefix}_{j}"
            # 位置不是数据的集合（`transform=ax.transAxes` 手画的图例点、线组）是排版，可拖
            coll_drag = not is3d and _layout_anchored_artist(coll, ax)
            if prefix == "scatter":
                lab = str(coll.get_label())
                if not lab or lab.startswith("_"):
                    lab = proxy_names.get(id(coll), "")
                nice = (
                    f"散点 “{_snippet(lab)}”"
                    if lab and not lab.startswith("_")
                    else f"散点系列 {j + 1}"
                )
                _register(state, gid, coll, "scatter", nice, draggable=coll_drag)
            elif prefix == "fill":
                _register(state, gid, coll, "fill", _coll_label(coll, j), draggable=coll_drag)
            elif prefix == "linecoll":
                # 线组：`hlines`/`vlines` 的参考线、`stem` 的竖线、
                # `eventplot` 的事件线（EventCollection 是它的子类）、
                # `streamplot` 的流线、`violinplot` 的极值线。这是 artist
                # 普查里权重最高的缺口（8 处 / 5 个 case），2026-08-21 之前
                # 它们在界面上根本不存在。
                #
                # **`linecoll` 是自己一族、不并进下面的通用 collection**：
                # 它对外的 prop 是 `color`（Line2D 那套口径），而
                # Collection 族给的是 facecolor/edgecolor——两套命名已经
                # 发出去了，合并等于换掉存量文档里的 prop 名。
                #
                # **标量映射的一律走下面那支通用分支**：那时颜色由
                # colormap 每次 draw 重算，`color` 这个单值口径表达不了
                # 逐条颜色；通用分支按 `collection_caps()` 的实况说话，
                # 反而不会假装认识它。判据是 `overrides.is_linecoll_family`
                # ——**登记与 dispatch 共用同一个函数**，`_cls_key` 问的也
                # 是它。分开写必然漂开，而漂开的表现是元素表说通用、
                # 检查器却按线组给字段，那个控件一个像素都改不动。
                lab = str(coll.get_label())
                nice = (
                    f"线组 “{_snippet(lab)}”"
                    if lab and not lab.startswith("_")
                    else f"线组 {j + 1}"
                )
                _register(state, gid, coll, "linecoll", nice, draggable=coll_drag)
            else:
                _register(state, gid, coll, "collection", _coll_label(coll, j), draggable=coll_drag)
        if not is3d:
            # 脚本直接 add_patch 的独立箭头（XPS 峰位标注这类画法）与独立形状。
            # 形状按 **Patch family** 认，不逐个列类名：`ax.fill()` 的 Polygon、
            # 手搓的 PathPatch 之外还有 pie 的 Wedge、axhspan/axvspan 的
            # Rectangle、Circle / Ellipse / Arc / FancyBboxPatch / stairs 的
            # StepPatch，以及用户自己继承的子类——它们的样式契约完全相同
            # （CompatBench 的 art_shapes / art_axhspan_axvspan / art_pie 就是
            # 这么现形的）。`patch` 那组能力建在 Patch 的通用 API 上，泛化不
            # 需要新写 handler。
            # gid 用 patches 里的树序 j 保证重建稳定，label 各自计数。柱形系列的
            # Rectangle 也在 ax.patches 里，已经登记过，这里必须跳过（skip_ids 收了它们）；
            # FancyArrowPatch 在上一支被拦掉，它有自己的端点契约；色条轴上的
            # patch 由 is_cbax 挡住。
            arrow_n = 0
            shape_n = 0
            # 色条轴上的 patch 不是用户的形状：`extend` 的两个延伸三角就是
            # PathPatch，而且每次 `_draw_all()` 都会被删掉重建——登记它们等于
            # 在元素表里放两个随时换身份的幽灵条目
            is_cbax = ax in cbar_of_ax
            for j, pt in enumerate(ax.patches):
                if isinstance(pt, FancyArrowPatch):
                    arrow_n += 1
                    # 独立箭头的端点归自己管（set_positions 持久生效），可拖；
                    # annotate 的 arrow_patch 不在 ax.patches 里（登记在注释那一支）
                    pt._mm_arrow_standalone = True  # noqa: SLF001
                    _register(state, f"axes_{i}.arrows_{j}", pt, "arrow_patch", f"箭头 {arrow_n}")
                elif isinstance(pt, Patch) and id(pt) not in skip_ids and not is_cbax:
                    shape_n += 1
                    # 可拖：流程图的框、示意图的圆与多边形都是「摆在图上的形状」，
                    # 位置是排版而不是数据（override `pos_frac`，见
                    # `overrides._set_patch_pos_frac`）。柱不在这里：它们被
                    # skip_ids 收进了柱形系列，挪一根柱等于改数据
                    _register(
                        state,
                        f"axes_{i}.patches_{j}",
                        pt,
                        "patch",
                        f"形状 {shape_n}",
                        draggable=True,
                    )
        # `ax.add_artist(...)` 放进来的东西（AnchoredText、自定义 Artist…）。
        # matplotlib 会把认得的类型改道进 lines/patches/collections，所以这里
        # 剩下的基本都是「我们不认识的」——**登记但只开 visible/zorder**
        # （见 overrides._GENERIC_CAPS）。不登记的话它们在元素树里根本不存在，
        # 用户看得见画面上有东西却点不中，还不知道为什么。
        for j, art in enumerate(getattr(ax, "artists", []) or []):
            if id(art) in state.index_ids():
                continue
            if isinstance(art, AnchoredOffsetbox):
                _svg_group(art)
            _register(
                state,
                f"axes_{i}.artists_{j}",
                art,
                "artist",
                f"{type(art).__name__} {j + 1}",
                # 锚定框（AnchoredText / 比例尺 …）与 AnnotationBbox 的位置是排版，可拖
                # （ADR 0100，`overrides._set_offsetbox_pos_frac`）；其余仍只开 visible / zorder
                draggable=offsetbox_draggable(art),
            )
            _register_offsetbox_texts(state, f"axes_{i}.artists_{j}", art)
        for j, tbl in enumerate(getattr(ax, "tables", []) or []):
            # Measuring drag bounds calls get_window_extent(), which already
            # fits the cells. Snapshot the script inputs before that first fit.
            state.remember_table(tbl)
            # 表格画在子图框坐标里（`loc` / `bbox`），位置是排版：与位图同一条判据，可拖
            _register(
                state,
                f"axes_{i}.tables_{j}",
                tbl,
                "artist",
                f"表格 {j + 1}",
                draggable=not is3d and _layout_anchored_artist(tbl, ax),
            )
        leg = ax.get_legend()
        if leg is not None:
            _register_legend(state, f"axes_{i}.legend", leg)
        if not is3d:
            # 边框模型的「脚本原样」也在这里采（与刻度模型同一时机：build 之后、
            # 任何 override 之前）
            spine_cfg(ax)
        for which, cn in (
            ("x", "X"),
            ("y", "Y"),
            ("z", "Z"),
            *getattr(ax, "_tavotto_extra_tick_axes", ()),
        ):
            if getattr(ax, f"{which}axis", None) is None:
                continue
            # 刻度模型的「脚本原样」在这里采：build 之后、任何 override 之前，
            # 采到的才是脚本自己那套尺度和 locator/formatter
            capture_axis_scale(ax, which)
            # **无条件登记**刻度组：此刻没有刻度不代表以后没有——色条方向一翻，
            # 长短轴互换，原来空着的那条轴就成了带刻度的那条。build_manifest 会
            # 把当下真的没有刻度的组丢掉，所以多登记一个不会在界面上多出东西
            _register(
                state, f"axes_{i}.{which}ticks", TickSet(ax, which), "ticks", f"{cn} 刻度文字"
            )
            _sync_tick_labels(state, ax, which, f"axes_{i}")

    # 图例项 → 图中源对象（要等全部元素登记完才有反查表）
    _bind_legends(state)

    state.unregistered = census(fig, state)
    # The first preview and all later replays must start from the same
    # dimensions, independent of the registration-time bounds measurement.
    if state.table_inputs:
        state.restore_table_inputs()


def _register_legend(state: FigState, gid: str, leg) -> None:
    """登记一个图例：图例本体 + 标题 + 每一项（**原始序号**，与条目模型同源）。

    条目模型（`LegendEntries`）在这里建——它记的是**脚本原样**（创建时的
    示意线副本与文字），必须在任何 override 之前采。
    """
    _register(state, gid, leg, "legend", "图例", draggable=True)
    model = LegendEntries(leg, state)
    leg._mm_entries = model  # noqa: SLF001
    # 位置模型（loc / loc_frac / loc_anchor 共用一份 cfg）：`orig` 必须在任何
    # override 之前采，与 `spine_cfg(ax)` 同一个理由
    legend_pos_cfg(leg)
    title = leg.get_title()
    if title is not None and title.get_text():
        _register(
            state, f"{gid}.title", title, "legend_text", f"图例标题 “{_snippet(title.get_text())}”"
        )
    for j, t in enumerate(model.texts):
        # The entry and its handle still exist after clearing its caption.
        _register(state, f"{gid}.texts_{j}", t, "legend_text", f"图例项 “{_snippet(t.get_text())}”")


#: 能当图例源对象的角色：它们各自的 artist / 容器正是 `ax.legend()` 会拿来
#: 派生示意线的东西。单根柱（`bar`）不在内——柱系列的容器才是源。
_LEGEND_SOURCE_ROLES = frozenset(
    {
        "line",
        "scatter",
        "fill",
        "collection",
        "linecoll",
        "patch",
        "bar_series",
        "errorbar",
        "stem_series",
    }
)


def _within(ax, fig) -> bool:
    """`ax` 是否画在 `fig`（Figure 或 SubFigure）里——沿**直接父容器**往上找。

    `SubFigure.figure` 在 3.10+ 指向根 Figure、3.8 指向父级，不能拿它走链：嵌套时会从内层
    直接跳到根、跳过外层（#1887 评审）。直接父容器是 `_parent`（3.4 起就有）。"""
    owner = ax.get_figure()
    for _ in range(64):  # 嵌套深度的保险丝，防循环引用
        if owner is fig:
            return True
        if not isinstance(owner, SubFigure):
            return False
        owner = getattr(owner, "_parent", None) or owner.figure
    return False


def _legend_bar_candidates(state: FigState) -> list[tuple[str, str, object]]:
    """逐柱分了颜色的柱组里，能当图例项来源的单根柱：自己带 label 的每一根，加上每种颜色的第一根（首种颜色除外——
    它的示意与整条系列相同，归系列）。`(所属 axes gid, 柱 gid, Rectangle)`，次序与登记一致。"""
    out: list[tuple[str, str, object]] = []
    for el in state.elements:
        if el["role"] != "bar_series":
            continue
        rects = el["artist"].artists
        groups = seriesrole.bar_color_groups(_script_bar_colors(el["artist"], el["gid"], state))
        if groups is None or max(groups) + 1 > seriesrole.MAX_BAR_COLOR_GROUPS:
            continue
        seen = {-1, groups[0]}
        for k, (rect, g) in enumerate(zip(rects, groups, strict=True)):
            label = str(rect.get_label() or "")
            named = bool(label) and not label.startswith("_")
            if named or g not in seen:
                out.append((el["gid"].split(".", 1)[0], f"{el['gid']}.bar_{k}", rect))
            seen.add(g)
    return out


def _bind_legends(state: FigState) -> None:
    """给每个图例的每一项找源对象（判据在 `overrides.bind_legend_entries`）。"""
    axes_gid_of = {
        id(el["artist"]): el["gid"] for el in state.elements if el["role"] in ("axes", "axes3d")
    }
    sources: list[tuple[str, str, object]] = []  # (所属 axes gid, 元素 gid, 源对象)
    for el in state.elements:
        if el["role"] not in _LEGEND_SOURCE_ROLES:
            continue
        art = el["artist"]
        if isinstance(art, SeriesGroup):
            art = art.container
            if art is None:
                continue
        owner = el["gid"].split(".", 1)[0]
        sources.append((owner, el["gid"], art))
    bars = _legend_bar_candidates(state)
    # 色带的候选：此刻真在按数组上色、色图改得动的图元（`legendmodel.bind_colormap_swatches`）
    maps: list[tuple[str, str, object]] = []
    for el in state.elements:
        art = el["artist"]
        if el["role"] == "colorbar" or not state.has_handler(art, "cmap"):
            continue
        if color_mapping_is_live(art):
            maps.append((el["gid"].split(".", 1)[0], el["gid"], art))
    for el in state.elements:
        if el["role"] != "legend":
            continue
        leg = el["artist"]
        parent = leg.parent
        if isinstance(parent, Axes):
            owner = axes_gid_of.get(id(parent))
            cands = [(g, a) for o, g, a in sources if o == owner]
            bar_cands = [(g, a) for o, g, a in bars if o == owner]
            map_cands = [(g, a) for o, g, a in maps if o == owner]
            try:
                auto = list(parent.get_legend_handles_labels()[0])
            except Exception:  # noqa: BLE001 — 拿不到就没有位置线索
                auto = []
        else:
            # `sf.legend()` 只收它自己（含嵌套）SubFigure 里的子图；候选按整张图找的话，
            # 并排的 SubFigure 各画一条同样长相的线（各自的色环都从 C0 起）就并列、一条都绑不上
            owned = [ax for ax in ordered_axes(state.fig)[0] if _within(ax, parent)]
            owners = {axes_gid_of.get(id(ax)) for ax in owned}
            scoped = parent is not state.fig
            cands = [(g, a) for o, g, a in sources if not scoped or o in owners]
            bar_cands = [(g, a) for o, g, a in bars if not scoped or o in owners]
            map_cands = [(g, a) for o, g, a in maps if not scoped or o in owners]
            auto = []
            for ax in owned:
                try:
                    auto.extend(ax.get_legend_handles_labels()[0])
                except Exception:  # noqa: BLE001
                    pass
        try:
            bind_legend_entries(leg, cands, auto, bar_cands)
        except Exception as exc:  # noqa: BLE001 — 绑定失败只是没有绑定，不拦渲染
            print(f"[legend] {el['gid']} 的源对象绑定失败: {exc}", file=sys.stderr)
        try:
            # 确证来源（ADR 0219）：只认创建时实际传入的 handle 对象，同一份同面板候选；与上面的编辑绑定互不影响
            bind_verified_sources(leg, cands)
        except Exception as exc:  # noqa: BLE001 — 确证不了就是没有确证，不拦渲染
            print(f"[legend] {el['gid']} 的来源确证失败: {exc}", file=sys.stderr)
        try:
            bind_colormap_swatches(leg, map_cands)
        except Exception as exc:  # noqa: BLE001 — 同上
            print(f"[legend] {el['gid']} 的色带关联失败: {exc}", file=sys.stderr)


#: 每张 Axes 上属于 matplotlib 自己的结构件——它们不是「Tavotto 漏掉的用户
#: 元素」。轴与它的整棵子树（刻度线、刻度标签、offset text）由刻度模型代表，
#: 边框由边框模型代表，背景矩形由 axes 的 facecolor 代表。
def _internal_ids(fig, colorbar_axes=()) -> set[int]:
    """axes 的**结构件**（背景 patch、四条边框、三条轴对象）的 id 集合。

    它们由 `axes_i` 那个元素代表，不该被普查报成「漏掉的 artist」。

    **必须走 `axestraversal.ordered_axes`，不是 `fig.axes`**：`inset_axes` /
    `secondary_[xy]axis` 挂在 `ax.child_axes` 上。少收它们的话，普查会为每个
    插图凭空报出「漏掉了一个 Rectangle 和四条 Spine」——那正是「普查一旦开始
    喊狼来了，真正的缺口就没人看了」。这条与 `census` 的遍历必须同源。
    """
    ids = {id(fig.patch)}
    # SubFigure 的背景 patch 同理：由 SubFigure 自己代表（与根图的 `fig.patch` 一样不登记成形状）
    stack = list(getattr(fig, "subfigs", []) or [])
    while stack:
        sub = stack.pop()
        ids.add(id(sub.patch))
        stack.extend(getattr(sub, "subfigs", []) or [])
    ordered, _child_ids, _parasite_ids = ordered_axes(fig)
    for ax in ordered:
        ids.add(id(ax))
        ids.add(id(ax.patch))
        ids.update(id(sp) for sp in getattr(ax, "spines", {}).values())
        for name in ("xaxis", "yaxis", "zaxis"):
            axis = getattr(ax, name, None)
            if axis is not None:
                ids.add(id(axis))
        if ax in colorbar_axes:
            # 色条轴的内部件（色带 solids、分隔线 dividers、extend 的延伸三角）
            # **有意**不登记：全是 `_draw_all()` 每次删掉重建的幽灵，而且色条
            # 对外只有 `axes_i.colorbar` 一个元素。不把它们归成结构件的话，
            # 每张带 extend 的图都会凭空多出一条「漏掉了 PathPatch」——
            # 普查一旦开始喊狼来了，真正的缺口就没人看了
            ids.update(id(a) for a in getattr(ax, "patches", []))
            ids.update(id(a) for a in getattr(ax, "collections", []))
    return ids


def census(fig, state: FigState) -> list[dict]:
    """诊断用的 artist 普查：**画在图上、却没有进元素表**的那些。

    产品路径不依赖它——`instrument` 的语义化遍历才是权威，这里只回答一个
    问题：「有没有东西被我们悄悄漏掉了」。§35 的底线是**不许静默消失**：
    漏掉的类名要说得出来，才有可能被修；说不出来就只剩用户一句「我的图里
    那块东西点不中」。

    只走一层 `get_children()`，不递归——图例、注释、色条内部件各有自己的
    代表元素，递归进去只会把结构件重新数一遍。空文字（还没写字的标题、
    轴标签）不算漏：它们本来就不该出现在元素树里。

    每次 build 跑一次（不是每帧），代价是每张 Axes 一次列表拼接。
    """
    known = state.index_ids() | _internal_ids(fig, state.colorbar_axes)
    # 被语义容器消费掉的成员（柱形系列的柱、误差棒的横杠、茎叶的茎）已经由
    # 容器代表了，不是「漏掉的」——`skip_ids` 那条纪律在普查这一侧的对应物
    for el in state.elements:
        art = el["artist"]
        if isinstance(art, SeriesGroup):
            known.update(id(m) for m in art.members())
            known.update(id(m) for m in (art.artists if isinstance(art.artists, list) else []))
    seen: dict[tuple, int] = {}
    # **必须走 `axestraversal.ordered_axes`，不是 `fig.axes`**：`ax.inset_axes()` 与
    # `ax.secondary_[xy]axis()` 建出来的挂在 `ax.child_axes` 上，`in fig.axes`
    # 为 False。`instrument` 早就按 `ordered_axes` 遍历了，普查却只走
    # `fig.axes`——于是插图里漏掉的 artist **在普查里也不出现**，报告照样说
    # 「没漏」。一个报平安的普查比没有普查更坏，而它正是「不许静默消失」
    # 那条不变式的诊断面。编号也必须同源，否则 `where` 指向另一个 axes。
    ordered, _child_ids, _parasite_ids = ordered_axes(fig)
    # SubFigure 是结构件不是漏网之鱼：走进去数它自己的孩子（`where` 与登记同一个前缀），
    # 否则 SubFigure 里漏掉的东西在普查里只剩一行「SubFigure × N」
    owners: list[tuple[str, object]] = []

    def walk(prefix: str, where: str, owner) -> None:
        owners.append((where, owner))
        for k, sub in enumerate(getattr(owner, "subfigs", []) or []):
            walk(f"{prefix}.subfigs_{k}", f"{prefix}.subfigs_{k}", sub)

    walk("fig", "figure", fig)
    for gid, owner in owners + [(f"axes_{i}", ax) for i, ax in enumerate(ordered)]:
        try:
            children = list(owner.get_children())
        except Exception:  # noqa: BLE001 — 普查失败绝不能拖垮渲染
            continue
        for child in children:
            if id(child) in known or isinstance(child, (Axes, Axis, SubFigure)):
                continue
            if isinstance(child, Text) and not child.get_text():
                continue
            cls = type(child)
            key = (f"{cls.__module__}.{cls.__qualname__}", gid)
            seen[key] = seen.get(key, 0) + 1
    return [{"cls": cls, "where": where, "count": n} for (cls, where), n in sorted(seen.items())]


# ---------------------------------------------------------------------------
# 每类元素暴露的可编辑字段（读取当前值）
# ---------------------------------------------------------------------------
def _alpha_field(artist) -> list[dict]:
    """透明度那个滑块——**alpha 是逐元素数组时一条都不给**。

    `pcolormesh(..., alpha=<2维数组>)` / `scatter(..., alpha=<1维数组>)` /
    `imshow(..., alpha=<2维数组>)` 的 `get_alpha()` 回 ndarray。两件事同时坏：

      * `float(ndarray)` 抛 TypeError，**整份 manifest 建不出来**——一张完全
        正常的图直接打不开（P1，本轮实测撞到的就是这个）；
      * 就算显示那侧绕过去，这个控件也**根本用不了**：matplotlib 自己的
        `Artist.set_alpha` 里写着 `if alpha != self._alpha`，`_alpha` 是数组时
        那句当场 ValueError。三个版本（3.8.4 / 3.10.8 / 3.11.1）× 三种 artist
        逐格实测一致：`set_alpha(0.3)` 与 `set_alpha(None)` **都**抛
        ValueError。连清空都做不到。

    所以这不是「藏起一个能用的控件」（`Arc` 那次的教训），是**它真的不能用**
    ——上游改不动。等哪天 matplotlib 让数组 alpha 可以被标量覆盖，这里再放开，
    看护会先红。

    做成共享助手而不是在三处各写一遍：这条判断只该有一处出处。
    """
    a = getattr(artist, "get_alpha", lambda: None)()
    if a is not None and hasattr(a, "shape") and getattr(a, "ndim", 0) > 0:
        return []
    return [opacity_field(1.0 if a is None else round(float(a), 2))]


#: 三个通用族。**无条件保留**——它们由 rcParams 的族列表解析，运行时一定有
#: 一个能落地。注意不能拿下面那个探测器判它们：`fallback_to_default=False`
#: 下 `sans-serif` 会抛 ValueError（连字符被 fontconfig 语法当成分隔符解析
#: 失败），尽管它当然可用。macOS / matplotlib 3.10.8 实测。
_GENERIC_FAMILIES = ("serif", "sans-serif", "monospace")
#: 具体字体名：装了才列。桌面上前三个通常都在，浏览器 playground（Pyodide
#: 只带 DejaVu 三件套）与没装 msttcorefonts 的 Linux 上一个都没有。
#:
#: **中日韩那一批是修「中文画成方框」的唯一入口**：三个通用族与拉丁具体字体
#: 一个都画不出汉字，不给用户一个选得中的中文字体，问题面板就成了一盏没有
#: 开关的红灯。名字取自出版规范 `cjk_fallback.accepted`（那份 JSON 是「哪些
#: 中文字体可接受」的唯一权威）——这里是**候选名单**，回答的是另一个问题：
#: 这台机器上哪些画得出来。两个问题不同，所以这不是把规则抄了第二份；真正
#: 决定列不列的仍然是下面那个探测器。
_LATIN_NAMED_FAMILIES = ("Times New Roman", "Arial", "Helvetica")
#: 中日韩具体字体：回退链的候选（`overrides.cjk_fallback_candidates()`，按平台
#: 排序、只有装了的才进链）加上出版规范 `cjk_fallback.accepted` 里另外几个
#: 常见名字。**同一张候选表**既决定自动回退到谁、也决定下拉里能钉住谁——
#: 用户在下拉里选中的，正是自动回退本来会用的那张脸，钉住它只是把「这台
#: 机器碰巧有」变成「写进脚本里」。
_CJK_NAMED_FAMILIES = (
    "方正小标宋简体",
    *cjk_fallback_candidates(),
    "Noto Serif CJK SC",
    "Source Han Serif SC",
    "STSong",
)
_NAMED_FAMILIES = tuple(dict.fromkeys((*_LATIN_NAMED_FAMILIES, *_CJK_NAMED_FAMILIES)))

#: 「这个名字画不画得出」全 worker 只有一个判据（`overrides.font_installed`），
#: 缓存表也是同一张（`_FONT_PRESENT` 从那边 import 进来，测试清的就是它）。
_font_installed = font_installed


#: 一段文字里最多报几个缺字形的字符。问题面板要把它们逐字列出来，一句
#: 「缺 200 个字符」既没法读也没法修；超出的部分由数量说话。
MAX_MISSING_GLYPHS = 12

#: 字体（文件, 面）身份 `overrides.font_file_key` → FT2Font 的进程内缓存。一次
#: manifest 要过很多个 Text，而打开字体文件是几毫秒级的。
#:
#: **键必须带面索引**：字体集（`.ttc` / `.otc`）一个文件里装着好几张脸，
#: 只按路径缓存会让先问到的那张脸顶掉后面全部——Noto CJK 的七张脸共用一个
#: `NotoSansCJK-Regular.ttc`。
_FT_FONTS: dict[tuple, object] = {}

#: `$…$` 之间的片段。matplotlib 用 **mathtext 字体集**画它们（不是正文那张
#: 脸），拿正文字体去判它们的覆盖会报出一批不存在的缺字。**判不了就不判**，
#: 别用一个量错对象的判据去凑数量。
_MATH_SPAN = re.compile(r"(?<!\\)\$.*?(?<!\\)\$", re.S)


#: 单次 `_measure_manifest()` 期间的字体解析缓存（ContextVar：不跨渲染、不跨线程）。
_MEASURE_FONT_CACHE: ContextVar["_MeasureFontCache | None"] = ContextVar(
    "measure_font_cache", default=None
)


def _font_rc_signature() -> tuple:
    """读取影响字体解析的全部 rcParams 与环境变量快照，用于判断单次测量缓存是否失效。"""
    rc = mpl.rcParams
    if type(rc) is mpl.RcParams:
        g = dict.__getitem__
        return (
            os.environ.get("MPL_IGNORE_SYSTEM_FONTS"),
            tuple(g(rc, "font.family")),
            g(rc, "font.style"),
            g(rc, "font.variant"),
            g(rc, "font.weight"),
            g(rc, "font.stretch"),
            g(rc, "font.size"),
            tuple(g(rc, "font.serif")),
            tuple(g(rc, "font.sans-serif")),
            tuple(g(rc, "font.cursive")),
            tuple(g(rc, "font.fantasy")),
            tuple(g(rc, "font.monospace")),
        )
    return (
        os.environ.get("MPL_IGNORE_SYSTEM_FONTS"),
        *(tuple(v) if isinstance(v, list) else v for v in (rc[k] for k in _FONT_RC_KEYS)),
    )


def _font_resolver_signature() -> tuple:
    """捕捉 fontManager 解析方法是否被替换或覆写（含测试 monkeypatch）。"""
    cls = font_manager.FontManager
    fm = font_manager.fontManager
    fm_vars = vars(fm)
    return (
        cls._find_fonts_by_props,
        cls.findfont,
        fm_vars.get("_find_fonts_by_props"),
        fm_vars.get("findfont"),
        font_manager.findfont,
    )


class _MeasureFontCache:
    """单次 `_measure_manifest()` 期间复用的字体路径、FT2Font 与文件 sha256 缓存。

    一次 manifest 测量会对每个文字元素（含全部刻度标签）连续调用
    `font_faces` / `_glyph_scan` / `face_sources`，无缓存时会重复解析同一条族链并多次
    `os.stat` 同一个字体文件。此缓存仅存活于本次测量上下文内，每次查表都校对字体注册表代次、
    字体相关 rcParams 及解析方法，任一变化即清空，绝不跨渲染残留旧值。
    """

    __slots__ = ("gen", "rc_sig", "resolver_sig", "paths", "ft_fonts", "sha256", "stamps")

    def __init__(self) -> None:
        self.gen = sync_font_caches()
        self.rc_sig = _font_rc_signature()
        self.resolver_sig = _font_resolver_signature()
        self.paths: dict[tuple, tuple[tuple[str, int], ...]] = {}
        self.ft_fonts: dict[tuple[str, int], object] = {}
        self.sha256: dict[tuple[str, int], str | None] = {}
        self.stamps: dict[str, tuple] = {}

    def sync(self) -> None:
        fm = font_manager.fontManager
        gen = (fm, len(fm.ttflist), len(fm.afmlist))
        rc_sig = _font_rc_signature()
        resolver_sig = _font_resolver_signature()
        if gen != self.gen or rc_sig != self.rc_sig or resolver_sig != self.resolver_sig:
            self.gen = sync_font_caches() if gen != self.gen else gen
            self.rc_sig = rc_sig
            self.resolver_sig = resolver_sig
            self.paths.clear()
            self.ft_fonts.clear()
            self.sha256.clear()
            self.stamps.clear()


@contextmanager
def _measure_font_cache():
    """开启单次 manifest 测量内的字体解析缓存；退出即释放，绝不跨渲染保留。"""
    token = _MEASURE_FONT_CACHE.set(_MeasureFontCache())
    try:
        yield
    finally:
        _MEASURE_FONT_CACHE.reset(token)


def _ft_font(path: str, face_index: int = 0):
    """打开**这一张脸**，不是这个文件的第一张脸。

    `face_index` 是字体集里的位置。漏掉它的后果不是打不开，是安静地读错一张
    脸：matplotlib 3.11 起会把 `.ttc` 里的每张脸各注册一个名字，七个
    `Noto Sans CJK {JP,SC,TC,HK,KR}` 全指向同一个 `NotoSansCJK-Regular.ttc`，
    `FT2Font(path)` 一律给第 0 张（JP）。3.10 及以前只认第 0 张，所以那时
    索引恒为 0——这个参数在旧版上不改变任何行为。
    """
    # 键与打开的都是解析后的文件（`overrides.font_file_key`）：脚本的相对 fname 换了
    # cwd 就是另一个文件，按原串缓存会把上一个目录那张脸的字形事实报给这一个
    cache = _MEASURE_FONT_CACHE.get()
    ft_key: tuple[str, int] | None = None
    if cache is not None:
        path_str = os.fspath(path)
        if os.path.isabs(path_str):
            ft_key = (path_str, int(face_index))
            cached = cache.ft_fonts.get(ft_key)
            if cached is not None:
                return cached or None
        key = font_file_key(path, face_index, stamps=cache.stamps)
    else:
        key = font_file_key(path, face_index)
    hit = _FT_FONTS.get(key)
    if hit is None:
        try:
            hit = open_font_face(key[0], face_index)  # 不吞 TypeError，见 `open_font_face`
        except (OSError, RuntimeError):  # 坏字体文件不该带着整次渲染一起死
            hit = False
        _FT_FONTS[key] = hit
    if cache is not None and ft_key is not None:
        cache.ft_fonts[ft_key] = hit
    return hit or None


def _resolved_font_paths(families, file=None, props=None) -> list[tuple[str, int]]:
    """这段文字**真正会用到**的 (字体文件, 面索引)，按 matplotlib 自己的回退顺序。

    走 matplotlib 的解析链（3.6 起 family 是一条回退链，逐字形回退），所以
    「我们说画得出的」== 「渲染时画得出的」。私有接口不在时退回单点解析
    ——那时链只有一环，判据会偏严（多报），不会偏松（漏报）。

    **面索引不能丢**。matplotlib 3.11 起解析结果是 `FontPath`（`str` 的子类，
    带 `.face_index`），字体集里的每张脸各注册一个名字却共用一个路径：
    `Noto Sans CJK SC` 与 `Noto Sans CJK JP` 都是
    `/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc`，只有索引分得开
    （SC 是第 2 张）。`str(f)` 与 `FT2Font(f)` **都**只留路径、都读第 0 张——
    实测（Debian trixie + fonts-noto-cjk + matplotlib 3.11.1）：请求 SC 拿回
    的脸自称 JP。索引丢在这里，`cjk_family` 就会报出一张用户没选、规范也不
    认的脸，`cjk-fallback-missing` 于是对着画得好好的中文亮红灯。
    3.10 及以前返回的是普通 `str`，没有这个属性，索引恒为 0。

    `file` 是文字的 `FontProperties.get_file()`：脚本用 `fname=` 锁了字体文件、
    引擎又没能把它换成族名（`overrides._release_font_file` 找不回同一个文件）时，
    matplotlib 画字**只用那一个文件的那一张脸**（路径带的面索引，`overrides.font_face_index`；
    3.10 及以前恒为第 0 张）、族列表整个不看——这里照实只报它。
    按族列表算的话，中文会被说成「回退链画出来了」，而图上是方框。

    `props` 是文字自己的完整 `FontProperties`（粗细 / 斜体 / 字形变体 / 拉伸 / 字号——findfont 看的全部）。
    给了就按它解析：matplotlib 画 `fontweight='bold'` 的文字用的是 Bold 那个文件，只传族列表会解析到
    Regular（ADR 0164 的文件级身份据此认脸，错一个就是 sha256 与粗斜标志都错）。不给 = 只按族列表（既有行为）。
    """
    if file is not None:
        return [(str(file), font_face_index(file))]
    fam_seq = tuple(families) or ("sans-serif",) if props is None else None
    cache = _MEASURE_FONT_CACHE.get()
    cache_key: tuple | None = None
    if cache is not None:
        cache.sync()
        if props is None:
            candidate: tuple = ("fam", fam_seq)
        elif type(props) is font_manager.FontProperties and props.get_file() is None:
            candidate = (
                "prop",
                tuple(props.get_family()),
                props.get_style(),
                props.get_variant(),
                props.get_weight(),
                props.get_stretch(),
                props.get_size(),
                props.get_math_fontfamily(),
            )
        else:
            candidate = ()
        if candidate:
            try:
                cached = cache.paths.get(candidate)
            except TypeError:
                cached = None
            else:
                if cached is not None:
                    return list(cached)
                cache_key = candidate
    if props is not None:
        prop = props
    else:
        prop = font_manager.FontProperties(family=list(fam_seq or ("sans-serif",)))
    try:
        found = font_manager.fontManager._find_fonts_by_props(prop)
    except (AttributeError, TypeError, ValueError, RuntimeError):
        try:
            found = [font_manager.findfont(prop)]
        except (ValueError, RuntimeError):
            return []
    result = [(str(f), font_face_index(f)) for f in found]
    if cache is not None and cache_key is not None:
        cache.paths[cache_key] = tuple(result)
    return result


def _readable_faces(families, file=None, props=None):
    """按 Matplotlib 的顺序取可读的脸。只有真的要回退，才检查后面的字体文件。"""
    for path, index in _resolved_font_paths(families, file, props):
        font = _ft_font(path, index)
        if font is not None:
            yield path, index, font


#: 「这个字符是不是中日韩」——码位判据，**与 `engine/preflight.py` 的 `_CJK`
#: 同一个字符类**（那边是 Flask 侧、这边是 worker 侧，两个进程各持一份；
#: `tests/test_cjk_figure_text.py` 看住两份字面相同）。它回答的是「这个字
#: 该由哪类脸负责」，不是「画不画得出」——后者仍然只问真字体。
_CJK_CHAR = re.compile("[⺀-⻿぀-ヿ㐀-䶿一-鿿豈-﫿＀-￯]")


def drawn_by_mathtext(t: Text) -> bool:
    """这个 Text 有没有**哪一行**由 mathtext 排（matplotlib `Text._preprocess_math` 的同一个判据）。

    matplotlib 逐行判（`Text._get_layout` 对每一行调 `_preprocess_math`）：一行里有成对的 `$`，
    这**一行**就交给 mathtext——`$` **外面**的字也一样，而 mathtext 的正文部分只用一张脸
    （`findfont(prop)`，族列表的第一环），没有逐字形回退链（ADR 0045 的中文尾巴在这里不起作用）；
    别的行照常走回退链。哪一行是哪种由 `_math_lines` 逐行给出，这里只是「要不要逐行看」的总闸。
    usetex 的文字是 TeX 排的，不在此列。
    """
    if t.get_usetex():
        return False
    parse_math = getattr(t, "get_parse_math", None)
    if parse_math is not None and not parse_math():
        return False
    text = t.get_text()
    if "$" not in text:
        return False
    return any(math for _line, math in _math_lines(text))


def _math_lines(text: str) -> list[tuple[str, bool]]:
    """按行切开，每行带「这一行是不是 mathtext 排的」（与 matplotlib 逐行的 `_preprocess_math` 同一判据）。

    只在调用方已确认这段文字会解析数学（`drawn_by_mathtext` 为真）时，第二项才是 matplotlib 的真实行为；
    `$…$` 跨行的串每一行都没有成对的 `$`，matplotlib 整段按普通文字排，这里也一样。"""
    return [(line, bool(mcbook.is_math_text(line))) for line in text.split("\n")]


def _glyph_scan(
    text: str, families, file=None, *, mathtext: bool = False
) -> tuple[list[str], list[str], list[str]]:
    """(画不出来的, 换了脸的非中日韩字符, 画了中日韩字符的那几张脸) —— 一次扫出来。

    `mathtext`：这段文字会解析数学（`drawn_by_mathtext`）**且没有分段排**（`mixedtext` 未武装，即脚本自己
    保存的那一刻）。matplotlib 逐行判，所以这里也逐行（`_math_lines`）：只有带成对 `$` 的那几行由 mathtext 排，
    别的行照常走回退链。那几行里 `$` 外的字只由正文第一张脸画，mathtext 自己的后备字体集（STIX /
    Computer Modern）没有中日韩字形，回退链也不参与——**中日韩字符问的是第一张脸**，它没有就是方框
    （实测「浓度 ($\\mu$mol/L)」导出成 `¤¤ (μmol/L)`），既进 `glyphs_missing`，也不报 `cjk_family`。
    非中日韩字符照旧（mathtext 的 STIX 后备可能接得住，判不准就不改判）。分段排武装时（Tavotto 渲染的
    每一刻）调用方传 False：正文脸画不出的中日韩字由回退链画，与普通文字同一个判法。

    `$…$` 里的片段跳过（那是 mathtext 字体集画的，见 `_MATH_SPAN`）。
    解析不出任何字体时三张单子都空：**判不了就不判**，不拿一个量错对象的
    判据去凑数量。

    第三张单子是回退链（ADR 0045）的产物：汉字由链尾的中日韩脸画出来时，
    它**不算**「换了脸」——那张脸是唯一画得出它的，且对整台机器恒定，逐条
    挂建议只会训练用户忽略问题面板（与画布侧 `glyphplan.substituted_chars`
    同一个裁决）。值得说的是**由谁画的**：manifest 把它报成 `cjk_family`，
    出版规范的 `cjk_fallback.accepted` 白名单据此判它是否可接受。
    """
    if not isinstance(text, str) or not text.strip():
        return [], [], []
    fonts = _readable_faces(families, file)
    first = next(fonts, None)
    if first is None:
        return [], [], []
    primary = first[2]
    rest = None
    gone: dict[str, None] = {}
    subst: dict[str, None] = {}
    cjk_faces: dict[str, None] = {}
    lines = _math_lines(text) if mathtext else [(text, False)]
    for ch, line_math in (
        (ch, line_math)
        for line, line_math in lines
        for ch in (_MATH_SPAN.sub("", line) if "$" in line else line)
    ):
        if ch.isspace() or ch in gone or ch in subst:
            continue
        if primary.get_char_index(ord(ch)):
            continue
        # 每个缺字都要从链头重新找。只在第一个缺字时读一次，不能把前一个字
        # 已经问过的脸从下一个字的候选里删掉。
        if rest is None:
            rest = [face for _, _, face in fonts]
        face = next((f for f in rest if f.get_char_index(ord(ch))), None)
        if face is None:
            if len(gone) < MAX_MISSING_GLYPHS:
                gone[ch] = None
        elif _CJK_CHAR.match(ch):
            if line_math:
                # mathtext 不走回退链：链尾那张中文脸画得出，也轮不到它画
                if len(gone) < MAX_MISSING_GLYPHS:
                    gone[ch] = None
            else:
                cjk_faces.setdefault(str(face.family_name), None)
        elif len(subst) < MAX_MISSING_GLYPHS:
            subst[ch] = None
    return list(gone), list(subst), list(cjk_faces)


#: 字体文件（路径 + stat + 面）→ sha256。一次 manifest 过很多个 Text，同一张脸只读一遍；
#: 键含 mtime / size（`overrides.font_file_key`），文件被原地换掉就是新键。
_FILE_SHA256: dict[tuple, str | None] = {}

#: 读来算 sha256 的字体文件上限；与 `rendercore.userfonts.MAX_FONT_BYTES` 同值（两个进程各持一份，
#: worker 侧不能 import rendercore——`tests/test_source_font_wire.py` 看护两份字面相同）。
FONT_SOURCE_MAX_BYTES = 192 * 1024 * 1024


def _font_file_sha256(path: str, face_index: int) -> str | None:
    cache = _MEASURE_FONT_CACHE.get()
    sha_key: tuple[str, int] | None = None
    if cache is not None:
        path_str = os.fspath(path)
        if os.path.isabs(path_str):
            sha_key = (path_str, int(face_index))
            if sha_key in cache.sha256:
                return cache.sha256[sha_key]
        key = font_file_key(path, face_index, stamps=cache.stamps)
    else:
        key = font_file_key(path, face_index)
    if key in _FILE_SHA256:
        digest = _FILE_SHA256[key]
    else:
        digest = None
        try:
            if os.path.getsize(key[0]) <= FONT_SOURCE_MAX_BYTES:
                h = hashlib.sha256()
                with open(key[0], "rb") as fh:
                    for chunk in iter(lambda: fh.read(1 << 20), b""):
                        h.update(chunk)
                digest = h.hexdigest()
        except OSError:
            digest = None
        _FILE_SHA256[key] = digest
    if cache is not None and sha_key is not None:
        cache.sha256[sha_key] = digest
    return digest


def _face_source(path: str, face_index: int, ft) -> dict | None:
    """一张脸的**身份**（ADR 0164）：名字 + 文件 sha256 + 面序号 + 粗斜。**不含路径**——路径不进 manifest、
    不进文档、不进遥测；Flask 侧按 sha256 在本机找文件（`rendercore.userfonts`）。"""
    digest = _font_file_sha256(path, face_index)
    if digest is None:
        return None
    # FT_STYLE_FLAG_ITALIC=1 / BOLD=2。matplotlib 3.11 起 `style_flags` 是 `StyleFlags`（enum.Flag，不是
    # IntFlag：`int()` 它会抛 TypeError），旧版是 int——两种都先取 `.value`
    raw = getattr(ft, "style_flags", 0)
    flags = int(getattr(raw, "value", raw) or 0)
    return {
        "family": str(ft.family_name),
        "sha256": digest,
        "face": int(face_index),
        "bold": bool(flags & 2),
        "italic": bool(flags & 1),
    }


def face_sources(text: str, families, file=None, props=None, *, mathtext: bool = False) -> dict:
    """这段文字实际由哪几张**文件级**的脸画：`face_src`（正文脸，族链解析到的第一张）与
    `cjk_src`（回退链上画了第一个中日韩字符的那张；正文脸自己画得出汉字时没有）。

    与 `font_faces` / `_glyph_scan` 走同一条解析链（`_resolved_font_paths`），所以「报的身份」==
    「matplotlib 实际画的脸」。给「复制为画布文字标注」当 `sourceFont`：**字体文件**随图 PDF 里的
    子集嵌入，但文档里只记身份。解析不出 / 文件读不了 → 键缺席（不编造）。

    `props` = 文字的完整 `FontProperties`（带粗细 / 斜体等）：`fontweight='bold'` 的普通文字画的是 Bold 文件，
    身份必须是它。manifest 里调用方一律传；不传 = 只按族列表。"""
    resolved = _readable_faces(families, file, props)
    first = next(resolved, None)
    if first is None:
        return {}
    out: dict = {}
    src = _face_source(*first)
    if src is not None:
        out["face_src"] = src
    # mathtext 排的行不走回退链（见 `_glyph_scan`，逐行）：那几行里链尾的中文脸没画任何字；
    # 只看普通文字的行，那里画了汉字的脸才是真身份
    if isinstance(text, str) and text.strip():
        primary = first[2]
        plain = "".join(
            line for line, math in (_math_lines(text) if mathtext else [(text, False)]) if not math
        )
        for ch in _MATH_SPAN.sub("", plain) if "$" in plain else plain:
            if not _CJK_CHAR.match(ch) or primary.get_char_index(ord(ch)):
                continue
            hit = next((r for r in resolved if r[2].get_char_index(ord(ch))), None)
            if hit is not None:
                cjk = _face_source(*hit)
                if cjk is not None:
                    out["cjk_src"] = cjk
            break
    return out


def text_block(t, renderer, W: float, H: float) -> dict | None:
    """这段文字排出来的**块**（figure 分数）：「复制为画布文字标注」据此把标注摆到原文字的位置上（ADR 0163）。

    * `center`：文字块（未转时的矩形；转了就是转后外接框——矩形的外接框与它同心）的中心 `[x, y]`，y 向下；
      只取**文字自己**（Annotation 的 `get_window_extent` 会并上箭头，这里绕过）。
    * `w`：块宽（图宽分数，沿阅读方向）；`h`：块高（图高分数，含最后一行的下行）；
    * `asc`：块顶到**第一行基线**的距离（图高分数）——标注的第一行基线要落在同一处，量不出基线靠它；
    * `step`：多行时相邻基线的平均间距（图高分数）；单行缺席。

    只用 matplotlib 的**公开 API**：用同一份字体属性、行距、数学解析起几个探针 `Text`（转角 0、左 / 基线对齐、
    原点处），量它们的外接框——`_get_layout` 的返回形状每个 matplotlib 版本都变过（3.11 起不再是
    `(bbox, info, descent)`），不碰它。排不出（wrap 过的、usetex、缺渲染器、任何异常）= 键缺席，不编造。"""
    if not isinstance(t, mtext.Text) or t.get_wrap() or t.get_usetex():
        return None
    s = t.get_text()
    if not isinstance(s, str) or not s.strip():
        return None
    try:
        # 不用 3.10 才有的 `get_figure(root=True)`（pyproject 允许 matplotlib>=3.8）：走 pathgeom.root_figure
        fig = pathgeom.root_figure(t.get_figure())
        if fig is None:
            return None
        # Annotation 的 window extent 并了箭头：先让它把文字位置更新到当前状态，再量 Text 自己的
        update = getattr(t, "update_positions", None)
        if callable(update):
            update(renderer)
        own = mtext.Text.get_window_extent(t, renderer)
        cx, cy = (own.x0 + own.x1) / 2, (own.y0 + own.y1) / 2

        # `get_linespacing` 是 3.11 才有的公开读法；3.10 及更早只有私有属性 `_linespacing`（构造参数名两边一样）
        _ls = getattr(t, "get_linespacing", None)
        linespacing = _ls() if callable(_ls) else getattr(t, "_linespacing", None)

        def probe(text: str):
            p = mtext.Text(
                0,
                0,
                text,
                fontproperties=t.get_fontproperties().copy(),
                linespacing=linespacing,
                parse_math=t.get_parse_math(),
                rotation=0,
                horizontalalignment="left",
                verticalalignment="baseline",
            )
            p.set_transform(IdentityTransform())
            p.set_figure(fig)
            return mtext.Text.get_window_extent(p, renderer)

        lines = s.split("\n")
        full = probe(s)
        first = probe(lines[0])
        out = {
            "center": [float(cx / W), float(1.0 - cy / H)],
            "w": float(full.width / W),
            "h": float(full.height / H),
            "asc": float(first.y1 / H),  # 第一行基线以上的部分：基线在原点，y1 = 上行
        }
        if len(lines) > 1:
            out["step"] = float((full.height - first.height) / (len(lines) - 1) / H)
        # 这段字**此刻画出来的样子**（含尚未写回脚本的改动）：刻度标签自己的 `editable` 只有 `text`，
        # 字号 / 颜色 / 转角在刻度组上——「复制为标注」不去拼两处，直接读画的那个 Text
        out.update(
            text=s,
            math=bool(t.get_parse_math() and mcbook.is_math_text(s)),
            size=float(t.get_fontsize()),  # 脚本 pt；换到页面 pt 是前端 `pagePtLens` 的事
            color=to_hex(t.get_color()),
            # 字重 / 字形原样（名字或数字）：粗不粗、斜不斜的判据只在前端 `weightIsBold` / `styleIsItalic`
            weight=t.get_fontweight(),
            style=str(t.get_fontstyle()),
            rotation=float(t.get_rotation()),  # 逆时针为正（matplotlib 语义），0–360
            ha=str(t.get_ha()),
        )
        if not all(math.isfinite(v) for v in (*out["center"], out["w"], out["h"], out["asc"])):
            return None
        return out
    except Exception:  # noqa: BLE001 —— 附加事实：量不出就少这个键，绝不拖垮 manifest
        return None


#: mathtext 内置字体集 → 它画字用的那张脸的族名。`custom` 不在表里：那一档由
#: rcParams 的 `mathtext.rm` 指向一个具体字体，按解析结果报。
_MATHTEXT_SET_FACES = {
    "dejavusans": "DejaVu Sans",
    "dejavuserif": "DejaVu Serif",
    "cm": "Computer Modern",
    "stix": "STIXGeneral",
    "stixsans": "STIXGeneral",
}


def _pattern_families(pattern: str) -> list[str]:
    """`mathtext.rm` 这类 Fontconfig 模式 → 族名列表，与 mathtext 自己的解析同一口径。

    写进去的是 `FontProperties(...).get_fontconfig_pattern()` 转义过的模式（`DFYanKaiW7\\-B5`），
    不能按 `:` 切了当字面族名用：切出来的带反斜杠，解析到回退脸。解析不了才退回按 `:` 切。
    """
    from matplotlib.font_manager import FontProperties

    try:
        families = FontProperties(pattern).get_family()
    except (ValueError, TypeError):
        return [pattern.split(":")[0]]
    return [str(f) for f in families] or [pattern.split(":")[0]]


def font_faces(text: str, families, math_family, file=None) -> dict:
    """这段文字**真正会由哪张脸画出来**（渲染派生数据，不进文档、不是 override）。

    `face` 是正文族链解析到的第一张脸的族名——用户请求的族名（`fontfamily`
    字段）与它不一致，就说明那个字体没装上、matplotlib 静默退到了下一环。
    这是「指定字体不可用时明确报告，不能自动替换后宣称达标」的唯一依据：
    族名白名单（预检的 `font-family-substituted`）只认名字，名字对了脸却是
    DejaVu 时它不响。

    `math_face` 只在文字里有 `$…$` 片段时出现：那些字由 mathtext 字体集画，
    不是正文那张脸。custom 类字体集按它的正体模式解析（`mathtext_roman_pattern`）；内置集按
    `_MATHTEXT_SET_FACES`。对数轴的 `10^4` 整条都是 mathtext——正文族换了、
    `math_face` 没跟上，这一格就是最终产物里仍然混着 DejaVu 的原因。
    """
    out: dict = {}
    first = next(_readable_faces(families, file), None)
    if first is not None:
        out["face"] = str(first[2].family_name)
    if isinstance(text, str) and "$" in text and _MATH_SPAN.search(text):
        rm = mathtext_roman_pattern(str(math_family))
        if rm is not None:
            roman = next(_readable_faces(_pattern_families(rm)), None)
            if roman is not None:
                out["math_face"] = str(roman[2].family_name)
        else:
            face = _MATHTEXT_SET_FACES.get(str(math_family))
            if face:
                out["math_face"] = face
    return out


def missing_glyphs(text: str, families) -> list[str]:
    """这段文字里**这套字体画不出来**的字符（去重、保出现顺序、有上限）。

    这是「导出上会是一个方框」的唯一依据，也是 `glyph-missing` 那条检查的
    输入。判据是**字形覆盖**，不是字体名——`cjk-fallback-missing` 那条问的
    是「族名在不在规范的白名单里」，两个问题不一样：白名单里的字体没装上
    时它不响，而装了一个不在白名单里、却画得出中文的字体时它误报。

    `$…$` 里的片段跳过（那是 mathtext 字体集画的，见 `_MATH_SPAN`）。
    """
    return _glyph_scan(text, families)[0]


def _family_options() -> list[str]:
    """字体下拉的**首选项**：三个通用族 + 装了的那几个具名候选。

    本机全部字体族另走 manifest 顶层的 `font_families`（`installed_font_families`）
    ——那张表几百个名字，按元素逐条塞进 `options` 会让一份 88 个文字元素的
    manifest 多出半兆（实测 415 个族 × 88 条），所以整份只发一次，前端把它并进
    字体下拉的尾部。
    """
    return [*_GENERIC_FAMILIES, *(n for n in _NAMED_FAMILIES if _font_installed(n))]


def _generic_family_faces() -> dict[str, str]:
    """见 `_generic_family_faces_for`；按字体注册表代次 + rcParams 的族链缓存（每个文字元素都问）。"""
    key = tuple(tuple(str(x) for x in mpl.rcParams[f"font.{g}"]) for g in _GENERIC_FAMILIES)
    return dict(_generic_family_faces_for(sync_font_caches(), key))


@lru_cache(maxsize=8)
def _generic_family_faces_for(_generation: tuple, _chains: tuple) -> dict[str, str]:
    """三个通用族此刻**真正由哪张脸画**：{"serif": "Times New Roman", …}。

    `fontfamily` 字段的值是脚本写的通用族（`serif`），用户看到的却是画出来的
    Times New Roman——下拉里只写「衬线」对不上（用户反馈）。这里按渲染同一条路解析
    （`font_faces` → `_resolved_font_paths`，读 rcParams 的 `font.<通用族>`），**只用于显示**：
    字段的 `value` 仍是 `serif`，写回脚本的也仍是它。解析不出来的族不出现；
    装的就是 DejaVu 时如实报 DejaVu。"""
    out: dict[str, str] = {}
    for g in _GENERIC_FAMILIES:
        try:
            face = font_faces("", [g], None).get("face")
        except Exception:
            face = None
        if face:
            out[g] = face
    return out


def installed_font_families() -> tuple[str, ...]:
    """本机字体族（见 `_installed_font_families`），按字体注册表的代次缓存：脚本或
    fname 放开 `addfont` 了新字体，下一份 manifest 就列得出它（`overrides.sync_font_caches`）。

    只有中文名的字体先按真名补登记（`overrides.register_font_name_aliases`）：补登记本身会
    让注册表变长，所以**先补、再取代次**，否则刚算好的表下一次就被当成过期的重算一遍。"""
    register_font_name_aliases()
    return _installed_font_families(sync_font_caches())


@lru_cache(maxsize=1)
def _installed_font_families(_generation: tuple) -> tuple[str, ...]:
    """这台机器上 matplotlib 找得到的全部字体族（TrueType / OpenType），排好序。

    从前字体下拉只有三个通用族加几个具名候选（`_NAMED_FAMILIES`），用户装了
    的字体一个都选不到（2026-09-13 用户反馈）。这里问的是 matplotlib 自己的
    `fontManager`——**它认得的就是渲染时解析得到的**，所以列出来的每一个都
    画得出来；AFM（Type 1）那批不列，PDF/PS 后端之外用不上。

    macOS 上以 `.` 开头的是系统内部字体（`.SF NS` / `.Aqua Kana`），用户在任何
    选字体的界面上都看不到它们，这里同样不列。注册表没变就只算一次：`fontManager`
    的扫描结果本来就是磁盘缓存来的，但去重排序几百个名字也不值得每份 manifest
    重做。
    """
    # 只有中文名的字体已经按真名补登记过（`installed_font_families`）：下面按 `?`
    # 滤掉的是 FreeType 读坏的那条，补上的真名照常列出
    names = {
        str(entry.name)
        for entry in font_manager.fontManager.ttflist
        # 以 `.` 开头：macOS 的系统内部字体。含 `?`：FreeType 读不出这张脸的名字
        # （name 表只有 matplotlib 不认的编码，实测本机 20 个只有中文名的字体全
        # 读成 `????`）——一个叫 `????` 的选项既认不出是谁，`set_fontfamily` 也
        # 分不清指的是哪一张，不列。
        if str(entry.name) and not str(entry.name).startswith(".") and "?" not in str(entry.name)
    }
    return tuple(sorted(names, key=lambda n: (n.casefold(), n)))


# The same rule is used while collecting metadata at import and on later file opens.
_CHINESE_FONT_RANGES = facemetadata._CHINESE_FONT_RANGES
_has_chinese_font_codepoint = facemetadata._has_chinese_font_codepoint


@lru_cache(maxsize=4096)
def _face_metadata(key: tuple) -> tuple[bool, dict[str, str]]:
    earlier = facemetadata.imported.pop(key, None)
    if earlier is not None:
        return earlier
    try:
        # Coverage scans touch every installed face; do not retain FT2Font objects
        # in the rendering cache. Cache only the decision and localized labels.
        face = open_font_face(key[0], key[-1])
    except (RuntimeError, ValueError, OSError):
        return False, {}
    return facemetadata.measure(face)


def installed_latin_only_families() -> tuple[str, ...]:
    """Families whose registered faces cannot preempt selected Chinese glyphs.

    Be conservative across styles and weights, and never treat an unreadable face
    as proof of absence. Generic names depend on the current rcParams chains.
    """
    installed_font_families()
    chains = tuple(tuple(mpl.rcParams[f"font.{g}"]) for g in _GENERIC_FAMILIES)
    stamps: dict = {}
    faces = tuple(
        (str(e.name), font_file_key(e.fname, entry_face_index(e), stamps=stamps))
        for e in font_manager.fontManager.ttflist
    )
    return _installed_latin_only_families(sync_font_caches(), chains, faces)


@lru_cache(maxsize=8)
def _installed_latin_only_families(
    _generation: tuple, chains: tuple, faces: tuple
) -> tuple[str, ...]:
    grouped: dict[str, list] = {}
    for family, key in faces:
        grouped.setdefault(family, []).append(key)
    safe = set()
    for family, entries in grouped.items():
        if all(_face_metadata(key)[0] for key in entries):
            safe.add(family)
    for generic, chain in zip(_GENERIC_FAMILIES, chains):
        # A generic can resolve to any registered member as style/weight changes.
        existing = [family for family in chain if family in grouped]
        if existing and all(family in safe for family in existing):
            safe.add(generic)
    return tuple(sorted(safe, key=lambda name: (name.casefold(), name)))


def installed_font_display_names() -> dict[str, str]:
    """本机字体族里有中文名的那些：{族名: 中文名}（`overrides.font_display_names`）。

    只用于下拉的显示，写进 override 的仍是族名。按字体注册表的代次缓存（与
    `installed_font_families` 同一个失效点 `overrides.sync_font_caches`）：脚本或 fname
    放开 `addfont` 了新字体，下一份 manifest 就有它的显示名；注册表没变就不再读 name 表。
    """
    register_font_name_aliases()  # 与 `installed_font_families` 同理：先补登记，再取代次
    return _installed_font_display_names(sync_font_caches())


@lru_cache(maxsize=1)
def _installed_font_display_names(_generation: tuple) -> dict[str, str]:
    def read_labels(entry):
        key = font_file_key(entry.fname, entry_face_index(entry))
        return _face_metadata(key)[1]

    return font_display_names(installed_font_families(), read_labels=read_labels)


def _family_faces_attr() -> dict:
    """`fontfamily` 字段的 `option_faces`（加字段协议，老前端忽略）：三个通用族此刻各由
    哪张脸画。每个字体族字段都带（下拉末尾的「跟随全局字体族」要列三行，闭合态也要在当前值
    是通用族时显示它解析出的那张脸）；解析不出来的族不出现，一个都没有就不带。"""
    faces = _generic_family_faces()
    return {"option_faces": faces} if faces else {}


def _text_fields(t) -> list[dict]:
    alpha = t.get_alpha()
    fam = (t.get_fontfamily() or ["serif"])[0]
    fam_opts = _family_options()
    fam_missing: list[str] = []
    if fam not in fam_opts:
        # 脚本自己写死了一个不在首选项里的字体名。它是**当前值**，enum 必须含有
        # 自己的值，否则界面显示空白。注意这与「提供一个死选项」不是一回事：
        # 能选的只有它自己，选了也只是维持原状，不会新造一次静默失效。
        #
        # **但界面必须知道它是哪一种**：选项表里混着「装了、能画」与「没装、
        # 选了也白选」两类，不标出来的话用户会以为自己刚刚换了字体。
        # `options_unavailable` 是那条 warning 的唯一依据（`web/src/lib/api.ts`），
        # 判据是**这个运行时画不画得出**（`font_installed`），不是「在不在首选项
        # 里」——脚本设了一个装了的字体（`Source Han Sans SC`）时，从前这里也
        # 把它标成「未安装」，用户看到的是一条对着画得好好的字亮的红灯。
        fam_opts = [fam] + fam_opts
        if not _font_installed(fam):
            fam_missing = [fam]
    patch = t.get_bbox_patch()
    if patch is not None:
        pad, rounded = _boxstyle_info(patch)
        bb = {
            "visible": bool(patch.get_visible()),
            "face": to_hex(patch.get_facecolor()),
            "edge": to_hex(patch.get_edgecolor()),
            "lw": round(float(patch.get_linewidth()), 2),
            "alpha": 1.0 if patch.get_alpha() is None else round(float(patch.get_alpha()), 2),
            "pad": round(pad, 2),
            "rounded": rounded,
        }
    else:
        # 还没有 bbox patch 时的合成默认值——**取自 `overrides.BBOX_DEFAULTS`**，
        # 那是这套默认值的唯一出处。三处消费它（现建的 patch 长什么样、还原
        # 写回什么、没有框时显示什么），少一处对齐的代价是「开一次框再关掉」
        # 之后 manifest 的值漂一格（手写的 `#FFFFFF` vs `to_hex` 的
        # `#ffffff`）：画面一个像素没变，热态却已经 ≠ 全量重放。
        bb = {
            "visible": BBOX_DEFAULTS["bbox_visible"],
            "face": BBOX_DEFAULTS["bbox_facecolor"],
            "edge": BBOX_DEFAULTS["bbox_edgecolor"],
            "lw": BBOX_DEFAULTS["bbox_linewidth"],
            "alpha": BBOX_DEFAULTS["bbox_alpha"],
            "pad": BBOX_DEFAULTS["bbox_pad"],
            "rounded": BBOX_DEFAULTS["bbox_rounded"],
        }
    st = _stroke_state(t)
    axis3d = getattr(t, "_mm_axis", None)  # 3D 轴标签：labelpad 是唯一的位置旋钮
    return [
        {"prop": "text", "type": "text", "value": t.get_text()},
        *(
            [
                {
                    "prop": "labelpad",
                    "type": "number",
                    "value": round(float(axis3d.labelpad), 2),
                    "min": -30,
                    "max": 60,
                    "step": 1,
                    "unit": "pt",
                }
            ]
            if axis3d is not None
            else []
        ),
        {
            "prop": "fontsize",
            "type": "number",
            "value": round(float(t.get_fontsize()), 2),
            "min": 3,
            "max": 200,
            "step": 0.5,
            "unit": "pt",
        },
        {"prop": "color", "type": "color", "value": to_hex(t.get_color())},
        {
            "prop": "weight",
            "type": "enum",
            "value": str(t.get_fontweight()),
            "options": ["normal", "bold"],
        },
        {
            "prop": "style",
            "type": "enum",
            "value": str(t.get_fontstyle()),
            "options": ["normal", "italic"],
        },
        {
            "prop": "fontfamily",
            "type": "enum",
            "font_fallback_selection": not t.get_usetex()
            and t.get_fontproperties().get_file() is None,
            "value": str(fam),
            "options": fam_opts,
            **({"options_unavailable": fam_missing} if fam_missing else {}),
            **_family_faces_attr(),
        },
        {
            "prop": "rotation",
            "type": "number",
            "value": round(float(t.get_rotation()), 1),
            "min": -180,
            "max": 180,
            "step": 5,
            "unit": "°",
        },
        {
            "prop": "alpha",
            "type": "number",
            "value": 1.0 if alpha is None else round(float(alpha), 2),
            "min": 0,
            "max": 1,
            "step": 0.05,
        },
        {"prop": "visible", "type": "bool", "value": bool(t.get_visible())},
        {
            "prop": "ha",
            "type": "enum",
            "value": str(t.get_ha()),
            "options": ["left", "center", "right"],
            "group": "排版",
        },
        {
            "prop": "va",
            "type": "enum",
            "value": str(t.get_va()),
            "options": ["top", "center", "bottom", "baseline"],
            "group": "排版",
        },
        {
            "prop": "linespacing",
            "type": "number",
            "value": round(text_linespacing(t), 2),
            "min": 0.5,
            "max": 3,
            "step": 0.05,
            "group": "排版",
        },
        layer_order_field(round(float(t.get_zorder()), 1), group="排版"),
        {"prop": "bbox_visible", "type": "bool", "value": bb["visible"], "group": "背景"},
        {"prop": "bbox_facecolor", "type": "color", "value": bb["face"], "group": "背景"},
        {
            "prop": "bbox_alpha",
            "type": "number",
            "value": bb["alpha"],
            "min": 0,
            "max": 1,
            "step": 0.05,
            "group": "背景",
        },
        {"prop": "bbox_edgecolor", "type": "color", "value": bb["edge"], "group": "背景"},
        {
            "prop": "bbox_linewidth",
            "type": "number",
            "value": bb["lw"],
            "min": 0,
            "max": 3,
            "step": 0.25,
            "unit": "pt",
            "group": "背景",
        },
        {
            "prop": "bbox_pad",
            "type": "number",
            "value": bb["pad"],
            "min": 0,
            "max": 2,
            "step": 0.05,
            "group": "背景",
        },
        {"prop": "bbox_rounded", "type": "bool", "value": bb["rounded"], "group": "背景"},
        # 文字上下居中（ADR 0241 分期 4）：自定义样式的框不给（`centering_row` 回 None），前端画成开关
        *(
            [
                {
                    "prop": "bbox_centering",
                    "type": "enum",
                    "value": cen,
                    "options": ["glyph", "layout"],
                    "group": "背景",
                }
            ]
            if (cen := centering_row(t)) is not None
            else []
        ),
        {"prop": "stroke_enabled", "type": "bool", "value": bool(st["enabled"]), "group": "描边"},
        {"prop": "stroke_color", "type": "color", "value": to_hex(st["color"]), "group": "描边"},
        {
            "prop": "stroke_width",
            "type": "number",
            "value": round(float(st["width"]), 2),
            "min": 0.25,
            "max": 6,
            "step": 0.25,
            "unit": "pt",
            "group": "描边",
        },
    ]


# ---------------------------------------------------------------------------
# 标记形状：这一行**此刻画的是什么形状**
# ---------------------------------------------------------------------------
# `marker` 字段的 `value` 回答的是「用户选中的是哪个取值」，那不等于形状：
# 散点没被整体换过标记时它是 `"original"`（继承脚本），曲线的它可能是
# `(5, 1, 0)` / `$\alpha$` / 一个 Path 的 repr。两种情形下界面上都只剩一行
# 字，用户看不到图上到底是圆是方。`marker_current` 是补上这一句的**只读
# 事实**——渲染态派生数据，不进用户文档、不是 override、不参与写回。

#: 曲线一族（Line2D）的标记选项。stem 的 markerline 与图例示意标记同一张表
#: （`overrides._LEGEND_HANDLE_MARKER_OPTS`）。
_LINE_MARKER_OPTS = ("None", "o", "s", "D", "^", "v", "<", ">", "x", "+", "*", ".")
#: 散点（PathCollection）的标记选项。`original` = 回到脚本原始路径。
_SCATTER_MARKER_OPTS = ("original", *_LINE_MARKER_OPTS[1:], "p", "h")

#: **只有这张表里的名字会以 `named` 发出去**：前端 `MarkerPicker.markerShape()`
#: 的那份 switch 逐个画得出它们。表外的标记（`H` / `8` / `P` / `X` / 元组 /
#: mathtext / 自定义 Path）一律发几何，前端照着顶点画。
#:
#: 两侧万一漂了（这里多一个名字、那边没有对应图形）**只会退回今天的代码
#: 字样**——前端按名字查不到图形就走原来的文字分支。所以这不是一条会画错
#: 形状的耦合，不需要 golden 向量看住；它由
#: `tests/test_manifest_marker_shape.py` 从两侧的选项表反推着钉。
_MARKER_SHAPE_NAMES = ("o", "s", "D", "^", "v", "<", ">", "x", "+", "*", ".", "p", "h")

#: 认名字的容差（绝对值）。实测 matplotlib 3.10：上面 13 个名字两两不相撞，
#: 其余 24 个内建标记也没有一个撞进来——最近的一对是 `,`（像素）与 `s`
#: （方块），相差 1e-5，比这条线大一个数量级。
_MARKER_ATOL = 1e-6

#: 归一化顶点保留的小数位。顶点已经落在 [-0.5, 0.5]，4 位 = 1e-4 的分辨率，
#: 画进 12 px 的预览是 1.2e-3 px。
_MARKER_PATH_DECIMALS = 4

#: 发几何的顶点数上限。实测（matplotlib 3.10）：内建具名标记 2–26 个顶点，
#: 元组标记 7–11 个，最贵的 mathtext 标记 `$\int_0^\infty$` 132 个（约
#: 2.8 KB JSON）。超过这条线的（超长 mathtext、用户自己塞进来的大 Path）
#: 只说「有一个叫不出名字的形状」，不把几何搬进 manifest——**预览是 12 px，
#: 再多的顶点也不多画出一个像素**。
_MARKER_PATH_MAX_VERTS = 256


def _marker_codes(codes) -> tuple[int, ...] | None:
    """Path.codes 归一成可比较、可序列化的整数元组（`None` 原样传下去：
    matplotlib 用它表示「首点 MOVETO，其余 LINETO」，那是一种取值不是缺失）。"""
    return None if codes is None else tuple(int(c) for c in codes)


@lru_cache(maxsize=1)
def _known_marker_shapes() -> tuple[tuple[str, object, tuple[int, ...] | None], ...]:
    """`_MARKER_SHAPE_NAMES` 的几何对照表（进程内建一次）。

    取的是 `MarkerStyle(name).get_path().transformed(get_transform())`
    ——`Axes.scatter` 与 `overrides._set_scatter_marker` 造路径用的正是这
    一句，所以散点那条路上比的是**同一个坐标系里的同一条路径**。
    """
    import numpy as np  # noqa: PLC0415 — worker 侧有科学栈

    table = []
    for name in _MARKER_SHAPE_NAMES:
        ms = MarkerStyle(name)
        p = ms.get_path().transformed(ms.get_transform())
        table.append((name, np.asarray(p.vertices, dtype=float), _marker_codes(p.codes)))
    return tuple(table)


def _named_marker(verts, codes) -> str | None:
    """按**顶点 + codes 逐个比对**认标记名，认不出回 None。

    判据是几何而不是 `get_marker()` 回来的那个字面量：散点根本没有那个
    字面量（脚本写的 marker 在 `ax.scatter` 里当场就化成了路径），而散点
    与曲线这两条路必须给出同一个答案。
    """
    import numpy as np  # noqa: PLC0415 — worker 侧有科学栈

    for name, ref, ref_codes in _known_marker_shapes():
        if codes != ref_codes or verts.shape != ref.shape:
            continue
        if np.allclose(verts, ref, atol=_MARKER_ATOL, rtol=0.0):
            return name
    return None


def _marker_unit_box(verts, codes) -> list[list[float]]:
    r"""等比缩放 + 居中进单位框 [-0.5, 0.5]（y 仍向上，与 matplotlib 同向）。

    **CLOSEPOLY 那一个顶点既不参与包围盒，也不发真坐标（一律 `[0, 0]`）。**
    它是占位——渲染器画到 CLOSEPOLY 只是闭合子路径，不读它的坐标；而
    matplotlib 往那里写的常常是子路径起点或原点，实测 `$\odot$` 的占位落在
    x = -0.638，比整个字形还靠左。算进包围盒会让形状凭空长出一块空白，
    照原样发出去则会让「所有顶点都落在单位框内」这句话不成立。
    """
    closing = [False] * len(verts) if codes is None else [c == Path.CLOSEPOLY for c in codes]
    box = [v for v, shut in zip(verts, closing) if not shut] or list(verts)
    xs = [float(v[0]) for v in box]
    ys = [float(v[1]) for v in box]
    span = max(max(xs) - min(xs), max(ys) - min(ys))
    cx = (max(xs) + min(xs)) / 2.0
    cy = (max(ys) + min(ys)) / 2.0
    # 退化成一个点时不缩放（缩放因子无从谈起）；前端画出来是空的，那正是
    # 它本来的样子——比编一个数出来诚实。
    scale = 1.0 / span if span > 0 else 1.0
    d = _MARKER_PATH_DECIMALS
    return [
        [0.0, 0.0]
        if shut
        else [round((float(v[0]) - cx) * scale, d), round((float(v[1]) - cy) * scale, d)]
        for v, shut in zip(verts, closing)
    ]


def _marker_shape(verts, codes) -> dict:
    """一条 marker 路径 → 事实字段。四档，一档都不许压扁。"""
    if len(verts) == 0:
        return {"kind": "none"}
    name = _named_marker(verts, codes)
    if name is not None:
        return {"kind": "named", "name": name}
    if len(verts) > _MARKER_PATH_MAX_VERTS:
        return {"kind": "too_complex"}
    return {
        "kind": "path",
        "vertices": _marker_unit_box(verts, codes),
        "codes": None if codes is None else list(codes),
    }


#: 半填充的四种 fillstyle
_HALF_FILLS = ("left", "right", "top", "bottom")


def _marker_shape_of_spec(marker, fillstyle) -> dict | None:
    """一个 marker **规格**（`get_marker()` 回的那个值）→ 形状。

    Line2D 那一族此刻的形状走这里，`state.originals` 里存着的**脚本原样**
    也走这里——两条路必须是同一句 `MarkerStyle(...)`，否则「回到脚本原始」
    那一格画的形状，与真的回去之后画出来的会是两个东西。

    `fillstyle` 得一起带上：半填充标记（`fillstyle="left"` …）图上是整个轮廓、只填一半。
    形状仍是整个标记的形状，另带 `half` 说填的是哪一半；丢了它画出来是一个实心圆。
    **fillstyle 自己不是 override 的落点**，所以脚本原样那条路用的也是此刻这个 fillstyle。
    """
    import numpy as np  # noqa: PLC0415 — worker 侧有科学栈

    try:
        half = fillstyle in _HALF_FILLS and MarkerStyle(marker, fillstyle=fillstyle).is_filled()
        ms = MarkerStyle(marker, fillstyle="full" if half else fillstyle)
        p = ms.get_path().transformed(ms.get_transform())
    except Exception:  # noqa: BLE001 — 说不出就是「不知道」，不能让清单构建挂掉
        return None
    shape = _marker_shape(np.asarray(p.vertices, dtype=float), _marker_codes(p.codes))
    if half and shape["kind"] in ("named", "path"):
        shape["half"] = fillstyle
    return shape


def _marker_shape_of_line(ln) -> dict | None:
    """Line2D（曲线 / 茎叶的 markerline / 图例示意）此刻画的标记形状。"""
    return _marker_shape_of_spec(ln.get_marker(), ln.get_fillstyle())


def _marker_shape_of_paths(paths) -> dict | None:
    """PathCollection（散点）此刻画的标记形状。

    `get_paths()` 可能不止一条：**全都一样才说得出一个形状**，出现第二种
    就如实说「多个」。拿第一条冒充全体正是「判据量错了对象」那一族——
    界面会言之凿凿地画一个图上只占一部分点的形状。
    """
    import numpy as np  # noqa: PLC0415 — worker 侧有科学栈

    try:
        items = list(paths)
    except Exception:  # noqa: BLE001
        return None
    if not items:
        return {"kind": "none"}
    first = np.asarray(items[0].vertices, dtype=float)
    first_codes = _marker_codes(items[0].codes)
    for p in items[1:]:
        verts = np.asarray(p.vertices, dtype=float)
        if (
            _marker_codes(p.codes) != first_codes
            or verts.shape != first.shape
            or not np.allclose(verts, first, atol=_MARKER_ATOL, rtol=0.0)
        ):
            return {"kind": "multiple"}
    return _marker_shape(first, first_codes)


#: 一份小图示最多列几种填充色：小图示一共只画五个点
_GLYPH_FACES_MAX = 5


def _distinct_paints(faces, edges, drawn: int) -> list[list[str]]:
    """`[[填充色, 边色], …]`：真正画出来的那 `drawn` 个点里不同的配对，按出现次序，最多 `_GLYPH_FACES_MAX` 种。

    只看画出来的：图例示意只有一个点，却带着整条系列的颜色数组，后面的颜色图上并没有。填充与边成对取，
    不然第二种填充会配上第一个点的边。先整列去重再转色号：几万个点只转几次。"""
    import numpy as np  # noqa: PLC0415 — worker 侧有科学栈

    clear = np.zeros((1, 4))
    pair = [np.asarray(c, dtype=float) if len(c) else clear for c in (faces, edges)]
    at = np.arange(max(1, min(drawn, max(len(c) for c in pair))))
    both = np.hstack([c[at % len(c)] for c in pair])
    _, first = np.unique(np.round(both * 255).astype(int), axis=0, return_index=True)
    out: list[list[str]] = []
    for i in sorted(first):
        paint = [to_hex(both[i, :4]), to_hex(both[i, 4:])]
        if paint not in out:
            out.append(paint)
        if len(out) == _GLYPH_FACES_MAX:
            break
    return out


def _glyph_fact(h) -> dict | None:
    """这个图元画出来长什么样：小图示（图例卡色样、修改记录里的小样张）照它画。

    字段值回答「选中的是哪个取值」，拼不出图上的样子：空心、只有标记没有连线、半填充、边色与填充不同，
    字段里要么没有、要么要猜。这里只读 artist，**只有一份**，两处小图示共用。

    * `line` 缺席 = 图上没有连线；`marker` 缺席 = 没有标记（或形状说不出）；`patch` 是色块示意；
    * 颜色是 `to_hex` 的口径，`"none"` = 没有这一笔；`paints` 按出现次序列出不同的 `[填充色, 边色]`；
    * `alpha` 只在不为 1 时出现。

    渲染态派生数据：不是 override、不进文档。说不出时回 None（字段整个缺席），前端退回按字段值画。"""
    import numpy as np  # noqa: PLC0415 — worker 侧有科学栈

    try:
        out: dict = {}
        if isinstance(h, Line2D):
            style = str(h.get_linestyle())
            width = float(h.get_linewidth())
            if style not in ("None", "none", " ", "") and width > 0:
                out["line"] = {
                    "color": to_hex(h.get_color()),
                    "style": style,
                    "width": round(width, 2),
                }
            fill = h.get_fillstyle()
            shape = _marker_shape_of_line(h)
            if shape is not None and shape["kind"] != "none" and h.get_markersize() > 0:
                filled = MarkerStyle(h.get_marker(), fillstyle=fill).is_filled()
                edge_width = float(h.get_markeredgewidth())
                out["marker"] = {
                    "shape": shape,
                    "paints": [
                        [
                            to_hex(h.get_markerfacecolor()) if filled else NO_COLOR,
                            to_hex(h.get_markeredgecolor()) if edge_width > 0 else NO_COLOR,
                        ]
                    ],
                }
            # 透明度也可能写在颜色里（`color=(r, g, b, .3)`）；设了 alpha 就以它为准
            alpha = h.get_alpha()
            if alpha is None:
                alpha = mcolors.to_rgba(h.get_color())[3]
        elif isinstance(h, PathCollection):
            shape = _marker_shape_of_paths(h.get_paths())
            if shape is None or shape["kind"] == "none":
                return None
            faces, edges = collection_face_rgba(h), collection_edge_rgba(h)
            widths = np.atleast_1d(h.get_linewidth())
            points = max(len(h.get_offsets()), len(h.get_paths()))
            stroked = len(edges) > 0 and len(widths) > 0 and float(widths[0]) > 0
            out["marker"] = {
                "shape": shape,
                "paints": _distinct_paints(faces, edges if stroked else (), points),
            }
            inks = np.asarray(faces if len(faces) else edges, dtype=float)[:points]
            alpha = float(np.mean(inks[:, 3])) if len(inks) else None
        elif isinstance(h, Patch):
            stroked = float(h.get_linewidth()) > 0
            out["patch"] = {
                "face": to_hex(h.get_facecolor()),
                "edge": to_hex(h.get_edgecolor()) if stroked else NO_COLOR,
            }
            # `get_*color()` 回的是并进 alpha 之后的 RGBA；填充图例的示意块只在这里带着透明度
            inks = [c[3] for c in (h.get_facecolor(), h.get_edgecolor()) if c[3] > 0]
            alpha = inks[0] if inks else None
        else:
            return None
        if alpha is not None and 0 < round(float(alpha), 2) < 1:
            out["alpha"] = round(float(alpha), 2)
        return out
    except Exception:  # noqa: BLE001 — 说不出就是「不知道」，不能让清单构建挂掉
        return None


def _marker_original(state: FigState, gid: str, prop: str, to_shape) -> dict | None:
    """**override 之前**那个标记的形状；没有 override 时是 `None`（字段不出现）。

    `marker_current` 读的是图上此刻那条路径，而 override 之后脚本原来那条已经
    不在图上了——于是「回到脚本原始」那一格说不出自己会变成什么形状。这一条
    补的正是那句话，唯一出处是 `state.originals`：override 系统在**第一次应用
    之前**采下的那份脚本原样（`apply()` 里 `state.originals[key] = getter(...)`
    排在 `setter(...)` 之前），撤销时回灌的也是它。两边同一份值，于是
    「回到脚本原始 = 回到这个形状」这句话是可兑现的，不是另算一遍的巧合。

    **判据是 `state.applied` 里有这条 `(gid, prop)`，不是 `state.originals`
    里有。** 广播型 prop 会替组员**代采**一份脚本原样（`alias_seeded`，marker
    经 stem 系列就是广播），那些条目没有对应的 applied 记录——照 originals 判
    的话，用户什么都没改也会冒出一格「脚本原始」，而它与 `marker_current`
    永远相同，是纯噪音。

    `to_shape` 把 `originals` 里那份**原值**翻成形状：原值的类型由
    `overrides.HANDLERS` 那一侧的 getter 决定（曲线 / 图例示意是 marker 规格、
    散点是 Path 列表、茎叶是按成员列表的一份规格），四个消费者各自对着写。
    """
    key = (gid, prop)
    if key not in state.applied or key not in state.originals:
        return None
    try:
        return to_shape(state.originals[key])
    except Exception:  # noqa: BLE001 — 说不出就是「不知道」，不能让清单构建挂掉
        return None


def _follows(raw, word: str, prop: str) -> dict:
    """这个颜色没有单独设过、跟着 `prop` 走（matplotlib 的 `"auto"` / `"face"`）：界面在画面回来之前据此推算新值。"""
    return {"follows": prop} if isinstance(raw, str) and raw == word else {}


def _marker_follows(ln, part: str) -> dict:
    """`_follows` 之于曲线标记：`"auto"` 还要 matplotlib 此刻真的拿曲线颜色去画才算跟随。"""
    import matplotlib as mpl  # noqa: PLC0415

    hollow = ln.get_fillstyle() == "none"
    if part == "face":
        # 空心标记的面色恒为 'none'，与曲线颜色无关
        return {} if hollow else _follows(ln._markerfacecolor, "auto", "color")  # noqa: SLF001
    # classic 样式下填充型标记的 "auto" 描边是写死的黑色
    black = (
        mpl.rcParams["_internal.classic_mode"]
        and not hollow
        and ln.get_marker() not in (".", ",")
        and ln._marker.is_filled()  # noqa: SLF001
    )
    return {} if black else _follows(ln._markeredgecolor, "auto", "color")  # noqa: SLF001


def _line_only(ln, *, matching: bool = False) -> dict:
    """这条线的颜色带不带得动标记：标记填充 / 描边都另有取值时发 `line_only`，不画连线时改颜色就没有效果。
    `matching`：图例示意线改色时，与线同色的标记也一起改（`legendmodel._line_set_color`），算带得动。"""
    if _marker_follows(ln, "face") or _marker_follows(ln, "edge"):
        return {}
    if matching and markers_in_line_color(ln):
        return {}
    return {"line_only": True}


def _line_fields(ln, state: FigState, gid: str) -> list[dict]:
    lab = str(ln.get_label())
    current = ln.get_marker()
    choice = getattr(ln, "_tavotto_marker_choice", None)
    marker = (
        choice[1]
        if isinstance(choice, tuple) and len(choice) == 2 and current is choice[0]
        else str(current)
    )
    m_opts = list(_LINE_MARKER_OPTS)
    if marker not in m_opts:
        m_opts = [marker] + m_opts
    # 脚本原样：`("line", "marker")` 的 getter 存的是 `ln.get_marker()` 那份规格
    m_orig = _marker_original(
        state, gid, "marker", lambda o: _marker_shape_of_spec(o, ln.get_fillstyle())
    )
    return [
        {"prop": "label", "type": "text", "value": "" if lab.startswith("_") else lab},
        {
            "prop": "color",
            "type": "color",
            "value": to_hex(ln.get_color()),
            **_line_only(ln),
        },
        {
            "prop": "linewidth",
            "type": "number",
            "value": round(float(ln.get_linewidth()), 2),
            "min": 0.1,
            "max": 8,
            "step": 0.1,
            "unit": "pt",
        },
        {
            "prop": "linestyle",
            "type": "enum",
            "value": str(ln.get_linestyle()),
            "options": ["-", "--", ":", "-."],
        },
        {
            "prop": "alpha",
            "type": "number",
            "value": 1.0 if ln.get_alpha() is None else round(float(ln.get_alpha()), 2),
            "min": 0,
            "max": 1,
            "step": 0.05,
        },
        {"prop": "visible", "type": "bool", "value": bool(ln.get_visible())},
        _marker_field(
            "marker", marker, m_opts, _marker_shape_of_line(ln), m_orig, group="线条与标记"
        ),
        {
            "prop": "markersize",
            "type": "number",
            "value": round(float(ln.get_markersize()), 2),
            "min": 0,
            "max": 20,
            "step": 0.5,
            "unit": "pt",
            "group": "线条与标记",
        },
        {
            "prop": "markerfacecolor",
            "type": "color",
            "value": to_hex(ln.get_markerfacecolor()),
            "group": "线条与标记",
            **_marker_follows(ln, "face"),
        },
        {
            "prop": "markeredgecolor",
            "type": "color",
            "value": to_hex(ln.get_markeredgecolor()),
            "group": "线条与标记",
            **_marker_follows(ln, "edge"),
        },
        layer_order_field(round(float(ln.get_zorder()), 1)),
    ]


def _screen_ends(coll, rows) -> tuple[int, int]:
    """一摞色块（数据 y 升序的条带下标）在**屏幕**上的上端、下端那一条（只用于显示）。"""
    import numpy as np  # noqa: PLC0415

    ends = [int(rows[0]), int(rows[-1])]
    try:
        ys = [
            float(
                coll.get_transform().transform(
                    np.asarray(coll.get_paths()[i].vertices).mean(axis=0)
                )[1]
            )
            for i in ends
        ]
    except Exception:  # noqa: BLE001
        return ends[-1], ends[0]
    return (ends[0], ends[1]) if ys[0] > ys[1] else (ends[1], ends[0])


def _swatch_caption(ax, coll, rows) -> str | None:
    """图例色块旁边那段字（同一个子图里、紧挨在色块右边、竖向与它重叠的文字）：界面拿它说「TiO₂ 的色块」。

    颜色相同的几块只能靠它分清；找不到就不给（界面退回「色块 1 / 2」）。"""
    import numpy as np  # noqa: PLC0415

    try:
        verts = np.vstack([coll.get_paths()[int(i)].vertices for i in rows])
        pts = coll.get_transform().transform(verts)
    except Exception:  # noqa: BLE001
        return None
    x1 = float(pts[:, 0].max())
    y0, y1 = float(pts[:, 1].min()), float(pts[:, 1].max())
    width = max(float(pts[:, 0].max() - pts[:, 0].min()), 1.0)
    best = None
    for t in ax.texts:
        txt = t.get_text().strip()
        if not txt or not t.get_visible():
            continue
        try:
            bb = t.get_window_extent()
        except Exception:  # noqa: BLE001
            continue
        gap = float(bb.x0) - x1
        if gap < -width or gap > 4 * width or bb.y1 < y0 or bb.y0 > y1:
            continue
        if best is None or gap < best[0]:
            best = (gap, txt)
    return best[1] if best else None


def _gradient_legend_value(coll, gid: str) -> dict:
    """渐变峰的「图例色块跟着改」事实（ADR 0167 修订）：候选色块（gid + 序号 + 此刻两端颜色）与此刻跟着改的那块。

    没有候选就不发这个键。候选的 gid 与元素表同一个口径：同一个子图前缀 + `fill_<ax.collections 下标>`。"""
    import numpy as np  # noqa: PLC0415 — worker 侧有科学栈

    info = gradient_legend_candidates(coll)
    if not info or not info["candidates"]:
        return {}
    prefix = gid.rsplit(".", 1)[0]
    ax = coll.axes
    cands = []
    for ci, gi in info["candidates"]:
        other = ax.collections[ci]
        rows = gradient_swatch_groups(other)[gi]
        fc = np.asarray(other.get_facecolor(), dtype=float)
        top, bottom = _screen_ends(other, rows)
        entry = {
            "ref": [ci, gi],
            "gid": f"{prefix}.fill_{ci}",
            "stops": [to_hex(fc[top][:3]), to_hex(fc[bottom][:3])],
        }
        name = _swatch_caption(ax, other, rows)
        if name:
            entry["caption"] = name
        cands.append(entry)
    linked = gradient_legend_linked(coll)
    return {
        "legend": {
            "candidates": cands,
            "linked": list(linked) if linked is not None else None,
            "auto": list(info["auto"]) if info["auto"] is not None else None,
        }
    }


def _mark_mixed(field: dict, mixed) -> dict:
    """一个元素里有多个成员、它们的取值并不相同时，字段带只读事实 `mixed: true`（加字段协议，老前端忽略）。

    `value` 仍是第一个成员（或平均）的值，给取色盘 / 拖动当起点；界面看到 `mixed` 就写「多个值」，
    不拿其中一个冒充全体。只在真的不同时才出现，缺席 = 全体一致。"""
    if mixed:
        field["mixed"] = True
    return field


def _differ(values) -> bool:
    """一组可直接比较的取值是不是不全相同。"""
    it = iter(values)
    first = next(it, None)
    return any(v != first for v in it)


def _rgba_differ(rgba) -> bool:
    """逐行颜色**显示出来**是不是不全相同：口径同 `to_hex`——比 RGB 与「有没有颜色」，不比半透明的程度
    （不透明度另有字段）。整列向量化：几万个点的散点每次出清单都要问一遍。"""
    import numpy as np  # noqa: PLC0415 — worker 侧有科学栈

    a = np.asarray(rgba, dtype=float)
    if a.ndim != 2 or len(a) < 2 or a.shape[1] != 4:
        return False
    drawn = a[:, 3] != 0
    if drawn.all():
        # 半级 8 位以内的差在色号上看不出来
        return bool((np.abs(a[:, :3] - a[0, :3]) > 0.5 / 255).any())
    return bool(drawn.any())  # 有的画、有的不画


def _collection_fields(coll, state: FigState, gid: str, *, label: bool) -> list[dict]:
    """Collection family 的字段表——**由能力探针驱动，不由类名驱动**。

    `collection_caps()` 读的是这个对象此刻真实的 getter 实况，所以：
    * `scatter(x, y)` 出 facecolor，`scatter(x, y, c=z)` 出 cmap/vmin/vmax
      而**不出** facecolor——后者的 facecolors 每次 draw 由
      `update_scalarmappable()` 从数组重算，给了也是白给（见 overrides 的
      能力层抬头）；
    * LineCollection 没有 face 可填，只出描边——**连花纹都不出**（花纹画在
      面上，见 `collection_caps` 的 `faces`）；
    * `pcolormesh` 的 QuadMesh 现在没有边，但**加得上**边（网格线），
      所以描边照出。

    `label` 参数只是为了不给历史上的「填充区域」凭空多一个字段——
    那是显示口径的取舍，不是能力问题。
    """
    import numpy as np  # noqa: PLC0415 — worker 侧有科学栈

    caps = collection_caps(coll)
    # 3D 集合的 get_*color / get_linewidths / get_sizes 读到的是深度排序后的上一帧
    # （值随视角变），字段值与 handler 的 getter 一律走脚本顺序的那一份（ADR 0135）
    ec = collection_edge_rgba(coll)
    lw = np.atleast_1d(collection_linewidths(coll))
    lab = str(coll.get_label())
    fields: list[dict] = []
    if label:
        fields.append(
            {"prop": "label", "type": "text", "value": "" if lab.startswith("_") else lab}
        )
    if "fill" in caps:
        # 渐变色带（几十上百条逐条一色的长条）：一个「填充颜色」只说得出第一条、改它就把渐变压成
        # 纯色——认出来就换成两端颜色一个字段（`overrides.gradient_detect`），不再出 facecolor
        grad = gradient_detect(coll)
        ends = gradient_stops(coll, grad) if grad is not None else None
        if ends is not None:
            fields.append(
                {
                    "prop": "gradient",
                    "type": "gradient",
                    "value": {
                        "stops": list(ends),
                        "direction": grad["direction"],
                        "screen_start": grad["screen_start"],
                        **_gradient_legend_value(coll, gid),
                    },
                    "group": "渐变填充",
                }
            )
        else:
            fc = collection_face_rgba(coll)
            # 一行都没有 = 没有填充（空心散点），不是黑色（与 `to_hex` 对透明色的口径一致）
            fields.append(
                _mark_mixed(
                    fill_color_field(to_hex(fc[0]) if len(fc) else NO_COLOR), _rgba_differ(fc)
                )
            )
    if "sizes" in caps:
        sizes = collection_sizes(coll)
        fields.append(
            _mark_mixed(
                point_size_field(round(float(np.mean(sizes)), 1) if len(sizes) else 20.0),
                len(sizes) > 1 and np.ptp(sizes) > 0.05,
            )
        )
        # 逐点大小不同、又不是数据绑定的那几种：可以整组同乘（`size` 收 `{"scale": s}`），排版缩图时用
        if fields[-1].get("mixed") and not hasattr(coll, "_tavotto_set_bound_area"):
            fields[-1]["scalable"] = True
    if "marker" in caps:
        # marker 形状可整体替换（set_paths）；"original" = 脚本原始路径。
        # **`"original"` 说不出形状**——它是「继承脚本」这一档，不是一个图形。
        # 图上此刻真正画的那个形状由 `marker_current` 从 `get_paths()` 现读，
        # 换过之后**脚本原来那条路径已经不在图上**——「脚本原始」那一格会变成
        # 什么形状由 `marker_original` 从 `state.originals` 读（那一族的 getter
        # 存的就是 `list(coll.get_paths())`，与 `_mm_orig_paths` 同一批 Path）。
        cur = getattr(coll, "_mm_marker", None) or "original"
        m_opts = list(_SCATTER_MARKER_OPTS)
        fields.append(
            _marker_field(
                "marker",
                cur,
                ([cur] if cur not in m_opts else []) + m_opts,
                _marker_shape_of_paths(coll.get_paths()),
                _marker_original(state, gid, "marker", _marker_shape_of_paths),
            )
        )
    # 没有边色 = 没有描边（`fill_between` 的默认就是这样），不是一条黑边
    stroke = collection_stroke_fields(
        to_hex(ec[0]) if len(ec) else NO_COLOR, lw[0] if len(lw) else 0.0
    )
    _mark_mixed(stroke[0], _rgba_differ(ec))
    _mark_mixed(stroke[1], len(lw) > 1 and np.ptp(lw) > 0.005)
    if "fill" in caps:
        stroke[0].update(_follows(getattr(coll, "_original_edgecolor", None), "face", "facecolor"))
    fields += [
        # 描边：`TriMesh` 连边都不画（`draw_gouraud_triangles` 只接顶点颜色），
        # 判据 `overrides.honours_stroke`
        *(stroke if "stroke" in caps else []),
        # **显示值与 handler 的 getter 必须同源**：这一族的 linestyle 走
        # `_get_linecoll_ls`（未缩放规格），所以反查也只能用 Collection 那条
        # `_linecoll_linestyle_name`。用 Line2D 那条 `_linestyle_name` 的话，
        # `Collection.get_linestyle()` 回的是 dash 元组列表、不是字符串，于是
        # **任何**虚线都被当成自定义 dash 显示成实线占位——
        # `LineCollection(..., linestyles="--")` 画出来是虚线、检查器说实线。
        # 这正是「同一个判据写两遍」的标准症状（见 `is_linecoll_family`）。
        *(
            [
                {
                    "prop": "linestyle",
                    "type": "enum",
                    "value": _linecoll_linestyle_name(coll),
                    "options": ["-", "--", "-.", ":"],
                    "group": "线条与填充",
                }
            ]
            if "stroke_style" in caps
            else []
        ),
        *_alpha_field(coll),
        {"prop": "visible", "type": "bool", "value": bool(coll.get_visible())},
    ]
    if "faces" in caps and "stroke_style" in caps and (coll.get_hatch() or _paths_have_area(coll)):
        # 花纹画在**面**上。`|` / `x` 这类只有线条的散点标记没有面，不给；已经带着花纹的照给，好清掉。没有面的（LineCollection、`contour`）给了也白给
        # ——设得进状态、画面上一个像素都不变，那正是这套能力探针要挡的东西。
        # 注意判据是 `faces` 而不是 `fill`：contourf / hexbin 有面，只是那个
        # 面的颜色不归用户改。
        # **`pcolormesh` 有面却仍然不给**：它的 `QuadMesh` 交给
        # `renderer.draw_quad_mesh`，那个渲染原语只接边色与线宽——花纹与线型
        # 在参数里根本不存在（实测 hatch/linestyle 各 0 像素，而 `pcolor` 的
        # `PolyQuadMesh` 是 10692 / 1100）。判据是 `stroke_style`，实测表见
        # `overrides.honours_stroke_style`。
        fields.append(
            {
                "prop": "hatch",
                "type": "enum",
                "value": str(coll.get_hatch() or ""),
                "options": _hatch_options(coll.get_hatch()),
                "group": "线条与填充",
            }
        )
    if "mapped" in caps:
        fields += _colormap_fields(coll, state, gid)
    fields.append(layer_order_field(round(float(coll.get_zorder()), 1)))
    return fields


def _computed_zorder_3d(artist) -> bool:
    """这个 artist 的 `zorder` 被一张**由深度算 zorder** 的 3D 轴每帧重写。

    `Axes3D.draw` 在 `computed_zorder=True`（默认）时，**只对 `Collection` 与 `Patch`** 子元素按投影深度
    重写 `zorder`（源码 `collections_and_patches = (… isinstance(artist, (Collection, Patch)) …)`，
    mpl 3.8.4 / 3.10.9 / 3.11.2 三版读源码核实一致）——这些元素的 `set_zorder` 一个像素不变，读回来的是
    上一帧被覆盖的值。**`Line3D` 不在其列**：它的 zorder 照常参与 `Axes` 的绘制排序，改它会把曲线放到
    别的线 / 自动排序的集合前后（Codex #1159 P1）。脚本自己 `computed_zorder=False` 时全员的 zorder 才
    归用户管。判据是这条轴**此刻**的实况，不是版本号。"""
    return (
        on_axes3d(artist)
        and isinstance(artist, (Collection, Patch))
        and bool(getattr(artist.axes, "computed_zorder", True))
    )


def _without_dead_zorder(artist, fields: list[dict]) -> list[dict]:
    """3D 轴上由深度定序的元素不出 `zorder`：宣称了却被每帧覆盖 = 一个死开关（ADR 0135）。"""
    if not _computed_zorder_3d(artist):
        return fields
    return [f for f in fields if f.get("prop") != "zorder"]


def _paths_have_area(coll) -> bool:
    """散点的标记有没有面。不用 `MarkerStyle.is_filled()`：它把实心的小三角（`CARETLEFT`）也归进「不填充」。

    也不看带符号的总面积：蝴蝶结这类自交的标记，两半正负相抵却照样能填。去掉原路折返的边，剩下的边不全平行就是有面。
    """
    if not isinstance(coll, PathCollection):
        return True
    for path in coll.get_paths():
        for polygon in path.to_polygons(closed_only=False):
            points = [(round(x, 6), round(y, 6)) for x, y in polygon.tolist()]
            edges = set()
            for edge in zip(points, points[1:] + points[:1]):
                if edge[::-1] in edges:
                    edges.remove(edge[::-1])
                elif edge[0] != edge[1]:
                    edges.add(edge)
            steps = [(b[0] - a[0], b[1] - a[1]) for a, b in edges]
            if any(abs(steps[0][0] * dy - steps[0][1] * dx) > 1e-6 for dx, dy in steps):
                return True
    return False


def _hatch_style_fields(pt) -> list[dict]:
    """Patch 族花纹的**线宽**字段（`hatch` 本身另列）。

    `hatch_linewidth` 是 matplotlib 3.10 起的 per-artist 属性（`Patch.set_hatch_linewidth`），
    **按真实 getter 实况判，不按版本号**：之前只有 `rcParams['hatch.linewidth']`，绘制时全局读取，
    改不了单个 artist，所以旧版本不发这条字段，而不是发一条改了不生效的。

    没有花纹时照样给值（跟 `facecolor` 之于 `fill` 同一模型：界面 `visibleWhen` 收起，不是引擎隐藏）。
    花纹**颜色**（`hatchcolor`）同样**按真实 setter 判**：只有 `set_hatchcolor` 的版本（matplotlib ≥3.11）发。
    ≤3.10 的花纹色是边色的副产品（每次 `set_edgecolor` 覆盖），独立编辑会被下一次边色 / 不透明度写入冲掉，
    不发比发一条改了又回去的好（#874）。
    """
    color = to_hex(pt.get_hatchcolor()) if hasattr(pt, "set_hatchcolor") else None
    linewidth = pt.get_hatch_linewidth() if hasattr(pt, "set_hatch_linewidth") else None
    return hatch_paint_fields(
        color,
        linewidth,
        follows_edge=(getattr(pt, "_hatch_color", None) == "edge") if color is not None else None,
    )


def _hatch_field(pt) -> dict:
    return hatch_pattern_field(str(pt.get_hatch() or ""), _hatch_options(pt.get_hatch()))


def _hatch_options(current) -> list[str]:
    cur = str(current or "")
    return ([cur] if cur and cur not in HATCHES else []) + HATCHES


#: 离散色图（`ListedColormap`）逐格报色的格数上限：`ListedColormap([a, b, c])`
#: 那种手写的三五个色块要**按格**画（色块之间没有过渡），而 viridis 也是一个
#: 256 格的 ListedColormap——它要按连续渐变画。超过这个数按连续色图采样。
_DISCRETE_CMAP_MAX = 32
#: 连续色图的采样点数——与前端 `colormapStops.ts` 那张离线表同一口径（9 点）。
_CMAP_SAMPLES = 9


def _registered_colormap(cm) -> bool:
    """这张色图就是注册表里的那张：名字查得到，**而且**查出来的与它画得一样。

    判据的主语是**对象**，不是名字。名字不够用有两个方向：`ListedColormap([...])`
    的默认名是 matplotlib 给的、跨版本会变（3.10 叫 `from_list`，3.11.2 起叫
    `unnamed`），钉住任何一个字面量都只在一档 matplotlib 上对；反过来
    `ListedColormap([...], name="viridis")`、`get_cmap("viridis", 5)`、
    `.with_extremes(bad=…)` 的名字都在注册表里，可写回 `cmap: "viridis"` 得到的是
    另一张图。`Colormap.__eq__` 比的是整张查找表（含 under / over / bad），正是
    「写这个名字回去能不能复现」的那把尺子；注册表按名取出的是副本，`is` 恒假。
    用户 `matplotlib.colormaps.register(...)` 过的自定义色图按注册表算：名字写得
    进 override、取回来一样，就是可写的合法取值。
    """
    import matplotlib  # noqa: PLC0415 — worker 侧有科学栈

    name = str(getattr(cm, "name", "") or "")
    if name not in matplotlib.colormaps:
        return False
    try:
        return bool(matplotlib.colormaps[name] == cm)
    except Exception:  # noqa: BLE001 — 比不出就当不是那张（`__eq__` 要初始化查找表）
        return False


def _cmap_facts(cm) -> dict:
    """一张色图**长什么样**的只读事实：`{"name", "custom", "stops", "discrete"}`。

    `custom` = 这张色图不是注册表里的那张（`_registered_colormap`）——它的名字
    **不是**一个能写进 `cmap` override 的取值：没注册的 `set_cmap(name)` 当场
    ValueError，注册了但对象不同的写回去换成另一张图。界面据此显示「自定义」，
    选它 = 保持原样。`name` 是这张色图自己的名字（事实描述的是谁），原样透传
    matplotlib 给的词，前端只拿它对事实、当可达名，**不拿它判自定义**。

    `stops` 是按顺序采出来的十六进制色：离散色图（格数不多的 ListedColormap）
    逐格给、`discrete=True`，前端画成硬边色块；其余按九点均匀采样，与内置表
    同一口径。前端的离线表只认 `CMAPS` 白名单里的名字，白名单之外的（自定义、
    或 `Blues` 这类注册了但没进白名单的）都靠这条事实才画得出渐变条。
    """
    from matplotlib.colors import ListedColormap  # noqa: PLC0415 — worker 侧有科学栈

    name = str(getattr(cm, "name", "") or "")
    discrete = isinstance(cm, ListedColormap) and int(cm.N) <= _DISCRETE_CMAP_MAX
    if discrete:
        stops = [to_hex(cm(i)) for i in range(int(cm.N))]
    else:
        stops = [to_hex(cm(i / (_CMAP_SAMPLES - 1))) for i in range(_CMAP_SAMPLES)]
    # `name` 跟着事实走：override 刚写下、渲染还没回来的那一拍，前端手里的
    # `value` 已经是新名字而事实还是上一张的——事实自己说清「我描述的是谁」，
    # 前端才判得出这份事实还作不作数，不会把上一张的色标画到新名字头上。
    facts = {
        "name": name,
        "custom": not _registered_colormap(cm),
        "stops": stops,
        "discrete": discrete,
    }
    # 写进来的定义（目录配色 / 用户自建）：有它就叫得出名字、也写得回去，与脚本自定义的那种分开
    definition = getattr(cm, CMAP_DEFINITION_ATTR, None)
    if definition is not None:
        facts["definition"] = definition
    return facts


def _cmap_needs_facts(facts: dict) -> bool:
    """这张色图**不能**由前端按名字查离线表：自定义的（名字不代表它长什么样，
    哪怕名字在白名单里），或注册了但没进 `CMAPS` 白名单的（离线表没有它）。
    `cmap_current` 与 `cmap_original` 发不发都问这一条。"""
    return bool(facts["custom"]) or facts["name"] not in CMAPS


def _cmap_alias_gids(state: FigState, artist, gid: str) -> list[str]:
    """与 `gid` 共用同一份色图状态的全部 gid——**色阶组的结构性成员表，唯一出处**。

    组 = 它的 mappable（色条）或它自己（图元）、共用同一份 norm 对象的已登记兄弟
    （`scale_siblings`，按 family 定、**不看此刻是否在映射**）、以及给这组上色的全部色条
    （`scale_colorbars`：同一个 mappable 或共用 norm——独立 `ScalarMappable` 的色条之间只能
    靠这一条认出彼此）。两处消费：`_cmap_original`（「脚本原样记在谁名下」）与 manifest 的
    `cmap_group_gids`（前端写 cmap 时清同组其它成员的旧 override）。只看此刻在映射的成员会漏掉
    映射被关掉、但旧 cmap override 仍按整组重放的那个；只看兄弟会漏掉独立色条的同伴（#1159 评审）。"""
    out = [gid]
    target = artist.cb.mappable if isinstance(artist, ColorbarProxy) else artist
    colorbars = scale_colorbars(state, target)
    siblings = scale_siblings(state, target)
    for el in state.elements:
        other = el["artist"]
        if isinstance(other, ColorbarProxy):
            if other in colorbars:
                out.append(el["gid"])
        elif other is target or other in siblings:
            out.append(el["gid"])
    return list(dict.fromkeys(out))


def _cmap_original(state: FigState, artist, gid: str) -> dict | None:
    """**override 之前**那张色图的事实；没有 override 时是 `None`（字段不出现）。

    与 `_marker_original` 同一份数据源：`state.originals` 里 override 系统第一次应用前
    采下的那个 Colormap 对象，撤销时回灌的也是它。判据与 `_marker_original` **不同**：
    那边只认 `state.applied`（别名代采的不算），这边要认——色条与它的 mappable、以及
    共用 norm 的兄弟是一份色阶的几个 gid，用户从色条那边改的，mappable 与兄弟身上只有
    代采的记录、没有 applied；不认它们，「这块网格的脚本原样」就说不出来。认的办法是
    看**自己名下**（色条 = 它的 mappable）有没有那份记录（见下面的注释）。

    **只在原样的名字写不回它自己时才发**：白名单里的注册色图本来就在选项表
    里、选它写一条普通 override 即可；其余的（自定义的写不进 override——哪怕它
    顶着 `viridis` 的名字，写回去也是另一张图；注册了但没进白名单的换过之后就
    从选项表里消失了）没有这条事实就再也回不去——只剩「恢复到脚本」那个入口，
    而它在色图选择器里看不见。
    """
    # 「自己名下」那份原样：mappable 就是自己的 key；色条没有原样可采（它的 cmap 就是
    # mappable 的），对它来说是**它的 mappable** 那份——两条色条各挂一块共用 norm 的网格
    # 时，B 的原样要问 mesh_b，不能拿 A 那条 key 的（#474 评审）。
    own_gid = gid
    if isinstance(artist, ColorbarProxy):
        own_gid = next(
            (el["gid"] for el in state.elements if el["artist"] is artist.cb.mappable), gid
        )
    own = (own_gid, "cmap")
    # **判据是自己名下有没有被采过原样**：只有两条路会写下这份记录——自己被 override，
    # 或者一条**盖着自己**的色条广播在生效（别名组在广播动手之前代采，广播退场即清）。
    # 兄弟自己的窄 override 不会写它（那条 override 从没改过我），所以「只改了兄弟」
    # 时这里什么都不报——否则 A 的选择器会把 B 的原样当成 A 的「脚本原样」，点回去清的
    # 却是 B（#474 评审第五轮）。别名 gid 里至少一条真在 applied 是双重确认：代采记录
    # 必然伴随一条生效中的广播。
    if own not in state.originals:
        return None
    if not any((g, "cmap") in state.applied for g in _cmap_alias_gids(state, artist, gid)):
        return None
    try:
        facts = _cmap_facts(state.originals[own])
        return facts if _cmap_needs_facts(facts) else None
    except Exception:  # noqa: BLE001 — 说不出就是「不知道」，不能让清单构建挂掉
        return None


def _cmap_field(m, state: FigState, artist, gid: str) -> dict:
    """`cmap` 这条 enum 字段的唯一构造处（Collection / AxesImage / 色条共用）。

    `value` 是此刻色图的名字；`options` 只放**写得进 override 的名字**；
    `cmap_current` / `cmap_original` 是两条只读事实（形态见 `_cmap_facts`），
    白名单里的注册色图不发（前端有离线表），缺席 = 前端按名字查表。
    自定义色图**顶着白名单里的名字**时照发：`value` 会与选项表里的一格同名，
    前端只认事实里的 `custom`，不拿名字判。
    """
    cm = m.get_cmap()
    cname = str(cm.name)
    field = {
        "prop": "cmap",
        "type": "enum",
        "value": cname,
        "options": _cmap_options(cname),
        # 这条字段还收「自带色标的定义」（`colorscale.cmap_definition`）。原生适配器与老引擎不发，
        # 前端据此决定摆不摆目录里的数值配色与自建配色
        "accepts_definition": True,
        "group": "颜色映射",
    }
    facts = _cmap_facts(cm)
    if _cmap_needs_facts(facts):
        field["cmap_current"] = facts
    orig = _cmap_original(state, artist, gid)
    if orig is not None:
        field["cmap_original"] = orig
    return field


def _colormap_fields(m, state: FigState, gid: str, artist=None) -> list[dict]:
    """ScalarMappable（Collection / AxesImage 共用）的颜色映射字段。

    `norm` **刻意不开放**：换 norm 改的是「数据怎么被解释成颜色」，那是
    科学结论的一部分，不是排版。vmin/vmax 只是同一个 norm 的定义域，改它
    等价于脚本里写 `clim=`——仍在展示范畴里。

    `artist` 是登记在 `gid` 名下的那个对象（色条时是 ColorbarProxy，其余就是
    `m` 自己），别名反查用它。
    """
    vmin, vmax = m.get_clim()
    return color_scale_fields(
        vmin, vmax, _cmap_field(m, state, m if artist is None else artist, gid)
    )


def _linecoll_width_field(lw) -> dict:
    """线集合的线宽字段。单独成函数：页面 pt 字段的字面量要原样交出去（`test_page_pt_precision`），
    只读事实由调用方在外面加。"""
    return {
        "prop": "linewidth",
        "type": "number",
        "value": round(float(lw[0]), 2) if len(lw) else 1.0,
        "min": 0,
        "max": 8,
        "step": 0.1,
        "unit": "pt",
    }


def _linecoll_fields(coll) -> list[dict]:
    """线组（LineCollection）暴露的可编辑字段。

    **只有样式**。「几条线、落在哪」是脚本的数据，改它该回代码——与 3D 盒内
    属性、散点数据同一条产品边界。整组共用一套样式，单条线不可分别编辑
    （matplotlib 允许逐条上色，但那属于数据表达，不是界面旋钮）。

    `linestyle` 的显示值按**未缩放**规格反查成枚举名；认不出的自定义 dash
    显示成实线占位（与 Line2D 那条同一约定）。还原走的是
    `HANDLERS["linecoll","linestyle"]` 的 getter，存的是未缩放规格本身，
    与这里的显示值不是同一个东西——显示可以有损，还原不行。
    """
    import numpy as np  # noqa: PLC0415 — worker 侧有科学栈

    # `get_color()` 的形状**不统一**：`hlines` 出的 LineCollection 回二维
    # `[[r,g,b,a]]`，而 `eventplot` 出的 EventCollection 回一维 `[r,g,b,a]`
    # （实测，两个 matplotlib 版本都如此）。直接取 `colors[0]` 在后者身上
    # 拿到的是一个浮点数，`to_hex` 会把它变成一个毫无意义的颜色。
    colors = np.atleast_2d(coll.get_color())
    lw = coll.get_linewidths()
    return [
        _mark_mixed(
            {
                "prop": "color",
                "type": "color",
                "value": to_hex(colors[0]) if colors.size else NO_COLOR,
            },
            _rgba_differ(colors),
        ),
        _mark_mixed(_linecoll_width_field(lw), len(lw) > 1 and np.ptp(lw) > 0.005),
        {
            "prop": "linestyle",
            "type": "enum",
            "value": _linecoll_linestyle_name(coll),
            "options": ["-", "--", "-.", ":"],
        },
        *_alpha_field(coll),
        {"prop": "visible", "type": "bool", "value": bool(coll.get_visible())},
        layer_order_field(round(float(coll.get_zorder()), 1)),
    ]


def _bar_series_fields(grp) -> list[dict]:
    rects = grp.artists
    r0 = rects[0] if rects else None
    if r0 is None:
        return []
    lab = str(grp.container.get_label() or "") if grp.container is not None else ""
    horizontal = getattr(grp.container, "orientation", None) == "horizontal"
    shapes = getattr(r0, "_tavotto_bar_shapes", ())
    alphas = [1.0 if r.get_alpha() is None else round(float(r.get_alpha()), 2) for r in rects]
    fields = [
        {"prop": "label", "type": "text", "value": "" if lab.startswith("_") else lab},
        *bar_paint_fields(
            {
                "facecolor": _patch_face_hex(r0),
                "edgecolor": to_hex(r0.get_edgecolor()),
                "linewidth": r0.get_linewidth(),
            }
        ),
        _hatch_field(r0),
        *_hatch_style_fields(r0),
        *(
            [
                {
                    "prop": "bar_shape",
                    "type": "enum",
                    "value": r0.get_bar_shape(),
                    "options": list(shapes),
                }
            ]
            if shapes
            else []
        ),
        bar_width_field(r0.get_width()),
        *([bar_width_field(r0.get_height(), horizontal=True)] if horizontal else []),
        opacity_field(alphas[0]),
        {"prop": "visible", "type": "bool", "value": bool(r0.get_visible())},
        layer_order_field(round(float(r0.get_zorder()), 1)),
    ]
    # 整组的一行说的是全体柱：有一根不同就不能拿第一根冒充（单根柱另有自己的字段）
    differ = {
        "facecolor": _differ(_patch_face_hex(r) for r in rects),
        "edgecolor": _differ(to_hex(r.get_edgecolor()) for r in rects),
        "linewidth": _differ(round(float(r.get_linewidth()), 2) for r in rects),
        "alpha": _differ(alphas),
        "visible": _differ(bool(r.get_visible()) for r in rects),
    }
    for f in fields:
        _mark_mixed(f, differ.get(f["prop"]))
    return fields


def _script_bar_colors(grp, gid: str, state: FigState) -> list:
    """每根柱**脚本原样**的面色：改过的取 `state.originals` 里那一份，没改过的读实况。"""
    out = []
    for k, rect in enumerate(grp.artists):
        face = state.originals.get((f"{gid}.bar_{k}", "facecolor"))
        if face is None:
            face = script_patch_face(rect)
        color = getattr(face, "original", face)
        out.append(mpl.rcParams["patch.facecolor"] if color is None else color)
    return out


def _bar_fields(rect) -> list[dict]:
    return [
        *bar_paint_fields(
            {
                "facecolor": _patch_face_hex(rect),
                "edgecolor": to_hex(rect.get_edgecolor()),
                "linewidth": rect.get_linewidth(),
            }
        ),
        _hatch_field(rect),
        *_hatch_style_fields(rect),
        opacity_field(1.0 if rect.get_alpha() is None else round(float(rect.get_alpha()), 2)),
        {"prop": "visible", "type": "bool", "value": bool(rect.get_visible())},
    ]


def _first_color(color):
    """线组的颜色是一列：取第一条的。"""
    if (
        hasattr(color, "__len__")
        and not isinstance(color, str)
        and len(color)
        and not isinstance(color[0], (int, float))
    ):
        return color[0]
    return color


def _series_parts(grp) -> list:
    """系列在图上画出来的全部部分（选中框 / 命中几何 / 裁剪框的输入）。

    补画的线帽只在绘制时存在、不在 `members()` 里（改样式与还原不经过它们），但它们看得见，就得点得中。
    """
    if grp.kind == "bar_series":
        return grp.artists
    if grp.kind == "errorbar" and not grp.artists["caps"] and grp.container is not None:
        members = grp.members()
        at = len(members) - len(grp.artists["bars"])  # 与 `members()` 同序：线、线帽、竖线
        return members[:at] + errorbar_drawn_caps(grp.container) + members[at:]
    return grp.members()


def _errorbar_drawn_color(grp):
    """误差线画出来的颜色；没有误差线成员 = None。

    横帽是 marker，画出来的是 marker 边色，它的 `color` 是没人看得见的循环色（黑误差线会报成蓝色）
    ——写入端早就这么分（`overrides._eb_color_handler`）。"""
    bars, caps = grp.artists["bars"], grp.artists["caps"]
    if bars and len(bars[0].get_color()):
        return _first_color(bars[0].get_color())
    return caps[0].get_markeredgecolor() if caps else None


def _errorbar_cap_field_list(grp) -> list[dict]:
    """端帽两项：脚本画了线帽读线帽；没画但能补画的给长度（补画出来后才给线宽）；画不了的一项都不给。"""
    caps = grp.artists["caps"]
    if caps:
        return errorbar_cap_fields(caps[0].get_markersize(), caps[0].get_markeredgewidth())
    if not errorbar_can_draw_caps(grp):
        return []
    drawn = errorbar_drawn_caps(grp.container)
    if not drawn:
        return errorbar_cap_fields(0.0, None)
    return errorbar_cap_fields(drawn[0].get_markersize(), drawn[0].get_markeredgewidth())


def _errorbar_fields(grp) -> list[dict]:
    line = grp.artists.get("line")
    caps = grp.artists["caps"]
    probe = line if line is not None else (caps[0] if caps else None)
    if probe is None and grp.artists["bars"]:
        probe = grp.artists["bars"][0]
    if probe is None:
        return []
    drawn = _errorbar_drawn_color(grp)
    color = (
        _first_color(line.get_color()) if line is not None else ("none" if drawn is None else drawn)
    )
    stroke = next(iter(errorbar_linewidth_members(grp)), probe)
    lw = stroke.get_linewidth()
    if hasattr(lw, "__len__"):
        lw = lw[0] if len(lw) else 1.0
    color_field, *stroke_fields = errorbar_stroke_fields(to_hex(color), lw)
    return [
        color_field,
        # 带数据线的：`color` 是整条（报线色），误差线自己的颜色另给一条
        *([errorbar_ecolor_field(to_hex(drawn))] if line is not None and drawn is not None else []),
        *stroke_fields,
        *_errorbar_cap_field_list(grp),
        opacity_field(1.0 if probe.get_alpha() is None else round(float(probe.get_alpha()), 2)),
        visibility_field(bool(probe.get_visible())),
    ]


def _cmap_options(current: str) -> list[str]:
    """`cmap` 的可选项：白名单，外加当前这个名字——**仅当它写得进 override**。

    注册过、只是没进白名单的（`Blues` / `RdYlGn`…）留着：选项表里没有自己的
    当前值，换走之后就回不来。**没注册的不放**（`ListedColormap([...])` 那个
    matplotlib 给的默认名）：`set_cmap(name)` 当场 ValueError，把它摆在选项表里
    等于摆一个点了就报「应用失败」的按钮；它由 `cmap_current` 事实描述。
    这里只问名字写不写得进去：自定义色图顶着注册过的名字时那个名字仍在表里
    ——选它是「换成真正的那张」，合法。
    """
    import matplotlib  # noqa: PLC0415 — worker 侧有科学栈

    listed = current not in CMAPS and current in matplotlib.colormaps
    return ([current] if listed else []) + CMAPS


def _arrowpatch_fields(a) -> list[dict]:
    """图内箭头（FancyArrowPatch）：样式 / 颜色 / 线宽 / 帽大小 / 线型 /
    透明度 / 显隐。独立箭头（脚本 add_patch 的）另有端点可在画布上直接拖动
    （manifest 的 arrow_endpoints + endpoints_frac override），纯箭头注释
    （`annotate("", …)`）同样可拖——写的是注释的两个锚点；有字的注释只放样式
    （拖字就是挪箭尾）。"""
    alpha = a.get_alpha()
    style = _arrowstyle_name(a)
    style_opts = ([style] if style not in _ARROWSTYLES else []) + _ARROWSTYLES
    return [
        {"prop": "arrowstyle", "type": "enum", "value": style, "options": style_opts},
        {"prop": "color", "type": "color", "value": to_hex(a.get_edgecolor())},
        {
            "prop": "linewidth",
            "type": "number",
            "value": round(float(a.get_linewidth()), 2),
            "min": 0.1,
            "max": 6,
            "step": 0.05,
            "unit": "pt",
        },
        {
            "prop": "mutation_scale",
            "type": "number",
            "value": round(float(a.get_mutation_scale()), 2),
            "min": 1,
            "max": 40,
            "step": 0.5,
            "unit": "pt",
        },
        {
            "prop": "linestyle",
            "type": "enum",
            "value": _linestyle_name(a),
            "options": ["-", "--", "-.", ":"],
        },
        {
            "prop": "alpha",
            "type": "number",
            "value": 1.0 if alpha is None else round(float(alpha), 2),
            "min": 0,
            "max": 1,
            "step": 0.05,
        },
        layer_order_field(round(float(a.get_zorder()), 1)),
        {"prop": "visible", "type": "bool", "value": bool(a.get_visible())},
    ]


def _patch_face_hex(pt) -> str:
    """Patch 族 `facecolor` 字段的取值 = **填充会画出来的颜色**，不受 `fill` 开关影响。

    `Patch.set_fill(False)` 把 `_facecolor` 的 alpha 清零、RGB 留着；`to_hex` 见到 alpha 0
    报 `"none"`（#427）。但 `fill` 是这一组的开关，从属字段关着开关时值要留着——与
    `bbox_visible` 下的 `bbox_facecolor` 同一模型（界面上 `visibleWhen: FILLED` 收起它，
    开关一开就是这个色）。所以关着时按 matplotlib 自己的规则重算：`_original_facecolor`
    （None = `rcParams['patch.facecolor']`）配 artist 的 alpha。颜色本身是 `'none'` 时
    照样报 `"none"`——那是「没有颜色」，不是「开关关着」。
    """
    if pt.get_fill():
        return to_hex(pt.get_facecolor())
    orig = getattr(pt, "_original_facecolor", None)
    if orig is None:
        orig = mpl.rcParams["patch.facecolor"]
    try:
        return to_hex(mcolors.to_rgba(orig, pt.get_alpha()))
    except (ValueError, TypeError):
        return to_hex(pt.get_facecolor())


def _patch_fields(pt) -> list[dict]:
    """Patch family 的形状：`ax.fill()` 的 Polygon、手搓的 PathPatch、pie 的
    Wedge、axhspan 的 Rectangle、Circle / Ellipse / Arc / FancyBboxPatch /
    StepPatch，以及用户自己继承出来的子类——这些 getter 全在 `Patch` 基类上。

    独立矩形 / 圆角框按能力出 size_frac，柱不走这里。其它形状只给样式；选中 /
    命中仍靠 manifest 的 geometry，缩放另外用未裁剪的 shape_bounds。
    """
    alpha = pt.get_alpha()
    fields: list[dict] = [
        # `facecolor` 与 `fill` 对**整族**都成立，`Arc` 也不例外。
        #
        # 这里一度有过一道 `patch_can_fill()`，按 `isinstance(pt, Arc)` 把这
        # 两条藏起来，理由是「Arc 画不出面」。**那条实测不成立**：它当初量的
        # 是 `set_facecolor("red")` 单独一句（红色像素 0），而 `Arc.__init__`
        # 把 `fill` 钉成 False——同一句话在 `Circle(fill=False)` 上也是 0 个
        # 红像素。`Arc.draw()` 在弧的屏幕尺寸小于 `inv_error`
        # （= 0.5/1.89818e-6 ≈ 263410 px，任何现实图幅都远远够不着）时
        # `return Patch.draw(self, renderer)`，填充照走公共那条：实测
        # `set_fill(True)` 之后红色像素 6081（Circle 6700），Agg / PDF / SVG
        # 三个后端的产物**都随 fill 开关而不同**（SVG 上是
        # `fill: none` ↔ `fill: #ff0000`）。
        #
        # 于是那道闸把一个真能用的属性藏了起来——与「宣称了却改不动」是同一
        # 个不诚实，只是方向相反。判据要按运行时实况来，而这条实况是
        # 「fill 关着时 facecolor 不显形」，那对**每个** Patch 都成立，是
        # `fill` 这个开关的定义，不是某个类的例外。
        {"prop": "facecolor", "type": "color", "value": _patch_face_hex(pt)},
        {"prop": "fill", "type": "bool", "value": bool(pt.get_fill())},
    ]
    fields += [
        {"prop": "edgecolor", "type": "color", "value": to_hex(pt.get_edgecolor())},
        {
            "prop": "linewidth",
            "type": "number",
            "value": round(float(pt.get_linewidth()), 2),
            "min": 0,
            "max": 8,
            "step": 0.1,
            "unit": "pt",
        },
        {
            "prop": "linestyle",
            "type": "enum",
            "value": _linestyle_name(pt),
            "options": ["-", "--", "-.", ":"],
        },
        _hatch_field(pt),
        *_hatch_style_fields(pt),
        {
            "prop": "alpha",
            "type": "number",
            "value": 1.0 if alpha is None else round(float(alpha), 2),
            "min": 0,
            "max": 1,
            "step": 0.05,
        },
        {"prop": "visible", "type": "bool", "value": bool(pt.get_visible())},
        layer_order_field(round(float(pt.get_zorder()), 1)),
    ]
    resize = patch_resize_geometry(pt)
    if resize is not None:
        # 控件取值消掉仅由平移引入的浮点减法尾差；手柄的 shape_bounds 保留完整几何精度。
        fields.append(
            {"prop": "size_frac", "type": "pair", "value": [round(v, 12) for v in resize[0][2:]]}
        )
    return fields


#: 界面上想优先给出的插值档位（从粗到细）。**这是排序偏好，不是有效值表**
#: ——有效值一律问 matplotlib 要，见 `_interpolation_options`。
_INTERP_PREFERRED = ("auto", "antialiased", "nearest", "bilinear", "bicubic", "lanczos", "none")

#: 同义档位：列在一起会让其中一个看起来「点了没反应」。键在时把值去掉。
#: `auto` 是 3.9 给 `antialiased` 起的新名字，两者**逐像素相同**（实测
#: 512×512 缩到 2 英寸：auto → antialiased 变化 0 像素，auto → nearest 是
#: 23409）。3.8 上只有 `antialiased`，那时它自己留下。
_INTERP_ALIASES = {"auto": "antialiased"}


def _interpolation_options(current: str) -> list[str]:
    """插值档位的选项表——**有效值问 matplotlib 要，不在这里写死**。

    这条枚举是**开集，而且随版本变**：`"auto"` 是 3.9 才加进去的，
    matplotlib **3.8.4（我们的最低支持运行时）上根本不存在**。写死一张表的
    后果是：在 3.8 上界面照样把 `auto` 列出来，用户一点，`set_interpolation`
    抛 `ValueError` → 收成一条 warning → 而**一条 warning 就阻断写回**，
    提示还与真实原因毫不相干。这个缺口是 CompatBench 的最低运行时那一档
    加进不变式扫描之后当场逮到的。

    `matplotlib.image._interpd_` 是那张表的**唯一权威**——`set_interpolation`
    校验用的就是它（3.8 有 19 项、3.10/3.11 有 20 项，差的正是 `auto`）。
    私有名，所以取不到时退回「只给当前值」：少几个档位是能用的界面，
    多一个不存在的档位是一个点了就报错、还把写回堵死的界面。
    """
    try:
        from matplotlib.image import _interpd_  # noqa: PLC0415, SLF001

        valid = set(_interpd_)
    except Exception:  # noqa: BLE001
        valid = set()
    opts = [o for o in _INTERP_PREFERRED if o in valid]
    for keep, drop in _INTERP_ALIASES.items():
        if keep in opts and drop in opts and drop != current:
            opts.remove(drop)
    if not opts:
        opts = [current]
    if current not in opts:
        opts = [current] + opts
    return opts


def _image_fields(im, state: FigState, gid: str) -> list[dict]:
    arr = im.get_array()
    mappable = arr is not None and getattr(arr, "ndim", 0) == 2
    fields = []
    # 单色渐变位图（imshow 渐变 + 裁剪路径的「形状渐变填充」画法）：
    # 基色可整体替换，渐变形状与透明度原样保留。不是这种图就不出字段。
    grad = None if mappable else gradient_base_hex(im)
    if grad is not None:
        fields.append(
            {"prop": "gradient_color", "type": "color", "value": grad, "group": "渐变填充"}
        )
    if mappable:
        # 与 Collection 共用同一份「颜色映射」字段：AxesImage 与 Collection 在
        # matplotlib 里同属 ColorizingArtist，cmap/clim 的语义逐字相同
        fields += _colormap_fields(im, state, gid)
    interp = str(im.get_interpolation())
    i_opts = _interpolation_options(interp)
    fields += [
        {"prop": "interpolation", "type": "enum", "value": interp, "options": i_opts},
        *_alpha_field(im),
        {
            "prop": "origin",
            "type": "enum",
            "value": str(im.origin),
            "options": ["upper", "lower"],
            "group": "高级",
        },
        layer_order_field(round(float(im.get_zorder()), 1)),
        {"prop": "visible", "type": "bool", "value": bool(im.get_visible())},
    ]
    return fields


def _colorbar_fields(p, state: FigState, gid: str) -> list[dict]:
    cb = p.cb
    vmin, vmax = cb.mappable.get_clim()
    span = abs(float(vmax) - float(vmin)) if vmin is not None and vmax is not None else 1.0
    step = max(span / 100.0, 1e-6)
    return [
        {"prop": "label", "type": "text", "value": _cb_axis(p).label.get_text()},
        # 方向：就地结构改造（长短轴互换 + 重画色带 + 刻度换轴），实现见
        # overrides._cb_reorient。`fig.axes` 顺序不动，所以 gid / 撤销 / 写回照旧。
        #
        # **多宿主色条不宣称这条能力**（1.0 的 guard，issue #69）：
        # `_cb_target_rect()` 反解新矩形时只拿得到 `cb.mappable.axes`，也就是
        # **第一个**宿主。`fig.colorbar(im, ax=[a1, a2])` 的色条视觉上横跨两图，
        # 翻转之后会被缩到一图宽——实测 3.10.8 / 3.11.1：
        #
        #     a1 的 x 跨度  (0.125, 0.407)
        #     a2 的 x 跨度  (0.463, 0.745)
        #     翻转后        x0=0.125  宽 0.282     ← 只跨 a1
        #     应当          x0=0.125  宽 0.620
        #
        # **宁可少开放一个，不可开放了却画错**：一个「点了就把图排版弄坏」的
        # 控件比一个不存在的控件糟糕得多，而用户没有理由预料到它会这样。
        # 真修法要把宿主从一个 axes 改成一组、`_cb_place` / `_cb_target_rect` /
        # `axes_follow` 三处按并集算——那是落位模型的改动，1.0 稳定期不做。
        *colorbar_layout_fields(
            str(getattr(cb, "orientation", "vertical")) if colorbar_host_count(cb) == 1 else None,
            str(getattr(cb, "extend", "neither")),
        ),
        # 色图这三条要与**它的 mappable** 同一个判据开闸。色条与 mappable 是
        # 同一份状态的两个 gid（见 ALIAS_GROUPS），所以「此刻映射还在不在」
        # 也只能有一处答案——`color_mapping_is_live`。
        #
        # 少了这道闸的样子（实测，映射的 LineCollection + 它的色条）：用户给
        # 线组设过 `edgecolor` 之后，集合那侧的 cmap 正确地不再宣称，色条这侧
        # 却还在。这时改色条的色标——
        #
        #     正常时      线组区域变 14820 像素，色条区域变 2301（两者同步）
        #     设过边色后  线组区域变 **0** 像素，色条区域变 2301（**脱节**）
        #
        # 色条自己换了颜色、图上的线一根没动。这比「什么都不发生」更坏：它给
        # 了明确的「生效了」信号，而**色标与数据的对应关系已经断了**——在
        # 科学图表里这是最不能接受的一种错。
        #
        # 刻意**不**反过来禁掉线组的 `edgecolor`：那个能力是真的（给映射线组
        # 定个固定颜色是正当需求），藏起一个能用的属性正是 `Arc` 那次的教训。
        # 撤掉边色 override，这三条自己就回来了。
        *(
            [
                _cmap_field(cb.mappable, state, p, gid),
                {
                    "prop": "vmin",
                    "type": "number",
                    "value": None if vmin is None else round(float(vmin), 4),
                    "step": round(step, 4),
                    "group": "颜色映射",
                },
                {
                    "prop": "vmax",
                    "type": "number",
                    "value": None if vmax is None else round(float(vmax), 4),
                    "step": round(step, 4),
                    "group": "颜色映射",
                },
            ]
            if colorbar_mapping_is_live(cb)
            else []
        ),
        *colorbar_tick_fields(_cb_tick_fontsize(p), to_hex(_cb_tick_color(p))),
        *colorbar_outline_fields(
            cb.outline.get_visible(), cb.outline.get_linewidth(), to_hex(cb.outline.get_edgecolor())
        ),
        {"prop": "visible", "type": "bool", "value": bool(cb.ax.get_visible())},
    ]


def _legend_fields(leg) -> list[dict]:
    # 图例级字号报 matplotlib 的 `_fontsize`（原生语义，ADR 0034 2026-09-25 修订）：盒按它排、
    # 写 `fontsize` 改的也是它。不报第一条文字的字号——那条单独设过字号（脚本或
    # `texts_0.fontsize`）时，拖角缩放会从错的基准乘倍数（7 pt 的图例首条 13 pt，×1.5 写成
    # 19.5）。单条文字各有自己的 `fontsize` 字段，预检的最小字号逐条查它们。
    size = float(getattr(leg, "_fontsize", 0) or 0)
    frame = leg.get_frame()
    loc_name = _legend_loc_name(leg)
    loc_opts = (["custom"] if loc_name == "custom" else []) + _LEGEND_LOCS
    anchor, anchor_reason = legend_anchor_state(leg)
    fields = [
        {"prop": "loc", "type": "enum", "value": loc_name, "options": loc_opts},
        {
            "prop": "fontsize",
            "type": "number",
            "value": round(size, 2) if size > 0 else 8,
            "min": 3,
            "max": 200,
            "step": 0.5,
            "unit": "pt",
        },
        {"prop": "frameon", "type": "bool", "value": bool(leg.get_frame_on())},
        {"prop": "visible", "type": "bool", "value": bool(leg.get_visible())},
        {"prop": "title", "type": "text", "value": leg.get_title().get_text(), "group": "样式"},
        {
            "prop": "title_fontsize",
            "type": "number",
            "value": round(float(leg.get_title().get_fontsize()), 2),
            "min": 3,
            "max": 200,
            "step": 0.5,
            "unit": "pt",
            "group": "样式",
        },
        {
            "prop": "facecolor",
            "type": "color",
            "value": to_hex(frame.get_facecolor()),
            "group": "样式",
        },
        {
            "prop": "framealpha",
            "type": "number",
            "value": 1.0 if frame.get_alpha() is None else round(float(frame.get_alpha()), 2),
            "min": 0,
            "max": 1,
            "step": 0.05,
            "group": "样式",
        },
        {
            "prop": "edgecolor",
            "type": "color",
            "value": to_hex(frame.get_edgecolor()),
            "group": "样式",
        },
        # options[value[k]] gives the original label now displayed at position k.
        legend_entry_order_field(_legend_entry_order(leg), _legend_entry_labels(leg)),
        legend_columns_field(int(getattr(leg, "_ncols", 1))),
        *legend_spacing_fields({prop: getattr(leg, prop) for prop in LEGEND_SPACING_LIMITS}),
        {
            "prop": "frame_linewidth",
            "type": "number",
            "value": round(float(frame.get_linewidth()), 2),
            "min": 0,
            "max": 4,
            "step": 0.1,
            "unit": "pt",
            "group": "样式",
        },
        {
            "prop": "frame_rounded",
            "type": "bool",
            "value": bool(_frame_rounded(leg)),
            "group": "样式",
        },
    ]
    if anchor_reason is None:
        # 外侧锚点（ADR 0034 的 2026-09-07 修订）：父容器分数坐标里的一个点，
        # `None` = 没有锚框（图例在子图内侧）。**紧跟着 loc**——界面上它们是
        # 同一个控件的两半（内 / 外两带），不是两条独立字段。
        # 表达不出来的锚框（4 元组 / 非父容器变换）不发这条字段，改发一条
        # `unsupported_props`（见 `build_manifest`）——照实说「这里改不了」，
        # 而不是把它显示成「没有锚点」。
        fields.insert(
            1,
            {
                "prop": "loc_anchor",
                "type": "pair",
                "value": anchor,
                "min": -1.0,
                "max": 2.0,
                "step": 0.01,
            },
        )
    return fields


def _legend_entry_labels(leg) -> list[str]:
    """条目文字按**原始序**（隐藏中的项也在：它的 Text 对象还在模型里）。"""
    model = legend_entries(leg)
    if model is None:
        return [t.get_text() for t in leg.get_texts()]
    return [t.get_text() for t in model.texts]


def _legend_entry_fields(t, state: FigState, gid: str) -> list[dict]:
    """图例项的条目那半：绑定 / 示意线样式 / 隐藏。

    示意线支持哪几条按它的 artist 类型给（`legend_handle_props`）：曲线的示意
    线是 Line2D，五条全有；柱 / 填充 / 散点的示意线只有颜色（映射散点连颜色
    都没有——色图在管）。没有源的项不发 `binding`——界面据此显示「未关联
    图中对象」，不摆一个假开关。
    """
    leg, j = t._mm_legend_entry  # noqa: SLF001
    model = legend_entries(leg)
    if model is None:
        return []
    h = model.handle_of(j)
    fields: list[dict] = []
    binding = model.effective_binding(j)
    if binding is not None:
        fields.append(
            {
                "prop": "binding",
                "type": "enum",
                "value": binding,
                "options": list(LEGEND_BINDINGS),
                "group": "图例项",
            }
        )
    # 脚本自己画的整格（色带等）没有「那一条」示意线的样式可改；整格同一种颜色的仍给颜色，
    # 改色落到整格每个 artist 上（legendmodel._entry_handle_write）。本来跟随源、被断开的格子
    # （误差棒）照旧按示意线类型给——改之前给了，改完不能消失
    if model.is_script_drawn(j):
        props = ("handle_color",) if model.frozen_color_uniform(j) else ()
    else:
        props = legend_handle_props(h)
    if "handle_color" in props:
        fields.append(
            {
                "prop": "handle_color",
                "type": "color",
                # 整格同色的定格项取整格唯一的可见颜色（第一个 artist 可能只有描边、面是透明的）
                "value": to_hex(
                    model.cell_color(j) if model.cell_color(j) is not None else _handle_color_of(h)
                ),
                "group": "图例项",
                **(_line_only(h, matching=True) if isinstance(h, Line2D) else {}),
            }
        )
    if "handle_linestyle" in props:
        ls = _linestyle_name(h)
        opts = ["-", "--", ":", "-."]
        fields.append(
            {
                "prop": "handle_linestyle",
                "type": "enum",
                "value": ls,
                "options": opts if ls in opts else [ls] + opts,
                "group": "图例项",
            }
        )
    if "handle_linewidth" in props:
        fields.append(
            {
                "prop": "handle_linewidth",
                "type": "number",
                "value": round(float(h.get_linewidth()), 2),
                "min": 0.1,
                "max": 8,
                "step": 0.1,
                "unit": "pt",
                "group": "图例项",
            }
        )
    if "handle_marker" in props:
        marker = str(h.get_marker())
        m_opts = list(_LEGEND_HANDLE_MARKER_OPTS)
        if marker not in m_opts:
            m_opts = [marker] + m_opts
        fields.append(
            _marker_field(
                "handle_marker",
                marker,
                m_opts,
                _marker_shape_of_line(h),
                # 脚本原样：`handle_marker` 的 getter 存的是 `h.get_marker()`
                _marker_original(
                    state,
                    gid,
                    "handle_marker",
                    lambda o: _marker_shape_of_spec(o, h.get_fillstyle()),
                ),
                group="图例项",
            )
        )
    if "handle_markersize" in props:
        fields.append(
            {
                "prop": "handle_markersize",
                "type": "number",
                "value": round(float(h.get_markersize()), 2),
                "min": 0,
                "max": 20,
                "step": 0.5,
                "unit": "pt",
                "group": "图例项",
            }
        )
    fields.append({"prop": "visible", "type": "bool", "value": j not in model.hidden})
    return fields


def _legend_entry_info(t) -> dict | None:
    """图例项的**身份**（不是可编辑字段）：原始序号、源对象的 gid、脚本原样的
    绑定。界面拿 `source_gid` 做「查看源对象」与「恢复跟随」，不显示 gid 本身。
    """
    entry = getattr(t, "_mm_legend_entry", None)
    if entry is None:
        return None
    model = legend_entries(entry[0])
    if model is None:
        return None
    j = entry[1]
    info: dict = {"index": j}
    if model.source_gids[j] is not None:
        info["source_gid"] = model.source_gids[j]
        info["binding_default"] = model.default_binding[j]
    return info


def _entry_is_hidden(t) -> bool:
    entry = getattr(t, "_mm_legend_entry", None)
    if entry is None:
        return False
    model = legend_entries(entry[0])
    return model is not None and entry[1] in model.hidden


def _handle_color_of(h):
    if isinstance(h, Line2D):
        return h.get_color()
    if isinstance(h, Patch):
        return patch_ink(h)
    if isinstance(h, LineCollection):
        c = h.get_color()
        return c[0] if len(c) else "#000000"
    fc = h.get_facecolor()
    return fc[0] if len(fc) else NO_COLOR  # 空心示意没有填充，不是黑色


def _tick_family_field(ts: TickSet) -> dict:
    """刻度组的 `fontfamily`：与 `_text_fields` 同一套取值 / 选项 / 不可用标记。

    读的是第一条画着字的标签（整条轴由 `tick_params` 统一设，各条不会分岔）；
    一条标签都没有时按 rcParams 的族链算——那正是下一条新建标签会拿到的。
    """
    fam = ts._first(
        lambda t: (t.get_fontfamily() or ["serif"])[0],
        str((list(mpl.rcParams["font.family"]) or ["serif"])[0]),
    )
    fam_opts = _family_options()
    fam_missing: list[str] = []
    if fam not in fam_opts:
        # 与 `_text_fields` 同一条判据：不可用 = **这个运行时画不出**（`font_installed`），不是
        # 「不在首选项里」。刻度设了一个装了的非首选字体时，从前这里把它标成「未安装」，属性页与
        # 设置 › 样式页都对着画得好好的刻度亮 warning（Codex #703）
        fam_opts = [fam] + fam_opts
        if not _font_installed(fam):
            fam_missing = [fam]
    return {
        "prop": "fontfamily",
        "type": "enum",
        "font_fallback_selection": all(
            not t.get_usetex() and t.get_fontproperties().get_file() is None for t in ts.labels
        )
        and not mpl.rcParams["text.usetex"],
        "value": str(fam),
        "options": fam_opts,
        **({"options_unavailable": fam_missing} if fam_missing else {}),
        **_family_faces_attr(),
    }


def _tick_fields(ts: TickSet) -> list[dict]:
    """刻度组的字段表，外加「成员取值不同」这条只读事实。

    分成两层：页面 pt 字段的字面量要在构造处原样交出去（`test_page_pt_precision`），
    只读事实在这一层加。"""
    fields = _tick_field_list(ts)
    # 整组刻度文字的一行说的是全体：有一个不同就标 `mixed`，不拿第一个冒充
    labels = ts.labels
    differ = {
        "fontsize": lambda t: round(float(t.get_fontsize()), 2),
        "fontfamily": lambda t: tuple(t.get_fontfamily() or ()),
        "weight": lambda t: str(t.get_fontweight()),
        "style": lambda t: str(t.get_fontstyle()),
        "color": lambda t: to_hex(t.get_color()),
    }
    for f in fields:
        read = differ.get(f["prop"])
        if read is not None:
            _mark_mixed(f, _differ(read(t) for t in labels))
        if f["prop"] == "fontsize" and (multiplier := _multiplier_pt(ts)) not in (None, f["value"]):
            f["multiplier_pt"] = multiplier  # 只读：改这个字号会把它一起改成同一个数
    return fields


def _multiplier_pt(ts: TickSet) -> float | None:
    """轴端「×10⁴」那条字画着时的字号；没画就是 None。"""
    text = getattr(ts.ax, ts.which + "axis").offsetText
    if not text.get_visible() or not text.get_text():
        return None
    return round(float(text.get_fontsize()), 2)


def _tick_field_list(ts: TickSet) -> list[dict]:
    t0 = _tick0(ts)
    is3d = getattr(ts.ax, "name", "") == "3d"
    axis = getattr(ts.ax, ts.which + "axis")
    line = getattr(axis, "_tavotto_projected_line", None)
    fields = [
        {
            "prop": "fontsize",
            "type": "number",
            "value": round(float(ts.font_value(Text.get_fontsize)), 2),
            "min": 3,
            "max": 200,
            "step": 0.5,
            "unit": "pt",
        },
        # 刻度文字的字体族（2026-09-13）。没有它的话「整图换成 Times」这句话
        # 在刻度上落不下去，而规范预检读的是 manifest 的 `fontfamily` 字段——
        # 字段缺席 = 刻度字体既改不了也查不到，导出的 PDF 里刻度仍是旧字体。
        _tick_family_field(ts),
        {
            "prop": "weight",
            "type": "enum",
            "value": str(ts.font_value(Text.get_fontweight)),
            "options": ["normal", "bold"],
        },
        {
            "prop": "style",
            "type": "enum",
            "value": str(ts.font_value(Text.get_fontstyle)),
            "options": ["normal", "italic"],
        },
        {
            "prop": "color",
            "type": "color",
            "value": to_hex(ts.font_value(Text.get_color)),
        },
        {
            "prop": "rotation",
            "type": "number",
            "value": round(float(ts.rotation()), 1),
            "min": -90,
            "max": 90,
            "step": 5,
            "unit": "°",
        },
        visibility_field(bool(ts._first(lambda t: t.get_visible(), True))),
        {
            "prop": "direction",
            "type": "enum",
            "value": str(getattr(t0, "_tickdir", "out")),
            "options": ["out", "in", "inout"],
            "group": "刻度线",
        },
        {
            "prop": "length",
            "type": "number",
            "value": round(float(getattr(t0, "_size", 3.5)), 2),
            "min": 0,
            "max": 20,
            "step": 0.5,
            "unit": "pt",
            "group": "刻度线",
        },
        # 刻度是 marker，线宽落在 markeredgewidth 上（get_linewidth 读到的是
        # lines.linewidth，改了也不会变）
        {
            "prop": "width",
            "type": "number",
            "value": round(float(t0.tick1line.get_markeredgewidth()), 2) if t0 is not None else 0.8,
            "min": 0.1,
            "max": 10,
            "step": 0.1,
            "unit": "pt",
            "group": "刻度线",
        },
        # 次刻度的长度 / 线宽单列（主刻度那两条只动主刻度）。次刻度没开时
        # 也出：值读的是轴上 `_minor_tick_kw` / rcParams 那份「开了会是多少」，
        # 用户先设长度再开次刻度与反过来结果一样
        {
            "prop": "minor_length",
            "type": "number",
            "value": round(_minor_tick_prop(ts, "size", "size", 2.0), 2),
            "min": 0,
            "max": 20,
            "step": 0.5,
            "unit": "pt",
            "group": "刻度线",
        },
        {
            "prop": "minor_width",
            "type": "number",
            "value": round(_minor_tick_prop(ts, "width", "width", 0.6), 2),
            "min": 0.1,
            "max": 10,
            "step": 0.1,
            "unit": "pt",
            "group": "刻度线",
        },
        # 数值格式（主刻度 Formatter）。"auto" = 回到脚本原样，不是「换成
        # ScalarFormatter」——对数轴上后者会把 10³ 写成 1000
        {
            "prop": "format",
            "type": "enum",
            "value": tick_format_name(ts.ax, ts.which),
            "options": list(_TICK_FORMATS),
            "group": "刻度线",
        },
        # ---- 刻度定位（Locator）：几个刻度、落在哪 ----
        {
            "prop": "major_mode",
            "type": "enum",
            "value": tick_major_mode(ts.ax, ts.which),
            "options": ["auto", "step", "fixed"],
            "group": "刻度定位",
        },
        {
            "prop": "major_step",
            "type": "number",
            "value": tick_major_step(ts.ax, ts.which),
            "min": 0,
            "step": 0.1,
            "group": "刻度定位",
        },
        {
            "prop": "major_values",
            "type": "number_list",
            "value": tick_major_values(ts.ax, ts.which),
            "group": "刻度定位",
        },
        {
            "prop": "minor_visible",
            "type": "bool",
            "value": tick_minor_visible(ts.ax, ts.which),
            "group": "刻度定位",
        },
        {
            "prop": "minor_mode",
            "type": "enum",
            "value": tick_minor_mode(ts.ax, ts.which),
            "options": ["auto", "step"],
            "group": "刻度定位",
        },
        {
            "prop": "minor_step",
            "type": "number",
            "value": tick_minor_step(ts.ax, ts.which),
            "min": 0,
            "step": 0.1,
            "group": "刻度定位",
        },
        # 次刻度默认不标数字（"none"）；"auto" 与主刻度一样是「脚本原样」
        {
            "prop": "minor_format",
            "type": "enum",
            "value": tick_minor_format(ts.ax, ts.which),
            "options": list(_TICK_MINOR_FORMATS),
            "group": "刻度定位",
        },
    ]
    if line is not None:
        fields.extend(_axis_line_fields(line))
    if hasattr(axis, "_tavotto_tick_background_visible"):
        fields.append(
            {
                "prop": "bbox_visible",
                "type": "bool",
                "value": axis._tavotto_tick_background_visible,
                "group": "背景",
            }
        )
    if is3d:
        # mplot3d 的刻度朝向由投影决定；label 显隐的 tick_params 键也不含 z；
        # 次刻度的长度 / 线宽会被 axis3d.draw 每帧用 _axinfo 盖回去，不出
        fields = [
            f
            for f in fields
            if f["prop"] not in ("direction", "visible", "minor_length", "minor_width")
        ]
    else:
        fields.extend(
            {
                "prop": prop,
                "type": "color",
                "value": to_hex(tick_mark_color(ts, level)),
                "group": "刻度线",
            }
            for level, prop in (("major", "mark_color"), ("minor", "minor_mark_color"))
        )
    return fields


#: 四条直角边框 → 拥有它的轴与 tick line 序号（line 1 = 下/左，line 2 = 上/右）
_SPINE_AXIS = {"bottom": ("x", 1), "top": ("x", 2), "left": ("y", 1), "right": ("y", 2)}


def spine_geometry(ax, W: float, H: float, paint_ranks: dict | None = None) -> dict | None:
    """四条边框**画出来的那条线**的两端（figure 分数、y 向下），供前端建立
    「边框内侧 / 外侧」的语义命中区（Prompt 16）。

    只有直角坐标轴才有：极坐标的边框是圆弧（`polar` / `start` / `end` /
    `inner`），3D 轴的四条 `spines` 只是占位、真正的轴线在投影里——两种都
    回 None，前端据此**不摆**直接操作，而不是摆一套点了会错的。

    每条边：`visible` 是边框线本身显不显示；`ticks` 是这一侧的主刻度线显不
    显示；`from` / `to` 取自 `Spine.get_path()` 经它自己的 transform 变换
    ——**含** `set_position(("outward", n))` 的偏移，所以偏出去的边框命中区
    跟着线走，不留在 axes 的框上。**不能用 `get_window_extent`**：它把刻度
    的伸出量也算进去了，回来的是一个带厚度的框而不是那条线。

    拥有这一侧的 axis 不可见（`twinx` 出来的第二个 axes 关掉了自己的 x 轴）
    或线退化成一点（`secondary_xaxis` 的左右两条）时这一侧不出——那儿没有
    任何刻度可控。
    """
    if getattr(ax, "name", "") != "rectilinear":
        return None
    if any(side not in ax.spines for side in _SPINE_AXIS):
        return None
    out: dict[str, dict] = {}
    for side, (which, line) in _SPINE_AXIS.items():
        # 这一侧的轴不画（`set_axis_off()` / 轴不可见）时刻度控不了、边框也不画：
        # 整侧不出，判据只有 `axis_drawn` 一处
        if not axis_drawn(ax, which):
            continue
        sp = ax.spines[side]
        try:
            sp._adjust_location()  # noqa: SLF001 — draw() 也是先走这一步再画
            pts = sp.get_transform().transform(sp.get_path().vertices)
        except Exception:  # noqa: BLE001 — 自定义 Spine 形状不明：宁可不给
            continue
        if len(pts) < 2:
            continue
        (x0, y0), (x1, y1) = pts[0], pts[-1]
        if not all(math.isfinite(v) for v in (x0, y0, x1, y1)):
            continue
        if math.hypot(x1 - x0, y1 - y0) < 0.5:
            continue
        out[side] = {
            # 边框线真的画出来才算可见：`set_frame_on(False)` 时 Spine 自己的
            # visible 仍是 True，而 `Axes.draw` 早把它摘掉了
            "visible": bool(sp.get_visible()) and frame_drawn(ax),
            "ticks": bool(tick_side_visible(ax, which, line)),
            "from": [round(float(x0 / W), 5), round(float(1.0 - y0 / H), 5)],
            "to": [round(float(x1 / W), 5), round(float(1.0 - y1 / H), 5)],
        }
        # 绘制事实（外部审阅页把边框线当一个独立目标点选时要用）：线宽与真实 draw 次序。
        # 加字段协议，画布不读
        try:
            lw = float(sp.get_linewidth())
            if not _stroke_paints(sp, sp.get_edgecolor(), sp.get_linestyle(), alpha_applied=True):
                lw = 0.0  # 透明 / 不画线型：审阅页按 0 宽跳过；画布不读这个字段
            if math.isfinite(lw) and lw >= 0:
                out[side]["stroke_pt"] = round(lw, 3)
        except Exception:  # noqa: BLE001
            pass
        if paint_ranks is not None:
            order = pathgeom.paint_order_of(sp, paint_ranks)
            if order is not None:
                out[side]["paint_order"] = order
    return out or None


#: 一组网格线 / 刻度线最多收多少条（对数轴的次刻度可以很多；超了整组不给）
_GUIDE_MAX_PATHS = 400


def _guide_geometry(segs: list, widths: list, W: float, H: float, order, clip) -> dict | None:
    """若干条线段（display 像素）→ 一份描边型多路径 geometry（与元素 `geometry` 同形）。"""
    paths = []
    for pts in segs:
        frac = [[round(float(x / W), 5), round(float(1.0 - y / H), 5)] for x, y in pts]
        if len(frac) >= 2 and all(math.isfinite(v) for q in frac for v in q):
            paths.append({"points": frac, "closed": False})
    if not paths or len(paths) > _GUIDE_MAX_PATHS:
        return None
    geom: dict = {
        "kind": "multi_path" if len(paths) > 1 else "polyline",
        "paths": paths,
        "fill": False,
        "stroke": True,
    }
    if widths:
        geom["stroke_pt"] = round(float(max(widths)), 3)
    if clip is not None:
        geom["clip"] = clip
    if order is not None:
        geom["paint_order"] = order
    return geom


def _stroke_paints(artist, color, linestyle=None, *, alpha_applied: bool = False) -> bool:
    """这条线 / marker 边真的落墨吗：颜色不透明且线型不是「不画」。
    `ax.grid(True, alpha=0)`、`color='none'`、`linestyle='None'` 时 matplotlib 里 visible 仍是
    True、线宽也 > 0，但画面上一个像素都没有——外部审阅页不能把它们当成可点的目标（Codex #1993）。
    alpha 照 matplotlib 自己的语义：`'none'` 永远透明；其余颜色上 artist 显式 alpha **覆盖**颜色自带
    的 alpha（`color=(1,0,0,0), alpha=1` 画得出来）。`alpha_applied`：颜色已是终值（Patch 的
    `get_edgecolor()`）时不再套一遍。判不出来就当画了（宁可多一个目标，也不吞掉真画出来的线）。"""
    try:
        if linestyle is not None and str(linestyle) in ("None", "none", " ", ""):
            return False
        if isinstance(color, str) and color.lower() == "none":
            return False
        a = None if alpha_applied else artist.get_alpha()
        return mcolors.to_rgba(color, a)[3] > 0
    except Exception:  # noqa: BLE001
        return True


def axes_guides(ax, W: float, H: float, paint_ranks: dict) -> dict:
    """直角坐标轴上**真的画出来**的网格线与刻度线，每条轴各一份 geometry（figure 分数、y 向下）。

    只给外部审阅页点选用（ADR 0187 修订 2026-11-17：网格线、刻度线按轴成组、各是一个目标）；
    **画布不读、不进元素表**。取舍全部跟渲染器走：`Axis._update_ticks()` 就是 `Axis.draw`
    要画的那些刻度（视区外的不在里面），再逐条看 `gridline` / `tick1line` / `tick2line` 自己的
    visible。刻度线是 marker 不是路径：线段 = 刻度位置 + 该 Line2D 的 marker 路径按
    `markersize`（pt → 像素）缩放，与 `Line2D.draw` 同一条算法，所以 in / out / inout 与
    各侧方向天然正确。极坐标 / 3D 不给；任何一步异常这一条轴就不给（宁缺毋滥）。
    返回 `{"grid": {x?, y?}, "tickmarks": {x?, y?}}`，没有的键不出现。
    """
    if getattr(ax, "name", "") != "rectilinear":
        return {}
    try:
        dpi = float(pathgeom.root_figure(ax.figure).dpi)
        bb = ax.bbox
        clip = [
            round(bb.x0 / W, 5),
            round(1.0 - bb.y1 / H, 5),
            round(bb.width / W, 5),
            round(bb.height / H, 5),
        ]
    except Exception:  # noqa: BLE001
        return {}
    out: dict[str, dict] = {"grid": {}, "tickmarks": {}}
    for which in ("x", "y"):
        if not axis_drawn(ax, which):
            continue
        axis = getattr(ax, f"{which}axis", None)
        try:
            ticks = list(axis._update_ticks())  # noqa: SLF001 — Axis.draw 的同一步
        except Exception:  # noqa: BLE001
            continue
        grid_segs: list = []
        grid_w: list = []
        mark_segs: list = []
        mark_w: list = []
        g_order = m_order = None
        for t in ticks:
            try:
                if not t.get_visible():
                    continue
                g = t.gridline
                if (
                    g.get_visible()
                    and g.get_linewidth() > 0
                    and _stroke_paints(g, g.get_color(), g.get_linestyle())
                ):
                    pts = g.get_transform().transform(g.get_xydata())
                    grid_segs.append(pts)
                    grid_w.append(g.get_linewidth())
                    if g_order is None:
                        g_order = pathgeom.paint_order_of(g, paint_ranks)
                for ln in (t.tick1line, t.tick2line):
                    if not ln.get_visible() or ln.get_markersize() <= 0:
                        continue
                    if ln.get_markeredgewidth() <= 0:
                        continue
                    if not _stroke_paints(ln, ln.get_markeredgecolor()):
                        continue
                    mk = ln._marker  # noqa: SLF001
                    mpath = mk.get_path()
                    if mpath is None or len(mpath.vertices) < 2:
                        continue
                    size = float(ln.get_markersize()) * dpi / 72.0
                    off = mk.get_transform().scale(size).transform(mpath.vertices)
                    for cx, cy in ln.get_transform().transform(ln.get_xydata()):
                        mark_segs.append(off + [cx, cy])
                    mark_w.append(ln.get_markeredgewidth())
                    if m_order is None:
                        m_order = pathgeom.paint_order_of(ln, paint_ranks)
            except Exception:  # noqa: BLE001 — 自定义 Tick：这一条不给
                continue
        gg = _guide_geometry(grid_segs, grid_w, W, H, g_order, clip)
        if gg is not None:
            out["grid"][which] = gg
        mg = _guide_geometry(mark_segs, mark_w, W, H, m_order, None)
        if mg is not None:
            out["tickmarks"][which] = mg
    return {k: v for k, v in out.items() if v}


def _axes_fields(ax, el: dict | None = None) -> list[dict]:
    """axes 的可编辑字段。

    `el` 带着遍历时才知道的能力标记（见 `_register`）：

    * `position_locked` —— 落位不归 Tavotto 管，`set_position` 一 draw 就被顶
      回去。**不出这个字段**，宁可不支持也不给一个按了会弹回来的旋钮。两个
      来源，理由不同、reason code 也不同（`position_locked_reason`）：子 axes
      （inset / secondary）的父级 `_axes_locator` 每帧重算；寄生轴
      （`host_subplot().twinx()`）被宿主的 `draw()` 每帧按宿主 rect 重置（#217）。
      持久 `TightLayoutEngine` 曾经是第三个来源（#140），issue #162 之后不再是
      ——落 position 时 `overrides._set_axes_position` 会把它换成
      `overrides.PinnedTightLayoutEngine`，那个子图从此钉得住。
    * `visible_locked` —— 寄生轴独有：宿主代画它的孩子时**不看**它自己的
      visible，`set_visible(False)` 在画面上一个像素都不动（#217）。
    * `limits_slaved` —— 次坐标轴的数据范围由父轴经换算函数每帧重算。实测：
      `set_xlim` 与 `invert_xaxis` 被顶回去、`set_aspect` 被 matplotlib 自己
      拒绝（"Secondary Axes can't set the aspect ratio"）、`get_xscale()` 回的
      是 `'function'`（`scale_options` 给不出合理选项）。整组不出。

    两条标记的**理由不同**，所以是两个字段而不是一个「这是子 axes」：
    插图的 xlim / scale 是真能改的，只有落位不能。

    * `colorbar_owned` —— 色条轴：范围、刻度、外框归 `Colorbar` 管（色条元素的 vmin / vmax /
      orientation / 刻度字号 / outline_*）。实测（#2005）这根轴上其余的 axes 字段几乎全是死开关：
      spines 被色条藏起来、外框是另一条 `outline`，网格、底色被色块盖住；`invert_x`、短轴那侧的
      刻度开关、`grid_x` 读回来就不是写进去的值；长轴 `xscale` / `aspect` 撤销后刻度回不到原样；
      长轴的 `ylim` / `yscale` 改得动，却是在色标与数据的对应关系之外另开一条通道。只留落位与显隐
      ——界面选中色条轴本来就换成色条元素（`ElementInspector`），这里与它对齐，MCP / 预检 / 样式
      预设也就不会把一根色条轴当子图去「补全边框」。
    """
    flags = el or {}

    # 落位与显隐：色条轴也只留这两条
    def position_field():
        box = ax.get_position()
        if flags.get("colorbar_owned"):
            box = colorbar_outer_box(ax, box)
        return axes_position_field(pathgeom.axes_rect_to_frame(ax.figure, box.bounds))

    frame = [
        *([] if flags.get("position_locked") else [position_field()]),
        *(
            []
            if flags.get("visible_locked")
            else [{"prop": "visible", "type": "bool", "value": bool(ax.get_visible())}]
        ),
    ]
    if flags.get("colorbar_owned"):
        return frame
    x0, x1 = ax.get_xlim()
    y0, y1 = ax.get_ylim()
    grid_alpha = _grid_prop(lambda g: g.get_alpha(), None)(ax)
    fields = [
        *frame,
        *(
            []
            if flags.get("limits_slaved")
            else [
                axis_limits_field("x", (x0, x1)),
                axis_limits_field("y", (y0, y1)),
                # 选项由**当前这套 matplotlib 真正注册了的 scale** 决定，不写死清单：
                # 列一个 set_[xy]scale 吃不下的名字，用户点了只会得到一次渲染失败
                axis_scale_field(
                    "x", str(ax.get_xscale()), scale_options(ax.get_xscale(), ax, "x")
                ),
                axis_scale_field(
                    "y", str(ax.get_yscale()), scale_options(ax.get_yscale(), ax, "y")
                ),
                axis_invert_field("x", ax.xaxis_inverted()),
                axis_invert_field("y", ax.yaxis_inverted()),
            ]
        ),
        # 纵横比：寄生轴不出。它的框每帧由宿主按宿主的 rect 重置（同 `position_locked`
        # 的 #217），实测 `set_aspect("equal")` 在 matplotlib ≤ 3.10.0 上一个像素都不动、
        # 3.10.1 起把寄生轴挤成一条窄缝、右轴脱离宿主——两头都不是用户要的「等比例」。
        # 纵横比归宿主管（宿主的 aspect 照常可改，寄生轴跟着走）。
        *(
            []
            if flags.get("limits_slaved")
            or flags.get("position_locked_reason") == "parasite_host_rect"
            else [
                axis_aspect_field(aspect_text(ax)),
            ]
        ),
        # 刻度线的四边开关（issue #92）：论文规范常要四边镜像刻度或全部关掉，
        # 而上/右两边没有刻度数字、在画布上点不到——入口放在子图元素上。
        # 方向（in/out/inout）在刻度组元素上，这里不重复（单一权威）。
        *axis_tick_side_fields(
            {
                "ticks_bottom": tick_side_visible(ax, "x", 1),
                "ticks_top": tick_side_visible(ax, "x", 2),
                "ticks_left": tick_side_visible(ax, "y", 1),
                "ticks_right": tick_side_visible(ax, "y", 2),
            }
        ),
        *axis_grid_fields(
            {
                **(
                    {"grid_visible": _grid_visible(ax, "x")}
                    if getattr(ax, "shared_major_grid", False)
                    else {"grid_x": _grid_visible(ax, "x"), "grid_y": _grid_visible(ax, "y")}
                ),
                "grid_color": to_hex(_grid_prop(lambda g: g.get_color(), "#b0b0b0")(ax)),
                "grid_linestyle": _grid_prop(lambda g: g.get_linestyle(), ":")(ax),
                "grid_linewidth": _grid_prop(lambda g: g.get_linewidth(), 0.5)(ax),
                "grid_alpha": 1.0 if grid_alpha is None else grid_alpha,
            }
        ),
        *axis_frame_fields(
            {
                "spine_color": to_hex(spine_all_color(ax)),
                "spine_linewidth": spine_all_width(ax),
                **{
                    f"spine_{side}": ax.spines[side].get_visible() if side in ax.spines else True
                    for side in AXIS_FRAME_SIDES
                },
                **{
                    f"spine_{side}_color": to_hex(spine_side_color(ax, side))
                    for side in AXIS_FRAME_SIDES
                },
                **{
                    f"spine_{side}_linewidth": spine_side_width(ax, side)
                    for side in AXIS_FRAME_SIDES
                },
            }
        ),
        axis_facecolor_field(to_hex(getattr(ax, "tv_back_wall", ax.patch).get_facecolor())),
    ]
    if hasattr(ax, "_tavotto_angular_axis_units"):
        fields.append(
            {
                "prop": "angular_axis_position",
                "type": "number",
                "value": ax.angular_axis_position,
                "step": 1,
                **({"unit": "%"} if ax._tavotto_angular_axis_units == "percent" else {}),
            }
        )
    if getattr(ax, "_tavotto_view_angles", False):
        fields.extend(_view_angle_fields(ax))
    return [f for f in fields if _axes_prop_drawn(ax, f["prop"])]


#: 画不画由哪条轴决定的 axes 字段（其余的刻度 / 网格字段两条轴有一条在画就给）
_AXIS_OF_PROP = {
    "ticks_bottom": "x",
    "ticks_top": "x",
    "grid_x": "x",
    "ticks_left": "y",
    "ticks_right": "y",
    "grid_y": "y",
}


def _axes_prop_drawn(ax, prop: str) -> bool:
    """这个 axes 字段改了之后**画面上看得见吗**。

    「宁可少开放，不可开放了却不生效」：`set_axis_off()` 的子图（整张 imshow
    位图铺满、常见于拼图）上刻度线、网格、边框、背景色全都不画，旋钮摆出来
    按了也一个像素不动；`set_frame_on(False)` 只摘边框与背景、刻度照画。
    判据只问 `axestraversal.axis_drawn` / `frame_drawn`，与 `spine_geometry`
    同源。"""
    if prop.startswith("grid_") and getattr(ax, "shared_major_grid", False):
        # The projected guide draws this pen even when the flat axis is off.
        return True
    if hasattr(ax, "_tavotto_angular_axis_units") and (
        prop.startswith("spine_") or prop == "facecolor"
    ):
        return prop in ("spine_bottom", "spine_bottom_color", "spine_bottom_linewidth")
    which = _AXIS_OF_PROP.get(prop)
    if which is not None:
        return axis_drawn(ax, which)
    if prop.startswith("grid_"):
        return axis_drawn(ax, "x") or axis_drawn(ax, "y")
    if prop.startswith("spine_") or prop == "facecolor":
        return frame_drawn(ax)
    return True


def _view_angle_fields(ax):
    fields = [
        {
            "prop": "elev",
            "type": "number",
            "value": round(float(ax.elev), 1),
            "min": -90,
            "max": 90,
            "step": 5,
            "unit": "°",
            "group": "视角",
        },
        {
            "prop": "azim",
            "type": "number",
            "value": round(float(ax.azim), 1),
            "min": -180,
            "max": 180,
            "step": 5,
            "unit": "°",
            "group": "视角",
        },
    ]
    if hasattr(ax, "roll"):  # matplotlib ≥3.6
        fields.append(
            {
                "prop": "roll",
                "type": "number",
                "value": round(float(ax.roll or 0.0), 1),
                "min": -180,
                "max": 180,
                "step": 5,
                "unit": "°",
                "group": "视角",
            }
        )
    return fields


def _axis_line_fields(line0):
    return [
        {
            "prop": "axline_color",
            "type": "color",
            "value": to_hex(line0.get_color()),
            "group": "坐标轴",
        },
        {
            "prop": "axline_width",
            "type": "number",
            "value": round(float(line0.get_linewidth()), 2),
            "min": 0.1,
            "max": 5,
            "step": 0.1,
            "unit": "pt",
            "group": "坐标轴",
        },
    ]


def _axes3d_fields(ax) -> list[dict]:
    """3D 轴：整体几何/可见性 + 视角（elev/azim/roll）+ 轴线与背景面板样式。
    数据范围 xlim / ylim / zlim 照 2D 给（`get_[xyz]lim` 在 Axes3D 上就是 3D 版）；
    spines / scale / invert 在 mplot3d 里语义不同，继续禁用。
    注意 Axes3D.set_position 之后 matplotlib 会按三维盒比例微调实际落位——
    manifest 重建返回真实 bbox，前端以它为准。"""
    fields = [
        axes_position_field(pathgeom.axes_rect_to_frame(ax.figure, ax.get_position().bounds)),
        {"prop": "visible", "type": "bool", "value": bool(ax.get_visible())},
        *_view_angle_fields(ax),
        axis_limits_field("x", ax.get_xlim()),
        axis_limits_field("y", ax.get_ylim()),
        axis_limits_field("z", ax.get_zlim()),
    ]
    line0, pane0 = ax.xaxis.line, ax.xaxis.pane
    fields += [
        *_axis_line_fields(line0),
        {
            "prop": "pane_visible",
            "type": "bool",
            "value": bool(pane0.get_visible()),
            "group": "坐标轴",
        },
        {
            "prop": "pane_color",
            "type": "color",
            "value": to_hex(pane0.get_facecolor()),
            "group": "坐标轴",
        },
        {
            "prop": "grid_visible",
            "type": "bool",
            "value": bool(getattr(ax, "_draw_grid", True)),
            "group": "坐标轴",
        },
        {
            "prop": "proj_type",
            "type": "enum",
            "value": str(getattr(ax, "_proj_type", "persp")),
            "options": ["persp", "ortho"],
            "group": "视角",
        },
    ]
    st = _arrow_style(ax)
    fields += [
        {"prop": "axis_arrows", "type": "bool", "value": _axis_arrows_on(ax), "group": "轴箭头"},
        {"prop": "arrow_color", "type": "color", "value": to_hex(st["color"]), "group": "轴箭头"},
        {
            "prop": "arrow_width",
            "type": "number",
            "value": round(float(st["width"]), 2),
            "min": 0.1,
            "max": 3,
            "step": 0.1,
            "unit": "pt",
            "group": "轴箭头",
        },
        {
            "prop": "arrow_head",
            "type": "number",
            "value": round(float(st["head"]), 2),
            "min": 2,
            "max": 20,
            "step": 0.5,
            "unit": "pt",
            "group": "轴箭头",
        },
    ]
    return fields


def _stem_fields(grp, state: FigState, gid: str) -> list[dict]:
    """茎叶系列（StemContainer）：markerline + stemlines 统一改。

    baseline 不在这里——它是零线，以普通曲线的身份单独可编辑。
    """
    marker = grp.artists.get("marker")
    stems = grp.artists["stems"]
    probe = marker if marker is not None else (stems[0] if stems else None)
    if probe is None:
        return []
    lab = str(grp.container.get_label() or "") if grp.container is not None else ""
    color = probe.get_color()
    if (
        hasattr(color, "__len__")
        and not isinstance(color, str)
        and len(color)
        and not isinstance(color[0], (int, float))
    ):
        color = color[0]
    stem0 = stems[0] if stems else None
    lw = stem0.get_linewidth() if stem0 is not None else 1.0
    if hasattr(lw, "__len__"):
        lw = lw[0] if len(lw) else 1.0
    m_name = str(marker.get_marker()) if marker is not None else "None"
    m_opts = list(_LINE_MARKER_OPTS)
    if m_name not in m_opts:
        m_opts = [m_name] + m_opts

    def _stem_orig(o) -> dict | None:
        """茎叶的原值是**按成员列表**采的（`_eb_handler` 的 getter 逐个成员取）。

        成员是 `_stem_markers`：markerline 在就一条，`markerfmt=" "` 那种整条
        不在的图是空列表——那时脚本原样确实是「一个标记都没有」，是 `none`
        而不是「不知道」（与 `marker_current` 那一侧同一条纪律）。
        """
        items = list(o)
        if not items:
            return {"kind": "none"}
        return _marker_shape_of_spec(items[0], marker.get_fillstyle())

    m_orig = _marker_original(state, gid, "marker", _stem_orig)
    return [
        {"prop": "label", "type": "text", "value": "" if lab.startswith("_") else lab},
        {"prop": "color", "type": "color", "value": to_hex(color)},
        {
            "prop": "linewidth",
            "type": "number",
            "value": round(float(lw), 2),
            "min": 0.1,
            "max": 8,
            "step": 0.1,
            "unit": "pt",
        },
        # 茎是 **LineCollection**，反查要用未缩放规格那一套：`_linestyle_name`
        # 是 Line2D 那条（`get_linestyle()` 回字符串），喂给 Collection 时它
        # 拿到的是 `(offset, seq)`，于是**任何** dash 都显示成实线占位——
        # `ax.stem(..., linefmt="--")` 画出来是虚线、检查器却说实线。
        {
            "prop": "linestyle",
            "type": "enum",
            "value": _linecoll_linestyle_name(stem0) if stem0 is not None else "-",
            "options": ["-", "--", "-.", ":"],
        },
        _marker_field(
            "marker",
            m_name,
            m_opts,
            # markerline 整条不在（`ax.stem(..., markerfmt=" ")`）时图上确实
            # 一个标记都没有——那是 `none`，不是「不知道」。
            _marker_shape_of_line(marker) if marker is not None else {"kind": "none"},
            m_orig,
            group="标记",
        ),
        {
            "prop": "markersize",
            "type": "number",
            "value": round(float(marker.get_markersize()), 2) if marker is not None else 6.0,
            "min": 0,
            "max": 20,
            "step": 0.5,
            "unit": "pt",
            "group": "标记",
        },
        {
            "prop": "alpha",
            "type": "number",
            "value": 1.0 if probe.get_alpha() is None else round(float(probe.get_alpha()), 2),
            "min": 0,
            "max": 1,
            "step": 0.05,
        },
        {"prop": "visible", "type": "bool", "value": bool(probe.get_visible())},
        layer_order_field(round(float(probe.get_zorder()), 1)),
    ]


def _generic_fields(a) -> list[dict]:
    """认不出来的 Artist：只给 `visible` 与 `zorder`。

    两者由 draw 的公共机制兑现，任何 Artist 子类都逃不掉——所以这两个开关
    **一定**是真的。`alpha` 不给：它要靠每个 artist 自己在 draw 里读，基类
    不保证，给了就又多一个「点了没反应」的控件（§36：宁可少开放，不可开放
    了却不对）。识别 + 可选中 + 能藏起来，对第一版已经够用了。
    """
    return [
        {"prop": "visible", "type": "bool", "value": bool(a.get_visible())},
        layer_order_field(round(float(a.get_zorder()), 1)),
    ]


#: 可编辑字段上「override 之前脚本的值」那一键。严格同源：`web/src/lib/api.ts` 的
#: `EditableField.value_original`（`tests/test_value_original_pair.py`）。
VALUE_ORIGINAL_KEY = "value_original"


def _field_values(state: FigState, gid: str) -> dict:
    """一个元素**此刻**各字段的 `value`，与 manifest 发出去的是同一份读法（`_fields_for`）。

    `overrides.apply` 在第一次采某个 `(gid, prop)` 的脚本原样时调它（`set_original_reader`），
    把「脚本原样按 manifest 口径长什么样」记进 `state.original_values`。
    """
    el = next((e for e in state.elements if e["gid"] == gid), None)
    if el is None:
        return {}
    return {f["prop"]: f["value"] for f in _fields_for(el, state) if "value" in f}


def _with_value_original(fields: list[dict], state: FigState, gid: str) -> list[dict]:
    """字段上有**已应用**的 override 时，补上 `value_original`：override 之前脚本的值（ADR 0081 §十三）。

    - 数据源是 `state.original_values`：与 `originals` 同一时刻、按同一份字段读法采下；脚本重跑 /
      native 屏障 rebase 时 originals 清空重采，它跟着按**新的**脚本值重采。
    - 没有 override 时整个缺席（`value` 就是脚本的值）；有 override 但采不到时也缺席 = 不知道。
    - 与 `marker_original` / `cmap_original` 不合并：那两个是「形状 / 色图」的只读事实（另一套结构），
      这里是与 `value` 同一口径的值。
    """
    for f in fields:
        key = (gid, f.get("prop"))
        if key in state.applied and key in state.original_values:
            f[VALUE_ORIGINAL_KEY] = state.original_values[key]
    return fields


#: 框里的文字不开放的属性：落位 / 对齐每次 draw 都由打包器重排，层级由外面那个框统一画
_OFFSETBOX_TEXT_FIXED = frozenset({"rotation", "ha", "va", "zorder"})


def _fields_for(el, state: FigState) -> list[dict]:
    artist, role, gid = el["artist"], el["role"], el["gid"]
    if role == "figure":
        w, h = pathgeom.frame_size_inches(artist)
        return [
            {
                "prop": "size_mm",
                "type": "pair",
                "value": [round(w * 25.4, 1), round(h * 25.4, 1)],
                "unit": "mm",
            },
            {
                "prop": "facecolor",
                "type": "color",
                "value": to_hex(artist.patch.get_facecolor()),
                "group": "背景",
            },
            {
                "prop": "transparent",
                "type": "bool",
                "value": not artist.patch.get_visible(),
                "group": "背景",
            },
        ]
    key = _cls_key(artist)
    if key == "ticklabel":
        return [{"prop": "text", "type": "text", "value": artist.get_text()}]
    if key == "ticks":
        return _tick_fields(artist)
    if key == "text":
        if getattr(artist, "_mm_offsetbox_box", None) is not None:
            # 框里的文字：落位、旋转、对齐归打包器（见 `_register_offsetbox_texts`）
            return [f for f in _text_fields(artist) if f["prop"] not in _OFFSETBOX_TEXT_FIXED]
        return _text_fields(artist)
    if key == "legend_text":
        # 一段文字 + 一个条目。`visible` 由条目级的实现接管（整项进出图例盒），
        # 文字自己那条不再单独出现——同一个名字两套语义是最坏的那种冗余
        return [f for f in _text_fields(artist) if f["prop"] != "visible"] + _legend_entry_fields(
            artist, state, gid
        )
    if key == "line":
        return _without_dead_zorder(artist, _line_fields(artist, state, gid))
    if key == "legend":
        return _legend_fields(artist)
    if key == "axes":
        return _axes3d_fields(artist) if role == "axes3d" else _axes_fields(artist, el)
    if key == "image":
        return _image_fields(artist, state, gid)
    if key == "arrowpatch":
        return _arrowpatch_fields(artist)
    if key == "patch":
        return _patch_fields(artist)
    if key == "collection":
        # 历史上「填充区域」没有 label 字段，保持原样；其余 Collection 都给
        return _without_dead_zorder(
            artist, _collection_fields(artist, state, gid, label=(role != "fill"))
        )
    if key == "linecoll":
        return _without_dead_zorder(artist, _linecoll_fields(artist))
    if key == "artist":
        return _generic_fields(artist)
    if key == "stem_series":
        return _stem_fields(artist, state, gid)
    if key == "bar_series":
        return _bar_series_fields(artist)
    if key == "bar":
        return _bar_fields(artist)
    if key == "errorbar":
        return _errorbar_fields(artist)
    if key == "colorbar":
        return _colorbar_fields(artist, state, gid)
    return []


# ---------------------------------------------------------------- 数据指纹（ADR 0138 §七-2，TAF Phase 2）
#: 一张图里参与数据指纹的数值总数上限。manifest 每次渲染都算，超出的元素记 `over_budget`——验证器据此判
#: unknown（「没量」不是「没变」），绝不截断着算一个看起来像真的哈希
FINGERPRINT_BUDGET = 2_000_000


def canonical_digest(values) -> dict:
    """数值数组的规范化摘要：形状 + 小端 float64 字节（NaN / 掩码值统一成同一个 NaN 位型）的 sha256。

    与 `tests/fixtures/figurebench/_probe.py::digest`、`tests/test_figurebench_fixtures.py::_digest` **同一规则**
    （后两者分别从原生 matplotlib 与手写真值算，对拍用例在 `tests/test_data_fingerprint.py`）。"""
    import numpy as np  # noqa: PLC0415 — worker 侧有科学栈

    arr = np.ma.filled(np.ma.asarray(values, dtype=float), np.nan).astype("<f8", copy=True)
    arr[np.isnan(arr)] = np.nan
    head = ("x".join(str(n) for n in arr.shape) + ":").encode()
    return {
        "sha256": hashlib.sha256(head + arr.tobytes(order="C")).hexdigest(),
        "shape": [int(n) for n in arr.shape],
        "finite": int(np.isfinite(arr).sum()),
    }


def _visible_pixels(count, extent, view):
    """把可见区投回图像的行或列。轴和 extent 都可以是反向的。"""
    a, b = extent
    if a == b:
        return slice(0, 0)
    lo, hi = sorted((p - a) * count / (b - a) for p in view)
    return slice(max(0, math.floor(lo)), max(0, min(count, math.ceil(hi))))


def _detail_sample(n, limit):
    import numpy as np  # noqa: PLC0415

    ix = np.linspace(0, n - 1, min(n, limit), dtype=int)
    if n >= 2 * limit - 1:
        # 等间距恰好都是偶数时，棋盘会看起来只有一种颜色。错开部分内点。
        ix[1:-1:3] += 1
    return ix


def _field_detail(artist):
    """色图细节按可见色阶的局部变化估计。固定上限的稀疏采样，不复制原矩阵。"""
    import numpy as np  # noqa: PLC0415

    field = artist.get_array()
    if not isinstance(field, np.ndarray) or field.dtype.kind not in "buif":
        return None
    if field.ndim == 1 and isinstance(artist, QuadMesh) and field.flags.c_contiguous:
        # 旧版 Matplotlib 的 QuadMesh 可能把矩阵铺平保存。顶点着色时数量不对就不猜。
        rows, cols = artist.get_coordinates().shape[:2]
        if (rows - 1) * (cols - 1) == field.size:
            field = field.reshape(rows - 1, cols - 1)
    if field.ndim not in (2, 3) or not field.size:
        return None
    alpha = artist.get_alpha()
    if isinstance(artist, AxesImage):
        ax = artist.axes
        if ax is None or artist.get_transform() is not ax.transData:
            return None
        left, right, bottom, top = artist.get_extent()
        if artist.origin == "upper":
            top, bottom = bottom, top
        crop = (
            _visible_pixels(field.shape[0], (bottom, top), ax.viewLim.intervaly),
            _visible_pixels(field.shape[1], (left, right), ax.viewLim.intervalx),
        )
        field = field[crop]
        if np.ndim(alpha) == 2:
            alpha = alpha[crop]
        if not field.size:
            return None
    h, w = field.shape[:2]
    y = _detail_sample(h, 43)
    x = _detail_sample(w, 47)
    if field.ndim == 3 and field.shape[2] not in (3, 4):
        return None
    # 不去调用自定义归一化或调色板。已经完成自动缩放的标准色图按可见颜色比，
    # 这样对数色标、离散色阶和掩膜也有意义。透明像素中的原始数值不参与。
    if field.ndim == 2 and (
        not type(artist.norm).__module__.startswith("matplotlib.")
        or not type(artist.get_cmap()).__module__.startswith("matplotlib.")
        or not artist.norm.scaled()
    ):
        return None
    sample = artist.to_rgba(field[y[:, None], x])
    opacity = sample[:, :, 3:]
    if alpha is not None:
        if np.ndim(alpha) == 0:
            opacity = opacity * alpha
        elif np.shape(alpha) == (h, w):
            opacity = opacity * alpha[y[:, None], x, None]
    sample = sample[:, :, :3] * opacity + (1 - opacity)
    visible = None
    if isinstance(artist, QuadMesh):
        # 非均匀网格不能用行列序号代替坐标。只取入样格子的角点，避免复制整幅网格。
        axis = artist.axes
        coords = artist.get_coordinates()
        if axis is None or artist.get_transform() is not axis.transData:
            return None
        if coords.shape[:2] != (h + 1, w + 1):
            return None
        points = np.stack([coords[y[:, None] + dy, x + dx] for dy in (0, 1) for dx in (0, 1)])
        bounds = axis.viewLim.get_points()
        visible = (
            (points.max(axis=0) >= bounds.min(axis=0)) & (points.min(axis=0) <= bounds.max(axis=0))
        ).all(axis=-1)
        if not visible.any():
            return None
    # 同一条边跨过多少个通道只算一次。大面积渐变与高频条纹应分开。
    edges = 0.0
    for dim in (0, 1):
        change = np.abs(np.diff(sample, axis=dim)) >= 0.075
        changed = change.any(axis=-1)
        if visible is not None:
            changed &= visible[:-1] & visible[1:] if dim == 0 else visible[:, :-1] & visible[:, 1:]
        edges += np.count_nonzero(changed) / sample.shape[1 - dim]
    return 1 + sum(1 for limit in (0.5, 3, 8, 16) if edges >= limit)


def _occupied_cells(axis, points):
    """两种画点方式共用实际显示坐标。重叠散点、裁到图外的点不按条数抢版面。"""
    import numpy as np  # noqa: PLC0415

    x0, y0, w, h = axis.bbox.bounds
    if w <= 0 or h <= 0:
        return None
    positions = (points - (x0, y0)) / (w, h)
    inside = ((positions >= 0) & (positions <= 1)).all(axis=1)
    bins = np.minimum((positions[inside] * 24).astype(int), 23)
    cells = len(np.unique(bins[:, 0] * 24 + bins[:, 1]))
    return 1 + sum(1 for limit in (6, 18, 48, 125) if cells >= limit)


def _scatter_detail(artist):
    import numpy as np  # noqa: PLC0415

    axis = artist.axes
    if axis is None or artist.get_offset_transform() is not axis.transData:
        return None
    offsets = artist.get_offsets()
    if offsets is None or not len(offsets):
        return None
    indices = _detail_sample(len(offsets), 768)
    offsets = offsets[indices]
    points = np.ma.asarray(offsets, dtype=float).filled(np.nan)
    colored = np.zeros(len(points), dtype=bool)
    face = artist.get_facecolors()
    if len(face):
        colored |= face[indices % len(face), 3] > 0
    edges = artist.get_edgecolors()
    widths = artist.get_linewidths()
    if len(edges) and len(widths):
        lw = np.asarray(widths)[indices % len(widths)]
        colored |= (edges[indices % len(edges), 3] > 0) & (lw > 0)
    sizes = artist.get_sizes()
    if len(sizes):
        colored &= sizes[indices % len(sizes)] > 0
    return _occupied_cells(axis, axis.transData.transform(points[colored]))


#: 脚本写没写明宽高比记在坐标轴实例上的属性名（同源对：`figcapture.ASPECT_EXPLICIT_ATTR`，测试钉相等）
_ASPECT_EXPLICIT_ATTR = "_tavotto_aspect_explicit"
#: 灰度色表名（去掉 `_r`）：用它画的二维图按照片处理
_GRAY_CMAPS = frozenset(
    "gray grey greys binary gist_gray gist_yarg gist_grey bone copper pink".split()
)


def _black_to_one_colour(cmap) -> bool:
    """按色表采样认「黑到某一色」的单色渐变（荧光单通道一类；不看名字，正反向都认）。"""
    got = [cmap(i / 16)[:3] for i in range(17)]
    if max(got[0]) > max(got[-1]):
        got.reverse()
    end = got[-1]
    if max(got[0]) > 0.06 or max(end) < 0.5:
        return False
    norm = sum(c * c for c in end)
    last = 0.0
    for rgb in got:
        t = sum(a * b for a, b in zip(rgb, end)) / norm
        if t < last - 0.02 or max(abs(a - t * b) for a, b in zip(rgb, end)) > 0.06:
            return False
        last = t
    return True


def _no_tick_numbers(ax) -> bool:
    """坐标轴隐藏，或横竖都没有刻度文字（共享轴内侧格子看同组任一格）。要在画过一次之后调。"""
    if not ax.axison:
        return True

    def shown(axis) -> bool:
        return axis.get_visible() and any(
            t.get_visible() and t.get_text() for t in axis.get_ticklabels()
        )

    return not any(shown(a.xaxis) for a in ax.get_shared_x_axes().get_siblings(ax)) and not any(
        shown(a.yaxis) for a in ax.get_shared_y_axes().get_siblings(ax)
    )


def _layout_shape(ax) -> dict | None:
    """一键排版要的形状事实（ADR 0199 格子版）：图像是照片还是数据图像、比例是不是脚本写明的。只读。

    普通坐标轴（直角、比例自由、没有图像）回 `None`，清单逐字节不变。

    - `image`：`"photo"` = RGB、灰度或单色渐变色表、或没有刻度数字；`"data"` = 其余带图像的轴。
      `weak` = 只靠「没有刻度数字」判成照片（同图同色表的数据图可以把它带回数据图，由使用方判）。
    - `explicit`：比例锁着时，脚本写没写明（`figcapture.install_aspect_capture`）。没记录 = 当它写明了。
    - `datalim` / `box` / `projected`：框本来能任意形状 / 脚本定了框的形状 / 极坐标等投影轴。"""
    out: dict = {}
    if ax.name != "rectilinear":
        out["projected"] = True
    box = ax.get_box_aspect() is not None
    if box:
        out["box"] = True
    if box or ax.get_aspect() != "auto":
        out["explicit"] = bool(ax.__dict__.get(_ASPECT_EXPLICIT_ATTR, True))
        if not box and ax.get_adjustable() == "datalim":
            out["datalim"] = True
    images = [a for a in ax.images if a.get_visible()]
    if images:
        try:
            coloured = any(
                getattr(im.get_array(), "ndim", 0) == 3
                or im.get_cmap().name.lower().removesuffix("_r") in _GRAY_CMAPS
                or _black_to_one_colour(im.get_cmap())
                for im in images
            )
            bare = _no_tick_numbers(ax)
            out["image"] = "photo" if coloured or bare else "data"
            if out["image"] == "photo" and not coloured and ax.axison:
                out["weak"] = True
            out["cmap"] = str(images[0].get_cmap().name)
        except Exception:  # noqa: BLE001 — 判不出就当照片（保持原比例）
            out["image"] = "photo"
    return out or None


def _layout_detail(artist, role, centers=None):
    """只读的排版依据。几何退回外框的大点云、没有路径的位图不以文件大小判断。"""
    try:
        if not artist.get_visible():
            return None
        if role == "scatter" and isinstance(artist, PathCollection):
            return _scatter_detail(artist)
        if centers is not None and artist.axes is not None:
            if not (
                _stroke_paints(artist, artist.get_markerfacecolor())
                or _stroke_paints(artist, artist.get_markerfacecoloralt())
                or (
                    artist.get_markeredgewidth() > 0
                    and _stroke_paints(artist, artist.get_markeredgecolor())
                )
            ):
                return 1
            return _occupied_cells(artist.axes, centers[_detail_sample(len(centers), 768)])
        if isinstance(artist, (AxesImage, QuadMesh)):
            return _field_detail(artist)
    except Exception:
        # 不为缺少可选的细节测量中断绘制。自定义 artist / 变换仍按原有外框处理。
        return None
    return None


def _mesh_edges(mesh):
    """横平竖直的网格色块各格的边界：横向 `nx + 1` 个接纵向 `ny + 1` 个。同一组颜色画在更大的格子上就是另一张图，
    只比色阵看不出来。弯曲 / 倾斜的网格回 None（只比色阵）。"""
    import numpy as np  # noqa: PLC0415 — worker 侧有科学栈

    xy = np.ma.filled(np.ma.asarray(mesh.get_coordinates(), dtype=float), np.nan)
    x, y = xy[0, :, 0], xy[:, 0, 1]
    if np.any(xy[..., 0] != x) or np.any(xy[..., 1] != y[:, None]):
        return None
    return np.concatenate((x, y))


def _fingerprint_parts(artist) -> list[tuple[str, object]] | None:
    """这个元素的**数据**由哪几块数组构成；不是数据类元素回 None（不出字段）。

    主语是数据，不是外观：柱组只取「底 + 高」（竖柱）/「左 + 宽」（横柱），不取柱宽与位置——改柱宽是样式修改，
    不该让「数据没变」判红；误差棒取数据点 + 误差线段；3D 线取 `get_data_3d()`（`get_xydata` 是投影后的）。"""
    import numpy as np  # noqa: PLC0415 — worker 侧有科学栈

    if isinstance(artist, SeriesGroup):
        if artist.kind == "bar_series":
            if artist.artists and hasattr(artist.artists[0], "worksheet_interval"):
                return [("bars", [bar.worksheet_interval() for bar in artist.artists])]
            horizontal = getattr(artist.container, "orientation", "vertical") == "horizontal"
            rows = [
                (r.get_x(), r.get_width())
                if horizontal
                else (
                    r.get_y(),
                    np.nan if getattr(r, "_tavotto_missing_height", False) else r.get_height(),
                )
                for r in artist.artists
            ]
            return [("bars", np.asarray(rows, dtype=float).reshape(-1, 2))]
        if artist.kind == "errorbar":
            parts: list[tuple[str, object]] = []
            line = artist.artists.get("line")
            if line is not None:
                parts.append(("points", line.get_xydata()))
            segs = [
                np.asarray(seg, dtype=float)
                for col in artist.artists["bars"]
                for seg in col.get_segments()
            ]
            parts.append(("bars", np.concatenate(segs) if segs else np.zeros((0, 2))))
            return parts
        if artist.kind == "stem_series":
            marker = artist.artists.get("marker")
            return [("xy", marker.get_xydata())] if marker is not None else None
        return None
    if isinstance(artist, Patch) and hasattr(artist, "_tavotto_sector_rows"):
        return [("rows", np.asarray(artist._tavotto_sector_rows))]
    if isinstance(artist, Line2D):
        if hasattr(artist, "get_data_3d"):
            return [("xyz", np.column_stack(artist.get_data_3d()))]
        return [("xy", artist.get_xydata())]
    if isinstance(artist, Collection):
        parts = []
        off3d = getattr(artist, "_offsets3d", None)
        if off3d is not None:
            parts.append(("offsets", np.column_stack(off3d)))
        else:
            offsets = artist.get_offsets()
            if (
                offsets is not None
                and len(offsets)
                and not (len(offsets) == 1 and not np.any(offsets))
            ):
                parts.append(("offsets", offsets))
        if isinstance(artist, PolyCollection) and hasattr(artist, "_tavotto_contour_samples"):
            mesh, heights = artist._tavotto_contour_samples
            parts.append(("xyz", np.column_stack((mesh.x, mesh.y, heights))))
        if isinstance(artist, PolyCollection) and hasattr(artist, "_tavotto_vector_data"):
            directions, magnitudes = artist._tavotto_vector_data
            # A lone anchored vector at (0, 0) still carries a real observation.
            parts = [
                ("offsets", artist.get_offsets()),
                ("direction", directions),
                ("magnitude", magnitudes),
            ]
        if isinstance(artist, PathCollection) and hasattr(artist, "_tavotto_size_unit"):
            parts.append(("sizes", artist.get_sizes() * artist._tavotto_size_unit**2))
        # Interval colours are presentation. A grid edit is checked against
        # the original row-major samples, just as for an ordinary image.
        array = getattr(artist, "_tavotto_contour_grid", artist.get_array())
        if array is not None:
            parts.append(("array", array))
        if isinstance(artist, QuadMesh) and (edges := _mesh_edges(artist)) is not None:
            parts.append(("edges", edges))
        if not parts or (isinstance(artist, LineCollection) and array is not None):
            # A mapped line carries two observations: its vertices and its stroke scalars.
            # 没有 offsets、没有映射值（fill_between 的 PolyCollection、LineCollection）：数据就是路径顶点
            verts = [np.asarray(p.vertices, dtype=float) for p in artist.get_paths()]
            parts.append(("paths", np.concatenate(verts) if verts else np.zeros((0, 2))))
        return parts
    # 图像：用 isinstance 而不是精确类名——用户子类化的 AxesImage、NonUniformImage、PcolorImage 都是
    # `ax.images` 里的图像，数据同样是 `get_array()`。FigureImage / BboxImage 派生自 `_ImageBase`、不是
    # AxesImage（也不在 `ax.images` 里、不会被登记成元素），isinstance 同样把它们排除在外。
    if isinstance(artist, AxesImage):
        array = artist.get_array()
        return [("array", array)] if array is not None else None
    return None


def data_fingerprint(artist, budget: list[int]) -> dict | None:
    """只读的数据指纹（不进 `editable`、不参与 gid / identity，ADR 0083）。`budget` 是本张图剩余的数值配额（单元素列表，
    就地扣减）。回 None = 不是数据类元素；`{"status": "over_budget" | "unavailable"}` = 是数据，但这次没量（验证记 unknown）。"""
    try:
        parts = _fingerprint_parts(artist)
    except Exception:  # noqa: BLE001 —— 自定义 artist 的 getter 什么都可能抛；量不了就说量不了
        return {"status": "unavailable"}
    if parts is None:
        return None
    try:
        import numpy as np  # noqa: PLC0415 — worker 侧有科学栈

        sizes = [int(np.size(arr)) for _, arr in parts]
        if sum(sizes) > budget[0]:
            return {"status": "over_budget"}
        budget[0] -= sum(sizes)
        return {"status": "ok", "parts": {name: canonical_digest(arr) for name, arr in parts}}
    except Exception:  # noqa: BLE001
        return {"status": "unavailable"}


def bar_spans(artist, budget: list[int]) -> dict | None:
    """柱组里每根柱占的位置：竖柱「左 + 宽」、横柱「下 + 高」的摘要，次序同 `data_fingerprint` 的 `bars`。

    单列一个字段、不进 `data_fingerprint`：改柱宽是样式修改，不能让「数据没变」判红。只有数据出图拿它核对
    柱画在了哪里（`figureverify.data_matches_expected`）。不是柱组、量不了、超出配额都回 None（验证记 unknown）。"""
    if not isinstance(artist, SeriesGroup) or artist.kind != "bar_series":
        return None
    try:
        if 2 * len(artist.artists) > budget[0]:
            return None
        horizontal = getattr(artist.container, "orientation", "vertical") == "horizontal"
        spans = canonical_digest(
            [
                (r.get_y(), r.get_height()) if horizontal else (r.get_x(), r.get_width())
                for r in artist.artists
            ]
        )
    except Exception:  # noqa: BLE001 —— 自定义 artist 的 getter 什么都可能抛；量不了就不写
        return None
    budget[0] -= 2 * len(artist.artists)
    return spans


#: `scale_domain` 每一维的 `status` 闭集（V-001 `log-axis-nonpositive` 读它；不是 `ok` 一律不判）
SCALE_DOMAIN_STATUSES = ("ok", "over_budget", "unavailable")

#: V-011「图例一侧的取法」只读事实 `legend_cover` 的 `status` 闭集（与 `scale_domain` 同形）。
LEGEND_COVER_STATUSES = ("ok", "over_budget", "unavailable")


def _legend_handle_cells(leg) -> list | None:
    """图例每一格示意（handle）的 `DrawingArea`；读不出结构回 None（= 量不了）。

    matplotlib 的排法（`Legend._init_legend_box`）：`_legend_handle_box` 是列的 HPacker，每列是条目的
    VPacker，每个条目是 `[handlebox, textbox]`（`markerfirst=False` 时反过来）的 HPacker，handlebox 是
    `DrawingArea`。私有属性，换版本读不出时如实说量不了，不猜。"""
    from matplotlib.offsetbox import DrawingArea  # noqa: PLC0415

    box = getattr(leg, "_legend_handle_box", None)
    if box is None:
        return None
    cells = []
    for col in box.get_children():
        for row in col.get_children():
            cells.extend(c for c in row.get_children() if isinstance(c, DrawingArea))
    return cells


def legend_cover(leg, renderer, W: float, H: float, dpi: float, budget: list[int]) -> dict:
    """图例**真正挡住数据的东西**的只读事实（V-011「图例一侧的取法」；不进 `editable`、不进文档）。

    `{"status": "ok", "opaque": bool, "face_alpha": a, "px_mm": p, "handles": [[x, y, w, h], …]}`：

    * `opaque`：框画出来（`frameon`、框可见）且背景此刻的有效不透明度 `face_alpha > 0`。`face_alpha` 取
      `frame.get_facecolor()` 的 alpha——matplotlib 的 `framealpha`（`Patch.set_alpha`）是**替换**颜色里的
      alpha 而不是相乘，这就是画出来的那个数；`facecolor="none"` 时为 0。
    * `handles`：每一格示意（色块 / 线段 / marker）的框，figure 分数、y 向下：`DrawingArea` 的格子并上格里每个
      artist 的实际范围（大 marker 会伸出格子）。条目文字的框不在这里——它们本来就是 `legend_text` 元素的 `bbox`。
    * `px_mm`：一个显示像素是多少 mm（`25.4 / dpi`），判据按它把条目框各外扩 1 px。

    单个图例的条目数上限与 `pathgeom.MAX_MARKERS` 相同，整图累计记在调用方给的那份配额上（与 geometry 的
    `pathgeom.TOTAL_BUDGET` 同一个上限、**另一份计数器**，同 V-001 的做法）；超了 `over_budget`，读不出
    结构 `unavailable`——这两种都没有 `opaque` / `handles`，判据退回整块图例框（与没有这条事实时相同）。"""
    try:
        frame = leg.get_frame()
        face_alpha = float(frame.get_facecolor()[3]) if frame.get_visible() else 0.0
        opaque = bool(leg.get_frame_on()) and bool(frame.get_visible()) and face_alpha > 0
        cells = _legend_handle_cells(leg)
    except Exception:  # noqa: BLE001 —— 只读事实，量不了就如实说
        return {"status": "unavailable"}
    if cells is None:
        return {"status": "unavailable"}
    if len(cells) > pathgeom.MAX_MARKERS or len(cells) > budget[0]:
        return {"status": "over_budget"}
    budget[0] -= len(cells)
    handles = []
    for cell in cells:
        try:
            boxes = [cell.get_window_extent(renderer)]
            for a in cell.get_children():
                if a.get_visible():
                    boxes.append(a.get_window_extent(renderer))
        except Exception:  # noqa: BLE001
            return {"status": "unavailable"}
        good = [
            b
            for b in boxes
            if all(math.isfinite(v) for v in (b.x0, b.y0, b.x1, b.y1)) and b.width >= 0
        ]
        if not good:
            continue
        x0 = min(b.x0 for b in good)
        x1 = max(b.x1 for b in good)
        y0 = min(b.y0 for b in good)
        y1 = max(b.y1 for b in good)
        handles.append(
            [
                round(x0 / W, 5),
                round(1.0 - y1 / H, 5),
                round((x1 - x0) / W, 5),
                round((y1 - y0) / H, 5),
            ]
        )
    return {
        "status": "ok",
        "opaque": opaque,
        "face_alpha": round(face_alpha, 3),
        "px_mm": round(25.4 / float(dpi), 5),
        "handles": handles,
    }


def _scale_domain_sources(ax) -> list[tuple[str, object, object]]:
    """这根轴上**参与 V-001 计数**的可见元素：`(kind, 经过的变换, 数组)`。

    只收三类：折线（`Line2D.get_xydata()`）、散点（`PathCollection` 的 offsets，变换取 offset transform）、
    误差线（`ErrorbarContainer` 的线段集合，`kind == "bar"`，只数下端）。刻意不收：
    柱 / 直方图（log 轴上柱底就是 0）、`fill_between` 等填充（画到 0 多是有意填到底）、色条与 LogNorm、
    别的 `LineCollection`（`vlines(x, 0, y)` / stem 的茎从 0 起画）、stem 的基线（y = 0 的一条线）、
    误差棒的帽（它的位置就是误差线端点，算进来会把同一个下端数两遍）。"""
    import numpy as np  # noqa: PLC0415 — worker 侧有科学栈

    skip: set[int] = set()
    bar_cols: list = []
    for c in ax.containers:
        if isinstance(c, ErrorbarContainer):
            _data_line, caplines, barlinecols = c.lines
            skip.update(id(cap) for cap in caplines)
            bar_cols.extend(barlinecols)
        elif isinstance(c, StemContainer):
            skip.add(id(c.baseline))
    out: list[tuple[str, object, object]] = []
    for line in ax.lines:
        if id(line) in skip or not line.get_visible():
            continue
        out.append(("point", line.get_transform(), line.get_xydata()))
    for col in ax.collections:
        if not (isinstance(col, PathCollection) and col.get_visible()):
            continue
        offsets = col.get_offsets()
        # 没设 offsets 的集合默认是一个 (0, 0)，但它的 offset transform 是 IdentityTransform、不经 transData，
        # 后面按维的 `contains_branch_seperately` 本来就把它排除；**不能**按「单个 (0, 0)」排除——
        # 用户显式画在原点的 `scatter([0], [0])` 也长这样，那是真数据（Codex #2111）
        if offsets is None or not len(offsets):
            continue
        out.append(("point", col.get_offset_transform(), offsets))
    for col in bar_cols:
        if not col.get_visible():
            continue
        segs = [np.asarray(s, dtype=float) for s in col.get_segments()]
        segs = [s for s in segs if s.ndim == 2 and s.shape[0] >= 2 and s.shape[1] >= 2]
        if segs:
            out.append(("bar", col.get_transform(), segs))
    return out


def scale_domain(ax, budget: list[int]) -> dict | None:
    """对数轴上「画不出来的值」的只读事实（V-001；不进 `editable`、不进文档，同 `data_fingerprint`）。

    只在某一维尺度是 `log` 时出现：`{"y": {"status": "ok", "nonpositive": N, "errorbar_low_nonpositive": M}}`。
    `nonpositive` 数线 / 散点上有限且 ≤ 0 的坐标，`errorbar_low_nonpositive` 数下端 ≤ 0 的误差线（沿这一维的段）；
    NaN / 掩码值不算。只数**这一维真正经过该轴 `transData`** 的坐标（`contains_branch_seperately`）：`axvline` /
    `axhspan` 在轴坐标那一维上的 0–1、`transAxes` 画的线都不算。twin 轴各数各的（`ax.lines` 本来就分轴）。
    `budget` 与数据指纹同一个上限（`FINGERPRINT_BUDGET`），但是**另一份**计数器：共用会让原本量得了的指纹被挤成
    `over_budget`。超出写 `over_budget`、量不了写 `unavailable`，规则见到这两种一律不判（「没量」不是「没有」）。"""
    try:
        dims = [(d, i) for d, i in (("x", 0), ("y", 1)) if getattr(ax, f"get_{d}scale")() == "log"]
    except Exception:  # noqa: BLE001 —— 自定义 Axes 什么都可能抛；量不了就不发
        return None
    if not dims:
        return None
    try:
        import numpy as np  # noqa: PLC0415 — worker 侧有科学栈

        sources = _scale_domain_sources(ax)
        data = ax.transData
        branches = [tr.contains_branch_seperately(data) for _, tr, _ in sources]
    except Exception:  # noqa: BLE001
        return {d: {"status": "unavailable"} for d, _ in dims}
    out: dict[str, dict] = {}
    for dim, i in dims:
        try:
            picked = [(k, arr) for (k, _, arr), br in zip(sources, branches) if br[i]]
            size = sum(
                sum(int(s.shape[0]) for s in arr) if k == "bar" else int(np.shape(arr)[0])
                for k, arr in picked
            )
            if size > budget[0]:
                out[dim] = {"status": "over_budget"}
                continue
            budget[0] -= size
            points = low = 0
            for k, arr in picked:
                if k == "bar":
                    for seg in arr:
                        v = seg[:, i]
                        v = v[np.isfinite(v)]
                        # 只数沿这一维的误差线：xerr 的水平段在 y 维上两端相同，它的 y 就是数据点本身（线里已数过）
                        if v.size >= 2 and v.min() < v.max() and v.min() <= 0:
                            low += 1
                    continue
                v = np.ma.filled(np.ma.asarray(arr, dtype=float), np.nan)
                v = v[:, i] if v.ndim == 2 and v.shape[1] > i else np.zeros(0)
                points += int((np.isfinite(v) & (v <= 0)).sum())
            out[dim] = {"status": "ok", "nonpositive": points, "errorbar_low_nonpositive": low}
        except Exception:  # noqa: BLE001
            out[dim] = {"status": "unavailable"}
    return out


#: `bar_baseline` 每一维的 `status` 闭集（V-002 `bar-baseline-truncated` 读它；不是 `ok` 一律不判）
BAR_BASELINE_STATUSES = ("ok", "over_budget", "unavailable")


def _bar_rects(patches, horizontal: bool) -> list[tuple[float, float, float, float]]:
    """一个柱容器里可见柱的 `(底, 顶, 位置中心, 柱宽)`，按柱长那一维取。

    竖柱的底是 `get_y()`、横柱是 `get_x()`：`Rectangle` 存的是锚点 + 有符号的高 / 宽，负值柱
    `bar(x, -3)` 的锚点仍是 0、高是 -3，所以「底」就是锚点，不是包围盒的下沿。"""
    out = []
    for p in patches:
        if horizontal:
            base, length = float(p.get_x()), float(p.get_width())
            width = float(p.get_height())
            center = float(p.get_y()) + width / 2.0
        else:
            base, length = float(p.get_y()), float(p.get_height())
            width = float(p.get_width())
            center = float(p.get_x()) + width / 2.0
        out.append((base, base + length, center, abs(width)))
    return out


#: 堆叠判定「端点相等 / 同一位置」的相对容差：乘的是**这一组柱自己的数值量级**（`_BarTops`），没有绝对下限——
#: 固定的绝对下限会让柱高 3e-10 的整组柱「处处相等」，把最底层也当成上层（Codex #2124）
_STACK_REL_TOL = 1e-9


def _scale_of(values) -> float:
    """一组数的量级：有限值里最大的绝对值（全是 0 / 没有有限值时为 0，容差随之为 0，即精确相等）。"""
    return max((abs(v) for v in values if math.isfinite(v)), default=0.0)


class _BarTops:
    """所有容器柱顶的索引：按位置中心排序，查「某个位置上有没有别的容器的柱顶正好在这个高度」只二分一次。

    柱数受配额约束（`FINGERPRINT_BUDGET` 量级），逐对比较是平方级，每次 override 都要重量一次，所以必须是
    O(n log n)。容差按这一维这一组柱的量级取相对比例：长度方向看所有底 / 顶，位置方向看所有中心与柱宽，
    同一张图整体放大 1e9 倍结论不变。"""

    def __init__(self, rects: list[list[tuple[float, float, float, float]]]) -> None:
        import bisect  # noqa: PLC0415

        self._bisect = bisect
        flat = [r for rs in rects for r in rs]
        self._len_tol = _STACK_REL_TOL * _scale_of(v for b, t, _c, _w in flat for v in (b, t))
        self._pos_tol = _STACK_REL_TOL * max(
            _scale_of(c for _b, _t, c, _w in flat), _scale_of(w for _b, _t, _c, w in flat)
        )
        entries = sorted(
            (center, top, k)
            for k, rs in enumerate(rects)
            for _base, top, center, _w in rs
            if math.isfinite(top) and math.isfinite(center)
        )
        self._centers = [e[0] for e in entries]
        self._entries = entries

    def has_top(self, center: float, height: float, skip: int) -> bool:
        if not (math.isfinite(center) and math.isfinite(height)):
            return False
        i = self._bisect.bisect_left(self._centers, center - self._pos_tol)
        while i < len(self._entries) and self._entries[i][0] <= center + self._pos_tol:
            _c2, top2, k2 = self._entries[i]
            if k2 != skip and abs(height - top2) <= self._len_tol:
                return True
            i += 1
        return False


def _stacked_on_others(rects, k: int, tops: _BarTops) -> bool:
    """第 k 个容器的**每一根**柱都正好叠在另一个容器某根柱的顶上（同一位置）——堆叠柱的上层。

    上层的底各不相同时本来就没有共同基线；这里兜的是「下层柱高全相同」时上层底恰好统一的那种，
    它的「基线」是下层的顶，不是柱长的起点，不判。"""
    return all(tops.has_top(center, base, k) for base, _top, center, _w in rects)


def _length_in_data(patches, axis_index: int, data) -> bool:
    """柱长那一维是否真的经过这根轴的 `transData`（V-001 同一判据 `contains_branch_seperately`）。

    `bar(..., transform=ax.transAxes)` 或 `get_xaxis_transform()` 这种长度在轴坐标里的柱，与 `ylim` 无关，
    截不掉；混合变换只要长度那一维是数据坐标就照常判（Codex #2124）。说不出来的当作不经过，不判。"""
    try:
        return all(p.get_transform().contains_branch_seperately(data)[axis_index] for p in patches)
    except Exception:  # noqa: BLE001
        return False


def bar_baseline(ax, budget: list[int]) -> dict | None:
    """线性轴上柱的共同基线的只读事实（V-002；不进 `editable`、不进文档，同 `scale_domain`）。

    只在这根轴上有**可见**的 `BarContainer`（`bar` / `barh` / `hist`）时出现，按柱长那一维分：竖柱记 `y`、
    横柱（`orientation == "horizontal"`）记 `x`：`{"y": {"status": "ok", "baselines": [{"value": 0.0, "bars": 2}]}}`。
    `baselines` 只收**有共同基线**的容器——容器里所有可见柱的底（有限值）精确相等；浮动柱 / 甘特图（底各不相同）、
    堆叠柱的上层（`_stacked_on_others`）不收。底相同的容器合并成一项、柱数相加，按首次出现排序；数值不舍入。

    事实**只有基线**：轴范围与尺度由规则从同一个 axes 元素的 `xlim` / `ylim` / `xscale` / `yscale` 读，
    所以在检查器里改 `ylim` 不改事实、只改结论。只判直角坐标轴（`ax.name == "rectilinear"`，twin / inset 都是）：
    3D 的 `bar`、极坐标的玫瑰图也是 `BarContainer`，但「柱底」在那里不是同一个概念，不发。柱长那一维不经过
    `transData` 的容器（`transform=ax.transAxes`、`get_xaxis_transform()` 上的竖柱）与轴范围无关，不收（`_length_in_data`）。

    `budget` 与数据指纹同一个上限（`FINGERPRINT_BUDGET`），是**第三份**计数器（与指纹、`scale_domain` 各自独立）；
    按柱数扣，超出写 `over_budget` 且不扣；说不出方向（手工构造的 `BarContainer` 没有 `orientation`）或量的时候
    抛错写 `unavailable`，规则见到这两种一律不判。"""
    try:
        if getattr(ax, "name", "") != "rectilinear":
            return None
        containers = [c for c in ax.containers if isinstance(c, BarContainer)]
    except Exception:  # noqa: BLE001 —— 自定义 Axes 什么都可能抛；量不了就不发
        return None
    groups: dict[str, list[list]] = {"x": [], "y": []}
    unknown = False
    try:
        data = ax.transData
        for c in containers:
            patches = [p for p in c.patches if p.get_visible()]
            if not patches:
                continue
            orient = getattr(c, "orientation", None)
            if orient not in ("vertical", "horizontal"):
                unknown = True
                continue
            dim = "y" if orient == "vertical" else "x"
            # 柱长不在数据坐标里（transAxes / 轴坐标混合变换）：与这根轴的范围无关，这个容器不发基线
            if _length_in_data(patches, 1 if dim == "y" else 0, data):
                groups[dim].append(patches)
    except Exception:  # noqa: BLE001
        unknown = True
    if unknown:
        return {"x": {"status": "unavailable"}, "y": {"status": "unavailable"}}
    out: dict[str, dict] = {}
    for dim in ("x", "y"):
        conts = groups[dim]
        if not conts:
            continue
        size = sum(len(ps) for ps in conts)
        if size > budget[0]:
            out[dim] = {"status": "over_budget"}
            continue
        budget[0] -= size
        try:
            rects = [_bar_rects(ps, dim == "x") for ps in conts]
            tops = _BarTops(rects) if len(rects) > 1 else None
            baselines: list[dict] = []
            for k, rs in enumerate(rects):
                bases = [b for b, _t, _c, _w in rs]
                if not all(math.isfinite(b) for b in bases) or any(b != bases[0] for b in bases):
                    continue  # 浮动柱 / 甘特图 / 底里有 NaN：没有共同基线，不判
                if tops is not None and _stacked_on_others(rs, k, tops):
                    continue
                value = bases[0] + 0.0  # -0.0 → 0.0
                hit = next((e for e in baselines if e["value"] == value), None)
                if hit is None:
                    baselines.append({"value": value, "bars": len(rs)})
                else:
                    hit["bars"] += len(rs)
            out[dim] = {"status": "ok", "baselines": baselines}
        except Exception:  # noqa: BLE001
            out[dim] = {"status": "unavailable"}
    return out or None


_MIN_HIT_PX = 4.0  # 扁平元素最小命中厚度（display 像素）

#: 3D 轴上登记的数据图元的角色（ADR 0135）；`_refresh_hidden_3d_projections` 只看这几种。
_DATA_ROLES_3D = ("line", "fill", "scatter", "collection", "linecoll")


def _finite_geometry(entry: dict) -> bool:
    """entry 里的几何字段全是有限值。见 `build_manifest` 里那道总闸的说明。"""
    for field in (
        "bbox",
        "anchor",
        "arrow_endpoints",
        "geometry",
        "clip_bbox",
        "shape_bounds",
        "shape_min_size",
    ):
        v = entry.get(field)
        if v is None:
            continue
        for x in _flatten_numbers(v):
            if not math.isfinite(x):
                return False
    return True


def _flatten_numbers(v):
    """任意嵌套结构里的所有数字（bool 不算——它不是几何）。"""
    if isinstance(v, dict):
        v = list(v.values())
    if isinstance(v, (list, tuple)):
        for item in v:
            yield from _flatten_numbers(item)
    elif isinstance(v, (int, float)) and not isinstance(v, bool):
        yield float(v)


def _finite_box(bb) -> bool:
    """包围盒的四个数都是有限值。

    matplotlib 3.8 的 `PolyCollection.get_window_extent()` 回的是 **-inf**
    （空 Bbox 的默认值），而不是零尺寸框——只判 `width <= 0` 会误以为
    「这是个扁平元素」而不是「这个 artist 根本没给出框」。
    """
    try:
        return all(math.isfinite(v) for v in (bb.x0, bb.y0, bb.x1, bb.y1))
    except (TypeError, ValueError):
        return False


def _probe_autoscale_expected(ax, autoscale: dict[str, bool]) -> dict[str, list[float]]:
    """非破坏地探出 `ax.autoscale_view()` 此刻会给 x / y 的范围（只含 autoscale 开着的方向）。

    `autoscale_view` 的内部 `handle_single_axis` 在**调用时**才取 `self.set_xbound` / `self.set_ybound`，所以临时在实例上挂
    捕获函数遮住它们，范围就被截下来而不写进图。除 `set_bound` 外它不改任何状态（matplotlib 3.8 / 3.10 / 3.11 的源码：只有
    `tight is not None` 才写 `_tight`，这里传 None；其余是只读的 dataLim / sticky / locator 计算）。`finally` 里还原实例属性（原本就有的放回，没有的删掉）。
    任何一步失败、或结果非有限 → 返回空（没证据）。"""
    got: dict[str, list[float]] = {}

    def capture(axis):
        def _set(lo, hi=None, **_kw):
            if hi is None:  # set_xbound((lo, hi)) 的元组写法
                lo, hi = lo
            got[axis] = [float(lo), float(hi)]

        return _set

    want = {a for a, on in autoscale.items() if on and a in ("x", "y")}
    if not want or not callable(getattr(ax, "autoscale_view", None)):
        return {}
    sentinel = object()
    saved: dict[str, object] = {}
    try:
        inst = ax.__dict__  # 无 __dict__（__slots__）→ AttributeError → 没证据
        for a in want:
            name = f"set_{a}bound"
            saved[name] = inst.get(name, sentinel)
        for a in want:
            setattr(ax, f"set_{a}bound", capture(a))
        ax.autoscale_view(scalex="x" in want, scaley="y" in want)
    except Exception:  # noqa: BLE001 —— 版本不支持 / 非常规 axes：没证据
        return {}
    finally:
        # 实例上原本挂着的自定义 set_[xy]bound 要放回去，没有才删（探测不许改图）
        inst_dict = getattr(ax, "__dict__", None)
        if inst_dict is not None:
            for name, old in saved.items():
                if old is sentinel:
                    inst_dict.pop(name, None)
                else:
                    inst_dict[name] = old
    out: dict[str, list[float]] = {}
    for a, (lo, hi) in got.items():
        if math.isfinite(lo) and math.isfinite(hi):
            out[a] = [min(lo, hi), max(lo, hi)]
    return out


def _collection_datalim(artist):
    """Collection 自己不给包围盒时，用**数据范围**换算 display 框；不适用返回 None。

    散点（PathCollection）当年就栽在这里——`Artist.get_window_extent` 对集合
    是空框，散点根本进不了 manifest。同一个坑在 **matplotlib 3.8** 上更宽：
    那一版 `fill_between` / `fill_betweenx` / `stackplot` 出的 PolyCollection
    的 window extent 是 `-inf`，于是**整片填充区在界面上不存在**（3.10+ 换成
    了 `FillBetweenPolyCollection`，自带可用的框，所以只在旧版本上发作）。
    CompatBench 的 minimum 档（matplotlib 3.8.4）是这么把它抓出来的：
    `art_fill_between` 是 Tier 1。

    **这里不再排除标量映射的集合**。那句 `get_array() is not None` 是**登记期**
    的判据（当年映射的集合根本不进元素表），不是几何判据——它们现在照常登记，
    再把它们的包围盒挡回去只会让 pcolormesh 退回 tightbbox（= 整块子图）。
    能不能编辑由 `overrides.collection_caps()` 说了算，与量框无关。
    """
    if not isinstance(artist, Collection):
        return None
    ax = getattr(artist, "axes", None)
    try:
        if ax is None:
            # 挂在整张图上的集合（`fig.add_artist(LineCollection(..., transform=fig.transFigure))`）：
            # 没有 transData：拿它自己的 transform 当「数据坐标系」问同一个函数，再换回显示坐标
            if artist.get_figure() is None:
                return None
            own = artist.get_transform()
            bb = own.transform_bbox(artist.get_datalim(own))
        elif _layout_anchored_artist(artist, ax):
            # 子图里位置不是数据的集合（transAxes 手画的图例点、线组）：`get_datalim(transData)`
            # 是空框，从前退回 tightbbox = 整块子图，点子图里任何地方都选中它。量它自己的落位，
            # 与拖动同一把尺；散点再算上 marker 的大小（单点散点不至于零面积）
            bb = pathgeom.layout_ink_extent(artist)
        else:
            bb = ax.transData.transform_bbox(artist.get_datalim(ax.transData))
    except Exception:  # noqa: BLE001
        return None
    if bb is None or not _finite_box(bb) or (bb.width == 0 and bb.height == 0):
        return None
    # transform_bbox preserves endpoint order. An inverted data axis reverses
    # the endpoints in display space without changing which area is occupied.
    if bb.width < 0 or bb.height < 0:
        return Bbox.from_extents(bb.xmin, bb.ymin, bb.xmax, bb.ymax)
    return bb


def _text_pin_side(t: Text) -> str:
    """文字排版框在**字自己的坐标系**里被钉住的那条边：`top` / `bottom` / `center` / `baseline`。

    厚度（垂直于阅读方向）变了，钉住的边不动。`rotation_mode="anchor"`（纵轴标题）先在字的坐标系里对齐再转，
    看 `va`；默认模式对**转后的外接框**对齐，纵排时厚度在屏幕 x 方向，看 `ha`，且转 90° 时屏幕左 = 字的上。"""
    rot = int(round(float(t.get_rotation() or 0.0))) % 360
    va, ha = t.get_verticalalignment(), t.get_horizontalalignment()
    if t.get_rotation_mode() == "anchor" or rot in (0, 180):
        side = {"top": "top", "bottom": "bottom", "baseline": "baseline"}.get(va, "center")
        if t.get_rotation_mode() != "anchor" and rot == 180:
            side = {"top": "bottom", "bottom": "top"}.get(side, side)
        return side
    if ha == "center":
        return "center"
    left_is_top = rot == 90
    return "top" if (ha == "left") == left_is_top else "bottom"


def _math_path_metrics(s: str, prop):
    """`MathTextParser("path")` 在 72 dpi 下的 (宽, 高, 下行)——矢量预览 / PDF / SVG 排公式用的那一份（单位 pt）。"""
    from matplotlib.mathtext import MathTextParser

    return MathTextParser("path").parse(s, 72, prop)


def _cjk_glyph_overhang(t: Text, bb, renderer, *, pdf_text=False):
    """含中日韩字的单行文字：把排版框补成**字真正画出来的那块**（ADR 0086 同一条「框跟着墨迹」）。

    matplotlib 排一行字时，行的下行取 `max(这行字自己的, "lp" 的)`，`"lp"` 用的是**正文脸**（Times 这类西文字体）——
    而汉字落在回退脸上，画的时候用的是**这串字自己**的下行（Agg 的 `draw_text` 与量字同一个 `get_descent`）。
    于是基线按西文的下行定、字却按汉字自己的上下行画：Times 粗体 9 pt 的「背景」下行 8 px、汉字只有 3 px，
    字比排版框整体高出 5 px——横排是上缘探出框外，纵排（旋转 90°）就是字的一侧探出框外，选中框比字窄。
    量法：不碰 matplotlib 的私有排版，用渲染器对这串字的量法（`get_text_width_height_descent`，分段排武装时
    也走它）得到「画出来」的基线上 / 下两段，与排版框在同一基线坐标里（转角 0、基线对齐的探针）比较，
    上下两缘各按差值挪到字的实际范围（斜放只补不缩）。没有汉字、多行、公式、wrap 的原样不动，西文文字的框字节不变。"""
    try:
        s = t.get_text()
        if (
            not isinstance(s, str)
            or "\n" in s
            or t.get_usetex()
            or t.get_wrap()
            or not _finite_box(bb)
        ):
            return bb
        is_math = bool(t.get_parse_math() and mcbook.is_math_text(s))
        if not is_math and not mixedtext.CJK_CHAR.search(s):
            return bb  # 西文纯文字：字都在排版框里，框字节不变
        fig = pathgeom.root_figure(t.get_figure())
        if fig is None:
            return bb
        # 排版框在基线坐标里的上下两段：转角 0、基线对齐的探针（只用公开 API，不碰私有 `_get_layout`）
        probe = mtext.Text(
            0,
            0,
            s,
            fontproperties=t.get_fontproperties().copy(),
            parse_math=is_math,
            rotation=0,
            horizontalalignment="left",
            verticalalignment="baseline",
        )
        probe.set_transform(IdentityTransform())
        probe.set_figure(fig)
        lay = mtext.Text.get_window_extent(probe, renderer)
        if is_math:
            # 公式：Agg 量出的高 / 下行是**逐像素取整**的，随分辨率变（同一串 9 pt 粗体公式 72 / 300 / 600 dpi 下厚度
            # 12.0 / 9.1 / 8.5 pt），而预览与导出（PDF / SVG 的路径解析、300 dpi 的 PNG）落笔时排的是另一个分辨率的版——
            # 纵排标题右缘钉在轴旁，厚度多出来的那截全落在左边，字就探出框外。框改按矢量路径解析（`MathTextParser("path")`，
            # 预览 / PDF / SVG 用的那一份）排：高 / 下行取它的，"lp" 仍取渲染器的（非公式）。
            ratio = float(fig.dpi) / 72.0  # 排版框的单位是图的 dpi（渲染器自己的 dpi 可以不同）
            _pw, ph, pd = (v * ratio for v in _math_path_metrics(s, t.get_fontproperties())[:3])
            _lw, lp_h, lp_d = renderer.get_text_width_height_descent(
                "lp", t.get_fontproperties(), False
            )
            true_below = max(pd, lp_d)
            up = (max(ph, lp_h) - true_below) - float(lay.y1)
            down = true_below + float(lay.y0)
            # 这回是排版框**自己**的厚度变了（不是字相对框偏了）：对齐的那条边不动，多出 / 少掉的全落在另一侧
            total = up + down
            pin = _text_pin_side(t)
            if pin == "top":
                up, down = 0.0, total
            elif pin == "bottom":
                up, down = total, 0.0
            elif pin == "center":
                up = down = total / 2
        else:
            if pdf_text:
                # PDF 原字号度量决定布局和基线。小字号的回退字形高度与下行有量化误差，
                # 选中轮廓只取矢量路径的上下沿（pt），不改变排版宽度、锚点或导出。
                _w, h_pt, d_pt = text_to_path.get_text_width_height_descent(
                    s, t.get_fontproperties(), False
                )
                h, d = renderer.points_to_pixels(h_pt), renderer.points_to_pixels(d_pt)
            else:
                _w, h, d = renderer.get_text_width_height_descent(s, t.get_fontproperties(), False)
            up = (h - d) - float(lay.y1)  # 字在基线以上比排版框多（正）/ 少（负）的
            down = d + float(
                lay.y0
            )  # 字在基线以下比排版框多（正）/ 少（负）的（lay.y0 = -排版下行）
        theta = math.radians(t.get_rotation() or 0.0)
        ux, uy = -math.sin(theta), math.cos(theta)  # 文字「上」方向（display，y 向上）
        axis_aligned = min(abs(ux), abs(uy)) < 1e-6
        if (
            not axis_aligned
        ):  # 斜放：外接框只会补不会缩（缩要知道转后矩形的四角）；公式的钉边规则也只给正放 / 竖放
            if is_math:
                return bb
            up, down = max(up, 0.0), max(down, 0.0)
        # 公式：框就是排版框，字都落在里面（框含一段空的下行）时不动，只在字探出框外时才校正；
        # 汉字：框跟着字的实际范围走，与回退脸 / 西文脸的下行谁大无关（换了字体组合，框一样贴字）
        if (max(up, down) < 0.5) if is_math else (abs(up) < 0.5 and abs(down) < 0.5):
            return bb
        x0, x1, y0, y1 = float(bb.x0), float(bb.x1), float(bb.y0), float(bb.y1)
        for amount, sx, sy in ((up, ux, uy), (down, -ux, -uy)):  # 上缘沿 u、下缘沿 -u 挪
            if sx > 0:
                x1 += amount * sx
            elif sx < 0:
                x0 += amount * sx
            if sy > 0:
                y1 += amount * sy
            elif sy < 0:
                y0 += amount * sy
        if x1 <= x0 or y1 <= y0:
            return bb
        return Bbox.from_extents(x0, y0, x1, y1)
    except Exception:  # noqa: BLE001 — 量不出就交回排版框，不另作主张
        return bb


def _text_ink_extent(t: Text, bb, renderer, *, pdf_text=False):
    """文字元素的框 = **它自己画出来的那块**：字 + 它的底框（`bbox=dict(...)`），不含注释箭头。

    `Text.get_window_extent` 只量字形的排版框，底框（`FancyBboxPatch`，带 pad、圆角）
    伸在它外面——一段带底框的文字，点在底色上选不中它，选中框也只圈着字，框外那圈
    底色看着像另一个东西。`Annotation.get_window_extent` 反过来把**箭头**也并进来：
    「peak」两个字的选中框一直伸到箭头尖，点箭头与文字之间的空白也选中这段字，而
    箭头自己是另一个元素（`texts_j.arrow`）。两处都换成画出来的那块（ADR 0086）。

    `bb` 是 artist 自己量的那一个：注释在 `annotation_clip` 下不画时它回 `Bbox.unit()`
    等不可用的框，这种情况原样交回，不另作主张。
    """
    from matplotlib.transforms import Bbox

    # 躺在底面上的字自己量的就是投影后的全部墨迹（含底框）；下面两步按平面排版算，套上去就偏了。
    if getattr(t, "tavotto_projected", False):
        return bb
    if isinstance(t, Annotation):
        if t.arrow_patch is None or not t.get_visible() or not t._check_xy(renderer):  # noqa: SLF001
            base = bb
        else:
            base = Text.get_window_extent(t, renderer)
    else:
        base = bb
    base = _cjk_glyph_overhang(t, base, renderer, pdf_text=pdf_text)
    patch = t.get_bbox_patch()
    if patch is None or not patch.get_visible() or not _finite_box(base):
        return base
    try:
        pb = patch.get_window_extent(renderer)
    except Exception:  # noqa: BLE001 — 底框量不出就只报字
        return base
    if not _finite_box(pb) or (pb.width <= 0 and pb.height <= 0):
        return base
    return Bbox.union([base, pb])


def _padded_bbox(bb, W: float, H: float, min_hit: float = _MIN_HIT_PX) -> list[float]:
    """display Bbox → figure 分数（top-origin），零厚度的边垫到可点中。"""
    w = max(float(bb.width), min_hit)
    h = max(float(bb.height), min_hit)
    x0 = float(bb.x0) - (w - float(bb.width)) / 2
    y1 = float(bb.y1) + (h - float(bb.height)) / 2
    return [x0 / W, 1.0 - y1 / H, w / W, h / H]


def _collection_bbox(coll, renderer):
    """Collection 的 display 包围盒——**全仓库唯一一处**；量不出来返回 None。

    三级判据，先精确后兜底：

    1. ``get_window_extent(renderer)``——`fill_between` / `quiver` /
       `violinplot` 的多边形自己就给得出有限框，原样用（包围盒一个像素不变，
       写回自检比的就是这个框）；
    2. ``get_datalim(transData)`` 换算——**多数 Collection 的 window extent 是
       无穷大空框**（`Bbox([[inf, inf], [-inf, -inf]])`，实测 `hlines` /
       `eventplot` / `contour` / `scatter` / `pcolormesh`… 都是）。数据范围是
       它们真正画在哪儿的权威来源；
    3. ``get_tightbbox(renderer)``——连数据范围都解不出时（非 data 坐标系的
       集合）的最后一手。

    ## 为什么 datalim 必须排在 tightbbox **之前**

    `get_tightbbox` 会与 artist 的裁剪框求交，而稀疏集合的裁剪框就是**整块
    子图**——实测（4×3 in / 100 dpi，子图 x[50,360] y[33,264]）：

        hlines      tightbbox x[ 50,360] y[ 33,264]   datalim x[81,143] y[128,128]
        eventplot   tightbbox x[ 50,360] y[ 33,264]   datalim x[81,143] y[229,245]
        contour     tightbbox x[ 50,360] y[ 33,264]   datalim x[267,329] y[182,237]

    前端的命中与框选用的正是 manifest 的 bbox（没有路径几何的元素只有它，
    见 `web/src/canvas/interactions.ts`），而普通元素的命中代价低于 axes
    ——拿整块子图当命中框的后果是**点子图里任何一处空白都会选中这条参考线，
    框选也几乎必然把它圈进去**。这不是「偏大一点」，是让同一张图上其余元素
    全都难以选中。

    ## 为什么这个函数必须是唯一出处

    这里从前有三份实现：散点分支自己拼一次 datalim、Collection 分支走
    window_extent→tightbbox、`else` 分支再挂一次 `_collection_datalim`
    （Collection 永远走不到它，是死代码）。于是「散点的命中框」与「参考线的
    命中框」按两套规则算，而两套规则会各自演进——这正是 §单一权威 要挡的
    那类分叉。SeriesGroup 的成员（误差棒的横杠、茎）也问同一个函数。
    """

    def _ok(bb):
        if bb is None:
            return False
        w, h = float(bb.width), float(bb.height)
        return (
            w == w
            and h == h  # NaN 自比不等
            and abs(w) != float("inf")
            and abs(h) != float("inf")
            and (w > 0 or h > 0)
        )

    try:
        bb = coll.get_window_extent(renderer)
    except Exception:  # noqa: BLE001
        bb = None
    if _ok(bb):
        return bb
    bb = _collection_datalim(coll)
    if _ok(bb):
        return bb
    try:
        bb = coll.get_tightbbox(renderer)
    except Exception:  # noqa: BLE001
        return None
    return bb if _ok(bb) else None


def _clip_extents(artist):
    """artist 真正被裁到的 display 矩形 `(x0, y0, x1, y1)`；不裁 / 说不清回 None。

    **判据有两个维度，缺一不可**（matplotlib 3.10.8 实测，见本函数的看护用例）：

    * `get_clip_on()` 为 **False** 时 `get_clip_box()` **照样是子图框**——
      `Axes.text()` 默认就是这个组合（`clip_on=False` + clipbox = `ax.bbox`）。
      只看框，会把「真的画到图幅外的标注」当成被裁住了而放行；
    * `get_clip_on()` 为 **True** 时框却可能整个是 None——标题 / 轴标题 / 图例 /
      刻度线 / spine / axes patch 全是这样（`Artist._clipon` 默认 True，
      `_clipbox` 默认 None）。只看开关，会把它们当成裁进了子图里而放行。

    这两个维度正是 matplotlib 自己在 `Artist.get_tightbbox` 里用的那一对，
    这里照它的语义求交（clip box ∩ clip path 的包围盒）。直角的
    `set_clip_path(Rectangle)` 会被 matplotlib 折成 clipbox（`get_clip_path()`
    回 None）；只有非矩形（圆形…）才留下一条真 path，取它的**包围盒**是保守
    方向——框大于真实可见区，宁可多报也不漏报。

    说不出裁到哪就回 None（= 当作不裁）。**这个方向是有意的**：这条事实唯一
    的消费者是「元素超出图幅」那条阻断级检查，多报一次是误伤，漏报一次是
    静默丢内容。
    """
    try:
        if not artist.get_clip_on():
            return None
        box = artist.get_clip_box()
        path = artist.get_clip_path()
    except (AttributeError, TypeError):
        return None  # 伪元素（刻度组 / 色条代理…）问不出裁剪，当作不裁
    boxes = []
    if box is not None:
        boxes.append(box)
    if path is not None:
        try:
            boxes.append(path.get_fully_transformed_path().get_extents())
        except Exception:  # noqa: BLE001
            return None
    if not boxes:
        return None
    try:
        x0 = max(float(b.xmin) for b in boxes)
        y0 = max(float(b.ymin) for b in boxes)
        x1 = min(float(b.xmax) for b in boxes)
        y1 = min(float(b.ymax) for b in boxes)
    except (AttributeError, TypeError, ValueError):
        return None
    if not all(math.isfinite(v) for v in (x0, y0, x1, y1)):
        return None
    return x0, y0, x1, y1


def _fold_into_clip(artist, bb):
    """display Bbox 折进 artist 真正被裁到的矩形（画出来的那部分）；返回 `(bb, folded, outside)`。

    `folded`：bb 已被收窄到画出来的部分。`outside`：artist 受裁剪、且**整个**落在裁剪框
    外（画出来的部分为空，bb 原样回）。「不受裁剪」与「完全在外」两种情形 `folded` 都是
    False，只有 `outside` 能区分——调用方（系列并集）据此排除完全被裁掉的成员，别靠比较
    bbox 是否相等来猜。

    **选中框 / 命中框 / 对齐吸附的参考框只该罩住看得见的墨迹。** 柱子从 y=0 画起而
    `set_ylim(bottom=正数)` 时，`Rectangle.get_window_extent` 是**未裁剪**的整根柱，
    选中框能从柱顶一直伸到图幅之外（2026-10 Windows 用户：分组柱状图的「柱 7」）。
    裁剪的判据只有 `_clip_extents` 一处（`get_clip_on` 与 `get_clip_box` /
    `get_clip_path` 两个维度）；`clip_on=False` 的不裁。

    **只有 Patch（柱 / 色块 / 多边形）调它**：它们的框就是墨迹，折进去不丢任何东西。
    曲线 / 散点 / 集合的 bbox 刻意保持**未裁剪的数据范围**——扁平线垫出来的可点宽度
    不能被子图框削掉，预检 `test_manifest_clip_bbox` 的负对照也靠这个口径（摘掉
    `clip_bbox` 后离群点必须重新被报）。离群曲线的选中框仍可能伸出图幅，见 PR 说明
    「未验证范围」。

    **画出来的部分为空**（整个元素落在裁剪框外，什么都看不见）时**不折**，原样回
    `(bb, False, True)`：元素仍留在元素树里、仍可从那里选中与改属性，选中框如实指到它
    数据所在的位置，好过塌成一个零面积的点（或让它从元素表里凭空消失）。命中不受影响
    ——`geometry.clip` 本来就把裁剪框外的点判为不中。
    """
    ext = _clip_extents(artist)
    if ext is None:
        return bb, False, False
    try:
        x0, y0 = max(float(bb.x0), ext[0]), max(float(bb.y0), ext[1])
        x1, y1 = min(float(bb.x1), ext[2]), min(float(bb.y1), ext[3])
    except (AttributeError, TypeError, ValueError):
        return bb, False, False
    # 退化（扁平线正好压在裁剪边上）用 `<` 判：零厚度的交仍是「画出来的那条线」
    if x1 < x0 or y1 < y0:
        return bb, False, True
    return Bbox.from_extents(x0, y0, x1, y1), True, False


def _clip_bbox(artist, W: float, H: float):
    """元素的裁剪框（figure 分数、top-origin，与 bbox 同一套坐标）；不裁回 None。

    **这是另一条事实，不是 bbox 的替身。** 这里回答的只有一个问题：导出时
    **图幅边界**处会不会静默丢内容，消费者是 `preflight` 的 `element-outside-figure`
    与 `interference`。bbox 自己则在登记处经 `_fold_into_clip` 折进同一个裁剪矩形
    （选中框 / 命中框只罩画出来的那部分），两处共用 `_clip_extents` 一个判据。

    裁剪框把整幅图都包住时不发——那等于什么都没裁掉，发出去只是噪音。
    """
    if isinstance(artist, SeriesGroup):
        members = _series_parts(artist)
        rects = [_clip_extents(m) for m in members]
        if not rects or any(r is None for r in rects):
            # 有一个成员不被裁 = 这组整体有内容能画到框外，别声称它被裁住了
            return None
        ext = (
            min(r[0] for r in rects),
            min(r[1] for r in rects),
            max(r[2] for r in rects),
            max(r[3] for r in rects),
        )
    else:
        ext = _clip_extents(artist)
    if ext is None:
        return None
    x0, y0, x1, y1 = ext
    rect = [x0 / W, 1.0 - y1 / H, (x1 - x0) / W, (y1 - y0) / H]
    if rect[0] <= 0.0 and rect[1] <= 0.0 and rect[0] + rect[2] >= 1.0 and rect[1] + rect[3] >= 1.0:
        return None
    return rect


def _clear_text_metrics_cache(renderer) -> None:
    """清掉 matplotlib 记在这个渲染器上的文字度量缓存（键里**不含度量方式**）。

    两代实现都要认：3.11 起是每个渲染器一份 lru（`_get_text_metrics_function`），只清
    这一份；3.8 / 3.10 是一份全局 lru（`_get_text_metrics_with_cache_impl`），只能整份清。
    认不出时宁可什么都不做也不抛——代价是量到旧值，由 `test_manifest_vector_text_metrics`
    在三档 matplotlib 上看着。
    """
    per_renderer = getattr(mtext, "_get_text_metrics_function", None)
    if per_renderer is not None:
        per_renderer(renderer).cache_clear()
        return
    impl = getattr(mtext, "_get_text_metrics_with_cache_impl", None)
    if impl is not None:
        impl.cache_clear()


# An SVG renderer uses 100 pt text metrics even for a small font. PDF
# measures at the actual size. At 8 pt a missing math descent can move
# the first line of a two-row legend by more than a point. Use the same
# PDF measurements as the real draw, including mixed-script advances.
def _with_pdf_text(measure):
    from matplotlib.backends.backend_pdf import RendererPdf

    pdf = RendererPdf(None, 72, 1, 1)

    def vector_measure(s, prop, ismath):
        if ismath == "TeX":
            return measure(s, prop, ismath)
        return pdf.get_text_width_height_descent(s, prop, ismath)

    return vector_measure


_SVG_OWNER = ContextVar("pdf_text_svg_owner", default=None)


@contextmanager
def svg_text_metrics(state: FigState):
    """Match the defining PDF during SVG paint and the following hit test (ADR 0098)."""
    owner = object() if state.pdf_text_metrics else None
    with ExitStack() as restore:
        restore.callback(_SVG_OWNER.reset, _SVG_OWNER.set(owner))
        if owner is None:
            yield
            return

        from matplotlib.backends.backend_svg import RendererSVG
        from matplotlib.layout_engine import PlaceHolderLayoutEngine

        fig = state.fig
        original = fig.draw
        active = True

        @wraps(original)
        def draw(renderer, *args, **kwargs):
            # print_figure solves tight/constrained layout before paint. Changing
            # the ruler during that solve moves axes on the NEXT PDF/PNG save.
            # Matplotlib sets the layout engine to 'none' for the final draw.
            if active and _SVG_OWNER.get() is owner and getattr(renderer, "figure", None) is fig:
                layout = fig.get_layout_engine()
                vector = getattr(renderer, "_vector_renderer", None)
                if (layout is None or type(layout) is PlaceHolderLayoutEngine) and isinstance(
                    vector, RendererSVG
                ):
                    # Keep Agg rasterization native. A callback can retain the
                    # renderer, so undo both the method and cached extents.
                    measure = _with_pdf_text(vector.get_text_width_height_descent)
                    restore.callback(_clear_text_metrics_cache, renderer)
                    restore.enter_context(
                        mcbook._setattr_cm(vector, get_text_width_height_descent=measure)
                    )  # noqa: SLF001
            return original(renderer, *args, **kwargs)

        # Only this Figure. Other saves keep their original renderer factory.
        restore.enter_context(mcbook._setattr_cm(fig, draw=draw))  # noqa: SLF001
        try:
            yield
        finally:
            # A callback may hold both a copy of this context and fig.draw.
            active = False


def _measure_like_vector(renderer, *, pdf_text=False) -> None:
    """让这个 Agg 渲染器按**矢量输出的那把尺**量文字（实例属性，调用方负责撤掉）。

    画布上挂的是矢量 SVG（`svg.fonttype='path'`，字形经 `TextToPath` 在 100 pt、
    不带 hinting 下度量），导出的 PDF 同样不带 hinting；而 Agg 在文档 dpi（通常 100）
    下量的是 hinting 后、按像素取整的字形。小字差得很多：6.9 pt 的图例高 0.135 vs
    0.121（figure 分数，#576）。锚在预设位置的图例、tight 布局这类**位置取决于文字
    尺寸**的东西因此在 manifest 里落在别处——拖一下写成绝对位置就跳。

    默认与 SVG 共用 `TextToPath`。PDF 原稿的文字按原字号测量，避免 SVG 先以
    100 pt 取整再缩放造成错位。图例子项的临时排版也须使用同一套度量。
    这不保证随后的 SVG draw 不会重排布局；最终预览几何还须经 `capture_preview_manifest`
    按实际 draw 量。usetex 的文字两边本来就同走 dvi，不动。
    """
    agg = renderer.get_text_width_height_descent
    vector = text_to_path.get_text_width_height_descent
    if pdf_text:
        vector = _with_pdf_text(vector)

    def measure(s, prop, ismath):
        if ismath == "TeX":
            return agg(s, prop, ismath)
        w, h, d = vector(s, prop, ismath)
        k = renderer.points_to_pixels(1.0)
        return w * k, h * k, d * k

    renderer.get_text_width_height_descent = measure


# 初次给捕获的图建状态时，Matplotlib 会用几十组不同的字体属性遍历同一份
# 注册表。只复用其中反复出现的两个标量评分。候选、顺序、平局、告警和
# 实际选脸始终交给原来的 findfont（包括用户自己装的解析器）。
_FONT_SCORE_SCOPE = threading.Lock()
_FONT_SCORERS = {
    name: vars(font_manager.FontManager).get("score_" + name) for name in ("weight", "stretch")
}


def _memo_font_score(original, manager, table, thread):
    cache = {}
    missing = object()

    @wraps(original)
    def score(self, *args, **kwargs):
        if self is not manager or threading.get_ident() != thread or kwargs or len(args) != 2:
            return original(self, *args, **kwargs)
        a, b = args
        mapping = getattr(font_manager, table, None)
        if type(mapping) is not dict or type(a) not in (str, int) or type(b) not in (str, int):
            return original(self, a, b)
        # 脚本和 draw 回调能原地修改 weight_dict / stretch_dict。连同本次
        # 两个输入的映射一起作键，保留不存在与值为 0 的区别。
        x, y = mapping.get(a, missing), mapping.get(b, missing)
        if (x is not missing and type(x) is not int) or (y is not missing and type(y) is not int):
            return original(self, a, b)
        key = a, b, x, y
        value = cache.get(key)
        if value is None:
            value = original(self, a, b)
            if len(cache) < 128:
                cache[key] = value
        return value

    def release():
        # 回调可能保留这个方法。离开本次建图后，即使再调也走原始评分。
        nonlocal manager
        manager = None
        cache.clear()

    return score, release


@contextmanager
def initial_font_scores():
    """仅在独立 worker 的首轮 instrument 内共享，不给可序列化的 manager 增加字段。"""
    cls = font_manager.FontManager
    manager = font_manager.fontManager
    if type(manager) is not cls or not _FONT_SCORE_SCOPE.acquire(blocking=False):
        yield
        return
    installed = []
    try:
        for name, original in _FONT_SCORERS.items():
            attr = "score_" + name
            if (
                getattr(original, "__module__", None) != font_manager.__name__
                or vars(cls).get(attr) is not original
                or attr in vars(manager)
            ):
                continue
            score, release = _memo_font_score(
                original, manager, name + "_dict", threading.get_ident()
            )
            setattr(cls, attr, score)
            installed.append((attr, original, score, release))
        yield
    finally:
        try:
            for attr, original, score, release in installed:
                release()
                # 绘制期间回调对类的修改要保留。
                if vars(cls).get(attr) is score:
                    setattr(cls, attr, original)
        finally:
            _FONT_SCORE_SCOPE.release()


# 同一张预览内，布局、SVG draw 和几何测量会逐次解析同一条回退链。
# Matplotlib 的 findfont 只缓存单张脸，逐族复制属性和读 rcParams 都在缓存之外。
_FONT_LOOKUP_SCOPE = threading.Lock()
_FONT_RC_KEYS = tuple(
    "font." + field
    for field in (
        "family",
        "style",
        "variant",
        "weight",
        "stretch",
        "size",
        "serif",
        "sans-serif",
        "cursive",
        "fantasy",
        "monospace",
    )
)


def _size_independent_lookup(manager) -> bool:
    """Only standard scalable TTF faces give the same lookup at every size."""
    cls = font_manager.FontManager
    return (
        type(manager) is cls
        and {"_findfont_cached", "score_size", "findfont", "_find_fonts_by_props"}.isdisjoint(
            vars(manager)
        )
        and all(
            getattr(vars(cls).get(name), "__module__", None) == font_manager.__name__
            for name in ("_findfont_cached", "score_size", "findfont", "_find_fonts_by_props")
        )
        and all(
            type(face) is font_manager.FontEntry and face.size == "scalable"
            for face in manager.ttflist
        )
    )


def _lookup_default_size(prop):
    """Call only after _size_independent_lookup has proved that the face is invariant."""
    if prop.get_size() == mpl.rcParams["font.size"]:
        return prop
    query = prop.copy()
    query.set_size(mpl.rcParams["font.size"])
    return query


def _pdf_title_metrics(prop, text, paths):
    """Measure on a private PDF renderer. Resolve the fallback chain only once."""
    from matplotlib.backends.backend_pdf import RendererPdf

    renderer = RendererPdf(None, 72, 1, 1)
    font = font_manager.get_font(paths)
    target = prop.copy()

    def scaled_font(p):
        font.clear()
        font.set_size(p.get_size_in_points(), 72)
        return font

    def sample():
        measure = renderer.get_text_width_height_descent
        w, _, d = measure(text, target, False)
        # Text._get_layout reserves at least the descent of 'lp'.
        return w, max(d, measure("lp", target, False)[2])

    # Bound work independently of the figure dimensions. Cover tenths and
    # quarter points. Other sizes still use the full renderer.
    result = {}
    try:
        with mcbook._setattr_cm(renderer, _get_font_ttf=scaled_font):
            for n in range(300, 3601, 5):
                if n % 10 and n % 25:
                    continue
                target.set_size(n / 100)
                result[n] = sample()
    finally:
        # get_font can return a shared face, also used by the next draw.
        scaled_font(prop)
    return result


def pdf_title_offsets(state, title, limit):
    """Horizontal corrections in SVG points keyed by hundredths of a point."""
    from matplotlib.backends.backend_pdf import RendererPdf

    text = title.get_text()
    prop = title.get_fontproperties()
    manager = font_manager.fontManager
    if (
        not _size_independent_lookup(manager)
        or type(prop) is not font_manager.FontProperties
        or mpl.rcParams["pdf.use14corefonts"]
        or len(text) > 128
    ):
        return None
    paths = tuple(manager._find_fonts_by_props(_lookup_default_size(prop)))
    key = (
        text,
        tuple(font_file_key(path) for path in paths),
        mpl.rcParams["text.hinting_factor"],
        mpl.rcParams["text.kerning_factor"],
        mpl.rcParams.get("font.enable_last_resort"),
    )
    # One table per live figure, never retained globally or written to disk.
    memo = state.title_metrics
    if memo is None or memo[0] != key:
        memo = state.title_metrics = (key, _pdf_title_metrics(prop, text, paths))
    size = float(prop.get_size_in_points())
    current = memo[1].get(round(size * 100))
    if current is None or round(size * 100) / 100 != size:
        # A script or an earlier edit can use any size, including a hundredth.
        measure = RendererPdf(None, 72, 1, 1).get_text_width_height_descent
        w0, _, d = measure(text, prop, False)
        d0 = max(d, measure("lp", prop, False)[2])
    else:
        w0, d0 = current
    # The SVG may carry a tight or explicitly cropped savefig frame. Its
    # coordinate unit is still a point, but its width is not fig.get_figwidth().
    room = d0 * limit / size
    return {
        str(n): float((w0 * (n / 100 / size) - w) / 2)
        for n, (w, descent) in memo[1].items()
        if n / 100 <= limit and descent < room
    }


@contextmanager
def preview_font_paths():
    """只复用本次绘制中相同的完整字体路径序列（含 TTC 面序号，ADR 0045 / 0164）。

    不在 FontManager 实例里塞函数（它会被 JSON 序列化）。仅当前绘制线程、
    原装 manager 的默认 TTF 查询走缓存；自定义解析、指定文件、缺族告警等照旧。
    预览在不同线程并发时不能互相等锁，也不能共享查询表。
    """
    cls = font_manager.FontManager
    manager = font_manager.fontManager
    original = getattr(cls, "_find_fonts_by_props", None)
    if (
        type(manager) is not cls
        or getattr(original, "__module__", None) != font_manager.__name__
        or getattr(cls.findfont, "__module__", None) != font_manager.__name__
        or not _FONT_LOOKUP_SCOPE.acquire(blocking=False)
    ):
        yield
        return

    thread = threading.get_ident()
    memo = {}

    @wraps(original)
    def lookup(self, prop, *args, **kwargs):
        if (
            self is not manager
            or self is not font_manager.fontManager
            or threading.get_ident() != thread
            or args
            or kwargs
            or type(prop) is not font_manager.FontProperties
            or prop.get_file() is not None
            or len(prop.get_family()) < 2
            or "findfont" in vars(self)
            or cls.findfont is not findfont
        ):
            return original(self, prop, *args, **kwargs)
        # 属性对象和 rcParams 列表都可原地修改，不能用引用或仅用 hash 作键。
        key = (
            sync_font_caches(),
            tuple(prop.get_family()),
            prop.get_style(),
            prop.get_variant(),
            prop.get_weight(),
            prop.get_stretch(),
            prop.get_size(),
            prop.get_math_fontfamily(),
            os.environ.get("MPL_IGNORE_SYSTEM_FONTS"),
            *(
                tuple(v) if isinstance(v, list) else v
                for v in (mpl.rcParams[k] for k in _FONT_RC_KEYS)
            ),
        )
        if key in memo:
            return list(memo[key])
        # 只在全部 TTF 均可缩放时复用 Matplotlib 自己的选脸缓存。
        # 这种注册表上 score_size 恒为零；每次改字号会白白重扫每个回退族。
        # 仅路径查询的副本改用默认字号，度量、字形和实际绘制仍用原属性。
        query = prop
        if prop.get_size() != mpl.rcParams["font.size"] and _size_independent_lookup(self):
            query = _lookup_default_size(prop)
        paths = original(self, query)
        # 有族找不到时每次都让 matplotlib 自己报告；不缓存失败或不完整的链。
        if len(memo) < 256 and len(paths) == len(prop.get_family()):
            memo[key] = tuple(paths)
        return paths

    try:
        findfont = cls.findfont
        cls._find_fonts_by_props = lookup
        yield
    finally:
        # 脚本回调若保留了临时的绑定方法，出作用域后也必须回到原始解析。
        thread = None
        memo.clear()
        try:
            if getattr(cls, "_find_fonts_by_props", None) is lookup:
                cls._find_fonts_by_props = original
        finally:
            _FONT_LOOKUP_SCOPE.release()


@contextmanager
def vector_text_metrics(*, pdf_text=False):
    """manifest 的**测量阶段**用矢量的文字度量；交出 `arm(renderer)`，布局 draw 之后再挂。

    **布局那一次 draw 不换尺**：`constrained_layout` 这类布局的结果在 ulp 级依赖上一次
    draw 留下的位置，Agg 的 26.6 定点度量把这种末位噪声吸收掉了；换成连续的矢量度量后，
    「上一张预览是 hybrid 还是纯矢量」会让 manifest 末位不同（`test_preview_hybrid` 的
    逐字节不变量在 3.10 上抓到）。图例的位置在 `get_window_extent` 时现算
    （`OffsetBox.get_offset`），文字框也是现量的，测量阶段换尺可修正它们的宽高；
    但自动布局 / 自动轴标签定位仍可能在 SVG draw 时改变，预览交付须再按那一遍的
    几何量（`capture_preview_manifest`）。图例子项的偏移是 draw 时写死的，由
    `_layout_legends_for_measure` 在一次性渲染器上按同一把尺补排版。

    **只挂在这一段**：预览位图 / 导出 PNG 仍是 Agg 自己的度量。两件事缺一不可：

    * 挂在 canvas 的**那个**渲染器实例上：`FigureCanvasAgg.get_renderer()` 在尺寸与 dpi
      不变时复用同一个对象，各处不带参数的 `get_window_extent()` 拿到的都是它；
    * 挂上与撤掉时各清一次度量缓存：缓存键里有渲染器实例却没有度量方式——挂上不清，
      量到的是布局 draw 留下的 hinting 值；撤掉不清，之后同 dpi 的位图绘制会用上矢量值。
    """
    armed: list = []

    def arm(renderer) -> None:
        _clear_text_metrics_cache(renderer)
        _measure_like_vector(renderer, pdf_text=pdf_text)
        armed.append(renderer)

    try:
        yield arm
    finally:
        for renderer in armed:
            renderer.__dict__.pop("get_text_width_height_descent", None)
            _clear_text_metrics_cache(renderer)


def _ensure_agg_canvas(fig):
    """保证 fig 挂着 Agg canvas，然后返回 renderer。

    脚本里 `fig.savefig(...); plt.close(fig)` 是极常见的写法（我们自己的
    examples 就这么写）。worker 的 CAPTURE 仍持有 Figure 对象，但 matplotlib
    3.11 起 `plt.close` 会把 canvas 退回 FigureCanvasBase——它没有
    get_renderer，量文字包围盒时直接 AttributeError，整张图起不来。
    这里当场补一个 Agg canvas，不依赖脚本把 figure 留在什么状态。
    """
    if not hasattr(fig.canvas, "get_renderer"):
        from matplotlib.backends.backend_agg import FigureCanvasAgg

        FigureCanvasAgg(fig)  # 构造即绑定到 fig.canvas
    # 这次 draw 只为布局与包围盒：图片元素不重采样（`overrides.image_pixels_skipped`）
    with image_pixels_skipped(fig):
        fig.canvas.draw()
    return fig.canvas.get_renderer()


def _refresh_hidden_marker_sizes(state: FigState) -> None:
    """没被这次 draw 画到的散点 / 标记集合，把标记大小按**当前文档 dpi** 重算一遍。

    `PathCollection.draw` 每次开头 `set_sizes(self._sizes, self.figure.dpi)`，把「点」换算成像素的
    结果冻在 `_transforms` 里。集合自己隐藏、或住在隐藏的 axes 里时 draw 被跳过，`_transforms`
    于是停在上一次画它那回的 dpi（预览是 380 px 那一档）——热会话里「先出过预览、再隐藏 axes」
    与冷启动重放量出两套标记轮廓（像素相同，因为本来就不画）。与隐藏图例现排（#413）同一族。"""
    for el in state.elements:
        art = el["artist"]
        if not isinstance(art, mcollections._CollectionWithSizes):  # noqa: SLF001
            continue
        ax = getattr(art, "axes", None)
        if art.get_visible() and (ax is None or ax.get_visible()):
            continue
        try:
            # 走基类的 `set_sizes`：只按 `_sizes` 与 dpi 重算 `_transforms`。`Path3DCollection.set_sizes`
            # 在 draw 之外会把参数写进规范的 `_sizes3d`，而此刻的 `_sizes` 是深度序，覆盖它会打乱
            # 逐点大小（`overrides.collection_sizes`）。
            mcollections._CollectionWithSizes.set_sizes(art, art._sizes, art.figure.dpi)  # noqa: SLF001
        except Exception:  # noqa: BLE001 — 补算失败只是标记轮廓偏旧，不拦渲染
            pass


def _refresh_hidden_3d_projections(state: FigState) -> None:
    """隐藏的 3D 数据图元，几何按**此刻的视角**重投影（ADR 0135）。

    `Axes3D.draw` 只对**可见**的集合调 `do_3d_projection`（Line3D 的投影在自己的 `draw` 里，
    不看可见性），整条轴隐藏时一个都不投。隐藏的集合于是带着它**上一次**可见时的投影：
    热会话里「先隐藏、再转视角」与冷启动重放（从未在新视角下投影过）量出两套 bbox / 轮廓，
    写回自检比的正是这个几何——会话于是 409，而用户什么都没做错。隐藏的元素仍在元素树里、
    要能点着把它取消隐藏，所以几何要真，不能丢。"""
    scratch = None
    for el in state.elements:
        art = el["artist"]
        if el["role"] not in _DATA_ROLES_3D or not on_axes3d(art):
            continue
        ax = art.axes
        project = getattr(art, "do_3d_projection", None)
        if project is None:
            # Line3D 没有 `do_3d_projection`：投影在它自己的 `draw` 里、不看自己可不可见，但**整条轴
            # 隐藏**时 `Axes3D.draw` 根本不访问它（#1159 评审）。三个 matplotlib 版本的投影写法各不相同
            # （3.8 `proj_transform` / 3.10 `_proj_transform_clip` / 3.11 `_scale_proj_transform_clip`
            # 加缩放掩码），不照抄：让它自己的 `draw` 在一张一次性的 Agg renderer 上走一遍，真 canvas
            # 一个像素都不碰（与隐藏图例现排同一个做法）
            if not isinstance(art, Line2D) or ax.get_visible():
                continue
            if scratch is None:
                from matplotlib.backends.backend_agg import RendererAgg  # noqa: PLC0415

                fig = state.fig
                scratch = RendererAgg(int(fig.bbox.width), int(fig.bbox.height), fig.dpi)

            def project(art=art, scratch=scratch):
                art.draw(scratch)

        elif art.get_visible() and ax.get_visible():
            continue
        try:
            ax.M = ax.get_proj()  # Axes3D.draw 每帧开头就是这么刷的
            project()
        except Exception:  # noqa: BLE001 — 补投影失败只是几何偏旧，不拦渲染
            pass


def _layout_legends_for_measure(state: FigState, fig, vector_metrics: bool = True) -> None:
    """把每个图例的子项按**文档 dpi + 测量用的矢量度量**重新排一次版，manifest 才能量它的文字。

    两个理由，同一个做法：

    * 布局 draw 用的是 Agg 度量（见 `vector_text_metrics`：布局不换尺），子项偏移按那把尺写死，
      而图例本体的框是测量时按矢量度量现算的——不补排，框与框里的字各用一把尺；
    * 下面这段（#413）：draw 跳过的图例，子项偏移冻结在上一次画它的那一回。

    图例文字的像素位置不是现算的：`Legend.draw` 走到 `OffsetBox.draw` 时才把每个
    `TextArea` 的偏移写死成当时 renderer 下的像素（`TextArea.set_offset`），之后
    `Text.get_window_extent` 就一直用那组数。图例一隐藏，`Legend.draw` 直接返回，
    这组数就冻结在**上一次画它的那一回**——而那一回可能是 `preview_png` / `export`
    在别的 dpi 上的 savefig（#413：预览 380 px 之后再藏图例，六个文字的 bbox 全是
    预览 dpi 的坐标除以文档像素）。所以隐藏图例的文字几何不许取「上一次 draw」，
    要按当前状态在文档 dpi 上现排：在一张一次性的 Agg renderer 上走一遍
    `_legend_box.draw`（偏移回调 `_findoffset` 也在这条路上算，`loc='best'` 照常），
    真 canvas 一个像素都不碰。图例本体的框（`Legend.get_window_extent`）是动态算
    的，用不着这一步；它的**子项**才是冻结的。

    只在 preview / export 之后补一次文档 dpi 的 draw 盖不住这一格：预览里图例
    可见、会话里图例隐藏时，补的那次 draw 同样跳过图例（三档 matplotlib 上都量过）。
    """
    scratch = None
    for el in state.elements:
        if el["role"] != "legend":
            continue
        if scratch is None:
            from matplotlib.backends.backend_agg import RendererAgg

            scratch = RendererAgg(int(fig.bbox.width), int(fig.bbox.height), fig.dpi)
            # 与 manifest 其余部分同一把尺（`vector_text_metrics`）；一次性的，用完即弃
            if vector_metrics:
                _measure_like_vector(scratch, pdf_text=state.pdf_text_metrics)
        # 和 Figure.draw_without_rendering 用相同的测量模式。OffsetBox 仍须完整
        # 走 draw 以更新每个子项的偏移。一次性画布的像素没有读者，尤其别为
        # 已按矢量度量排过的公式再解析一遍 Agg 位图。真实 SVG / 导出照常画。
        with scratch._draw_disabled():  # noqa: SLF001
            el["artist"]._legend_box.draw(scratch)  # noqa: SLF001


def _intersect_frac(a: list[float], b: list[float]) -> list[float] | None:
    """两个 `[x, y, w, h]`（figure 分数）的交；不相交回 None。"""
    x0, y0 = max(a[0], b[0]), max(a[1], b[1])
    x1, y1 = min(a[0] + a[2], b[0] + b[2]), min(a[1] + a[3], b[1] + b[3])
    if x1 <= x0 or y1 <= y0:
        return None
    return [x0, y0, x1 - x0, y1 - y0]


def _is_area_field(artist) -> bool:
    """面状的色图集合：`pcolormesh` / `pcolor` / `tripcolor` / `hexbin` / `contourf`。

    它们和 imshow 位图是同一种东西——一整块按色图上色的面，通常铺满宿主子图，
    点子图里任何一处都命中它。所以几何编辑同样代理给宿主（见 build 里 image 那一支）。
    散点（PathCollection）与线组不算：它们是数据系列，子图里有空白可点；
    不填充的等值线（`contour`）不算：它只有线。判据要求色图**此刻在给面上色**
    （`color_mapping_is_live`），写死颜色的多边形集合不是色图场。

    **3D 轴上的不算**（ADR 0135）：曲面 / 底投影等值面是投影出来的菱形，不铺满子图，
    它的位置是数据 + 视角，拖它既不是挪子图也不是挪数据；留给 `series` 那条「拖不动」
    的说明（ADR 0100），要挪整个 3D 子图拖 axes3d 本身。
    """
    if on_axes3d(artist):
        return False
    if isinstance(artist, ContourSet):
        if not getattr(artist, "filled", False):
            return False
    elif not isinstance(artist, (QuadMesh, TriMesh, PolyCollection)):
        return False
    return color_mapping_is_live(artist)


def _owner_axis_drawn(el: dict) -> bool:
    """刻度组 / 单条刻度 / 轴标签：它们归属的那条轴此刻画不画。

    三者都由 `Axis.draw` 画，轴被摘掉（`set_axis_off()`、`xaxis.set_visible(False)`）
    时它们各自的 visible 仍是 True、几何也照算——不在这里拦，就会在图外与相邻面板上
    摆出看不见的命中框。其余角色不归轴管，一律 True。判据唯一出处
    `axestraversal.axis_drawn`。
    """
    role = el["role"]
    if role in ("ticks", "ticklabel"):
        art = el["artist"]
        if role == "ticks" and art.projected_labels:
            return True
        return axis_drawn(art.ax, art.which)
    if role == "axis_label":
        t = el["artist"]
        # 轴标签 Text 的 `.axes` 是 None（它挂在 Axis 上，不经 `Axes.add_artist`）：
        # 宿主取登记时记下的那一份——2D 是 `_mm_drag`，3D 是 `_mm_axis`
        ax = (getattr(t, "_mm_drag", None) or (None, None))[1] or getattr(
            getattr(t, "_mm_axis", None), "axes", None
        )
        which = el["gid"].rsplit(".", 1)[-1][:1]  # axes_i.xlabel → "x"
        if ax is None or which not in ("x", "y", "z"):
            return True
        return axis_drawn(ax, which)
    return True


def _colorbar_structure(state: FigState, elements: list[dict]) -> list[dict]:
    """色条的**结构归属**：写进元素表的 `parent_gid` / `owner_gids`，返回真实的组。

    三件事分开说（归属 ≠ 分类 ≠ 颜色来源）：

    * **归属**只认色条自己声明的宿主 `colorbarmodel.declared_parents`——matplotlib 或
      执行入口在 `fig.colorbar(..., ax=...)` 那一刻记下的 ax 列表。缺少声明时
      报 `owner_status=undeclared`、保持顶层，**不按位置、相邻、颜色去猜**；
    * 声明了 1 个宿主：色条轴的 `parent_gid` = 那个子图；
    * 声明了 ≥2 个宿主：生成一个组 `group:<色条轴 gid>`，成员 = 这几个子图 + 色条轴，
      它们的 `parent_gid` = 组。组只是结构与布局（前端把组展开成成员一起平移 / 缩放），
      **不是颜色来源**——色图 / 上下限照旧只经 `mappable_gid`（色条的 mappable）走。

    说不清的一律不成组、保持原样：宿主有一个没进元素表（没画出来 / 被丢了）、成员不在
    同一个（子）图里（`SubFigure`）、同一个子图被两条共享色条同时声明（两个组互相重叠，
    单父树表达不了）。组的 gid 跟着色条轴的 gid 走，与元素表同一套稳定性。
    """
    by_gid = {e["gid"]: e for e in elements}
    axes_gid = {
        id(el["artist"]): el["gid"] for el in state.elements if el["role"] in ("axes", "axes3d")
    }
    shared: list[tuple] = []
    for el in state.elements:
        proxy = el["artist"]
        if not isinstance(proxy, ColorbarProxy):
            continue
        cb_entry = by_gid.get(el["gid"])
        cax_entry = by_gid.get(proxy.cbax_gid)
        parents = declared_parents(proxy.cb)
        if cb_entry is None or cax_entry is None:
            continue
        if not parents:
            cb_entry["owner_status"] = "undeclared"
            continue
        owners: list[str] = []
        for p in parents:
            g = axes_gid.get(id(p))
            if g is None or g not in by_gid or g == proxy.cbax_gid:
                owners = []
                break
            if g not in owners:
                owners.append(g)
        if not owners:
            continue
        cb_entry["owner_gids"] = owners
        cax_fig = getattr(proxy.cb.ax, "figure", None)
        if any(getattr(p, "figure", None) is not cax_fig for p in parents):
            continue
        if len(owners) == 1:
            cax_entry["parent_gid"] = owners[0]
            continue
        shared.append((proxy, cb_entry, owners))

    # 同一个子图出现在两个共享关系里：两个组互相重叠，单父树无法无损表达——都不成组
    seen: dict[str, int] = {}
    for proxy, _, owners in shared:
        for g in [*owners, proxy.cbax_gid]:
            seen[g] = seen.get(g, 0) + 1
    groups: list[dict] = []
    for proxy, cb_entry, owners in shared:
        members = [*owners, proxy.cbax_gid]
        if any(seen[g] > 1 for g in members):
            continue
        gid = f"group:{proxy.cbax_gid}"
        boxes = [by_gid[g]["bbox"] for g in members if "bbox" in by_gid[g]]
        x0 = min(b[0] for b in boxes)
        y0 = min(b[1] for b in boxes)
        x1 = max(b[0] + b[2] for b in boxes)
        y1 = max(b[1] + b[3] for b in boxes)
        group = {
            "gid": gid,
            "kind": "shared_colorbar",
            "members": members,
            "subplot_gids": owners,
            "colorbar_gid": cb_entry["gid"],
            "bbox": [x0, y0, x1 - x0, y1 - y0],
            # 能整组平移 / 缩放 = 每个成员自己都能改落位（插图、寄生轴不行）
            # SubFigure 的 position 仍是局部坐标，前端组变换按根图算（ADR 0100）。
            "resizable": getattr(proxy.cb.ax, "figure", None) is state.fig
            and all(by_gid[g].get("resizable", False) for g in members),
        }
        if cb_entry.get("mappable_gid"):
            group["mappable_gid"] = cb_entry["mappable_gid"]
        for g in members:
            by_gid[g]["parent_gid"] = gid
        groups.append(group)
    return groups


@contextmanager
def capture_preview_manifest(state: FigState, stem: str, *, vector_metrics: bool = True):
    """Measure the final preview draw, after temporary preview state is restored.

    Agg layout and the following SVG layout need not agree: automatic tick counts
    can change, and their font metrics differ. Remember the final draw's renderer
    and DPI; measure that geometry without another draw or layout pass. Saving may
    draw twice (or retry as hybrid), so the last draw is the one we need.
    """
    fig = state.fig
    drawn = []

    def observe(event):
        if event.canvas.figure is fig:
            drawn[:] = [(event.renderer, float(fig.dpi))]

    def measured():
        if not drawn:
            raise RuntimeError("preview did not report its completed draw")
        renderer, dpi = drawn[0]
        # Keep the four-document-pixel hit target across SVG points and PNG DPI.
        min_hit = _MIN_HIT_PX * dpi / fig.dpi
        # savefig has restored document DPI and any output frame. Re-enter only
        # their coordinate transforms; the actual layout/artist positions remain
        # those of the completed preview. No layout engine is disabled persistently.
        with ticklabel_memo(), fig._cm_set(dpi=dpi), pathgeom.in_frame(fig, renderer):  # noqa: SLF001
            return _measure_manifest(
                state, stem, lambda _r: None, fig, renderer, min_hit, vector_metrics
            )

    def measured_points(requests: list) -> list[dict]:
        """数据点 → 这次预览里的位置（ADR 0208 §二）：与 `measured()` 同一个渲染器、同一个图幅坐标。"""
        if not drawn:
            raise RuntimeError("preview did not report its completed draw")
        renderer, dpi = drawn[0]
        with fig._cm_set(dpi=dpi), pathgeom.in_frame(fig, renderer):  # noqa: SLF001
            return measure_data_points(state, requests)

    measured.data_points = measured_points  # type: ignore[attr-defined]
    cid = fig.canvas.mpl_connect("draw_event", observe)
    try:
        yield measured
    finally:
        fig.canvas.mpl_disconnect(cid)


def _in_scale_domain(scale: str, v: float) -> bool:
    if not math.isfinite(v):
        return False
    if scale == "log":
        return v > 0
    if scale == "logit":
        return 0 < v < 1
    return True


def _axis_value(axis, v) -> float | None:
    """一个坐标值 → 这根轴的数值（换不了回 None）。**不许改动坐标轴**：分类轴的换算器碰到没画过的组名会把它
    永久加进轴的单位映射（多出一个刻度、导出还原不回来，Codex #2197），所以字符串只在已有的映射里查。
    数值照 `convert_units`（日期等），结果经 `_unit_scalar`（分类换算可能回单元素数组，NumPy 2.4 直接 float() 会报错）。"""
    if isinstance(v, str):
        mapping = getattr(getattr(axis, "units", None), "_mapping", None)
        if not isinstance(mapping, dict) or v not in mapping:
            return None
        return float(mapping[v])
    try:
        return _unit_scalar(axis.convert_units(v))
    except Exception:  # noqa: BLE001 — 单位换不过去就是换不了，不猜
        return None


def measure_data_points(state: FigState, requests: list) -> list[dict]:
    """数据坐标 → 图幅分数（top-origin，与 manifest 的 `bbox` 同一套：显示像素 / `fig.bbox`）。

    **以 matplotlib 为准**：用那根坐标轴自己的 `transData`，不按 `xlim / xscale` 在外面重算——
    对数、symlog、日期、分类、翻转轴都由它自己负责。调用方必须已在测量上下文里（`in_frame`、
    出图那次的 dpi；布局在那次 draw 里已经跑完）。逐点给结果：
    `{"status": "ok", "xy": [x, y], "in_view": bool}` 或 `{"status": "unresolvable", "reason": …}`，
    reason ∈ `not_axes`（gid 不是一根可换算的二维坐标轴，含 3D）/ `units`（值换不成这根轴的单位）/
    `out_of_domain`（对数轴上 ≤ 0、logit 轴上不在 (0, 1) 里）/ `not_finite`（换出来不是有限数）。视野外的点照算，带 `in_view: false`。"""
    fig = state.fig
    w, h = float(fig.bbox.width), float(fig.bbox.height)
    out: list[dict] = []
    for req in requests:
        ax = state.index.get(req["axes"])
        if ax is None or not hasattr(ax, "transData") or getattr(ax, "name", "") == "3d":
            out.append({"status": "unresolvable", "reason": "not_axes"})
            continue
        xv = _axis_value(ax.xaxis, req["x"])
        yv = _axis_value(ax.yaxis, req["y"])
        if xv is None or yv is None:
            out.append({"status": "unresolvable", "reason": "units"})
            continue
        # 对数 / logit 轴的变换会把定义域外的值截成一个有限的远点（`nonpositive="clip"`），
        # 换出来是有限数却毫无意义：按刻度类型先判定义域
        if not (_in_scale_domain(ax.get_xscale(), xv) and _in_scale_domain(ax.get_yscale(), yv)):
            out.append({"status": "unresolvable", "reason": "out_of_domain"})
            continue
        try:
            dx, dy = (float(v) for v in ax.transData.transform((xv, yv)))
        except Exception:  # noqa: BLE001
            out.append({"status": "unresolvable", "reason": "not_finite"})
            continue
        if not (math.isfinite(dx) and math.isfinite(dy) and w > 0 and h > 0):
            out.append({"status": "unresolvable", "reason": "not_finite"})
            continue
        x0, x1 = sorted(float(v) for v in ax.get_xlim())
        y0, y1 = sorted(float(v) for v in ax.get_ylim())
        out.append(
            {
                "status": "ok",
                "xy": [dx / w, 1.0 - dy / h],
                "in_view": x0 <= xv <= x1 and y0 <= yv <= y1,
            }
        )
    return out


def _spanning_peers(
    ax, state: FigState, registered: dict[int, str], axes: list, slots: dict
) -> dict[str, list[str]]:
    """按脚本分配的格子认邻轴。绘图区可能因等比例而远小于格子本身。"""

    def slot(a):
        if id(a) not in slots:
            try:
                spec = a.get_subplotspec()
                if spec is not None:
                    slots[id(a)] = (
                        spec.get_gridspec(),
                        (
                            spec.colspan.start,
                            spec.rowspan.start,
                            spec.colspan.stop,
                            spec.rowspan.stop,
                        ),
                    )
                elif a.get_axes_locator() is None:
                    # add_axes 没有网格，以脚本原本分给它的范围为准。位置覆盖后
                    # 当前 original 已是缩过的框，撤销备份才是脚本的 original。
                    saved = state.originals.get((registered[id(a)], "position"))
                    x, y, w, h = (
                        saved if saved is not None else a.get_position(original=True).bounds
                    )
                    slots[id(a)] = (None, (x, y, x + w, y + h))
                else:
                    slots[id(a)] = (None, None)
            except Exception:  # noqa: BLE001 — 第三方投影或老版本没有网格信息，退回实测框
                slots[id(a)] = (None, None)
        return slots[id(a)]

    out = {}
    if len(axes) < 3:
        return out
    grid, rect = slot(ax)
    if rect is None:
        return out
    for i, key in enumerate(("col_peers", "row_peers")):
        if grid is not None and rect[i + 2] - rect[i] < 2:
            continue
        j = 1 - i
        peers = {}
        for other in axes:
            if other is ax or id(other) not in registered or other.figure is not ax.figure:
                continue
            other_grid, r = slot(other)
            if r is None or other_grid is not grid:
                continue
            if r[j] < rect[j + 2] - 1e-6 and r[j + 2] > rect[j] + 1e-6:
                continue
            if rect[i] - 1e-6 <= r[i] and r[i + 2] <= rect[i + 2] + 1e-6:
                peers[registered[id(other)]] = r
        if (
            len(peers) > 1
            and min(r[i + 2] for r in peers.values()) <= max(r[i] for r in peers.values()) + 1e-6
        ):
            out[key] = list(peers)
    return out


def build_manifest(state: FigState, stem: str, *, timings: dict | None = None) -> dict:
    """准备布局并测量一份 manifest（`overrides.ticklabel_memo` 只包本次测量）。

    普通调用先 draw；预览交付则经 `capture_preview_manifest` 在最终 SVG draw
    之后重测。两条路各开一次刻度记忆表，绝不把它跨过两次 draw。
    `timings` 为可选的诊断出参；未传时不增加时钟调用。
    """
    with (
        ticklabel_memo(),
        preview_font_paths(),
        vector_text_metrics(pdf_text=state.pdf_text_metrics) as arm,
    ):
        return _build_manifest(state, stem, arm, timings=timings)


def prepare_preview(state: FigState, *, timings: dict | None = None, frame_paint=None) -> None:
    """Prepare the same layout prerequisites without measuring a discarded manifest.

    The final preview manifest is measured from the SVG renderer by
    ``capture_preview_manifest``. The preliminary draw still has to establish
    layout, legend offsets, hidden 3D projections, and the live tick registry.
    """
    start = time.perf_counter() if timings is not None else 0.0
    fig = state.fig
    with ticklabel_memo(), vector_text_metrics(pdf_text=state.pdf_text_metrics) as arm:
        renderer = _ensure_agg_canvas(fig)
        with pathgeom.in_frame(fig, renderer) as frame:
            if frame.active:
                with (
                    fig._cm_set(layout_engine="none"),  # noqa: SLF001
                    image_pixels_skipped(fig),
                    frame_paint() if frame_paint is not None else nullcontext(),
                ):
                    fig.canvas.draw()
                renderer = fig.canvas.get_renderer()
            measured = time.perf_counter() if timings is not None else 0.0
            arm(renderer)
            _layout_legends_for_measure(state, fig)
            _refresh_hidden_3d_projections(state)
            _refresh_hidden_marker_sizes(state)
            sync_tick_elements(state)
            if timings is not None:
                timings["manifest_layout_ms"] = round((measured - start) * 1000, 3)
                timings["manifest_measure_ms"] = round((time.perf_counter() - measured) * 1000, 3)


def _build_manifest(state: FigState, stem: str, arm, *, timings: dict | None = None) -> dict:
    t_start = time.perf_counter() if timings is not None else 0.0
    fig = state.fig
    renderer = _ensure_agg_canvas(fig)
    # 图幅（ADR 0098）：布局在上面那次 draw 里已经在 figsize 上跑过（与 `print_figure` 的
    # 顺序相同），接下来在同一个 `adjust_bbox(F)` 里量——显示坐标原点与 `fig.bbox` 就是 F，
    # 每个包围盒、分数、`size_mm` 都是出图那一刻的数。没有 frame 时这层什么都不做。
    # 进来之后与 `print_figure` 一样再画一遍、布局关掉：轴标签 / 标题的落点是 draw 那一刻按
    # 显示坐标写死的，原点挪到 F 之后不重画，它们还停在 figsize 的坐标上。
    with pathgeom.in_frame(fig, renderer) as frame:
        if frame.active:
            with fig._cm_set(layout_engine="none"), image_pixels_skipped(fig):  # noqa: SLF001
                fig.canvas.draw()
            renderer = fig.canvas.get_renderer()
        # 这里才开始语义与几何测量：layout 包括 Agg draw 与图幅适配 draw。
        t_measure = time.perf_counter() if timings is not None else 0.0
        result = _measure_manifest(state, stem, arm, fig, renderer)
        if timings is not None:
            timings["manifest_layout_ms"] = round((t_measure - t_start) * 1000, 3)
            timings["manifest_measure_ms"] = round((time.perf_counter() - t_measure) * 1000, 3)
        return result


def _ink_bbox(fig, renderer, W: float, H: float) -> list[float] | None:
    """图的内容边缘 `[x0, y0, x1, y1]`（ADR 0161 §2）：`fig.get_tightbbox(renderer)`——
    matplotlib `bbox_inches="tight"` 用的同一个框，**不加 pad**——换成相对图幅的分数（y 向下，
    与元素 `bbox` 同一套坐标）。

    在 `in_frame` 里显示坐标原点与 `fig.bbox` 就是图幅 F（ADR 0098），所以除以 `W` / `H`
    得到的就是相对对外那个图幅的分数；没有 frame 时就是相对 figsize。可以略伸出 [0, 1]
    （内容被图幅切掉的部分），不钳。取不到（异常 / 空框 / 非有限数）回 None，字段不出现，不猜。
    """
    # 只量不改：`Axes.get_tightbbox` 对带 axes locator 的轴（寄生轴、inset 等）会 `apply_aspect(locator(...))`，
    # 把它的 active position 改成 locator 此刻给的框——这一次「量」就成了一次写，后续 override / 布局读到的是被挪过的位置
    # （#1646 CI：`test_a_persistent_tight_layout_no_longer_eats_edited_positions` 的寄生轴不再与宿主同框）。量完原样放回。
    # 寄生轴（`host_subplot().twinx()`）不在 `fig.get_axes()` 里，挂在宿主的 `parasites`；inset 轴挂在 `child_axes`——一起记
    axes, seen, stack = [], set(), list(fig.get_axes())
    while stack:
        ax = stack.pop()
        if id(ax) in seen:
            continue
        seen.add(id(ax))
        axes.append(ax)
        stack.extend(getattr(ax, "parasites", None) or ())
        stack.extend(getattr(ax, "child_axes", None) or ())
    saved = []
    for ax in axes:
        try:
            # 直接读内部的两个框：`get_position()` 没有 locator 时会先 `apply_aspect()`，寄生轴的 active 框当场被重置回
            # 原始框——「记一下」本身就成了一次写
            saved.append((ax, ax._originalPosition.frozen(), ax._position.frozen()))
        except Exception:  # noqa: BLE001 - 用户的轴：什么都可能抛；取不到就不记，量照常
            continue
    try:
        bb = fig.get_tightbbox(renderer)
        dpi = float(fig.dpi)
        x0, y0, x1, y1 = (
            float(bb.x0) * dpi,
            float(bb.y0) * dpi,
            float(bb.x1) * dpi,
            float(bb.y1) * dpi,
        )
    except Exception:  # noqa: BLE001 - 用户的图、用户的 artist：什么都可能抛
        return None
    finally:
        for ax, orig, active in saved:
            try:
                ax._set_position(orig, which="original")
                ax._set_position(active, which="active")
            except Exception:  # noqa: BLE001 - 放不回就算了，至少不让 manifest 失败
                pass
    vals = [x0 / W, 1.0 - y1 / H, x1 / W, 1.0 - y0 / H]
    if not all(math.isfinite(v) for v in vals) or vals[2] <= vals[0] or vals[3] <= vals[1]:
        return None
    return [round(v, 5) for v in vals]


def _text_data_coordinates(text, axes, width, height):
    """Measure the native text transform, including its physical offset, in the output frame."""
    xlim, ylim = axes.get_xlim(), axes.get_ylim()
    p0, p1 = text.get_transform().transform(list(zip(xlim, ylim, strict=True)))
    result = {
        "x": [*xlim, p0[0] / width, p1[0] / width],
        "y": [*ylim, 1 - p0[1] / height, 1 - p1[1] / height],
    }
    for dim, axis, value in zip(
        ("x", "y"), (axes.xaxis, axes.yaxis), text.get_position(), strict=True
    ):
        name = axis.get_scale()
        lo, hi, start, end = result[dim]
        if (
            not all(math.isfinite(v) for v in (lo, hi, start, end))
            # 环形轴上两角落在同一高度时只差末位舍入：按相等算，否则同一画面时有时无
            or math.isclose(start, end, rel_tol=0, abs_tol=1e-9)
            or lo == hi
            or not all(_in_scale_domain(name, v) for v in (lo, hi, value))
        ):
            raise ValueError("Invalid text coordinate range")
        transform = axis.get_transform()
        if limits := getattr(transform, "_tavotto_linear_break", None):
            result[dim + "scale"] = limits
        elif isinstance(transform, mpl.scale.SymmetricalLogTransform):
            threshold = transform.linthresh
            # Normalize the inner linear segment to unit slope. Measure one
            # natural log unit on the outer branch from the actual axis transform.
            edge, outer = transform.transform([threshold, math.e * threshold])
            step = threshold * (outer / edge - 1)
            if not math.isfinite(step) or step <= 0:
                raise ValueError("Invalid symmetric log text coordinate range")
            result[dim + "scale"] = {"linthresh": threshold, "logstep": step}
            # Origin's log scale can have a linear inner region but still requires positive data.
            if name == "log":
                result[dim + "scale"]["positive_only"] = True
        elif name in ("linear", "log", "logit"):
            result[dim + "scale"] = name
        else:
            raise ValueError("Unsupported text coordinate scale")
    return result


def _projected_tick_widths(state: FigState, axes: dict) -> dict:
    """只记录已生效的三维主刻度线宽。不调用 locator，不改变已绘制的刻度。"""
    widths = {}
    for gid, prop in state.applied:
        if prop != "width" or gid.partition(".")[0] not in axes:
            continue
        ticks = state.index.get(gid)
        if not isinstance(ticks, TickSet) or ticks.ax.name != "3d":
            continue
        try:
            axis = getattr(ticks.ax, ticks.which + "axis")
            width = float(axis.get_tick_params(which="major").get("width"))
            if not 0 < width < math.inf or not axis.majorTicks:
                continue
            if any(
                not getattr(effect, "_tavotto_tick_width", False)
                for tick in axis.majorTicks
                for effect in tick.tick1line.get_path_effects()
            ):
                continue
        except Exception:  # noqa: BLE001 -- 自定义轴读不到线宽时只留下这一条，不牵连整套排版。
            continue
        widths[gid] = width
    return widths


def _script_layout(state: FigState) -> dict | None:
    """已同时调整图幅和子图的图，记录重画所需的原生坐标（ADR 0171 / 0098）。

    这次 draw 之后，图幅里的分数已经换算成每个轴所属的 Figure / SubFigure 里的
    数字。拿 set_position 接受的原框，不取等比例轴在框内缩过一次的可见范围。
    不再画一遍，不根据四舍五入后的屏幕框反推，脚本端也不复刻引擎的坐标换算。
    """
    applied = state.applied
    if ("figure", "size_mm") not in applied:
        return None
    positions = [gid for gid, prop in applied if prop == "position"]
    if not positions or any(prop in ("frame", "orientation", "extend") for _, prop in applied):
        return None
    fig = state.fig
    if pathgeom.frame_suppressed(fig) or pathgeom.frame_unavailable(fig):
        return None
    try:
        from matplotlib.layout_engine import (
            ConstrainedLayoutEngine,
            PlaceHolderLayoutEngine,
            TightLayoutEngine,
        )

        engine = fig.get_layout_engine()
        automatic = engine is not None and not isinstance(engine, PlaceHolderLayoutEngine)
        if automatic and not isinstance(engine, (ConstrainedLayoutEngine, TightLayoutEngine)):
            return None
        axes = {}
        bars = []
        extended = []
        for gid in positions:
            ax = state.index.get(gid)
            if not isinstance(ax, Axes) or (automatic and ax.figure is not fig):
                return None
            cb = state.index.get(gid + ".colorbar")
            if isinstance(cb, ColorbarProxy):
                # 嵌套色条还要解开专属定位器里的原定位器，没有公开的写法。
                if "_mm_locator0" in vars(ax):
                    return None
                bars.append(gid)
                if cb.cb.extend != "neither":
                    if ax.get_axes_locator() is None:
                        return None
                    extended.append(gid)
            bounds = [float(v) for v in ax.get_position(original=True).bounds]
            if not all(map(math.isfinite, bounds)) or min(bounds[2:]) <= 0:
                return None
            axes[gid] = bounds
        if automatic:
            # 常驻 tight / constrained 会在下一次 savefig 改回去。只有所有主轴
            # 都已有明确落点时才能停下排版，不能顺带冻结没有编辑的轴。
            # 插图、次坐标轴与寄生轴由宿主轴带动，不需要独立指定位置。
            all_axes, children, parasites = ordered_axes(fig)
            pinned = {id(state.index[gid]) for gid in axes}
            if {id(ax) for ax in all_axes} - children - parasites - pinned:
                return None
        size = pathgeom.figsize_inches(fig)
        if not all(math.isfinite(v) and v > 0 for v in size):
            return None
        layout = {"figsize_in": list(size), "axes": axes, "colorbars": bars, "freeze": automatic}
        if extended:
            layout["extended_colorbars"] = extended
        if widths := _projected_tick_widths(state, axes):
            layout["projected_widths"] = widths
        return layout
    except Exception:  # noqa: BLE001 -- 自定义轴缺少原框也不能拖垮预览；此时不向脚本写出几何。
        return None


@_measure_font_cache()
def _measure_manifest(
    state: FigState, stem: str, arm, fig, renderer, min_hit=_MIN_HIT_PX, vector_metrics=True
) -> dict:
    # Agg 准备阶段换成矢量度量；最终 SVG renderer 本来就是那把尺，arm 是 no-op。
    arm(renderer)
    W, H = float(fig.bbox.width), float(fig.bbox.height)
    # draw 跳过的图例（隐藏 / 住在隐藏的 axes 里）按文档 dpi 补排一次版，否则它的
    # 文字几何是上一次画它那回的像素（#413）
    _layout_legends_for_measure(state, fig, vector_metrics)
    # 没被这次 draw 投影到的 3D 数据图元（隐藏的、或住在隐藏的 3D 轴里）按**当前**视角补投影
    _refresh_hidden_3d_projections(state)
    _refresh_hidden_marker_sizes(state)
    # 刻度伪元素按**当前**刻度状态对齐（必须在 draw 之后：标签的文字是 draw
    # 那一刻由 Formatter 填进去的）
    sync_tick_elements(state)
    budget = pathgeom.Budget()
    # 真实绘制次序（给 geometry 盖 `paint_order` / `fill_alpha` 用，命中评分据此分层）
    paint_ranks = pathgeom.paint_ranks(fig)

    elements = []
    #: `seriesrole.palette_series` 的按轴缓存（一次 manifest 里每个 axes 只判一遍装饰线）
    series_role_cache: dict[int, seriesrole.AxesFacts] = {}
    #: 同一逻辑系列的各部件（线层 / 点层）与代理图例对上的线：改系列样式的方案据此知道图内改不全（ADR 0219 修订 2026-12-14）
    series_parts = series_parts_index(state.elements)
    #: 登记了、却在这一轮 build 里被丢掉的元素（量不出几何 / 文字空了 / 刻度
    #: 没了）。**必须报出去**：`census` 判「已知」用的是登记表，所以这些元素
    #: 既不在 `elements` 里、也不会被普查报成漏掉——两头都不出现，正是普查
    #: 要防的那种静默消失（§35）。自定义 Artist 尤其容易撞上：只实现 `draw()`
    #: 而没重写 `get_window_extent()` 的，基类回的是空框。
    dropped: dict[tuple, int] = {}

    #: 这几种「丢弃」是**正常的**，报出去只会让诊断喊狼来了：刻度不是常驻
    #: artist（换 locator、改 xlim、翻色条方向都会让整组重来），空文字的标题
    #: 与轴标签本来就不该进元素树（`census` 的 docstring 写着同一条）。
    _DROP_CHURN_ROLES = ("ticks", "ticklabel")

    def _drop(el, why: str):
        # `not_drawn`：所在的轴不画（`set_axis_off()`），元素好好地登记着、只是这一刻
        # 画面上没有它——与空文字同类，是正常的缺席，不是静默消失
        if el["role"] in _DROP_CHURN_ROLES or why in ("empty_text", "gone", "not_drawn"):
            return
        cls = type(el["artist"])
        where = el["gid"].split(".", 1)[0]
        key = (f"{cls.__module__}.{cls.__qualname__}", where, why)
        dropped[key] = dropped.get(key, 0) + 1
        if why == "no_geometry" and type(el["artist"]) is Line2D:
            _note_unseen(where, el["artist"])

    #: 坐标区 → 画在图上、却没有大小的线的数据指纹（最远的读数就在箱体边上时的须）。它们不进 `elements`，
    #: 只有数据出图核对箱线时读：分得清「没有长度，看不见」与「漏画了」（`figureverify._box_checks`）
    unseen_lines: dict[str, list[dict]] = {}

    def _note_unseen(where: str, line):
        try:
            bb = line.get_window_extent(renderer)
            if not line.get_visible() or not _finite_box(bb) or bb.width > 0 or bb.height > 0:
                return
        except Exception:  # noqa: BLE001 —— 量不出就不写，验证按漏画处理
            return
        fp = data_fingerprint(line, fingerprint_budget)
        if fp is not None and fp["status"] == "ok":
            unseen_lines.setdefault(where, []).append(fp["parts"]["xy"])

    #: artist → 它在**元素表**里的 gid。色条要报「我给谁上色」
    #: （`mappable_gid`）——色条与它的 mappable 是同一份颜色映射状态的两个 gid
    #: （`ALIAS_GROUPS`），界面上「与图像共用色阶」这句话与「选中它」那个入口
    #: 的依据就是这条反查，不是猜两边 cmap 名字相同。
    #:
    #: **从 `state.elements` 建，不从 `state.index` 建。** index 里还有容器
    #: 消费掉的成员别名（`_alias_consumed_member`），那些 gid 指着同一个
    #: artist 却**不在元素表里**——发出去的话界面按它去 find 会扑空。这里要
    #: 回答的是「界面能选中的那一条是谁」，所以就从界面拿到的那张表反查。
    #:
    #: 说清楚：**这一条没有用例守着**。要让两种写法算出不同答案，得有一个
    #: 既被容器消费掉、又是 ScalarMappable、还挂着色条的 artist——现有的图
    #: 一张都造不出来，硬造一个也不代表用户会遇到。所以它靠的是结构上的
    #: 正确（从界面拿到的那张表反查），不是靠一条断言。改动这里的人别指望
    #: 测试会拦你。
    slots: dict = {}
    slot_axes = None
    gid_by_artist_id: dict[int, str] = {}
    element_by_gid: dict[str, dict] = {}
    for el in state.elements:
        gid_by_artist_id.setdefault(id(el["artist"]), el["gid"])
        element_by_gid.setdefault(el["gid"], el)
    #: 别名解析用的反查表（含旧 gid 别名），按需建一次——绝大多数元素没有广播型 prop
    alias_rev: dict[int, str] | None = None
    alias_registered = frozenset(element_by_gid)
    #: Figure 没被任何 override 动过时，这一轮读出的字段就是「脚本原样」：顺手记进
    #: `state.pristine_fields`，`overrides.apply` 之后采 `value_original` 从这里取（见那里的注释）。
    #: 读数本来就要读，记一份不多花一次 `_fields_for`。
    pristine_fields: dict[str, dict] | None = (
        {} if not state.applied and not state.unrestored else None
    )
    if pristine_fields is not None:
        state.pristine_fields = pristine_fields

    fingerprint_budget = [FINGERPRINT_BUDGET]
    detail_budget = 24
    #: V-001 的计数配额：与指纹同一个上限、另一份计数器（见 `scale_domain`）
    scale_domain_budget = [FINGERPRINT_BUDGET]
    #: V-002 的计数配额：同一个上限、第三份计数器（见 `bar_baseline`）
    bar_baseline_budget = [FINGERPRINT_BUDGET]
    #: V-011 图例一侧的取法：条目数配额（与 geometry 同一个上限、另一份计数器，见 `legend_cover`）
    legend_cover_budget = [pathgeom.TOTAL_BUDGET]
    empty_key_boxes = {}
    for el in state.elements:
        artist = el["artist"]
        paint_artist = artist
        if not _owner_axis_drawn(el):
            _drop(el, "not_drawn")
            continue
        # 外框被藏起来时，框里的文字自己的 visible 仍是 True，但画面上没有它：不输出，
        # 免得看不见的字还能被点中、挡住下面的图，也不被预检去量。元素仍留在 state.elements
        # （overrides 按 gid 找得到），取消隐藏后下一轮 build 它们就回来。
        host_box = getattr(artist, "_mm_offsetbox_box", None)
        if host_box is not None and not host_box.get_visible():
            continue
        fields = _fields_for(el, state)
        if pristine_fields is not None:
            pristine_fields[el["gid"]] = {f["prop"]: f["value"] for f in fields if "value" in f}
        entry = {
            "gid": el["gid"],
            "role": el["role"],
            "label": el["label"],
            "draggable": el["draggable"],
            "editable": _with_value_original(fields, state, el["gid"]),
        }
        # 目标身份（ADR 0083）：前端写 override 时抄进 patch 的 `identity`，
        # 之后脚本结构变了，`overrides.apply` 拿它核对 gid 此刻指向的是不是同一个对象
        ident = state.identity.get(el["gid"])
        if ident is not None:
            entry["identity"] = ident
        if el["role"] in ("line", "scatter"):
            glyph = _glyph_fact(artist)
            if glyph is not None:
                entry["glyph"] = glyph
        # 同一逻辑系列的其它部件（线层 + 点层）：只写有别的部件时；改样式的方案靠它判断图内改不全
        if el["role"] in ("line", "scatter"):
            key = series_label_key(getattr(artist, "get_label", lambda: None)())
            ax_id = id(getattr(artist, "axes", None))
            others = (
                sorted(
                    g
                    for g, _a, _r, ax in series_parts.get(key, ())
                    if g != el["gid"] and ax == ax_id
                )
                if key
                else []
            )
            if others:
                entry["same_label_gids"] = others
        # 「是不是数据系列」（ADR 0210 修订 2026-12-09）：只在判成**装饰线**（小提琴 / 箱线的内部零件）时写 False，
        # 缺席 = 系列（与旧后端同义，前端保持现行为）；判不了也当系列
        if el["role"] == "line" and not seriesrole.palette_series(artist, series_role_cache):
            entry["palette_series"] = False
        # 脚本逐柱分了颜色的柱组（ADR 0210 修订 2026-12-11）：配色按这个分组逐柱上色，不把整组涂成一个颜色。
        # 整组同色时缺席（与旧后端同义）；颜色种类多到是「颜色跟着数值走」时整组不归配色管
        elif el["role"] == "bar_series":
            groups = seriesrole.bar_color_groups(_script_bar_colors(artist, el["gid"], state))
            if groups and max(groups) + 1 > seriesrole.MAX_BAR_COLOR_GROUPS:
                entry["palette_series"] = False
            elif groups:
                entry["palette_groups"] = groups
        # 主体（小提琴的面 / 箱线的箱体）：配色按脚本原来的填充色分类上色（第二期）；只写 True，缺席 = 不是主体
        if el["role"] in ("fill", "patch") and seriesrole.palette_body(artist, series_role_cache):
            entry["palette_body"] = True
        # 小提琴的伴随线组（matplotlib `violinplot` 的须 / 帽 / 均值 / 中位数）：原色与主体相同时配色让它跟着主体改
        if el["role"] == "linecoll" and seriesrole.palette_body_part(artist, series_role_cache):
            entry["palette_body_part"] = True
        if host_box is not None:
            # 框里的文字自己不可拖（落位归打包器）：按住它拖起来时，前端改拖的是这个外框
            # （`inFigureMoveOf` 认 `drag_host`；点一下仍是选中这段字）
            entry["drag_host"] = host_box.get_gid()
        # 只有描边、没有填充的柱：`facecolor` 字段报的是「打开填充会是什么色」，画面上没有它。只在没有填充时出现，图例核对用
        if el["role"] == "bar" and not artist.get_fill():
            entry["unfilled"] = True
        # 数据指纹（TAF L2「科学内容没被改」的前提）：只读事实，不是 override、不进文档
        fingerprint = data_fingerprint(artist, fingerprint_budget)
        if fingerprint is not None:
            entry["data_fingerprint"] = fingerprint
        if el["role"] == "bar_series" and (spans := bar_spans(artist, fingerprint_budget)):
            entry["bar_spans"] = spans
        if detail_budget and (el["role"] == "scatter" or isinstance(artist, (AxesImage, QuadMesh))):
            detail_budget -= 1
            if (detail := _layout_detail(artist, el["role"])) is not None:
                entry["layout_detail"] = int(detail)
        # 文字类元素的显示名跟着**当前**文字走：登记名是 build 那一刻的快照，
        # 改过字（或色条翻转把标签搬了家）之后它就成了旧内容，元素树里对不上
        if el["role"] in ("title", "axis_label", "text", "legend_text"):
            live_text = artist.get_text()
            info = _legend_entry_info(artist)
            if not live_text and info is None:
                _drop(el, "empty_text")
                continue
            entry["label"] = _relabel(el["label"], live_text)
            if info is not None:
                entry["legend_entry"] = info
                owner, entry_j = artist._mm_legend_entry  # noqa: SLF001
                glyph = _glyph_fact(legend_entries(owner).handle_of(entry_j))
                if glyph is not None:
                    entry["glyph"] = glyph
                if (parent := gid_by_artist_id.get(id(owner))) is not None:
                    entry["parent_gid"] = parent
                # 图例示意与它代表的曲线 / 柱看得见的样式对不上（`legend-style-mismatch`）：只读事实，
                # 只在**来源确证**（ADR 0219：创建图例时实际传入的就是同面板那条已画系列）、认得准、且确实不一致时
                # 出现，`legend_style_source` 写那条确证系列的 gid（不是 0034 猜的 `source_gid`）；
                # 一致 / 判不了 / 没确证时两个键整个缺席，预检输出逐字节不变
                verified = legend_verified_gid(artist)
                if verified:
                    try:
                        diffs = legend_style_mismatch(artist)
                    except Exception:  # noqa: BLE001 — 事实只是提示，量不了不拖垮清单
                        diffs = None
                    if diffs:
                        entry["legend_style_mismatch"] = diffs
                        entry["legend_style_source"] = verified
                else:
                    # 没确证来源的代理句柄：图例文字唯一对上一条线时，记下是哪条（改这条线时示意不会跟着变），
                    # 颜色 / 线型对不上再记 `legend_proxy_mismatch`；对不上 / 对上多条时两个键都缺席
                    try:
                        proxy = proxy_series_match(artist, series_parts)
                    except Exception:  # noqa: BLE001 — 事实只是提示，量不了不拖垮清单
                        proxy = None
                    if proxy is not None:
                        entry["legend_proxy_source"] = proxy[0]
                        if proxy[1]:
                            entry["legend_proxy_mismatch"] = proxy[1]
        if el["role"] == "legend":
            entry["legend_cover"] = legend_cover(
                artist, renderer, W, H, fig.dpi, legend_cover_budget
            )
            # 脚本的锚框这个模型摆不出来时**说得出为什么**（4 元组锚框 /
            # 非父容器变换，判据见 `overrides.legend_anchor_state`）。字段
            # 已经在 `_legend_fields` 里让出来了，这里补上那句理由——少一个
            # 控件而不给理由，用户只会以为漏了或坏了（#76 的老账）。
            reason = legend_anchor_state(artist)[1]
            if reason:
                entry.setdefault("unsupported_props", []).append(
                    {"prop": "loc_anchor", "reason": reason}
                )
        if el["role"] == "axes" and (shape := _layout_shape(artist)) is not None:
            entry["layout_shape"] = shape
        if el["role"] in ("axes", "axes3d"):
            # 前端可拖动/缩放子图占比（override axes position）。子 axes 的
            # 落位归父级的 locator 管，给不了这个能力——`_axes_fields` 那边
            # 同步不出 `position` 字段，两处必须一致，否则前端会拿着一个
            # 后端根本不认的 prop 发 override。
            entry["resizable"] = not el.get("position_locked", False)
            # 一组共享刻度的轴需要保留作者定义的同行、同列关系。
            if el["role"] == "axes" and any(
                len(group.get_siblings(artist)) > 1
                for group in (artist.get_shared_x_axes(), artist.get_shared_y_axes())
            ):
                entry["layout_shared_scale"] = True
            if el["role"] == "axes3d" or any(
                f.get("prop") == "aspect" and f.get("value") not in (None, "auto")
                for f in entry["editable"]
            ):
                if slot_axes is None:
                    axes, children, parasites = ordered_axes(fig)
                    # 归属父图的轴不单独参与分格。
                    slot_axes = [
                        a for a in axes if id(a) not in children and id(a) not in parasites
                    ]
                if artist in slot_axes:
                    entry.update(_spanning_peers(artist, state, gid_by_artist_id, slot_axes, slots))
            # 能力被挡掉时**说得出为什么**（`detect → guard → reason → issue → 修`）。
            # 没有这一环，用户看到的就是「位置那一栏凭空没有了」，而拖动、对齐、
            # 成组缩放也一起静默失灵——比不支持更难排查。渲染出口在
            # `web/src/components/inspector/UnsupportedProps.tsx`。
            reason = el.get("position_locked_reason")
            if reason:
                entry.setdefault("unsupported_props", []).append(
                    {"prop": "position", "reason": reason}
                )
            if el.get("visible_locked"):
                entry.setdefault("unsupported_props", []).append(
                    {"prop": "visible", "reason": "parasite_host_draw"}
                )
            if reason == "parasite_host_rect":
                # 纵横比同一个原因：寄生轴的框归宿主管（`_axes_fields` 同步不出 `aspect`）
                entry.setdefault("unsupported_props", []).append(
                    {"prop": "aspect", "reason": reason}
                )
            if artist in state.colorbar_axes:
                entry["is_colorbar"] = True
                entry["colorbar_gid"] = f"{el['gid']}.colorbar"
            follow = state.axes_follow.get(el["gid"])
            if follow:
                entry["follow_gids"] = follow
            if el.get("inset_of"):
                entry["inset_of"] = el["inset_of"]
            # 对数轴上画不出来的值（V-001 `log-axis-nonpositive`）：只读事实，只在某一维是 log 时出现。
            # 色条轴（值来自色阶）与 3D 轴不发——两维都不是 log 时键整个缺席，预检输出逐字节不变
            if el["role"] == "axes" and artist not in state.colorbar_axes:
                domain = scale_domain(artist, scale_domain_budget)
                if domain:
                    entry["scale_domain"] = domain
                # 柱的共同基线（V-002 `bar-baseline-truncated`）：只读事实，只在轴上有可见的柱时出现；
                # 范围与尺度由规则从本元素的 editable 读。没有柱时键整个缺席，预检输出逐字节不变
                baseline = bar_baseline(artist, bar_baseline_budget)
                if baseline:
                    entry["bar_baseline"] = baseline
            # 只读事实（不在 editable、不进文档）：这根轴的范围此刻是不是自动缩放算出来的。`set_[xy]lim` 会把它关掉。
            # TAF 的「目标范围外改动」靠它区分「自动缩放跟着变」与「显式改了坐标范围」（figureverify._auto_prop）。
            # `peers`：共享该方向范围的其他已登记轴。空列表是实际观测，缺键是未取得证据。
            autoscale: dict = {}
            peers: dict[str, list[str]] = {}
            for axis in ("x", "y"):
                probe = getattr(artist, f"get_autoscale{axis}_on", None)
                if not callable(probe):
                    continue
                autoscale[axis] = bool(probe())
                try:
                    sibs = getattr(artist, f"get_shared_{axis}_axes")().get_siblings(artist)
                except Exception:  # noqa: BLE001 —— 无法读取时不发该方向的证据
                    continue
                peers[axis] = sorted(
                    g for a in sibs if a is not artist and (g := gid_by_artist_id.get(id(a)))
                )
            # `expected`：自动缩放**此刻会算出**的范围（`autoscale_view` 的结果，不落到图上）。autoscale 开关只是最终状态——
            # `set_xlim(auto=True)`、先设再 `set_autoscalex_on(True)` 都会让它为 True 而范围其实是显式写的，数据范围（dataLim）
            # 的变化也分不开「自动跟着数据」与「显式写了个恰好包住的范围」；唯一分得开的事实是：实际范围 == 自动缩放会给的范围。
            # 色条轴（范围来自映射对象）与 3D 轴不发：它们的 dataLim 在撤销 / 重放后会漂（Inv Cbar / 3D 的「撤销后 manifest
            # 逐位一致」不变式），且判据本来也不看它。探测失败 / 非有限 = 不发 = 没证据。
            if autoscale and not (artist in state.colorbar_axes or el["role"] == "axes3d"):
                expected = _probe_autoscale_expected(artist, autoscale)
            else:
                expected = {}
            if autoscale:
                entry["autoscale"] = {
                    **autoscale,
                    **({"peers": peers} if peers else {}),
                    **({"expected": expected} if expected else {}),
                }
        elif not el["draggable"] and (el["role"] == "image" or _is_area_field(artist)):
            # 可拖的位图 / 集合（位置不是数据，不铺满宿主）：几何编辑归它自己，不代理回子图——
            # 前端 `inFigureMoveOf` 先看 `resizable`，代理着的话拖它会拖走整个子图
            # imshow 位图铺满宿主 axes，会在命中测试里盖住它——把几何编辑
            # 代理回宿主 axes（前端对 geom_gid 发 position override）。
            # **面状的色图集合同理**（2026-09-24，用户的 PRB 三联图 (b)(c)：
            # `pcolormesh` 铺满子图，点哪儿都选中网格，而网格既不可拖也不可缩——
            # 整张子图拖不动）。宿主落位不归 Tavotto 管（插图 / 寄生轴：
            # `position_locked`）时不宣称，与色条代理同一条判据。
            host_gid = gid_by_artist_id.get(id(getattr(artist, "axes", None)))
            host = element_by_gid.get(host_gid)
            if host is not None and not host.get("position_locked", False):
                entry["resizable"] = True
                entry["geom_gid"] = host_gid
        if el["role"] == "figure":
            entry["bbox"] = [0.0, 0.0, 1.0, 1.0]
            ink = _ink_bbox(fig, renderer, W, H)
            if ink is not None:
                entry["ink_bbox"] = ink
        elif el["role"] == "ticklabel":
            t = artist.live()
            if t is None or not t.get_text():
                _drop(el, "gone")
                continue
            entry["label"] = f"刻度 “{_snippet(t.get_text())}”"  # 改字后名字跟着变
            # 这个刻度在自己那根轴上的坐标（`figureverify` 核对类别名有没有标错位置）
            if artist.which in ("x", "y"):
                where = float(t.get_position()[artist.which == "y"])
                if math.isfinite(where):
                    entry["tick_at"] = where
            try:
                bb = t.get_window_extent(renderer)
                if bb.width <= 0 or bb.height <= 0:
                    _drop(el, "no_geometry")
                    continue
                entry["bbox"] = [bb.x0 / W, 1.0 - bb.y1 / H, bb.width / W, bb.height / H]
            except Exception:
                _drop(el, "no_geometry")
                continue
        elif el["role"] == "ticks":
            host = gid_by_artist_id.get(id(artist.ax))
            if host:
                axis = getattr(artist.ax, artist.which + "axis")
                entry["tick_host"] = {
                    "axes_gid": host,
                    "axis": getattr(axis, "_tavotto_tick_dimension", artist.which),
                }
            if (pad := uniform_tick_pad(artist)) is not None:
                entry["tick_pad_pt"] = pad
            projected = artist.projected_labels
            boxes = []
            for t in () if projected else artist.labels:
                try:
                    bb = t.get_window_extent(renderer)
                    if bb.width > 0 and bb.height > 0:
                        boxes.append(bb)
                except Exception:
                    pass
            if projected:
                paint_artist, label_boxes, has_locators, projected_props = projected
                if label_boxes:
                    box = Bbox.union(label_boxes)
                    entry["bbox"] = [box.x0, 1 - box.y1, box.width, box.height]
                else:
                    entry["bbox"] = [0.0, 0.0, 0.0, 0.0]
                entry["geometry"] = {
                    "kind": "multi_path",
                    "paths": [
                        {
                            "closed": True,
                            "points": [
                                [b.x0, 1 - b.y0],
                                [b.x1, 1 - b.y0],
                                [b.x1, 1 - b.y1],
                                [b.x0, 1 - b.y1],
                            ],
                        }
                        for b in label_boxes
                    ],
                    "fill": True,
                    "stroke": False,
                }
                props = set(projected_props)
                if has_locators:
                    props.update(("major_mode", "major_step"))
                # Category labels keep their worksheet positions but the
                # intervening marks still use the regular XY locators.
                if has_locators or (artist.which in ("x", "y") and "minor_length" in props):
                    props.add("minor_visible")
                    if tick_minor_visible(artist.ax, artist.which):
                        props.update(("minor_mode", "minor_step"))
                entry["editable"] = [f for f in entry["editable"] if f["prop"] in props]
                for f in entry["editable"]:
                    if f["prop"] in ("major_mode", "minor_mode"):
                        f["options"] = list(dict.fromkeys([f["value"], "step"]))
                    elif f["prop"] == "format":
                        f["options"] = [v for v in f["options"] if v == "auto" or v.endswith("f")]
            elif boxes:
                x0 = min(b.x0 for b in boxes)
                y0 = min(b.y0 for b in boxes)
                x1 = max(b.x1 for b in boxes)
                y1 = max(b.y1 for b in boxes)
                entry["bbox"] = [x0 / W, 1.0 - y1 / H, (x1 - x0) / W, (y1 - y0) / H]
            elif properties := getattr(
                getattr(artist.ax, artist.which + "axis"), "_tavotto_grid_locator_fields", None
            ):
                # A bound grid or colour scale has a real locator even with its labels
                # hidden. Keep its inspector without giving it a canvas hit target.
                entry["bbox"] = [0.0, 0.0, 0.0, 0.0]
                entry["geometry"] = {
                    "kind": "multi_path",
                    "paths": [],
                    "fill": False,
                    "stroke": False,
                }
                entry["editable"] = [f for f in entry["editable"] if f["prop"] in properties]
                for field in entry["editable"]:
                    if field["prop"] == "major_mode":
                        field["options"] = ["auto", "step"]
                    elif field["prop"] == "visible":
                        field.update(visibility_field(state.applied[el["gid"], "visible"]))
            else:
                _drop(el, "no_geometry")
                continue
        elif isinstance(artist, SeriesGroup):
            boxes = []
            # 完全被裁到框外的 Patch 成员：子元素自己的 bbox 保留数据位置（可选），但
            # 不并入**系列**的并集——否则系列框又伸出轴外，而超过 MAX_MARKERS 时
            # geometry 省略，前端正是拿这个并集矩形选中 / 命中。全部成员都在外时才退回
            # 数据位置的并集（与单元素「全在外不折」同一取舍：框不塌成点、系列仍可选）
            outside_boxes = []
            members = _series_parts(artist)
            for m in members:
                try:
                    # 成员里混着 Collection（误差棒的横杠、茎叶的茎）——它们的
                    # get_window_extent 多半是无穷大空框，走同一条退路
                    bb = (
                        _collection_bbox(m, renderer)
                        if isinstance(m, Collection)
                        else m.get_window_extent(renderer)
                    )
                    if bb is not None and (bb.width > 0 or bb.height > 0):
                        if isinstance(m, Patch):
                            bb, _folded, outside = _fold_into_clip(m, bb)
                            if outside:
                                outside_boxes.append(bb)
                                continue
                        boxes.append(bb)
                except Exception:
                    pass
            if not boxes:
                boxes = outside_boxes
            if not boxes:
                _drop(el, "no_geometry")
                continue
            x0 = min(b.x0 for b in boxes)
            y0 = min(b.y0 for b in boxes)
            x1 = max(b.x1 for b in boxes)
            y1 = max(b.y1 for b in boxes)
            entry["bbox"] = [x0 / W, 1.0 - y1 / H, (x1 - x0) / W, (y1 - y0) / H]
        elif isinstance(artist, ColorbarProxy):
            try:
                bb = artist.cb.ax.get_window_extent(renderer)
                entry["bbox"] = [bb.x0 / W, 1.0 - bb.y1 / H, bb.width / W, bb.height / H]
            except Exception:
                _drop(el, "no_geometry")
                continue
            # 稳定语义身份（宿主 + 序号）：`axes_i.colorbar` 是按邻居排序编的
            # 名字，这个才是「这是谁的色条」。两者都在 state.index 里认得出
            entry["colorbar_key"] = artist.identity
            entry["host_gid"] = artist.host_gid
            cb = artist.cb
            entry["colorbar_reversed"] = bool(
                cb.ax.xaxis_inverted() if cb.orientation == "horizontal" else cb.ax.yaxis_inverted()
            )
            # 色条的几何归它的**轴**（`axes_i` 的 position override，与位图代理到
            # 宿主子图同一套 `geom_gid` 机制）。色条元素与色条轴的 bbox 逐位相同，
            # 而命中测试里色条元素恒胜（容器有降权），于是从前点色条选中的是一个
            # 既没有手柄也拖不动的伪元素——「色条改不了大小和长度」
            # （2026-09-13 用户反馈）。色条轴落位不归 Tavotto 管时（插图里的
            # 色条：`position_locked`）这里也不宣称，两处判据同源。
            cbax = element_by_gid.get(artist.cbax_gid)
            if cbax is not None and not cbax.get("position_locked", False):
                entry["resizable"] = True
                entry["geom_gid"] = artist.cbax_gid
            # 这条色条给哪个元素上色。可选字段：mappable 没登记成元素（脚本
            # 自己造的 ScalarMappable）时就不发，界面不摆一个指向空处的链接
            mappable_gid = gid_by_artist_id.get(id(artist.cb.mappable))
            if not mappable_gid:
                # 独立 mappable 画不出任何东西；它若绑了一张反解位图（`RasterField`），
                # 色条上色的对象就是那张位图——换色图时它跟着重着色
                field = field_image_of(artist.cb, ordered_axes(fig)[0])
                mappable_gid = gid_by_artist_id.get(id(field)) if field is not None else None
            if mappable_gid:
                entry["mappable_gid"] = mappable_gid
            # 这条色条**还给谁上色**：与 mappable 共用同一份 norm 对象的其它元素
            # （`colorbarmodel.scale_siblings`）。色条的 cmap / vmin / vmax 也落到它们
            # 身上（别名组同一批），界面据此把「与 X 共用色阶」与「回到脚本原样」
            # 扩到整组。可选：没有兄弟就不发。
            # **只发此刻真在映射的**：组员是结构性的（按 family 定、一次会话里恒定，
            # 撤销才回得去），事实说的却是「这条色条此刻给谁上色」——有数组、颜色却写死
            # 的线组（`LineCollection(..., array=z, colors="red")`）换色图一个像素不动，
            # 界面上不能摆一条「与色条共用色阶」（#474 评审第四轮）。判据与它自己那侧的
            # cmap 字段同一处答案：`color_mapping_is_live`。
            # `scale_gids` 说的是**覆盖关系**（这条色条的 cmap override 落在谁身上），与色条
            # 自己的三个控件开不开闸（`colorbar_mapping_is_live`，见 `_colorbar_fields`）
            # 是两个问题：色条的 mappable 映射断了、控件收起来，先前写下的 cmap override
            # 却仍在给兄弟上色，兄弟页「回到脚本原样」要靠这份覆盖关系找到它、把它清掉
            # （#474 评审第七轮）。「兄弟页要不要摆链接」由前端按色条有没有 cmap 字段判
            # （`colorScalePartner`），不在这里合并成一个判据。
            scale = [
                g
                for g in scale_gids(state, artist.cb.mappable)
                if g != mappable_gid and color_mapping_is_live(state.resolve(g))
            ]
            if scale:
                entry["scale_gids"] = scale
            # **能力为什么不在，要说出来。** 少一个控件而不给理由，用户只会
            # 以为是漏了或是坏了。这里给的是稳定 code，供界面按 code 翻译成
            # 「这条色条横跨多个子图，方向切换在 1.0 里不支持」。
            #
            # 前端的出口是 `inspector/UnsupportedProps.tsx`（issue #76 已修）：
            # 属性名置灰 + 一句按 code 翻出来的原因。这里给 code 不给文案，
            # 措辞归界面——引擎发英文 code、界面出中英文，是 ADR 0008 之后
            # 用户可见文案的统一形态。
            # 可选字段：旧前端不认识它会原样忽略，写回自检只比 gid 集合与几何。
            hosts = colorbar_host_count(artist.cb)
            if hosts > 1:
                entry["unsupported_props"] = [
                    {
                        "prop": "orientation",
                        "reason": "multi_host_colorbar",
                        "detail": {"hosts": hosts},
                    }
                ]
        elif el["role"] == "legend_text" and (_entry_is_hidden(artist) or not artist.get_text()):
            # A hidden row is absent from the layout and belongs to the legend.
            # A displayed row with an empty caption still has its own key slot.
            leg = artist._mm_legend_entry[0]  # noqa: SLF001
            try:
                if _entry_is_hidden(artist):
                    bb = leg.get_window_extent(renderer)
                else:
                    if leg not in empty_key_boxes:
                        empty_key_boxes[leg] = empty_caption_boxes(leg, renderer)
                    bb = empty_key_boxes[leg][artist]
                entry["bbox"] = [
                    float(bb.x0 / W),
                    float(1.0 - bb.y1 / H),
                    float(bb.width / W),
                    float(bb.height / H),
                ]
            except Exception:
                _drop(el, "no_geometry")
                continue
        elif isinstance(artist, Collection):
            # 散点（PathCollection）**不再单开一支**：它当年之所以有自己的
            # 分支，是因为 `get_window_extent` 对集合回空框、需要用数据范围
            # 换算——而那正是 `_collection_bbox` 的第二级判据。两份实现同一
            # 件事就会各自演进，合成一处（见该函数的抬头）。
            bb = _collection_bbox(artist, renderer)
            if bb is None:
                _drop(el, "no_geometry")
                continue
            entry["bbox"] = _padded_bbox(bb, W, H, min_hit)
        else:
            try:
                if isinstance(artist, FigureImage):
                    # `fig.figimage(...)`：贴在图幅像素上，基类 `get_window_extent` 回空框；
                    # 它画在哪由 `get_extent()`（显示像素）说了算
                    x0, x1, y0, y1 = artist.get_extent()
                    bb = Bbox.from_extents(x0, y0, x1, y1)
                else:
                    bb = artist.get_window_extent(renderer)
                if isinstance(artist, Text):
                    bb = _text_ink_extent(
                        artist, bb, renderer, pdf_text=vector_metrics and state.pdf_text_metrics
                    )
                if not _finite_box(bb) or (bb.width <= 0 and bb.height <= 0):
                    # 这一支只剩**非 Collection** 的 artist（上面那支已经把
                    # 整族接走了），它们没有数据范围可换算——量不出框就如实
                    # 报进 `unsupported`，不许静默消失。
                    _drop(el, "no_geometry")
                    continue
                if isinstance(artist, Patch):
                    if el["role"] == "patch":
                        resize = patch_resize_geometry(artist)
                        if resize is not None:
                            entry["shape_bounds"], entry["shape_min_size"] = resize
                    # 先折进裁剪框再垫（只有 Patch：柱 / 色块 / 多边形，它们的框就是墨迹）
                    bb = _fold_into_clip(artist, bb)[0]
                # 水平 / 垂直的扁平线（基线、参考线）单边为 0，垫成可点中的窄条
                entry["bbox"] = _padded_bbox(bb, W, H, min_hit)
            except Exception:
                _drop(el, "no_geometry")
                continue
        # 边框线几何（figure 分数、top-origin）：坐标轴四边的直接操作命中区
        # 据此建立。与 geometry 同样是**渲染派生数据**，不进文档。色条轴不给
        # ——它的刻度归色条元素管，两处各摆一套控件只会互相盖写。
        if el["role"] == "axes" and artist not in state.colorbar_axes:
            spines = spine_geometry(artist, W, H, paint_ranks)
            if spines:
                entry["spines"] = spines
            # 网格线 / 刻度线（按轴成组）：外部审阅页的点选目标，画布不读
            entry.update(axes_guides(artist, W, H, paint_ranks))
        # 路径几何（figure 分数、top-origin）：曲线 / 填充 / 独立形状的选中轮廓
        # 与命中判据。**渲染派生数据**，不进用户文档、不是 override——xlim /
        # scale / position / figsize / aspect / 色条方向一变，下一版就是新的。
        # 散点给的是每颗 marker 的轮廓（标记数有上限，超了退回 bbox）。
        # 没有 geometry 的元素（文字、图例、容器）前端照旧用 bbox。
        # `collection` / `linecoll`（等值线、hlines / vlines 的线组）也描真实
        # 路径：它们的 bbox 常常就是整个子图，会把底下热力图 / 位图的点击偷走。
        if el["role"] in ("line", "fill", "patch", "scatter", "collection", "linecoll"):
            # 无连线的点图即使超出可点击轮廓上限，仍有可供排版估计的中心点。
            # 复用同一轮变换结果，不再采集一遍长序列。只把档位写进清单。
            centers = [] if detail_budget and el["role"] == "line" else None
            geom = pathgeom.element_geometry(artist, W, H, budget, marker_centers=centers)
            if centers:
                detail_budget -= 1
                if (detail := _layout_detail(artist, "line", centers.pop())) is not None:
                    entry["layout_detail"] = int(detail)
            if geom is not None:
                entry["geometry"] = geom
            # 线 / 散点序列的首个 / 末个数据点（Agent 锚点 first / last 用；不从抽稀后的 geometry 反推）
            if el["role"] in ("line", "scatter"):
                ends = pathgeom.series_endpoints(artist, W, H)
                if ends is not None:
                    entry["endpoints"] = ends
        elif el["role"] == "artist" and id(artist) in state.stroke_sources:
            lines = state.stroke_sources[id(artist)]
            if lines.get_paths():
                geom = pathgeom.element_geometry(lines, W, H, budget)
                if geom is not None:
                    entry["geometry"] = geom
            else:
                entry["geometry"] = {
                    "kind": "multi_path",
                    "paths": [],
                    "fill": False,
                    "stroke": False,
                }
        elif el["role"] == "bar_series":
            # 柱形系列是伪元素（SVG 里没有它的节点），并集 bbox 会把柱与柱之间的
            # 空白一起罩住——选中一组柱画出来的是一个大矩形，认不出选中的是
            # 「这几根柱」。逐根描柱，与散点逐颗描 marker 同一取舍。
            geom = pathgeom.patch_group_geometry(artist.artists, W, H, budget)
            if geom is not None:
                entry["geometry"] = geom
        elif el["role"] in ("errorbar", "stem_series"):
            # 误差棒 / 茎叶系列同样是伪元素：并集 bbox 把数据点、误差线、帽与其间的
            # 空白一起罩住，几组交错时还互相罩住、点这组选中那组（ADR 0086）。
            # 几何 = 各成员按自己那一族出的几何的并（`series_group_geometry`）。
            geom = pathgeom.series_group_geometry(_series_parts(artist), W, H, budget)
            if geom is not None:
                entry["geometry"] = geom
        # 色阶组里的映射图元也发 `scale_gids`（组里的**其它**成员）：任一成员改 cmap 都是整组改
        # （ADR 0135 修订），前端据此清同组其它成员上的 cmap override、并在「回到脚本原样」时一起清
        if el["role"] in ("fill", "scatter", "collection", "image") and color_mapping_is_live(
            artist
        ):
            peers = [
                g
                for g in scale_gids(state, artist)
                if (m := state.resolve(g)) is not None and color_mapping_is_live(m)
            ]
            if peers:
                entry["scale_gids"] = peers
        # 色阶组的结构性成员（`_cmap_alias_gids`，唯一出处）：任一成员改 cmap 都是整组改，前端写 cmap 时
        # 在同一次 commit 里清掉这些 gid 上的旧 cmap override——含映射此刻被关掉、控件收起来的成员
        # （它的旧 override 仍按整组重放）与独立色条的同伴（#1159 评审）。可选：组里只有自己就不发。
        if any(f.get("prop") == "cmap" for f in entry.get("editable") or []):
            group = [g for g in _cmap_alias_gids(state, artist, el["gid"]) if g != el["gid"]]
            if group:
                entry["cmap_group_gids"] = group
        # 广播型字段「会盖掉谁」（`overrides.alias_covers`，唯一出处）：前端写入口据此保证一个量只留一个
        # override 地址——写广播端清掉被盖的窄端、写 1:1 的窄端清掉广播端（否则引擎里窄端永远排在广播之后，
        # 控件读到另一端的旧值）。可选：不是广播端 / 没有被盖的就不发；旧前端忽略它。
        if alias_rev is None:
            alias_rev = state_reverse_index(state)
        covers = alias_covers(state, alias_rev, artist, el["gid"], alias_registered)
        if covers:
            entry["alias_covers"] = covers
            # 其中哪些是纯别名（可反向清广播端，见 `overrides.ALIAS_PURE`）；可选
            if pure := alias_pure(artist, covers):
                entry["alias_pure"] = pure
        # 箭头：端点（figure 分数、top-origin，[尾, 头]）随 manifest 下发，前端据此画
        # 端点手柄、整体拖动 / 单端拖动都写 endpoints_frac override。两类出端点：
        # 独立箭头（端点就是 patch 自己的 posA / posB）与**纯箭头注释**（端点是注释的
        # xyann / xy，patch 每次 draw 按它们重定位——所以从注释算，不读 patch 上一帧
        # 的缓存）。有字的注释、坐标系逆算不回去的注释不出（`annotation_arrow_owner`）
        if el["role"] == "arrow_patch":
            # 带文字的标注的箭头：位置归文字（尾巴从文字框算、尖钉在 xy），前端拖它时说
            # 「拖文字」——得先知道它**属于**一段有字的标注，别按 gid 形状猜（ADR 0100）
            owner = getattr(artist, "_mm_annotation", None)
            if owner is not None and owner.get_text():
                entry["arrow_of"] = el["gid"].rsplit(".", 1)[0]
            disp = None
            ann = annotation_arrow_owner(artist)
            try:
                if ann is not None:
                    disp = annotation_arrow_display(ann)
                elif getattr(artist, "_mm_arrow_standalone", False) and not isinstance(
                    artist, ConnectionPatch
                ):
                    # `ConnectionPatch` 的两端由 xyA / xyB + 各自坐标系决定，`_posA_posB` 是构造时的
                    # 占位 (0,0)→(1,1)：从它算端点会把手柄画到图幅对角，拖了也一个像素不动。
                    # 不出端点，走下面那支描真实箭杆（可选中、改样式）
                    pts = getattr(artist, "_posA_posB", None)
                    if pts is not None:
                        conv = getattr(artist, "_convert_xy_units", lambda p: p)
                        disp = artist.get_transform().transform([conv(pts[0]), conv(pts[1])])
            except Exception:
                disp = None
            if disp is not None:
                entry["arrow_endpoints"] = [
                    [round(float(x) / W, 4), round(1.0 - float(y) / H, 4)] for x, y in disp
                ]
                # 端点箭头不出 geometry（前端按端点线命中），次序写在元素级：箭头画在后画的
                # 不透明填充下面时，前端据此把它降层（ADR 0086 修订）
                arrow_order = pathgeom.paint_order_of(artist, paint_ranks)
                if arrow_order is not None:
                    entry["paint_order"] = arrow_order
            else:
                # 不出端点的箭头（带字注释的箭头、坐标系逆算不回去的）从前只有 bbox：
                # 弯箭杆的 bbox 是一大块空白，点空白也选中它（ADR 0086）。描真实的
                # 箭杆与箭头；它不能单独拖，没有端点契约可冲突。
                geom = pathgeom.element_geometry(artist, W, H, budget, arrow_path=True)
                if geom is not None:
                    entry["geometry"] = geom
        # 文字 / 标题 / 轴标签 / 图例（画布按 bbox 命中、没有 geometry）：次序写在元素级，
        # 被后画的不透明填充盖住时前端据此降层。拿不到次序就不写（前端回到旧面积评分）
        # （图例文字 / 轴标签不是 Axes 的直接 child：`paint_ranks` 让叶子的后代继承叶子的次序）
        if el["role"] in ("text", "title", "axis_label", "legend", "legend_text"):
            ink_order = pathgeom.paint_order_of(artist, paint_ranks)
            if ink_order is not None:
                entry["paint_order"] = ink_order
        # 绘制事实：命中评分要知道「谁画在谁上面」与「上面那块填充盖不盖得住」
        # （ADR 0086）。在所有 geometry 分支之后统一盖章，包括不出端点的箭头。
        if "geometry" in entry:
            pathgeom.stamp_paint(entry["geometry"], paint_artist, paint_ranks)
        # 裁剪框（figure 分数、top-origin）：matplotlib 会在这个框处把这个元素
        # 切掉，框外的部分一笔都不会画。**bbox 不含这一维**——数据远超坐标轴
        # 范围的散点 / 曲线，`get_window_extent` / `get_datalim` 给的是**未裁剪的
        # 整个数据范围**，于是 xlim 之外的一个离群点能把 bbox 撑到图幅的几百倍，
        # 而图幅边界处其实一点内容都没丢。预检的「元素超出图幅」据此把主语从
        # 「这个元素的数据到哪儿」换成「这个元素真画出来的那部分到哪儿」。
        # 缺席 = 不裁 / 裁不掉任何东西。
        clip = _clip_bbox(artist, W, H)
        if clip is not None:
            entry["clip_bbox"] = clip
            # 代理给宿主子图的面状元素（位图 / 色图网格）：bbox 收到**画出来的那块**。
            # `pcolormesh(shading="nearest")` 的数据范围比 ylim 宽时，未裁剪的 bbox
            # 能从下一排面板一直伸进上一排（2026-09-24 用户的 PRB 三联图：(b) 的网格
            # bbox 盖到了 (a) 的下半截）——而前端拿 bbox 中心出吸附参考线、拿它当
            # 键盘轮换的探针，这两处都假定 bbox 就是那块面。别的角色保持数据范围
            # 口径不动（扁平线垫出来的可点宽度不能被子图框削掉）。
            if entry.get("geom_gid") and el["role"] != "colorbar":
                entry["bbox"] = _intersect_frac(entry["bbox"], clip) or entry["bbox"]
        # ---- 几何总闸：非有限值一个都不许出去 ----
        # 逐个分支补 `isfinite` 是补不完的（分支还会再长），而漏一个的后果
        # **取决于走哪条控制面**：Python 的 `json.dumps` 照写 `NaN` /
        # `Infinity` 字面量、`json.loads` 也照收，于是 Python 渲染池一路绿灯；
        # 而 workerd（Rust serde_json）**严格按 RFC 8259 拒收整帧**，报
        # 「渲染进程往协议管道里写了非 JSON 的内容」并重启会话——同一份
        # manifest，两条控制面两个结果。
        #
        # 真实触发路径（CompatBench 的 ax_secondary_x 抓到的）：
        # `secondary_xaxis(functions=(1000/v, 1000/v))` 在 v=0 处映射出 inf，
        # 刻度标签的包围盒变成 `[inf, nan, nan, nan]`。而 ticklabel 那条分支
        # 的守卫是 `bb.width <= 0`——**`nan <= 0` 为假**，NaN 大摇大摆地过。
        #
        # 量不出位置的元素本来也选不中、画不了描边，丢掉与既有「零尺寸包围盒
        # 就 continue」是同一个取舍。丢了要说出来，别静默。
        if not _finite_geometry(entry):
            print(
                f"[manifest] {el['gid']} 的几何不是有限值，已丢弃"
                f"（bbox={entry.get('bbox')} anchor={entry.get('anchor')}）",
                file=sys.stderr,
            )
            _drop(el, "not_finite")
            continue

        # 可拖元素附带锚点（figure 分数、top-origin），拖动换算用
        if el["draggable"]:
            try:
                if isinstance(artist, Text):
                    dx, dy = artist.get_transform().transform(artist.get_position())
                    drag_prop = "pos_frac"
                    data_axes = getattr(artist, "_tavotto_data_axes", None)
                    if data_axes is not None:
                        entry["data_coordinates"] = _text_data_coordinates(artist, data_axes, W, H)
                        drag_prop = "pos_data"
                    elif isinstance(artist, Annotation):
                        if _annotation_is_callout(artist):
                            entry["is_callout"] = True
                    elif (
                        el["role"] == "text"
                        and type(artist) is Text
                        and (host := getattr(artist, "axes", None)) is not None
                        and getattr(host, "name", "") != "3d"
                        and _depends_on(artist.get_transform(), host.transData)
                    ):
                        # 按数据坐标写的文字（柱顶数字）：报事实，不进 `editable`，排版让开误差棒时用
                        entry["offset_pt"] = text_offset(artist)
                elif isinstance(artist, (AnchoredOffsetbox, AnnotationBbox)):
                    # 锚定框 / 插框：锚点 = 框的左下角，与 setter 同一把尺（`offsetbox_frame`：
                    # AnnotationBbox 不含箭头）
                    bb = offsetbox_frame(artist, renderer)
                    dx, dy = bb.x0, bb.y0
                    drag_prop = "pos_frac"
                elif isinstance(artist, Line2D):
                    # 图级的线与子图里位置不是数据的线：包围盒左下角，与 `overrides._place_line` 同一把尺
                    bb = artist.get_window_extent()
                    dx, dy = bb.x0, bb.y0
                    drag_prop = "pos_frac"
                elif isinstance(artist, (Collection, AxesImage, Table)):
                    # 位置不是数据的集合 / 位图 / 表格：与 `overrides._place_translated` 同一把尺
                    bb = pathgeom.layout_extent(artist)
                    dx, dy = bb.x0, bb.y0
                    drag_prop = "pos_frac"
                elif isinstance(artist, Patch):
                    # 独立形状：锚点用包围盒左下角。**与 setter 同一把尺**
                    # （`Patch.get_window_extent` = 路径经 transform 的范围，
                    # 不需要 renderer），否则第一次拖动就跳一格
                    bb = artist.get_window_extent(renderer)
                    dx, dy = bb.x0, bb.y0
                    drag_prop = "pos_frac"
                else:  # Legend：锚点用 bbox 左下角
                    bb = artist.get_window_extent(renderer)
                    dx, dy = bb.x0, bb.y0
                    drag_prop = "loc_frac"
                    if free_shift := getattr(artist, "_tavotto_free_shift", None):
                        shift_x, shift_y = free_shift(renderer)
                        dx, dy = dx - shift_x, dy - shift_y
                        if shift_x or shift_y:
                            # `anchor` + `anchor_shift` 仍是画出来的左下角：重放比对量它。
                            entry["anchor_shift"] = [shift_x / W, -shift_y / H]
                anchor = [dx / W, 1.0 - dy / H]
                if not all(math.isfinite(v) for v in anchor):
                    # 锚点是在总闸之后算的，自己再过一遍（见上面那段说明）
                    raise ValueError("anchor 不是有限值")
                entry["anchor"] = anchor
                entry["drag_prop"] = drag_prop
                if getattr(artist, "places_from_middle", False):
                    entry["anchor_follows_lines"] = True
                # 脚本把轴标题推得比默认（4 pt）远：报事实，不进 `editable`（界面不多一个框），排版缩图时用
                pad_axis = getattr(artist, "_mm_pad_axis", None)
                if pad_axis is not None and float(pad_axis.labelpad) > 4.0:
                    entry["labelpad_pt"] = round(float(pad_axis.labelpad), 3)
                # 只对自动定位的二维轴标题记录实测间距。手摆的标题不能
                # 通过改变 labelpad 取回空间。此处不取整，以免误认自定间距。
                if pad_axis is not None and getattr(pad_axis, "_autolabelpos", None) is True:
                    distance = float(pad_axis.labelpad)
                    if math.isfinite(distance):
                        entry["auto_labelpad_pt"] = distance
                # 整张图共用的轴标题 / 总标题（`fig.supxlabel` 等）：是谁就写谁，排版不必从位置猜它管哪几个子图
                for kind in ("suptitle", "supxlabel", "supylabel"):
                    if artist is getattr(state.fig, f"_{kind}", None):
                        entry["figure_label"] = kind
                if isinstance(artist, Line2D):
                    pts = _line_points_frac(artist, W, H)
                    if pts is not None:
                        entry["line_points"] = pts
            except Exception:
                entry["draggable"] = False
        # 缺字形：判据的主语是**真正会被画出来的那个 Text**。
        # 刻度文字登记的是 `TickLabel` 代理（真身在 `.live()`），按
        # `isinstance(artist, Text)` 判会安静地漏掉整整一类——而刻度文字
        # 恰恰是最容易出现 `×10⁵` 与中文单位的地方。放在这里是因为上面那些
        # 分支已经把「量不出几何 / 文字空了」的元素 `continue` 掉了。
        live_text = artist.live() if el["role"] == "ticklabel" else artist
        if el["role"] == "ticks":
            # 刻度组自己不是 Text：拿第一条画着字的标签代言整组（整条轴由
            # `tick_params` 统一设，各条不会分岔）。
            live_text = artist._first(lambda t: t, None)
        if isinstance(live_text, Text):
            # 「真正由哪张脸画」：字体缺失时的静默替代只有这一格量得出。
            # fname 锁住的文字只由那个文件画（族列表不起作用），两格都按它量。
            font_file = live_text.get_fontproperties().get_file()
            text_str = live_text.get_text()
            families = live_text.get_fontfamily() or []
            entry.update(
                font_faces(
                    text_str,
                    families,
                    live_text.get_math_fontfamily(),
                    font_file,
                )
            )
            # 分段排武装时（`mixedtext`，Tavotto 渲染的每一刻），`$` 外正文脸画不出的中日韩字交给回退链画：
            # 判法与普通文字相同；没武装（脚本自己的保存）才是「整行 mathtext、只问正文脸」
            by_mathtext = drawn_by_mathtext(live_text) and not mixedtext.armed()
            gone, subst, cjk_faces = _glyph_scan(
                text_str,
                families,
                font_file,
                mathtext=by_mathtext,
            )
            if gone:
                entry["glyphs_missing"] = gone
            # 「退到别的脸画出来了」与「画不出来」是两句话。压成一句的话，
            # 用户看到红灯却发现图上好好的，下一次就不看这盏灯了。
            if subst:
                entry["glyphs_fallback"] = subst
            # 汉字由回退链上哪张脸画的（ADR 0045）：预检拿它对出版规范的
            # 中日韩白名单，界面拿它回答「我的中文是什么字体」。
            if cjk_faces:
                entry["cjk_family"] = cjk_faces[0]
            # 文件级身份（ADR 0164）：画布「复制为标注」要用原图同一张脸；加字段协议，老前端原样忽略
            try:
                entry.update(
                    face_sources(
                        text_str,
                        families,
                        font_file,
                        live_text.get_fontproperties(),
                        mathtext=by_mathtext,
                    )
                )
            except Exception:  # noqa: BLE001 —— 身份是附加事实：采集失败只是少一个键，绝不拖垮 manifest
                pass
            # 文字块（ADR 0163）：「复制为画布文字标注」把标注摆在原文字的位置上。刻度组（`ticks`）是一组标签，
            # 没有「一块文字」可言，不出
            # 隐藏中的图例项也不出：它的 Text 已不在图例盒里，自己量出的位置是上一次布局的残影
            # （热态留着旧位置、清空重放是初始位置——「热态 == 重放」不变式据此红过）；本来就没画出来，也无从复制
            if el["role"] != "ticks" and not (
                el["role"] == "legend_text" and _entry_is_hidden(artist)
            ):
                try:
                    block = text_block(live_text, renderer, W, H)
                except Exception:  # noqa: BLE001 —— 附加事实：算不出 = 该元素不出 text_block（不可复制），绝不拖垮 manifest
                    block = None
                if block is not None:
                    entry["text_block"] = block
        elements.append(entry)

    if budget.skipped:
        # 降级要说出来：同一张图上有的曲线沿路径选、有的退回 bbox，
        # 不打这一行的话没人知道为什么
        print(
            f"[geometry] 点数预算用尽，{budget.skipped} 个元素退回 bbox "
            f"（TOTAL_BUDGET={pathgeom.TOTAL_BUDGET}）",
            file=sys.stderr,
        )

    groups = _colorbar_structure(state, elements)

    w_in, h_in = pathgeom.frame_size_inches(fig)
    out = {
        "stem": stem,
        "size_mm": [round(float(w_in) * 25.4, 2), round(float(h_in) * 25.4, 2)],
        "elements": elements,
        # 本机字体族，整份 manifest 只发一次（理由见 `_family_options`）。
        # 加字段协议：老前端不认识它会原样忽略，字体下拉照旧只有首选项。
        "font_families": list(installed_font_families()),
        "font_latin_only_families": list(installed_latin_only_families()),
        # 其中有中文名的：{族名: 中文名}，只给下拉显示用（值仍是族名）。
        # 加字段协议：老前端原样忽略，照旧显示族名。
        "font_family_names": dict(installed_font_display_names()),
        # 本机的字体回退尾巴：修改后的 .py 要拼出与引擎同一条族链（ADR 0171）。加字段协议，同上
        "font_fallback_tail": list(fallback_tail()),
    }
    frame = pathgeom.frame_report(fig)
    layout = _script_layout(state)
    if layout is not None:
        out["script_layout"] = layout
    if frame is not None:
        # 加字段协议：老前端原样忽略；没有 frame 的图不出现这个键（ADR 0098）
        out["frame"] = frame
    unavailable = pathgeom.frame_unavailable(fig)
    if unavailable is not None:
        # 脚本按 `bbox_inches` 存过盘、图幅却算不出来：这一版按 figsize 出图（可能切边），说出来
        # ——不说的话它与「脚本本来就不裁」分不开（ADR 0098 §一第 4 条）。加字段协议，同上
        out["frame_unavailable"] = unavailable
    if getattr(fig, MODIFIED_AFTER_SAVE_ATTR, False):
        # 脚本存完盘之后又改过这张图（ADR 0139 §八）：编辑的是脚本跑完的最终态，与磁盘上的文件不同。
        # 只在为真时出现；加字段协议，老前端原样忽略
        out["modified_after_save"] = True
        # ADR 0139 §九：编辑基础是保存那一刻的复制品（"restored"），还是还原不了而退回最终态（原因闭集）。同样只在有结论时出现
        moment = getattr(fig, SAVE_MOMENT_ATTR, None)
        if moment == "restored":
            out["save_moment"] = "restored"
        elif isinstance(moment, str):
            out["save_moment_unavailable"] = moment
    # 真实的组（共享色条的几个子图 + 那条色条）：可选、只在有组时出现。
    # 加字段协议：老前端不认识它会原样忽略，元素表与几何一个字节不变。
    if groups:
        out["groups"] = groups
    # 图的科研关系层（ADR 0219）：元素之间的关系与一致性发现，只读事实，下游（事实块、预检）只读这一份。
    # 逃生口 `TAVOTTO_NO_FIGURE_RELATIONS=1`：整个键不写，事实块、预检与今天逐字节相同。认关系出错只记 unknown
    if os.environ.get(figrelations.DISABLE_ENV) != "1":
        out["relations"] = figrelations.build(state, elements)
    # 诊断字段：画在图上、却没进元素表的 artist（`census` 在 instrument 里采）。
    # 可选、只在非空时出现——旧前端不认识它会原样忽略，写回自检只比 gid 集合
    # 与几何，不看这里。有它才谈得上「知道自己漏了什么」（§35）。
    # 登记了却量不出几何的那些同样要报：`census` 判「已知」用的是登记表，
    # 不并进来的话它们在 `elements` 与 `unsupported` 两头都不出现——那正是
    # 「不许静默消失」要防的情况（自定义 Artist 只实现 draw、没重写
    # get_window_extent 时基类回空框，就会走到这儿）。
    rows = list(state.unregistered)
    rows += [
        {"cls": cls, "where": where, "count": n, "reason": why}
        for (cls, where, why), n in sorted(dropped.items())
    ]
    if rows:
        out["unsupported"] = rows
    if unseen_lines:
        out["unseen_lines"] = unseen_lines
    # 有面、没做颜色映射、又不在配色名单里的数据型 `fill`（小提琴主体、`fill_between` 的带）个数：可选、只在 > 0 时出现。
    # 加字段协议：老前端忽略；配色据此在「剩下的候选全是装饰线」时整张面板不上色并说明（ADR 0210 修订 2026-12-09）
    unclaimed = seriesrole.unclaimed_count(
        (state.index.get(e["gid"]) for e in elements if e["role"] == "fill"),
        series_role_cache,
    )
    if unclaimed:
        out["palette_unclaimed"] = unclaimed
    return out


# `overrides.apply` 采「脚本原样」时按这里的字段读法记下 `value_original`（见 `_field_values`）
set_original_reader(_field_values)
# 图内副本（ADR 0207）在 `overrides._ensure_copy` 里建出来，登记走同一个 `_register`
set_element_registrar(_register)
