"""「新功能」卡（ADR 0254）里用的示例科研图：matplotlib 生成、作为静态资源随前端打包，用户机器上不跑任何脚本。

样式刷那张卡用三张：`brush-source.svg`（被吸取样式的图）、`brush-before.svg`（目标图，matplotlib 默认外观）、
`brush-after.svg`（同一份数据，换成源图的颜色、线宽、字体与坐标轴）。目标图两版只差样式，图幅与坐标范围相同，叠放时坐标框对得齐。
文字转成路径，不依赖本机字体；数据是固定的合成数据。

用法：python scripts/gen_feature_card_assets.py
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


if __name__ == "__main__":
    main()
