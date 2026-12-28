"""从真正的 Line2D 显示路径量间隔。父进程不导入科学栈。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from tavotto.engine import pool, quicklayout

DRIVER = r"""
import json
import sys
from unittest.mock import patch

sys.path[:0] = sys.argv[1:3]
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Circle
from matplotlib.transforms import Bbox
import numpy as np
import manifest, overrides, pathgeom
from tavotto.engine import layoutdemand


def frame(n=1):
    f, axes = plt.subplots(1, n, squeeze=False, figsize=(max(n, 3), 2), dpi=110)
    for ax in axes[0]:
        ax.set(xlim=(0, 1), ylim=(0, 1), xticks=[], yticks=[])
    return f, axes[0]


def state(f):
    current = overrides.FigState(f)
    manifest.instrument(current)
    return current


def measured(current):
    m = manifest.build_manifest(current, "S")
    axes = [e for e in m["elements"] if e["role"] == "axes"]
    hints = [ax.get("layout_traces") for ax in axes]
    lines = [e for e in m["elements"] if e["role"] == "line"]
    for ax, hint in zip(axes, hints):
        if hint:
            assert set(hint) in ({"spacing", "members"}, {"spacing", "members", "profile"})
            if "profile" in hint:
                assert len(hint["members"]) >= 2
                assert len(hint["profile"]) == 8
                assert all(type(v) is int and 0 <= v <= 32 for v in hint["profile"])
            assert hint["members"] == [e["gid"] for e in lines if e["gid"].startswith(ax["gid"] + ".")]
            assert all(type(v) is int for v in hint["spacing"])
    return [h["spacing"] if h else None for h in hints], lines, m


def ref():
    # x 以对数尺度均匀分布。第一个轴有 32 个完整周期，半周期为图宽的 1/64。
    # 第二轴的五条水平线取不等线宽，中位为 0.8 pt，垂直净中心距为图高的 1/8。
    f, (a, b, c) = frame(3)
    t = np.linspace(0, 1, 4097)
    a.set(xscale="log", xlim=(100, 1), ylim=(1, 0))
    a.plot(100**t, 0.5 + 0.38 * np.cos(t * 64 * np.pi), lw=1.2)
    b.set(yscale="log", ylim=(100, 1))
    for j, stroke in enumerate((0.5, 1.2, 0.6, 0.8, 1.4)):
        b.plot([1, 0], [100**((j+1)/8)] * 2, lw=stroke)
    # 第三轴四个等距三角波。中间平台只算一个转向点，不把每个重复数据算成峰。
    v = np.tile([0, 1, 1, 0, 0, -1, -1, 0], 4)
    c.plot(np.arange(32) / 32, 0.5 + v * 0.2, lw=1.0)
    return f, state(f)


def stable():
    f, current = ref()
    out = []
    for w, h, dpi in [(3.2, 4, 77), (9, 1.4, 160), (2.3, 2.7, 96), (3.2, 4, 77)]:
        f.set_size_inches(w, h)
        f.set_dpi(dpi)
        hints, elements, m = measured(current)
        assert hints == [[48, 0, 12, 45], [0, 24, 8, 0], [24, 0, 10, 17]], hints
        b = next(e for e in m["elements"] if e["gid"] == "axes_1")
        counts = layoutdemand.measure(m, [b], readouts=True, spacing=True)
        assert counts.spacing == {"axes_1": (0, 24, 8, 0)}
        out.append(hints)
    # 降级不得消耗路径轮廓的独立预算，也不能改变几何。
    with patch.object(pathgeom.TraceSpacing, "_measure", side_effect=ValueError):
        none, again, _ = measured(current)
        assert none == [None] * 3
        assert [e.get("geometry") for e in elements] == [e.get("geometry") for e in again]
    plt.close(f)
    return out


def comparisons():
    f, (a, b, c, d) = frame(4)
    # 交点不应把整组判为重叠。绝对差 |1-2x| 的下四分位数为 1/4。
    a.plot([0, 1], [0, 1], lw=1.0)
    a.plot([0, 1], [1, 0], lw=1.0)
    b.plot([0, 0.75], [0.2, 0.2], lw=0.9)
    b.plot([0.25, 1], [0.7, 0.7], lw=0.9)
    c.plot([0, 0.74], [0.2, 0.2], lw=0.9)
    c.plot([0.25, 1], [0.7, 0.7], lw=0.9)
    d.plot([0, 1], [0.4, 0.4], lw=0.7)
    d.plot([0, 1], [0.4001, 0.4001], lw=0.7)
    codes, _, _ = measured(state(f))
    assert codes == [[0, 16, 10, 8], [0, 8, 9, 0], None, [0, 64, 7, 0]], codes
    plt.close(f)


def amplitudes():
    # 八个完整周期，峰距与线宽相同。纵向总变差为 8 * 4 * 振幅。
    # 反向读取与重新采样不能把起伏较小的曲线判得更密。
    f, axes = frame(4)
    for ax, size, amp in zip(axes, (129, 513, 1025, 2049), (1/32, 1/32, 7/32, 7/32)):
        t = np.linspace(0, 1, size)
        if size in (513, 1025):
            t = t[::-1]
        ax.plot(t, 0.5 + amp * np.cos(16 * np.pi * t), lw=0.8)
    codes, _, _ = measured(state(f))
    assert codes == [[32, 0, 8, 8]] * 2 + [[32, 0, 8, 24]] * 2, codes
    plt.close(f)


def exclusions():
    names = ("dashed", "step", "marker", "hidden", "split", "loop", "outside", "custom",
             "clipped", "transform", "vertical", "too_wide", "straight", "gap", "missing",
             "transparent", "sketch", "effects")
    f, axes = frame(len(names))
    for name, axis in zip(names, axes):
        if name != "straight":
            axis.plot([0, 1], [0.8, 0.9])
        line, = axis.plot([0, 0.5, 1], [0.1, 0.2, 0.3])
        if name == "dashed":
            line.set_linestyle("--")
        elif name == "step":
            line.set_drawstyle("steps-mid")
        elif name == "marker":
            line.set_marker("o")
        elif name == "hidden":
            line.set_alpha(0)
        elif name == "split":
            line.set_data([0, 0.3, 0.5, 0.8, 1], [0, 0.4, np.nan, 0.1, 0.6])
        elif name == "loop":
            line.set_xdata([0, 0.9, 0.8])
        elif name == "outside":
            line.set_ydata([0.3, 1.2, 0.4])
        elif name == "custom":
            line.set_clip_path(Circle((.5, .5), .25, transform=axis.transAxes))
        elif name == "clipped":
            line.set_clip_box(Bbox.from_bounds(0, 0, 1, 1))
        elif name == "transform":
            line.set_transform(axis.transAxes)
        elif name == "vertical":
            line.set_xdata([0, 0, 1])
        elif name == "too_wide":
            line.set_linewidth(9)
        elif name == "gap":
            line.set_linestyle("none")
        elif name == "transparent":
            line.set_color((1, 0, 0, 0))
        elif name == "sketch":
            line.set_sketch_params(2)
        elif name == "effects":
            from matplotlib import patheffects
            line.set_path_effects([patheffects.withStroke(linewidth=5)])
        elif name == "missing":
            line.set_data([], [])
    codes, _, _ = measured(state(f))
    assert all(h is None for h in codes), list(zip(names, codes))
    plt.close(f)


def limits():
    f, axes = frame(8)
    # 第一轴系列数过多，跳过整轴。第七轴后预算所余五条，第八轴不能报半份事实。
    for ax, count in zip(axes, (20, 8, 8, 8, 8, 8, 3, 6)):
        for j in range(count):
            ax.plot([0, 1], [(j + 1) / 24] * 2)
    hints, elements, _ = measured(state(f))
    assert not hints[0] and all(hints[1:7]) and not hints[7], hints
    assert all(e.get("geometry") for e in elements)
    plt.close(f)

    f, (a, b, c) = frame(3)
    for ax, size, n in ((a, 16385, 1), (b, 16384, 4), (c, 10, 2)):
        for j in range(n):
            t = np.linspace(0, 1, size)
            ax.plot(t, 0.14 + j / 5 + 0.04 * np.sin(t * 16))
    small, elements, _ = measured(state(f))
    assert not small[0] and small[1] and not small[2], small
    assert all(e.get("geometry") for e in elements)
    plt.close(f)


result = stable()
amplitudes()
comparisons()
exclusions()
limits()
print(json.dumps(result))
"""


def test_worker_measures_all_and_only_the_supported_raw_paths():
    try:
        python = pool.find_worker_python()
    except pool.WorkerError:
        pytest.skip("worker with Matplotlib not installed")
    engine = Path(quicklayout.__file__).resolve().parent
    result = subprocess.run(
        [python, "-c", DRIVER, str(engine), str(engine.parents[1])],
        capture_output=True,
        encoding="utf-8",
        timeout=180,
    )
    assert result.returncode == 0, result.stderr[-2400:]
    hints = json.loads(result.stdout)
    assert len(hints) == 4 and all(frame == hints[0] for frame in hints)
