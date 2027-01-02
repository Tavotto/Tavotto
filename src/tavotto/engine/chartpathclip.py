"""Preserve chart-document rows through page clipping in Matplotlib backends."""

from __future__ import annotations

from itertools import pairwise

import numpy as np
from matplotlib.backend_bases import RendererBase
from matplotlib.backends.backend_agg import RendererAgg
from matplotlib.path import Path
from matplotlib.transforms import IdentityTransform

from . import chartlooks


def dash_entry(renderer, first, last, offset):
    """Return a new start and dash offset (points) if the raster page clips the lead-in."""
    delta = last - first
    at = 0.0
    for origin, step, limit in zip(first, delta, (renderer.width, renderer.height)):
        if step:
            at = max(at, min(-origin / step, (limit - origin) / step))
    if 0 < at < 1:
        return first + at * delta, offset + at * np.hypot(*delta) / renderer.points_to_pixels(1)
    return None


class _Centres(Path):
    """Marker centres are independent observations, never a connected polyline."""

    def iter_segments(self, transform=None, **kwargs):
        # A line clipper would replace off-page centres with page intersections.
        # Let SVG and PostScript keep one reusable glyph and the original clip.
        kwargs["clip"] = None
        return super().iter_segments(transform, **kwargs)


def _raster_runs(points, renderer, offset):
    """Split at off-page bends, retaining the phase of all preceding segments."""
    if len(points) < 2:
        return
    before = points < 0
    after = points > (renderer.width, renderer.height)
    outside = np.any(before | after, axis=1)
    # Don't issue one draw per segment along an entirely invisible tail.
    crosses = ~np.any((before[:-1] & before[1:]) | (after[:-1] & after[1:]), axis=1)
    outside[0] = outside[-1] = True
    starts = np.flatnonzero(crosses & outside[:-1])
    ends = np.flatnonzero(crosses & outside[1:]) + 1
    lengths = np.hypot(*np.diff(points, axis=0).T)
    distances = np.r_[0.0, lengths.cumsum()] / renderer.points_to_pixels(1)
    for i, j in zip(starts, ends, strict=True):
        run = points[i : j + 1]
        phase = offset + distances[i]
        if entry := dash_entry(renderer, run[0], run[1], phase):
            start, phase = entry
            run = run.copy()
            run[0] = start
        yield run, phase


def _raster_dashes(renderer, gc, path, transform):
    # Agg clips to the canvas before applying dashes. Each missing observation
    # starts a fresh path, whereas an excursion outside the page spends ink.
    clean = transform.transform_path(path).cleaned(remove_nans=True, simplify=False)
    cuts = np.flatnonzero((clean.codes == Path.MOVETO) | (clean.codes == Path.STOP))
    offset, dashes = gc.get_dashes()
    pen = renderer.new_gc()
    try:
        pen.copy_properties(gc)
        for first, last in pairwise(cuts):
            for run, phase in _raster_runs(clean.vertices[first:last], renderer, offset):
                pen.set_dashes(phase % sum(dashes), dashes)
                renderer.draw_path(pen, Path(run), IdentityTransform())
    finally:
        pen.restore()


class _PageRenderer:
    def __init__(self, renderer):
        self.renderer = renderer

    def __getattr__(self, name):
        return getattr(self.renderer, name)

    def draw_markers(self, gc, marker_path, marker_trans, path, trans, rgbFace=None):
        from matplotlib.backends.backend_pdf import RendererPdf

        draw = self.renderer.draw_markers
        # Even after path iteration, PDF's fast path drops a glyph if its
        # centre is outside the page, including one that still reaches it.
        if isinstance(getattr(draw, "__self__", None), RendererPdf):
            return RendererBase.draw_markers(
                self, gc, marker_path, marker_trans, path, trans, rgbFace
            )
        return draw(gc, marker_path, marker_trans, _Centres(path.vertices), trans, rgbFace)

    def draw_path(self, gc, path, transform, rgbFace=None):
        if isinstance(self.renderer, RendererAgg):
            if rgbFace is None and gc.get_dashes()[1]:
                return _raster_dashes(self.renderer, gc, path, transform)
        elif rgbFace is None:
            # Vector backends pre-clip unfilled strokes. A transparent brush
            # keeps all vertices and passes clipping to the panel instead.
            rgbFace = (0, 0, 0, 0)
        return self.renderer.draw_path(gc, path, transform, rgbFace)


def _off_page(line):
    if not line.get_visible():
        return False
    bounds = line.get_figure().bbox
    if get_heads := getattr(line, "_tavotto_segment_heads", None):
        heads, _ = get_heads()
        if any(np.any((v < bounds.min) | (v > bounds.max)) for v, _ in heads):
            return True
    if line.get_linestyle() == "None":
        from .pathgeom import _line_marker_points

        points = _line_marker_points(line)
    else:
        points = line.get_transform().transform_path(line.get_path()).vertices
        points = points[np.isfinite(points).all(axis=1)]
    return np.any((points < bounds.min) | (points > bounds.max))


def preserve_rows(line):
    """Decide after axes edits and layout, in the current output's display units."""
    paint = line.draw

    def draw(renderer):
        if not _off_page(line) or not chartlooks.applies("offpage_paths"):
            return paint(renderer)
        # Long sorted lines are otherwise sliced to the visible x range before
        # the renderer even sees the data. Keep an explicit marker stride intact.
        if line.get_markevery() is not None:
            return paint(_PageRenderer(renderer))
        line.set_markevery(1)
        try:
            line.recache()
            return paint(_PageRenderer(renderer))
        finally:
            line.set_markevery(None)
            line.recache()

    line.draw = draw
