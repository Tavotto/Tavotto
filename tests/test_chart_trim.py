"""``trim_to_limits``：先按坐标范围切几何、再按全线宽描边；清单里的数据不变。"""

import io
import subprocess
import sys
from pathlib import Path

import matplotlib
import pytest
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure

from tavotto.engine import charttrim


def _figure(*, dash="-", log=False, invert=False):
    fig = Figure(figsize=(3, 2), dpi=100)
    FigureCanvasAgg(fig)
    ax = fig.add_axes([0.2, 0.2, 0.6, 0.6])
    ax.set_axis_off()
    (line,) = ax.plot([0, 1, 2, 3], [1, 10, 2, 100], dash, lw=6, marker="o", color="#000000")
    points = ax.scatter([0.5, 1.5], [1, 20], s=100, color="#ff0000")
    (bar,) = ax.bar([2.5], [8], width=0.4, color="#00ff00", edgecolor="#0000ff", linewidth=6)
    if log:
        ax.set_yscale("log")
    ax.set_xlim(0, 3)
    ax.set_ylim(*((10, 1) if invert else (1, 10)))
    for artist in (line, points, bar):
        charttrim.install(ax, artist)
    return fig, ax, line, points, bar


def _svg(fig) -> bytes:
    out = io.BytesIO()
    with matplotlib.rc_context({"svg.hashsalt": "trim"}):
        fig.savefig(out, format="svg", metadata={"Date": None})
    return out.getvalue()


def _state(line, points, bar):
    return (
        line.get_xydata().tolist(),
        line.get_linestyle(),
        line.get_marker(),
        points.get_offsets().tolist(),
        bar.get_bbox().bounds,
        bar.get_edgecolor(),
    )


@pytest.mark.parametrize("log", [False, True])
@pytest.mark.parametrize("invert", [False, True])
def test_limit_changes_are_redrawn_and_undone_exactly(log, invert):
    fig, ax, *artists = _figure(dash="--", log=log, invert=invert)
    limits = ax.get_ylim()
    before, state = _svg(fig), _state(*artists)
    ax.set_ylim(*((200, 0.5) if invert else (0.5, 200)))  # 原先在外的点全部进来
    assert _svg(fig) != before
    ax.set_ylim(*limits)
    assert _svg(fig) == before
    assert _state(*artists) == state


def test_nothing_uses_a_clip_path_and_each_primitive_stays_one_group():
    fig, ax, line, points, bar = _figure()
    for gid, artist in (("a-line", line), ("a-points", points), ("a-bar", bar)):
        artist.set_gid(gid)
    drawn = _svg(fig).decode()
    assert "clip-path" not in drawn
    for gid in ("a-line", "a-points", "a-bar"):
        assert drawn.count(f'id="{gid}"') == 1
    assert [line.get_gid(), bar.get_gid()] == ["a-line", "a-bar"]


def test_cut_points_are_found_in_display_space():
    box = (0.0, 0.0, 10.0, 10.0)
    runs = charttrim.clip_polyline(
        charttrim.np.array(
            [(-5, 5), (5, 5), (5, 15), (5, 25), (8, 5), (charttrim.np.nan, 1), (1, 1)]
        ),
        box,
    )
    assert runs[0] == [(0, 5), (5, 5), (5, 10)]
    assert runs[1][-1] == (8, 5)
    assert len(runs) == 2


def test_ink_on_the_limit_keeps_its_full_width():
    fig = Figure(figsize=(2, 2), dpi=100)
    canvas = FigureCanvasAgg(fig)
    ax = fig.add_axes([0.25, 0.25, 0.5, 0.5])
    ax.set_axis_off()
    (line,) = ax.plot([0, 1, 2], [0, 0, -1], lw=10, color="#000000", solid_capstyle="butt")
    ax.set_xlim(0, 2)
    ax.set_ylim(0, 1)
    charttrim.install(ax, line)
    canvas.draw()
    ink = charttrim.np.asarray(canvas.buffer_rgba())[:, 75, 0]  # 线段中间一列
    assert (ink < 128).sum() == pytest.approx(10 * 100 / 72, abs=1)


def test_path_geometry_loads_by_package_path_alone():
    """应用进程按包内模块加载 pathgeom，引擎目录不在 ``sys.path`` 上：它不能平铺 import 兄弟模块。"""
    source = str(Path(charttrim.__file__).parents[2])
    code = f"import sys; sys.path.insert(0, {source!r}); import tavotto.engine.pathgeom"
    subprocess.run([sys.executable, "-I", "-c", code], check=True, capture_output=True)


@pytest.mark.parametrize(
    ("style", "corners"),
    [
        ("steps-post", [(0, 5), (1, 5), (1, 10)]),  # 第二点 20 超界：竖段在上限处切断
        ("steps-pre", [(0, 5), (0, 10)]),
        ("steps-mid", [(0, 5), (0.5, 5), (0.5, 10)]),
    ],
)
def test_a_step_line_is_cut_along_its_corners_and_keeps_its_points(style, corners):
    fig = Figure(figsize=(3, 2), dpi=100)
    FigureCanvasAgg(fig)
    ax = fig.add_axes([0.2, 0.2, 0.6, 0.6])
    (line,) = ax.plot([0, 1], [5, 20], drawstyle=style)
    ax.set_xlim(0, 2)
    ax.set_ylim(0, 10)
    charttrim.install(ax, line)
    drawn = []
    real = type(fig.canvas.get_renderer()).draw_path

    class Spy(type(fig.canvas.get_renderer())):
        def draw_path(self, gc, path, transform, rgbFace=None):
            if gc.get_gid() is None and len(path.vertices) in (len(corners), len(corners) + 1):
                drawn.append(
                    ax.transData.inverted().transform(transform.transform_path(path).vertices)
                )
            return real(self, gc, path, transform, rgbFace)

    box = fig.canvas.get_renderer()
    line.draw(Spy(box.width, box.height, box.dpi))
    assert drawn and drawn[0].tolist()[: len(corners)] == [
        pytest.approx(c, abs=0.01) for c in corners
    ]
    assert line.get_drawstyle() == style and line.get_xydata().tolist() == [[0, 5], [1, 20]]


def test_a_segment_that_only_grazes_a_corner_leaves_nothing():
    box = (0 - 1e-6, 0 - 1e-6, 10 + 1e-6, 10 + 1e-6)
    grazing = charttrim.np.array([[8, 12], [12, 8.0]])  # 只过右上角一点
    assert charttrim.clip_polyline(grazing, box) == []
    dot = charttrim.np.array([[5, 5], [5, 5.0]])  # 两点重合的线段照旧留下
    assert charttrim.clip_polyline(dot, box) == [[(5, 5), (5, 5)]]
