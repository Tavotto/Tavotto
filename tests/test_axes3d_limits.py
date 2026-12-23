"""三维子图（role `axes3d`）的 X / Y / Z 数据范围（xlim / ylim / zlim）。

用户反馈「三维坐标系的图无法调整坐标轴范围」：2D 的范围卡一直有，3D 的 manifest 却不发 lim。合同：

* manifest 给 `xlim` / `ylim` / `zlim`（分组「数据范围」，原数据单位），**不发** scale / invert（3D 里语义不同）；
* 改一次再撤销 → 范围与元素 bbox 与基线逐位相同（`get_[xyz]lim` 回灌的是「自动缩放」这个**模式**，不是一对数字，
  见 `overrides._get_axes_lim`）；
* 热态 == 全新 worker 重放：A → B 的热会话与「只有 B」的全新重放范围、bbox 相同；
* 脚本自己翻转过的轴（`invert_xaxis`），改范围后方向保持；
* 改范围不动视角 / 盒子比例。

本进程不 import matplotlib：worker 经 `pool.one_shot()` 起在科学栈解释器里。
"""

from __future__ import annotations

import pytest

from tavotto.engine import pool

try:
    WORKER_PY = pool.find_worker_python()
except pool.WorkerError:
    WORKER_PY = None

pytestmark = pytest.mark.skipif(
    WORKER_PY is None, reason="找不到装有 matplotlib 的解释器（TAVOTTO_WORKER_PYTHON）"
)

SCRIPT_NAME = "lim3d.py"
SCRIPT = """\
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np


def main():
    t = np.linspace(0, 4, 40)
    # 自动缩放的 3D 轴
    fig = plt.figure(figsize=(4, 3.4))
    ax = fig.add_subplot(projection="3d")
    ax.plot(t, t * 2, t ** 2)
    fig.savefig("Auto3D.pdf")

    # 脚本自己翻转了 X、显式设了 Z 范围
    fig = plt.figure(figsize=(4, 3.4))
    ax = fig.add_subplot(projection="3d")
    ax.plot(t, t * 2, t ** 2)
    ax.invert_xaxis()
    ax.set_zlim(-5, 30)
    fig.savefig("Flip3D.pdf")
"""

AX = "axes_0"
PROPS = ("xlim", "ylim", "zlim")


@pytest.fixture(scope="module")
def figs(tmp_path_factory):
    d = tmp_path_factory.mktemp("lim3d")
    (d / SCRIPT_NAME).write_text(SCRIPT, encoding="utf-8")
    return d


@pytest.fixture(scope="module")
def hot(figs):
    w = pool.one_shot(SCRIPT_NAME, str(figs), "main")
    w.ensure_built()
    try:
        yield w
    finally:
        pool.discard(w)


def _man(worker, stem, patches=()):
    resp = worker.override(stem, list(patches))
    assert not (resp.get("warnings") or []), resp["warnings"]
    return {e["gid"]: e for e in resp["manifest"]["elements"]}


def _field(el, prop):
    return next((f for f in el["editable"] if f["prop"] == prop), None)


def _lim(man, prop):
    return _field(man[AX], prop)["value"]


def _boxes(man):
    return {g: e.get("bbox") for g, e in man.items()}


def _fresh(figs, stem, patches):
    w = pool.one_shot(SCRIPT_NAME, str(figs), "main")
    try:
        w.ensure_built()
        return _man(w, stem, patches)
    finally:
        pool.discard(w)


def test_manifest_offers_the_three_ranges_and_no_scale_or_invert(hot):
    man = _man(hot, "Auto3D")
    assert man[AX]["role"] == "axes3d"
    for prop in PROPS:
        f = _field(man[AX], prop)
        assert f is not None, prop
        assert f["type"] == "pair" and f["group"] == "数据范围"
        lo, hi = f["value"]
        assert lo < hi
    # 数据范围 [0, 4] / [0, 8] / [0, 16] 加了边距：端点落在数据外侧一点
    assert _lim(man, "zlim")[0] < 0 and _lim(man, "zlim")[1] > 16
    for prop in ("xscale", "yscale", "zscale", "invert_x", "invert_y", "invert_z"):
        assert _field(man[AX], prop) is None, prop


@pytest.mark.parametrize("prop", PROPS)
def test_a_range_edit_lands_and_leaves_the_view_alone(hot, prop):
    base = _man(hot, "Auto3D")
    lo, hi = _lim(base, prop)
    want = [lo - 1.5, hi + 2.5]
    got = _man(hot, "Auto3D", [{"gid": AX, "prop": prop, "value": want}])
    assert _lim(got, prop) == pytest.approx(want, abs=1e-9)
    for other in set(PROPS) - {prop}:
        assert _lim(got, other) == pytest.approx(_lim(base, other), abs=1e-12), other
    for view in ("elev", "azim", "roll", "proj_type"):
        assert _field(got[AX], view)["value"] == _field(base[AX], view)["value"], view
    _man(hot, "Auto3D")


@pytest.mark.parametrize("stem", ["Auto3D", "Flip3D"])
@pytest.mark.parametrize("prop", PROPS)
def test_undoing_a_range_edit_restores_the_scripts_own_range(hot, stem, prop):
    base = _man(hot, stem)
    lo, hi = _lim(base, prop)
    d = abs(hi - lo) * 0.25
    _man(hot, stem, [{"gid": AX, "prop": prop, "value": [min(lo, hi) + d, max(lo, hi) + d]}])
    back = _man(hot, stem)
    assert _lim(back, prop) == pytest.approx([lo, hi], abs=1e-12)
    for g, bb in _boxes(base).items():
        assert back[g].get("bbox") == pytest.approx(bb, abs=1e-9), f"{stem} {prop} {g}"


@pytest.mark.parametrize("prop", PROPS)
def test_hot_state_equals_a_fresh_replay(hot, figs, prop):
    """先改成 A、再改成 B：热会话与「只有 B」的全新重放，范围与元素 bbox 相同。"""
    base = _man(hot, "Auto3D")
    lo, hi = _lim(base, prop)
    a = {"gid": AX, "prop": prop, "value": [lo - 1, hi + 1]}
    b = {"gid": AX, "prop": prop, "value": [lo + 0.5, hi - 0.5]}
    _man(hot, "Auto3D", [a])
    got = _man(hot, "Auto3D", [b])
    want = _fresh(figs, "Auto3D", [b])
    for p in PROPS:
        assert _lim(got, p) == pytest.approx(_lim(want, p), abs=1e-12), p
    for g, bb in _boxes(want).items():
        assert got[g].get("bbox") == pytest.approx(bb, abs=1e-9), g
    _man(hot, "Auto3D")


def test_an_axis_the_script_flipped_stays_flipped_after_an_edit(hot):
    base = _man(hot, "Flip3D")
    lo, hi = _lim(base, "xlim")
    assert lo > hi, "脚本翻转了 X"
    got = _man(hot, "Flip3D", [{"gid": AX, "prop": "xlim", "value": [0.0, 3.0]}])
    assert _lim(got, "xlim") == pytest.approx([3.0, 0.0], abs=1e-12)
    _man(hot, "Flip3D")
