"""合成样例：脚本依赖 scipy。内置运行时带 scipy，用户自己的解释器可能没有——只有在没装 scipy 的解释器上才会缺依赖。"""

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from scipy.optimize import curve_fit

OUT = Path(__file__).resolve().parent


def main():
    x = np.linspace(0, 5, 30)
    y = 2.0 * np.exp(-0.8 * x) + 0.02 * np.sin(7 * x)
    (a, k), _ = curve_fit(lambda t, a, k: a * np.exp(-k * t), x, y)
    fig, ax = plt.subplots(figsize=(3.4, 2.6))
    ax.plot(x, y, "o", ms=3)
    ax.plot(x, a * np.exp(-k * x))
    fig.savefig(OUT / "missing_pkg_scipy.pdf")


if __name__ == "__main__":
    main()
