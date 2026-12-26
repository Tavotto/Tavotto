"""共用色条只在宿主并集的外面留一次位置，不能把中间的子图也当成装饰。"""

import pytest

from tavotto.engine import quicklayoutfig as q


def _analysis(plots, rect, ink, hosts, vertical):
    mains = [q.MainAxes(g, p, p, False) for g, p in plots.items()]
    bar = q.Colorbar("cb", rect, ink, hosts, vertical)
    return q.Analysis((120, 120), mains, [bar], [], [], [], "canvas")


@pytest.mark.parametrize(
    "side,rect,ink",
    [
        (0, [9, 20, 14, 90], [3, 19, 14, 91]),
        (1, [20, 9, 90, 14], [19, 3, 91, 14]),
        (2, [96, 20, 101, 90], [96, 19, 107, 91]),
        (3, [20, 96, 90, 101], [19, 96, 91, 107]),
    ],
)
def test_only_the_two_outside_panels_reserve_room(side, rect, ink):
    plots = {
        "a": [20, 20, 50, 50],
        "b": [60, 20, 90, 50],
        "c": [20, 60, 50, 90],
        "d": [60, 60, 90, 90],
    }
    a = _analysis(plots, rect, ink, list(plots), side in (0, 2))
    for m in a.mains:
        expected = list(m.plot)
        if m.gid in ("ac", "ab", "bd", "cd")[side]:
            expected[side] = ink[side]
        assert q.deco_ink(a, m) == expected
    # 排完后，色条自己的厚度和离宿主并集的间隙仍以毫米计。
    new = {g: [v * 0.8 for v in p] for g, p in plots.items()}
    axes, _ = q.follow(a, new)
    assert axes["cb"][side] == pytest.approx(rect[side] - (4 if side < 2 else 18))


def test_spanning_panel_does_not_charge_left_child_for_right_sibling():
    plots = {
        "a": [20, 20, 90, 50],
        "b": [20, 60, 50, 90],
        "c": [60, 60, 87, 90],
        "d": [110, 20, 119, 90],
    }
    a = _analysis(plots, [96, 20, 101, 90], [96, 19, 107, 91], list("abc"), True)
    # 下排右轴和上排右边相差 3 mm，只需留并集外面的 17 mm。
    assert [q.deco_ink(a, m)[2] for m in a.mains] == [107, 50, 104, 119]


def test_single_owner_keeps_its_own_wider_ink():
    a = _analysis({"a": [20, 20, 50, 50]}, [55, 20, 60, 50], [55, 18, 67, 52], ["a"], True)
    a.mains[0].ink = [12, 15, 70, 55]
    assert q.deco_ink(a, a.mains[0]) == [12, 15, 70, 55]
