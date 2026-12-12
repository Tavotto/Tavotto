"""合成样例：matplotlib 默认的 PDF 字体类型（Type 3）+ mathtext——导出 PDF 里的字体应该被重画 / 转成 Type 42。"""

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

plt.rcParams["pdf.fonttype"] = 3


def main():
    x = np.linspace(0, 4, 50)
    fig, ax = plt.subplots(figsize=(3.4, 2.6))
    ax.plot(x, np.exp(-x), color=COLORS[1], label=r"$e^{-t/\tau}$")
    ax.plot(x, np.exp(-2 * x), color=COLORS[3], label=r"$e^{-2t/\tau}$")
    ax.set_xlabel(r"Time $t/\tau$ (a.u.)")
    ax.set_ylabel("Intensity (a.u.)")
    ax.legend(frameon=False)
    fig.tight_layout()
    fig.savefig(OUT / "fonts_type3.pdf")


if __name__ == "__main__":
    main()
