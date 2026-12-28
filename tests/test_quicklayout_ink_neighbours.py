"""挪标注、挪图例时看得见同一块版面上的其它坐标轴，且文字不换到线的另一侧。"""

from __future__ import annotations

from tavotto.engine import layoutink as ink
from test_quicklayout_fonts import _el
from test_quicklayout_readability import NOTE, scene


def _flat(gid, y):
    """图幅坐标里的一条通长水平线（y 向下）。"""
    return dict(
        _el(gid, "line"),
        geometry={"paths": [{"points": [[0.1, y], [0.9, y]]}], "stroke_pt": 1},
    )


def _scene(note_box, *lines, axes=()):
    m = scene()
    keep = [e for e in m["elements"] if e["role"] != "line"]
    for e in keep:
        if e["gid"] == NOTE:
            e["bbox"] = list(note_box)
    m["elements"] = keep + list(axes) + list(lines)
    return m


def _rect(m, gid):
    return next(e for e in m["elements"] if e["gid"] == gid)["bbox"]


def _moved(m):
    """试移之后文字框在图幅里的上下沿；没动返回 None。"""
    _, changes = ink.inspect(m, plan=True)
    if NOTE not in changes:
        return None
    x, y, w, h = _rect(m, NOTE)
    top = y - changes[NOTE][1] * ink.PT / 100
    return top, top + h


def test_note_stays_on_its_side_of_a_reference_line():
    # 虚线在 0.50，文字压着它但主体在下方；下方紧挨另一条线，没有整框空位。
    m = _scene(
        [0.3, 0.495, 0.2, 0.04], _flat("axes_0.lines_0", 0.5), _flat("axes_0.lines_1", 0.545)
    )
    got = _moved(m)
    assert got is None or (got[0] + got[1]) / 2 > 0.5


def test_note_sees_the_data_of_a_twin_axis():
    own = _flat("axes_0.lines_0", 0.5)
    m = _scene([0.3, 0.49, 0.2, 0.04], own)
    twin = dict(_el("axes_1", "axes"), bbox=list(_rect(m, "axes_0")))
    alone = _moved(m)
    assert alone and alone[0] > 0.5  # 没有右轴时往下让开
    m["elements"] += [twin, _flat("axes_1.lines_0", 0.53)]
    got = _moved(m)
    assert got is None or got[1] < 0.53 or got[0] > 0.53


def test_note_is_not_pushed_under_an_inset():
    m = _scene([0.3, 0.49, 0.2, 0.04], _flat("axes_0.lines_0", 0.52))
    alone = _moved(m)
    assert alone and alone[1] < 0.52  # 没有插图时往上让开
    inset = dict(_el("axes_1", "axes"), bbox=[0.2, 0.3, 0.5, 0.18], inset_of="axes_0")
    m["elements"].append(inset)
    got = _moved(m)
    assert got is None or got[0] >= 0.48 or got[1] <= 0.3
