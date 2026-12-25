"""给空心标记填色、给只有轮廓的直方图图例改色：图上要真的变，撤销要回到原样，导出的脚本要一样。"""

import sys
from pathlib import Path

import pytest

pytest.importorskip("matplotlib")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "tavotto" / "engine"))

import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from matplotlib.colors import to_hex  # noqa: E402
from matplotlib.markers import MarkerStyle  # noqa: E402
from matplotlib.transforms import Affine2D  # noqa: E402

import manifest as M  # noqa: E402
import overrides as O  # noqa: E402

LINE = "axes_0.lines_0"
KEY = "axes_0.legend.texts_0"


def _state(draw):
    fig, ax = plt.subplots(figsize=(3, 2))
    draw(ax)
    ax.legend()
    fig.canvas.draw()
    state = O.FigState(fig)
    M.instrument(state)
    M.build_manifest(state, "F")
    return state


def _px(state):
    state.fig.canvas.draw()
    return np.asarray(state.fig.canvas.buffer_rgba()).copy()


def _patch(gid, prop, value):
    return {"gid": gid, "prop": prop, "value": value}


def _hollow(ax):
    # 旋转过的标记：换填充方式不能把它转回去
    marker = MarkerStyle("s", "none", Affine2D().rotate_deg(20))
    ax.plot([0, 1], [0, 1], marker=marker, ms=14, label="a")


@pytest.fixture(autouse=True)
def _close():
    yield
    plt.close("all")


def test_filling_a_hollow_marker_shows_and_undoes():
    state = _state(_hollow)
    before = _px(state)
    red = [_patch(LINE, "markerfacecolor", "#ff0000")]
    assert not O.apply(state, red)
    filled = _px(state)
    ln = state.index[LINE]
    assert to_hex(ln.get_markerfacecolor()) == "#ff0000"
    assert not np.array_equal(filled, before)
    # 图例跟着曲线走
    assert to_hex(state.fig.axes[0].get_legend().legend_handles[0].get_markerfacecolor()) == (
        "#ff0000"
    )
    # 换成「无」与撤销：都回到脚本的空心
    assert not O.apply(state, [_patch(LINE, "markerfacecolor", "none")])
    assert ln.get_fillstyle() == "none"
    assert not O.apply(state, red)
    assert np.array_equal(_px(state), filled)
    assert not O.apply(state, [])
    assert np.array_equal(_px(state), before)


def test_step_histogram_key_recolors_its_outline():
    state = _state(lambda ax: ax.hist([1, 1, 2, 3], histtype="step", color="#8c564b", label="s"))
    before = _px(state)

    def value():
        man = M.build_manifest(state, "F")
        el = next(e for e in man["elements"] if e["gid"] == KEY)
        return next(f["value"] for f in el["editable"] if f["prop"] == "handle_color")

    assert value() == "#8c564b"
    assert not O.apply(state, [_patch(KEY, "handle_color", "#123456")])
    h = state.fig.axes[0].get_legend().legend_handles[0]
    assert to_hex(h.get_edgecolor()) == "#123456" and not h.get_fill()
    assert value() == "#123456"
    assert not np.array_equal(_px(state), before)
    assert not O.apply(state, [])
    assert np.array_equal(_px(state), before)
