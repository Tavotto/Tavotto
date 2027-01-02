"""``trim_to_limits``：数据几何先按当前坐标范围裁，再不带裁剪区按全线宽描边。

matplotlib 的裁剪区按坐标框切，落在上下限上的线会只剩半根。这里在每次绘制时于显示坐标里
裁（对数轴、反向轴已在变换里），画完恢复原数据：清单、点选、撤销读到的仍是原值；改了范围
按新范围重算。整个落在范围内的图元走原来的画法。
"""

from __future__ import annotations

import math

import numpy as np
from matplotlib.cbook import pts_to_midstep, pts_to_poststep, pts_to_prestep
from matplotlib.collections import LineCollection
from matplotlib.lines import Line2D
from matplotlib.patches import PathPatch, Rectangle
from matplotlib.path import Path
from matplotlib.transforms import IdentityTransform

_BENDS = {
    "steps-post": pts_to_poststep,
    "steps-pre": pts_to_prestep,
    "steps-mid": pts_to_midstep,
}
_EPS = 1e-6  # 显示坐标（像素）里“正好在边上”的余量


def install(ax, artist) -> None:
    if isinstance(artist, Line2D):
        wrap = _line
    elif isinstance(artist, Rectangle):
        wrap = _bar
    elif hasattr(artist, "painting"):
        wrap = _contours
    else:
        wrap = _points
    artist.set_clip_on(False)
    # manifest / pathgeom 凭这个属性取落笔范围，不必 import 本模块
    artist._tavotto_ink = lambda: ink_box(ax, artist)
    artist.draw = wrap(ax, artist, artist.draw)


def install_errors(ax, container, centers) -> None:
    """误差棒：须从点往两头各切各的，帽同记号一样按中心取舍。``centers``：各行的点位（数据坐标）。"""
    _, caps, stems = container.lines
    for cap in caps:
        install(ax, cap)
    for stem in stems:
        stem.set_clip_on(False)
        stem._tavotto_ink = lambda stem=stem: ink_box(ax, stem)
        stem.draw = _stems(ax, stem, stem.draw, np.asarray(centers, float))


def ink_box(ax, artist):
    """装过裁切的图元实际落笔的显示坐标范围：坐标框外扩半个线宽（或半个记号）。"""
    if isinstance(artist, Line2D):
        reach = artist.get_linewidth() if artist.get_linestyle() != "None" else 0
        if artist.get_marker() not in ("None", "none", " ", "", None):
            reach = max(reach, artist.get_markersize() + artist.get_markeredgewidth())
    elif isinstance(artist, Rectangle):
        reach = artist.get_linewidth() if artist.get_edgecolor()[-1] else 0
    elif hasattr(artist, "painting") or isinstance(artist, LineCollection):
        reach = max(artist.get_linewidths(), default=0)
    else:
        sizes, widths = artist.get_sizes(), artist.get_linewidths()
        reach = math.sqrt(max(sizes, default=0)) + max(widths, default=0)
    pad = float(reach) / 2 * ax.figure.dpi / 72
    x0, y0, x1, y1 = ax.bbox.extents
    return x0 - pad, y0 - pad, x1 + pad, y1 + pad


def _box(ax):
    x0, y0, x1, y1 = ax.bbox.extents
    return x0 - _EPS, y0 - _EPS, x1 + _EPS, y1 + _EPS


def _inside(points: np.ndarray, box) -> np.ndarray:
    x0, y0, x1, y1 = box
    with np.errstate(invalid="ignore"):
        return (
            (points[:, 0] >= x0)
            & (points[:, 0] <= x1)
            & (points[:, 1] >= y0)
            & (points[:, 1] <= y1)
        )


def clip_polyline(points: np.ndarray, box) -> list:
    """折线落在矩形内的各段；非有限点处断开。"""
    x0, y0, x1, y1 = box
    runs: list = []
    for (ax_, ay), (bx, by) in zip(points[:-1], points[1:]):
        if not all(map(math.isfinite, (ax_, ay, bx, by))):
            continue
        dx, dy = bx - ax_, by - ay
        low, high = 0.0, 1.0
        for p, q in ((-dx, ax_ - x0), (dx, x1 - ax_), (-dy, ay - y0), (dy, y1 - ay)):
            if p == 0:
                if q < 0:
                    low, high = 1.0, 0.0
                    break
            elif p < 0:
                low = max(low, q / p)
            else:
                high = min(high, q / p)
        span = math.hypot(dx, dy)
        # 擦角而过的线段画不出东西：框每边放宽了 _EPS，擦角留下的一段至多几个 _EPS 长
        if low > high or (span and span * (high - low) < 8 * _EPS):
            continue
        start = (ax_ + low * dx, ay + low * dy)
        end = (ax_ + high * dx, ay + high * dy)
        if runs and math.dist(runs[-1][-1], start) < _EPS:
            runs[-1].append(end)
        else:
            runs.append([start, end])
    return runs


def _grouped(renderer, artist, kind, paint_parts) -> None:
    """分几次画也只成一组、一个 gid；全在范围外时组仍在。"""
    gid = artist.get_gid()
    renderer.open_group(kind, gid)
    artist.set_gid(None)
    try:
        paint_parts()
    finally:
        artist.set_gid(gid)
        renderer.close_group(kind)


def _line(ax, line, paint):
    def draw(renderer):
        if refresh := getattr(line, "refresh", None):  # 贯穿坐标区的参考线：端点随范围走
            refresh()
        xy = np.asarray(line.get_xydata(), float)
        if not line.get_visible() or not len(xy):
            return paint(renderer)
        points = line.get_transform().transform(xy)
        box = _box(ax)
        finite = np.isfinite(xy).all(axis=1)
        inside = _inside(points, box)
        if inside[finite].all():
            return paint(renderer)
        data = line.get_xdata(orig=True), line.get_ydata(orig=True)
        transform, style, marker = line.get_transform(), line.get_linestyle(), line.get_marker()
        drawstyle = line.get_drawstyle()
        corners = points
        if bend := _BENDS.get(drawstyle):  # 阶梯线先展开拐角再切
            corners = transform.transform(np.column_stack(bend(*xy.T)))

        def parts():
            line.set_transform(IdentityTransform())
            line.set_drawstyle("default")
            runs = clip_polyline(corners, box)
            if runs and style not in ("None", "none", " ", ""):
                gap = [(np.nan, np.nan)]
                joined = [p for run in runs for p in [*run, *gap]][:-1]
                line.set_marker("None")
                line.set_data(*np.asarray(joined, float).T)
                paint(renderer)
                line.set_marker(marker)
            kept = points[inside & finite]
            if len(kept) and marker not in ("None", "none", " ", "", None):
                line.set_linestyle("None")
                line.set_data(*kept.T)
                paint(renderer)

        try:
            _grouped(renderer, line, "line2d", parts)
        finally:
            line.set_transform(transform)
            line.set_marker(marker)
            line.set_linestyle(style)
            line.set_drawstyle(drawstyle)
            line.set_data(*data)

    return draw


def _contours(ax, contours, paint):
    """填色裁到坐标框；等高线先切几何，再不带裁剪区描。"""

    def draw(renderer):
        if not contours.get_visible():
            return paint(renderer)

        def parts():
            contours.set_clip_on(True)
            with contours.painting("bands"):
                paint(renderer)
            contours.set_clip_on(False)
            with contours.painting("lines", _box(ax)):
                paint(renderer)

        _grouped(renderer, contours, type(contours).__name__, parts)

    return draw


def _stems(ax, stems, paint, centers):
    def draw(renderer):
        ends = stems.get_segments()
        if not stems.get_visible() or len(ends) != len(centers):
            return paint(renderer)
        transform, box = stems.get_transform(), _box(ax)
        arms = []
        for (low, *_, high), center in zip(ends, centers):
            # 对数轴上够到零或负值的那一头没有落点：只少画那一头
            for arm in ((low, center), (center, high)):
                arms.extend(clip_polyline(transform.transform(np.asarray(arm, float)), box))
        try:
            stems.set_transform(IdentityTransform())
            stems.set_segments(arms)
            paint(renderer)
        finally:
            stems.set_transform(transform)
            stems.set_segments(ends)

    return draw


def _points(ax, collection, paint):
    def draw(renderer):
        offsets = collection.get_offsets()
        shown = np.ma.filled(np.ma.asarray(offsets, float), np.nan)
        keep = _inside(collection.get_offset_transform().transform(shown), _box(ax))
        if not collection.get_visible() or keep.all():
            return paint(renderer)
        try:
            collection.set_offsets(np.where(keep[:, None], shown, np.nan))
            paint(renderer)
        finally:
            collection.set_offsets(offsets)

    return draw


def _bar(ax, patch, paint):
    def draw(renderer):
        corners = patch.get_patch_transform().transform(Path.unit_rectangle().vertices[:4])
        points = patch.get_data_transform().transform(corners)
        box = _box(ax)
        if not patch.get_visible() or _inside(points, box).all():
            return paint(renderer)
        outline = np.vstack([points, points[:1]])
        low = np.maximum(points.min(axis=0), ax.bbox.extents[:2])
        high = np.minimum(points.max(axis=0), ax.bbox.extents[2:])
        bounds = patch.get_bbox().bounds
        edge = patch.get_edgecolor()

        def parts():
            if (high > low).all():  # 面取与范围的交集，不带边
                inverse = patch.get_data_transform().inverted()
                (x0, y0), (x1, y1) = inverse.transform([low, high])
                patch.set_bounds(x0, y0, x1 - x0, y1 - y0)
                patch.set_edgecolor("none")
                paint(renderer)
            runs = clip_polyline(outline, box)
            if runs and patch.get_linewidth() and edge[-1]:  # 边按折线裁，切口不描
                vertices = [p for run in runs for p in run]
                codes = [
                    code for run in runs for code in [Path.MOVETO, *[Path.LINETO] * (len(run) - 1)]
                ]
                stroke = PathPatch(
                    Path(vertices, codes),
                    transform=IdentityTransform(),
                    fill=False,
                    edgecolor=edge,
                    linewidth=patch.get_linewidth(),
                    linestyle=patch.get_linestyle(),
                    joinstyle=patch.get_joinstyle(),
                    capstyle=patch.get_capstyle(),
                    clip_on=False,
                )
                stroke.set_figure(patch.get_figure())
                stroke.draw(renderer)

        try:
            _grouped(renderer, patch, "patch", parts)
        finally:
            patch.set_bounds(*bounds)
            patch.set_edgecolor(edge)

    return draw
