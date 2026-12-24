import sys

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

MM = 1 / 25.4


def bars():
    rng = np.random.default_rng(1)
    groups = ["WT", "ΔsigB", "ΔsigB+c"]
    data = [rng.normal(m, 0.9, 6) for m in (5.2, 3.1, 4.8)]
    fig, ax = plt.subplots(figsize=(120 * MM, 80 * MM))
    means = [d.mean() for d in data]
    sem = [d.std(ddof=1) / np.sqrt(6) for d in data]
    ax.bar(groups, means, yerr=sem, capsize=3, color=["#1f77b4", "#ff7f0e", "#2ca02c"])
    ax.set_ylabel("Survival (log CFU/mL)", fontsize=6)
    ax.tick_params(labelsize=6)
    ax.set_title("Survival after heat shock (n = 6)", fontsize=7)
    fig.savefig("Bars.pdf")


def growth():
    t = np.arange(0, 25, 2)
    fig, ax = plt.subplots(figsize=(100 * MM, 70 * MM))
    ax.plot(t, 10 * np.exp(0.75 * t), "-o", color="red", label="WT", ms=3)
    ax.plot(t, 10 * np.exp(0.55 * t), "-s", color="green", label="ΔrpoS", ms=3)
    ax.set_xlabel("Time (h)")
    ax.set_ylabel("Cells per mL")
    ax.legend(loc="upper right", fontsize=11, frameon=True)
    fig.savefig("Growth.pdf")


def heat():
    rng = np.random.default_rng(2)
    z = rng.normal(0, 1.2, (12, 8)).clip(-3, 3)
    fig, ax = plt.subplots(figsize=(90 * MM, 90 * MM))
    im = ax.imshow(z, cmap="jet", vmin=-3, vmax=3)
    ax.set_xticks(range(8), [f"S{i}" for i in range(1, 9)])
    ax.set_yticks(range(12), [f"gene{i}" for i in range(1, 13)])
    fig.colorbar(im, ax=ax, label="log2 fold change")
    fig.savefig("Heat.pdf")


def scatter():
    rng = np.random.default_rng(3)
    fig, ax = plt.subplots(figsize=(85 * MM, 65 * MM))
    names = [
        "Control treatment group",
        "Low dose treatment",
        "Medium dose treatment",
        "High dose treatment",
    ]
    for i, n in enumerate(names):
        ax.scatter(rng.normal(i, 0.1, 20), rng.normal(2 + i * 0.6, 0.4, 20), s=4, label=n)
    ax.set_xticks(range(4), names)
    ax.set_ylabel("Expression")
    ax.legend(fontsize=6)
    fig.savefig("Scatter.pdf")


def rel_legend():
    """对应关系：图例「Control」的示意线被单独改成了别的颜色；「低剂量」的误差棒用了「高剂量」的颜色。"""
    x = np.arange(1, 7)
    fig, ax = plt.subplots(figsize=(5, 3.4))
    ax.plot(x, 1.0 + 0.10 * x, "-o", color="#d62728", label="Control")
    ax.errorbar(
        x,
        1.6 + 0.22 * x,
        yerr=0.12,
        fmt="-s",
        color="#ff7f0e",
        ecolor="#2ca02c",
        capsize=3,
        label="Low dose",
    )
    ax.plot(x, 2.4 + 0.35 * x, "-^", color="#2ca02c", label="High dose")
    leg = ax.legend(loc="upper left")
    leg.get_lines()[0].set_color("#1f77b4")
    ax.set_xlabel("Time (d)")
    ax.set_ylabel("Relative expression")
    fig.savefig("RelLegend.pdf")


def rel_panels():
    """对应关系：两个子图里同名的「WT」颜色不同。"""
    x = np.linspace(0, 10, 12)
    fig, axs = plt.subplots(1, 2, figsize=(7, 3))
    for ax, wt, name in zip(axs, ("#0072B2", "#009E73"), ("Growth", "Survival"), strict=True):
        ax.plot(x, 1 + 0.3 * x, "-s", color=wt, label="WT")
        ax.plot(x, 1 + 0.18 * x, "-o", color="#CC79A7", label="KO")
        ax.set_title(name)
        ax.set_xlabel("Time (h)")
        ax.set_ylabel("OD600")
        ax.legend()
    fig.tight_layout()
    fig.savefig("RelPanels.pdf")


def rel_twin():
    """对应关系：右轴的标签与刻度着了左轴「温度」的颜色，右轴上的数据是「湿度」。"""
    x = np.arange(0, 24, 2)
    fig, ax = plt.subplots(figsize=(5, 3.2))
    ax.plot(x, 18 + 6 * np.sin(x / 24 * 2 * np.pi), color="#d62728", label="Temperature")
    ax.set_xlabel("Time (h)")
    ax.set_ylabel("Temperature (°C)", color="#d62728")
    bx = ax.twinx()
    bx.plot(x, 60 - 15 * np.sin(x / 24 * 2 * np.pi), color="#1f77b4", label="Humidity")
    bx.set_ylabel("Humidity (%)", color="#d62728")
    bx.tick_params(axis="y", labelcolor="#d62728")
    fig.savefig("RelTwin.pdf")


def main():
    bars()
    growth()
    heat()
    scatter()
    rel_legend()
    rel_panels()
    rel_twin()


if __name__ == "__main__":
    main()
