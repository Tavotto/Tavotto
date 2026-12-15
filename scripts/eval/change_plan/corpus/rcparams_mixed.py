"""合成脚本：rcParams 设了默认字号，同时部分文字又写死字号（两种来源混合）。"""

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

OUT = Path(__file__).resolve().parent


def main():
    plt.rcParams.update(
        {
            "font.family": "DejaVu Sans",
            "font.size": 9,
            "axes.labelsize": 10,
            "axes.titlesize": 12,
            "xtick.labelsize": 8,
            "ytick.labelsize": 8,
            "legend.fontsize": 8,
        }
    )
    x = np.linspace(0, 5, 50)
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(150 / 25.4, 65 / 25.4))
    ax1.plot(x, x**2, label="quad")
    ax1.plot(x, x**1.5, label="pow")
    ax1.set_xlabel("Input")
    ax1.set_ylabel("Output")
    ax1.set_title("Response")
    ax1.legend()
    ax2.plot(x, np.exp(-x), color="C3", label="decay")
    ax2.set_xlabel("Input", fontsize=11)
    ax2.set_ylabel("Residual", fontsize=11)
    ax2.set_title("Decay", fontsize=13)
    ax2.tick_params(labelsize=9)
    ax2.legend(fontsize=9)
    ax2.text(2.5, 0.6, "t$_{1/2}$ = 0.69", fontsize=10)
    fig.tight_layout(pad=0.8)
    fig.savefig(OUT / "rcparams_mixed.pdf")


if __name__ == "__main__":
    main()
