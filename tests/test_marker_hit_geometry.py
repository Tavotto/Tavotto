"""画标记的曲线带上标记直径，画布据此让点在标记上也算点中曲线。"""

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


def main():
    fig, ax = plt.subplots()
    ax.plot([1, 2], [1, 2], "-o", ms=10, mew=2)
    ax.plot([1, 2], [2, 3], "o", ms=10, mfc="none", mew=1)
    ax.plot([1, 2], [3, 4], "-o", ms=10, mec="none", mew=2)
    ax.plot([1, 2], [4, 5], "-")
    ax.plot([1, 2], [5, 6], ",-")
    x = [1.0, 1.2, 1.4, 1.6, 1.8, 2.0]
    y = [1.0, 1.0, 3.0, 3.0, 5.0, 5.0]
    ax.plot(x, y, "-o", ms=14)
    ax.plot(x, y, "-o", ms=14, markevery=2)
    for where in ("steps-pre", "steps-mid", "steps-post"):
        ax.plot(x, y, "-o", ms=14, drawstyle=where)
    ax.plot(x, [1.0, 2.0, np.nan, 3.0, 4.0, 5.0], "-o", ms=14)
    for n, every in ((500, None), (501, None), (5000, None), (5000, 100)):
        ax.plot(np.linspace(1, 2, n), np.linspace(1, 6, n), "-o", markevery=every)
    fig.savefig("Markers.pdf")
"""


def test_marker_lines_carry_the_drawn_marker_centres(tmp_path):
    (tmp_path / "markers.py").write_text(SCRIPT, encoding="utf-8")
    worker = pool.one_shot("markers.py", str(tmp_path), "main")
    try:
        worker.ensure_built()
        manifest = worker.override("Markers", [])["manifest"]
    finally:
        pool.discard(worker)
    geometry = {e["gid"]: e.get("geometry", {}) for e in manifest["elements"]}
    line = [geometry[f"axes_0.lines_{i}"] for i in range(15)]
    assert [g.get("marker_pt") for g in line[:5]] == [12, 11, 10, None, None]
    assert ["marker_xy" in g for g in line[:5]] == [True, True, True, False, False]

    plain = line[5]["marker_xy"]
    assert len(plain) == 6
    assert line[6]["marker_xy"] == plain[::2]
    # 阶梯线的拐角在路径上，但不是数据点
    for steps in line[7:10]:
        assert steps["marker_xy"] == plain
        assert len(steps["paths"][0]["points"]) > 2
    assert len(line[10]["marker_xy"]) == 5
    # 中心个数有上限；超过的整项不给（直径也不给），折线照旧抽稀
    assert [len(g.get("marker_xy", [])) for g in line[11:]] == [500, 0, 0, 50]
    assert all("marker_pt" not in g for g in line[12:14])
    assert len(line[11]["paths"][0]["points"]) == 2
