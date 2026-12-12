"""合成样例：100% 堆叠柱 + 柱内数值标注 + 图内 4 列图例（论文里最常见的「拥挤」柱状图）。

全部数据为手编，不来自任何用户文件。
"""

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

OUT = Path(__file__).resolve().parent
plt.rcParams.update(
    {
        "font.family": "serif",
        "font.serif": ["Times New Roman", "DejaVu Serif"],
        "mathtext.fontset": "stix",
        "xtick.direction": "in",
        "ytick.direction": "in",
    }
)
COLORS = ["#888888", "#0b6bb0", "#0a9444", "#a51c5b"]


def main():
    names = ["Initial", r"O$_2$", "3:7", "1:1", "7:3", "Ar"]
    a = np.array([99.3, 79.5, 70.5, 80.8, 74.1, 79.7])
    b = np.array([0, 4.7, 10.3, 13.3, 10.1, 11.6])
    c = 100 - a - b
    fig, ax = plt.subplots(figsize=(7.5, 3.6))
    bottom = np.zeros(len(names))
    for v, col, label in ((a, COLORS[0], "C-C"), (b, COLORS[3], "C=C"), (c, COLORS[1], "C–O")):
        ax.bar(names, v, 0.65, bottom=bottom, color=col, label=label)
        for i, x in enumerate(v):
            if x > 6:
                ax.text(
                    i,
                    bottom[i] + x / 2,
                    f"{x:.1f}",
                    ha="center",
                    va="center",
                    color="w",
                    fontsize=9,
                )
        bottom = bottom + v
    ax.set_ylim(0, 115)
    ax.legend(ncol=4, frameon=False, loc="upper center", fontsize=10)
    ax.set_ylabel("C 1s component fraction (%)", fontsize=12, weight="bold")
    fig.tight_layout()
    fig.savefig(OUT / "bars_stacked_pct.pdf")


if __name__ == "__main__":
    main()
