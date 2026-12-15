"""合成脚本：对数轴（半对数 + 双对数）、网格、图例，字号写死。"""

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

OUT = Path(__file__).resolve().parent


def main():
    plt.rcParams["font.family"] = "DejaVu Sans"
    x = np.logspace(0, 3, 40)
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(150 / 25.4, 65 / 25.4))
    ax1.semilogy(np.linspace(0, 10, 40), np.exp(np.linspace(0, 6, 40)), lw=1.5, label="exp")
    ax1.set_xlabel("Time (h)", fontsize=9)
    ax1.set_ylabel("Counts", fontsize=9)
    ax1.set_title("Growth", fontsize=11)
    ax1.grid(True, which="both", alpha=0.3)
    ax1.legend(fontsize=8)
    ax2.loglog(x, x**-1.5, lw=1.2, label="slope -1.5")
    ax2.loglog(x, 5 * x**-0.8, lw=2.0, label="slope -0.8")
    ax2.set_xlabel("Frequency (Hz)", fontsize=9)
    ax2.set_ylabel("Power", fontsize=9)
    ax2.set_title("Spectrum", fontsize=11)
    ax2.grid(True, alpha=0.3)
    ax2.legend(fontsize=8, loc="lower left")
    for a in (ax1, ax2):
        a.tick_params(labelsize=8)
    fig.tight_layout(pad=0.8)
    fig.savefig(OUT / "loglog_axes.pdf")


if __name__ == "__main__":
    main()
