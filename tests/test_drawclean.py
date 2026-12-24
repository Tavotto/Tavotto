"""整张图落地时的路径整理（`engine/drawclean.py`）：锚点数量与位置、一样东西一个对象、真箭头、圆角矩形。画面不变。"""

from __future__ import annotations

import math

import pytest

from tavotto.engine import drawclean, pathquality, scenecurves, svgdraw, vectorgeom

PAGE = {"w": 180, "h": 120}


def _draw(body: str) -> list[dict]:
    return svgdraw.to_objects(f"<svg viewBox='0 0 180 120'>{body}</svg>", PAGE)


def _line(o: dict) -> list:
    return [p for s in vectorgeom.path_to_mm(o) for p in scenecurves.flatten(s)]


def test_anchors_sit_on_the_bulge_and_the_curve_does_not_move():
    (o,) = _draw("<path d='M20 60 C40 20 80 20 100 60' fill='none' stroke='#000'/>")
    nodes = vectorgeom.path_to_mm(o)[0]["nodes"]
    assert [n["p"] for n in nodes][1] == pytest.approx((60, 30), abs=1e-3)
    assert nodes[1]["smooth"] and len(nodes) == 3
    assert pathquality.check_path(o)["issues"] == []
    for x, y in _line(o):  # 每个点都还在原来那条曲线上
        near = min(
            math.dist((x, y), (20 * u**3 + 120 * u * u * t + 240 * u * t * t + 100 * t**3,
                               60 * u**3 + 60 * u * u * t + 60 * u * t * t + 60 * t**3))
            for t in (i / 2000 for i in range(2001))
            for u in (1 - t,)
        )  # fmt: skip
        assert near < 0.05


def test_spare_anchors_go_and_corners_stay():
    (o,) = _draw(
        "<path d='M10 10 L20 10 L30 10 L30 10 L50 10 L60 40 L10 40 L10 10' fill='#123456'/>"
    )
    (sub,) = o["subpaths"]
    assert sub["closed"] and len(sub["nodes"]) == 4


def test_a_petal_that_returns_to_its_start_is_kept():
    (o,) = _draw(
        "<path d='M40 40C40 20 60 20 40 40C20 60 40 70 40 40L80 60' fill='none' stroke='#000'/>"
    )
    assert min(p[1] for p in _line(o)) < 27 and max(p[1] for p in _line(o)) > 57


def test_a_smooth_joint_is_marked_smooth_and_a_corner_is_not():
    (o,) = _draw("<path d='M10 50 C10 40 20 30 30 30 S50 40 50 50 S60 20 70 20' fill='none' stroke='#000'/>")  # fmt: skip
    flags = {
        tuple(round(v, 1) for v in n["p"]): n["smooth"] for n in vectorgeom.path_to_mm(o)[0]["nodes"]
    }  # fmt: skip
    assert flags[(30.0, 30.0)] is True and flags[(10.0, 50.0)] is False
    (o,) = _draw("<path d='M10 50 Q20 20 30 50 Q40 20 50 50' fill='none' stroke='#000'/>")
    mid = [n for n in vectorgeom.path_to_mm(o)[0]["nodes"] if n["p"][0] == pytest.approx(30)]
    assert mid[0]["smooth"] is False


def test_separate_things_in_one_path_become_separate_objects():
    got = _draw("<path d='M10 10H40M10 20H40M10 30 L25 35 L40 30' fill='none' stroke='#000'/>")
    assert [o["type"] for o in got] == ["arrow", "arrow", "path"]
    # 有孔的、细小的纹理仍是一个
    assert len(_draw("<path d='M10 10H50V50H10Z M20 20V40H40V20Z' fill='#abcdef'/>")) == 1
    assert len(_draw("<path d='M10 10h2M14 10h2M18 10h2M22 10h2' stroke='#000' fill='none'/>")) == 1


def _arrow(x: float, tail: str = "") -> str:
    return f"<g id='a{x}'><path d='M{x} 10V30' stroke='#c00000' stroke-width='1' fill='none'/><path d='M{x - 1.7} 30h3.4L{x} 34Z' fill='#c00000'/>{tail}</g>"


def test_a_line_and_its_triangle_become_one_arrow_with_the_tip_in_place():
    (o,) = _draw(_arrow(20))
    assert (o["type"], o["headEnd"], o.get("headSizeEnd")) == ("arrow", "triangle", None)
    tip = (o["x"] + o["end"]["rx"] * o["w"], o["y"] + o["end"]["ry"] * o["h"])
    assert tip == pytest.approx((20, 34), abs=0.02)


def test_several_shafts_and_heads_written_together_pair_up():
    got = _draw(
        "<g id='heat'><path d='M10 10V30M20 10V30M30 10V30' stroke='#c00' stroke-width='1' fill='none'/>"
        "<path d='M8.3 30h3.4L10 34ZM18.3 30h3.4L20 34ZM28.3 30h3.4L30 34Z' fill='#c00'/></g>"
    )
    assert [(o["type"], o["headEnd"]) for o in got] == [("arrow", "triangle")] * 3


def test_a_curved_arrow_keeps_its_head_on_the_path():
    (o,) = _draw(
        "<g id='c'><path d='M20 60 C20 40 30 30 50 30' stroke='#00c' stroke-width='1' fill='none'/>"
        "<path d='M50 28.3V31.7L54 30Z' fill='#00c'/></g>"
    )
    assert o["type"] == "path" and o["headEnd"] == "triangle"
    assert vectorgeom.path_to_mm(o)[0]["nodes"][-1]["p"] == pytest.approx((54, 30), abs=1e-3)


@pytest.mark.parametrize(
    "head",
    [
        "<path d='M18.3 30h3.4L20 34Z' fill='#0000c0'/>",  # 颜色不同
        "<path d='M18.3 50h3.4L20 54Z' fill='#c00000'/>",  # 不挨着
        "<path d='M16 30h8L20 32Z' fill='#c00000'/>",  # 又扁又宽，不像原生的头
        "<path d='M30 28.3v3.4L34 30Z' fill='#c00000'/>",  # 朝向别处
    ],
)
def test_a_triangle_that_is_not_this_lines_head_is_left_alone(head):
    line = "<path d='M20 10V30' stroke='#c00000' stroke-width='1' fill='none'/>"
    got = _draw(f"<g id='x'>{line}{head}</g>")
    assert len(got) == 2 and got[0]["headEnd"] == "none"


_SHAFT = "<path d='M50 10V30' stroke='#c00000' stroke-width='1' fill='none'/>"
_HEAD = "<path d='M48.3 30h3.4L50 34Z' fill='#c00000'/>"
_OVER = "<rect x='40' y='20' width='20' height='20' fill='#abcdef'/>"


@pytest.mark.parametrize("parts", [(_SHAFT, _OVER, _HEAD), (_HEAD, _OVER, _SHAFT)])
def test_a_head_is_not_moved_across_something_that_overlaps_it(parts):
    got = _draw(f"<g id='x'>{''.join(parts)}</g>")
    assert len(got) == 3
    assert all((o.get("headEnd") or "none") == "none" for o in got)


def test_something_elsewhere_between_shaft_and_head_does_not_stop_the_join():
    far = "<rect x='90' y='20' width='20' height='20' fill='#abcdef'/>"
    got = _draw(f"<g id='x'>{_SHAFT}{far}{_HEAD}</g>")
    assert [o.get("headEnd") for o in got if o["type"] == "arrow"] == ["triangle"]


@pytest.mark.parametrize("join", [None, "bevel", "round"])
def test_a_native_rect_keeps_its_corners_and_dash_ends(join):
    attr = f" stroke-linejoin='{join}'" if join else ""
    (o,) = _draw(
        "<path d='M20 30H60V50H20Z' fill='#dde' stroke='#234' stroke-width='2' "
        f"stroke-dasharray='4 2'{attr}/>"
    )
    assert (o["type"], o["lineCap"]) == ("shape", "butt")
    assert o.get("lineJoin", "round") == (join or "miter")  # SVG 缺省尖角，原生形状缺省圆角


def test_an_outlined_arrow_keeps_both_layers():
    halo = (
        "<path d='M20 10V30' stroke='#ffffff' stroke-width='2' fill='none'/>"
        "<path d='M17 29.4h6L20 35Z' fill='#ffffff'/>"
    )
    got = _draw(f"<g id='x'>{halo}<path d='M20 10V30' stroke='#c00000' stroke-width='1' fill='none'/><path d='M18.3 30h3.4L20 34Z' fill='#c00000'/></g>")  # fmt: skip
    assert len(got) == 4


def test_a_rounded_rect_is_a_native_rect_with_a_radius_and_the_same_edge():
    (o,) = _draw(
        "<rect x='20' y='30' width='40' height='20' rx='3' fill='#dde' stroke='#234' stroke-width='1'/>"
    )
    assert (o["type"], o["shape"], o["cornerRadius"]) == ("shape", "rect", pytest.approx(3))
    assert o["strokeAlign"] == "center"  # 骑在边上，与 SVG 相同；缺省画在框里会小半个线宽
    (o,) = _draw(
        "<rect x='20' y='30' width='40' height='20' rx='6' ry='2' fill='#dde'/>"
    )  # 不是圆弧
    assert o["type"] == "path"


def test_nearly_smooth_handles_are_lined_up_and_real_corners_stay():
    def node(deg, length=4.0):
        t = math.radians(deg)
        out = (10 + length * math.cos(t), 10 + length * math.sin(t))
        return {"p": (10.0, 10.0), "in": (7.0, 10.0), "out": out}

    def lined(n):
        sub = drawclean._mark_smooth(drawclean._line_up({"closed": False, "nodes": [n]}))
        return sub["nodes"][0]

    got = lined(node(6))
    assert got["smooth"] is True
    # 两侧长度不变、画面挪动看不出来
    assert math.dist(got["p"], got["in"]) == pytest.approx(3) and math.dist(
        got["p"], got["out"]
    ) == pytest.approx(4)
    assert math.dist(got["out"], node(6)["out"]) * 4 / 9 <= drawclean._UNSEEN_MM
    corner = node(40)
    assert lined(dict(corner)) == {**corner, "smooth": False}
    far = node(9, 60.0) | {"in": (-50.0, 10.0)}  # 手柄很长：对齐会看得出来，不动
    assert lined(dict(far))["out"] == far["out"]
