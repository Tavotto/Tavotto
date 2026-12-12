"""合成样例：先画好并保存第一张图，再在第二张图上抛异常（脚本跑到一半失败）。

预期：第一张图的产物保留，错误卡片说清是哪一行；不把整个项目标成「坏了」。
"""

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

OUT = Path(__file__).resolve().parent


def main():
    fig, ax = plt.subplots(figsize=(3, 2.4))
    ax.plot([0, 1, 2], [1, 2, 3])
    fig.savefig(OUT / "fails_halfway_first.pdf")

    table = {"time": [0, 1, 2]}
    fig2, ax2 = plt.subplots(figsize=(3, 2.4))
    ax2.plot(table["time"], table["intensity"])  # KeyError：数据里没有这一列
    fig2.savefig(OUT / "fails_halfway_second.pdf")


if __name__ == "__main__":
    main()
