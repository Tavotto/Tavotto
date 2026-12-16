"""文字背景框的显隐只由 `bbox_visible` 决定，其它 bbox_* 只改样式（#412）。

语义：`bbox_visible = true` 显示；显式 `false` 或不在列表里 = 脚本原样（脚本自己
`set_bbox` 过就显示，没有就不显示）。样式那五条落下时框要是还没有，现建一个**不可见**
的、把样式写进去等开关来开——它们永远不改显隐。第一版是「首次改任何背景属性即出现
背景框」，于是同一份列表两条路两张图：热态里撤掉 / 关掉开关时其它样式值没变被跳过、
框留在隐藏，清空重放时样式的 setter 又把框建出来并露出来。

判据两把尺子：manifest 的 `bbox_visible` 取值（检查器显示什么），像素（用户看见什么）。
「热态 == FRESH」用一条全新 worker 只见最终列表来量——两条路必须一张图。
本进程不 import matplotlib：一切经 `pool.one_shot()` 起的 worker。
"""

from __future__ import annotations

import hashlib

import pytest

from tavotto.engine import pool

try:
    WORKER_PY = pool.find_worker_python()
except pool.WorkerError:
    WORKER_PY = None

pytestmark = pytest.mark.skipif(
    WORKER_PY is None, reason="找不到装有 matplotlib 的解释器（TAVOTTO_WORKER_PYTHON）"
)

SCRIPT_NAME = "fig_bbox.py"
ENTRY = "main"
STEM = "BoxText"
#: 两段文字：`texts_0` 脚本自己带框（黄底黑边），`texts_1` 没有框。
LIBRARY = """\
import matplotlib.pyplot as plt


def main():
    fig, ax = plt.subplots(figsize=(3.6, 2.4))
    ax.plot([0, 1, 2], [0, 1, 0.5])
    ax.text(0.3, 0.8, "boxed", bbox=dict(boxstyle="square,pad=0.3", facecolor="#ffee88", edgecolor="black"))
    ax.text(1.3, 0.2, "plain")
    fig.savefig("BoxText.png")
"""

BOXED, PLAIN = "axes_0.texts_0", "axes_0.texts_1"


def _p(gid, prop, value):
    return {"gid": gid, "prop": prop, "value": value}


@pytest.fixture(scope="module")
def library(tmp_path_factory):
    figs = tmp_path_factory.mktemp("bbox-figures")
    (figs / SCRIPT_NAME).write_text(LIBRARY, encoding="utf-8")
    return figs


@pytest.fixture
def worker(library):
    w = pool.one_shot(SCRIPT_NAME, str(library), ENTRY)
    w.ensure_built()
    yield w
    pool.discard(w)


def _apply(w, patches):
    resp = w.override(STEM, list(patches))
    assert not (resp.get("warnings") or []), resp["warnings"]
    return resp["manifest"]


def _png(w, patches, tag):
    return hashlib.sha1(w.preview_png(STEM, list(patches), 360, tag).read_bytes()).hexdigest()


def _field(man, gid, prop):
    el = next(e for e in man["elements"] if e["gid"] == gid)
    return next(f for f in el["editable"] if f["prop"] == prop)["value"]


def _fresh_pair(library, patches, tag):
    """只见过 `patches` 的全新 worker：(manifest, 像素)。"""
    w = pool.one_shot(SCRIPT_NAME, str(library), ENTRY)
    w.ensure_built()
    try:
        return _apply(w, patches), _png(w, patches, tag)
    finally:
        pool.discard(w)


def test_fixture_has_one_boxed_and_one_plain_text(worker):
    man = _apply(worker, [])
    assert _field(man, BOXED, "bbox_visible") is True
    assert _field(man, PLAIN, "bbox_visible") is False


def test_a_style_override_alone_does_not_show_a_box(worker):
    """没有框的文字只改样式：检查器仍报「无框」，画面一个像素不变——框现建了但不可见。"""
    base_png = _png(worker, [], "base")
    styled = [_p(PLAIN, "bbox_facecolor", "#ff00ff"), _p(PLAIN, "bbox_linewidth", 2.0)]
    man = _apply(worker, styled)
    assert _field(man, PLAIN, "bbox_visible") is False
    assert _field(man, PLAIN, "bbox_facecolor").lower() == "#ff00ff"  # 样式写进去了，等开关
    assert _png(worker, styled, "styled") == base_png


def test_the_switch_shows_the_box_and_the_style_is_already_there(worker):
    base_png = _png(worker, [], "base")
    on = [_p(PLAIN, "bbox_visible", True), _p(PLAIN, "bbox_facecolor", "#ff00ff")]
    man = _apply(worker, on)
    assert _field(man, PLAIN, "bbox_visible") is True
    assert _png(worker, on, "on") != base_png


@pytest.mark.parametrize(
    "case_id,steps",
    [
        (
            "A1-switch-removed",
            [
                [_p(PLAIN, "bbox_visible", True), _p(PLAIN, "bbox_edgecolor", "#ff00ff")],
                [_p(PLAIN, "bbox_edgecolor", "#ff00ff")],
            ],
        ),
        (
            "A2-switch-toggled-off",
            [
                [_p(PLAIN, "bbox_visible", True), _p(PLAIN, "bbox_linewidth", 2.0)],
                [_p(PLAIN, "bbox_visible", False), _p(PLAIN, "bbox_linewidth", 2.0)],
            ],
        ),
    ],
)
def test_turning_the_switch_off_wins_over_remaining_style(worker, library, case_id, steps):
    """#412 的两条最小复现：热态走两步，末态与只见末步的全新 worker **manifest + 像素**
    都相等，且框是藏着的——其它样式不许在另一条执行历史里把它复活。"""
    for step in steps:
        hot_man = _apply(worker, step)
    hot_png = _png(worker, steps[-1], f"{case_id}-hot")
    fresh_man, fresh_png = _fresh_pair(library, steps[-1], f"{case_id}-fresh")
    assert _field(hot_man, PLAIN, "bbox_visible") is False, case_id
    assert hot_man == fresh_man, case_id
    assert hot_png == fresh_png, f"{case_id}：manifest 一样但画出来不一样"


def test_a_script_made_box_stays_visible_under_style_edits_and_hides_on_false(worker):
    """脚本自己带框的文字：改样式不碰显隐（框还在、颜色变了）；显式 false 才藏。"""
    base_png = _png(worker, [], "base")
    styled = [_p(BOXED, "bbox_facecolor", "#00ff00")]
    man = _apply(worker, styled)
    assert _field(man, BOXED, "bbox_visible") is True
    assert _field(man, BOXED, "bbox_facecolor").lower() == "#00ff00"
    assert _png(worker, styled, "styled") != base_png
    off = [_p(BOXED, "bbox_visible", False)]
    man = _apply(worker, off)
    assert _field(man, BOXED, "bbox_visible") is False
    assert _png(worker, off, "off") != base_png
    # 撤掉一切：脚本原样（黄底黑边，框可见），像素回到基线
    man = _apply(worker, [])
    assert _field(man, BOXED, "bbox_visible") is True
    assert _field(man, BOXED, "bbox_facecolor").lower() == "#ffee88"
    assert _png(worker, [], "back") == base_png


def test_undo_of_everything_removes_the_box_we_created(worker):
    """开关 + 样式都撤掉：现建的框整个摘掉，回到「没有框」（不是「有一个不可见的框」）——
    检查器读到的是 BBOX_DEFAULTS，像素回到基线。"""
    base_png = _png(worker, [], "base")
    base = _apply(worker, [])
    _apply(worker, [_p(PLAIN, "bbox_visible", True), _p(PLAIN, "bbox_facecolor", "#ff00ff")])
    back = _apply(worker, [])
    assert _field(back, PLAIN, "bbox_visible") is False
    assert _field(back, PLAIN, "bbox_facecolor") == _field(base, PLAIN, "bbox_facecolor")
    assert _png(worker, [], "back") == base_png


# ---- 改内边距 / 圆角保留脚本自己的框样式（TVM-R4SA）----
#: 脚本自定义的 `BoxStyle.Round` 子类（来信用户写的是「按字形居中」的框；这里把框整体下移半个框高，像素上一眼可分）。
_CUSTOM_LIBRARY = """\
import matplotlib.pyplot as plt
from matplotlib.patches import BoxStyle


class Lowered(BoxStyle.Round):
    def __call__(self, x0, y0, width, height, mutation_size):
        return super().__call__(x0, y0 - 0.5 * height, width, height, mutation_size)


def main():
    fig, ax = plt.subplots(figsize=(3.6, 2.4))
    ax.plot([0, 1, 2], [0, 1, 0.5])
    ax.text(0.6, 0.6, "Cu$_2$O (72 atoms)", bbox=dict(boxstyle=Lowered(pad=PAD), facecolor="#ffee88", edgecolor="black"))
    fig.savefig("Custom.png")
"""


def _custom_pair(tmp_path, pad, patches, steps=()):
    """脚本里写 `pad` 的自定义框，先在热态走过 `steps`、再应用 `patches`：(manifest, 像素)。"""
    figs = tmp_path / f"pad-{pad}"
    figs.mkdir(exist_ok=True)
    (figs / "fig_custom.py").write_text(_CUSTOM_LIBRARY.replace("PAD", repr(pad)), encoding="utf-8")
    w = pool.one_shot("fig_custom.py", str(figs), ENTRY)
    w.ensure_built()
    try:
        for step in steps:
            w.override("Custom", list(step))
        resp = w.override("Custom", list(patches))
        assert not (resp.get("warnings") or []), resp["warnings"]
        png = w.preview_png("Custom", list(patches), 360, f"custom-{pad}-{len(steps)}")
        return resp["manifest"], hashlib.sha1(png.read_bytes()).hexdigest()
    finally:
        pool.discard(w)


def test_editing_the_pad_keeps_the_scripts_own_box_style(tmp_path):
    """在 Tavotto 里把内边距改成 0.5 = 脚本自己写 `pad=0.5`：自定义框样式不被冲成普通 round。"""
    box = "axes_0.texts_0"
    _, edited = _custom_pair(tmp_path, 0.2, [_p(box, "bbox_pad", 0.5)])
    _, native = _custom_pair(tmp_path, 0.5, [])
    _, untouched = _custom_pair(tmp_path, 0.2, [])
    assert edited == native
    assert edited != untouched  # 内边距确实改了


def test_toggling_rounded_off_and_on_matches_a_fresh_replay(tmp_path):
    """热态「关圆角 → 再开 → 改内边距」与只见终值的全新重放同一张图（都从脚本原样派生）。"""
    box = "axes_0.texts_0"
    final = [_p(box, "bbox_rounded", True), _p(box, "bbox_pad", 0.5)]
    hot_man, hot = _custom_pair(tmp_path, 0.2, final, steps=[[_p(box, "bbox_rounded", False)]])
    fresh_man, fresh = _custom_pair(tmp_path, 0.2, final)
    _, native = _custom_pair(tmp_path, 0.5, [])
    assert hot_man == fresh_man
    assert hot == fresh == native


# ---------------------------------------------------------------- 按字形上下居中（ADR 0241 分期 2）
def test_centering_changes_the_box_and_undoing_it_matches_a_fresh_replay(tmp_path):
    """`bbox_centering=glyph` 真的动了框；撤掉它（还原路径）= 只见终值的全新重放 = 脚本原样。"""
    box = "axes_0.texts_0"
    on = [_p(box, "bbox_centering", "glyph"), _p(box, "bbox_pad", 0.5)]
    _, centered = _custom_pair(tmp_path, 0.2, [_p(box, "bbox_centering", "glyph")])
    _, untouched = _custom_pair(tmp_path, 0.2, [])
    assert centered != untouched
    hot_man, hot = _custom_pair(tmp_path, 0.2, [_p(box, "bbox_pad", 0.5)], steps=[on])
    fresh_man, fresh = _custom_pair(tmp_path, 0.2, [_p(box, "bbox_pad", 0.5)])
    _, native = _custom_pair(tmp_path, 0.5, [])
    assert hot_man == fresh_man
    assert hot == fresh == native  # 关掉居中回到脚本自己的框样式（自定义子类），内边距照改


def test_centering_pad_and_rounded_land_the_same_in_any_order(tmp_path):
    """三条写同一个框样式：热态先后来回切，终态 = 只见终值的全新重放。"""
    box = "axes_0.texts_0"
    final = [
        _p(box, "bbox_rounded", False),
        _p(box, "bbox_centering", "glyph"),
        _p(box, "bbox_pad", 0.6),
    ]
    steps = [
        [_p(box, "bbox_centering", "glyph")],
        [_p(box, "bbox_centering", "glyph"), _p(box, "bbox_rounded", False)],
        [_p(box, "bbox_rounded", False)],
        [_p(box, "bbox_pad", 0.6), _p(box, "bbox_centering", "layout")],
    ]
    hot_man, hot = _custom_pair(tmp_path, 0.2, final, steps=steps)
    fresh_man, fresh = _custom_pair(tmp_path, 0.2, final)
    assert hot_man == fresh_man
    assert hot == fresh


_SPAN_PROBE = r"""
import json, sys
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import glyphbox

out = []
for dpi in (100, 300):
    for s in ("HEIGHT 240", "TOP\nBOTTOM", "Cu$_2$O 2.40", "\u0627\u0644\u0639\u0631\u0628\u064a\u0629"):
        fig = plt.figure(figsize=(3, 1), dpi=dpi)
        t = fig.text(0.5, 0.5, s, ha="center", va="center", fontsize=12)
        fig.canvas.draw()
        rows = np.where((np.asarray(fig.canvas.buffer_rgba())[..., :3].min(-1) < 128).any(1))[0]
        h = fig.canvas.get_width_height()[1]
        ink = [float(h - rows.max() - 1), float(h - rows.min())]
        t.set_bbox(dict(boxstyle=glyphbox.GlyphSquare(pad=0, text=t), fc="none", ec="none"))
        fig.canvas.draw()
        r = fig.canvas.get_renderer()
        e = t.get_bbox_patch().get_window_extent(r)
        lay = t.get_window_extent(r)
        out.append([dpi, s, ink, [lay.y0, lay.y1], [e.y0, e.y1]])
        plt.close(fig)
print(json.dumps(out))
"""


def _span():
    import json
    import os
    import subprocess
    from pathlib import Path

    env = {**os.environ, "PYTHONPATH": str(Path(pool.__file__).parent)}
    done = subprocess.run(
        [WORKER_PY, "-c", _SPAN_PROBE],
        capture_output=True,
        encoding="utf-8",
        check=True,
        env=env,
    )
    return json.loads(done.stdout.strip().splitlines()[-1])


def test_glyph_box_is_centred_on_the_letters_and_never_clips_ink():
    """西文 / 多行 / 公式下标：框的中线落在大写字母中线上（±0.6 px），墨迹全在框内，框只长不缩；
    不认识的书写系统（阿拉伯文）退回 matplotlib 原样的排版框。"""
    for dpi, s, ink, lay, box in _span():
        if s.startswith("ا"):
            assert box == lay, (dpi, s)
            continue
        assert box[0] <= lay[0] + 1e-6 and box[1] >= lay[1] - 1e-6, (dpi, s)  # 只向一侧补高
        assert box[0] <= ink[0] + 0.5 and ink[1] <= box[1] + 0.5, (dpi, s)  # 墨迹不出框
        if "$" not in s:  # 下标在基线下多出一截，按设计不算进中线
            assert abs((ink[0] + ink[1]) / 2 - (box[0] + box[1]) / 2) <= 0.6 + 0.5, (dpi, s)
        assert (box[1] - box[0]) - (lay[1] - lay[0]) > 1, (
            dpi,
            s,
        )  # 默认字体下排版框确实偏了，居中真的动了框


_SAVE_PROBE = r"""
import io, json
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch
import glyphbox

seen = []
draw = FancyBboxPatch.draw


def record(self, renderer):
    t = getattr(self, "_probe_text", None)
    if t is not None:
        seen.append((t.get_window_extent(renderer).intervaly.tolist(), self.get_window_extent(renderer).intervaly.tolist()))
    return draw(self, renderer)


FancyBboxPatch.draw = record
out = {}
for fmt, dpi in (("png", 72), ("png", 300), ("svg", 72), ("pdf", 72)):
    for s in ("HEIGHT 240", "TOP\nBOTTOM", "Cu$_2$O 2.40"):
        fig = plt.figure(figsize=(3, 1))
        t = fig.text(0.5, 0.5, s, ha="center", va="center", fontsize=12)
        t.set_bbox(dict(boxstyle=glyphbox.GlyphSquare(pad=0, text=t), fc="none", ec="k"))
        t.get_bbox_patch()._probe_text = t
        fig.savefig(io.BytesIO(), format=fmt, dpi=dpi)
        lay, box = seen[-1]
        k = 72 / dpi  # 换成点，各分辨率可比
        out.setdefault(s, {})[f"{fmt}@{dpi}"] = [(box[0] - lay[0]) * k, (box[1] - lay[1]) * k]
        plt.close(fig)
print(json.dumps(out))
"""


def test_glyph_box_is_the_same_in_every_export_format():
    """PNG（两个分辨率）/ SVG / PDF 真存一次：框相对 matplotlib 排版框挪的量一样（点，±0.4）。

    矢量后端按自己的量字排排版框，居中的探针走公开 API（Agg 量字）：3.11 上两者逐点一致；3.8 / 3.10 的 SVG
    差 0.38 pt（约 0.13 mm，补高量约 1.8 pt），容差按这个定。"""
    import json
    import os
    import subprocess
    from pathlib import Path

    env = {**os.environ, "PYTHONPATH": str(Path(pool.__file__).parent)}
    done = subprocess.run(
        [WORKER_PY, "-c", _SAVE_PROBE], capture_output=True, encoding="utf-8", check=True, env=env
    )
    got = json.loads(done.stdout.strip().splitlines()[-1])
    for s, by_fmt in got.items():
        ref = by_fmt["png@72"]
        assert ref[1] > 1, s  # 真的补高了
        for fmt, shift in by_fmt.items():
            assert abs(shift[0] - ref[0]) <= 0.4 and abs(shift[1] - ref[1]) <= 0.4, (
                s,
                fmt,
                shift,
                ref,
            )
