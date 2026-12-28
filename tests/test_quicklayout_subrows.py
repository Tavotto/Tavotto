"""跨格组图 ABB / ACD 中，C 和 D 是左右相邻的子图。"""

import pytest

from tavotto.engine import quicklayoutfig as q

BOXES = {
    "a": [10, 10, 50, 110],
    "b": [60, 10, 170, 50],
    "c": [60, 60, 110, 110],
    "d": [120, 60, 170, 110],
}


def _analysis(**changes):
    boxes = BOXES | changes
    mains = [q.MainAxes(g, list(p), list(p), False) for g, p in boxes.items()]
    return q.Analysis((180, 120), mains, [], [], [], [], "move")


def _bad(a):
    return {
        x["metric"] for x in q.check(a, gap=2, padding=2, subrows=[["c", "d"]], label_grid=True)
    }


def test_subrows_are_physical_neighbours_not_creation_order():
    a = _analysis()
    a.mains.reverse()
    assert q.find_subrows(a.mains) == [["c", "d"]]
    assert not _bad(a)
    # 两个正常的堆叠列，或有重叠而归属不清的轴，都不下指令。
    assert not q.find_subrows(_analysis(b=[60, 10, 110, 50]).mains)
    assert not q.find_subrows(_analysis(c=[60, 60, 130, 110]).mains)


@pytest.mark.parametrize(
    "changes,metric",
    [
        ({"d": [111, 60, 170, 110]}, "gap"),
        ({"d": [120, 63, 170, 110]}, "align_top"),
        ({"d": [120, 60, 170, 109]}, "align_bottom"),
        ({"d": BOXES["c"], "c": BOXES["d"]}, "gap"),
        ({"c": [60, 55, 170, 80], "d": [60, 85, 170, 110]}, "gap"),
        ({"b": [60, 10, 170, 59]}, "gap"),
        ({"c": [60, 60, 121, 110]}, "overlap"),
    ],
)
def test_verification_uses_the_redrawn_children(changes, metric):
    assert metric in _bad(_analysis(**changes))


def test_subrow_letters_share_a_baseline_but_not_a_left_edge():
    a = _analysis()
    a.labels = [
        q.Label(g + ".letter", [x, y - 6, x + 2, y - 3], (0, 0), i, g)
        for i, (g, (x, y, _, _)) in enumerate(BOXES.items())
    ]
    assert not _bad(a)
    a.labels[-1].rect[1] -= 1
    assert "label_offset" in _bad(a)


def test_four_in_one_row_is_not_the_original_mosaic():
    a = _analysis(
        a=[10, 10, 40, 110], b=[50, 10, 80, 110], c=[90, 10, 120, 110], d=[130, 10, 170, 110]
    )
    assert "subrows" in _bad(a)


def test_minimum_width_uses_only_the_colliding_tick_centres_on_the_same_axis():
    a = _analysis()
    labels = {
        "c.xticklabels_0": [0.4, 0.93, 0.04, 0.02],
        "c.xticklabels_1": [0.43, 0.93, 0.04, 0.02],
        "c.xlabel": [0.41, 0.93, 0.04, 0.02],
        "d.xticklabels_1": [0.43, 0.93, 0.04, 0.02],
    }
    m = {"elements": [{"gid": k, "bbox": v} for k, v in labels.items()]}
    required = q.tick_minimums(a, m, [("c.xticklabels_0", "c.xticklabels_1")])
    assert required["c"] == pytest.approx(50 * (7.2 + 0.3) / 5.4, abs=0.001)
    assert not q.tick_minimums(
        a, m, [("c.xticklabels_0", "d.xticklabels_1"), ("c.xlabel", "c.xticklabels_1")]
    )


def test_projection_retries_only_on_same_axis_tick_clashes():
    a = q.MainAxes("a", [10, 10, 90, 90], [9, 10, 94, 92], True)
    b = q.MainAxes("b", [120, 10, 200, 90], [115, 10, 202, 94], True)
    a.projected = True
    analysis = q.Analysis((225, 110), [a, b], [], [], [], [], "canvas")
    assert q.deco_ink(analysis, b) == b.ink
    assert q.deco_ink(analysis, a)[0] < a.ink[0]
    pairs = [
        ("a.xticklabels_0", "a.xticklabels_1"),
        ("a.xticklabels_0", "a.xticklabels_2"),
        ("b.xticklabels_0", "b.xticklabels_1"),
    ]
    assert q.projection_widths(analysis, pairs, {}) == {"a": 65.6}
    assert not q.projection_widths(analysis, pairs, {"a": 3})
    assert not q.projection_widths(
        analysis,
        [
            ("a.xticklabels_0", "b.xticklabels_1"),
            ("a.xticklabels_0", "a.yticklabels_1"),
            ("a.zlabel", "a.zticklabels_1"),
        ],
        {},
    )


def test_vertical_tick_clearance_is_measured_in_mm_and_ignores_equal_axes():
    a = _analysis()
    labels = {
        "c.yticklabels_0": [0.4, 0.65, 0.04, 0.04],
        "c.yticklabels_1": [0.4, 0.68, 0.04, 0.04],
    }
    m = {"elements": [{"gid": g, "bbox": b} for g, b in labels.items()]}
    pairs = [tuple(labels)]
    proposed = q.tick_minimums(a, m, pairs, vertical=True)
    assert proposed["c"] == pytest.approx(50 * (4.8 + 0.3) / 3.6, abs=0.001)
    assert not q.tick_minimums(a, m, pairs, vertical=False)
    a.mains[2].equal = True
    assert not q.tick_minimums(a, m, pairs, vertical=True)


def test_projection_near_a_tick_threshold_uses_the_previous_readable_width():
    p = q.MainAxes("p", [1, 1, 72, 72], [1, 1, 72, 72], True)
    p.projected = True
    a = q.Analysis((180, 120), [p], [], [], [], [], "canvas")
    pairs = [("p.xticklabels_0", "p.xticklabels_1")]
    out = q.projection_widths(a, pairs, {}, readable={"p": 70.65})
    assert 70.55 <= out["p"] <= 70.65
    assert q.projection_widths(a, pairs, {}, readable={"p": 75}) == {"p": 58.22}


def test_projection_retries_the_fitted_width_once_before_searching_again():
    p = q.MainAxes("p", [1, 1, 72, 72], [1, 1, 72, 72], True)
    p.projected = True
    a = q.Analysis((85, 77), [p], [], [], [], [], "canvas")
    pairs = [("p.xticklabels_0", "p.xticklabels_1")]
    assert q.projection_widths(a, pairs, {}, fitted={"p": 53.64}) == {"p": 53.64}
    assert q.projection_widths(a, pairs, {"p": 1}, fitted={"p": 53.64}) == {"p": 58.22}
    assert q.projection_widths(a, pairs, {}, fitted={"p": 11}) == {"p": 58.22}


def test_spanning_projection_label_can_follow_its_own_top_but_not_float():
    a = _analysis(a=[10, 40, 50, 80])
    projected = a.mains[0]
    projected.equal = True
    projected.row_peers = ("b", "c", "d")
    a.labels = [
        q.Label(
            m.gid + ".letter",
            [m.plot[0], m.plot[1] - 3.4, m.plot[0] + 2, m.plot[1] - 0.4],
            (0, 0),
            i,
            m.gid,
        )
        for i, m in enumerate(a.mains)
    ]
    assert not _bad(a)
    a.labels[0].rect = [10, 25, 12, 28]
    assert "label_offset" in _bad(a)
    a.labels[0].rect = [10, 6.6, 12, 9.6]  # 旧组件与首行对齐也有效。
    assert not _bad(a)


@pytest.mark.parametrize("vertical", [True, False])
def test_tick_floor_for_attached_axes_uses_only_hosts_and_the_bar_long_dimension(vertical):
    a = _analysis()
    a.mains[0].twins = ["twin"]
    a.colorbars = [q.Colorbar("bar", [], [], ["c", "d"], vertical)]
    dim = "y" if vertical else "x"
    labels = {
        f"{g}.{dim}ticklabels_{i}": [0.4 + i * 0.02, 0.65 + i * 0.02, 0.04, 0.04]
        for g in ["bar", "twin", "other"]
        for i in [0, 1]
    }
    m = {"elements": [{"gid": g, "bbox": b} for g, b in labels.items()]}
    pairs = [(f"{g}.{dim}ticklabels_0", f"{g}.{dim}ticklabels_1") for g in ["bar", "twin", "other"]]
    proposed = q.tick_minimums(a, m, pairs, vertical=vertical)
    assert set(proposed) == {"a", "c", "d"}
    ratio = 2 + 0.3 / (2.4 if vertical else 3.6)
    assert proposed["c"] == proposed["d"] == pytest.approx(50 * ratio, abs=0.001)
    assert proposed["a"] == pytest.approx((100 if vertical else 40) * ratio, abs=0.001)
    a.colorbars[0].vertical = not vertical
    assert set(q.tick_minimums(a, m, pairs, vertical=vertical)) == {"a"}


def test_only_the_free_space_between_real_tick_labels_counts_for_subrows():
    a = _analysis(b=[60, 10, 90, 50], c=[60, 60, 72, 110], d=[78, 60, 90, 110])
    assert not q.crowded_subrow(a, 2)
    a.mains[-1].ink[0] -= 9
    assert q.crowded_subrow(a, 2)
    a.mains.reverse()
    assert q.crowded_subrow(a, 2)
    assert not q.crowded_subrow(_analysis(b=[60, 10, 110, 50]), 100)


def test_tick_reserve_uses_maximum_mm_of_both_rounds_and_only_changed_sides():
    a = _analysis()
    a.group_of = {m.gid: m.gid for m in a.mains}
    prev = {m.gid: m for m in _analysis().mains}
    prev["b"].ink[0] -= 12
    prev["b"].ink[3] += 2
    a.mains[1].ink[0] -= 7
    a.mains[1].ink[1] -= 0.07
    a.mains[1].ink[3] += 4
    reserve = {}
    assert q.ink_shifted(a, prev, reserve)
    assert reserve == {"b": [12, 0, 0, 4]}
    b = q.solver_input(a, a.group_of, clearance=reserve)[1]
    assert b["deco_ink"] == pytest.approx([48 / 180, 9.93 / 120, 170 / 180, 54 / 120], abs=1e-6)
    assert b["ink"][0] == pytest.approx(53 / 180, abs=1e-6)
    assert not q.ink_shifted(a, {m.gid: m for m in a.mains}, reserve)
    assert reserve == {"b": [12, 0, 0, 4]}


@pytest.mark.parametrize("side", [0, 1, 2, 3])
def test_subthreshold_text_movement_counts_once_per_track_and_accumulates(side):
    boxes = {
        "a": [10, 10, 50, 50],
        "b": [60, 10, 100, 50],
        "c": [10, 60, 50, 100],
        "d": [60, 60, 100, 100],
    }
    previous = {m.gid: m for m in _analysis(**boxes).mains}
    current = _analysis(**boxes)
    by = {m.gid: m for m in current.mains}
    # 两个并列的 y 刻度各多占 0.15 mm，同一行只让出一份高度。
    change = -0.15 if side < 2 else 0.15
    peer, other = ("b", "c") if side % 2 else ("c", "b")
    for gid in ("a", peer):
        by[gid].ink[side] += change
    assert not q.ink_shifted(current, previous)
    by[other].ink[side] += change
    assert q.ink_shifted(current, previous)
    assert q.ink_shifted(_analysis(**boxes), by)
    # 另一幅图原本就留了更大的空间，行的边界没有变化。
    for axes in (previous, by):
        axes["d"].ink[side] += 2 * change
    assert not q.ink_shifted(current, previous)


def test_same_track_opposite_margins_can_accumulate_but_roundoff_does_not():
    prev = _analysis()
    a = _analysis()
    original = {m.gid: m for m in prev.mains}
    for m in a.mains:
        m.ink[1] -= 0.015
        m.ink[3] += 0.015
    assert not q.ink_shifted(a, original)
    for m in a.mains:
        m.ink[1] -= 0.11
        m.ink[3] += 0.11
    assert q.ink_shifted(a, original)


def test_mixed_aspect_near_threshold_leaves_room_for_position_rounding():
    before = _analysis()
    current = _analysis()
    previous = {m.gid: m for m in before.mains}
    current.mains[1].ink[1] -= 0.1967
    assert not q.ink_shifted(current, previous)
    current.mains[1].equal = True
    assert q.ink_shifted(current, previous)
    # 重试用的文字预留仍按实测差值，不能把舍入误差积存进净边距。
    reserve = {}
    assert not q.ink_shifted(current, previous, reserve)
    assert not reserve
    current.mains[1].ink[1] += 0.08
    assert not q.ink_shifted(current, previous)
