"""正常对照：每个属性都统一、都有名字，一条都不许报。"""

import matplotlib.pyplot as plt


def main():
    fig, ax = plt.subplots(figsize=(6, 4))
    ax.plot([0, 1, 2], [0, 1, 2], marker="o", color="#1f77b4", label="a")
    ax.plot([0, 1, 2], [1, 2, 3], ls="--", color="#d62728", label="b")
    ax.plot([0, 1, 2], [2, 3, 4], marker="o", color="#2ca02c", label="c")
    ax.bar([0, 1, 2], [1, 1, 1], color="#9467bd", label="bars")
    ax.set_xlabel("x label")
    ax.set_title("plain title")
    ax.legend()
