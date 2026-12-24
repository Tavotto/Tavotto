"""脚本没画线帽（`capsize=0`，matplotlib 默认）的误差棒：「端帽长度」要真能画出线帽。

修之前两项控件照给，点了图上什么都不变（线帽对象根本不存在，setter 遍历空列表）。本文件钉住：

1. 没有线帽时只给「端帽长度」，不给点了没反应的「端帽线宽」；
2. 改大之后与脚本原本就写 `capsize=` / `capthick=` 画出来的**逐像素相同**（含 x/y 两维、改色跟随、
   两条 patch 的先后次序）；
3. 撤销到底与脚本原样逐像素相同；撤掉长度再加回来，记着的线宽照旧生效（热态 == 全量重放）；
4. 导出的修改后 .py 重放与画布一致。

本进程不 import matplotlib：worker 经 `pool.one_shot()` 起在科学栈解释器里。
"""

import sys
from pathlib import Path

import pytest

from tavotto.engine import pool

SUPPORT = Path(__file__).resolve().parent / "support"
if str(SUPPORT) not in sys.path:
    sys.path.insert(0, str(SUPPORT))

try:
    WORKER_PY = pool.find_worker_python()
except pool.WorkerError:
    WORKER_PY = None

pytestmark = pytest.mark.skipif(
    WORKER_PY is None, reason="找不到装有 matplotlib 的解释器（TAVOTTO_WORKER_PYTHON）"
)

SCRIPT = "fig_capless.py"
STEM = "Capless"
EB = "axes_0.errorbar_0"
OTHER = "axes_0.errorbar_1"
#: 两条系列：第一条同时带 x / y 误差、带数据点；第二条只有 y 误差、不画数据线
LIBRARY = """\
import matplotlib.pyplot as plt


def main():
    fig, ax = plt.subplots(figsize=(3.0, 2.2))
    ax.errorbar([1, 2, 3], [1, 2, 1.5], yerr=0.3, xerr=0.2, fmt="o-", color="#1f77b4"{a})
    ax.errorbar([1, 2, 3], [3, 3.5, 3], yerr=[0.2, 0.4, 0.3], fmt="none", ecolor="#d62728"{b})
    fig.savefig("Capless.pdf")
"""

#: 「端帽长度」与脚本自带线帽同一口径（线帽 markersize），是 matplotlib `capsize=` 的两倍
SIZE = [{"gid": EB, "prop": "capsize", "value": 12.0}]
WIDTH = [{"gid": EB, "prop": "cap_thickness", "value": 3.0}]


def _write(folder: Path, a: str = "", b: str = "") -> None:
    (folder / SCRIPT).write_text(LIBRARY.format(a=a, b=b), encoding="utf-8")


def _worker(folder: Path):
    w = pool.one_shot(SCRIPT, str(folder), "main")
    w.ensure_built()
    return w


@pytest.fixture(scope="module")
def hot(tmp_path_factory):
    figs = tmp_path_factory.mktemp("capless")
    _write(figs)
    w = _worker(figs)
    try:
        yield w
    finally:
        pool.discard(w)


def _png(worker, patches, tag) -> bytes:
    data = worker.preview_png(STEM, list(patches), 380, tag).read_bytes()
    resp = worker.override(STEM, list(patches))
    assert not resp.get("warnings"), resp["warnings"]
    return data


def _native(tmp_path: Path, a: str = "", b: str = "") -> bytes:
    _write(tmp_path, a, b)
    w = _worker(tmp_path)
    try:
        return _png(w, [], "native")
    finally:
        pool.discard(w)


def _fields(worker, patches, gid=EB) -> dict:
    els = worker.override(STEM, list(patches))["manifest"]["elements"]
    return {f["prop"]: f["value"] for f in next(e for e in els if e["gid"] == gid)["editable"]}


def test_only_the_controls_that_do_something_are_offered(hot):
    before = _fields(hot, [])
    assert before["capsize"] == 0 and "cap_thickness" not in before
    after = _fields(hot, SIZE)
    assert after["capsize"] == 12.0 and after["cap_thickness"] > 0
    assert _fields(hot, SIZE + WIDTH)["cap_thickness"] == 3.0
    hot.override(STEM, [])


def test_raising_capsize_draws_what_the_script_would_have(hot, tmp_path):
    original = _png(hot, [], "orig")
    drawn = _png(hot, SIZE, "size")
    assert drawn != original
    assert drawn == _native(tmp_path, a=", capsize=6")


@pytest.mark.parametrize("patches", [SIZE + WIDTH, WIDTH + SIZE], ids=["size-first", "width-first"])
def test_thickness_in_either_order(hot, tmp_path, patches):
    assert _png(hot, patches, "both") == _native(tmp_path, a=", capsize=6, capthick=3")
    hot.override(STEM, [])


def test_drawn_caps_follow_colour(hot, tmp_path):
    patches = SIZE + [
        {"gid": OTHER, "prop": "capsize", "value": 8.0},
        {"gid": OTHER, "prop": "color", "value": "#2ca02c"},
    ]
    _write(tmp_path, a=", capsize=6", b=", capsize=4")
    (tmp_path / SCRIPT).write_text(
        (tmp_path / SCRIPT).read_text(encoding="utf-8").replace("#d62728", "#2ca02c"),
        encoding="utf-8",
    )
    w = _worker(tmp_path)
    try:
        expected = _png(w, [], "green")
    finally:
        pool.discard(w)
    assert _png(hot, patches, "colour") == expected
    hot.override(STEM, [])


def test_undo_is_pixel_identical_and_width_survives(hot, tmp_path):
    original = _png(hot, [], "o1")
    _png(hot, SIZE + WIDTH, "u1")
    assert _png(hot, WIDTH, "u2") == original  # 没有线帽，只剩一个记着的线宽
    assert _png(hot, SIZE + WIDTH, "u3") == _native(tmp_path, a=", capsize=6, capthick=3")
    assert _png(hot, [], "u4") == original


def test_same_value_means_same_length_with_or_without_script_caps(hot, tmp_path):
    _write(tmp_path, a=", capsize=6")
    w = _worker(tmp_path)
    try:
        assert _fields(w, [])["capsize"] == _fields(hot, SIZE)["capsize"] == 12.0
    finally:
        pool.discard(w)
        hot.override(STEM, [])


def test_drawn_caps_are_part_of_the_selection_shape(hot, tmp_path):
    def shape(worker, patches):
        els = worker.override(STEM, list(patches))["manifest"]["elements"]
        el = next(e for e in els if e["gid"] == EB)
        return {k: el.get(k) for k in ("bbox", "geometry", "clip")}

    capless = shape(hot, [])
    drawn = shape(hot, SIZE)
    assert drawn != capless
    _write(tmp_path, a=", capsize=6")
    w = _worker(tmp_path)
    try:
        native = shape(w, [])
    finally:
        pool.discard(w)
        hot.override(STEM, [])
    assert drawn == native


def test_edited_script_replays_like_the_canvas(tmp_path):
    from support.scriptadjust_harness import _replays_identically

    _write(tmp_path)
    w = _worker(tmp_path)
    try:
        # 前提：这组修改在画布上确实看得见，否则「两边一致」是两边都没变
        assert _png(w, SIZE + WIDTH, "canvas") != _png(w, [], "plain")
        assert _replays_identically(w, SCRIPT, tmp_path, STEM, SIZE + WIDTH)
    finally:
        pool.discard(w)
