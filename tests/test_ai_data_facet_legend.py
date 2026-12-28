"""分格图的图例挪到坐标区上方时，停在格名（子图标题）之上。"""

from __future__ import annotations

import itertools
import sys
from pathlib import Path

import pytest

matplotlib = pytest.importorskip("matplotlib")  # 测试解释器可以没有科学栈（见 tests/conftest.py）
matplotlib.use("Agg")

import matplotlib.pyplot as plt  # noqa: E402

from tavotto.engine import ai_data_template as tpl  # noqa: E402

ENGINE = Path(__file__).resolve().parents[1] / "src" / "tavotto" / "engine"
sys.path.insert(0, str(ENGINE))  # 引擎模块按裸名互相导入

import legendmodel  # noqa: E402


@pytest.mark.parametrize("floor", [None, 6.0])
@pytest.mark.parametrize("entries", [5, 6])
def test_legend_above_stays_clear_of_panel_titles(entries, floor):
    fig, axes = plt.subplots(1, 2, figsize=(5.9, 4.5), sharey=True)
    for ax, title in zip(axes, ("WT", "mutant")):
        for x, y in itertools.product(range(12), range(12)):  # 铺满绘图区：图内哪里都放不下
            ax.plot(x, y, "o", color="k")
        ax.set_title(title)
    handles = [plt.Line2D([], [], label=f"compound number {i}") for i in range(entries)]
    axes[0].legend(handles=handles, frameon=False)
    fig.tight_layout()
    tpl.fit_fonts(fig, floor)
    fig.draw_without_rendering()
    legend = axes[0].get_legend().get_window_extent()
    assert legend.y0 >= axes[0].bbox.y1  # 确实走了「上方」这一档
    assert not any(legend.overlaps(ax.title.get_window_extent()) for ax in axes)
    assert legend.y1 <= fig.bbox.y1 + 1
    # 锚点仍是坐标区分数上的一个点：编辑器里图例位置照样能改
    anchor, reason = legendmodel.legend_anchor_state(axes[0].get_legend())
    assert reason is None and anchor[0] == 0.0 and anchor[1] > 1.0
    plt.close(fig)
