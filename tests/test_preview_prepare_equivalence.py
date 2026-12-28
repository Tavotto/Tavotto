"""The faster preparation must preserve the delivered SVG and its full manifest."""

import subprocess
from pathlib import Path

import pytest

from tavotto.engine import pool

try:
    WORKER_PY = pool.find_worker_python()
except pool.WorkerError:
    WORKER_PY = None

pytestmark = pytest.mark.skipif(WORKER_PY is None, reason="matplotlib worker unavailable")


def test_preview_preparation_matches_full_measurement(tmp_path):
    """Compare independent figures, including edits, hidden legends, 3D and frames."""
    script = r"""
import io
import sys
sys.path.insert(0, sys.argv[1])
import matplotlib
matplotlib.use('Agg')
matplotlib.rcParams['svg.hashsalt'] = 'preview-equivalence'
import matplotlib.pyplot as plt
from matplotlib.transforms import Bbox
import manifest, overrides, pathgeom

def figure(kind):
    layout = {'normal': None, 'tight': 'tight', 'constrained': 'constrained', 'frame': 'tight', '3d': None, 'images': 'tight'}[kind]
    fig = plt.figure(figsize=(5, 3.5), dpi=100, layout=layout)
    ax = fig.add_subplot(121 if kind == 'images' else 111, projection='3d' if kind == '3d' else None)
    if kind == '3d':
        ax.plot([0, 1, 2], [2, 1, 0], [0, 1, 3], label='line')
        ax.scatter([0, 1], [1, 2], [1, 3], label='points')
        ax.text2D(.3, .5, 'Annotation', transform=ax.transAxes)
    else:
        ax.plot([0, 1, 2], [0, 1, 0], label='line')
        ax.scatter([.1, .5], [.4, .7], label='points')
        ax.text(.3, .5, 'Annotation', transform=ax.transAxes)
    ax.set_xlabel('Horizontal label')
    ax.set_ylabel('Vertical label')
    ax.set_title('Title')
    ax.legend(loc='upper right')
    if kind == 'images':
        ax.set_aspect('equal')
        ax.set_title(r'Energy $E=mc^2$')
        other = fig.add_subplot(122)
        other.imshow([[0., 1.], [2., 3.]], origin='lower')
        other.set_title('Image')
    if kind == 'frame':
        pathgeom.set_frame(fig, Bbox.from_bounds(-.1, -.2, 5.4, 3.9))
    state = overrides.FigState(fig)
    manifest.instrument(state)
    return fig, state

def snapshots(kind, optimized):
    fig, state = figure(kind)
    results = []
    for patches in ([], [{'gid': 'axes_0.xlabel', 'prop': 'fontsize', 'value': 18}],
                    [{'gid': 'axes_0.legend', 'prop': 'visible', 'value': False}], []):
        warnings = overrides.apply(state, patches)
        assert not warnings, (kind, patches, warnings)
        if optimized:
            manifest.prepare_preview(state)
        else:
            manifest.build_manifest(state, 'f')
        output = io.BytesIO()
        with manifest.capture_preview_manifest(state, 'f') as measured:
            fig.savefig(output, format='svg', metadata={'Date': None}, **pathgeom.output_kwargs(fig))
            result = measured()
        results.append((warnings, result, output.getvalue()))
    plt.close(fig)
    return results

for kind in ('normal', 'tight', 'constrained', 'frame', '3d', 'images'):
    old, new = snapshots(kind, False), snapshots(kind, True)
    for step, (before, after) in enumerate(zip(old, new)):
        for index, subject in enumerate(('warnings', 'manifest', 'svg')):
            assert before[index] == after[index], (kind, step, subject)
"""
    engine = Path(__file__).resolve().parents[1] / "src" / "tavotto" / "engine"
    subprocess.run(
        [WORKER_PY, "-c", script, str(engine)],
        cwd=tmp_path,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )


def test_disposable_layout_never_suppresses_a_real_paint_or_callback(tmp_path):
    script = r"""
import os
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, sys.argv[1])
os.environ['SOURCE_DATE_EPOCH'] = '1650000000'
import worker
import matplotlib.pyplot as plt
from matplotlib.backends.backend_agg import RendererAgg
from matplotlib.figure import Figure
from matplotlib.backends.backend_agg import FigureCanvasAgg

plt.rcParams['svg.hashsalt'] = 'fixed-layout-equivalence'
live = worker.figsession.LiveFigureSession

def run(kind, session_type):
    folder = Path(kind + session_type.__name__)
    session = session_type(folder)
    fig = Figure(figsize=(5, 3), layout='constrained' if kind=='constrained' else None)
    FigureCanvasAgg(fig)
    ax = fig.subplots()
    ax.plot([0.5,1,1.5],[0,1,0], label=r'$x^2$')
    ax.plot([0.5,1,1.5],[1,0,1], label=r'$10^{-3}$')
    ax.legend(loc='lower right')
    ax.set_title('An editable title')
    events = []
    if kind in ('callback','frame-callback'):
        def observe(evt):
            if type(evt.renderer) is RendererAgg:
                pixels = memoryview(evt.renderer.buffer_rgba()).cast('B')
                events.append(min(pixels[::4]))
        fig.canvas.mpl_connect('draw_event', observe)
    if kind in ('custom', 'frame-custom'):
        line = ax.lines[0]
        original = line.draw
        line.draw = lambda renderer: original(renderer)
    session.add_figure('f', fig, worker.figsession.figcapture.SOURCE_SAVEFIG)
    session.instrument_all()
    if kind.startswith('frame'):
        from matplotlib.transforms import Bbox
        width, height = (5., 3.) if kind=='frame-same' else (5.25, 3.125)
        worker.figsession.pathgeom.set_frame(fig, Bbox.from_bounds(-.1, -.05, width, height))
    events.clear()
    paints = []
    draw = RendererAgg.draw_text
    def record(renderer, *args, **kw):
        if renderer is fig.canvas.get_renderer():
            paints.append(1)
        return draw(renderer, *args, **kw)
    with patch.object(RendererAgg, 'draw_text', record):
        res = session.do_render('f', [{'gid':'axes_0.title','prop':'fontsize','value':14}],inline_svg=True)
        preview = len(paints)
        fig.canvas.draw()
        assert len(paints) > preview, 'Agg drawing remained disabled after the preview'
    if kind in ('callback','frame-callback'):
        assert len(events) >= 2 and all(p<255 for p in events)
    assert res['svg'] and res['manifest'] and not res.get('warnings')
    return preview, (res['svg'], res['manifest'])

for kind in ['normal','callback','custom','constrained','frame-callback','frame-custom','frame-same','frame']:
    count, expected = run(kind, live)
    observed, actual = run(kind, worker.SafeSession)
    assert count > 0, (kind, 'live surface')
    assert actual == expected, (kind, 'SVG or manifest changed')
    assert (observed == 0) == (kind in ('normal','frame-same','frame')), (kind, observed)

# Distinct artists share the same composite and clip transforms. A layout
# check may visit one identity once, but never trust it on the next call.
from matplotlib.transforms import Affine2D, CompositeGenericTransform

fs = worker.figsession
fig = Figure(figsize=(4, 3))
FigureCanvasAgg(fig)
ax = fig.subplots()
leaf = Affine2D()
shared = CompositeGenericTransform(leaf, ax.transData)
for i in range(12):
    ax.plot([0, 1], [i, 1], transform=shared)
renderer = fig.canvas.get_renderer()
original = fs._standard_methods
seen = []
def check(item, known, methods):
    if item is leaf:
        seen.append(item)
    return original(item, known, methods)

with patch.object(fs, '_standard_methods', check):
    with fs._layout_paint(fig):
        assert 'draw_text' in vars(renderer)
    assert seen == [leaf], len(seen)
    leaf.get_affine = lambda: leaf
    try:
        with fs._layout_paint(fig):
            assert 'draw_text' not in vars(renderer), 'changed transform was reused'
        for prove in (fs._require_editable_artifact_figure, fs._require_static_artifact_figure):
            try:
                prove(fig)
            except fs.ArtifactSourceUnavailable as exc:
                assert exc.reason == 'unsupported_render_state'
            else:
                raise AssertionError('accepted a user transform')
    finally:
        del leaf.get_affine
    with fs._layout_paint(fig):
        assert 'draw_text' in vars(renderer)
"""
    engine = Path(__file__).resolve().parents[1] / "src" / "tavotto" / "engine"
    subprocess.run(
        [WORKER_PY, "-c", script, str(engine)],
        cwd=tmp_path,
        check=True,
        timeout=60,
    )


def test_disposable_layout_supports_standard_log_scale_without_relaxing_png_adoption(tmp_path):
    """标准对数轴在 worker 布局阶段跳过一次性 Agg 像素写入，产物逐字节等价，且不放宽 PNG 准入限制。"""
    script = r"""
import os
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, sys.argv[1])
os.environ['SOURCE_DATE_EPOCH'] = '1650000000'
import worker
import numpy as np
import matplotlib.pyplot as plt
from matplotlib.backends.backend_agg import FigureCanvasAgg, RendererAgg
from matplotlib.figure import Figure
from matplotlib.scale import LogScale
from matplotlib.ticker import LogFormatterSciNotation

plt.rcParams['svg.hashsalt'] = 'log-layout-equivalence'
fs = worker.figsession
live = fs.LiveFigureSession

def run(kind, session_type):
    folder = Path(kind + session_type.__name__)
    session = session_type(folder)
    fig = Figure(figsize=(5, 3))
    FigureCanvasAgg(fig)
    ax = fig.subplots()
    ax.plot([1, 10, 100], [1, 10, 100])
    class_patch = None
    if kind == 'semi-log':
        ax.set_xscale('log')
    elif kind == 'log-log':
        ax.set_xscale('log')
        ax.set_yscale('log')
    elif kind == 'log-scatter':
        ax.scatter([1, 10, 100], [2, 20, 200])
        ax.set_xscale('log')
        ax.set_yscale('log')
    elif kind == 'log-non-decade':
        ax.set_xscale('log')
        ax.set_xlim(1, 3)
        ax.xaxis.set_minor_formatter(LogFormatterSciNotation(minor_thresholds=(np.inf, np.inf)))
    elif kind == 'func-scale':
        ax.set_xscale('function', functions=(lambda x: x, lambda x: x))
    elif kind == 'custom-log-scale':
        class CustomLogScale(LogScale):
            name = 'custom_log'
        ax.set_xscale(CustomLogScale(ax.xaxis))
    elif kind == 'patched-log-formatter':
        ax.set_xscale('log')
        ax.xaxis.get_major_formatter()._num_to_string = lambda *a, **k: '0'
    elif kind == 'patched-non-decade-instance':
        ax.set_xscale('log')
        ax.set_xlim(1, 3)
        fmt = LogFormatterSciNotation(minor_thresholds=(np.inf, np.inf))
        orig = fmt._non_decade_format
        fmt._non_decade_format = lambda *a, **k: orig(*a, **k)
        ax.xaxis.set_minor_formatter(fmt)
    elif kind == 'patched-non-decade-class':
        ax.set_xscale('log')
        ax.set_xlim(1, 3)
        ax.xaxis.set_minor_formatter(LogFormatterSciNotation(minor_thresholds=(np.inf, np.inf)))
        orig = LogFormatterSciNotation._non_decade_format
        class_patch = patch.object(
            LogFormatterSciNotation,
            '_non_decade_format',
            lambda self, *a, **k: orig(self, *a, **k),
        )
    ax.set_title('Log title')
    session.add_figure('f', fig, fs.figcapture.SOURCE_SAVEFIG)
    session.instrument_all()
    if kind in ('log-log', 'log-scatter') and session_type is worker.SafeSession:
        # 严格保持作者既有的 PNG 准入合同：layout_only=False 仍拒绝 log 轴
        for prove in (fs._require_static_artifact_figure, fs._require_editable_artifact_figure):
            try:
                prove(fig)
            except fs.ArtifactSourceUnavailable as exc:
                assert exc.reason == 'unsupported_render_state', exc.reason
            else:
                raise AssertionError('PNG adoption unexpectedly accepted log scale')
    paints = []
    draw = RendererAgg.draw_text
    def record(renderer, *args, **kw):
        if renderer is fig.canvas.get_renderer():
            paints.append(1)
        return draw(renderer, *args, **kw)
    ctx = class_patch if class_patch is not None else patch.object(RendererAgg, 'draw_text', record)
    if class_patch is not None:
        with class_patch, patch.object(RendererAgg, 'draw_text', record):
            res = session.do_render('f', [{'gid': 'axes_0.title', 'prop': 'fontsize', 'value': 14}], inline_svg=True)
            preview = len(paints)
            fig.canvas.draw()
            assert len(paints) > preview, 'Agg drawing remained disabled after preview'
    else:
        with ctx:
            res = session.do_render('f', [{'gid': 'axes_0.title', 'prop': 'fontsize', 'value': 14}], inline_svg=True)
            preview = len(paints)
            fig.canvas.draw()
            assert len(paints) > preview, 'Agg drawing remained disabled after preview'
    assert res['svg'] and res['manifest'] and not res.get('warnings')
    return preview, (res['svg'], res['manifest'])

admitted = ('semi-log', 'log-log', 'log-scatter', 'log-non-decade')
refused = (
    'func-scale',
    'custom-log-scale',
    'patched-log-formatter',
    'patched-non-decade-instance',
    'patched-non-decade-class',
)
for kind in (*admitted, *refused):
    count, expected = run(kind, live)
    observed, actual = run(kind, worker.SafeSession)
    assert count > 0, (kind, 'live surface')
    assert actual == expected, (kind, 'SVG or manifest changed')
    assert (observed == 0) == (kind in admitted), (kind, observed)
"""
    engine = Path(__file__).resolve().parents[1] / "src" / "tavotto" / "engine"
    subprocess.run(
        [WORKER_PY, "-c", script, str(engine)],
        cwd=tmp_path,
        check=True,
        timeout=60,
    )


def test_artist_profile_per_call_dedup_preserves_monkeypatch_and_instance_guards(tmp_path):
    """Per-call class verification checks each artist class once per call, never across calls."""
    script = r"""
import sys
from unittest.mock import patch

sys.path.insert(0, sys.argv[1])
import worker
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from matplotlib.patches import Rectangle
from matplotlib.transforms import Transform

fs = worker.figsession
fig = Figure(figsize=(4, 3))
FigureCanvasAgg(fig)
ax = fig.subplots()
bars = ax.bar(range(12), range(1, 13))
ann = ax.annotate('pt', xy=(2, 3), xytext=(4, 5))

orig_src = fs._matplotlib_source_file
checked = []
def spy_src(fn):
    checked.append(fn)
    return orig_src(fn)

# 1. Multiple Rectangle bars share one class check per _layout_paint call.
with patch.object(fs, '_matplotlib_source_file', spy_src):
    with fs._layout_paint(fig):
        assert 'draw_text' in vars(fig.canvas.get_renderer())
rect_draws = [fn for fn in checked if fn is Rectangle.draw]
assert len(rect_draws) == 1, len(rect_draws)

# 2. Instance override on a later bar of an already-verified class is still rejected.
second_bar = bars[5]
orig_bar_draw = second_bar.draw
second_bar.draw = lambda renderer: orig_bar_draw(renderer)
try:
    with fs._layout_paint(fig):
        assert 'draw_text' not in vars(fig.canvas.get_renderer())
    try:
        fs._require_editable_artifact_figure(fig)
    except fs.ArtifactSourceUnavailable as exc:
        assert exc.reason == 'unsupported_render_state'
    else:
        raise AssertionError('accepted patched bar instance')
finally:
    del second_bar.draw

# 3. Class monkeypatch between calls is never skipped by stale cache.
orig_cls_draw = Rectangle.draw
with patch.object(Rectangle, 'draw', lambda self, renderer: orig_cls_draw(self, renderer)):
    with fs._layout_paint(fig):
        assert 'draw_text' not in vars(fig.canvas.get_renderer())
    try:
        fs._require_editable_artifact_figure(fig)
    except fs.ArtifactSourceUnavailable as exc:
        assert exc.reason == 'unsupported_render_state'
    else:
        raise AssertionError('accepted monkeypatched Rectangle.draw')

# 4. Custom Annotation transform coordinate is still rejected when batched into roots.
class CustomTransform(Transform):
    input_dims = output_dims = 2
    def transform_non_affine(self, values):
        return values

orig_xycoords = ann.xycoords
ann.xycoords = CustomTransform()
try:
    with fs._layout_paint(fig):
        assert 'draw_text' not in vars(fig.canvas.get_renderer())
    try:
        fs._require_editable_artifact_figure(fig)
    except fs.ArtifactSourceUnavailable as exc:
        assert exc.reason == 'unsupported_render_state'
    else:
        raise AssertionError('accepted custom annotation transform')
finally:
    ann.xycoords = orig_xycoords

# 5. Custom collection offset transform is still rejected when batched into roots.
dots = ax.scatter([1, 2, 3], [1, 2, 3])
with fs._layout_paint(fig):
    assert 'draw_text' in vars(fig.canvas.get_renderer())
dots.set_offset_transform(CustomTransform() + ax.transData)
with fs._layout_paint(fig):
    assert 'draw_text' not in vars(fig.canvas.get_renderer())
dots.set_offset_transform(ax.transData)

with fs._layout_paint(fig):
    assert 'draw_text' in vars(fig.canvas.get_renderer())
"""
    engine = Path(__file__).resolve().parents[1] / "src" / "tavotto" / "engine"
    subprocess.run(
        [WORKER_PY, "-c", script, str(engine)],
        cwd=tmp_path,
        check=True,
        timeout=60,
    )
