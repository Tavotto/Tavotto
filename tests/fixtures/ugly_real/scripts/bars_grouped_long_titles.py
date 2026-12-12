"""合成样例：分组柱 + 加粗的长坐标轴标题 + 两行刻度标签 + mathtext（O$_2$ plasma）。"""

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
    d = np.array([[1.62, 1.38, 1.6, 2.09], [1.56, 1.18, 1.58, 0.96], [0.98, 0.71, 0.184, 0.08]])
    labels = ["MP + CMP", "CMP only", r"O$_2$ plasma-CMP", r"Ar/O$_2$ plasma-CMP"]
    fig, ax = plt.subplots(figsize=(6, 4.2))
    for k in range(4):
        ax.bar(np.arange(3) + (k - 1.5) * 0.18, d[:, k], 0.16, color=COLORS[k], label=labels[k])
    ax.set_xticks(range(3), ["Initial", "Route-specific\nintermediate", "CMP 60 min"], fontsize=14)
    ax.set_ylabel(
        r"Surface roughness of the polished wafer $R_a$ measured by AFM (nm)",
        fontsize=15,
        weight="bold",
    )
    ax.set_xlabel("Process stage of the multi-step polishing route", fontsize=15, weight="bold")
    ax.legend(frameon=False, fontsize=13)
    ax.tick_params(top=True, right=True)
    fig.tight_layout()
    fig.savefig(OUT / "bars_grouped_long_titles.pdf")


if __name__ == "__main__":
    main()
