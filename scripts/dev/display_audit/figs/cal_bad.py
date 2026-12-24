"""校准图：每一类要查的情形各有一个代表。比对时先把它的界面取样改坏，看工具报不报（`compare.spoiled`）。"""

import matplotlib.pyplot as plt


def main():
    fig, ax = plt.subplots(figsize=(6, 4))
    ax.plot([0, 1, 2], [0, 1, 2], marker="*", ms=10, label="star")
    ax.plot([0, 1, 2], [1, 2, 3], marker="o", mfc="none", mec="red", ms=10, label="hollow")
    ax.plot([0, 1, 2], [2, 3, 4], ls="none", marker="o", label="noline")
    ax.scatter([0, 1], [6, 7], marker="s", facecolors="none", edgecolors="g", label="hollowsq")
    ax.scatter([0, 1], [7, 8], marker="X", label="bigx")
    ax.scatter([0, 1, 2], [5, 6, 7], c=["red", "green", "blue"], s=[10, 100, 400], label="multi")
    ax.set_xlabel("missing first", fontfamily=["NoSuchFontXYZ", "DejaVu Serif"])
    ax.set_xticks([0, 1, 2], ["a", "b", "c"])
    ax.get_xticklabels()[0].set_fontfamily("DejaVu Serif")
    ax.legend()
    fig2, a2 = plt.subplots()
    bars = a2.bar([0, 1, 2], [1, 2, 3], label="bars")
    bars[1].set_alpha(0.2)
    bars[2].set_visible(False)
    bars[1].set_linewidth(3)
    a2.plot([0, 1], [0, 1], alpha=0.3, marker="s", label="faint")
