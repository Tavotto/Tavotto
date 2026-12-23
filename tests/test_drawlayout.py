"""部件之间的位置关系求解与图内复用（ADR 0223 修订 2026-12-23）。"""

from __future__ import annotations

import pytest

from tavotto.engine import drawlayout as dl

A, B, C = [10.0, 10.0, 40.0, 10.0], [13.0, 24.0, 30.0, 8.0], [90.0, 50.0, 6.0, 6.0]


def _solve(rules, **boxes):
    return dl.solve(boxes, dl.clean(rules, lambda n: n if n in boxes else None))


def _rule(rule, *parts, **over):
    return {"rule": rule, "parts": list(parts), **over}


@pytest.mark.parametrize(
    ("rule", "want"),
    [
        (_rule("touch", "a", "b", side="s"), [13, 20, 30, 8]),
        (_rule("touch", "a", "b", side="e", gap_mm=2), [52, 24, 30, 8]),
        (_rule("align", "a", "b", edge="right"), [20, 24, 30, 8]),
        (_rule("align", "a", "b", edge="centerY"), [13, 11, 30, 8]),
        (_rule("same_size", "a", "b", axis="h"), [13, 23, 30, 10]),
        (_rule("inside", "a", "b", margin_mm=2), [16.75, 12, 22.5, 6]),
    ],
)
def test_the_first_part_stays_and_the_others_follow(rule, want):
    now, unmet = _solve([rule], a=A, b=B)
    assert unmet == [] and now["a"] == A and now["b"] == pytest.approx(want)


def test_equal_spacing_keeps_both_ends():
    mid = [52.0, 24.0, 12.0, 8.0]
    now, _ = _solve([_rule("spread", "a", "b", "c", axis="x")], a=A, b=mid, c=C)
    assert (now["a"], now["c"]) == (A, C)
    assert now["b"][0] - 50 == pytest.approx(90 - now["b"][0] - 12)


def test_rules_hold_together():
    rules = [
        _rule("align", "a", "b", edge="centerX"),
        _rule("same_size", "a", "b", axis="w"),
        _rule("touch", "a", "b", "c", side="s"),
    ]
    now, unmet = _solve(rules, a=A, b=B, c=C)
    assert unmet == [] and now["b"] == pytest.approx([10, 20, 40, 8]) and now["c"][1] == 28


def test_a_contradiction_costs_only_the_least_important_rule():
    rules = [_rule("align", "a", "b", edge="top"), _rule("touch", "a", "b", side="s")]
    now, unmet = _solve(rules, a=A, b=B)
    assert [r["rule"] for r in unmet] == ["align"] and now["b"][1] == 20


def test_what_is_inside_a_part_moves_with_it():
    now, _ = _solve([_rule("align", "a", "b", edge="left")], a=A, b=B, dot=[20.0, 26.0, 4.0, 4.0])
    assert now["dot"] == pytest.approx([17, 26, 4, 4])


@pytest.mark.parametrize(
    "raw", [None, "x", [1], [_rule("glue", "a", "b")], [_rule("touch", "a", "b")]]
)
def test_unreadable_rules_are_ignored(raw):
    assert _solve(raw, a=A, b=B) == ({"a": A, "b": B}, [])


def test_refit_moves_scales_and_mirrors():
    items = [
        {"kind": "curve", "name": "a", "points": [[0, 0], [10, 5, "corner"]]},
        {"kind": "shape", "name": "a·2", "at": [2, 5], "size_mm": 3, "cornerRadius": 1},
        {
            "kind": "shape",
            "name": "a·3",
            "shape": "rect",
            "at": [2, 5],
            "size_mm": [4, 2],
            "rotationDeg": 30,
        },
        {
            "kind": "shape",
            "name": "a·4",
            "size_mm": 1,
            "repeat": {"along": "a", "count": 3, "side_mm": 2},
        },
    ]
    curve, dot, bar, row = dl.refit(items, [0, 0, 10, 10], [100, 0, 20, 20], "x")
    assert curve["points"] == [[120, 0], [100, 10, "corner"]]
    assert dot["at"] == [116, 10] and dot["size_mm"] == 6
    assert bar["rotationDeg"] == -30 and row["repeat"]["side_mm"] == -4
    assert dl.refit(items, [0, 0, 10, 10], [0, 0, 10, 10]) is items
    wide = dl.refit(items, [0, 0, 10, 10], [0, 0, 30, 10])
    assert wide[1]["size_mm"] == 3  # 圆仍是圆


def test_mirroring_twice_is_the_original():
    items = [
        {
            "kind": "shape",
            "name": "t",
            "shape": "triangle",
            "at": [2, 5],
            "size_mm": [4, 2],
            "rotationDeg": 20,
        }
    ]
    box = [0.0, 0.0, 10.0, 10.0]
    for way in ("x", "y", "xy"):
        assert dl.refit(dl.refit(items, box, box, way), box, box, way) == items


def test_cells_fill_the_box():
    got = dl.cells([0, 0, 22, 10], 3, 1, [2, 5])
    assert got == [[0, 0, 6, 10], [8, 0, 6, 10], [16, 0, 6, 10]]
    assert all(c[2] > 0 for c in dl.cells([0, 0, 10, 10], 4, 4, [50, 50]))
