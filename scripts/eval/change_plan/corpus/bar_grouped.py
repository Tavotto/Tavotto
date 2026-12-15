"""合成脚本：分组柱状 + 误差棒 + 图例，各组颜色不同，开着网格。"""

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

OUT = Path(__file__).resolve().parent


def main():
    plt.rcParams["font.family"] = "DejaVu Sans"
    cats = ["Ctrl", "Low", "Mid", "High"]
    xs = np.arange(len(cats))
    fig, ax = plt.subplots(figsize=(100 / 25.4, 70 / 25.4))
    for i, (name, color) in enumerate(
        (("Drug A", "#4c72b0"), ("Drug B", "#dd8452"), ("Drug C", "#55a868"))
    ):
        vals = np.array([1.0, 2.0 + i, 3.0 + 0.5 * i, 4.0 - i * 0.3])
        ax.bar(xs + (i - 1) * 0.25, vals, 0.25, yerr=0.2 * vals, capsize=2, color=color, label=name)
    ax.set_xticks(xs, cats)
    ax.set_xlabel("Dose", fontsize=10)
    ax.set_ylabel("Response (a.u.)", fontsize=10)
    ax.set_title("Dose response", fontsize=12)
    ax.tick_params(labelsize=9)
    ax.grid(True, axis="y", alpha=0.5)
    ax.legend(fontsize=8, loc="upper left")
    fig.tight_layout(pad=0.6)
    fig.savefig(OUT / "bar_grouped.pdf")


if __name__ == "__main__":
    main()
