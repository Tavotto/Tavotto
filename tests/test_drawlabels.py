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
