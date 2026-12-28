"""旧版组件按框的中线分带认先后：高矮不同或差几毫米会认错，宿主换框重问一次。"""

from __future__ import annotations

import pytest

from tavotto.engine import quicklayout
from test_quicklayout import _grid_solver, _plan, _shrinking, licensed  # noqa: F401


def _old_component(seen):
    """组件 1.0.2 的认法：中线每 20 mm 一带，带内从左到右。版面照 `_grid_solver`。"""

    def solve(payload):
        seen.append([p["box"] for p in payload["panels"]])
        order = sorted(
            payload["panels"],
            key=lambda p: (round((p["box"][1] + p["box"][3] / 2) / 20.0), p["box"][0]),
        )
        return _grid_solver({**payload, "panels": order})

    return solve


def _panels(*boxes):
    out = []
    for key, box in zip("ab", boxes, strict=True):
        p = _shrinking(key, lambda _n, _w: 0.0)[0]
        p.box = list(box)
        out.append(p)
    return out


def _left_to_right(out):
    return [p["key"] for p in sorted(out["panels"], key=lambda p: (p["box"][1], p["box"][0]))]


@pytest.mark.parametrize(
    "boxes",
    [
        ([3, 6, 70, 50], [76, 3, 70, 50]),  # 手摆一排，左边低 3 mm
        ([0, 0, 90, 70], [93, 0, 45, 30]),  # 逐张添加：顶边对齐、高矮差一倍多
        ([20, 20, 60, 90], [20, 20, 90, 40]),  # 叠成一摞：按添加先后
    ],
)
def test_figures_keep_the_order_seen_on_the_canvas(licensed, boxes):  # noqa: F811
    out = _plan(_panels(*boxes), solver=_old_component([]), pro_caps=frozenset())
    assert _left_to_right(out) == ["a", "b"]


def test_a_correct_order_is_sent_as_it_is(licensed):  # noqa: F811
    boxes = ([3, 3, 70, 50], [76, 3, 70, 50])
    seen = []
    _plan(_panels(*boxes), solver=_old_component(seen), pro_caps=frozenset())
    assert seen[0] == [list(map(float, b)) for b in boxes]


@pytest.mark.parametrize(
    "boxes",
    [
        # 左右两张小的叠着放、右边一张大的：分栏拼贴，交给组件
        {"p1": [0, 0, 60, 40], "p2": [0, 43, 60, 40], "p3": [63, 20, 60, 90]},
        # 同一行左右叠着一半
        {"p1": [0, 0, 60, 40], "p2": [30, 0, 60, 40], "p3": [120, 0, 40, 40]},
    ],
)
def test_unclear_arrangements_are_left_to_the_component(boxes):
    assert quicklayout._canvas_order(boxes) is None


def test_a_failed_second_ask_keeps_the_first_result(licensed):  # noqa: F811
    solve, calls = _old_component([]), []

    def crash_on_second(payload):
        calls.append(1)
        if len(calls) == 2:
            raise quicklayout.prohost.ProUnavailable("timeout")
        return solve(payload)

    boxes = ([3, 6, 70, 50], [76, 3, 70, 50])
    out = _plan(_panels(*boxes), solver=crash_on_second, pro_caps=frozenset())
    assert len(calls) >= 2 and len(out["panels"]) == 2
