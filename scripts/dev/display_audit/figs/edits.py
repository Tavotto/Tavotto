"""改动排查用的代表图：每类元素一个，图例既有跟着本体的，也有代理的。"""

import matplotlib.pyplot as plt
from matplotlib.lines import Line2D


def main():
    fig, ax = plt.subplots(figsize=(6, 4))
    ax.plot([0, 1, 2], [0, 1, 2], color="#1f77b4", label="plain")
    ax.plot([0, 1, 2], [1, 2, 3], marker="o", ls="--", color="#d62728", label="marked")
    ax.plot([0, 1, 2], [2, 3, 4], marker="s", ls="none", mfc="none", mec="#2ca02c", label="hollow")
    ax.set_xlabel("x label")
    ax.set_title("title")
    ax.legend()
    fig, ax = plt.subplots(figsize=(6, 4))
    ax.scatter([0, 1, 2], [0, 1, 2], color="#9467bd", label="dots")
    ax.scatter(
        [0, 1, 2], [1, 2, 3], marker="D", c=["red", "green", "blue"], s=[20, 60, 120], label="multi"
    )
    ax.scatter([0, 1, 2], [2, 3, 4], marker="s", facecolors="none", edgecolors="g", label="open")
    ax.text(1, 1, "note")
    ax.legend()
    fig, ax = plt.subplots(figsize=(6, 4))
    ax.bar([0, 1, 2], [1, 2, 3], color="#8c564b", label="bars")
    ax.fill_between([0, 1, 2], [3, 4, 3], color="#e377c2", alpha=0.4, label="band")
    ax.errorbar([0, 1, 2], [4, 5, 4], yerr=0.3, fmt="o", capsize=3, label="err")
    ax.legend()
    fig, ax = plt.subplots(figsize=(6, 4))
    ax.stem([1, 2, 3], [1, 2, 3], markerfmt="D", label="stem")
    ax.plot([1, 2, 3], [2, 3, 4], marker="s", color="#1f77b4", label="curve")
    ax.legend(handles=[Line2D([], [], marker="^", ls="none", color="#d62728", label="proxy")])
