"""散点的「花纹」只给画得出花纹的标记：只有线条的标记给了也白给，用户会以为没改上。"""

import sys
from pathlib import Path

import pytest

pytest.importorskip("matplotlib")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "tavotto" / "engine"))

import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.markers import CARETLEFT  # noqa: E402
from matplotlib.path import Path as MarkerPath  # noqa: E402

import manifest as M  # noqa: E402
import overrides as O  # noqa: E402

GID = "axes_0.scatter_0"
# 自交的标记：两半带符号的面积正好相抵，花纹照样看得见
BOW_TIE = MarkerPath([(-1, -1), (1, 1), (-1, 1), (1, -1), (-1, -1)])
# 一笔画出去再原路折返、或始终在一条直线上：没有面
RETRACED = MarkerPath([(-1, 0), (0, 1), (1, 0), (0, 1), (-1, 0)])
STRAIGHT = MarkerPath([(-1, -1), (0, 0), (1, 1)])


@pytest.fixture(autouse=True)
def _close():
    yield
    plt.close("all")


def _state(marker, **kw):
    fig, ax = plt.subplots()
    ax.scatter([0, 1], [0, 1], marker=marker, s=200, color="g", **kw)
    fig.canvas.draw()
    state = O.FigState(fig)
    M.instrument(state)
    return state


def _offered(state):
    el = next(e for e in M.build_manifest(state, "F")["elements"] if e["gid"] == GID)
    return "hatch" in {f["prop"] for f in el["editable"]}


@pytest.mark.parametrize("marker", ["|", "_", "x", "+", "1", (5, 2, 0), RETRACED, STRAIGHT])
def test_line_only_markers_do_not_offer_hatch(marker):
    assert not _offered(_state(marker))


# 实心小三角在 matplotlib 里归「不填充」，花纹却看得见
@pytest.mark.parametrize("marker", ["o", "s", "*", "X", ".", "$a$", CARETLEFT, BOW_TIE])
def test_markers_with_area_offer_hatch(marker):
    assert _offered(_state(marker))


def test_hatch_already_there_can_still_be_cleared():
    assert _offered(_state("x", hatch="/"))


def test_changing_the_marker_changes_the_offer():
    state = _state("o")
    assert not O.apply(state, [{"gid": GID, "prop": "marker", "value": "x"}])
    assert not _offered(state)
    # 先加了花纹再换成叉号：仍给，清得掉
    both = [
        {"gid": GID, "prop": "hatch", "value": "/"},
        {"gid": GID, "prop": "marker", "value": "x"},
    ]
    assert not O.apply(state, both)
    assert _offered(state)
    assert not O.apply(state, [])
    assert _offered(state)
