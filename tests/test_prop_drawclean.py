"""属性测试：整张图落地时的路径整理（`engine/drawclean.tidy_paths`）换表达、不换画面（ADR 0223）。

任意 SVG 路径（直线、三种曲线、圆弧、闭合与否、多段、极短的段）整理前后：
- 轮廓挪动不超过 `_UNSEEN_MM`（把看着平滑的手柄对齐时允许的那一点），没有东西丢掉；
- 弯箭头换成真箭头：尖端落在原来三角的尖上，原来的弧线不动。
"""

from __future__ import annotations

import math

import pytest
from hypothesis import given, settings, strategies as st

from tavotto.engine import agentobjects, drawclean, scenecurves, svgdraw, vectorgeom
from tavotto.rendercore import geometry

PAGE = {"w": 180, "h": 120}
#: 弦高、舍入带来的读数误差
READ_MM = 0.03

_near = st.floats(-25, 25).map(lambda v: round(v, 2))
_tiny = st.floats(-0.6, 0.6).map(lambda v: round(v, 2))


@st.composite
def _sub(draw) -> str:
    step = draw(st.sampled_from([_near, _near, _tiny]))
    out = f"M{draw(st.integers(40, 140))} {draw(st.integers(40, 80))}"
    for cmd in draw(st.lists(st.sampled_from("lcqsa"), min_size=1, max_size=5)):
        if cmd == "a":
            r = draw(st.floats(0.2, 20).map(lambda v: round(v, 2)))
            out += f"a{r} {r} 0 {draw(st.integers(0, 1))} {draw(st.integers(0, 1))} {draw(step)} {draw(step)}"
        else:
            n = {"l": 2, "q": 4, "s": 4, "c": 6}[cmd]
            out += cmd + " ".join(str(draw(step)) for _ in range(n))
    return out + draw(st.sampled_from(["", "Z"]))


_paint = st.sampled_from(
    [
        "fill='none' stroke='#234' stroke-width='.5'",
        "fill='#abc' stroke='none'",
        "fill='#abc' stroke='#234' fill-rule='evenodd'",
        "fill='#abc' stroke='#234' opacity='.5'",
    ]
)


def _lines(objs: list[dict]) -> list[list]:
    out = []
    for o in objs:
        path = o if o["type"] == "path" else vectorgeom.to_path_object(o)
        for s in vectorgeom.path_to_mm(path):
            line = scenecurves.flatten(s, 64)
            out.append([*line, line[0]] if s["closed"] else line)
    return out


def _drawn(o: dict) -> list[list]:
    """导出与画布真正描的那条线（mm）。"""
    (e,) = agentobjects.to_export_objects([o])
    got = geometry.path_segments(e, o["w"], o["h"], float(o["strokePt"]) * drawclean.PT)["stroke"]
    line: list = []
    for op, *pts in got:
        pts = pts[0] if pts and isinstance(pts[0], list) else pts
        xy = list(zip(pts[::2], pts[1::2])) if pts and not isinstance(pts[0], tuple) else list(pts)
        if op in ("M", "L"):
            line += xy
        elif op == "C":
            a, (b, c, d) = line[-1], xy
            line += [
                tuple(
                    (1 - t) ** 3 * a[i] + 3 * (1 - t) ** 2 * t * b[i] + 3 * (1 - t) * t * t * c[i] + t**3 * d[i]
                    for i in (0, 1)
                )
                for t in (k / 64 for k in range(1, 65))
            ]  # fmt: skip
    return [[(x + o["x"], y + o["y"]) for x, y in line]]


def _gap(p, a, b) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    long = dx * dx + dy * dy
    t = max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / long)) if long else 0.0
    return math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy)


def _farthest(some: list[list], other: list[list]) -> float:
    """`some` 上离 `other` 最远的点有多远。"""
    segs = [(a, b) for line in other for a, b in zip(line, line[1:])]
    return max(
        (min(_gap(p, a, b) for a, b in segs) for line in some for p in line[::4] + line[-1:]),
        default=0.0,
    )


def _land(svg: str, tidy: bool) -> list[dict]:
    with pytest.MonkeyPatch.context() as m:
        if not tidy:
            m.setattr(drawclean, "tidy_paths", lambda objs, budget: objs)
        return svgdraw.to_objects(f"<svg viewBox='0 0 180 120'>{svg}</svg>", PAGE)


@settings(max_examples=60, deadline=None)
@given(st.lists(_sub(), min_size=1, max_size=3), _paint)
def test_tidying_never_changes_the_picture(subs, paint):
    svg = f"<path d='{''.join(subs)}' {paint}/>"
    try:
        before = _land(svg, False)
    except svgdraw.SvgDrawError:
        return  # 整条缩成一个点：没有画出东西
    after = _land(svg, True)
    a, b = _lines(before), _lines(after)
    limit = drawclean._UNSEEN_MM + READ_MM  # noqa: SLF001
    assert _farthest(a, b) <= limit and _farthest(b, a) <= limit


@settings(max_examples=60, deadline=None)
@given(
    st.floats(-1.2, 1.2).filter(lambda t: abs(t) > 0.1),
    st.floats(12, 40),
    st.floats(0.3, 1.2),
    st.floats(0, 6.28),
)
def test_a_curved_arrow_reaches_the_tip_without_bending_its_shaft(turn, long, wide, deg):
    """箭杆是任意弧度、任意朝向的一段弧，三角接在末端、顺着切线。"""

    def at(x, y):
        c, s = math.cos(deg), math.sin(deg)
        return 90 + x * c - y * s, 60 + x * s + y * c

    k = long / 3
    end = (long * math.cos(turn / 2), long * math.sin(turn / 2))
    way = (math.cos(turn), math.sin(turn))
    shaft = [(0, 0), (k, 0), (end[0] - k * way[0], end[1] - k * way[1]), end]
    size, half = 4 * wide, 1.7 * wide
    head = [
        (end[0] - way[1] * half, end[1] + way[0] * half),
        (end[0] + size * way[0], end[1] + size * way[1]),
        (end[0] + way[1] * half, end[1] - way[0] * half),
    ]
    p, q = ([" ".join(f"{v:.3f}" for v in at(*pt)) for pt in pts] for pts in (shaft, head))
    line = f"<path d='M{p[0]}C{p[1]} {p[2]} {p[3]}' fill='none' stroke='#00c' stroke-width='{wide:.3f}'/>"
    got = _land(f"<g id='a'>{line}<path d='M{q[0]}L{q[1]}L{q[2]}Z' fill='#00c'/></g>", True)
    assert [o.get("headEnd") for o in got] == ["triangle"]
    assert math.dist(_lines(got)[0][-1], at(*head[1])) <= READ_MM
    # 量**画出来的**箭杆（端点按箭头头缩回去以后）；伸进头里的那一小段被头盖着，不比
    shaft_was = _lines(_land(line, False))
    drawn = _drawn(got[0])
    assert _farthest(drawn, [shaft_was[0] + [at(*head[1])]]) <= drawclean._ON_CURVE_MM + READ_MM  # noqa: SLF001
    assert _farthest([shaft_was[0][:-8]], drawn) <= drawclean._ON_CURVE_MM + READ_MM  # noqa: SLF001
