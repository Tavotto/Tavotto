"""「脚本给这组柱逐柱分了颜色」的事实 `palette_groups`（ADR 0210 修订 2026-12-11）。

真 worker 渲染 manifest。整组同色时字段缺席（与旧后端同义）；分组按**脚本原样**的颜色算，
改过颜色（整组或单根）之后读到的仍是同一份，配色换几次方案都不会把分组读丢。
"""

from __future__ import annotations

import pytest

from tavotto.engine import pool, seriesrole

try:
    WORKER_PY = pool.find_worker_python()
except pool.WorkerError:
    WORKER_PY = None

needs_worker = pytest.mark.skipif(
    WORKER_PY is None, reason="找不到装有 matplotlib 的解释器（TAVOTTO_WORKER_PYTHON）"
)

CASES = """\
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.patches import Rectangle


def main():
    fig, axs = plt.subplots(3, 4)
    a = axs.ravel()
    x = ["A", "B", "C", "D"]
    a[0].bar(x, [1, 2, 3, 4], color=["#111111", "#22aa22", "#3333cc", "#dd4444"])
    a[1].bar(x, [1, 2, 3, 4], color=["0.6", "0.6", "0.6", "r"])
    a[2].bar(x, [1, 2, 3, 4])
    a[3].bar(range(20), range(1, 21), color=plt.cm.viridis(np.linspace(0, 1, 20)))
    a[4].bar(x[:3], [1, 2, 3], color=["none", "r", "b"], edgecolor="k")
    a[5].bar(x[:3], [1, 2, 3], color=["C0", "C1", "C2"], alpha=0.5, label="Yield")
    a[6].barh(x[:2], [1, 2], color=["C0", "C1"])
    # 图例一种颜色一项：柱自己带 label / 手写的色块（首种颜色归整条系列）
    c3 = ["#4c72b0", "#dd8452", "#55a868"]
    a[7].bar(x[:3], [1, 2, 3], color=c3, label=x[:3])
    a[7].legend()
    a[8].bar(x[:3], [1, 2, 3], color=c3)
    a[8].legend(handles=[Rectangle((0, 0), 1, 1, facecolor=c, label=n) for c, n in zip(c3, x)])
    # 两条同色的整组柱分不清图例说的是谁：第三组里恰好有一根同色的柱，也不许拿它顶上
    for k, c in enumerate((c3[0], c3[0], [c3[1], c3[0]])):
        a[9].bar([3 * k, 3 * k + 1], [1, 2], color=c)
    a[9].legend(handles=[Rectangle((0, 0), 1, 1, facecolor=c3[0], label="blue")])
    fig.savefig("Fig.pdf")


if __name__ == "__main__":
    main()
"""


@pytest.fixture(scope="module")
def worker(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("pbg")
    (tmp / "cases.py").write_text(CASES, encoding="utf-8")
    w = pool.one_shot("cases.py", str(tmp), "main")
    try:
        w.ensure_built()
        yield w
    finally:
        pool.discard(w)


def _series(manifest) -> list[dict]:
    els = {e["gid"]: e for e in manifest["elements"] if e["role"] == "bar_series"}
    return [els[f"axes_{i}.barseries_0"] for i in range(7)]


WANT = [[0, 1, 2, 3], [0, 0, 0, 1], None, None, [-1, 0, 1], [0, 1, 2], [0, 1]]


@needs_worker
def test_groups_follow_script_colors(worker):
    els = _series(worker.override("Fig", [])["manifest"])
    assert [e.get("palette_groups") for e in els] == WANT
    # 20 种颜色 = 颜色跟着数值走：整组不归配色管；其余照旧不写 `palette_series`
    assert [e.get("palette_series") for e in els] == [None, None, None, False, None, None, None]


@needs_worker
def test_groups_survive_recoloring(worker):
    """整组涂成一个颜色、或单根改色之后，分组仍按脚本原样算；全撤之后也一样。"""
    whole = [
        {"gid": f"axes_{i}.barseries_0", "prop": "facecolor", "value": "#abcdef"} for i in (0, 1, 5)
    ]
    bars = [
        {"gid": f"axes_0.barseries_0.bar_{k}", "prop": "facecolor", "value": "#abcdef"}
        for k in range(4)
    ]
    for patches in (whole, bars, whole + bars, []):
        els = _series(worker.override("Fig", patches)["manifest"])
        assert [e.get("palette_groups") for e in els] == WANT, patches


@needs_worker
def test_legend_follows_each_bar(worker):
    """逐柱换色之后图例的每一项都跟着对应的柱变，撤掉就回到脚本原样：图例与柱对不上会让读者认错组。"""

    def legend(patches, i):
        els = worker.override("Fig", patches)["manifest"]["elements"]
        rows = [
            e
            for e in els
            if e["role"] == "legend_text" and e["gid"].startswith(f"axes_{i}.legend.")
        ]
        colors = [
            next(f["value"] for f in e["editable"] if f["prop"] == "handle_color") for e in rows
        ]
        return [e["legend_entry"].get("source_gid") for e in rows], colors

    script = ["#4c72b0", "#dd8452", "#55a868"]
    new = ["#aa0001", "#00aa02", "#0000a3"]
    for i, first in ((7, "axes_7.barseries_0.bar_0"), (8, "axes_8.barseries_0")):
        gids = [f"axes_{i}.barseries_0.bar_{k}" for k in range(3)]
        assert legend([], i) == ([first, *gids[1:]], script)
        patches = [
            {"gid": g, "prop": "facecolor", "value": c} for g, c in zip(gids, new, strict=True)
        ]
        assert legend(patches, i)[1] == new
        assert legend([], i)[1] == script


@needs_worker
def test_ambiguous_series_do_not_fall_back_to_a_single_bar(worker):
    els = worker.override("Fig", [])["manifest"]["elements"]
    rows = [e for e in els if e["role"] == "legend_text" and e["gid"].startswith("axes_9.legend.")]
    assert len(rows) == 1
    assert rows[0]["legend_entry"].get("source_gid") is None


def test_bar_color_groups_pure():
    f = seriesrole.bar_color_groups
    assert f(["red", "#ff0000", (1, 0, 0, 0.5)]) is None  # 写法与透明度不同，仍是同一种颜色
    assert f(["r", "b", "r"]) == [0, 1, 0]
    assert f(["none", "none"]) is None
    assert f(["r", "not-a-color"]) == [0, -1]
    assert f([]) is None
