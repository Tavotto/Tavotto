"""同一份脚本里各子图的同名同位标注：一起挪同样的量，或者都不挪。"""

from __future__ import annotations

from tavotto.engine import layoutink as ink
from test_quicklayout_fonts import _el

GIDS = ("axes_0", "axes_1")


def _panels(*line_y, extra=()):
    """两个并排子图，相同相对位置各有一个「(100)」。`line_y` = 各自那条水平线（图幅坐标）。"""
    elements = []
    for i, (gid, y) in enumerate(zip(GIDS, line_y, strict=True)):
        left = 0.05 + 0.5 * i
        note = _el(f"{gid}.texts_0", "text", text="(100)", fontsize=7)
        note.update(offset_pt=[0, 0], bbox=[left + 0.15, 0.49, 0.1, 0.02])
        line = dict(
            _el(f"{gid}.lines_0", "line"),
            geometry={"paths": [{"points": [[left, y], [left + 0.4, y]]}], "stroke_pt": 1},
        )
        elements += [dict(_el(gid, "axes"), bbox=[left, 0.05, 0.4, 0.9]), note, line]
    return {"size_mm": [100, 100], "elements": elements + list(extra)}


def test_a_family_moves_by_one_shared_offset_even_when_only_one_member_is_crossed():
    _, changes = ink.inspect(_panels(0.5, 0.8), plan=True)
    assert set(changes) == {f"{g}.texts_0" for g in GIDS}
    assert changes["axes_0.texts_0"] == changes["axes_1.texts_0"]


def test_a_family_stays_put_when_one_member_has_no_room():
    # 右图那条线上下都封住，左图单独挪会让两格标注高低不一。
    walls = [
        dict(
            _el(f"axes_1.lines_{i}", "line"),
            geometry={"paths": [{"points": [[0.55, y], [0.95, y]]}], "stroke_pt": 1},
        )
        for i, y in enumerate((0.47, 0.485, 0.515, 0.53, 0.55, 0.45, 0.43, 0.57), start=1)
    ]
    hits, changes = ink.inspect(_panels(0.5, 0.5, extra=walls), plan=True)
    assert not changes and ("axes_0.texts_0", "axes_0.lines_0") in hits


def test_a_hand_moved_member_holds_the_whole_family():
    m = _panels(0.5, 0.5)
    patch = [{"gid": "axes_1.texts_0", "prop": "offset_pt", "value": [0, 0]}]
    assert ink.inspect(m, patch, plan=True)[1] == {}
