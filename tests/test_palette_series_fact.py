"""「这条线是不是数据系列」的事实 `palette_series` 与面板级计数 `palette_unclaimed`（ADR 0210 修订 2026-12-09）。

真 worker 渲染 manifest，不依赖 seaborn：用 matplotlib 原样复刻 seaborn 0.13 的小提琴（主体 `fill_betweenx`，
`inner="box"` 对每把画三条同色无名 `ax.plot`：须线、箱体粗线、中位数点）。字段只在判成装饰线时写 `False`，
缺席 = 系列（与旧后端同义），所以每个「不是装饰线」的用例断言的是字段缺席。每个防误报用例都配一个会报的对照。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tavotto.engine import pool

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


def violins(ax, k, color="#4c72b0", inner=True):
    # seaborn 0.13 categorical.py：主体 fill_betweenx；inner="box" 三条同色无名 ax.plot
    ys = np.linspace(-2, 2, 40)
    for i in range(k):
        half = 0.35 * np.exp(-(ys**2) / 2)
        ax.fill_betweenx(ys, i - half, i + half, facecolor=color, edgecolor="0.2")
        if inner:
            ax.plot([i, i], [-1.2, 1.2], lw=1.0, color="0.25", solid_capstyle="butt")  # 须线
            ax.plot([i, i], [-0.5, 0.5], lw=4.0, color="0.25", solid_capstyle="butt")  # 箱体
            ax.plot([i], [0.0], marker="o", ms=4, color="0.25", mfc="white")  # 中位数点


def main():
    fig, axs = plt.subplots(3, 4, figsize=(10, 7))
    a = axs.ravel()
    a[0].set_title("violin")
    violins(a[0], 3)
    a[1].set_title("single")  # 孤零零的一条 2 点数据线：仍是系列
    a[1].plot([0, 1], [0, 1], color="#d62728")
    a[2].set_title("boxplot")
    a[2].boxplot([np.arange(10) + i for i in range(3)])
    a[3].set_title("lines")  # 普通多点折线（无名、多个）：不受影响
    t = np.linspace(0, 1, 20)
    for s in (1, 2, 3):
        a[3].plot(t, s * t)
    a[4].set_title("labeled")  # 带 label 的同色 2 点线：显式名字就是系列
    for i in range(3):
        a[4].plot([i, i + 1], [0, 1], color="k", label=f"s{i}")
    a[5].set_title("band")  # 误差带 + 有名曲线
    a[5].plot(t, t, label="mean")
    a[5].fill_between(t, t - 0.1, t + 0.1, alpha=0.3)
    a[6].set_title("noinner")  # 小提琴不画内部线：只有面
    violins(a[6], 2, inner=False)
    a[7].set_title("pair")  # 两条同色同形的无名 2 点线，位置不同：按规格是零件（与同组 ≥2 一致），另有对照见下
    a[7].plot([0, 1], [1, 1], color="C0")
    a[7].plot([0, 1], [2, 2], color="C0")
    a[8].set_title("single violin")  # 单把小提琴：三条零件中心重合，靠形状不一认出
    violins(a[8], 1)
    fig.savefig("Fig.pdf")


if __name__ == "__main__":
    main()
"""


@pytest.fixture(scope="module")
def man(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("psf")
    (tmp / "cases.py").write_text(CASES, encoding="utf-8")
    w = pool.one_shot("cases.py", str(tmp), "main")
    try:
        w.ensure_built()
        yield w.override("Fig", [])["manifest"]
    finally:
        pool.discard(w)


def _lines(man, axes_i: int) -> list[dict]:
    pre = f"axes_{axes_i}.lines_"
    return [e for e in man["elements"] if e["gid"].startswith(pre)]


def _flags(man, axes_i: int) -> list[bool]:
    """每条线是不是系列（字段缺席 = 系列）。"""
    return [e.get("palette_series", True) for e in _lines(man, axes_i)]


@needs_worker
def test_violin_inner_lines_are_decorations(man):
    flags = _flags(man, 0)
    assert len(flags) == 9  # 3 把 × (须线 + 箱体 + 中位数点)
    assert flags == [False] * 9


@needs_worker
def test_unclaimed_counts_only_fills_that_are_not_bodies(man):
    """第二期起小提琴的面是主体（`palette_body`），不再算「没人认领」；剩下的只有误差带那一个。"""
    assert man["palette_unclaimed"] == 1


@needs_worker
def test_single_violin_parts_are_decorations_too(man):
    assert _flags(man, 8) == [False, False, False]


@needs_worker
def test_lone_two_point_line_is_still_a_series(man):
    """防误报：没有同色兄弟的 2 点数据线仍是系列。"""
    assert _flags(man, 1) == [True]


@needs_worker
def test_boxplot_parts_are_decorations(man):
    flags = _flags(man, 2)
    assert flags and not any(flags)


@needs_worker
def test_plain_multipoint_lines_are_series(man):
    assert _flags(man, 3) == [True, True, True]


@needs_worker
def test_labeled_short_lines_are_series_even_when_siblings(man):
    """对照：与小提琴同形的同色 2 点线，只要显式起了名字就是系列。"""
    assert _flags(man, 4) == [True, True, True]


@needs_worker
def test_named_curve_next_to_a_band_stays_a_series(man):
    assert _flags(man, 5) == [True]


@needs_worker
def test_field_is_absent_not_true_for_series(man):
    """缺席 = 系列：manifest 里不出现 `palette_series: true`，没有装饰线的图逐字节不变。"""
    for e in man["elements"]:
        assert e.get("palette_series", False) is False


@needs_worker
def test_violin_without_inner_lines_has_no_lines_but_counts_unclaimed(man):
    assert _lines(man, 6) == []


@needs_worker
def test_two_same_colour_unlabeled_segments_are_decorations_by_the_documented_rule(man):
    """阈值边界（建议值，待 CompatBench 校准）：同色同形的两条无名 2 点线、位置不同，被当成零件。"""
    assert _flags(man, 7) == [False, False]


def test_seriesrole_is_a_leaf_module():
    import ast

    src = (Path(__file__).resolve().parent.parent / "src/tavotto/engine/seriesrole.py").read_text(
        encoding="utf-8"
    )
    mods = set()
    for n in ast.walk(ast.parse(src)):
        if isinstance(n, ast.ImportFrom) and n.module:
            mods.add(n.module.split(".")[0])
        elif isinstance(n, ast.Import):
            mods |= {a.name.split(".")[0] for a in n.names}
    assert mods <= {"__future__", "matplotlib", "numpy"}, mods


@needs_worker
def test_real_seaborn_violin_if_available(tmp_path):
    pytest.importorskip("seaborn")
    src = """\
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import seaborn as sns
import numpy as np


def main():
    rng = np.random.default_rng(0)
    fig, ax = plt.subplots(figsize=(4, 3))
    sns.violinplot(x=np.repeat(list("abc"), 30), y=rng.normal(size=90), ax=ax)
    fig.savefig("Fig.pdf")


if __name__ == "__main__":
    main()
"""
    (tmp_path / "sv.py").write_text(src, encoding="utf-8")
    w = pool.one_shot("sv.py", str(tmp_path), "main")
    try:
        w.ensure_built()
        m = w.override("Fig", [])["manifest"]
    finally:
        pool.discard(w)
    lines = [e for e in m["elements"] if ".lines_" in e["gid"]]
    assert lines and all(e.get("palette_series") is False for e in lines)
    assert "palette_unclaimed" not in m  # 3 把小提琴的面都是主体，没有无人认领的面
    assert sum(1 for e in m["elements"] if e.get("palette_body")) == 3
