"""渲染时派生的**路径几何**（worker 子进程内使用）。

manifest 的 bbox 回答的是「这个元素占了多大一块」——排版、缩放、对齐都够用，
但它当不了选中轮廓，也当不了命中判据：一条斜曲线、一块 fill_between、一个
多边形，包围盒里绝大部分是空白。拿它画选择框，用户看到的是一个跟图形对不上
的矩形；拿它做命中，用户在空白处点一下就误选了别的东西。

这里把 matplotlib **真正画出来的那条路径**取出来，交给前端沿路径描边与命中。

约定（改动前先读）：

* 坐标与 bbox 同一套：**figure 分数、y 向下（top-origin）**。
* geometry 是**渲染派生数据**：每次 `build_manifest` 现算，不进用户文档、
  不是 override、不参与写回。xlim / scale / axes position / figsize / aspect /
  色条方向——任何会触发重排的操作，下一版 manifest 里它自然就是新的。
* 取路径一律走 artist 自己的 `get_path()/get_paths()` + `get_transform()`，
  非仿射那一段（对数轴）先 `transform_path_non_affine` 再交给仿射部分——
  与 `Line2D.draw` / `Collection._prepare_points` 同一条路，不另起炉灶。
  自己拿 `get_xydata()` 乘矩阵会在对数轴、单位转换、drawstyle="steps-*"
  上各错一次。
* 贝塞尔由 `Path.cleaned(curves=False)` 在 **display 空间**里自适应细分成
  折线：容差天然是显示像素级的，前端不必也不该去猜控制点。
* NaN / masked 断点由 `remove_nans=True` 拆成多条子路径——一条断开的曲线
  是多条线，不是一条穿过空洞的直线。
* 全程走 numpy 数组，**不逐点做 Python 循环**：两万点的谱线上那条循环本身
  就要 500ms 以上，比整次渲染还慢（见 `_display_subpaths` 的注释）。

点数控制（确定性，不随机抽点）：先按 `_TOL_PX` 显示像素做 Ramer–Douglas–
Peucker 抽稀，超过 `_MAX_POINTS` 就按 `_TOL_GROWTH` 逐档放大容差重来，
仍超上限或几乎不能简化时分段保留极值和端点。整份 manifest 另有一个总点数预算，用完之后的
元素不再出 geometry——前端对没有 geometry 的元素本来就退回 bbox，这是
**有意的降级**，并会在 stderr 上说明是哪一个元素被降级了。

散点（PathCollection，`_marker_subpaths`）与**只有 marker 没有连线的 Line2D**
（`_line_marker_subpaths`）出的是**每一颗 marker 的轮廓**，两者共用同一段盖章
逻辑 `_stamp_markers`：形状只拍平一次、按尺度分档抽稀、其余各颗是一次批量仿射；
标记数超过 `MAX_MARKERS`（两种 artist 同一个数）整组退回 bbox，同样在 stderr
上说明。既有连线又有 marker 的 Line2D 仍只描折线（理由见 `element_geometry`）。

柱形系列（`ax.bar()` 的 BarContainer，`patch_group_geometry`）出的是**每一根柱
的轮廓**：一根柱一条闭合子路径，同一个上限、同一种降级。

误差棒 / 茎叶系列（`series_group_geometry`）是成员几何的**并**：数据线、误差线、
帽、茎各按自己那一族出，合成一份——一个成员给不出就整组退回 bbox。
"""

from __future__ import annotations

import math
import sys
import weakref
from contextlib import ExitStack, contextmanager

import numpy as np
from matplotlib import cbook, colorbar
from matplotlib.axes import Axes
from matplotlib.collections import Collection, PathCollection, PolyCollection, QuadMesh
from matplotlib.colors import to_rgba
from matplotlib.figure import FigureBase, SubFigure
from matplotlib.layout_engine import ConstrainedLayoutEngine, TightLayoutEngine
from matplotlib.lines import Line2D, _mark_every_path
from matplotlib.markers import MarkerStyle
from matplotlib.patches import FancyArrowPatch, Patch
from matplotlib.path import Path
from matplotlib.transforms import Affine2D, Bbox

#: RDP 抽稀容差（display 像素）。0.4px 在任何缩放下都看不出偏差，
#: 而一条 5000 点的谱线通常能掉到两三百点。
_TOL_PX = 0.4
#: 单条子路径的点数上限（600 点 ≈ 一条 600px 宽曲线每像素一个点）。
_MAX_POINTS = 600
_TOL_GROWTH = 1.6
_TOL_ROUNDS = 8
#: 超过这个点数先按段取极值压一遍再做 RDP（见 `_block_extremes` 的性能注释）
_DECIMATE_ABOVE = 4 * _MAX_POINTS
#: 一份 manifest 的总点数预算（超出的元素退回 bbox）。
TOTAL_BUDGET = 8000
#: 一个元素逐颗出 marker 轮廓的**标记数上限**（散点 PathCollection 与只有 marker
#: 的 Line2D 共用这一个数——消费侧的账不分它们来自哪种 artist），超过就整组退回
#: bbox。
#:
#: 上限量的是消费侧，不是生产侧——生产侧每个 marker 只是一次小矩阵乘（形状
#: 只拍平一次，见 `_stamp_markers`），两万颗也只要几十毫秒；贵的是下游：
#: 每次渲染往返都要带的 manifest JSON、前端每次指针移动沿**全部**线段算的距离、
#: 每次选中都要重建的覆盖层 d 串，三处都随点数线性长。一颗圆 marker 抽稀后
#: ≈ 11 点，500 颗 ≈ 5500 点、JSON +110KB，仍在 TOTAL_BUDGET 之内并给同图的
#: 曲线留了余量；再往上就是把 issue #181 的账（4 万次 plot 挂 20 万节点）
#: 换个形态搬回来。改这个数之前先看 `tests/test_manifest_geometry.py` 里钉它的
#: 那两条。
MAX_MARKERS = 500
#: 坐标保留位数（figure 分数）。5 位 ≈ 600px 图上 0.006px，远细于抽稀容差。
_ND = 5


def stabilize_captured_layouts(
    capture, savefig_calls, passthrough_figures=(), *, ordered_axes, defining_save=None
) -> None:
    """Solve supported layouts from their script inputs for suppressed saves.

    A first save can change tick density. Feeding its resulting subplot parameters
    into the next layout pass then changes margins, even with no edits. Manifest
    preparation, SVG output and later previews must not add those layout iterations.

    This is deliberately narrower than disk-artifact equivalence: only observed,
    suppressed saves, and Matplotlib's standard persistent tight engine or
    constrained engine with automatic colorbars. Several stems, passthrough saves,
    native sessions, custom layout engines and figures without an observed save
    retain their existing semantics.

    One stem saved several times (`.pdf` then `.png`) is supported for the tight
    engine. Each of the script's saves ran one more layout pass, so its n-th file is
    n passes from the seed. `defining_save(stem)` gives the zero-based index of the
    save which defines the figure (`figcapture.frame_call`), or None to opt out.
    PDF/PNG/SVG renderer metrics are not made identical by this policy.

    The session supplies the shared axes traversal authority. Keeping it injected
    preserves pathgeom's lower-layer boundary without duplicating that traversal.
    """
    by_figure = {}
    for stem, fig in capture.items():
        item = by_figure.setdefault(id(fig), (fig, []))
        item[1].append(stem)
    for fig, stems in by_figure.values():
        if id(fig) in passthrough_figures or len(stems) != 1:
            continue
        calls = savefig_calls.get(stems[0])
        if not calls:
            continue
        index = 0
        if len(calls) > 1:
            index = defining_save(stems[0]) if defining_save is not None else None
            if index is None:
                continue
        # A subclass may carry extra state or supply its own layout algorithm.
        engine = fig.get_layout_engine()
        if type(engine) is TightLayoutEngine:
            _stabilize_tight_layout(fig, engine, ordered_axes, passes=index + 1)
        elif type(engine) is ConstrainedLayoutEngine and len(calls) == 1:
            _stabilize_constrained_layout(fig, engine, ordered_axes)


@contextmanager
def keep_layout(fig, axes):
    """Undo what automatic layout moves inside the block: subplot parameters and the positions of `axes`.

    The caller passes every axes of the figure (`axestraversal.ordered_axes`), insets included."""
    pars = fig.subplotpars
    params = dict(vars(pars))
    positions = [
        (ax, ax._originalPosition.frozen(), ax._position.frozen())  # noqa: SLF001
        for ax in axes
    ]
    try:
        yield
    finally:
        vars(pars).update(params)
        for ax, original, active in positions:
            ax._originalPosition.set(original)  # noqa: SLF001
            ax._position.set(active)  # noqa: SLF001


@contextmanager
def _constrained_origin(ax, seed):
    """Give one native pass its input, rolling it back on refusal or failure."""
    original = ax.get_position(original=True)
    active = ax._position.frozen()  # noqa: SLF001
    native = ax._set_position  # noqa: SLF001
    applied = complete = False

    def positioned(pos, which="both"):
        nonlocal applied
        native(pos, which=which)
        if which != "active":
            applied = True

    try:
        ax._originalPosition.set(seed)  # noqa: SLF001
        with cbook._setattr_cm(ax, _set_position=positioned):
            yield
        complete = True
    finally:
        if not applied or not complete:
            ax._originalPosition.set(original)  # noqa: SLF001
            ax._position.set(active)  # noqa: SLF001


def _constrained_axes(fig, ordered_axes):
    """Ordinary subplots with automatically positioned colorbars only."""
    axes, children, parasites = ordered_axes(fig)
    if children or parasites or not axes or getattr(fig, "subfigs", ()):
        return ()
    if any(type(a) is not Axes or not a.get_in_layout() or a.get_figure() is not fig for a in axes):
        return ()
    # Matplotlib's own auto-reposition list, not ownership for selection or export.
    bars = {id(child) for a in axes for child in getattr(a, "_colorbars", ())}
    if not bars or not bars.issubset(map(id, axes)):
        return ()
    for a in axes:
        locator = a.get_axes_locator()
        if id(a) in bars:
            if (
                type(locator) is not getattr(colorbar, "_ColorbarAxesLocator", None)
                or getattr(locator, "_orig_locator", None) is not None
            ):
                return ()
        elif a.get_subplotspec() is None or locator is not None:
            return ()
        if getattr(a._set_position, "__func__", None) is not Axes._set_position:  # noqa: SLF001
            return ()
    return axes


def _stabilize_constrained_layout(fig, engine, ordered_axes) -> None:
    """Restart native margin solving from the script's original axes slots.

    The main axes and colorbars feed one another's margins. Reusing the result
    of a previous layout moves a subplot even on a pure colormap edit. Reset
    both inputs. Leave aspect, current labels, figure size and the active
    renderer to the real engine. User pins are still reapplied after it runs.
    """
    axes = _constrained_axes(fig, ordered_axes)
    if not axes:
        return
    try:
        hash(fig)
    except TypeError:
        return
    seeds = engine.__dict__.get("_tavotto_constrained_layout_seeds")
    if seeds is None:
        if getattr(engine.execute, "__func__", None) is not ConstrainedLayoutEngine.execute:
            return
        seeds = weakref.WeakKeyDictionary()
        engine._tavotto_constrained_layout_seeds = seeds  # noqa: SLF001
        native = engine.execute

        def execute(f):
            try:
                recipe = seeds.get(f)
            except TypeError:
                return native(f)
            if recipe is None:
                return native(f)
            current = _constrained_axes(f, ordered_axes)
            if len(current) != len(recipe) or any(
                a is not ref() for a, (ref, _) in zip(current, recipe)
            ):
                return native(f)
            with ExitStack() as originals:
                for a, (_, seed) in zip(current, recipe):
                    originals.enter_context(_constrained_origin(a, seed))
                return native(f)

        engine.execute = execute
    if fig not in seeds:
        # The engine can be shared. An Axes would keep the WeakKeyDictionary's
        # Figure alive through its parent, so store references and frozen boxes.
        seeds[fig] = [(weakref.ref(a), a.get_position(original=True)) for a in axes]


def _subplot_parameters(fig):
    return {
        name: getattr(fig.subplotpars, name)
        for name in ("left", "bottom", "right", "top", "wspace", "hspace")
    }


def _stabilize_tight_layout(fig, engine, ordered_axes, *, passes=1) -> None:
    axes, _, _ = ordered_axes(fig)
    for ax in axes:
        ss = getattr(ax, "get_subplotspec", lambda: None)()
        if ss is None or ax.get_figure() is not fig:
            return
        if not np.allclose(
            ax.get_position(original=True).bounds,
            ss.get_position(fig).bounds,
            rtol=0,
            atol=1e-10,
        ):
            return  # A manually placed source axis is not a subplot-parameter seed.
    try:
        hash(fig)
    except TypeError:  # A custom Figure can be unhashable; do not change its semantics.
        return
    seeds = engine.__dict__.get("_mm_tight_layout_seeds")
    if seeds is None:
        if getattr(engine.execute, "__func__", None) is not TightLayoutEngine.execute:
            return  # An instance-level custom execute is not the standard engine either.
        seeds = weakref.WeakKeyDictionary()
        engine._mm_tight_layout_seeds = seeds  # noqa: SLF001
        native_execute = engine.execute

        def execute(f):
            state = seeds.get(f)
            if state is None:
                return native_execute(f)
            current = _subplot_parameters(f)
            # A caller can deliberately change subplot parameters between renders.
            # Only our own last result is reset; an external change becomes the new
            # seed. Figure size, labels, fonts and locators are always read live by
            # the same original layout engine, so legitimate edits still reflow.
            previous = state[0] if state[1] is None else state[1]
            if current != previous:
                state[0] = current
            positions = [
                (ax, ax.get_position(original=True), ax._position.frozen())  # noqa: SLF001
                for ax in ordered_axes(f)[0]
            ]
            native_adjust = f.subplots_adjust
            applied = completed = False

            def adjusted(*args, **kwargs):
                nonlocal applied
                result = native_adjust(*args, **kwargs)
                applied = True
                return result

            try:
                native_adjust(**state[0])
                with cbook._setattr_cm(f, subplots_adjust=adjusted):
                    for _ in range(state[2]):
                        result = native_execute(f)
                completed = True
                return result
            finally:
                if not completed or not applied:
                    # Tight layout can legitimately decline an impossible layout.
                    # Our temporary seed must not replace the previous visible axes
                    # in that case; native execute would have left them untouched.
                    f.subplotpars.update(**current)
                    for ax, original, active in positions:
                        ax._set_position(original, which="original")  # noqa: SLF001
                        ax._set_position(active, which="active")  # noqa: SLF001
                state[1] = _subplot_parameters(f)

        engine.execute = execute
    if fig not in seeds:
        seeds[fig] = [_subplot_parameters(fig), None, passes]


class TraceSpacing:
    """一帧内普通折线的物理间距。只在渲染进程中短暂持有未抽稀的显示坐标。

    命中路径按像素抽稀，用它反推间距，单纯改图幅也会使曲线的峰数变化。
    这里复用同一次路径变换。独立预算用完后仍照常生成 geometry 和命中轮廓。
    宿主还要核对每一条线的身份、去重、可见性，以及是否有其他数据层。
    """

    def __init__(self):
        self.lines_left = 48
        self.points_left = 65536
        self.groups = {}
        self.expected = {}

    def count(self, line):
        # 复用清单的 artist 反查遍历。超出支持范围的整个轴不挤占其它轴的配额。
        if type(line) is Line2D and line.axes is not None:
            key = id(line.axes)
            self.expected[key] = self.expected.get(key, 0) + 1

    def wants(self, line):
        if not self.lines_left or not self.points_left or type(line) is not Line2D:
            return False
        return 1 <= self.expected.get(id(line.axes), 0) <= 8

    def collect(self, gid, artist, geom, points):
        self.lines_left -= 1
        if (
            not geom
            or geom.get("kind") != "polyline"
            or not geom.get("stroke")
            or not 2 <= len(points) <= min(16384, self.points_left)
        ):
            return
        # 记录本轮已经支出的代价。后续筛除自定义样式也不退回预算。
        self.points_left -= len(points)
        try:
            ax = artist.axes
            if (
                not ax.get_visible()
                or ax.name != "rectilinear"
                or artist.get_transform() is not ax.transData
                or artist.get_drawstyle() != "default"
                or artist.get_linestyle() != "-"
                or _draws_markers(artist)
                or artist.get_clip_path() is not None
                or not artist.get_visible()
                or artist.get_path_effects()
                or artist.get_sketch_params() is not None
                or to_rgba(artist.get_color(), artist.get_alpha())[3] == 0
                or not 0.1 <= artist.get_linewidth() <= 8
            ):
                return
            frame = ax.bbox
            clip = artist.get_clip_box() if artist.get_clip_on() else None
            if clip is not None and not (
                clip.x0 <= frame.x0 + 1e-6
                and clip.y0 <= frame.y0 + 1e-6
                and clip.x1 >= frame.x1 - 1e-6
                and clip.y1 >= frame.y1 - 1e-6
            ):
                return
            group = self.groups.setdefault(id(ax), [])
            group.append((gid, points, frame.bounds, float(artist.get_linewidth())))
        except Exception:
            # 自定义变换或 artist 取不到派生量时不影响原始轮廓。
            return

    @staticmethod
    def _band(distance):
        # 0 专指该方向无成对读数。其余为间距占可视范围的对数分档。
        return min(64, max(1, round(-8 * math.log2(max(1 / 256, distance)))))

    @staticmethod
    def _profile(values):
        """同一横向网格的多线形态。仅保存整体统计，不能从中读回各条曲线。"""
        low = values.min(axis=1, keepdims=True)
        amp = values.max(axis=1, keepdims=True) - low
        level = (values - low) / np.maximum(amp, 0.0001)
        center = level.mean(axis=1)
        slope = np.abs(np.diff(level, axis=1))
        tv = slope.sum(axis=1)
        rough = np.abs(np.diff(level, n=2, axis=1)).sum(axis=1)
        mid = slope.shape[1] // 2
        shape = (
            amp.ravel(),
            2 * np.abs(center - 0.5),
            2 * level.std(axis=1),
            np.abs(level[:, 0] - level[:, -1]),
            slope.mean(axis=1) / np.maximum(0.0001, np.sqrt((slope * slope).mean(axis=1))),
            np.abs(slope[:, :mid].sum(axis=1) - slope[:, mid:].sum(axis=1)) / np.maximum(tv, 0.01),
            rough / np.maximum(tv * 2, 0.01),
            np.minimum(1.0, np.log2(1 + tv) / 8),
        )
        return [round(32 * float(x.mean())) for x in shape]

    @staticmethod
    def _measure(group, profile=None):
        lines, turns, widths = [], [], []
        variation = 0.0
        for _, points, (left, bottom, width, height), stroke in group:
            if not width > 0 or not height > 0:
                return None
            # 只在显示变换之后归一化。反向轴、对数轴和改变 DPI 的结果均可比。
            local = np.round((points - (left, bottom)) / (width, height), 8)
            if not np.isfinite(local).all() or local.min() < 0 or local.max() > 1:
                return None
            xs, ys = local.T
            if xs[0] > xs[-1]:
                xs, ys = xs[::-1], ys[::-1]
            if np.any(xs[1:] <= xs[:-1]):
                return None
            lines.append((xs, ys))
            widths.append(stroke)
            slope = np.diff(ys)
            variation += float(np.abs(slope).sum())
            active = np.flatnonzero(slope)
            # 平顶只计一次，取转折平台的中点。相邻的上升段不构成峰。
            before, after = active[:-1], active[1:]
            changed = slope[before] * slope[after] < 0
            if np.count_nonzero(changed) >= 3:
                centers = (xs[before[changed] + 1] + xs[after[changed]]) / 2
                turns.append(np.diff(centers))

        along = between = 0
        if turns:
            along = TraceSpacing._band(float(np.quantile(np.concatenate(turns), 0.25)))
        if len(lines) > 1:
            # 只在共同可见的横坐标上比较相邻曲线，不能用线段外的端点值补齐。
            lo, hi = max(x[0] for x, _ in lines), min(x[-1] for x, _ in lines)
            if hi - lo < 0.5:
                return None
            cuts = np.linspace(lo, hi, 241)
            values = np.array([np.interp(cuts, x, y) for x, y in lines])
            if profile is not None:
                profile.extend(TraceSpacing._profile(np.round(values, 8)))
            values.sort(axis=0)
            gaps = np.diff(values, axis=0)
            between = TraceSpacing._band(float(np.quantile(gaps, 0.25)))
        if not (along or between):
            return None
        # 相同峰距的浅纹与深峰遮挡程度不同。每条曲线按图高归一化的
        # 纵向总变差只累计一次，重采样同一条直线不会改变这一项。
        travel = min(64, round(8 * math.log2(1 + variation / len(lines))))
        return [along, between, round(float(np.median(widths)) * 10), travel]

    def stamp(self, entries, by_id):
        # 预算可能在一张图的中间耗尽。缺一条也不能用剩余线条间距代表整张图。
        complete = {
            by_id[key]: group
            for key, group in self.groups.items()
            if key in by_id and len(group) == self.expected[key]
        }
        self.groups.clear()
        if not complete:
            return
        comparing = sum(len(g) > 1 for g in complete.values()) > 1
        for entry in entries:
            if entry["role"] != "axes" or not (group := complete.get(entry["gid"])):
                continue
            try:
                profile = [] if comparing else None
                spacing = self._measure(group, profile)
            except Exception:
                # 可选的排版依据不能阻断清单。
                continue
            if spacing:
                entry["layout_traces"] = {
                    "members": [item[0] for item in group],
                    "spacing": spacing,
                    **({"profile": profile} if profile else {}),
                }


class Budget:
    """一份 manifest 的 geometry 点数预算（build_manifest 每次新建一个）。

    用完之后的元素不再出 geometry，前端对它们退回 bbox。这是**有意的降级**，
    但降级必须说出来——静默降级的表现是「同一张图上有的曲线选得准、有的
    选不准」，而没人知道为什么。
    """

    def __init__(self, total: int = TOTAL_BUDGET):
        self.left = int(total)
        self.skipped = 0
        # 标记中心单独记账：它们只帮着点选，不该挤掉后面元素的轮廓
        self.markers_left = int(total)

    def take_markers(self, n: int) -> bool:
        if n > self.markers_left:
            return False
        self.markers_left -= n
        return True

    def take(self, n: int) -> bool:
        if n > self.left:
            self.skipped += 1
            return False
        self.left -= n
        return True


# ---------------------------------------------------------------------------
# display 空间的子路径
# ---------------------------------------------------------------------------
def _display_subpaths(path: Path, transform) -> list[tuple]:
    """`path` 经 `transform` 落到 display 像素后的子路径列表。

    返回 [(点数组 (N,2), 是否闭合)]，点是 display 像素（bottom-origin）。

    走 `Path.cleaned()` 一次拿到整段 **numpy 数组**，而不是 `iter_segments`
    逐段迭代：后者在两万点的谱线上要跑两万次 Python 循环，光这一步就比整次
    渲染还慢（实测 +550ms/次）。NaN 拆分、贝塞尔细分都在同一次 C 调用里完成。
    """
    if path is None or len(path.vertices) == 0:
        return []
    if not transform.is_affine:
        # 非仿射（对数 / symlog / logit 轴）：先把非仿射那一段作用在路径上，
        # 剩下的仿射矩阵才喂得进 cleaned（它只接受仿射变换）
        path = transform.transform_path_non_affine(path)
        transform = transform.get_affine()

    cleaned = path.cleaned(transform=transform, remove_nans=True, curves=False)
    verts = np.asarray(cleaned.vertices, dtype=float)
    codes = cleaned.codes
    if codes is None:
        return [(verts, False)] if len(verts) >= 2 else []

    codes = np.asarray(codes)
    starts = np.flatnonzero(codes == Path.MOVETO)
    out: list[tuple] = []
    for k, s in enumerate(starts):
        e = int(starts[k + 1]) if k + 1 < len(starts) else len(codes)
        seg = codes[s:e]
        # 子路径 = MOVETO + 一串 LINETO；CLOSEPOLY / STOP 的顶点是占位符
        # （实测是 (1,0) / (0,0)），必须掐掉，不然闭合三角会多出一个假顶点
        tail = np.flatnonzero(seg[1:] != Path.LINETO)
        end = s + (int(tail[0]) + 1 if len(tail) else len(seg))
        closed = bool(len(tail) and seg[int(tail[0]) + 1] == Path.CLOSEPOLY)
        pts = verts[s:end]
        if len(pts) >= 2:
            out.append((pts, closed))
    return out


# ---------------------------------------------------------------------------
# 抽稀
# ---------------------------------------------------------------------------
def _rdp(pts: np.ndarray, tol: float) -> np.ndarray:
    """Ramer–Douglas–Peucker，显式栈（不递归）+ numpy 算垂距。

    保留首尾与所有偏离超过 `tol` 的转折点——「形状关键点」正是它挑出来的
    那些，所以抽稀之后视觉上仍是同一条线。
    """
    n = len(pts)
    if n <= 2 or tol <= 0:
        return pts
    keep = np.zeros(n, dtype=bool)
    keep[0] = keep[-1] = True
    tol2 = tol * tol
    stack = [(0, n - 1)]
    while stack:
        i, j = stack.pop()
        if j <= i + 1:
            continue
        seg = pts[i + 1 : j]
        a = pts[i]
        b = pts[j]
        d = b - a
        den = float(d[0] * d[0] + d[1] * d[1])
        rel = seg - a
        if den == 0.0:
            d2 = rel[:, 0] ** 2 + rel[:, 1] ** 2
        else:
            t = np.clip((rel[:, 0] * d[0] + rel[:, 1] * d[1]) / den, 0.0, 1.0)
            e = rel - t[:, None] * d
            d2 = e[:, 0] ** 2 + e[:, 1] ** 2
        k = int(np.argmax(d2))
        if float(d2[k]) > tol2:
            k += i + 1
            keep[k] = True
            stack.append((i, k))
            stack.append((k, j))
    return pts[keep]


def _block_extremes(pts: np.ndarray, blocks: int) -> np.ndarray:
    """把点按**顺序**切成 `blocks` 段，每段留 x/y 各自的最小最大点（外加首尾）。

    为什么需要它：RDP 在「两万点的带噪谱线」上是这条链路唯一的性能悬崖——
    噪声让几乎每个点都成为转折点，栈递归退化成上万次 numpy 调用（实测一条
    26ms、八条 360ms，比整次渲染还慢）。先按段取极值把点压到千级，再交给
    RDP，形状信息一点没丢：用户看到的「墨迹带」正是每一小段的上下沿，而
    这里保的就是它。

    刻意**不**按 x 分桶而按顺序分段：按 x 分桶会把回头的路径（闭合多边形、
    fill_between 的上下两条边）搅成一团。顺序分段对任何路径都成立。
    确定性、可复现，与「随意抽点」无关。
    """
    n = len(pts)
    bid = np.minimum((np.arange(n) * blocks) // n, blocks - 1)
    picks = [np.array([0, n - 1])]
    for col in (0, 1):
        order = np.lexsort((pts[:, col], bid))
        sb = bid[order]
        lo = np.searchsorted(sb, np.arange(blocks), "left")
        hi = np.searchsorted(sb, np.arange(blocks), "right")
        ne = hi > lo
        picks.append(order[lo[ne]])
        picks.append(order[hi[ne] - 1])
    return pts[np.unique(np.concatenate(picks))]


def _thin(points: np.ndarray) -> np.ndarray:
    """抽稀到 `_MAX_POINTS` 以内。

    超长路径先按段取极值压到千级（`_block_extremes`），再做 RDP：容差逐档
    放大，而且**在上一轮的结果上继续抽**——RDP 的输出是输入的子集，对子集
    再抽一次与从头用更大容差抽的形状同一量级，却不必反复重头跑八遍。
    密集交错的峰谷和超长路径一样分段留极值，保留两端。全程确定性，不随机。
    """
    if len(points) <= 2:
        return points
    if len(points) > _DECIMATE_ABOVE:
        # 长路径按段取极值就够了：每段留 x/y 的上下沿，点数直接落到上限之内，
        # 而**每一个留下的点都是曲线上的真实点**，纵向包络逐段精确。这一档
        # 之后不再跑 RDP——在这个尺度上它只能再省一半点，却要多花五倍时间
        # （噪声让几乎每个点都是转折点，实测 1.8ms → 15ms）。
        points = _block_extremes(points, _MAX_POINTS // 4)
        if len(points) <= _MAX_POINTS:
            return points
    out = _rdp(points, _TOL_PX)
    # 几乎每一点都是拐点时，增大容差后通常仍需逐点分割。不要再跑八遍，
    # 也不要等距取点（恰好隔点取样会使峰谷交错的谱线变成直线）。
    # 每段至多四个极值，另给两端留位。结果只影响选中轮廓和排版测量。
    if len(out) > _MAX_POINTS and len(out) >= 0.9 * len(points):
        return _block_extremes(out, (_MAX_POINTS - 2) // 4)
    tol = _TOL_PX
    rounds = 0
    while len(out) > _MAX_POINTS and rounds < _TOL_ROUNDS:
        tol *= _TOL_GROWTH
        out = _rdp(out, tol)
        rounds += 1
    if len(out) > _MAX_POINTS:
        out = _block_extremes(out, (_MAX_POINTS - 2) // 4)
    return out


# ---------------------------------------------------------------------------
# 元素 → geometry
# ---------------------------------------------------------------------------
def _to_frac(points: np.ndarray, W: float, H: float) -> list:
    """display 像素（bottom-origin）→ figure 分数（top-origin），与 bbox 同源。"""
    a = np.empty_like(points)
    a[:, 0] = points[:, 0] / W
    a[:, 1] = 1.0 - points[:, 1] / H
    return np.round(a, _ND).tolist()


def collection_uses_offsets(coll) -> bool:
    """集合的落位是不是由 offsets 决定（散点：每个点一个 offset、路径是 marker 形状）。

    `LineCollection` / `PatchCollection` 不传 offsets 时 matplotlib 给一行 (0, 0) 占位，位置
    全在路径顶点里——与 manifest 的数据指纹同一条判据。"""
    offs = coll.get_offsets()
    if offs is None or not len(offs):
        return False
    return not (len(offs) == 1 and not np.any(np.asarray(offs, dtype=float)))


def layout_extent(artist):
    """按 transform 平移拖动的元素（集合、子图里的位图）此刻落在哪：display 像素的 Bbox，量不出 None。

    拖动的锚点（manifest）与平移量（`overrides._place_translated`）**同一把尺**，否则第一次拖动就
    跳一格。集合的 `get_window_extent()` 在 transform 不含 transData 时是 ±inf，不能用：offsets
    决定落位的量 offset 点，否则量路径顶点（贝塞尔控制点也算在内，略大于墨迹，两侧一致即可）。"""
    if isinstance(artist, Collection):
        try:
            if collection_uses_offsets(artist):
                pts = artist.get_offset_transform().transform(
                    np.asarray(artist.get_offsets(), dtype=float)
                )
            else:
                tr = artist.get_transform()
                parts = [tr.transform(p.vertices) for p in artist.get_paths() if len(p.vertices)]
                if not parts:
                    return None
                pts = np.concatenate(parts)
        except Exception:  # noqa: BLE001
            return None
        pts = pts[np.isfinite(pts).all(axis=1)]
        if not len(pts):
            return None
        lo, hi = pts.min(axis=0), pts.max(axis=0)
        return Bbox.from_extents(lo[0], lo[1], hi[0], hi[1])
    try:
        bb = artist.get_window_extent()
    except Exception:  # noqa: BLE001
        return None
    if not np.all(np.isfinite([bb.x0, bb.y0, bb.x1, bb.y1])):
        return None
    return bb


def layout_ink_extent(artist):
    """选中框用：`layout_extent` 再算上散点 marker 自己的大小（display 像素）。

    拖动的锚点仍是 `layout_extent`（offset 点，与 setter 同一把尺）；只有一个点的散点（手画图例点
    最常见的写法）offset 范围是零面积，单拿它当选中框会被当成「量不出」、退回整块子图。"""
    bb = layout_extent(artist)
    if bb is None or not isinstance(artist, Collection) or not collection_uses_offsets(artist):
        return bb
    # marker 的像素大小在逐点变换 `get_transforms()` 里（`set_sizes` 写的 √s·dpi/72 缩放矩阵），
    # 整体 transform 只是接在后面的仿射——与 `_marker_subpaths` 同一个渲染顺序
    try:
        master = artist.get_transform()
        if not master.is_affine:
            return bb
        m = np.asarray(master.get_matrix(), dtype=float)
        per = np.asarray(artist.get_transforms(), dtype=float).reshape(-1, 3, 3)
        if not len(per):
            per = np.eye(3)[None]
        verts = [np.asarray(p.vertices, dtype=float) for p in artist.get_paths() if len(p.vertices)]
    except Exception:  # noqa: BLE001
        return bb
    if not verts:
        return bb
    v = np.concatenate(verts)
    stamped = np.einsum("nij,kj->nki", per[:, :2, :2], v) + per[:, None, :2, 2]
    pts = stamped.reshape(-1, 2) @ m[:2, :2].T + m[:2, 2]
    pts = pts[np.isfinite(pts).all(axis=1)]
    if not len(pts):
        return bb
    lo, hi = pts.min(axis=0), pts.max(axis=0)
    return Bbox.from_extents(bb.x0 + lo[0], bb.y0 + lo[1], bb.x1 + hi[0], bb.y1 + hi[1])


def root_figure(fig):
    """`artist.get_figure()` 在 SubFigure 里的 axes 上回的是那个 **SubFigure**；而 manifest
    的 W / H、anchor、pos_frac 全按**根 Figure** 算。拿子图幅的 bbox 去换算 figure 分数，
    右半边 / 下半边子图幅里的文字、形状、箭头一拖就跳到别处（#472 评审实测：目标 0.845、
    落点 0.4225——正好是子图幅宽度那一半）。`SubFigure.figure` 指向根（3.8 是父级、父级
    再指根，循环同样收口），不依赖 3.10 才有的 `get_figure(root=True)`。"""
    while isinstance(fig, SubFigure):
        fig = fig.figure
    return fig


def frac_to_display(fig, fx: float, fy_top: float) -> tuple[float, float]:
    """figure 分数（top-origin）→ display 像素（bottom-origin）。`fig` 可以是 SubFigure，
    一律按根 Figure 的 bbox 换算（见 `root_figure`）。

    分数是**图幅（frame，ADR 0098）里的分数**：脚本按 `bbox_inches` 存盘的图，对外的
    「这张图」是 savefig 裁出来的那个框，不是 figsize。在 `in_frame()` 里（manifest 测量）
    显示坐标本来就以 frame 为原点；在外面（override 应用）按 frame 换算回 figsize 的显示坐标。
    """
    fig = root_figure(fig)
    frame = frame_bbox(fig)
    if frame is None or fig.__dict__.get(_IN_FRAME_ATTR):
        return fx * fig.bbox.width, (1.0 - fy_top) * fig.bbox.height
    dpi = float(fig.dpi)
    # savefig's adjust_bbox shifts the display origin without setting our in_frame
    # marker. The original G->display origin is retained by transFigure.
    origin = fig.transFigure.transform((0.0, 0.0))
    return (
        (frame.x0 + fx * frame.width) * dpi + float(origin[0]),
        (frame.y0 + (1.0 - fy_top) * frame.height) * dpi + float(origin[1]),
    )


# ---------------------------------------------------------------------------
# 图幅（frame，ADR 0098）：脚本 savefig 裁出来的那个框就是这张图
#
# matplotlib 的 Figure 仍是 figsize（G）；frame（F）以「相对 G 的四边外伸（英寸）」挂在
# 根 Figure 上：左、下是 F 左下角的坐标（可以为负），右、上是 F 右上角减去 G 的尺寸。
# 这样改图幅（`set_size_inches`）时 F 跟着 G 走、四边外伸不变。没有 frame 的图（绝大多数）
# 这一节的每个函数都回到原来那一行。
# ---------------------------------------------------------------------------
#: 根 Figure 上的外伸 `(left, bottom, right, top)`，英寸。与 `figcapture.FRAME_ATTR` 同一个字面量
#: （figcapture 纯标准库、不能 import 本模块；`test_savefig_frame.py` 钉住两边相等）。
FRAME_ATTR = "_mm_frame"
#: 此刻正在 `adjust_bbox(F)` 里（显示坐标以 F 为原点）：值是进来之前的 figsize（英寸）——
#: `adjust_bbox` 期间 `get_size_inches()` 回的是 F 的尺寸，换算要用的 G 只能在进来前记下
_IN_FRAME_ATTR = "_mm_in_frame"


def figsize_inches(fig) -> tuple[float, float]:
    """G（英寸）：in_frame / savefig 的暂时裁剪期间仍认原 figsize。"""
    saved = fig.__dict__.get(_IN_FRAME_ATTR)
    if saved:
        return saved
    if frame_outsets(fig) is not None:
        # savefig adjust_bbox changes fig.get_size_inches() to the cropped F.
        # transFigure keeps G's scale, so do not add frame outsets to F again.
        matrix = fig.transFigure.get_matrix()
        dpi = float(fig.dpi)
        return float(matrix[0, 0] / dpi), float(matrix[1, 1] / dpi)
    w, h = fig.get_size_inches()
    return float(w), float(h)


#: `figure.frame = "figsize"`：图幅按 figsize（升级前的版面，ADR 0098 §三）。外伸照旧挂着，
#: manifest 据它告诉前端「脚本存盘的图幅是什么」，只是不生效
_SUPPRESSED_ATTR = "_mm_frame_suppressed"
#: 脚本按 `bbox_inches` 存过盘、图幅却算不出来的原因（ADR 0098 §一第 4 条）。挂在 Figure 上而不是
#: 某个会话的表里：三条入口都经 `establish_frame`、manifest 都经 `manifest.build`，一处写一处读
_UNAVAILABLE_ATTR = "_mm_frame_unavailable"


def savefig_outsets(fig):
    """脚本 savefig 定下的四边外伸（不管生不生效）；没有回 None。"""
    return root_figure(fig).__dict__.get(FRAME_ATTR)


def frame_suppressed(fig) -> bool:
    return bool(root_figure(fig).__dict__.get(_SUPPRESSED_ATTR))


def suppress_frame(fig, off: bool) -> None:
    """`figure.frame` 的 setter：按 figsize（True）/ 按脚本存盘的图幅（False）。

    figsize 本身不动：切换改的只是「对外的那一页」是哪个框。带着 `size_mm` override 的图在
    切换那一轮会按新图幅重放那条 override（`overrides._FRAME_RELATIVE`），所以同一个数总是
    同一张页面尺寸。没有 frame 的图切了也什么都不变。
    """
    fig = root_figure(fig)
    if bool(fig.__dict__.get(_SUPPRESSED_ATTR)) == bool(off):
        return
    if off:
        fig.__dict__[_SUPPRESSED_ATTR] = True
    else:
        fig.__dict__.pop(_SUPPRESSED_ATTR, None)


def frame_outsets(fig):
    """生效中的四边外伸：没有 frame、或被 `figure.frame = "figsize"` 关掉时回 None。"""
    if frame_suppressed(fig):
        return None
    return savefig_outsets(fig)


def frame_unavailable(fig) -> str | None:
    """算不出图幅的原因（manifest 的 `frame_unavailable`）；算出来了或本来就没有图幅回 None。"""
    return root_figure(fig).__dict__.get(_UNAVAILABLE_ATTR)


@contextmanager
def measured_output_frame(fig, bbox):
    """Temporary computed output basis; never a recorded savefig provenance.

    Reuses the actual in_frame/adjust_bbox authority. The caller keeps the
    original final renderer; no draw or layout occurs in this context.
    """
    fig = root_figure(fig)
    keys = (FRAME_ATTR, _SUPPRESSED_ATTR, "_tavotto_computed_measurement")
    old = {key: fig.__dict__[key] for key in keys if key in fig.__dict__}
    try:
        set_frame(fig, bbox)
        fig.__dict__[_SUPPRESSED_ATTR] = False
        fig.__dict__["_tavotto_computed_measurement"] = True
        yield
    finally:
        for key in keys:
            fig.__dict__.pop(key, None)
        fig.__dict__.update(old)


def frame_report(fig) -> dict | None:
    """manifest 的 `frame` 字段（ADR 0098 §三）：这张图有脚本存盘的图幅时，告诉前端它在
    figsize 里的哪一块（mm，top-origin：`savefig_mm = [左, 上, 宽, 高]`，左 / 上相对 figsize
    左上角，可以为负）以及此刻生不生效。前端据此给升级前的面板提示并做「内容不动」的换算。
    没有 frame 的图回 None——字段整个不出现，manifest 与以前逐字节相同。"""
    if root_figure(fig).__dict__.get("_tavotto_computed_measurement"):
        return None
    out = savefig_outsets(fig)
    if out is None:
        return None
    w, h = figsize_inches(root_figure(fig))
    left, bottom, right, top = out
    return {
        "source": "savefig",
        "active": not frame_suppressed(fig),
        "figsize_mm": [round(w * 25.4, 2), round(h * 25.4, 2)],
        "savefig_mm": [
            round(left * 25.4, 2),
            round(-top * 25.4, 2),
            round((w + right - left) * 25.4, 2),
            round((h + top - bottom) * 25.4, 2),
        ],
        # 同一个框的英寸值（左下为原点，savefig 的 `bbox_inches` 口径）：修改后的 .py 把它写进脚本
        # （ADR 0171）。保留原生精度，哪怕只舍入到小数点后六位，也可能让按整数
        # 像素截断的预览少一列。上面的显示值仍保留到 0.01 mm。
        "savefig_in": [float(v) for v in (left, bottom, w + right, h + top)],
    }


def frame_bbox(fig):
    """F（英寸、G 左下为原点）；没有 frame 回 None。"""
    out = frame_outsets(fig)
    if out is None:
        return None
    w, h = figsize_inches(root_figure(fig))
    left, bottom, right, top = out
    return Bbox.from_extents(left, bottom, w + right, h + top)


def set_frame(fig, bbox) -> None:
    """按 F（英寸、G 左下为原点）挂上 frame；`bbox=None` 摘掉。"""
    fig = root_figure(fig)
    if bbox is None:
        fig.__dict__.pop(FRAME_ATTR, None)
        return
    w, h = (float(v) for v in fig.get_size_inches())
    fig.__dict__[FRAME_ATTR] = (
        float(bbox.x0),
        float(bbox.y0),
        float(bbox.x1) - w,
        float(bbox.y1) - h,
    )


def frame_size_inches(fig) -> tuple[float, float]:
    """这张图对外的尺寸（英寸）：有 frame 是 F 的尺寸，否则是 figsize。"""
    frame = frame_bbox(fig)
    if frame is None:
        return figsize_inches(root_figure(fig))
    return float(frame.width), float(frame.height)


def set_frame_size_inches(fig, w: float, h: float) -> None:
    """把这张图对外的尺寸改成 `w × h`：G 按同样的差值变，四边外伸不变（ADR 0098 §二）。
    没有 frame 时就是 `set_size_inches(w, h, forward=False)`，与以前逐位相同。"""
    fig = root_figure(fig)
    out = frame_outsets(fig)
    left, bottom, right, top = out if out is not None else (0.0, 0.0, 0.0, 0.0)
    fig.set_size_inches(w - (right - left), h - (top - bottom), forward=False)


def output_kwargs(fig) -> dict:
    """引擎自己出图（预览 / 探针 / 导出）时给 `savefig` 的额外参数：有 frame 就按它裁，
    与脚本自己的 savefig 走同一条 `print_figure` 路径。"""
    frame = frame_bbox(fig)
    return {} if frame is None else {"bbox_inches": frame}


def _subfigure_rect(fig, rect, *, to_root: bool) -> list:
    """SubFigure 里子图的 `get_position()` 是**子图幅**的分数（`transSubfigure`），manifest 的
    `axes.position` 与别的元素一样按**根图幅**算（ADR 0100 修订 2026-11-13）。两边都换到
    显示坐标再换回来：嵌套的 SubFigure、显示原点的平移（`in_frame` / savefig 的 adjust_bbox）
    在这一来一回里都抵消。`fig` 不是 SubFigure 时原样返回。"""
    vals = [float(v) for v in rect]
    if not isinstance(fig, SubFigure):
        return vals
    root = root_figure(fig)
    src, dst = (fig.transSubfigure, root.transFigure)
    if not to_root:
        src, dst = dst, src
    x, y, rw, rh = vals
    (x0, y0), (x1, y1) = dst.inverted().transform(src.transform([(x, y), (x + rw, y + rh)]))
    return [float(x0), float(y0), float(x1 - x0), float(y1 - y0)]


def axes_rect_to_figsize(fig, rect) -> list:
    """`axes.position` 的值（根图幅 F 里的分数，bottom-origin 的 `[x, y, w, h]`）→
    `ax.set_position` 收的那个分数：根 figsize 的分数，SubFigure 里则是它自己子图幅的分数。"""
    frame = frame_bbox(fig)
    if frame is None:
        return _subfigure_rect(fig, rect, to_root=False)
    w, h = figsize_inches(root_figure(fig))
    x, y, rw, rh = (float(v) for v in rect)
    return _subfigure_rect(
        fig,
        [
            (frame.x0 + x * frame.width) / w,
            (frame.y0 + y * frame.height) / h,
            rw * frame.width / w,
            rh * frame.height / h,
        ],
        to_root=False,
    )


def axes_rect_to_frame(fig, rect) -> list:
    """`ax.get_position().bounds`（SubFigure 里是子图幅的分数）→ 根图幅 F 里的分数。
    `axes_rect_to_figsize` 的逆。"""
    x, y, rw, rh = _subfigure_rect(fig, rect, to_root=True)
    frame = frame_bbox(fig)
    if frame is None:
        return [x, y, rw, rh]
    w, h = figsize_inches(root_figure(fig))
    return [
        (x * w - frame.x0) / frame.width,
        (y * h - frame.y0) / frame.height,
        rw * w / frame.width,
        rh * h / frame.height,
    ]


def _adjust_bbox(fig, bbox, renderer):
    """`matplotlib._tight_bbox.adjust_bbox`，兼容 3.8（没有 renderer 参数）与 3.10+ 的签名。"""
    import inspect

    from matplotlib import _tight_bbox

    if "renderer" in inspect.signature(_tight_bbox.adjust_bbox).parameters:
        return _tight_bbox.adjust_bbox(fig, bbox, renderer)
    return _tight_bbox.adjust_bbox(fig, bbox)


class in_frame:
    """在 F 里测量：与 `print_figure` 出图时同一个 `adjust_bbox`——`fig.bbox` 与显示坐标原点
    就是 F、子图落位冻结（布局在进来之前那次 draw 里已经跑过）。没有 frame 时什么都不做。"""

    def __init__(self, fig, renderer=None):
        self.fig = root_figure(fig)
        self.renderer = renderer
        self._restore = None

    @property
    def active(self) -> bool:
        """这一层真的进了 `adjust_bbox`（有 frame、且不是嵌套进来的）。"""
        return self._restore is not None

    def __enter__(self):
        frame = frame_bbox(self.fig)
        if frame is not None and not self.fig.__dict__.get(_IN_FRAME_ATTR):
            size = figsize_inches(self.fig)
            self._restore = _adjust_bbox(self.fig, frame, self.renderer)
            self.fig.__dict__[_IN_FRAME_ATTR] = size
        return self

    def __exit__(self, *exc):
        if self._restore is not None:
            self.fig.__dict__.pop(_IN_FRAME_ATTR, None)
            self._restore()
        return False


def establish_frame(fig, call, extra_artists, real_savefig) -> str | None:
    """给一张刚跑完脚本的图挂上图幅——三条入口（safe worker / native bridge / 浏览器）的
    同一段逻辑。挂不上时回原因；挂上了或本来就没有 frame 回 None。

    `call` 是定义图幅的那次调用（调用方按 `figcapture.frame_call` 挑），`extra_artists` 是
    同一次调用的 `bbox_extra_artists` 对象（`figcapture.frame_extra_artists`）。同一张图
    认领了两个 stem 时第一次定下的为准。没有调用 / `bbox_inches` 为 None → 不挂（与以前
    逐字节相同）。
    """
    if savefig_outsets(fig) is not None or call is None or call.get("bbox_inches") is None:
        return None
    root = root_figure(fig)
    try:
        bbox = savefig_frame(fig, call, extra_artists, real_savefig)
    except Exception as exc:  # noqa: BLE001 - 用户的图、用户的 artist：什么都可能抛
        # 如实挂在图上：manifest 据它报 `frame_unavailable`，调用方不必各自转达（浏览器入口
        # 以前把返回值丢了，图按 figsize 出、响应里一个字都没有）
        root.__dict__[_UNAVAILABLE_ATTR] = reason = f"{type(exc).__name__}: {exc}"
        return reason
    root.__dict__.pop(_UNAVAILABLE_ATTR, None)
    if bbox is None or not (bbox.width > 0 and bbox.height > 0):
        return None
    set_frame(fig, bbox)
    return None


def savefig_frame(fig, call: dict, extra_artists, real_savefig):
    """定义这张图的那次 savefig 会把图裁成什么框（英寸，G 左下为原点）；不裁回 None。

    **不复刻 tight 的算法**（ADR 0098 §一）：`bbox_inches` 是显式框就用它；是 `"tight"` 就用
    记下的参数真跑一遍 matplotlib 的 savefig 写进内存，读它交给 `adjust_bbox` 的那个框
    （已加过 pad；`pad_inches="layout"`、`bbox_extra_artists`、布局引擎都按这一版 matplotlib
    自己的规则，用的是那个格式自己的 renderer）。`real_savefig` 是没被拦截的那个
    `Figure.savefig`。观察不到就抛 `RuntimeError`，由调用方如实报告，不猜。
    """
    import io

    from matplotlib import _tight_bbox

    bbox = call.get("bbox_inches")
    if bbox is None:
        return None
    if isinstance(bbox, (list, tuple)) and len(bbox) == 4:
        return Bbox.from_extents(*(float(v) for v in bbox))
    if bbox != "tight":
        raise RuntimeError(f"认不出的 bbox_inches: {bbox!r}")
    kwargs = {"bbox_inches": "tight", "format": call.get("format") or "png"}
    for key in ("pad_inches", "dpi"):
        if call.get(key) is not None:
            kwargs[key] = call[key]
    if extra_artists is not None:
        kwargs["bbox_extra_artists"] = extra_artists
    seen = []
    native = _tight_bbox.adjust_bbox

    def _observe(f, bbox_inches, *a, **k):
        if f is fig and not seen:
            seen.append(bbox_inches.frozen())
        return native(f, bbox_inches, *a, **k)

    _tight_bbox.adjust_bbox = _observe
    try:
        real_savefig(fig, io.BytesIO(), **kwargs)
    finally:
        _tight_bbox.adjust_bbox = native
    if not seen:
        raise RuntimeError("savefig 没有经过 adjust_bbox（这一版 matplotlib 的内部路径变了）")
    return seen[0]


def _clip_rect(artist, W: float, H: float):
    """元素的裁剪框（figure 分数、top-origin）；不是矩形裁剪就不给。

    子图里的曲线与填充都被裁在 axes 框内，轮廓画到框外就是画了一段图上
    根本没有的墨迹。裁剪路径是任意形状时（`set_clip_path`）这里表达不了，
    宁可不给——前端只会少裁一点，不会画出错的形状。
    """
    if not artist.get_clip_on():
        return None
    if artist.get_clip_path() is not None:
        return None
    bb = artist.get_clip_box()
    if bb is None or bb.width <= 0 or bb.height <= 0:
        return None
    return [
        round(bb.x0 / W, _ND),
        round(1.0 - bb.y1 / H, _ND),
        round(bb.width / W, _ND),
        round(bb.height / H, _ND),
    ]


#: 「这组色带拼成一个矩形」的面积容差（相对）：浮点拼缝远小于它。
_TILE_AREA_RTOL = 1e-3
#: 裁剪多边形顶点落在填充里的判定容差（display 像素）：峰形多边形的顶 / 底顶点
#: 正好压在色带边上，严格的「点在多边形内」在边上两可。
_COVER_TOL_PX = 0.5
#: `_tiled_rect` 接受的最多瓦片数（两两重叠检查 O(N²)）。
_TILE_MAX = 4096


def _tiled_rect(subs) -> tuple[float, float, float, float] | None:
    """子路径全是轴对齐矩形、且无缝拼成它们的外包矩形时回那个矩形（display 像素），否则 None。

    渐变色带（`PolyCollection` 里几百条横条 / 竖条）就是这个形状：并集是矩形，于是
    「色带 ∩ 裁剪路径」=「裁剪路径 ∩ 这个矩形」，矩形交给 geometry 的 `clip` 表达，
    不必对凹多边形做布尔运算。
    """
    if not subs:
        return None
    if len(subs) > _TILE_MAX:
        return None  # 两两重叠检查是 O(N²)：真实色带 256 条，超过上限就当表达不了
    total = 0.0
    boxes = []
    for pts, _closed in subs:
        ring = np.unique(np.round(np.asarray(pts, dtype=float), 6), axis=0)
        if len(ring) != 4:
            return None
        lo, hi = ring.min(axis=0), ring.max(axis=0)
        # 四个点都是外包盒的角 = 轴对齐矩形
        on_x = (ring[:, 0] == lo[0]) | (ring[:, 0] == hi[0])
        on_y = (ring[:, 1] == lo[1]) | (ring[:, 1] == hi[1])
        if not bool(np.all(on_x & on_y)):
            return None
        total += float((hi - lo).prod())
        boxes.append((lo[0], lo[1], hi[0], hi[1]))
    allpts = np.vstack([np.asarray(p, dtype=float) for p, _ in subs])
    x0, y0 = allpts.min(axis=0)
    x1, y1 = allpts.max(axis=0)
    area = float((x1 - x0) * (y1 - y0))
    if area <= 0 or abs(total - area) > _TILE_AREA_RTOL * area:
        return None
    # 面积和 = 外包盒面积还不够：互相重叠的瓦片会留下空洞。再要求两两互不重叠，
    # 「不重叠 + 面积和相等」才推出并集恰是外包盒。
    b = np.asarray(boxes, dtype=float)
    w = np.minimum(b[:, None, 2], b[None, :, 2]) - np.maximum(b[:, None, 0], b[None, :, 0])
    h = np.minimum(b[:, None, 3], b[None, :, 3]) - np.maximum(b[:, None, 1], b[None, :, 1])
    ov = np.clip(w, 0.0, None) * np.clip(h, 0.0, None)
    np.fill_diagonal(ov, 0.0)
    if float(ov.sum()) / 2.0 > _TILE_AREA_RTOL * area:
        return None
    return float(x0), float(y0), float(x1), float(y1)


def _covers(subs, probe: np.ndarray) -> bool:
    """`probe` 的每个点都落在**凸的**单条填充里（边上 `_COVER_TOL_PX` 以内也算）。

    只认「填充是单条闭合的凸多边形」：凸区域里所有顶点都在 ⇒ 整个裁剪多边形都在。
    凹 / 多块的填充（U 形的凹口里顶点在、中间不在）无法这样推断，一律 False。
    """
    if len(subs) != 1 or not subs[0][1] or not _is_convex_ring(np.asarray(subs[0][0], dtype=float)):
        return False
    covered = np.zeros(len(probe), dtype=bool)
    for pts, _closed in subs:
        if len(pts) < 3:
            continue
        p = Path(np.asarray(pts, dtype=float))
        # radius 的符号随环绕方向而定（matplotlib 的已知行为）：两个方向各判一次
        covered |= p.contains_points(probe, radius=_COVER_TOL_PX)
        covered |= p.contains_points(probe, radius=-_COVER_TOL_PX)
        if covered.all():
            return True
    return bool(covered.all())


def _custom_clip_ink(artist, W: float, H: float, budget) -> dict | None:
    """填充集合被 `set_clip_path` 裁成任意形状时，**画出来的那块**的几何；表达不了回 None。

    墨迹 = 填充 ∩ 裁剪路径 ∩ 裁剪框。两种情形表达得出：

    * 填充无缝拼成一个矩形 R（渐变色带）：几何 = 裁剪路径，`clip` = R ∩ 裁剪框；
    * 裁剪路径整个落在填充里：几何 = 裁剪路径，`clip` = 裁剪框。

    其余（填充只盖住裁剪路径的一部分、又不是矩形）要做多边形布尔运算，回 None——
    调用方照旧按填充本身出几何，与从前一致。`set_clip_path(Rectangle)` 被 matplotlib
    折成 clip box（`get_clip_path()` 是 None），不走这里。
    """
    if not artist.get_clip_on():
        return None
    tp = artist.get_clip_path()
    if tp is None or not _has_paint(artist.get_facecolor()):
        return None
    rings = [
        (pts, True)
        for pts, _closed in _display_subpaths(tp.get_fully_transformed_path(), Affine2D())
        if len(pts) >= 3
    ]
    subs = _collection_subpaths(artist)
    if not rings or not subs:
        return None
    rect = _tiled_rect(subs)
    if rect is None and not _covers(subs, np.vstack([p for p, _ in rings])):
        return None
    box = artist.get_clip_box()
    if box is not None:
        bx = (float(box.x0), float(box.y0), float(box.x1), float(box.y1))
        if rect is None:
            rect = bx
        else:
            rect = (
                max(rect[0], bx[0]),
                max(rect[1], bx[1]),
                min(rect[2], bx[2]),
                min(rect[3], bx[3]),
            )
    if rect is not None and (rect[2] <= rect[0] or rect[3] <= rect[1]):
        return None  # 与裁剪框不相交：图上没有它的墨迹，交给调用方照旧处理
    clip = None
    if rect is not None:
        x0, y0, x1, y1 = rect
        clip = [
            round(x0 / W, _ND),
            round(1.0 - y1 / H, _ND),
            round((x1 - x0) / W, _ND),
            round((y1 - y0) / H, _ND),
        ]
    return _pack(
        rings,
        W,
        H,
        fill=True,
        # 描边同样被这条路径裁掉，色带之间的拼缝不是轮廓——只按填充命中
        stroke=False,
        clip=clip,
        budget=budget,
    )


def _pack(
    subpaths,
    W,
    H,
    *,
    fill: bool,
    stroke: bool,
    clip,
    budget,
    stroke_pt: float = 0.0,
    thinned: bool = False,
) -> dict | None:
    """子路径 → geometry 字典。`thinned=True` 表示调用方已经抽过稀（散点的几百个
    副本共用一个抽稀过的形状，再逐个跑一遍 RDP 只是白白多几十毫秒）。"""
    paths = []
    total = 0
    for pts, closed in subpaths:
        thin = pts if thinned else _thin(pts)
        if len(thin) < 2:
            continue
        total += len(thin)
        paths.append({"points": _to_frac(thin, W, H), "closed": bool(closed)})
    if not paths:
        return None
    if not budget.take(total):
        return None
    kind = "multi_path" if len(paths) > 1 else ("path" if paths[0]["closed"] else "polyline")
    geom = {"kind": kind, "paths": paths, "fill": bool(fill), "stroke": bool(stroke)}
    # 描边宽度（pt）。前端的命中容差是**中心线**容差，一条 12pt 的粗线有
    # 半宽 ≈2.1mm 落在 1.5mm 容差之外——点在明明画出来的像素上却选不中它，
    # 而改成按路径命中之前的 bbox 判据是能选中的。宽度只有引擎知道，
    # 让它随几何一起下来，前端不推算。
    if stroke and stroke_pt > 0:
        geom["stroke_pt"] = round(float(stroke_pt), 3)
    if clip is not None:
        geom["clip"] = clip
    return geom


def _has_paint(color) -> bool:
    """颜色有没有真的画出来（RGBA 的 alpha > 0，且不是 'none'）。"""
    try:
        arr = np.atleast_2d(np.asarray(color, dtype=float))
    except (TypeError, ValueError):
        return bool(color) and str(color) != "none"
    if arr.size == 0:
        return False
    if arr.shape[1] >= 4:
        return bool(np.any(arr[:, 3] > 0))
    return True


def _collection_subpaths(
    coll, budget: "Budget | None" = None, *, thin: bool = False
) -> list[tuple[list, bool]]:
    """Collection 的全部路径（含 offsets 平移），与 `_iter_collection` 同一口径。

    `thin=True`：每条子路径**先抽稀再记账**。等值线（`contour`）一条 level 的
    原始顶点动辄上千（`axes_0.collections_0` 实测 8 条 level 共 14 391 点、抽稀
    后 527 点），按原始点数对预算的话整组在这里就被判超预算、退回 bbox——而
    bbox 正是它整块盖住宿主子图、把底下热力图的点击偷走的原因（2026-09-11，
    用户的地形图 / 热力图拖不动、等值线选不准）。填充多边形那一族仍按原始点数
    早退：hexbin 那种一条基路径配上万个 offset 的集合，逐个抽稀只是白白空转。
    """
    trans = coll.get_transform()
    paths = coll.get_paths()
    if not paths:
        return []
    try:
        offs = np.asarray(coll.get_offsets(), dtype=float)
        toffs = coll.get_offset_transform().transform(offs)
    except Exception:  # noqa: BLE001 — 取不到偏移就按无偏移处理
        toffs = np.zeros((1, 2))
    if len(toffs) == 0:
        toffs = np.zeros((1, 2))
    # **按渲染器的循环走**：offsets 比 paths 多时 matplotlib 会循环使用路径、
    # 每个 offset 画一份（`Collection.draw` 里就是 `zip(cycle(paths), offsets)`
    # 那套语义）。只枚举 `len(paths)` 的话后面那些副本一条都不出——而元素一旦
    # 有了 geometry，前端就不再退回整体 bbox，于是那些**明明画出来的**多边形
    # 变得既点不中也框不到。
    #
    # 这里**不管 `get_transforms()`**：PolyCollection 的逐点变换表是空的
    # （fill_between / stackplot 的多边形本身就在数据空间里）。带逐点缩放的
    # 是散点那一族，走 `_marker_subpaths`——它有尺寸矩阵要乘，两条路别合并。
    count = len(paths) if len(toffs) <= 1 else max(len(paths), len(toffs))
    out: list[tuple] = []
    total = 0
    for i in range(count):
        dx, dy = toffs[i % len(toffs)]
        for pts, closed in _display_subpaths(paths[i % len(paths)], trans):
            if dx or dy:
                pts = pts + np.asarray([float(dx), float(dy)])
            if thin:
                pts = _thin(pts)
                if len(pts) < 2:
                    continue
            out.append((pts, closed))
            total += len(pts)
        # 超预算就**当场收手**。`_pack` 最后也会用 `budget.take()` 拒掉整份，
        # 但那是在把几千个副本都算完之后——hexbin 那种一条基路径配上万个
        # offset 的集合会在这里空转半天，而结果注定是要丢的。
        if budget is not None and total > budget.left:
            budget.skipped += 1  # 收手也是一次退回 bbox：记账，manifest 才会说出来
            return []
    return out


def _is_convex_ring(pts: np.ndarray) -> bool:
    """闭合多边形是不是凸的：相邻两边叉积的符号处处一致（共线的零不算）。"""
    ring = np.asarray(pts, dtype=float)
    if len(ring) < 3:
        return False
    edges = np.roll(ring, -1, axis=0) - ring
    cross = (
        edges[:, 0] * np.roll(edges, -1, axis=0)[:, 1]
        - edges[:, 1] * np.roll(edges, -1, axis=0)[:, 0]
    )
    signs = np.sign(cross[np.abs(cross) > 1e-9])
    return len(signs) == 0 or bool(np.all(signs == signs[0]))


def _clip_ring_to_rect(pts: np.ndarray, x0: float, y0: float, x1: float, y1: float) -> np.ndarray:
    """**凸**多边形（display 像素）与一个轴对齐矩形的交（Sutherland–Hodgman）。

    矩形是凸的，四条边各切一刀就是精确的交多边形——**前提是被切的多边形也是凸的**：
    凹多边形（U 形的翘曲网格）与矩形的交可能是几块不相连的区域，S–H 会用沿着裁剪边
    的「桥」把它们连成一环，前端会把桥描出来、框选也会把桥当墨迹（#473 评审第三轮）。
    调用方只在 `_is_convex_ring` 成立时才裁；凹的原样发、留给前端按 clip 裁。切空了回空数组。
    """
    ring = np.asarray(pts, dtype=float)
    for axis, bound, keep_ge in ((0, x0, True), (0, x1, False), (1, y0, True), (1, y1, False)):
        if len(ring) == 0:
            break
        inside = ring[:, axis] >= bound if keep_ge else ring[:, axis] <= bound
        out: list = []
        for i in range(len(ring)):
            cur, prev = ring[i], ring[i - 1]
            cur_in, prev_in = inside[i], inside[i - 1]
            if cur_in != prev_in:
                # 与这条裁剪边的交点（沿 prev→cur 线性插值）
                t = (bound - prev[axis]) / (cur[axis] - prev[axis])
                out.append(prev + t * (cur - prev))
            if cur_in:
                out.append(cur)
        ring = np.asarray(out, dtype=float).reshape(-1, 2)
    return ring


def _quadmesh_outline_subpaths(mesh) -> list[tuple]:
    """彩色网格的**外轮廓**（display 像素）：沿坐标网格的四条边绕一圈。

    `get_coordinates()` 是 (M+1, N+1, 2) 的顶点网格（gouraud 是 (M, N, 2)，
    同样是一张网）。直角网格绕出来是一个矩形，RDP 抽稀后就是 4 个点；
    曲线网格（极坐标、`pcolormesh(X, Y, C)` 的翘曲网格）绕出来的是真实边界。
    坐标先过 artist 的 transform（非仿射的对数轴由 `_display_subpaths` 处理），
    与 `QuadMesh.draw` 同一条路。掩码 / NaN 的顶点由 `remove_nans` 拆段。
    """
    coords = np.asarray(mesh.get_coordinates(), dtype=float)
    if coords.ndim != 3 or coords.shape[0] < 2 or coords.shape[1] < 2:
        return []
    ring = np.concatenate(
        [
            coords[0, :],  # 底边（或第一行）从左到右
            coords[1:, -1],  # 右边从下到上
            coords[-1, -2::-1],  # 顶边从右到左
            coords[-2:0:-1, 0],  # 左边从上到下（回到起点前一格）
        ]
    )
    codes = np.full(len(ring) + 1, Path.LINETO, dtype=np.uint8)
    codes[0] = Path.MOVETO
    codes[-1] = Path.CLOSEPOLY
    path = Path(np.vstack([ring, ring[:1]]), codes)
    subs = _display_subpaths(path, mesh.get_transform())
    # offsets：渲染器按 `offset_transform` 变换后**逐 cell 循环**加到坐标上
    # （`RendererBase._iter_collection` 的口径）。默认是一条 (0, 0) 经 Identity，
    # 什么都不加；脚本传了 `offsets=` 时整块网格是平移过的，轮廓要跟着走。
    # 多条**不同**的偏移意味着 cell 各奔东西、不再是一整块——那时外轮廓无从谈起，
    # 退回 bbox（bbox 同样不认 offsets，这是既有的边界，两处一起错总比轮廓单独
    # 错更容易被看出来）。
    try:
        offs = np.asarray(mesh.get_offsets(), dtype=float).reshape(-1, 2)
        toffs = np.asarray(mesh.get_offset_transform().transform(offs), dtype=float)
    except Exception:  # noqa: BLE001 — 取不到偏移就按无偏移处理
        toffs = np.zeros((1, 2))
    if len(toffs) == 0:
        return subs
    if not np.allclose(toffs, toffs[0]):
        return []
    dx, dy = float(toffs[0][0]), float(toffs[0][1])
    if dx or dy:
        subs = [(pts + np.asarray([dx, dy]), closed) for pts, closed in subs]
    return subs


def _drawn_offsets(coll) -> np.ndarray:
    """集合**此刻画出来的**那一份偏移 (N,2)。

    `Path3DCollection.do_3d_projection` 把逐点的大小 / 线宽重排成深度序、`draw` 里临时换上同序的
    `_offset_zordered`，画完再换回未排序的 `_offsets`——下一次读 `get_offsets()` 拿到的偏移与
    `get_transforms()`（来自最后一次 draw 的深度序大小）对不上号，逐点大小不同的 3D 散点会把
    轮廓摆到别人的位置上。有 `_offset_zordered` 时用它；被遮罩的点（`axlim_clip`）填 NaN，
    `_stamp_markers` 本来就把非有限的偏移丢掉（ADR 0135）。"""
    zo = getattr(coll, "_offset_zordered", None)
    if zo is not None:
        return np.ma.filled(np.ma.asarray(zo, dtype=float), np.nan).reshape(-1, 2)
    return np.asarray(coll.get_offsets(), dtype=float).reshape(-1, 2)


def _marker_subpaths(coll, budget: Budget) -> list[tuple] | None:
    """PathCollection（散点）每一颗 marker 的 display 空间轮廓。

    返回 [(点数组 (K,2)，是否闭合)]，点是 display 像素、**已经抽稀**；标记数
    超过 `MAX_MARKERS` 返回 None（调用方退回 bbox）；一颗都画不出来
    返回 []。

    渲染语义跟 Agg 的 `draw_path_collection` 走：第 i 颗用 `paths[i % Np]`、
    逐点变换 `get_transforms()[i % Nt]`（散点的尺寸就在这里——`set_sizes`
    把 √s·dpi/72 写成一个缩放矩阵）、偏移 `offsets[i % No]`，总数
    `max(Np, No)`。整体变换的非仿射段先作用到路径上，仿射段接在逐点变换之后
    ——与 `Collection._prepare_points` / `_iter_collection_raw_paths` 同一个顺序。

    **形状只拍平一次。** 逐颗调 `Path.cleaned()` 一颗要 1.8ms（500 颗就是
    0.9 秒，比整次渲染慢一个量级），而每颗 marker 的贝塞尔都是同一条单位路径
    经不同的仿射变换——仿射映射把曲线映到曲线、把弦映到弦，所以拿**最大**的
    那颗拍平抽稀之后，其余各颗的顶点 = 同一组顶点经 `A_i ∘ A_max⁻¹`，逐位落在
    各自的真实曲线上，弦误差只会更小。剩下的就是一次批量矩阵乘加偏移。
    """
    paths = list(coll.get_paths())
    if not paths:
        return []
    master = coll.get_transform()
    if not master.is_affine:
        paths = [master.transform_path_non_affine(p) for p in paths]
        master = master.get_affine()
    per = np.asarray(coll.get_transforms(), dtype=float).reshape(-1, 3, 3)
    try:
        offs = _drawn_offsets(coll)
        toffs = coll.get_offset_transform().transform(offs) if len(offs) else offs
    except Exception:  # noqa: BLE001 — 取不到偏移就按无偏移处理
        toffs = np.zeros((0, 2))
    return _stamp_markers(paths, np.asarray(master.get_matrix(), dtype=float), per, toffs, budget)


def _line_marker_style(line: Line2D) -> MarkerStyle:
    return getattr(line, "_marker", None) or MarkerStyle(line.get_marker(), line.get_fillstyle())


def _draws_markers(line: Line2D) -> bool:
    """这条 Line2D 画不画 marker——与 `Line2D.draw` 的 `if self._marker and
    self._markersize > 0` 同一个判据：marker 是 none，或 `markersize` ≤ 0
    （`errorbar(..., ms=0)`、茎叶的 markerline 设 `ms=0`）都一颗也不画。
    `_line_marker_subpaths` 与 `_member_draws` 共用这一份，别各写一份。"""
    return bool(_line_marker_style(line)) and line.get_markersize() > 0


def _markers_only(line: Line2D) -> bool:
    if str(line.get_linestyle()).lower() in ("none", "", " "):
        return True
    if not _draws_markers(line):
        return False
    # lw=0 或透明连线也常用于画点图。这种画法照样要应用 markevery，
    # 不能给实际不存在的连线描边。虚线的空段可能另有颜色。
    if line.get_linewidth() <= 0:
        return True
    if line.is_dashed() and line.get_gapcolor() is not None:
        return False
    return to_rgba(line.get_color(), line.get_alpha())[3] == 0


def _line_marker_points(line: Line2D) -> np.ndarray:
    """matplotlib 实际画出标记的那些中心（display 像素）：`get_xydata()` 经 `get_transform()`
    （非仿射段照旧先作用在路径上），按 `markevery` 挑过，去掉画不出来的 NaN 点。"""
    xy = np.asarray(line.get_xydata(), dtype=float).reshape(-1, 2)
    if len(xy) == 0:
        return xy
    trans = line.get_transform()
    tpath = Path(xy)
    if not trans.is_affine:
        # Matplotlib draws markers from transformed observations. The path
        # transform may insert vertices for the connecting stroke.
        tpath = Path(trans.transform_non_affine(xy))
        trans = trans.get_affine()
    markevery = line.get_markevery()
    if markevery is not None:
        tpath = _mark_every_path(markevery, tpath, trans, line.axes)
    pts = trans.transform(np.asarray(tpath.vertices, dtype=float).reshape(-1, 2))
    return pts[np.all(np.isfinite(pts), axis=1)]


def _with_markers(
    geom: dict | None, line: Line2D, W: float, H: float, budget: Budget
) -> dict | None:
    """带上画出来的标记：`marker_xy`（各颗中心）与 `marker_pt`（直径，含画出来的描边）。
    前端据此让点在标记上也算点中这条曲线。两项同有同无：超过 `MAX_MARKERS` 或点数预算
    用完就都不给，前端按没有标记处理，不从路径顶点猜。"""
    if geom is None or not _draws_markers(line) or line.get_marker() == ",":
        return geom
    if line.get_markevery() is None and len(line.get_xydata()) > MAX_MARKERS:
        return geom
    pts = _line_marker_points(line)
    if not 0 < len(pts) <= MAX_MARKERS or not budget.take_markers(len(pts)):
        return geom
    edge = float(line.get_markeredgewidth() or 0.0)
    if not _has_paint(to_rgba(line.get_markeredgecolor(), line.get_alpha())):
        edge = 0.0
    geom["marker_pt"] = round(float(line.get_markersize()) + edge, 3)
    geom["marker_xy"] = _to_frac(pts, W, H)
    return geom


def _line_marker_subpaths(
    line: Line2D, budget: Budget, marker_centers: list | None = None
) -> list[tuple] | None:
    """只有 marker、没有连线的 Line2D 每一颗 marker 的 display 空间轮廓。

    返回值约定与 `_marker_subpaths` 相同（None = 超过 `MAX_MARKERS`，退回 bbox）。

    渲染语义跟 `Line2D.draw` 的 marker 段走：所有点**同一个** marker、同一个
    尺寸（`markersize` pt × dpi/72，`','` 像素 marker 不缩放）、marker 自己的
    `get_transform()`；点是 `get_xydata()`（单位换算之后、**忽略 drawstyle**
    ——阶梯线的 marker 画在数据点上，不在阶梯拐角上，`draw` 里就是为此临时把
    drawstyle 换回 default 再取点的），经 `get_transform()` 落到 display
    （非仿射段照旧先作用在路径上）；`markevery` 交给 matplotlib 自己的
    `_mark_every_path`（int / tuple / slice / 掩码 / 按轴对角线比例的 float 都是
    它在解释，自己重写一份必然在某一档上分岔）；NaN 点画不出来，不出。
    半填充（`fillstyle="left"` 等）的 marker 是两个半片各画一次
    （`get_path()` + `get_alt_path()`），这里也各出一条——每颗点两条子路径，
    与画出来的墨迹一致。

    形状只有一份、尺寸只有一个，所以这是 `_stamp_markers` 最简单的一档：
    整体矩阵是单位阵，逐点矩阵只有一个（半填充时两个），偏移就是各数据点。
    """
    if not _draws_markers(line):
        return []
    marker = _line_marker_style(line)
    pts = _line_marker_points(line)
    if len(pts) == 0:
        return []
    if marker_centers is not None:
        # 此处已完成 markevery、非线性坐标变换和 NaN 过滤。只借给同一轮清单
        # 采样，不复制，也不把半填充的两半当作两个点。轮廓点数预算不变。
        marker_centers.append(pts)

    fig = line.get_figure()
    w = float(line.get_markersize()) * (float(fig.dpi) if fig is not None else 72.0) / 72.0
    scale = 1.0 if str(marker.get_marker()) == "," else w
    paths = [marker.get_path()]
    per = [marker.get_transform().scale(scale).get_matrix()]
    alt = marker.get_alt_path()
    if alt is not None:
        paths.append(alt)
        per.append(marker.get_alt_transform().scale(scale).get_matrix())
        # 两个半片轮流用：第 i 个戳记取 paths[i % 2]、per[i % 2]、点 pts[i]，
        # 所以每个点重复一次，让两个半片挨着落在同一个点上
        pts = np.repeat(pts, 2, axis=0)
    return _stamp_markers(paths, np.eye(3), np.asarray(per, dtype=float), pts, budget)


def _stamp_markers(
    paths: list, mm: np.ndarray, per: np.ndarray, toffs: np.ndarray, budget: Budget
) -> list[tuple] | None:
    """把 `paths` 按「第 i 个戳记 = M · per[i % Nt] 作用在 paths[i % Np] 上，再平移
    toffs[i % No]」的语义盖成 `max(Np, No)` 个 marker 轮廓（散点与只有 marker 的
    Line2D 共用这一段；语义与 Agg `draw_path_collection` 同源）。

    `mm` 是整体仿射矩阵（display 空间），`per` 是 (Nt,3,3) 的逐戳记矩阵，`toffs`
    是 (No,2) 的 display 偏移。返回值约定见 `_marker_subpaths`。
    """
    n_paths, n_tr, n_off = len(paths), len(per), len(toffs)
    count = max(n_paths, n_off)
    if count > MAX_MARKERS:
        return None

    if n_tr:
        # 每颗的线性尺度 = √|det|；全零（s=0）的一颗什么都画不出来，直接不出
        dets = np.abs(per[:, 0, 0] * per[:, 1, 1] - per[:, 0, 1] * per[:, 1, 0])
        k = int(np.argmax(dets))
        if not dets[k] > 0:
            return []
        ref = Affine2D(per[k]) + Affine2D(mm)
        # A_i ∘ A_k⁻¹ = M·P_i·P_k⁻¹·M⁻¹（display → display 的仿射映射）
        rel = mm @ per @ np.linalg.inv(per[k]) @ np.linalg.inv(mm)
    else:
        dets = None
        ref = Affine2D(mm)
        rel = np.eye(3)[None]

    idx = np.arange(count)
    keep = np.ones(count, dtype=bool)
    if n_off:
        keep &= np.all(np.isfinite(toffs[idx % n_off]), axis=1)
    if dets is not None:
        keep &= dets[idx % n_tr] > 0
    idx = idx[keep]
    if len(idx) == 0:
        return []

    # 抽稀容差按尺度分档：用最大那颗的形状去描一颗只有它 1/5 大的 marker，
    # 点数是它的两倍而肉眼看不出差别（气泡图上 500 颗就多出四千个点，直接
    # 撞上 TOTAL_BUDGET）。ρ_i = 线性尺度 / 最大线性尺度 ∈ (0, 1]，第 b 档在
    # 最大形状的空间里用 `_TOL_PX·_TOL_GROWTH^b` 抽稀，落到第 i 颗自己的空间
    # 里容差就是 ≤ _TOL_PX（且 > _TOL_PX / _TOL_GROWTH）——绝不比曲线抽得粗。
    # 每一档只跑一次 RDP（在上一档的结果上继续抽，`_thin` 同一思路）。
    if dets is not None:
        rho = np.sqrt(dets[idx % n_tr] / dets[k])
        bucket = np.floor(np.log(1.0 / rho) / np.log(_TOL_GROWTH)).astype(int)
        bucket = np.clip(bucket, 0, _TOL_ROUNDS)
    else:
        bucket = np.zeros(len(idx), dtype=int)

    # shapes[pi][b] = 第 pi 条路径在第 b 档容差下的 [(点数组, 闭合)]
    shapes: list[dict[int, list[tuple]]] = []
    for p in paths:
        base = [(_thin(pts), closed) for pts, closed in _display_subpaths(p, ref)]
        shapes.append({0: [(pts, c) for pts, c in base if len(pts) >= 2]})

    def level(pi: int, b: int) -> list[tuple]:
        cache = shapes[pi]
        if b not in cache:
            prev = level(pi, b - 1)
            tol = _TOL_PX * _TOL_GROWTH**b
            cache[b] = [
                (pts, c) for pts, c in ((_rdp(pts, tol), c) for pts, c in prev) if len(pts) >= 2
            ]
        return cache[b]

    path_of = idx % n_paths if n_paths > 1 else np.zeros(len(idx), dtype=int)
    groups: list[tuple[int, int, np.ndarray]] = []
    total = 0
    for pi in range(n_paths):
        for b in np.unique(bucket[path_of == pi]):
            mine = idx[(path_of == pi) & (bucket == b)]
            subs = level(pi, int(b))
            groups.append((pi, int(b), mine))
            total += len(mine) * sum(len(pts) for pts, _ in subs)
    # 注定超预算的整组直接收手，不把几百个副本都算完再被 `_pack` 拒掉
    if total > budget.left:
        budget.skipped += 1  # 收手也是一次退回 bbox：记账，manifest 才会说出来
        return []

    # 按 marker 原序输出（第 i 颗的子路径挨在一起），不按分档的计算顺序：
    # 测试与排障都指望「第 i 条路径就是第 i 颗点」，而分档只是计算上的分组
    slot: dict[int, list[tuple]] = {}
    for pi, b, mine in groups:
        subs = level(pi, b)
        if not subs:
            continue
        mats = rel[mine % n_tr] if n_tr else rel[np.zeros(len(mine), dtype=int)]
        shift = toffs[mine % n_off] if n_off else np.zeros((len(mine), 2))
        for pts, closed in subs:
            hom = np.column_stack([pts, np.ones(len(pts))])
            # (n,3,3) × (K,3) → (n,K,3)：每颗 marker 一份顶点
            moved = np.einsum("nij,kj->nki", mats, hom)[:, :, :2] + shift[:, None, :]
            for j, i in enumerate(mine.tolist()):
                slot.setdefault(i, []).append((moved[j], closed))
    return [sub for i in sorted(slot) for sub in slot[i]]


def series_endpoints(artist, W: float, H: float) -> list | None:
    """线 / 散点序列的**首个与末个有限数据点**（figure 分数、top-origin，与 `geometry` 同一套）：`[[x, y], [x, y]]`。

    取序列的**原始数据**（`Line2D.get_xydata()` / 散点的 offsets），经 artist 自己的变换（对数轴等非仿射一并算）
    落到 display，再跳过 NaN / inf，按数据顺序取头尾。不从 `geometry` 反推：geometry 为了画选中轮廓而抽稀、
    按 NaN 拆段（少于两顶点的孤立点被丢）、`fillstyle` 把一颗标记拆成两个半片——端点会错。只有一个有限点时
    首尾是同一个点。给不出（3D、没有有限点、变换失败）返回 None，调用方按「没有」处理。加字段协议，画布不读。"""
    try:
        if isinstance(artist, Line2D):
            xy = np.ma.filled(np.ma.asarray(artist.get_xydata(), dtype=float), np.nan)
            disp = artist.get_transform().transform(xy.reshape(-1, 2))
        elif isinstance(artist, PathCollection):
            if getattr(artist, "_offset_zordered", None) is not None or hasattr(
                artist, "_offsets3d"
            ):
                return None
            # 被遮罩的 offset 不画：`np.asarray` 会丢掉遮罩，先把遮罩点填成 NaN 再往下跳过
            offs = np.ma.filled(np.ma.asarray(artist.get_offsets(), dtype=float), np.nan).reshape(
                -1, 2
            )
            if not len(offs):
                return None
            disp = artist.get_offset_transform().transform(offs)
        else:
            return None
    except Exception:  # noqa: BLE001 — 端点是增量事实，算不出就不给
        return None
    ok = np.isfinite(disp).all(axis=1)
    if not ok.any():
        return None
    good = disp[ok]
    return _to_frac(np.vstack([good[0], good[-1]]), W, H)


def element_geometry(
    artist,
    W: float,
    H: float,
    budget: Budget,
    *,
    arrow_path: bool = False,
    marker_centers: list | None = None,
    trace_path: list | None = None,
) -> dict | None:
    """一个 artist 的路径几何；不支持的类型返回 None（前端退回 bbox）。

    **散点（PathCollection）与只有 marker 的 Line2D 给的是每一颗 marker 的轮廓**
    （2026-09-06，用户反馈：选中散点时罩一个大矩形、而不是像曲线那样描出各个
    点）。标记数超过 `MAX_MARKERS` 整组退回 bbox，是**有意的降级**，stderr 上说明。
    **箭头（FancyArrowPatch）默认不给**：出端点的箭头有自己的 `arrow_endpoints`
    契约（端点手柄、沿线命中、shift 锁角），通用 geometry 插进来只会两套并存。
    `arrow_path=True` 留给**不出端点**的箭头（带字注释的箭头：端点归注释管、
    不能单独拖）——它从前只有一个罩住弯箭杆的 bbox，现在描真实的箭杆与箭头。
    """
    try:
        if isinstance(artist, FancyArrowPatch) and not arrow_path:
            return None
        if isinstance(artist, PathCollection):
            subs = _marker_subpaths(artist, budget)
            if subs is None:
                n = max(len(artist.get_paths()), len(np.atleast_2d(artist.get_offsets())))
                print(
                    f"[geometry] 散点 {n} 个标记超过 MAX_MARKERS={MAX_MARKERS}，退回 bbox",
                    file=sys.stderr,
                )
                return None
            lw = np.asarray(artist.get_linewidths(), dtype=float).ravel()
            lw_max = float(lw.max()) if lw.size else 0.0
            return _pack(
                subs,
                W,
                H,
                # 'x' / '+' 这类不闭合的 marker 没有内部可填：facecolor 在集合上
                # 照样有值（scatter 把 edgecolors 设成 'face'），但填充语义不成立
                fill=_has_paint(artist.get_facecolor()) and any(c for _, c in subs),
                stroke=_has_paint(artist.get_edgecolor()) and lw_max > 0,
                # 逐颗线宽可以不同，命中容差取最宽的那颗（宁可多容一点）
                stroke_pt=lw_max,
                clip=_clip_rect(artist, W, H),
                budget=budget,
                thinned=True,
            )
        if isinstance(artist, Line2D):
            if _markers_only(artist):
                # 只有 marker、没有连线的 Line2D（`plot(..., ls="None", marker="o")`）
                # 画出来的墨迹是一颗颗点，那条穿过它们的折线图上根本不存在——
                # 描它等于画一条假线。所以出的是**每一颗 marker 的轮廓**（2026-09-06，
                # 用户反馈：这样画的「散点图」选中时也该逐颗描，不是一个大矩形），
                # 与散点同一取舍、同一上限。既没线也没 marker 的什么都没画，退回 bbox。
                subs = _line_marker_subpaths(artist, budget, marker_centers)
                if subs is None:
                    print(
                        f"[geometry] 曲线 {len(artist.get_xydata())} 个标记超过 MAX_MARKERS="
                        f"{MAX_MARKERS}，退回 bbox",
                        file=sys.stderr,
                    )
                    return None
                if not subs:
                    return None
                alpha = artist.get_alpha()
                mew = float(artist.get_markeredgewidth() or 0.0)
                geom = _pack(
                    subs,
                    W,
                    H,
                    # `get_markerfacecolor()` 已把 fillstyle="none" 解释成 'none'、
                    # 'auto' 解释成线色；'x' / '+' 这类不闭合的 marker 没有内部可填
                    fill=_has_paint(to_rgba(artist.get_markerfacecolor(), alpha))
                    and any(c for _, c in subs),
                    stroke=_has_paint(to_rgba(artist.get_markeredgecolor(), alpha)) and mew > 0,
                    stroke_pt=mew,
                    clip=_clip_rect(artist, W, H),
                    budget=budget,
                    thinned=True,
                )
                return _with_markers(geom, artist, W, H, budget)
            # 既有连线又有 marker（`plot(..., "-o")`）：**只描折线**，与从前一致。
            # 折线本来就穿过每颗 marker 的中心，命中容差之内每颗都点得中；再叠一层
            # marker 轮廓只是多几十条闭合子路径，而 geometry 的 `fill` 是整份一个
            # 标志、前端把「闭合或 fill」的子路径都按面积算——实心 marker 的 fill
            # 会把那条折线一起变成多边形。两种语义要并存得先给 geometry 分层，
            # 不值得为这一档开先例。
            subs = _display_subpaths(artist.get_path(), artist.get_transform())
            geom = _pack(
                subs,
                W,
                H,
                fill=False,
                stroke=True,
                stroke_pt=float(artist.get_linewidth() or 0.0),
                clip=_clip_rect(artist, W, H),
                budget=budget,
            )
            if trace_path is not None and len(subs) == 1 and not subs[0][1]:
                trace_path.append(subs[0][0])
            return _with_markers(geom, artist, W, H, budget)
        if isinstance(artist, PolyCollection):
            # 渐变填充的惯用写法：一组铺满矩形的色带（逐条一个颜色）再 `set_clip_path`
            # 到峰形 / 曲线下方的多边形。画出来的只是那块多边形——按色带出几何，选中
            # 框是一整条横贯子图的矩形、点这个峰选中那个峰，几百条色带还会吃光整张图
            # 的点数预算，让后面的元素全部退回 bbox（2026-11-03 用户同门的 XPS 分峰图）。
            clipped = _custom_clip_ink(artist, W, H, budget)
            if clipped is not None:
                return clipped
            subs = _collection_subpaths(artist, budget)
            lw = artist.get_linewidths()
            return _pack(
                subs,
                W,
                H,
                fill=_has_paint(artist.get_facecolor()),
                stroke=_has_paint(artist.get_edgecolor()) and bool(len(lw)) and lw[0] > 0,
                stroke_pt=float(lw[0]) if len(lw) else 0.0,
                clip=_clip_rect(artist, W, H),
                budget=budget,
            )
        if isinstance(artist, QuadMesh):
            # 彩色网格：描**外轮廓**，不描每个 cell（`pcolormesh` 22 万个 cell 就是
            # 22 万条路径）。从前这里什么都不给、退回 bbox，理由是「它铺满一块矩形，
            # bbox 本来就是准的」——**那条前提在数据范围超出坐标轴范围时不成立**：
            # bbox 是未裁剪的整个网格（`shading="nearest"` 还各向外垫半格），而
            # 用户看到的是被 axes 裁掉之后的那块。2026-09-21 用户的 PRB 三联图：
            # 频率网格 1.30–1.52 GHz、ylim 1.34–1.51，选中框比子图高出一截，
            # 点击子图背景时框「罩不准」。轮廓 + `clip` 才是它画出来的那块。
            subs = _quadmesh_outline_subpaths(artist)
            if not subs:
                return None
            # **轮廓先裁进 axes 框再发**，发的就是画出来的那块边界（#473 评审）：网格四边
            # 都伸出坐标轴范围时，未裁的四条边全在 clip 之外，而前端的框选按「框与边相交」
            # 判（`geomHitsRect`，填充内部刻意不算圈中），一个盖住整个可见子图的选择框也
            # 圈不中它——退回 bbox 的年代是圈得中的。裁完边就在子图框上，框选照旧。
            # 裁剪路径不是矩形（`set_clip_path`）时 `_clip_rect` 回 None，不裁、照旧发 clip。
            clip = _clip_rect(artist, W, H)
            if clip is not None:
                cx, cy, cw, ch = clip
                x0, x1 = cx * W, (cx + cw) * W
                y0, y1 = (1.0 - cy - ch) * H, (1.0 - cy) * H  # clip 是 top-origin 分数
                clipped = []
                for pts, closed in subs:
                    if closed and _is_convex_ring(pts):
                        ring = _clip_ring_to_rect(pts, x0, y0, x1, y1)
                        if len(ring) >= 3:
                            clipped.append((ring, True))
                    else:
                        # 凹的外轮廓（U 形翘曲网格）与矩形的交可能不相连，S–H 会造出沿裁剪边
                        # 的假「桥」——原样发、由前端按 clip 裁（框选在那种图上要跨过可见
                        # 边界才圈得中，与裁前一致）；NaN 拆出的开放段同样只能靠前端裁
                        clipped.append((pts, closed))
                subs = clipped
                if not subs:
                    return None  # 整块网格都在坐标轴范围之外：图上没有它的墨迹
            lw = np.asarray(artist.get_linewidths(), dtype=float).ravel()
            lw_max = float(lw.max()) if lw.size else 0.0
            return _pack(
                subs,
                W,
                H,
                # 网格是一整块实心面：点进去就是选它（命中评分按真实面积）
                fill=True,
                stroke=_has_paint(artist.get_edgecolor()) and lw_max > 0,
                stroke_pt=lw_max,
                clip=clip,
                budget=budget,
            )
        if isinstance(artist, Collection):
            # 其余 Collection：等值线（`ContourSet`，matplotlib 3.8 起本身就是
            # Collection）、线组（`LineCollection` / `EventCollection`）、三角网
            # ……凡是 `get_paths()` 给得出路径的都描真实路径。
            #
            # 没有 geometry 的等值线是**整块 bbox**：它盖住宿主子图，点热力图
            # 命中的是等值线，而等值线既不能拖也不能缩——用户看到的就是「热力图
            # 拖不动」（2026-09-11，analysis_peak_valley 项目）。
            subs = _collection_subpaths(artist, budget, thin=True)
            if not subs:
                return None
            lw = np.asarray(artist.get_linewidths(), dtype=float).ravel()
            lw_max = float(lw.max()) if lw.size else 0.0
            return _pack(
                subs,
                W,
                H,
                fill=_has_paint(artist.get_facecolor()),
                stroke=_has_paint(artist.get_edgecolor()) and lw_max > 0,
                # 逐条线宽可以不同（`contour(linewidths=[…])`），命中容差取最宽的那条
                stroke_pt=lw_max,
                clip=_clip_rect(artist, W, H),
                budget=budget,
                thinned=True,
            )
        if isinstance(artist, Patch):
            # **整个 Patch 家族**都走 artist 自己的 `get_path()` + `get_transform()`
            # （`Patch.draw` 同一条路）。从前只有 Polygon / PathPatch 有轮廓，圆、椭圆、
            # 饼图的扇形、圆角框、axhspan 的矩形都退回 bbox：斜椭圆的四角空白能选中它、
            # 描边伸在 bbox 外的那半圈线宽点不中，饼图相邻扇形的 bbox 互相罩住——点大扇形
            # 选中的是 bbox 更小的邻居（2026-09-26 命中排查，ADR 0086）。
            # 注释的箭头（`annotate("text", arrowprops=…)`）走到这里时 `get_path()` 已是
            # 画出来的那条（箭杆 + 箭头，display 坐标经 `get_transform()` 逆算）；箭杆是开放
            # 曲线，按填充算会把弧与弦之间那块空白也算成它，所以箭头只按描边命中。
            subs = _display_subpaths(artist.get_path(), artist.get_transform())
            arrow = isinstance(artist, FancyArrowPatch)
            return _pack(
                subs,
                W,
                H,
                # 阴影线（hatch）画在内部：只有阴影线、没填色的形状，内部照样是墨迹
                fill=not arrow
                and (
                    (bool(artist.get_fill()) and _has_paint(artist.get_facecolor()))
                    or bool(artist.get_hatch())
                ),
                stroke=arrow or (_has_paint(artist.get_edgecolor()) and artist.get_linewidth() > 0),
                stroke_pt=float(artist.get_linewidth() or 0.0),
                clip=_clip_rect(artist, W, H),
                budget=budget,
            )
    except Exception as exc:  # noqa: BLE001 — 取几何失败只是少一条轮廓，不拦渲染
        print(f"[geometry] {type(artist).__name__} 取路径失败: {exc}", file=sys.stderr)
    return None


def patch_group_geometry(patches, W: float, H: float, budget: Budget) -> dict | None:
    """一组 Patch（柱形系列的每一根柱）的路径几何：**一根柱一条闭合子路径**。

    柱形系列是伪元素（`overrides.SeriesGroup`），SVG 里没有它自己的节点，
    manifest 从前只给它一个并集 bbox——选中一组柱时画出来的是一个把整组（连
    同柱与柱之间的空白）罩住的大矩形，用户认不出选中的是「这几根柱」
    （2026-09-13 用户反馈，analysis_peak_valley 项目的图 B / 图 F）。这里按
    散点逐颗描 marker 的同一取舍，逐根描柱：命中落在柱身上、框选按柱相交、
    柱与柱之间的空白不再算这组的。

    每根柱走它自己的 `get_path()` + `get_transform()`（Rectangle 的单位方经
    patch 变换落到 display），与 `Patch.draw` 同一条路——`barh` / 负高度 /
    对数轴上照样对。隐藏的柱（`set_visible(False)`）图上没有墨迹，不描。
    根数超过 `MAX_MARKERS` 整组退回 bbox（与散点同一个上限、同一种降级，stderr
    上说明）：`hist(bins=2000)` 那种一根柱四个点也是八千点，前端每次指针移动
    都要沿全部线段算距离。

    填充 / 描边按整组判：任一根柱真的填了色就是 `fill`（前端据此按面积命中），
    任一根有可见描边就是 `stroke`，容差取最粗的那根。
    """
    try:
        shown = [p for p in patches if p.get_visible()]
        if not shown:
            return None
        if len(shown) > MAX_MARKERS:
            print(
                f"[geometry] 柱形系列 {len(shown)} 根柱超过 MAX_MARKERS={MAX_MARKERS}，退回 bbox",
                file=sys.stderr,
            )
            return None
        subs: list[tuple] = []
        for p in shown:
            subs.extend(_display_subpaths(p.get_path(), p.get_transform()))
        if not subs:
            return None
        fill = any(bool(p.get_fill()) and _has_paint(p.get_facecolor()) for p in shown)
        stroked = [
            float(p.get_linewidth() or 0.0)
            for p in shown
            if _has_paint(p.get_edgecolor()) and (p.get_linewidth() or 0.0) > 0
        ]
        return _pack(
            subs,
            W,
            H,
            fill=fill,
            stroke=bool(stroked),
            stroke_pt=max(stroked) if stroked else 0.0,
            clip=_clip_rect(shown[0], W, H),
            budget=budget,
        )
    except Exception as exc:  # noqa: BLE001 — 取几何失败只是少一条轮廓，不拦渲染
        print(f"[geometry] 柱形系列取路径失败: {exc}", file=sys.stderr)
    return None


def paint_ranks(fig) -> dict[int, int]:
    """图里每个 artist 的**真实绘制次序**：`id(artist)` → 序号（越大越晚画、越在上层）。

    主语：**此刻的 `fig` 对象，在 manifest 测量那一刻**——与同一轮量出来的 geometry 同一个
    进程、同一份状态，不是脚本里的 zorder 字面值，也不是 manifest 的登记序。

    次序的来源与 matplotlib 的 draw 同一条路：`Figure.draw` 与 `Axes.draw` 都是
    「`get_children()` 按 zorder **稳定**升序再依次画」，所以 zorder 相同按添加次序、
    不同 axes 按 axes 的 zorder（twin 轴在宿主之后）。这里按同样的规则递归展开
    Figure / SubFigure / Axes（含 inset 等子轴，它们在父轴的 children 里按自己的 zorder
    排位），按**先序**给每个节点一个序号：一个 axes 里的全部内容都落在它自己和下一个
    同级 artist 之间，跨 axes 的比较因此天然正确。

    不给序号的情形（字段缺席，前端当「次序未知」）：3D 子轴里的内容（按深度而非 zorder 画）、
    `computed_zorder=False` 的子轴按它自己的 children 原序（matplotlib 同样不排序）。
    """
    ranks: dict[int, int] = {}
    counter = [0]

    def take(a) -> None:
        ranks[id(a)] = counter[0]
        counter[0] += 1

    def kids(a) -> list:
        try:
            children = list(a.get_children())
        except Exception:
            return []
        patch = getattr(a, "patch", None)
        if getattr(a, "computed_zorder", True):
            children = sorted(children, key=lambda c: c.get_zorder())
        # 背景 patch 总是最先画（Figure.draw / Axes.draw 都先画它再画 children）
        return [c for c in children if c is not patch]

    def inherit(a, r: int) -> None:
        # 叶子的**全部后代**与叶子同序：它们由叶子自己的 draw 一并画出（图例里的文字与标题、
        # Axis 的轴标签、注解的箭头……），在别的 artist 看来就是叶子那一笔。一条规则盖住
        # 「子元素没次序」整族，不按角色逐个去找所属者（#1158 评审连着三次撞到这一族）。
        # `Annotation.get_children()` 不含 `arrow_patch`（箭头在 Annotation.draw 里单独画，
        # 3.8.4 / 3.10.9 实测），这里显式补上——它是唯一的例外，别在调用方另找所属者。
        try:
            children = list(a.get_children())
        except Exception:
            children = []
        arrow = getattr(a, "arrow_patch", None)
        if arrow is not None:
            children.append(arrow)
        for c in children:
            if id(c) not in ranks:
                ranks[id(c)] = r
                inherit(c, r)

    def visit(a) -> None:
        take(a)
        if getattr(a, "name", "") == "3d":
            return
        for c in kids(a):
            if id(c) in ranks:
                continue
            if isinstance(c, (FigureBase, Axes)):
                visit(c)
            else:
                take(c)
                inherit(c, ranks[id(c)])

    try:
        visit(root_figure(fig))
    except Exception as exc:  # 次序是附加事实，量不出来就不给，不拖垮 manifest
        print(f"[geometry] 绘制次序取不到: {exc}", file=sys.stderr)
        return {}
    return ranks


def _face_alpha(a) -> float | None:
    """一个 artist 的**填充此刻画出来的不透明度**（0..1）；根本不填充 / 取不到返回 None。

    区分两件事：「根本不填充」（facecolor 'none'、markerfacecolor 为 none、没有
    get_facecolor）返回 None；「填充了但 alpha=0」返回 0.0。后者要留在保守最小值里
    ——一组柱子里有一根全透明的，整组就不能被报成不透明。

    直接读 artist 画的那份 RGBA，而不是自己去乘「facecolor alpha × artist alpha」：
    matplotlib 的 `set_alpha` 是**替换**颜色里的 alpha 而不是相乘（Patch._set_facecolor /
    Collection._set_facecolor 都是 `to_rgba(color, alpha)`），自己乘会把 0.5 算成 0.25。
    `get_facecolor()` 已经是画的那一份（含 artist alpha、含 colormap 映射后的逐元素色）。

    逐元素色（多色 PolyCollection、逐柱不同 alpha）取**最小值**：这个数用来回答「它能不能
    盖住下面的线」，保守 = 宁可认为盖不住，下面的线仍可选。
    """
    try:
        if isinstance(a, Line2D):
            # 半填充 marker（fillstyle left / right / top / bottom）两半各用一种面色：
            # 主面色与 `markerfacecoloralt`，两半都在几何里（`_line_marker_subpaths`），
            # 所以两半都要算进保守最小值——备用面色是 'none' 时那一半是空的，整颗
            # marker 盖不住透过它看得见的线（#1158 评审）。两半都不填才算「根本不填充」。
            faces = [a.get_markerfacecolor()]
            if a.get_fillstyle() not in ("full", "none"):
                faces.append(a.get_markerfacecoloralt())
            unfilled = [
                fc is None or (isinstance(fc, str) and fc.lower() == "none") for fc in faces
            ]
            if all(unfilled):
                return None
            return min(
                0.0 if empty else float(to_rgba(fc, a.get_alpha())[3])
                for fc, empty in zip(faces, unfilled, strict=True)
            )
        if isinstance(a, Patch):
            # Patch 的 facecolor='none' / fill=False 不是空数组：`get_facecolor()` 回的是
            # (r,g,b,0) 的 RGBA（实测 3.11.2：Rectangle(fc='none') → (0,0,0,0)，fill=False →
            # 默认色带 alpha 0），和显式 alpha=0 的真透明填充**撞形**，先按「根本不填充」判掉。
            # 依赖：公开的 `get_fill()`，以及私有的 `_original_facecolor`（Patch._set_facecolor
            # 存的用户原值，'none' 字面量只在这里留得住；缺该属性时只靠 get_fill，当作「不是 'none'」）。
            # 版本核实：只在本机 3.11.2 实测过，3.8 / 3.10 未在本机核。
            if not a.get_fill():
                return None
            orig = getattr(a, "_original_facecolor", None)
            if isinstance(orig, str) and orig.lower() == "none":
                return None
        get = getattr(a, "get_facecolor", None)
        if get is None:
            return None
        arr = np.atleast_2d(np.asarray(get(), dtype=float))
        if arr.size == 0:
            return None  # Collection 族 facecolor='none'：空数组（实测 3.11.2：PolyCollection / scatter 均为 shape (0,4)），根本不填充
        if arr.shape[-1] < 4:
            return 1.0
        return float(np.min(arr[:, 3]))
    except Exception:
        return None


def _paint_members(artist) -> list:
    """伪元素（柱形系列 / 误差棒 / 茎叶）背后**此刻真画出来**的那些 artist；普通元素就是它自己。

    只收 `_member_draws` 为真的成员——与组几何（`series_group_geometry` / 柱组几何）跳过
    隐藏 / 空成员是同一个判据。绘制事实必须描述 geometry 里实际有的那些路径：隐藏的一根
    alpha=0 柱没进几何，却把整组 `fill_alpha` 拉成 0，看得见的不透明柱就盖不住它下面的线了
    （#1158 评审）。
    """
    kind = getattr(artist, "kind", None)
    try:
        if kind == "bar_series":
            return [m for m in artist.artists if m is not None and _member_draws(m)]
        if kind in ("errorbar", "stem_series"):
            return [m for m in artist.members() if m is not None and _member_draws(m)]
    except Exception:
        return []
    return [artist]


def paint_order_of(artist, ranks: dict[int, int]) -> int | None:
    """一个元素（含伪元素）在真实 draw 顺序里的序号；给不出就返回 None（= 次序未知，前端不判遮挡）。

    伪元素（柱形系列 / 误差棒 / 茎叶）有多个成员：**只有成员同处一「层」才给**——成员的 rank
    区间 `[min, max]` 里没有任何**非成员**的 artist 夹在中间。成员 zorder 不同（一根柱
    `set_zorder(5)`、其余默认，中间还画着别的线）时，一个数字说不清整组「在谁上面」：
    取最大会把整组报成在线之上，`covers` 就把线降到看不见的层。次序未知 = 既不盖别人也不被盖，
    保守落在「下面的线仍可选」。不用「成员 zorder 全相同」做判据：误差棒的误差线与数据线
    zorder 天然差 0.1，却是紧挨着画的一层。
    """
    got = [ranks[id(m)] for m in _paint_members(artist) if id(m) in ranks]
    if not got:
        return None
    lo, hi = min(got), max(got)
    if hi > lo:
        mine = set(got)
        if any(lo < r < hi and r not in mine for r in ranks.values()):
            return None
    return int(hi)


def _clip_key(m):
    """一个成员此刻**实际生效的裁剪**：None = 不裁；"custom" = 任意形状（`set_clip_path` 非矩形，
    geometry 表达不了；矩形裁剪 matplotlib 自己转成 clip box）；否则是 clip box 的范围。"""
    if not m.get_clip_on():
        return None
    if m.get_clip_path() is not None:
        return "custom"
    bb = m.get_clip_box()
    return None if bb is None else tuple(round(float(v), 3) for v in bb.bounds)


def _clip_represented(members) -> bool:
    """geometry 里那**一份**裁剪（`_clip_rect`，组几何取第一个成员的）能否代表每个成员的实际裁剪。

    「能盖住」（`fill_alpha`）是 geometry 对**画出来的填充范围**的担保：有成员被裁成任意形状，或
    成员之间的矩形裁剪框不一致，geometry 就表达不了真实范围——被裁掉、看不见的那块也会被当成
    盖着，把底下看得见的线降层。担保不了就不给（前端即不判遮挡），与 `_clip_rect`「表达不了就
    不给」同一条纪律。裁剪一族（任意形状、成员框不一）在这一处收口（#1158 评审两轮）。
    """
    keys = {_clip_key(m) for m in members}
    return "custom" not in keys and len(keys) <= 1


def stamp_paint(geom: dict, artist, ranks: dict[int, int]) -> None:
    """给一份 geometry 补两项**绘制事实**（加字段协议，老前端忽略）：

    * `paint_order`：该元素在真实 draw 顺序里的序号（`paint_order_of`）。伪元素成员同处
      一层才给，取最晚画的那个；成员被别的 artist 隔开则不给（次序未知）。
    * `fill_alpha`：有填充的 geometry 才给，填充此刻的有效不透明度（`_face_alpha`）；
      多个成员取最小（不算根本没填充的成员；填充了但 alpha=0 的成员算，值为 0）。
      所有成员都没填充就不写这个字段（前端 `fill_alpha ?? 0` 即判不透明为否）。

    两项都是**渲染派生数据**，和 geometry 同生同灭，不进文档、不是 override。
    端点箭头不出 geometry，它的次序由 manifest 写在元素级 `paint_order` 上（同一个 `paint_order_of`）。
    """
    members = _paint_members(artist)
    order = paint_order_of(artist, ranks)
    if order is not None:
        geom["paint_order"] = order
    if geom.get("fill") and _clip_represented(members):
        alphas = [al for m in members if (al := _face_alpha(m)) is not None]
        if alphas:
            # None（误差线的 LineCollection、空心 patch）= 根本没填充，已在上面滤掉，不会把
            # 有实心 marker 的整组拉成 0；alpha=0 的真填充成员保留，整组按最保守的算
            geom["fill_alpha"] = round(min(alphas), 3)


def _member_draws(m) -> bool:
    """成员此刻有没有东西画出来——给不出几何时，据此分辨「本来就空」与「给不出」。"""
    if not m.get_visible():
        return False
    if isinstance(m, Line2D):
        if len(m.get_xydata()) == 0:
            return False
        no_line = str(m.get_linestyle()).lower() in ("none", "", " ")
        return not no_line or _draws_markers(m)
    if isinstance(m, Collection):
        return len(m.get_paths()) > 0
    return True


def series_group_geometry(members, W: float, H: float, budget: Budget) -> dict | None:
    """误差棒 / 茎叶系列（伪元素）的路径几何：**各成员几何的并**。

    这两种系列在 SVG 里没有自己的节点，manifest 从前只给成员的并集 bbox——选中
    一组误差棒画出来的是一个把数据点、误差线、帽连同其间大片空白一起罩住的矩形，
    点在两根误差线之间的空白也选中它；几组误差棒交错时 bbox 互相罩住，点在这一组
    的误差线上，选中的常是 bbox 更小的另一组（2026-09-26 用户反馈，ADR 0086）。

    每个成员按**自己那一族**出几何（`element_geometry`，与它单独登记时同一份实现）：
    连线的数据线描折线、只有 marker 的数据线 / 茎叶的 markerline 逐颗描 marker、
    误差线 / 茎（LineCollection）逐条描线段、帽（只有 marker 的 Line2D，`|` / `_`
    或 lolims 的箭头）逐颗描。隐藏的成员不描。

    **一个画着东西的成员给不出几何（marker 超过 `MAX_MARKERS`、预算不够）就整组
    退回 bbox**：只描一部分的话，那一部分墨迹既点不中也框不到——比 bbox 更糟。

    合并规则（geometry 的 `fill` / `stroke` 是整份一个标志）：
    * `fill`：任一成员是实心的（实心 marker），**且**没有别的成员带着多于两个点的
      开放路径——前端把「闭合或 fill」的子路径一律按面积算，一条连线的数据线混进
      fill 会被当成多边形（`element_geometry` 里「有连线又有 marker 只描折线」同一个
      理由）。误差线与 `|` 帽都是两点线段，按面积算是空的，不受影响。
    * `stroke` 任一成员有描边即是，容差取最粗的那一个；`clip` 各成员一致才发。
    """
    parts = []
    for m in members:
        if m is None or not m.get_visible():
            continue
        # 每个成员先记在一份临时账上，合成之后按总点数一次过真账
        scratch = Budget(budget.left)
        g = element_geometry(m, W, H, scratch)
        if g is None:
            if _member_draws(m):
                # 临时账上记下的「预算不够」要过到真账上：临时账随即丢掉，不转过去的话
                # 整组静默退回 bbox，manifest 那行「点数预算用尽」不会说到它（#670 评审）
                budget.skipped += scratch.skipped
                return None
            continue
        parts.append(g)
    if not parts:
        return None
    paths = [p for g in parts for p in g["paths"]]
    total = sum(len(p["points"]) for p in paths)
    if not budget.take(total):
        return None
    open_long = any(
        not p["closed"] and len(p["points"]) > 2 for g in parts if not g["fill"] for p in g["paths"]
    )
    fill = any(g["fill"] for g in parts) and not open_long
    stroked = [g.get("stroke_pt", 0.0) for g in parts if g["stroke"]]
    clips = {tuple(g["clip"]) if g.get("clip") else None for g in parts}
    geom = {
        "kind": "multi_path" if len(paths) > 1 else ("path" if paths[0]["closed"] else "polyline"),
        "paths": paths,
        "fill": bool(fill),
        "stroke": bool(stroked),
    }
    if stroked and max(stroked) > 0:
        geom["stroke_pt"] = round(float(max(stroked)), 3)
    if len(clips) == 1 and None not in clips:
        geom["clip"] = list(next(iter(clips)))
    return geom
