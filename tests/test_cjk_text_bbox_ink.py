"""中文文字的选中框要罩住字（用户 1.0 beta 反馈：纵轴标题「背景」的蓝框比字窄）。

根因：matplotlib 排一行字时下行取 `max(这串字自己的, "lp" 的)`，`"lp"` 用正文脸（西文字体）；汉字落在回退脸上，
画的时候却按**这串字自己**的下行落笔——字比排版框整体偏出几个像素。纵排（旋转 90°）时就是字的一侧探出
框外、另一侧框里是空的。`manifest._cjk_glyph_overhang` 把框补成字画出来的范围。

判据的主语：**manifest 里该元素的 bbox** 对 **同一张图真实导出的 PNG 里这段字的墨迹范围**——两个独立的
尺子，不拿 matplotlib 的排版框当真值。本机没有任何中日韩字体（回退链空、汉字是方框）时 skip，
skip 不是绿：CI 上看到 skip 要去查 runner 装没装字体。
"""

from __future__ import annotations

import pymupdf
import pytest

from tavotto.engine import pool
from tests.test_cjk_figure_text import WORKER_PY, _installed_cjk_candidates

pytestmark = pytest.mark.skipif(
    WORKER_PY is None, reason="找不到装有 matplotlib 的解释器（TAVOTTO_WORKER_PYTHON）"
)

SCRIPT = """\
import matplotlib.pyplot as plt


def main():
    plt.rcParams.update({"font.family": ["Times New Roman", "Liberation Serif", "Nimbus Roman", "Tinos"], "axes.labelweight": "bold"})
    fig, ax = plt.subplots(figsize=(3.15, 2.36))
    ax.plot([0, 1], [0, 1])
    ax.set_xticks([])  # 窗口里只留这段字，刻度数字不混进墨迹
    ax.set_yticks([])
    ax.set_xlabel("横轴标题")
    ax.set_ylabel("背景")
    fig.tight_layout()
    fig.savefig("Fig.pdf")
"""

MATH_SCRIPT = SCRIPT.replace("横轴标题", "Surface roughness $R_a$ (nm)").replace(
    "背景", "Surface roughness $R_a$ (nm)"
)  # 英文公式轴标题（审阅网页反馈的第二个例子）：衬线粗体、纵排 90°、斜体下标

DPI = 300


def _ink_box(png, bbox):
    """PNG 里 bbox 外扩一圈的窗口内的墨迹范围（像素，左上原点）；窗口里不能有别的东西（刻度、轴线）。"""
    pix = pymupdf.Pixmap(str(png))  # 原始像素（经文档打开会按 PNG 的 pHYs 缩到 72 dpi）
    W, H = pix.width, pix.height
    pad = 8
    x0, y0 = max(0, int(bbox[0] * W) - pad), max(0, int(bbox[1] * H) - pad)
    x1, y1 = min(W, int((bbox[0] + bbox[2]) * W) + pad), min(H, int((bbox[1] + bbox[3]) * H) + pad)
    xs, ys = [], []
    n = pix.n
    for y in range(y0, y1):
        row = pix.samples[(y * W + x0) * n : (y * W + x1) * n]
        for i in range(0, len(row), n):
            if row[i] < 160:
                xs.append(x0 + i // n)
                ys.append(y)
    assert xs, "窗口里没有墨迹"
    return min(xs), min(ys), max(xs) + 1, max(ys) + 1, W, H


def _render(tmp_path_factory, script, need_cjk):
    if need_cjk and not _installed_cjk_candidates():
        pytest.skip("本机没有中日韩字体：汉字是方框，这条判据没有意义")
    figs = tmp_path_factory.mktemp("text-bbox")
    (figs / "fig.py").write_text(script, encoding="utf-8")
    w = pool.one_shot("fig.py", str(figs), "main")
    try:
        w.ensure_built()
        man = w.override("Fig", [])["manifest"]
        png = figs / "Fig.png"
        w.export("Fig", [], str(png), "png", dpi=DPI)
        yield man, png
    finally:
        pool.discard(w)


@pytest.fixture(scope="module")
def rendered(tmp_path_factory):
    yield from _render(tmp_path_factory, SCRIPT, True)


@pytest.fixture(scope="module")
def rendered_math(tmp_path_factory):
    yield from _render(tmp_path_factory, MATH_SCRIPT, False)


@pytest.mark.parametrize(("gid", "thickness"), [("axes_0.ylabel", "x"), ("axes_0.xlabel", "y")])
def test_cjk_label_box_covers_glyph_ink(rendered, gid, thickness):
    _check(*rendered, gid, thickness, slack=2.5)


@pytest.mark.parametrize(("gid", "thickness"), [("axes_0.ylabel", "x"), ("axes_0.xlabel", "y")])
def test_math_label_box_covers_glyph_ink(rendered_math, gid, thickness):
    # 公式的框是排版框本身（字下方留一段下行），空的那侧允许多留一些；判据是字不探出框外
    _check(*rendered_math, gid, thickness, slack=5.0)


def _check(man, png, gid, thickness, slack):
    bbox = next(e for e in man["elements"] if e["gid"] == gid)["bbox"]
    ix0, iy0, ix1, iy1, W, H = _ink_box(png, bbox)
    bx0, by0, bx1, by1 = bbox[0] * W, bbox[1] * H, (bbox[0] + bbox[2]) * W, (bbox[1] + bbox[3]) * H
    tol = 2.5  # 抗锯齿、取整、manifest 与导出分辨率不同的量化
    # 字不许探出框外（用户看到的就是这个：字的一侧露在蓝框外）
    assert ix0 >= bx0 - tol and ix1 <= bx1 + tol, (gid, "x", (ix0, ix1), (bx0, bx1))
    assert iy0 >= by0 - tol and iy1 <= by1 + tol, (gid, "y", (iy0, iy1), (by0, by1))
    # 字的「厚度」方向上框也不许比字大出一截（修之前是 5 px 的空侧）；沿阅读方向的字边距不在判据里
    lo, hi, b_lo, b_hi = (ix0, ix1, bx0, bx1) if thickness == "x" else (iy0, iy1, by0, by1)
    assert b_lo >= lo - slack and b_hi <= hi + slack, (gid, "slack", (lo, hi), (b_lo, b_hi))
