"""立体堆叠、密排截面与明暗（ADR 0223 修订 2026-12-23）。"""

from __future__ import annotations

import pytest

from tavotto.engine import packing, styletokens as st


def test_a_stack_is_painted_back_to_front():
    pts = packing.stack(5, 5, 1, 2.0)
    assert len(pts) == 25 and [p[1] for p in pts] == sorted(p[1] for p in pts)


def test_units_nobody_can_see_are_left_out():
    whole, shown = 10 * 10 * 6, len(packing.stack(10, 10, 6, 2.0))
    assert 2 * 100 < shown < whole * 0.6


def test_sparse_units_are_the_same_every_time():
    a = packing.stack(10, 10, 1, 2.0, 0.2, "x")
    assert 5 < len(a) < 40 and a == packing.stack(10, 10, 1, 2.0, 0.2, "x")
    assert a != packing.stack(10, 10, 1, 2.0, 0.2, "y")


def test_a_packed_section_follows_the_heights():
    pts = packing.pack([2, 6, 2], 13, 2.0)
    top = {round(x): min(q[1] for q in pts if abs(q[0] - x) < 1.1) for x, _y in pts}
    assert top[12] < top[0] and min(p[1] for p in pts) == pytest.approx(-5 * 2 * packing.ROW)


@pytest.mark.parametrize(
    ("raw", "want"),
    [
        ({"stack": [99, 5, 3], "keep": 2}, {"stack": [24, 5, 3], "keep": 1.0}),
        ({"pack": 12, "heights": [3, -1]}, {"pack": 12, "heights": [3.0, 0.0]}),
        ({"stack": [3, 3]}, None),
        ({"pack": 12}, None),
        ("x", None),
    ],
)
def test_specs_are_cleaned(raw, want):
    assert packing.clean(raw) == want


@pytest.mark.parametrize("shade", st.SHADES)
def test_every_shade_is_a_gradient_the_canvas_can_read(shade):
    from tavotto.rendercore import geometry

    assert geometry.read_gradient(st.shaded("#91B5CF", shade))
    assert st.shaded("none", shade) is None


def test_shading_follows_a_colour_change_but_a_hand_made_one_stays():
    ref = {"fill": {"ref": "roles.accent.fill", "v": "#DA7452"}}
    mine = {"kind": "linear", "from": [0, 0], "to": [1, 0], "stops": []}
    objs = [
        {
            "id": "a",
            "fill": "#DA7452",
            "fillGradient": st.shaded("#DA7452", "ball"),
            "styleRefs": ref,
        },
        {
            "id": "b",
            "fill": "#DA7452",
            "fillGradient": mine,
            "styleRefs": {"fill": dict(ref["fill"])},
        },
    ]
    st.apply_token_change(objs, {"roles.accent.fill": "#DA7452"}, {"roles.accent.fill": "#336699"})
    assert objs[0]["fillGradient"] == st.shaded("#336699", "ball")
    assert objs[1]["fillGradient"] == mine


def test_a_wide_slab_lies_flat():
    pts = packing.stack(12, 4, 3, 2.0)
    _x, _y, w, h = packing.extent(pts, 2.0)
    assert w > 3 * h  # 横放的板，不是一根斜条
    front = [p for p in pts if abs(p[1] - max(q[1] for q in pts)) < 1e-6]
    assert len(front) == 12
