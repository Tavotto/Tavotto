"""合成样例：柱顶数值标注（加粗 + 单位）+ 黑色描边 + 两行刻度（含 mathtext）。"""

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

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
    v = [0.98, 0.71, 0.184, 0.08]
    fig, ax = plt.subplots(figsize=(5, 3.8))
    ax.bar(range(4), v, 0.6, color=COLORS, edgecolor="k")
    for i, x in enumerate(v):
        ax.text(i, x + 0.02, f"{x:g} nm", ha="center", fontsize=12, weight="bold")
    ax.set_xticks(
        range(4),
        ["MP +\nCMP", "CMP\nonly", r"O$_2$ plasma" + "\n+ CMP", r"Ar/O$_2$ plasma" + "\n+ CMP"],
        fontsize=12,
    )
    ax.set_ylabel(r"Surface roughness $R_a$ (nm)", fontsize=13, weight="bold")
    ax.set_xlabel("Polishing route", fontsize=13, weight="bold")
    fig.tight_layout()
    fig.savefig(OUT / "bars_value_labels_edge.pdf")


if __name__ == "__main__":
    main()
