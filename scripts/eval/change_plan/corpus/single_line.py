"""合成脚本：单图，三条曲线 + 图例，字号全写死在调用里。"""

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

OUT = Path(__file__).resolve().parent


def main():
    plt.rcParams["font.family"] = "DejaVu Sans"
    x = np.linspace(0, 60, 40)
    fig, ax = plt.subplots(figsize=(90 / 25.4, 66 / 25.4))
    for k, lw in ((8, 1.0), (20, 1.6), (40, 2.2)):
        ax.plot(x, 1 - np.exp(-x / k), lw=lw, label=f"k = {k}")
    ax.set_xlabel("Time (min)", fontsize=10)
    ax.set_ylabel("Conversion (-)", fontsize=10)
    ax.set_title("Kinetics", fontsize=12)
    ax.tick_params(labelsize=9)
    ax.grid(True, alpha=0.4)
    ax.legend(fontsize=8, loc="lower right")
    fig.tight_layout(pad=0.6)
    fig.savefig(OUT / "single_line.pdf")


if __name__ == "__main__":
    main()
