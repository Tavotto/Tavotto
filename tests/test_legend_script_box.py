"""脚本建完图例又改过它：在 Tavotto 里改一次再撤销，必须回到脚本画的那个图例。

一份用户反馈里，图例撤销之后停在「重新排出来」的样子，而写回自检的全新重放是脚本的样子，
于是每次写回都被几何门拦下。脚本改图例的三种写法各有一个入口：逐条改行距、改间距属性
（盒子不会跟着动）、改 `_fontsize` 与逐条字号。

对照的一侧是**另起的** worker：它从没经历过那次修改，等于写回时的全量重放。
"""

import pytest

from support.legend_script_box_figure import LIBRARY, SCRIPT_NAME, STEM
from tavotto.engine import pool

try:
    WORKER_PY = pool.find_worker_python()
except pool.WorkerError:
    WORKER_PY = None

pytestmark = pytest.mark.skipif(
    WORKER_PY is None, reason="找不到装有 matplotlib 的解释器（TAVOTTO_WORKER_PYTHON）"
)

LEG = "axes_0.legend"
T0, T1 = f"{LEG}.texts_0", f"{LEG}.texts_1"


def _p(gid, prop, value):
    return {"gid": gid, "prop": prop, "value": value}


EDITS = [
    _p(LEG, "fontsize", 6),
    _p(LEG, "ncol", 2),
    _p(LEG, "borderpad", 1.0),
    _p(LEG, "entry_order", [2, 0, 1]),
    _p(T0, "visible", False),
]


@pytest.fixture(scope="module")
def library(tmp_path_factory):
    figs = tmp_path_factory.mktemp("legend-script-box")
    (figs / SCRIPT_NAME).write_text(LIBRARY, encoding="utf-8")
    return figs


@pytest.fixture(scope="module")
def start(library):
    alive = []

    def _start(entry):
        w = pool.one_shot(SCRIPT_NAME, str(library), entry)
        alive.append(w)
        w.ensure_built()
        return w

    yield _start
    for w in alive:
        pool.discard(w)


def _legend(worker, patches=()):
    resp = worker.override(STEM, list(patches))
    assert not (resp.get("warnings") or []), resp["warnings"]
    els = {
        e["gid"]: (
            [round(v, 6) for v in e["bbox"]],
            {f["prop"]: f.get("value") for f in e["editable"]},
        )
        for e in resp["manifest"]["elements"]
        if e["gid"].startswith(LEG)
    }
    assert {LEG, f"{LEG}.title", T0, T1, f"{LEG}.texts_2"} <= set(els)
    return els


@pytest.mark.parametrize("entry", ["spacing", "attributes", "sizes"])
def test_undoing_any_relayout_returns_to_the_script_legend(start, entry):
    hot = start(entry)
    script = _legend(hot)
    for edit in EDITS:
        assert _legend(hot, [edit]) != script, f"{edit['prop']} 没改动图例，撤销无从验证"
        assert _legend(hot) == script, f"撤销 {edit['prop']} 没有回到脚本原样"


@pytest.mark.parametrize("entry", ["spacing", "attributes", "sizes"])
def test_remaining_edits_match_a_fresh_replay_after_undo(start, entry):
    """撤掉重排、留下别的修改：热态 == 从没见过那次重排的 worker 一次性重放（写回的前提）。"""
    keep = [
        _p(T0, "weight", "bold"),
        _p(T1, "style", "italic"),
        _p(T1, "text", "Renamed\nentry"),
        _p(f"{LEG}.texts_2", "handle_color", "#ff0000"),
        _p(LEG, "loc_frac", [0.3, 0.8]),
    ]
    hot = start(entry)
    for edit in EDITS:
        _legend(hot, [edit, *keep])
    assert _legend(hot, keep) == _legend(start(entry), keep)


def test_edits_made_before_the_relayout_can_be_undone_during_it(start):
    """先改文字与示意色、再重排、重排期间撤掉前两条：脚本的盒放回来时不能还带着它们。"""
    hot = start("spacing")
    script = _legend(hot)
    early = [
        _p(T0, "rotation", 30),
        _p(T0, "color", "#00aa00"),
        _p(f"{LEG}.texts_2", "handle_color", "#ff0000"),
    ]
    _legend(hot, early)
    _legend(hot, [*early, EDITS[0]])
    _legend(hot, [EDITS[0]])
    assert _legend(hot) == script


def test_group_size_survives_setting_a_spacing_to_its_script_value(start):
    """间距写成与脚本相同的值不算重排，已改过的整组字号不能被冲掉。"""
    size = _p(LEG, "fontsize", 5.0)  # 与脚本改过的 `_fontsize` 相同：只改逐条字号，不重排
    hot = start("sizes")
    before = _legend(hot, [size])
    assert before[T0][1]["fontsize"] == 5.0
    assert _legend(hot, [size, _p(LEG, "borderpad", 0.4)])[T0] == before[T0]


@pytest.mark.parametrize("entry", ["spacing", "attributes", "sizes"])
def test_group_size_survives_hiding_and_restoring_an_entry(start, entry):
    """隐藏过的项还挂着脚本盒自己的文字对象，放回脚本的盒时整组字号不能被还原掉。"""
    size = _p(LEG, "fontsize", 5.0)  # sizes 这张图的 `_fontsize` 本来就是 5：只写逐条字号
    hot = start(entry)
    _legend(hot, [size])
    _legend(hot, [size, _p(T0, "visible", False)])
    restored = _legend(hot, [size])
    assert [restored[f"{LEG}.texts_{j}"][1]["fontsize"] for j in range(3)] == [5.0] * 3
    assert restored == _legend(start(entry), [size])


def test_relayout_keeps_the_script_line_spacing(start):
    """改字号不改脚本设的行距：对照脚本自己用新字号建、行距相同的图例。"""
    edited = _legend(start("spacing"), [_p(LEG, "fontsize", 6)])
    native = _legend(start("spacing_native"))
    for gid in (LEG, f"{LEG}.title", T0, T1):
        assert edited[gid][0] == native[gid][0], gid
