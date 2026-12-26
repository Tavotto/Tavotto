"""检查落图后的毫米轮廓与真实锚点。样本独立按解析式采样，判据不复用拟合器的误差估计。"""

from __future__ import annotations

import copy
import math

import pytest
from hypothesis import given, settings, strategies as st

from tavotto.engine import drawclean, pathquality, scenecurves, svgdraw, vectorgeom

PAGE = {"w": 180, "h": 120}


def points(func, count, *, closed=False):
    return [func(i / count) for i in range(count if closed else count + 1)]


def drawing(pts, *, closed=False, attrs="stroke='#347' stroke-width='.6' fill='none'"):
    d = "M" + "L".join(f"{x:.5f} {y:.5f}" for x, y in pts) + ("Z" if closed else "")
    svg = f"<svg viewBox='0 0 180 120'><path d='{d}' {attrs}/></svg>"
    (obj,) = svgdraw.to_objects(svg, PAGE)
    return obj


def subpath(obj):
    converted = obj if obj["type"] == "path" else vectorgeom.to_path_object(obj)
    (sub,) = vectorgeom.path_to_mm(converted)
    return sub


def samples(sub, steps=48):
    curve = scenecurves.flatten(sub, steps)
    return [*curve, curve[0]] if sub["closed"] else curve


def gap(point, a, b):
    x, y = point[0] - a[0], point[1] - a[1]
    dx, dy = b[0] - a[0], b[1] - a[1]
    t = max(0, min(1, (x * dx + y * dy) / (dx * dx + dy * dy or 1)))
    return math.hypot(x - t * dx, y - t * dy)


def furthest(a, b):
    edges = list(zip(b, b[1:]))
    return max(min(gap(p, u, v) for u, v in edges) for p in a)


def assert_follows(sub, pts, tolerance=0.052):
    trace = samples(sub, 96)
    source = pts + ([pts[0]] if sub["closed"] else [])
    # 两个方向都量，不能跳过原有的弯，也不能在两采样点之间多画一条弧。
    assert furthest(source, trace) <= tolerance
    assert furthest(trace, source) <= tolerance


def ellipse(n=120, x=32, y=14):
    return points(
        lambda t: (60 + x * math.cos(math.tau * t), 40 + y * math.sin(math.tau * t)), n, closed=True
    )


def wave(n=200):
    return points(lambda t: (10 + 145 * t, 48 + 14 * math.sin(2 * math.tau * t)), n)


@pytest.mark.parametrize("aspect", [(32, 14), (14, 14), (11, 21)])
def test_dense_oval_becomes_native_with_four_extrema(aspect):
    pts = ellipse(120, *aspect)
    obj = drawing(pts, closed=True)
    assert obj["type"] == "shape" and obj["shape"] == "ellipse"
    assert obj["strokeAlign"] == "center"
    sub = subpath(obj)
    assert sub["closed"] and len(sub["nodes"]) == 4
    assert_follows(sub, pts)


def test_sampled_wave_reduces_to_a_few_editable_arcs():
    pts = wave()
    obj = drawing(pts)
    sub = subpath(obj)
    assert len(sub["nodes"]) <= 16
    assert not sub["closed"]
    assert sub["nodes"][0]["p"] == pytest.approx(pts[0], abs=1e-4)
    assert sub["nodes"][-1]["p"] == pytest.approx(pts[-1], abs=1e-4)
    assert pathquality.check_path(obj)["verdict"] == "clean"
    for index in (25, 75, 125, 175):
        peak = min(sub["nodes"], key=lambda n: math.dist(n["p"], pts[index]))
        assert peak["p"] == pytest.approx(pts[index], abs=0.001)
        assert peak["smooth"]
        assert peak["in"][1] == pytest.approx(peak["out"][1], abs=0.001)
    assert_follows(sub, pts)


def test_endpoints_and_a_real_corner_survive_a_change_of_sampling_density():
    left = points(lambda t: (8 + 66 * t**1.4, 60 - 14 * math.sin(math.pi * t**1.4)), 76)
    right = points(lambda t: (74 + 33 * t, 60 - 38 * t), 24)
    pts = left[:-1] + right
    sub = subpath(drawing(pts))
    assert len(sub["nodes"]) <= 12
    corner = min(sub["nodes"], key=lambda n: math.dist(n["p"], (74, 60)))
    assert corner["p"] == pytest.approx((74, 60), abs=0.001)
    assert not corner.get("smooth")
    assert_follows(sub, pts)


def test_a_sharp_polymer_zigzag_is_not_a_smooth_wave():
    pts = [(10 + 3 * i, 28 + 5 * (i % 2)) for i in range(32)]
    sub = subpath(drawing(pts))
    assert len(sub["nodes"]) == len(pts)
    for n, point in zip(sub["nodes"], pts):
        assert n["p"] == pytest.approx(point, abs=0.0001)
        assert not n.get("smooth")


def test_rounding_a_dimple_out_of_a_boundary_is_not_an_allowed_simplification():
    pts = ellipse()
    pts[30] = (pts[30][0], pts[30][1] - 1.6)
    obj = drawing(pts, closed=True, attrs="fill='#fdd' fill-opacity='.7' stroke='none'")
    sub = subpath(obj)
    assert obj["type"] == "path"
    assert len(sub["nodes"]) < 25
    assert min(math.dist(n["p"], pts[30]) for n in sub["nodes"]) < 1e-3
    assert obj.get("fillOpacity") == pytest.approx(0.7)
    assert_follows(sub, pts)


def cubic(t):
    u = 1 - t
    return 18 + 90 * t, 54 * u**3 + 3 * 18 * t * u * u + 3 * 70 * u * t * t + 30 * t**3


def third_velocity(t):
    return 30, -36 * (1 - t) ** 2 + 104 * (1 - t) * t - 40 * t * t


def subdivided(parameters):
    # 精确三次 Bézier 分段，非均匀参数。锚点多不代表需要重拟合原始数据。
    def handle(p, delta):
        return tuple(a + b * delta for a, b in zip(cubic(p), third_velocity(p)))

    nodes = []
    for i, p in enumerate(parameters):
        a = parameters[max(0, i - 1)]
        b = parameters[min(len(parameters) - 1, i + 1)]
        nodes.append(
            {"p": cubic(p), "in": handle(p, a - p), "out": handle(p, b - p), "smooth": True}
        )
    return {"closed": False, "nodes": nodes}


def test_oversampled_cubic_is_rejoined_without_shifting_the_bulges():
    sub = subdivided([(i / 24) ** 1.2 for i in range(25)])
    original = copy.deepcopy(sub)
    out = drawclean._anchors(sub)
    assert sub == original
    assert len(out["nodes"]) <= 6
    assert_follows(out, points(cubic, 320), tolerance=0.015)
    for node in out["nodes"][1:-1]:
        assert math.dist(cubic((node["p"][0] - 18) / 90), node["p"]) < 0.012


def test_mixed_cubic_and_straight_sides_have_their_own_handles():
    sub = subdivided([i / 20 for i in range(21)])
    last = sub["nodes"][-1]["p"]
    p = (110, 78)
    sub["nodes"].append({"p": p, "in": p, "out": p, "smooth": False})
    out = drawclean._anchors(sub)
    assert len(out["nodes"]) <= 7
    assert out["nodes"][-1]["p"] == p
    assert out["nodes"][-2]["p"] == out["nodes"][-2]["out"] == last


def test_degenerate_cubic_with_coincident_endpoints_is_still_a_loop():
    # 零弦长、有手柄的花瓣不能用弦替换。
    sub = subdivided([i / 20 for i in range(21)])
    last = sub["nodes"][-1]
    last["out"] = (117, 31)
    sub["nodes"].append({"p": last["p"], "in": (110, 40), "out": last["p"]})
    before = copy.deepcopy(sub)
    out = drawclean._anchors(sub)
    assert sub == before
    assert max(n["p"][0] for n in out["nodes"]) > 111
    assert max(n["p"][1] for n in out["nodes"] if n["p"][0] > 109) > 33


def test_dense_contours_do_not_join_or_fill_in_a_hole():
    a, b = ellipse(96, 24, 17), list(reversed(ellipse(84, 8, 6)))

    def path(pts):
        return "M" + "L".join(f"{x:.4f} {y:.4f}" for x, y in pts) + "Z"

    text = (
        "<svg viewBox='0 0 180 120'>"
        f"<path d='{path(a)}{path(b)}' fill='#d4e2ff' fill-rule='evenodd'/></svg>"
    )
    (obj,) = svgdraw.to_objects(text, PAGE)
    outer, inner = vectorgeom.path_to_mm(obj)
    assert obj["fillRule"] == "evenodd"
    assert outer["closed"] and inner["closed"]
    assert max(len(s["nodes"]) for s in [outer, inner]) <= 10
    for src, sub in ((a, outer), (b, inner)):
        assert_follows(sub, src)
        assert sub["nodes"][0]["p"] == pytest.approx(src[0], abs=0.001)


def test_a_small_already_editable_curve_is_not_refit():
    sub = subdivided([0, 0.5, 1])
    out = drawclean._anchors(sub)
    for old in sub["nodes"]:
        assert any(math.dist(old["p"], n["p"]) < 1e-5 for n in out["nodes"])


def test_the_four_true_corners_remain_corners_after_a_dense_periodic_outline():
    pts = []
    for a, b in [
        ((15, 15), (75, 15)),
        ((75, 15), (75, 55)),
        ((75, 55), (15, 55)),
        ((15, 55), (15, 15)),
    ]:
        pts.extend(
            (a[0] + (b[0] - a[0]) * i / 12, a[1] + (b[1] - a[1]) * i / 12) for i in range(12)
        )
    obj = drawing(pts, closed=True)
    assert obj["type"] == "shape" and obj["shape"] == "rect"


@settings(max_examples=14, deadline=None)
@given(st.integers(32, 91), st.integers(0, 45), st.floats(1, 15), st.booleans())
def test_reduction_is_deterministic_and_preserves_a_rotated_arch(n, angle, height, reverse):
    cs, sn = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    pts = points(
        lambda t: (
            34 + 48 * t * cs - sn * height * math.sin(math.pi * t),
            31 + 48 * t * sn + cs * height * math.sin(math.pi * t),
        ),
        n,
    )
    if reverse:
        pts.reverse()
    a = drawing(pts)
    b = drawing(pts)
    assert a == b
    sub = subpath(a)
    assert sub["nodes"][0]["p"] == pytest.approx(pts[0], abs=2e-4)
    assert sub["nodes"][-1]["p"] == pytest.approx(pts[-1], abs=2e-4)
    assert_follows(sub, pts)


@pytest.mark.parametrize("closed", [True, False])
def test_dense_duplicate_seam_is_removed_before_fitting(closed):
    pts = ellipse()
    obj = drawing([*pts, pts[0]], closed=closed)
    sub = subpath(obj)
    assert sub["closed"]
    assert len(sub["nodes"]) == 4
    assert_follows(sub, pts)


def test_consecutive_copies_do_not_move_the_start_or_reverse_winding():
    pts = [ellipse()[0], *ellipse()[:0:-1]]
    obj = drawing([p for p in pts for _ in range(2)], closed=True)
    sub = subpath(obj)
    assert len(sub["nodes"]) == 4
    assert_follows(sub, pts)


def test_a_small_dashed_boundary_keeps_stroke_dashes_and_open_ends():
    pts = wave()
    obj = drawing(pts, attrs="stroke='#347' stroke-dasharray='1 .5' fill='none'")
    assert "dashPattern" in obj
    assert not subpath(obj)["closed"]
    assert_follows(subpath(obj), pts)


def test_a_sampled_zero_span_bezier_is_not_merged_when_its_handles_draw_a_loop():
    pts = wave()
    x, y = pts[0]
    d = f"M{x} {y} C{x + 6} {y - 8} {x - 6} {y - 8} {x} {y}" + "".join(
        f"L{a:.4f} {b:.4f}" for a, b in pts[1:]
    )
    (obj,) = svgdraw.to_objects(
        f"<svg viewBox='0 0 180 120'><path fill='none' stroke='#456' d='{d}'/></svg>", PAGE
    )
    trace = samples(subpath(obj))
    assert min(y for x, y in trace if x < 10.1) < 42.2
    assert min(x for x, y in trace) < 8.4


@pytest.mark.parametrize("count,offset", [(120, 0.25), (121, 6.25), (144, 10.5), (250, 3.85)])
@pytest.mark.parametrize("direction", [1, -1])
def test_oval_starting_between_quadrants_keeps_its_seam_and_four_extrema(count, offset, direction):
    # 与读入后的标注精度一致。不能假定首点是右顶点，也不能改虚线的起笔相位。
    pts = []
    for i in range(count):
        t = math.tau * (direction * i + offset) / count
        pts.append((round(60 + 32 * math.cos(t), 2), round(40 + 14 * math.sin(t), 2)))
    obj = drawing(pts, closed=True, attrs="stroke='#324' stroke-dasharray='2 1' fill='none'")
    assert "dashPattern" in obj
    sub = subpath(obj)
    assert sub["closed"]
    nodes = sub["nodes"]
    assert len(nodes) == 5
    assert nodes[0]["p"] == pytest.approx(pts[0], abs=0.001)
    # 保持绕向，起笔方向与输入的起笔相同。
    u, v = nodes[0]["out"], pts[1]
    assert sum((a - c) * (b - c) for a, b, c in zip(u, v, pts[0])) > 0
    extremes = [(60, 26), (92, 40), (60, 54), (28, 40)]
    for x, y in extremes:
        assert min(math.dist(n["p"], (x, y)) for n in nodes) < 0.04
    assert all(n.get("smooth") for n in nodes)
    assert_follows(sub, pts)


def test_an_oval_with_a_local_notch_still_exposes_the_tip():
    pts = ellipse(144)
    pts = pts[5:] + pts[:5]
    x, y = pts[11]
    pts[11] = (x - 0.5, y - 0.5)
    sub = subpath(drawing(pts, closed=True))
    assert min(math.dist(n["p"], pts[11]) for n in sub["nodes"]) < 0.001
    assert_follows(sub, pts)


def test_a_sparse_polygon_is_not_silently_regularised_to_an_ellipse():
    pts = ellipse(16)
    sub = subpath(drawing(pts, closed=True))
    assert len(sub["nodes"]) == len(pts)
    assert_follows(sub, pts)


@pytest.mark.parametrize("offset,direction", [(0, 1), (0, -1), (30, 1), (60, -1), (90, 1)])
def test_dashed_oval_does_not_restart_the_dash_pattern_at_a_different_quadrant(offset, direction):
    ring = ellipse()
    pts = [ring[(offset + direction * k) % len(ring)] for k in range(len(ring))]
    obj = drawing(pts, closed=True, attrs="stroke='#354' stroke-dasharray='5 1 2 1' fill='none'")
    assert obj.get("dashPattern")
    sub = subpath(obj)
    assert len(sub["nodes"]) == 4
    assert sub["nodes"][0]["p"] == pytest.approx(pts[0], abs=0.001)
    assert sub["nodes"][1]["p"] == pytest.approx(pts[30], abs=0.001)
    assert (obj.get("shape") == "ellipse") == (not offset and direction == 1)
