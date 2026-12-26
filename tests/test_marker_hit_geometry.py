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


def main():
    fig, ax = plt.subplots()
    ax.plot([1, 2], [1, 2], "-o", ms=10, mew=2)
    ax.plot([1, 2], [2, 3], "o", ms=10, mfc="none", mew=1)
    ax.plot([1, 2], [3, 4], "-o", ms=10, mec="none", mew=2)
    ax.plot([1, 2], [4, 5], "-")
    ax.plot([1, 2], [5, 6], ",-")
    ax.plot(range(1, 6), range(1, 6), "-o", ms=14)
    fig.savefig("Markers.pdf")
"""


def test_marker_lines_carry_the_drawn_marker_diameter(tmp_path):
    (tmp_path / "markers.py").write_text(SCRIPT, encoding="utf-8")
    worker = pool.one_shot("markers.py", str(tmp_path), "main")
    try:
        worker.ensure_built()
        manifest = worker.override("Markers", [])["manifest"]
    finally:
        pool.discard(worker)
    geometry = {e["gid"]: e.get("geometry", {}) for e in manifest["elements"]}
    sizes = [geometry[f"axes_0.lines_{i}"].get("marker_pt") for i in range(5)]
    assert sizes == [12, 11, 10, None, None]
    # 共线的数据点不能被抽稀掉：前端按顶点判点在标记上
    assert len(geometry["axes_0.lines_5"]["paths"][0]["points"]) == 5
