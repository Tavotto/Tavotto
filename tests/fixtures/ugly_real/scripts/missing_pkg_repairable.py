"""合成样例：脚本依赖 `humanize`（体积很小的纯 Python 包，PyPI 上有，内置运行时没有）。

走查 W3 用它走**完整的修复**：缺包 → 点修复入口 → 装进隔离的数据目录 → 脚本重跑 → 出图。
需要联网；没有网时走查记「未执行」。
"""

from pathlib import Path

import humanize
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

OUT = Path(__file__).resolve().parent


def main():
    fig, ax = plt.subplots(figsize=(3.4, 2.6))
    ax.bar(["a", "b", "c"], [1_200, 34_000, 5_600_000])
    ax.set_yscale("log")
    ax.set_title(humanize.intword(5_600_000))
    fig.tight_layout()
    fig.savefig(OUT / "missing_pkg_repairable.pdf")


if __name__ == "__main__":
    main()
