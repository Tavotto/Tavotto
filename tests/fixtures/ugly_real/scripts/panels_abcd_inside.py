"""合成样例：四个子图，每个子图里已经**自己画好**了 (a)–(d) 标签（粗体，左上角，ax.text）。

「子图标签已在图内画好」的图被 Tavotto 排版加字母 / 改配色时，这几个字不该跟着变色。
"""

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
    rng = np.random.default_rng(7)
    x = np.linspace(0, 10, 60)
    fig, axes = plt.subplots(2, 2, figsize=(6.4, 5))
    for k, ax in enumerate(axes.flat):
        ax.plot(
            x, np.sin(x / (k + 1)) + 0.05 * rng.standard_normal(x.size), color=COLORS[k], lw=1.2
        )
        ax.text(
            0.04,
            0.9,
            "(" + "abcd"[k] + ")",
            transform=ax.transAxes,
            fontsize=14,
            weight="bold",
            color="k",
        )
        ax.set_xlabel("Time (s)")
        ax.set_ylabel("Signal (a.u.)")
    fig.tight_layout()
    fig.savefig(OUT / "panels_abcd_inside.pdf")


if __name__ == "__main__":
    main()
