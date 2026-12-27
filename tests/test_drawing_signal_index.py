"""方向与文字用同一层序检查。索引只可提速，不可改变遮挡边界和反馈次序。"""

from __future__ import annotations

from random import Random

import pytest

from tavotto.engine import drawindex, drawink, svgdraw


def windows(a, b):
    return min(a[2], b[2]) >= max(a[0], b[0]) and min(a[3], b[3]) >= max(a[1], b[1])


@pytest.mark.parametrize("total", [0, 1, 2, 13, 32, 129, 541])
def test_closed_queries_follow_paint_order_across_ties_empty_pages_and_replacements(total):
    rng = Random(678)

    def box():
        x, y = rng.randrange(-5, 10), rng.randrange(-5, 10)
        return x, y, x + rng.randrange(8), y + rng.randrange(8)

    items = [(i, box()) for i in range(total)]
    index = drawindex.Layers(items, lambda item: item[1])
    for _ in range(90):
        if total:
            i = rng.randrange(total)
            items[i] = (i, box())
            index.changed(i)
        probe = box()
        assert list(index.front_to_back(probe)) == [
            item for item in reversed(items) if windows(item[1], probe)
        ]


def test_signal_queries_use_closed_boundaries_even_where_pairing_tolerates_a_tiny_overlap():
    layers = [(1, 1, 2, 2), (1.999, 1, 3, 3), (2, 2, 2, 2)]
    index = drawindex.Layers(layers, tuple)
    assert not index.blocked(0, 2)
    assert list(index.front_to_back(layers[0])) == layers[::-1]


def test_lots_of_separate_labels_skip_unrelated_pairs_without_reordering_notices(monkeypatch):
    page = {"w": 180, "h": 120}
    s = "<svg viewBox='0 0 180 120'><text x='6' y='8' font-size='2.4'>H</text></svg>"
    (label,) = svgdraw.to_objects(s, page)
    labels = [
        {**label, "x": 6 + 8 * (i % 20), "y": 4 + 6 * (i // 20), "id": str(i)} for i in range(360)
    ]
    labels.extend([{**labels[173], "text": t, "id": t} for t in ("B", "C", "D")])
    # 旧的成对精查用作独立判据。这里关心精查次数，不给慢机器设墙钟门槛。
    original = drawink._Ink.overlaps
    calls = 0

    def counted(a, b):
        nonlocal calls
        calls += 1
        return original(a, b)

    monkeypatch.setattr(drawink._Ink, "overlaps", counted)
    assert svgdraw.findings(labels, page, most=4) == [
        "「H」与「B」重叠",
        "「H」与「C」重叠",
        "「H」与「D」重叠",
        "「B」与「C」重叠",
    ]
    assert calls < len(labels)
