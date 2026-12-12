"""主体事实 `palette_body`（ADR 0210 修订 2026-12-10，第二期）：小提琴的面 / 箱线的箱体是主体，伴随带不是。

真 worker 渲染 manifest。只写 `True`、缺席 = 不是主体，所以每个反例断言的是字段缺席；每个反例都配一个会报的对照。
`palette_unclaimed` 只数不是主体的数据型 `fill`。seaborn 的用例（`importorskip`）才能证明「真的 seaborn 画出来的也认得」。
"""

from __future__ import annotations

import pytest

from tavotto.engine import pool

try:
    WORKER_PY = pool.find_worker_python()
except pool.WorkerError:
    WORKER_PY = None

needs_worker = pytest.mark.skipif(
    WORKER_PY is None, reason="找不到装有 matplotlib 的解释器（TAVOTTO_WORKER_PYTHON）"
)

MPL_CASES = """\
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np


def violins(ax, colors):
    ys = np.linspace(-2, 2, 40)
    for i, color in enumerate(colors):
        half = 0.35 * np.exp(-(ys**2) / 2)
        ax.fill_betweenx(ys, i - half, i + half, facecolor=color, edgecolor="0.2")
        ax.plot([i, i], [-1.2, 1.2], lw=1.0, color="0.25")
        ax.plot([i, i], [-0.5, 0.5], lw=4.0, color="0.25")
        ax.plot([i], [0.0], marker="o", ms=4, color="0.25", mfc="white")


def main():
    fig, axs = plt.subplots(3, 4, figsize=(11, 7))
    a = axs.ravel()
    a[0].set_title("violin hue")  # 两种原色交替：4 个主体
    violins(a[0], ["#4c72b0", "#dd8452", "#4c72b0", "#dd8452"])
    a[1].set_title("boxplot")  # 箱体是 PathPatch，中位数线正好跨过箱宽
    a[1].boxplot([np.arange(10) + i for i in range(3)], patch_artist=True)
    t = np.linspace(0, 1, 30)
    a[2].set_title("band")  # 有名曲线 + 围着它的置信带：带不是主体
    a[2].plot(t, t, label="mean")
    a[2].fill_between(t, t - 0.1 * (1 + t), t + 0.1 * (1 + t), alpha=0.3)
    a[3].set_title("flat band")  # 围着一条常数均值线的变宽带：对称，但有线沿着对称轴
    a[3].plot(t, np.full_like(t, 0.5), label="mean")
    a[3].fill_between(t, 0.5 - 0.1 * (1 + t), 0.5 + 0.1 * (1 + t), alpha=0.3)
    a[4].set_title("uniform band")  # 等宽的色带：半宽不变，不是主体
    a[4].fill_between(t, 0.4, 0.6, alpha=0.3)
    a[5].set_title("area")  # 面积图：不关于任何常数线对称
    a[5].fill_between(t, 0, np.sin(3 * t) + 1.2, alpha=0.4)
    a[6].set_title("split")  # 半小提琴：一条边是直线，不对称
    ys = np.linspace(-2, 2, 40)
    h = 0.35 * np.exp(-(ys**2) / 2)
    a[6].fill_betweenx(ys, 0, -h)
    a[6].fill_betweenx(ys, 0, h)
    a[7].set_title("bar patch")  # 普通矩形 + 一条同宽的线：容器之外的单个矩形不是箱
    a[7].bar([0, 1, 2], [1, 2, 3])
    a[8].set_title("violinplot")  # matplotlib 的 violinplot：主体 + cbars / cmins / cmaxes / cmeans 四组伴随线
    a[8].violinplot([np.arange(20) + 3 * i for i in range(3)], showmeans=True)
    a[9].set_title("stray lines")  # 小提琴旁边自己画的参考线：线段中点不在任何一把的对称轴上，不是伴随线
    violins(a[9], ["#4c72b0", "#4c72b0"])
    a[9].vlines([0.5], -1, 1, color="#4c72b0")
    a[9].hlines([0.3], 0.2, 2.9, color="#4c72b0")
    fig.savefig("Fig.pdf")


if __name__ == "__main__":
    main()
"""

SNS_CASES = """\
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import seaborn as sns


def main():
    rng = np.random.default_rng(0)
    df = pd.DataFrame(
        {"g": np.repeat(list("abc"), 60), "h": np.tile(np.repeat(["x", "y"], 30), 3), "v": rng.normal(size=180)}
    )
    fig, axs = plt.subplots(2, 4, figsize=(14, 6))
    a = axs.ravel()
    sns.violinplot(data=df, x="g", y="v", ax=a[0])
    sns.violinplot(data=df, x="g", y="v", hue="h", ax=a[1])
    sns.violinplot(data=df, x="g", y="v", hue="h", split=True, ax=a[2])
    sns.boxplot(data=df, x="g", y="v", ax=a[3])
    sns.boxplot(data=df, x="g", y="v", hue="h", ax=a[4])
    t = np.arange(30)
    ln = pd.DataFrame({"t": np.tile(t, 5), "y": rng.normal(size=150) + np.tile(t, 5) * 0.1})
    sns.lineplot(data=ln, x="t", y="y", ax=a[5])
    sns.barplot(data=df, x="g", y="v", hue="h", ax=a[6])
    fig.savefig("Fig.pdf")


if __name__ == "__main__":
    main()
"""


def _manifest(tmp_path_factory, name, source):
    tmp = tmp_path_factory.mktemp(name)
    (tmp / "cases.py").write_text(source, encoding="utf-8")
    w = pool.one_shot("cases.py", str(tmp), "main")
    try:
        w.ensure_built()
        return w.override("Fig", [])["manifest"]
    finally:
        pool.discard(w)


@pytest.fixture(scope="module")
def mpl(tmp_path_factory):
    return _manifest(tmp_path_factory, "pbm", MPL_CASES)


@pytest.fixture(scope="module")
def sns_man(tmp_path_factory):
    pytest.importorskip("seaborn")
    return _manifest(tmp_path_factory, "pbs", SNS_CASES)


def _bodies(man, axes_i, role):
    pre = f"axes_{axes_i}."
    return [
        e.get("palette_body", False)
        for e in man["elements"]
        if e["gid"].startswith(pre) and e["role"] == role and ".legend" not in e["gid"]
    ]


@needs_worker
def test_violin_bodies_are_bodies(mpl):
    assert _bodies(mpl, 0, "fill") == [True] * 4


@needs_worker
def test_box_patches_are_bodies(mpl):
    assert _bodies(mpl, 1, "patch") == [True] * 3


@needs_worker
def test_confidence_bands_are_not_bodies(mpl):
    """反例：围着变化均值线的带、围着常数均值线的变宽带、等宽色带、面积图——全都不是主体。"""
    for i in (2, 3, 4, 5):
        assert _bodies(mpl, i, "fill") == [False], i


@needs_worker
def test_half_violins_are_not_bodies(mpl):
    assert _bodies(mpl, 6, "fill") == [False, False]


@needs_worker
def test_bars_are_never_bodies(mpl):
    assert not any(_bodies(mpl, 7, "patch"))


def _parts(man, axes_i):
    pre = f"axes_{axes_i}."
    return [
        e.get("palette_body_part", False)
        for e in man["elements"]
        if e["gid"].startswith(pre) and e["role"] == "linecoll"
    ]


@needs_worker
def test_matplotlib_violinplot_companion_line_collections_are_parts(mpl):
    assert _bodies(mpl, 8, "fill") == [True] * 3
    assert _parts(mpl, 8) == [True] * 4  # cbars / cmins / cmaxes / cmeans


@needs_worker
def test_stray_reference_lines_are_not_parts(mpl):
    assert _parts(mpl, 9) == [False, False]


@needs_worker
def test_field_is_only_ever_true(mpl):
    for e in mpl["elements"]:
        assert e.get("palette_body", True) is True


@needs_worker
def test_unclaimed_counts_only_non_bodies(mpl):
    # 带 ×1（axes 2）+ 常数线带（3）+ 等宽带（4）+ 面积（5）+ 半小提琴 ×2（6）= 6；小提琴与箱体不计
    assert mpl["palette_unclaimed"] == 6


@needs_worker
def test_real_seaborn_violins_and_boxes(sns_man):
    m = sns_man
    assert _bodies(m, 0, "fill") == [True] * 3
    assert _bodies(m, 1, "fill") == [True] * 6
    assert _bodies(m, 3, "patch") == [True] * 3
    assert _bodies(m, 4, "patch") == [True] * 6


@needs_worker
def test_real_seaborn_counterexamples(sns_man):
    m = sns_man
    assert _bodies(m, 2, "fill") == [False] * 6  # split 半小提琴
    assert _bodies(m, 5, "fill") == [False]  # lineplot 的置信带
    assert not any(_bodies(m, 6, "patch"))  # barplot 的柱（bar_series，不是主体）
    assert m["palette_unclaimed"] == 7  # split 6 + lineplot 带 1


LEGEND_CASES = """\
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np


def main():
    fig, axs = plt.subplots(1, 2, figsize=(8, 4))
    ys = np.linspace(-2, 2, 40)
    half = 0.35 * np.exp(-(ys**2) / 2)
    # 带显式 label 的小提琴主体（set_label）+ 图例
    for i, c in enumerate(["#4c72b0", "#dd8452"]):
        poly = axs[0].fill_betweenx(ys, i - half, i + half, facecolor=c, edgecolor="0.2")
        poly.set_label("Control" if i == 0 else "Treated")
        axs[0].plot([i, i], [-1.2, 1.2], lw=1.0, color="0.25")
    axs[0].legend()
    # 无名蓝色小提琴 + 同色的具名线：线的图例必须仍绑定那条线
    axs[1].fill_betweenx(ys, -half, half, facecolor="#4c72b0", edgecolor="0.2")
    axs[1].plot([0, 0], [-1.2, 1.2], lw=1.0, color="0.25")
    axs[1].plot([-1, 1], [0, 1], color="#4c72b0", label="Fit")
    axs[1].legend()
    fig.savefig("Fig.pdf")


if __name__ == "__main__":
    main()
"""


@pytest.fixture(scope="module")
def legend_man(tmp_path_factory):
    return _manifest(tmp_path_factory, "pbl", LEGEND_CASES)


@needs_worker
def test_labeled_bodies_stay_bodies_and_legend_entries_exist(legend_man):
    els = legend_man["elements"]
    bodies = [e for e in els if e["gid"].startswith("axes_0.") and e.get("palette_body")]
    assert len(bodies) == 2
    assert all(
        e.get("identity") for e in bodies
    )  # 带名主体有 identity：前端要靠 palette_body 而不是没有 identity 来认
    entries = [
        e
        for e in els
        if e["gid"].startswith("axes_0.") and e["role"] == "legend_text" and "legend_entry" in e
    ]
    assert len(entries) == 2


@needs_worker
def test_legend_entry_of_named_line_binds_to_the_line_not_the_body(legend_man):
    els = {e["gid"]: e for e in legend_man["elements"]}
    fit = next(
        e
        for e in els.values()
        if e["gid"].startswith("axes_1.") and e["role"] == "legend_text" and "legend_entry" in e
    )
    src = fit["legend_entry"].get("source_gid")
    assert src is not None and not els[src].get("palette_body", False)
