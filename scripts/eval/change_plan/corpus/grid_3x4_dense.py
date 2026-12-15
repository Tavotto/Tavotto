"""合成脚本：3×4 共 12 个子图，每张带标题 / 坐标轴标题 / 图例 / 图内文字——元素多到「逐个列出改动」写不下。"""

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

OUT = Path(__file__).resolve().parent


def main():
    plt.rcParams["font.family"] = "DejaVu Sans"
    x = np.linspace(0, 4 * np.pi, 80)
    fig, axs = plt.subplots(3, 4, figsize=(220 / 25.4, 150 / 25.4))
    for i, ax in enumerate(axs.flat):
        ax.plot(x, np.sin(x + i * 0.4), lw=1.2, label=f"run {i + 1}")
        ax.plot(x, np.cos(x + i * 0.4), lw=1.0, ls="--", label="ref")
        ax.set_title(f"Sample {i + 1}", fontsize=10)
        ax.set_xlabel("t (s)", fontsize=9)
        ax.set_ylabel("V (mV)", fontsize=9)
        ax.tick_params(labelsize=8)
        ax.legend(fontsize=7, loc="upper right")
        ax.text(0.05, 0.08, f"n = {i + 3}", transform=ax.transAxes, fontsize=8)
    fig.tight_layout(pad=0.6)
    fig.savefig(OUT / "grid_3x4_dense.pdf")


if __name__ == "__main__":
    main()
