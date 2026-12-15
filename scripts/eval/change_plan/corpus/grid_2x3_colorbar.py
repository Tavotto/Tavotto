"""合成脚本：2×3 子图，热图 + 色条、折线 + 图例、图内文字与标注，字号写死。"""

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

OUT = Path(__file__).resolve().parent


def main():
    plt.rcParams["font.family"] = "DejaVu Sans"
    rng = np.random.default_rng(1)
    x = np.linspace(0, 6, 60)
    fig, axs = plt.subplots(2, 3, figsize=(190 / 25.4, 110 / 25.4))
    for j in range(3):
        ax = axs[0, j]
        im = ax.imshow(rng.random((12, 12)) * (j + 1), cmap="viridis")
        ax.set_title(f"Map {j + 1}", fontsize=10)
        ax.set_xlabel("Column", fontsize=9)
        ax.set_ylabel("Row", fontsize=9)
        ax.tick_params(labelsize=8)
        cb = fig.colorbar(im, ax=ax, fraction=0.046, pad=0.04)
        cb.set_label("Intensity (a.u.)", fontsize=9)
        cb.ax.tick_params(labelsize=7)
    for j in range(3):
        ax = axs[1, j]
        ax.plot(x, np.sin(x + j), lw=1.4, label=f"phase {j}")
        ax.plot(x, 0.5 * np.cos(x + j), lw=1.0, ls="--", label="ref")
        ax.set_xlabel("t (s)", fontsize=9)
        ax.set_ylabel("Signal", fontsize=9)
        ax.set_title(f"Trace {j + 1}", fontsize=10)
        ax.tick_params(labelsize=8)
        ax.legend(fontsize=7, loc="upper right")
        ax.text(0.05, 0.08, "n = 12", transform=ax.transAxes, fontsize=8)
        ax.annotate(
            "peak",
            xy=(1.5, 1.0),
            xytext=(3, 1.25),
            fontsize=8,
            arrowprops=dict(arrowstyle="->", lw=0.8),
        )
    fig.tight_layout(pad=0.8)
    fig.savefig(OUT / "grid_2x3_colorbar.pdf")


if __name__ == "__main__":
    main()
