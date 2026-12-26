"""箭头合并必须保留图层顺序、归属和可见轮廓。性能测试只约束重复工作，不赌 CI 用时。"""

from __future__ import annotations

import copy
import math
import random

import pytest

from scripts.bench_drawing import CASES, PAGE, arrows, measure
from tavotto.engine import drawclean, svgdraw, vectorgeom

SHAFT = "<path d='M10 20H42' stroke='#123' fill='none' stroke-width='1'/>"
HEAD = "<path d='M42 18.3v3.4l4 -1.7Z' fill='#123'/>"


def draw(*body):
    return svgdraw.to_objects(f"<svg viewBox='0 0 180 120'>{''.join(body)}</svg>", PAGE)


def test_single_level_group_ids_are_real_boundaries_even_without_a_group_path():
    a = f"<g id='Left'>{SHAFT}<text x='10' y='40' font-size='3'>A</text></g>"
    b = f"<g id='Right'>{HEAD}<circle r='1' cx='78' cy='60'/></g>"
    objs = draw(a, b)
    assert len(objs) == 4
    assert objs[0]["groupPath"] == ["Left"] and objs[2]["groupPath"] == ["Right"]
    assert not any(o.get("headEnd") == "triangle" for o in objs)


def test_the_endpoint_of_a_line_in_another_group_does_not_win_a_distance_tie():
    other = "<g id='Other'>" + SHAFT + "<circle r='1' cx='71' cy='10'/></g>"
    selected = f"<g id='Same'>{SHAFT}{HEAD}</g>"
    got = draw(other, selected)
    assert len(got) == 3
    assert got[2]["headEnd"] == "triangle" and got[2]["groupPath"] == ["Same"]


def test_group_ownership_is_not_inferred_from_the_number_of_items():
    (line,) = draw(SHAFT)
    (tip,) = draw(HEAD)
    tip.update(groupId="foreground", id="tip")
    assert len(drawclean._join_heads([line, tip])) == 2
    line.update(groupPath=["parent", "foreground"], groupId="foreground")
    tip["groupPath"] = ["sibling", "foreground"]
    assert len(drawclean._join_heads([line, tip])) == 2


def test_a_stroke_gradient_cannot_be_substituted_with_a_flat_arrowhead():
    (line,) = draw(SHAFT)
    (tip,) = draw(HEAD)
    line["strokeGradient"] = {
        "type": "linear",
        "stops": [{"offset": 0, "color": "#112233"}, {"offset": 1, "color": "#faeedd"}],
    }
    assert len(drawclean._join_heads([line, tip])) == 2


@pytest.mark.parametrize("reverse", [True, False])
def test_a_cover_only_blocks_the_triangle_whose_layer_would_change(reverse):
    shapes = [SHAFT, "<rect x='43' y='18' width='3' height='3' fill='#d00'/>", HEAD]
    if reverse:
        shapes.reverse()
    assert len(draw(*shapes)) == 3
    shapes[1] = shapes[1].replace("x='43'", "x='21'")
    assert len(draw(*shapes)) == 2
    shapes[1] = "<path d='M47 18V24' stroke='#678' stroke-width='3'/>"
    assert len(draw(*shapes)) == 3


def test_a_shaft_that_grew_to_its_tip_can_block_a_later_head():
    """第一支并好后，杆伸到了尖上、带上了头的宽度。后一支的遮挡要按伸长后的范围算。"""
    other = "<path d='M45.5 4V14' stroke='#c00' fill='none' stroke-width='1'/>"
    later = "<path d='M43.8 14h3.4L45.5 18Z' fill='#c00'/>"
    assert len(draw(other, SHAFT, later)) == 2  # 对照：没伸长的杆挡不住它
    got = draw(HEAD, other, SHAFT, later)
    assert len(got) == 3
    assert got[0]["headEnd"] == "none" and got[1]["headEnd"] == "triangle"


def test_second_head_uses_the_updated_shaft():
    start = "<path d='M10 18.3v3.4l-4 -1.7Z' fill='#123'/>"
    for items in ((SHAFT, start, HEAD), (HEAD, SHAFT, start), (start, HEAD, SHAFT)):
        (o,) = draw(*items)
        assert o["headStart"] == o["headEnd"] == "triangle"
        a, b = drawclean.line_ends(o)
        assert a == pytest.approx((6, 20), abs=0.001)
        assert b == pytest.approx((46, 20), abs=0.001)


def test_two_competing_lines_keep_drawing_order_as_the_tie_breaker():
    first = SHAFT
    second = SHAFT.replace("M10", "M6")
    (a, b) = draw(first, second, HEAD)
    assert a["x"] == pytest.approx(10)
    # 后一根线在端点处的笔画压住三角。此时不跨层移动三角。
    assert b["headEnd"] == "triangle" and a["headEnd"] == "none"
    # 都向后退到笔画和三角不相交，等距时才由原顺序决定。
    (a, b) = draw(first.replace("42", "41.25"), second.replace("42", "41.25"), HEAD)
    assert a["headEnd"] == "triangle" and b["headEnd"] == "none"


def test_dense_arrows_do_not_rescan_all_intervening_layers_or_measure_distant_curves(monkeypatch):
    counts = {"_extent": 0, "_line_ends": 0, "_size": 0}

    def intercept(name, original):
        def count(*args, **kwargs):
            counts[name] += 1
            return original(*args, **kwargs)

        return count

    for k in counts:
        monkeypatch.setattr(drawclean, k, intercept(k, getattr(drawclean, k)))
    count = 48
    got = svgdraw.to_objects(arrows(count, bent=True), PAGE)
    assert len(got) == count and all(o.get("headEnd") == "triangle" for o in got)
    assert counts["_line_ends"] <= count * 4
    assert counts["_extent"] <= count * 6
    assert counts["_size"] <= count * 4


def test_parsing_an_unheaded_texture_does_not_flatten_every_open_path_again(monkeypatch):
    # 用独立的输入排除上游分割和是否能转换成原生对象的影响。
    path = draw("<path d='M12 20Q34 14 54 20' fill='none' stroke='#123'/>")[0]
    objects = [{**path, "id": f"k{i}", "y": i * 3} for i in range(40)]

    def fail(_obj):
        pytest.fail("no candidate triangle, so no endpoint tangent is needed")

    monkeypatch.setattr(drawclean, "_line_ends", fail)
    assert drawclean._join_heads(objects) == objects


@pytest.mark.parametrize("deg", [0, 40, 90, 125, 180, 211, 270, 338])
def test_candidates_in_all_quadrants_preserve_the_tip(deg):
    result = draw(f"<g transform='translate(80 38) rotate({deg})'>{SHAFT}{HEAD}</g>")
    (joined,) = result
    theta = math.radians(deg)
    target = (
        80 + 46 * math.cos(theta) - 20 * math.sin(theta),
        38 + 46 * math.sin(theta) + 20 * math.cos(theta),
    )
    assert joined["headEnd"] == "triangle"
    assert drawclean.line_ends(joined)[-1] == pytest.approx(target, abs=0.002)


def test_dense_compound_strokes_do_not_rebuild_every_split_piece_twice(monkeypatch):
    calls = 0
    original = vectorgeom.path_from_mm

    def count(*args, **kwargs):
        nonlocal calls
        calls += 1
        return original(*args, **kwargs)

    monkeypatch.setattr(vectorgeom, "path_from_mm", count)
    long = "".join(f"M10 {y}h8" for y in range(10, 50))
    got = draw(f"<path d='{long}' stroke='#456' fill='none'/>")
    assert len(got) == 40
    assert calls <= 45


def test_regroup_only_untouched_texture_and_honour_the_object_limit():
    strokes = "<path d='M12 33h2 M12 43h2 M12 53h2' stroke='#123' fill='none' stroke-width='1'/>"
    alone = draw(strokes)
    assert len(alone) == 1 and len(alone[0]["subpaths"]) == 3
    original = copy.deepcopy(alone)
    tip = draw(HEAD.replace("42 18.3", "14 31.3"))[0]
    result = drawclean.tidy_paths([*alone, {**tip, "id": "tip"}], 2)
    assert result[0]["subpaths"] == original[0]["subpaths"] and len(result) == 2
    expanded = drawclean.tidy_paths([*alone, {**tip, "id": "tip"}], 4)
    assert len(expanded) == 3 and expanded[0]["headEnd"] == "triangle"
    assert alone == original


def test_nearby_candidates_are_sorted_and_complete_after_replacing_an_endpoint():
    from tavotto.engine.drawindex import Points

    rng = random.Random(405)
    points = [(i // 2, (rng.uniform(-100, 100), rng.uniform(-100, 100))) for i in range(180)]
    points.extend([(90, (1.0, 1.0)), (90, (1.0, 1.0))])
    index = Points(points)
    for j in range(75):
        x, y = rng.uniform(-70, 70), rng.uniform(-70, 70)
        radius = rng.uniform(0, 70)

        def expected():
            return sorted(
                {
                    i
                    for i, (u, v) in points
                    if x - radius <= u <= x + radius and y - radius <= v <= y + radius
                }
            )

        assert index.near((x, y), radius) == expected()
        i = j % 45
        old = points[2 * i][1]
        points[2 * i] = (i, (x, y))
        index.move(i, old, (x, y))
        assert index.near((x, y), radius) == expected()
    assert index.near((1, 1), 0) == [90]


def test_cached_layer_ranges_never_change_the_intersection_decision():
    from tavotto.engine.drawindex import Layers

    rng = random.Random(841)
    boxes = [
        (x, y, x + r, y + r)
        for x, y, r in [
            (rng.uniform(-5, 25), rng.uniform(-4, 20), rng.uniform(0.01, 6)) for _ in range(40)
        ]
    ]

    def extent(box):
        return box

    index = Layers(boxes, extent)
    for tick in range(6):
        for i, a in enumerate(boxes):
            for j in range(len(boxes)):
                between = boxes[min(i, j) + 1 : max(i, j)]
                assert index.blocked(i, j) == any(
                    not drawclean._apart([a, b], -0.01) for b in between
                )
        boxes[tick + 3] = (-100, -100, 100, 100)
        index.changed(tick + 3)


@pytest.mark.parametrize(
    "name", ["simple", "network", "curved", "texture", "patch", "hidden", "review"]
)
def test_benchmark_replays_are_deterministic_and_verified(name):
    one = measure(name, CASES[name](), 0, 2)
    assert len(one["wall_ms"]["samples"]) == 2
    assert one["input"] != one["output"]


def _run(name, samples):
    return {
        "python": "3.12.14",
        "platform": "linux",
        "warmup": 1,
        "repeats": len(samples),
        "cases": {
            name: {
                "wall_ms": {"samples": samples},
                "cpu_ms": {"samples": samples},
                "input": "same-input",
                "output": "same-output",
            }
        },
    }


def test_bench_compare_uses_pooled_samples_and_does_not_drop_a_slow_run():
    from scripts.bench_drawing import compare

    before = [_run("patch", [12, 2, 6]), _run("patch", [1, 30, 8])]
    after = [_run("patch", [3, 7, 4]), _run("patch", [3, 2, 9])]
    first = copy.deepcopy(before)
    result = compare(before, after)["patch"]
    assert result["before"]["wall_ms"] == {"p50": 7, "p95": 30, "n": 6}
    assert result["after"]["cpu_ms"] == {"p50": 3.5, "p95": 9, "n": 6}
    assert before == first


@pytest.mark.parametrize(
    "field", ["python", "platform", "warmup", "repeats", "name", "input", "output", "duration"]
)
def test_bench_compare_refuses_to_claim_speedups_for_unmatched_measurements(field):
    from scripts.bench_drawing import compare

    before = _run("patch", [3, 4, 5])
    other = copy.deepcopy(before)
    if field == "name":
        other["cases"]["hidden"] = other["cases"].pop("patch")
    elif field in ("input", "output"):
        other["cases"]["patch"][field] = "different"
    elif field == "duration":
        other["cases"]["patch"]["wall_ms"]["samples"][0] = float("nan")
    else:
        other[field] = 11
    with pytest.raises(ValueError):
        compare([before], [other])


def test_extending_a_curved_shaft_only_solves_nearby_tangents(monkeypatch):
    # 刚到 t=1 时正好与尖端相差 2 mm。不能为远处的试探点计算 141 次手柄。
    measured = 0
    distance = drawclean._d

    def count(*args):
        nonlocal measured
        measured += 1
        return distance(*args)

    monkeypatch.setattr(drawclean, "_d", count)
    curve = ((5.0, 3.0), (20.0, 2.0), (38.0, 18.0), (50.0, 18.0))
    assert drawclean._run_on(curve, (52.0, 18.0), 2.0) == (curve[1], (40.0, 18.0))
    assert 0 < measured < 12
    measured = 0
    assert drawclean._run_on(curve, (52.0, 11.0), 2.0) is None
    assert not measured


def test_tip_candidate_filter_matches_every_parameter_without_shortcuts(monkeypatch):
    # 比较被接纳的两侧手柄本身，不能只比是否匹配。覆盖截短、向外延长和误差边界两侧。
    rng = random.Random(973)
    cases = []
    for i in range(160):
        x, y = rng.choice([0, 20, -100, 1e6]), rng.choice([0, -25, 900])
        curve = [(x + rng.uniform(-30, 30), y + rng.uniform(-20, 20)) for _ in range(4)]
        if i % 7 == 0:
            curve[1] = curve[0]
        if i % 9 == 0:
            curve[2] = curve[3]
        t = (0.8, 1.0, 1.5, 0.8 + rng.randrange(141) / 200)[i % 4]
        u = 1 - t
        trim = rng.choice([0.0, 0.05, 0.4, 1.75, 8.0])
        pos, tangent = [], []
        for a, b, c, d in zip(*curve):
            pos.append(a * u**3 + 3 * b * u**2 * t + 3 * c * u * t**2 + d * t**3)
            tangent.append((b - a) * u**2 + 2 * (c - b) * u * t + (d - c) * t**2)
        length = math.hypot(*tangent) or 1.0
        extra = rng.choice([0, 0.1 - 1e-12, 0.1 + 1e-12, 2.5])
        tip = tuple(p + (trim + extra) * v / length for p, v in zip(pos, tangent))
        cases.append((tuple(curve), tip, trim))
    cases.append((((0, 0),) * 4, (0, 0), 0.1))
    actual = [drawclean._run_on(*case) for case in cases]
    assert any(v is None for v in actual) and any(v is not None for v in actual)
    monkeypatch.setattr(
        drawclean, "_tip_candidates", lambda *_: (0.8 + k / 200 for k in range(141))
    )
    assert actual == [drawclean._run_on(*case) for case in cases]
