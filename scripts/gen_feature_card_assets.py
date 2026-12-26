"""「新功能」卡（ADR 0254）里用的示例科研图：matplotlib 生成、作为静态资源随前端打包，用户机器上不跑任何脚本。

样式刷那张卡用三张：`brush-source.svg`（被吸取样式的图）、`brush-before.svg`（目标图，matplotlib 默认外观）、
`brush-after.svg`（同一份数据，换成源图的颜色、线宽、字体与坐标轴）。目标图两版只差样式，图幅与坐标范围相同，叠放时坐标框对得齐。
「打开 Origin 图」用两张（`origin-before.svg` / `origin-after.svg`，Origin 常见外观，后一张只改了一条曲线的颜色与线宽），
「回答能直接上手」用六张（`answer-5 / 6.5 / 7.svg` 同一张图的三档字号，`answer-a / b / c.svg` 7 pt 下的三套配色）。
文字转成路径，不依赖本机字体；数据是固定的合成数据。

图库那一页的「换成我的数据」（`gallery-mine.webp`）走产品自己的出图链路，要能 import tavotto：加 `--mine` 才重画。

用法：python scripts/gen_feature_card_assets.py [--mine]
"""

from __future__ import annotations

import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

# Windows 上输出被重定向时会退回系统区域编码，中文会丢或炸：两条流都钉成 UTF-8（同 scripts/build_frontend.py）
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

OUT = Path(__file__).resolve().parent.parent / "web/src/components/hints/featureCards"
SIZE = (2.6, 1.95)
AXES = (0.17, 0.2, 0.78, 0.72)

PLAIN = {"font.family": "DejaVu Sans", "font.size": 7.5, "lines.linewidth": 1.2}
STYLED = {
    "font.family": ["Arial", "Helvetica", "DejaVu Sans"],
    "font.size": 7.5,
    "lines.linewidth": 2.0,
    "axes.linewidth": 0.8,
    "xtick.direction": "in",
    "ytick.direction": "in",
}
PLAIN_COLORS = ("#1f77b4", "#ff7f0e", "#2ca02c")
STYLED_COLORS = ("#1f5a62", "#d5795a", "#dcae5c")


def _figure(name: str, series, labels, xlabel: str, ylabel: str, ylim, styled: bool) -> None:
    base = {
        "svg.fonttype": "path",
        "svg.hashsalt": "tavotto-feature-card",
        "figure.facecolor": "white",
    }
    with plt.rc_context({**base, **(STYLED if styled else PLAIN)}):
        fig = plt.figure(figsize=SIZE)
        ax = fig.add_axes(AXES)
        for (x, y), label, color in zip(series, labels, STYLED_COLORS if styled else PLAIN_COLORS):
            ax.plot(x, y, color=color, label=label)
        ax.set(xlabel=xlabel, ylabel=ylabel, xlim=(0, 10), ylim=ylim, xticks=range(0, 11, 2))
        ax.legend(
            frameon=not styled, loc="upper left", handlelength=1.4, borderpad=0.3, labelspacing=0.3
        )
        fig.savefig(OUT / f"{name}.svg", metadata={"Date": None, "Creator": None})
        plt.close(fig)


BASE = {
    "svg.fonttype": "path",
    "svg.hashsalt": "tavotto-feature-card",
    "figure.facecolor": "white",
    "font.family": ["Arial", "Helvetica", "DejaVu Sans"],
}
ORIGIN_COLORS = ("#000000", "#ff0000", "#0000ff")
ANSWER_COLORS = (
    ("#1f77b4", "#ff7f0e", "#2ca02c", "#d62728"),
    ("#264653", "#2a9d8f", "#e9c46a", "#e76f51"),
    ("#3b4992", "#7a7fb8", "#b3a6cf", "#e2a6b5"),
    ("#4d4d4d", "#7f9c96", "#c2a878", "#a65f4e"),
)


def _save(fig, name: str) -> None:
    fig.savefig(OUT / f"{name}.svg", metadata={"Date": None, "Creator": None})
    plt.close(fig)


def _origin(name: str, edited: bool) -> None:
    x = np.linspace(0, 100, 11)
    curves = [80 * (1 - np.exp(-x / t)) * k + 6 for t, k in ((18, 1.0), (30, 0.8), (46, 0.6))]
    with plt.rc_context({**BASE, "font.size": 8, "axes.linewidth": 1.1}):
        fig = plt.figure(figsize=(2.88, 1.92))
        ax = fig.add_axes((0.18, 0.2, 0.78, 0.74))
        for i, (y, color, mark) in enumerate(zip(curves, ORIGIN_COLORS, "so^")):
            hit = edited and i == 1
            ax.plot(
                x, y, marker=mark, ms=4.4 if hit else 3.4, lw=2.2 if hit else 1.1,
                color="#e07a3f" if hit else color, label=f"Sample {'ABC'[i]}",
            )  # fmt: skip
        ax.set(xlabel="Time (min)", ylabel="Conversion (%)", xlim=(-3, 103), ylim=(0, 100))
        ax.tick_params(direction="out", length=3.5, width=1.1)
        ax.minorticks_on()
        ax.tick_params(which="minor", length=2, width=0.8)
        ax.legend(frameon=False, loc="lower right", fontsize=7, borderpad=0.1, labelspacing=0.25)
        _save(fig, name)


def _answer(name: str, colors, pt: float) -> None:
    groups = ("pH 5", "pH 6", "pH 7", "pH 8")
    values = ((42, 55, 63, 48), (35, 47, 71, 60), (22, 39, 58, 66), (15, 24, 37, 44))
    with plt.rc_context({**BASE, "font.size": pt, "axes.linewidth": 0.8}):
        fig = plt.figure(figsize=(2.4, 1.98))
        ax = fig.add_axes((0.17, 0.13, 0.8, 0.82))
        for i, (row, color) in enumerate(zip(values, colors)):
            ax.bar(np.arange(4) + (i - 1.5) * 0.2, row, 0.18, color=color, label=f"C{i + 1}")
        ax.set(
            xticks=range(4),
            xticklabels=groups,
            ylim=(0, 90),
            yticks=range(0, 81, 20),
            ylabel="Yield (%)",
        )
        ax.legend(
            ncol=4, frameon=False, loc="upper center", handlelength=0.9,
            handletextpad=0.35, columnspacing=0.9, borderpad=0.1,
        )  # fmt: skip
        ax.spines[["top", "right"]].set_visible(False)
        _save(fig, name)


def _gallery_mine() -> None:
    """图库里「分组随时间变化」那张换上另一份数据；与 `gen_chart_gallery` 同一条链路。"""
    import math
    import os
    import random
    import tempfile

    import gen_chart_gallery as gallery

    rnd = random.Random(21)
    rows = [
        (day, group, rep, round(60 + top * (math.exp(day / 9) - 1) + rnd.gauss(0, 9 + day), 1))
        for group, top in (("Vehicle", 58), ("Drug A", 27), ("Drug A + B", 9))
        for day in range(0, 22, 3)
        for rep in range(1, 6)
    ]
    head = ["Day", "Group", "Mouse", "Tumor volume (mm³)"]
    gallery.ITEMS = [("gallery-mine", "trend", "line_band", head, rows)]
    gallery.OUT = OUT
    sys.path.insert(0, str(gallery.ROOT / "src"))
    with tempfile.TemporaryDirectory() as tmp:
        os.environ.setdefault("TAVOTTO_DATA_DIR", tmp)
        os.environ.setdefault("TAVOTTO_CONFIG_DIR", tmp)
        problems = gallery.render(write_images=True)
    if problems:
        raise SystemExit("\n".join(problems))


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    x = np.linspace(0, 10, 60)
    source = [(x, a / (1 + np.exp(-(x - c) / 1.1))) for a, c in ((88, 3.6), (64, 5.0), (40, 6.4))]
    target = [
        (x, h * np.exp(-((x - c) ** 2) / (2 * w**2)) + 4)
        for h, c, w in ((58, 4.6, 1.0), (40, 6.0, 1.2), (24, 7.4, 1.3))
    ]
    _figure("brush-source", source, ("A", "B", "C"), "Time (h)", "Yield (%)", (0, 110), True)
    for name, styled in (("brush-before", False), ("brush-after", True)):
        _figure(
            name,
            target,
            ("20 °C", "40 °C", "60 °C"),
            "Retention time (min)",
            "Signal (mAU)",
            (0, 80),
            styled,
        )
    _origin("origin-before", False)
    _origin("origin-after", True)
    for pt in (5, 6.5, 7):
        _answer(f"answer-{pt}", ANSWER_COLORS[0], pt)
    for key, colors in zip("abc", ANSWER_COLORS[1:]):
        _answer(f"answer-{key}", colors, 7)
    if "--mine" in sys.argv[1:]:
        _gallery_mine()


if __name__ == "__main__":
    main()
