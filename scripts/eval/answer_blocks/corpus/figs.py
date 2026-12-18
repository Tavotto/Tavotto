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


def main():
    bars()
    growth()
    heat()
    scatter()


if __name__ == "__main__":
    main()
