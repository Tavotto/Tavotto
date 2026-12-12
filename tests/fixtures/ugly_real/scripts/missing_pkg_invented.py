"""合成样例：脚本 import 了一个**虚构**的、哪里都装不上的包（`tavotto_ugly_labkit`）。

预期：运行失败 → 缺依赖卡片 / 修复入口出现；包名不是真实 PyPI 包，所以「一键安装」也找不到——用来看入口本身是否露出。
"""

import matplotlib

matplotlib.use("Agg")
from pathlib import Path

import matplotlib.pyplot as plt
import tavotto_ugly_labkit  # noqa: F401 — 故意缺失

OUT = Path(__file__).resolve().parent


def main():
    fig, ax = plt.subplots(figsize=(3, 2.4))
    ax.plot([0, 1, 2], [0, 1, 4])
    fig.savefig(OUT / "missing_pkg_invented.pdf")


if __name__ == "__main__":
    main()
