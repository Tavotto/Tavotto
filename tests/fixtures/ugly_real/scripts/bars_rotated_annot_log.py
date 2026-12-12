"""合成样例：分组柱 + 45° 斜放的彩色标注文字 + 对数 y 轴。"""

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
    fig, ax = plt.subplots(figsize=(5, 4))
    for k in range(4):
        ax.bar(np.arange(3) + (k - 1.5) * 0.18, d[:, k], 0.16, color=COLORS[k], label=labels[k])
    notes = ["", "CMP", "After Plasma treatment", "After Plasma treatment"]
    for k in range(1, 4):
        ax.text(
            1 + (k - 1.5) * 0.18,
            d[1, k] * 1.15,
            notes[k],
            rotation=45,
            color=COLORS[k],
            fontsize=11,
        )
    ax.set_yscale("log")
    ax.set_ylim(0.05, 8)
    ax.set_xticks(range(3), ["Initial", "Route-specific\nintermediate", "CMP 60 min"], fontsize=14)
    ax.set_ylabel(r"Surface roughness $R_a$ (nm)", fontsize=15, weight="bold")
    ax.set_xlabel("Process stage", fontsize=15, weight="bold")
    ax.legend(frameon=False, fontsize=11, loc="upper right")
    ax.tick_params(top=True, right=True)
    fig.tight_layout()
    fig.savefig(OUT / "bars_rotated_annot_log.pdf")


if __name__ == "__main__":
    main()
