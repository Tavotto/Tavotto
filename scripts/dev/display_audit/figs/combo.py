"""组合图：标记形状 × 空心 / 实心 / 半填 × 来源（曲线 / 散点 / 误差棒 / 茎叶）× 图例来自本体或代理。"""

import matplotlib.pyplot as plt
from matplotlib.lines import Line2D

SHAPES = [
    "o",
    "s",
    "D",
    "d",
    "^",
    "v",
    "<",
    ">",
    "x",
    "+",
    "*",
    ".",
    "p",
    "h",
    "H",
    "8",
    "P",
    "X",
    "|",
    "_",
    (5, 1, 0),
]


def _fig(draw):
    fig, ax = plt.subplots(figsize=(7, 5))
    for i, m in enumerate(SHAPES):
        draw(ax, i, m)
    ax.set_ylim(-1, len(SHAPES) + 1)
    ax.legend(ncol=3, fontsize=6)


def main():
    _fig(
        lambda ax, i, m: ax.plot([0, 1], [i, i], marker=m, ms=9, color="#1f77b4", label=f"line {i}")
    )
    _fig(
        lambda ax, i, m: ax.plot(
            [0, 1], [i, i], marker=m, ms=9, mfc="none", mec="#d62728", label=f"hollow {i}"
        )
    )
    _fig(
        lambda ax, i, m: ax.plot(
            [0, 1],
            [i, i],
            marker=m,
            ms=9,
            mfc="white",
            mec="#d62728",
            ls="none",
            label=f"white {i}",
        )
    )
    _fig(
        lambda ax, i, m: ax.scatter(
            [0, 1], [i, i], marker=m, s=60, color="#2ca02c", label=f"scatter {i}"
        )
    )
    _fig(
        lambda ax, i, m: ax.scatter(
            [0, 1],
            [i, i],
            marker=m,
            s=60,
            facecolors="white" if m in ("x", "+", "|", "_") else "none",
            edgecolors="#2ca02c",
            label=f"open {i}",
        )
    )
    _fig(
        lambda ax, i, m: ax.errorbar(
            [0, 1],
            [i, i],
            yerr=0.3,
            fmt=m if isinstance(m, str) else "o",
            ms=9,
            capsize=2,
            label=f"err {i}",
        )
    )
    fig, ax = plt.subplots()
    for i, fs in enumerate(["full", "left", "right", "top", "bottom", "none"]):
        ax.plot([0, 1], [i, i], marker="o", ms=12, fillstyle=fs, label=fs)
    ax.legend()
    fig, ax = plt.subplots()
    for i, ls in enumerate(["-", "--", ":", "-.", (0, (5, 1)), "none"]):
        ax.plot([0, 1], [i, i], ls=ls, marker="s", color="#9467bd", label=f"ls {i}")
    ax.legend()
    fig, ax = plt.subplots()  # 代理图例：示意与曲线不同，图例卡要跟示意走
    ax.plot([0, 1], [0, 1], marker="s", color="#1f77b4", label="curve")
    ax.legend(handles=[Line2D([], [], marker="^", ls="none", color="#d62728", label="proxy")])
    fig, ax = plt.subplots()
    ax.stem([1, 2, 3], [1, 2, 3], markerfmt="D", label="stem")
    ax.hist([1, 1, 2, 3], histtype="step", color="#8c564b", label="step")
    ax.fill_between([1, 2, 3], [0, 1, 0], color="#e377c2", alpha=0.4, label="band")
    ax.legend()
