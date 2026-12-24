"""等比坐标与刻度修改叠在一起：热会话看到的 == 重开后重放的，与先后顺序、有没有中途重画无关。

`aspect="equal"` 要到 draw 才收窄轴框，而「固定间隔」「改一条刻度文字」在应用时就按轴长数自动刻度：
冷重放还没画过，会按收窄前的宽度冻出更密的一套（0 / 0.5 / 1 而不是 0 / 1 / 2）。
"""

from __future__ import annotations

import json
import os
import subprocess

import pytest

from tavotto.engine import pool

try:
    WORKER_PY = pool.find_worker_python()
except pool.WorkerError:
    WORKER_PY = None

pytestmark = pytest.mark.skipif(WORKER_PY is None, reason="找不到装有 matplotlib 的解释器")

CODE = r"""
import json, sys
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import manifest as M
import overrides as O

def fresh():
    fig, ax = plt.subplots(figsize=(5, 3))
    ax.plot([0, 1, 2, 3, 4], [0, 3, 1, 4, 2])
    state = O.FigState(fig)
    M.instrument(state)
    return state

def show(state, patches):
    warnings = O.apply(state, patches)
    state.fig.canvas.draw()
    texts = [t.get_text() for t in state.fig.axes[0].get_xticklabels()]
    return warnings, texts, np.asarray(state.fig.canvas.buffer_rgba()).copy()

steps = json.loads(sys.argv[1])
hot = fresh()
show(hot, [])
for patches in steps:
    seen = show(hot, patches)
cold = show(fresh(), steps[-1])
again = show(hot, steps[-1])
print(json.dumps({
    "warnings": seen[0] + cold[0],
    "hot": seen[1], "cold": cold[1],
    "same": bool(np.array_equal(seen[2], cold[2])),
    "stable": bool(np.array_equal(seen[2], again[2])),
}))
"""

ASPECT = {"gid": "axes_0", "prop": "aspect", "value": "equal"}
TICKS = {
    "text": {"gid": "axes_0.xticklabels_3", "prop": "text", "value": "three"},
    "step": {"gid": "axes_0.xticks", "prop": "major_mode", "value": "step"},
    "fixed": {"gid": "axes_0.xticks", "prop": "major_mode", "value": "fixed"},
}


def _run(steps):
    env = {**os.environ, "PYTHONPATH": str(pool.__file__).rsplit(os.sep, 1)[0]}
    done = subprocess.run(
        [WORKER_PY, "-c", CODE, json.dumps(steps)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
    )
    assert done.returncode == 0, done.stderr[-2000:]
    return json.loads(done.stdout.splitlines()[-1])


@pytest.mark.parametrize("tick", TICKS)
@pytest.mark.parametrize("order", ["aspect-first", "ticks-first", "aspect-undone"])
def test_hot_equals_reopened(tick, order):
    t = TICKS[tick]
    steps = {
        "aspect-first": [[ASPECT], [ASPECT, t]],
        "ticks-first": [[t], [t, ASPECT]],
        "aspect-undone": [[ASPECT], [ASPECT, t], [t]],
    }[order]
    got = _run(steps)
    assert got["warnings"] == []
    assert got["hot"] == got["cold"]
    assert got["same"], "画面与重开后不同"
    assert got["stable"], "同一份修改再画一次变了"
