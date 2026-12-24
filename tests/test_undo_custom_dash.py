"""脚本写了自定义虚线（`ls=(0, (5, 1))`）：改线型再撤销，要回到脚本那种虚线，而不是标准虚线。"""

import pytest

from tavotto.engine import pool

try:
    WORKER_PY = pool.find_worker_python()
except pool.WorkerError:
    WORKER_PY = None

pytestmark = pytest.mark.skipif(
    WORKER_PY is None, reason="找不到装有 matplotlib 的解释器（TAVOTTO_WORKER_PYTHON）"
)

SCRIPT = """\
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.lines import Line2D


def main():
    fig, ax = plt.subplots()
    ax.plot([0, 1], [0, 1], ls=(0, (5, 1)), label="tuple")
    ax.plot([0, 1], [1, 2], dashes=[8, 2, 1, 2], label="dashes")
    ax.plot([0, 1], [2, 3], ls="--", label="named")
    ax.plot([0, 1], [3, 4], ls=(0, np.array([5, 1])), label="array")
    ax.grid(True, ls=(0, np.array([1, 6])), color="k")
    ax.legend(handles=[*ax.lines, Line2D([], [], ls=(0, (2, 4)), color="r", label="proxy")])
    fig.savefig("F.pdf")
"""


@pytest.fixture(scope="module")
def worker(tmp_path_factory):
    d = tmp_path_factory.mktemp("dash")
    (d / "fig_dash.py").write_text(SCRIPT, encoding="utf-8")
    w = pool.one_shot("fig_dash.py", str(d), "main")
    w.ensure_built()
    yield w
    pool.discard(w)


@pytest.mark.parametrize("value", ["-", "--", ":"])
@pytest.mark.parametrize(
    "gid,prop",
    [
        ("axes_0.lines_0", "linestyle"),
        ("axes_0.lines_1", "linestyle"),
        ("axes_0.lines_2", "linestyle"),
        ("axes_0.lines_3", "linestyle"),
        ("axes_0", "grid_linestyle"),
        ("axes_0.legend.texts_0", "handle_linestyle"),
        ("axes_0.legend.texts_4", "handle_linestyle"),
        ("axes_0.legend.texts_3", "handle_linestyle"),
    ],
)
def test_undo_brings_the_scripts_own_dashes_back(worker, gid, prop, value):
    def shot(patches):
        out = worker.override("F", patches)
        assert not out.get("warnings"), out["warnings"]
        return out["manifest"], worker.preview_png("F", patches, 380, "t").read_bytes()

    base = shot([])
    changed = shot([{"gid": gid, "prop": prop, "value": value}])
    if (gid, value) != ("axes_0.lines_2", "--"):
        assert changed[1] != base[1]
    assert shot([]) == base
