"""合成脚本：2×2 子图（折线、柱、散点、直方），字号分散在各处，带面板字母。"""

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

OUT = Path(__file__).resolve().parent


def main():
    plt.rcParams["font.family"] = "DejaVu Sans"
    rng = np.random.default_rng(0)
    x = np.linspace(0, 10, 50)
    fig, axs = plt.subplots(2, 2, figsize=(150 / 25.4, 110 / 25.4))
    ax = axs[0, 0]
    ax.plot(x, np.sin(x), lw=1.2, label="sin")
    ax.plot(x, np.cos(x), lw=1.8, label="cos")
    ax.set_xlabel("Phase (rad)", fontsize=9)
    ax.set_ylabel("Amplitude", fontsize=9)
    ax.set_title("Waves", fontsize=11)
    ax.legend(fontsize=8)
    ax = axs[0, 1]
    ax.bar(["A", "B", "C"], [3, 5, 2], color="#4c72b0")
    ax.set_xlabel("Group", fontsize=9)
    ax.set_ylabel("Count", fontsize=9)
    ax.set_title("Counts", fontsize=11)
    ax = axs[1, 0]
    ax.scatter(rng.normal(size=40), rng.normal(size=40), s=10, label="pts")
    ax.set_xlabel("x", fontsize=9)
    ax.set_ylabel("y", fontsize=9)
    ax.set_title("Scatter", fontsize=11)
    ax.legend(fontsize=8, loc="upper left")
    ax = axs[1, 1]
    ax.hist(rng.normal(size=200), bins=12, color="#dd8452")
    ax.set_xlabel("Value", fontsize=9)
    ax.set_ylabel("Frequency", fontsize=9)
    ax.set_title("Histogram", fontsize=11)
    for a, tag in zip(axs.flat, "abcd"):
        a.tick_params(labelsize=8)
        a.text(-0.2, 1.08, f"({tag})", transform=a.transAxes, fontsize=12, fontweight="bold")
    fig.tight_layout(pad=0.8)
    fig.savefig(OUT / "grid_2x2.pdf")


if __name__ == "__main__":
    main()
