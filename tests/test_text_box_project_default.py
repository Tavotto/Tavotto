"""项目级「文字上下居中」（ADR 0241 分期 3）：图级 override `figure.text_box_centering`。

语义：值 `glyph` 时，图里每个**脚本原样是普通 round / square** 的文字底框（含在 Tavotto 里现建的）按字形居中；
自定义样式（`BoxStyle` 子类、larrow 等）不动；单个框自己的 `bbox_centering` 盖过它。没有这一条 = 旧项目，
什么都不变。

判据一律是像素（三条路同一张图）：
* 项目默认 == 把同一批框逐个打开（谁被管、谁不被管一次量清）；
* 热态任意先后 == 只见终值的全新 worker；
* 修改后的 .py 在全新 worker 里跑出来 == 热态（块 `_bbox_default` ↔ 引擎 `_default_centering_apply` 同源）。
本进程不 import matplotlib：一切经 `pool.one_shot()` 起的 worker。
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from tavotto.engine import pool, scriptadjust

try:
    WORKER_PY = pool.find_worker_python()
except pool.WorkerError:
    WORKER_PY = None

pytestmark = pytest.mark.skipif(
    WORKER_PY is None, reason="找不到装有 matplotlib 的解释器（TAVOTTO_WORKER_PYTHON）"
)

ENTRY = "main"
STEM = "Boxes"
SCRIPT = """\
import matplotlib.pyplot as plt
from matplotlib.patches import BoxStyle


class Lowered(BoxStyle.Round):
    def __call__(self, x0, y0, width, height, mutation_size):
        return super().__call__(x0, y0 - 0.3 * height, width, height, mutation_size)


def main():
    fig, ax = plt.subplots(figsize=(4.2, 3.0))
    ax.plot([0, 1, 2], [0, 1, 0.5])
    ax.set_title("Title Hg", bbox=dict(boxstyle="round,pad=0.3", facecolor="#ddeeff"))
    kw = dict(facecolor="#ffee88", edgecolor="black")
    ax.text(0.1, 0.85, "Round Hgy", bbox=dict(boxstyle="round,pad=0.3", **kw))
    ax.text(1.1, 0.85, "Square Hgy", bbox=dict(boxstyle="square,pad=0.3", **kw))
    ax.text(0.1, 0.5, "Custom Hgy", bbox=dict(boxstyle=Lowered(pad=0.3), **kw))
    ax.text(1.1, 0.5, "Arrow Hgy", bbox=dict(boxstyle="larrow,pad=0.3", **kw))
    ax.text(0.1, 0.15, "Plain Hgy")
    ax.text(1.1, 0.15, "Kept Hgy", bbox=dict(boxstyle="round,pad=0.3", **kw))
    fig.savefig("Boxes.png")
"""
#: 一张没有底框的图：项目默认对它是空操作，导出的脚本必须原样
BARE = """\
import matplotlib.pyplot as plt


def main():
    fig, ax = plt.subplots(figsize=(3.0, 2.0))
    ax.plot([0, 1, 2], [0, 1, 0.5])
    ax.text(0.5, 0.5, "no box")
    fig.savefig("Boxes.png")
"""

TITLE = "axes_0.title"
ROUND, SQUARE, CUSTOM, ARROW, PLAIN, KEPT = (f"axes_0.texts_{i}" for i in range(6))
#: 项目默认该管的（脚本原样是普通 round / square 的框）
MANAGED = (TITLE, ROUND, SQUARE, KEPT)


def _p(gid, prop, value):
    return {"gid": gid, "prop": prop, "value": value}


DEFAULT = _p("figure", "text_box_centering", "glyph")


def _glyph(*gids):
    return [_p(g, "bbox_centering", "glyph") for g in gids]


def _worker(tmp_path: Path, script: str = SCRIPT, tag: str = "w"):
    figs = tmp_path / tag
    figs.mkdir(exist_ok=True)
    (figs / "fig_boxes.py").write_text(script, encoding="utf-8")
    w = pool.one_shot("fig_boxes.py", str(figs), ENTRY)
    w.ensure_built()
    return w, figs


def _png(w, patches, tag) -> str:
    return hashlib.sha1(w.preview_png(STEM, list(patches), 420, tag).read_bytes()).hexdigest()


def _render(tmp_path, patches, steps=(), tag="r") -> str:
    """先在热态走过 `steps`，再落 `patches`：像素指纹。"""
    w, _ = _worker(tmp_path, tag=tag)
    try:
        for step in steps:
            assert not (w.override(STEM, list(step)).get("warnings") or [])
        assert not (w.override(STEM, list(patches)).get("warnings") or [])
        return _png(w, patches, tag)
    finally:
        pool.discard(w)


def test_the_default_centres_exactly_the_plain_round_and_square_boxes(tmp_path):
    """项目默认 == 把普通 round / square 的框逐个打开：自定义框、larrow 不动，没框的文字不长框。"""
    default = _render(tmp_path, [DEFAULT], tag="default")
    by_hand = _render(tmp_path, _glyph(*MANAGED), tag="hand")
    untouched = _render(tmp_path, [], tag="none")
    assert default == by_hand
    assert default != untouched


def test_a_box_of_its_own_wins_over_the_default(tmp_path):
    """单个框说 `layout` 就是 layout；自定义框说 `glyph` 就居中（项目默认管不到它，单个框能）。"""
    own = [DEFAULT, _p(KEPT, "bbox_centering", "layout"), _p(CUSTOM, "bbox_centering", "glyph")]
    expected = _glyph(TITLE, ROUND, SQUARE, CUSTOM)
    assert _render(tmp_path, own, tag="own") == _render(tmp_path, expected, tag="exp")


def test_a_box_made_in_tavotto_follows_the_default(tmp_path):
    """在 Tavotto 里给没框的文字现建的框：新项目里同样按字形居中。"""
    made = [DEFAULT, _p(PLAIN, "bbox_visible", True)]
    expected = [_p(PLAIN, "bbox_visible", True), *_glyph(*MANAGED, PLAIN)]
    assert _render(tmp_path, made, tag="made") == _render(tmp_path, expected, tag="exp")


@pytest.mark.parametrize(
    ("steps", "final"),
    [
        # 撤掉单个框的 layout：回到项目默认（不是回到 matplotlib 原样）
        ([[DEFAULT, _p(KEPT, "bbox_centering", "layout")]], [DEFAULT]),
        # 撤掉项目默认：每个框回到脚本原样，单个框自己的那条留着
        (
            [[DEFAULT, _p(CUSTOM, "bbox_centering", "glyph")]],
            [_p(CUSTOM, "bbox_centering", "glyph")],
        ),
        # 默认在、改内边距 / 圆角：居中留着，样式类型照脚本原样派生
        (
            [[DEFAULT], [DEFAULT, _p(ROUND, "bbox_rounded", False)]],
            [DEFAULT, _p(ROUND, "bbox_pad", 0.8), _p(SQUARE, "bbox_rounded", True)],
        ),
        # 现建的框关掉再开、默认来回切
        (
            [[DEFAULT, _p(PLAIN, "bbox_visible", True)], [_p(PLAIN, "bbox_visible", True)]],
            [DEFAULT, _p(PLAIN, "bbox_visible", True)],
        ),
        # 全部撤掉 = 脚本原样
        ([[DEFAULT, _p(KEPT, "bbox_centering", "layout")]], []),
    ],
    ids=["undo-own", "undo-default", "pad-rounded", "made-box", "all-off"],
)
def test_any_order_in_the_editor_lands_where_a_fresh_replay_does(tmp_path, steps, final):
    """热态任意先后 == 只见终值的全新 worker（每轮 apply 都从「没有项目默认」起算）。"""
    assert _render(tmp_path, final, steps, tag="hot") == _render(tmp_path, final, tag="fresh")


def _edited_matches_hot(tmp_path, patches, script=SCRIPT):
    from tavotto import app

    w, figs = _worker(tmp_path, script, tag="hot")
    try:
        assert not (w.override(STEM, patches).get("warnings") or [])
        hot_png = _png(w, patches, "hot")
        hot = app._hot_manifest(w, STEM, patches)
        src = (figs / "fig_boxes.py").read_bytes()
        adjusted = scriptadjust.build(src, STEM, patches, hot, version="9.9")
    finally:
        pool.discard(w)
    if not adjusted.written:
        return adjusted, None, hot_png
    edited = tmp_path / "edited"
    edited.mkdir()
    (edited / "fig_boxes.py").write_bytes(adjusted.data)
    w = pool.one_shot("fig_boxes.py", str(edited), ENTRY)
    w.ensure_built()
    try:
        residual = list(adjusted.residual)
        return adjusted, _png(w, residual, "edited"), hot_png
    finally:
        pool.discard(w)


def test_the_edited_script_draws_what_the_editor_shows(tmp_path):
    """修改后的 .py 在别处跑：项目默认、单个框的开关、现建的框，与 Tavotto 里一个像素不差。"""
    patches = [
        DEFAULT,
        _p(KEPT, "bbox_centering", "layout"),
        _p(CUSTOM, "bbox_centering", "glyph"),
        _p(PLAIN, "bbox_visible", True),
        _p(SQUARE, "bbox_pad", 0.6),
    ]
    adjusted, edited, hot = _edited_matches_hot(tmp_path, patches)
    assert b"_bbox_default(fig)" in adjusted.data
    assert not adjusted.residual, adjusted.residual
    assert edited == hot


def test_a_figure_without_visible_boxes_exports_the_script_unchanged(tmp_path):
    """新建项目的每张图都带着项目默认：图上没有看得见的底框时，导出的脚本就是原样。"""
    adjusted, _, _ = _edited_matches_hot(tmp_path, [DEFAULT], script=BARE)
    assert not adjusted.written
    assert not adjusted.residual


def test_the_default_stays_with_a_box_held_back_late(monkeypatch):
    """单个框的居中在 `_translate` 很晚才被拉进重放（副本 / 按几何定位一类的连带规则）：项目默认也得一起留下，
    不许脚本里先带上默认、重放再改那一个框（Codex #2992 P2）。连带规则用替身模拟「最后一轮才挪」。"""
    own = _p(ROUND, "bbox_centering", "layout")
    els = {
        ROUND: {
            "gid": ROUND,
            "role": "text",
            "editable": [{"prop": "bbox_visible", "type": "bool", "value": True}],
        }
    }
    real = scriptadjust._hold_copies

    def late(live, residual, patches):
        moved = [(p, st) for p, st in live if p is own]
        for item in moved:
            live.remove(item)
            residual.append(item[0])
        return real(live, residual, patches) or bool(moved)

    monkeypatch.setattr(scriptadjust, "_hold_copies", late)
    steps, residual = scriptadjust._translate(
        [DEFAULT, own], {"elements": list(els.values())}, "utf-8"
    )
    assert {(r["gid"], r["prop"]) for r in residual} == {
        ("figure", "text_box_centering"),
        (ROUND, "bbox_centering"),
    }
    assert not steps


# ---------------------------------------------------------------------------
# 属性栏的「文字上下居中」一行（分期 4）：manifest 的 `bbox_centering` 字段
# ---------------------------------------------------------------------------
def _rows(w, patches, steps=()):
    """先走过 `steps` 再落 `patches`：gid → 这一行的值（没给这一行 = None）。"""
    for step in steps:
        w.override(STEM, list(step))
    man = w.override(STEM, list(patches))["manifest"]
    out = {}
    for e in man["elements"]:
        f = next((f for f in e.get("editable", []) if f["prop"] == "bbox_centering"), None)
        out[e["gid"]] = None if f is None else f["value"]
    return out


def test_the_switch_row_says_what_the_box_draws_and_skips_custom_styles(tmp_path):
    """普通 round / square 的框给这一行、值就是此刻画的样子；自定义样式（子类、larrow）不给——换成居中样式会改掉形状。
    还没有框的文字报项目默认（现建的框会被项目默认带上）。"""
    w, _ = _worker(tmp_path)
    try:
        old = _rows(w, [])
        assert {g: old[g] for g in (*MANAGED, PLAIN)} == dict.fromkeys((*MANAGED, PLAIN), "layout")
        assert old[CUSTOM] is None and old[ARROW] is None
        new = _rows(w, [DEFAULT])
        assert {g: new[g] for g in (*MANAGED, PLAIN)} == dict.fromkeys((*MANAGED, PLAIN), "glyph")
        assert new[CUSTOM] is None and new[ARROW] is None
        own = _rows(w, [DEFAULT, _p(KEPT, "bbox_centering", "layout")])
        assert own[KEPT] == "layout" and own[ROUND] == "glyph"
        assert _rows(w, _glyph(ROUND))[ROUND] == "glyph"
    finally:
        pool.discard(w)


@pytest.mark.parametrize("default", [[], [DEFAULT]], ids=["old", "new"])
def test_the_switch_row_hot_equals_a_fresh_replay(tmp_path, default):
    """给没框的文字开背景再关掉、单个框开了又撤：热态这一行 == 只见终值的全新 worker（检查器不漂）。"""
    steps = (
        [*default, _p(PLAIN, "bbox_visible", True)],
        [*default, _p(PLAIN, "bbox_visible", True), _p(ROUND, "bbox_centering", "layout")],
        [*default, _p(ROUND, "bbox_centering", "glyph")],
    )
    final = [*default, _p(SQUARE, "bbox_pad", 0.5)]
    hot, _ = _worker(tmp_path, tag="hot")
    cold, _ = _worker(tmp_path, tag="cold")
    try:
        assert _rows(hot, final, steps) == _rows(cold, final)
    finally:
        pool.discard(hot)
        pool.discard(cold)
