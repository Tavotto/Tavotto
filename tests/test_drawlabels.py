"""压着东西的文字另找空处（ADR 0223 修订 2026-12-23）。"""

from __future__ import annotations

from tavotto.engine import drawlabels as dl

AREA = [0.0, 0.0, 100.0, 100.0]


def test_text_goes_to_the_free_side():
    target = [40.0, 40.0, 20.0, 10.0]
    above, below = [30.0, 20.0, 40.0, 19.5], [30.0, 50.5, 40.0, 20.0]
    box, _n, _b, gap = dl.seat([target], [(15.0, 4.0)], [(above, 1.0), (below, 1.0)], AREA)
    assert box[0] >= 60.0 or box[0] + 15.0 <= 40.0
    assert gap <= dl.LEAD_MM


def test_text_may_sit_inside_a_plain_shape():
    target = [40.0, 40.0, 30.0, 10.0]
    box, *_ = dl.seat([target], [(15.0, 4.0)], [(target, 1.0)], AREA, inside=True)
    assert dl.overlap(box, target) > 59.9


def test_text_stays_nearer_to_its_owner_than_to_others():
    target, other = [40.0, 40.0, 10.0, 10.0], [40.0, 24.0, 10.0, 10.0]
    box, *_ = dl.seat([target], [(9.0, 4.0)], [(target, 1.0), (other, 1.0)], AREA, rivals=[other])
    assert dl.apart(box, target) < dl.apart(box, other)


def test_a_thin_line_only_takes_the_room_it_runs_through():
    arrow = {"type": "arrow", "x": 0, "y": 0, "w": 50, "h": 50}
    arrow |= {"start": {"rx": 0, "ry": 0}, "end": {"rx": 1, "ry": 1}}
    got = dl.solid(arrow)
    corner = [40.0, 0.0, 10.0, 10.0]
    assert not any(dl.overlap(b, corner) for b in got) and len(got) > 40


def test_a_leader_does_not_cross_other_words():
    target = [40.0, 30.0, 4.0, 4.0]
    walls = [([20.0, 21.0, 50.0, 7.0], 4.0), ([20.0, 36.0, 50.0, 5.0], 4.0)]
    sides = [([20.0, 28.0, 19.0, 8.0], 4.0)]
    got, _n, near, gap = dl.seat([target], [(18.0, 3.0)], walls + sides, [0, 0, 100, 60])
    tail, tip = dl.lead(got, near)
    crossed = any(dl.overlap(d, r) for d in dl._dots([tail, tip]) for r, _k in walls + sides)
    assert gap <= dl.LEAD_MM or not crossed


def test_a_name_nearer_to_something_else_is_unclear():
    shell, core = [0, 10, 60, 12], [2, 14, 56, 4]
    above = [25, 5, 10, 4]
    assert dl.unclear(above, core, [shell]) and not dl.unclear(above, shell, [core])
    assert not dl.unclear([25, 14.5, 10, 3], core, [shell])  # 写在自己里面
    ground = [0, 0, 100, 100]
    assert not dl.unclear([10, 60, 8, 3], [20, 60, 8, 3], [ground])  # 都在大背景上


def test_a_leader_avoids_running_across_other_things():
    # 正上方要穿过一排东西，右侧同样远但没有遮挡
    target, area = [50, 50, 6, 6], [0, 0, 120, 120]
    ring = [[44, 44, 18, 4], [44, 58, 18, 4], [40, 44, 4, 18]]
    got, *_ = dl.seat([target], [(20, 4)], [(r, 1.0) for r in ring], area)
    tail, tip = dl.lead(got, target)
    assert not any(dl.overlap(d, r) for d in dl._dots([tail, tip]) for r in ring)
