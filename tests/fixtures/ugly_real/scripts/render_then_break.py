"""合成样例：本来能画出图；走查 W7 在图已经上画布之后，再改写下面的 TITLE 那一行，让下一次渲染失败。

先改成 `import termcolor`（体积很小的纯 Python 包，PyPI 上有、内置运行时没有）验缺包；再改成一行很长的报错验原因文案。
"""

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

OUT = Path(__file__).resolve().parent
TITLE = "Before"  # W7-MARK


def main():
    fig, ax = plt.subplots(figsize=(3.4, 2.6))
    ax.bar(["a", "b", "c"], [3, 5, 4])
    ax.set_title(TITLE)
    fig.tight_layout()
    fig.savefig(OUT / "render_then_break.pdf")


if __name__ == "__main__":
    main()
