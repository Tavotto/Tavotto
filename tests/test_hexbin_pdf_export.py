"""六边形分箱图导出 PDF：画布里看得见的格子一个不少。

matplotlib 3.11.0 / 3.11.1 的 PDF 后端把 hexbin 的偏移量当成标记中心，画布内的格子被当作在外面跳过
（matplotlib #31999）。这里按 PDF 里真实填充的格子数判断，任何版本都应与格子总数相等。
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tavotto.engine import pool

pymupdf = pytest.importorskip("pymupdf")

try:
    WORKER_PY = pool.find_worker_python()
except pool.WorkerError:
    WORKER_PY = None

pytestmark = pytest.mark.skipif(WORKER_PY is None, reason="找不到装有 matplotlib 的解释器")

SCRIPT = """
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

r = np.random.default_rng(0)
x, y = r.normal(size=(2, 400))
fig, ax = plt.subplots(figsize=(4, 3))
cells = ax.hexbin(x, y, gridsize=8, mincnt=1, cmap="viridis")
ax.set_axis_off()
open("cells.txt", "w").write(str(len(cells.get_offsets())))
fig.savefig("hex.pdf")
"""


def test_every_cell_reaches_the_exported_pdf(tmp_path):
    (tmp_path / "hex.py").write_text(SCRIPT, encoding="utf-8")
    # 格子总数由脚本自己报：直接跑一遍（worker 的沙盒里脚本写不到项目目录）
    subprocess.run([WORKER_PY, "hex.py"], cwd=tmp_path, check=True, timeout=120)
    total = int((tmp_path / "cells.txt").read_text())
    worker = pool.one_shot("hex.py", str(tmp_path), "__main__")
    try:
        worker.ensure_built()
        out = Path(worker.export("hex", [], str(tmp_path / "exported.pdf"))["path"])
        with pymupdf.open(out) as doc:
            shapes = doc[0].get_drawings()
    finally:
        pool.discard(worker)
    filled = [d for d in shapes if d.get("fill") is not None and len(d["items"]) in (5, 6)]
    assert total > 20
    assert len(filled) == total
