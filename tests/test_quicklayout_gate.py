"""一键排版的质量闸：现行解法排不下或比 1.0.2 的旧路径差，就用旧结果。"""

from __future__ import annotations

import pytest

from tavotto.engine import quicklayout as q

NEW_CAPS = frozenset({q.CAP_SOLO})


def panel():
    drawn = []

    def render(patches):
        drawn.append(patches)
        side = next((p["value"] for p in patches if p["prop"] == "side"), 0.3)
        return {
            "manifest": {
                "size_mm": [100.0, 100.0],
                "elements": [
                    dict(gid="figure", role="figure", bbox=[0, 0, 1, 1]),
                    dict(gid="axes_0", role="axes", bbox=[0.1, 0.1, side, side]),
                ],
            }
        }

    p = q.Panel(key="k", rel_id="a.pdf", base=[], box=[0.0, 0.0, 100.0, 100.0], render=render)
    return p, drawn


def answer(side, *, height=100.0, box=(0.0, 0.0, 100.0, 100.0)):
    patches = [{"gid": "axes_0", "prop": "side", "value": side}]
    return {
        "page": {"w": 100.0, "h": height},
        "panels": [dict(key="k", patches=patches, box=list(box))],
    }


def solver(new, old, seen=None):
    def solve(panels, caps):
        got = new if q.CAP_SOLO in caps else old
        if seen is not None:
            seen.append(caps)
        if isinstance(got, Exception):
            raise got
        panels[0].patches = got["panels"][0]["patches"]
        panels[0].render(panels[0].patches)
        return got

    return solve


def test_an_old_component_is_asked_once():
    seen = []
    p, _ = panel()
    q.guarded([p], lambda ps, caps: seen.append(caps) or {}, frozenset({"layout_placement"}))
    assert seen == [frozenset({"layout_placement"})]


@pytest.mark.parametrize(
    "new, old, kept",
    [
        (answer(0.4), answer(0.3), 0.4),
        (answer(0.15), answer(0.3), 0.3),
        # 页面矮了也不能拿绘图区变小来换
        (answer(0.2, height=60.0), answer(0.3), 0.3),
        # 旧结果看得清时，页面不能为放大而拉长很多
        (answer(0.4, height=200.0), answer(0.3), 0.3),
        # 旧结果看不清时可以
        (answer(0.3, height=200.0), answer(0.1), 0.3),
        (q.QuickLayoutError("not_converged"), answer(0.3), 0.3),
        (answer(0.3), q.QuickLayoutError("not_converged"), 0.3),
    ],
)
def test_the_better_result_is_kept_and_left_rendered(new, old, kept):
    p, drawn = panel()
    out = q.guarded([p], solver(new, old), NEW_CAPS)
    assert out["panels"][0]["patches"][0]["value"] == kept
    assert p.patches[0]["value"] == kept
    assert drawn[-1][0]["value"] == kept


def test_both_failing_reports_the_current_solver_error():
    p, _ = panel()
    new, old = q.QuickLayoutError("not_converged"), q.QuickLayoutError("page_too_small")
    with pytest.raises(q.QuickLayoutError, match="not_converged"):
        q.guarded([p], solver(new, old), NEW_CAPS)


def test_clicking_again_does_not_switch_away_from_the_layout_on_screen():
    p, _ = panel()
    p.base = p.patches = answer(0.3)["panels"][0]["patches"]
    out = q.guarded([p], solver(answer(0.4, box=(0.0, 0.0, 120.0, 100.0)), answer(0.3)), NEW_CAPS)
    assert out["panels"][0]["patches"][0]["value"] == 0.3


def test_a_current_result_that_cannot_be_measured_falls_back(monkeypatch):
    p, _ = panel()
    real = q._shape

    def shape(panels, out, equal=None):
        if out["panels"][0]["patches"][0]["value"] == 0.4:
            raise q.QuickLayoutError("render_failed")
        return real(panels, out, equal)

    monkeypatch.setattr(q, "_shape", shape)
    out = q.guarded([p], solver(answer(0.4), answer(0.3)), NEW_CAPS)
    assert out["panels"][0]["patches"][0]["value"] == 0.3
    assert p.patches[0]["value"] == 0.3


def test_plots_authored_equal_must_stay_equal():
    """原稿两张子图等大、旧结果保住了，新结果拉成一大一小就不用它，即使最小的那张更大。"""

    def render(patches):
        sides = next((p["value"] for p in patches if p["prop"] == "side"), (0.3, 0.3))
        return {
            "manifest": {
                "size_mm": [100.0, 100.0],
                "elements": [
                    dict(gid="figure", role="figure", bbox=[0, 0, 1, 1]),
                    dict(gid="axes_0", role="axes", bbox=[0.05, 0.05, sides[0], sides[0]]),
                    dict(gid="axes_1", role="axes", bbox=[0.55, 0.05, sides[1], sides[1]]),
                ],
            }
        }

    p = q.Panel(key="k", rel_id="a.pdf", base=[], box=[0.0, 0.0, 100.0, 100.0], render=render)
    out = q.guarded([p], solver(answer((0.45, 0.35)), answer((0.3, 0.3))), NEW_CAPS)
    assert out["panels"][0]["patches"][0]["value"] == (0.3, 0.3)


@pytest.mark.parametrize("side, area, bad", [(25, 700, False), (14, 700, True), (25, 400, True)])
def test_fewer_overlaps_do_not_excuse_a_plot_too_small_to_read(side, area, bad):
    """少一处重叠可以换来稍小的图，但主绘图区不许缩到原来的一半以下。"""
    old = q.Shape(30, 900, 100, 1)
    assert q.worse(q.Shape(side, area, 100, 0), old) is bad


@pytest.mark.parametrize("side, noted", [(0.1, True), (0.4, False)])
def test_a_small_result_where_the_old_path_fails_says_so(side, noted):
    p, _ = panel()
    out = q.guarded([p], solver(answer(side), q.QuickLayoutError("not_converged")), NEW_CAPS)
    assert out.get("small_plot_mm") == (10.0 if noted else None)
    assert out.get("small_plot_ref") == ("k" if noted else None)
