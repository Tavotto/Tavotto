"""The R and chart-model SVGs must account for the same data, paint and order."""

import subprocess

import pytest

from tavotto.engine import pool
from tavotto.rchart import Refusal, axes, drawing, svg

_PANEL = dict(x0=0, y0=0, x1=72, y1=72)
_LINES = """
<polyline points="8,30 20,20 30,35" style="stroke: #108090; stroke-width: 1; stroke-linecap: butt;"/>
<line x1="50" y1="9" x2="60" y2="23" style="stroke: #108090; stroke-width: 1; stroke-linecap: butt;"/>
"""
_POINTS = """
<circle cx="20" cy="20" r="3" style="stroke: #907080; stroke-width: 1; fill: #907080; fill-opacity: 0.5; stroke-opacity: 0.5;"/>
<circle cx="30" cy="35" r="3" style="stroke: #907080; stroke-width: 1; fill: #907080; fill-opacity: 0.5; stroke-opacity: 0.5;"/>
"""


def _source(marks):
    return f'<svg xmlns="http://www.w3.org/2000/svg"><g class="svglite">{marks}</g></svg>'


def _preview():
    # The real backend writes one path with multiple moves and two translated
    # uses of a single marker. The radius is encoded in its cubic control points.
    script = """
from io import StringIO
from matplotlib.backends.backend_svg import FigureCanvasSVG
from matplotlib.figure import Figure

figure = Figure(figsize=(1, 1), dpi=72, frameon=False)
ax = figure.add_axes((0, 0, 1, 1))
ax.set(xlim=(0, 72), ylim=(72, 0))
ax.set_axis_off()
ax.plot([8, 20, 30, None, 50, 60], [30, 20, 35, None, 9, 23],
        lw=1, color="#108090", solid_capstyle="butt", gid="trace")
ax.plot([20, 30], [20, 35], linestyle="none", marker="o", markersize=6,
        mew=1, color="#907080", alpha=0.5, gid="points")
out = StringIO()
FigureCanvasSVG(figure).print_svg(out)
print(out.getvalue())
"""
    return subprocess.run(
        [pool.find_worker_python(), "-I", "-c", script],
        check=True,
        capture_output=True,
        encoding="utf-8",
        timeout=120,
    ).stdout


def test_data_runs_and_markers_are_claimed_separately_in_paint_order():
    original = _source(_LINES + _POINTS)
    preview = _preview()
    assert svg._unread(original, data_shapes={"polyline", "line", "circle"}) is None
    assert svg._unread(original)[0] == "r_shape_unrecognised"
    readers = svg.polyline, svg.circle
    source = svg.primitives(original, 80, _PANEL, None, readers, (), None)
    drawn = svg.primitives(preview, 80, _PANEL, None, readers, {"trace", "points"}, None)
    assert [p.owner for p in drawn] == ["trace", "trace", "points", "points"]
    assert [p.kind for p in source] == ["line", "line", "circle", "circle"]
    assert all(a.matches(b) for a, b in zip(source, drawn))
    expected = drawing.display(original)
    assert drawing._compare(expected, drawing.display(preview)) == []
    assert (
        drawing._compare(expected, drawing.display(_source(_POINTS + _LINES)))[0]["code"]
        == "paint_order"
    )
    for old, new in [
        ("20,20", "20,21"),  # same bounding box, different interior vertex
        ('r="3"', 'r="4"'),
        ("#907080", "#907081"),
        ("opacity: 0.5", "opacity: 0.6"),
        ("width: 1", "width: 2"),
        ("linecap: butt", "linecap: round"),
        ('x1="50" y1="9" x2="60" y2="23"', 'x1="50" y1="23" x2="60" y2="9"'),
    ]:
        assert drawing._compare(expected, drawing.display(original.replace(old, new))), old
    damaged = preview.replace("C 0.795609", "C 0.4")
    assert drawing._compare(expected, drawing.display(damaged))


def test_closed_shapes_and_dashed_runs_are_distinct_even_at_the_same_extrema():
    trace = '<polyline points="1,1 5,1 5,5 1,5" style="stroke-dasharray: 1.42,4.27;"/>'
    square = '<polygon points="1,1 5,1 5,5 1,5"/>'
    diamond = '<polygon points="1,3 3,1 5,3 3,5"/>'
    original = _source(trace + square + diamond)
    assert svg._unread(original, data_shapes={"polyline", "polygon"}) is None
    readers = svg.polyline, svg.rectangle, svg.polygon
    marks = svg.primitives(original, 80, _PANEL, None, readers, (), None)
    assert [p.kind for p in marks] == ["line", "rect", "polygon"]
    before = drawing.display(original)
    for old, new in [("1.42", "1.78"), ("3,5", "2,5"), (square, trace)]:
        assert drawing._compare(before, drawing.display(original.replace(old, new)))


def test_grid_position_is_consumed_once_even_when_data_coincides_on_a_reversed_log_axis():
    scales = dict(
        x=dict(kind="log", limits=[1, 100], invert=True, major=[10], minor=[]),
        y=dict(kind="category", limits=[0, 2], major=[1], minor=[]),
    )
    assert axes.position(scales, _PANEL, "x", 100) == 0
    assert axes.position(scales, _PANEL, "x", 10) == 36
    assert axes.position(scales, _PANEL, "y", 1) == 36
    grid = dict(x_major={"color": "#000000"}, y_major=None, x_minor=None, y_minor=None)
    empty = dict(x=None, y=None)
    facts = dict(cells=dict(panel=_PANEL), axes=scales, ticks=empty, axis_line=empty, grid=grid)
    line = '<polyline points="36,72 36,0" />'
    source = _source(line + line)
    marks = svg.primitives(source, 80, _PANEL, None, [svg.polyline], (), None, axes.scaffold(facts))
    assert marks == [svg.Primitive("line", (36, 72, 36, 0), ("#000000",))]


def test_empty_rectangle_is_still_claimed_but_only_a_closed_path_paints_a_stroke():
    style = 'style="fill: #801418; stroke: #111111; stroke-width: 2;"'
    for width, height in [(50, 0), (0, 50)]:
        x, y = 10 + width, 10 + height
        rectangle = _source(f'<rect x="10" y="10" width="{width}" height="{height}" {style}/>')
        path = _source(f'<path d="M 10 10 L {x} 10 L {x} {y} L 10 {y} z" {style}/>')
        for original, edge in [(rectangle, None), (path, "#111111")]:
            marks = svg.primitives(original, 80, _PANEL, None, [svg.rectangle], (), None)
            assert marks == [svg.Primitive("rect", (10, 10, x, y), ("#801418", edge))]
        assert drawing.segments(rectangle, 80) == []
        assert drawing.painted(rectangle, 80) == []
        assert drawing.painted(path, 80)
        assert drawing.display(rectangle) == []
        assert drawing._compare(drawing.display(rectangle), drawing.display(path))


def test_unfilled_closed_rectangles_retain_each_edge_and_its_colour():
    pen = "stroke: #283950; stroke-width: 1;"
    original = _source(
        f'<rect x="38" y="30" width="16" height="14" style="{pen}"/>'
        f'<rect x="10" y="10" width="16" height="20" style="{pen}"/>'
    )
    found = dict(
        panel=_PANEL,
        source_background="#FFFFFF",
        source_segments=drawing.segments(original, 80),
        source_areas=drawing.painted(original, 80),
        source_marks=drawing.display(original),
    )
    first = "M 10 30 L 26 30 L 26 10 L 10 10"
    second = "M 38 30 L 54 30 L 54 44 L 38 44 L 38 30 z"
    preview = (
        '<svg xmlns="http://www.w3.org/2000/svg">'
        f'<path d="{first} z" style="fill: none; {pen}"/>'
        f'<path d="{second}" style="fill: none; {pen}"/></svg>'
    )
    assert len(found["source_segments"]) == 8
    assert drawing.segments(preview, 80) == found["source_segments"]
    assert not drawing.verify(found, preview, 80)
    # Three open sides cannot stand in for the closed path.
    sides = "M 10 30 L 26 30 M 26 30 L 26 10 M 26 10 L 10 10"
    damaged = preview.replace(first + " z", sides)
    assert drawing.verify(found, damaged, 80)[0] == dict(
        code="strokes_missing", count=1, colors=["#283950"]
    )
    recoloured = preview.replace("#283950", "#283951", 1)
    assert drawing.verify(found, recoloured, 80)[:2] == [
        dict(code="strokes_missing", count=4, colors=["#283950"]),
        dict(code="strokes_extra", count=4, colors=["#283951"]),
    ]
    for fill in ("", "fill: #FFFFFF; "):
        assert not drawing.segments(preview.replace("fill: none; ", fill), 80)


def test_zero_opacity_retains_the_mark_and_removes_its_ink():
    original = _source(
        '<circle cx="22" cy="18" r="3" style="stroke: #903220; fill: #34712A; '
        'fill-opacity: 0; stroke-opacity: 0;"/>'
        '<polyline points="16,8 28,8" style="stroke: #903220; stroke-opacity: 0;"/>'
    )
    marks = svg.primitives(original, 80, _PANEL, None, [svg.circle, svg.polyline], (), None)
    assert [m.style for m in marks] == [("NONE", None), ("NONE",)]
    assert drawing.segments(original, 80) == []
    assert drawing.painted(original, 80) == []
    assert drawing.display(original) == []
    assert drawing.display(original.replace("stroke-opacity: 0", "stroke-opacity: 0.1"))


def test_a_bevel_join_is_an_editable_data_style_and_checked_in_the_picture():
    trace = '<polyline points="3,3 4,9 16,10" style="stroke-linejoin: bevel;"/>'
    original = _source(trace)
    assert svg._unread(original, data_shapes={"polyline"}) is None
    rounded = _source(trace.replace("bevel", "round"))
    assert drawing._compare(drawing.display(original), drawing.display(rounded))
    odd = _source(trace.replace("bevel", "arcs"))
    assert svg._unread(odd, data_shapes={"polyline"})[0] == "r_line_style"


def test_separate_translucent_strokes_have_two_coats_where_they_cross():
    style = "fill: none; stroke: #147B9A; stroke-opacity: 0.5; stroke-width: 4"
    for first, second in (
        ("M 1,3 L 5,3", "M 3,1 L 3,5"),
        ("M 1,3 L 5,4", "M 1,3 L 5,4"),
    ):
        separate = _source("".join(f'<path d="{d}" style="{style}"/>' for d in (first, second)))
        joined = _source(f'<path d="{first} {second}" style="{style}"/>')
        a, b = drawing.display(separate), drawing.display(joined)
        assert drawing._compare(a, b) == [dict(code="stroke_groups")]
        assert drawing._compare(b, a) == [dict(code="stroke_groups")]
        assert not drawing._compare(a, a) and not drawing._compare(b, b)
        assert not drawing._compare(
            drawing.display(separate.replace("0.5", "1")),
            drawing.display(joined.replace("0.5", "1")),
        )
    apart = "M 10,12 L 15,12"
    a = _source(f'<path d="M 1,1 L 5,1" style="{style}"/><path d="{apart}" style="{style}"/>')
    b = _source(f'<path d="M 1,1 L 5,1 {apart}" style="{style}"/>')
    assert not drawing._compare(drawing.display(a), drawing.display(b))


def test_corner_labels_with_the_same_text_belong_to_their_own_axis_once():
    facts = dict(
        cells=dict(
            axis_x=dict(x0=10, x1=50, y0=30, y1=40),
            axis_y=dict(x0=0, x1=10, y0=0, y1=30),
        ),
        axes={d: dict(kind="linear", labels=["4", "6"], title="") for d in "xy"},
        text={f"tick_{d}": dict(size=8) for d in "xy"},
    )
    x4 = dict(text="4", x=9.7, y=37.5, angle=0, align="center")
    y4 = dict(text="4", x=6, y=31.5, angle=0, align="right")
    x6, y6 = dict(x4, text="6", x=40), dict(y4, text="6", y=5)

    def targets(*labels):
        return axes.targets(facts, dict(texts=labels), [], None)[0]

    assert targets(x4, y4, y6, x6) == dict(tick_x=[x4, x6], tick_y=[y4, y6])
    assert targets(y4, y6, x6, x4) == targets(x4, y4, y6, x6)
    for corner in (
        [x4, y4, y4],  # surplus
        [x4],  # missing
        [x4, dict(y4, text="5")],  # wrong text
        [dict(x4, x=6), y4],  # aligned with both
        [y4, dict(x4, x=6)],
    ):
        with pytest.raises(Refusal) as exc:
            targets(*corner, x6, y6)
        assert exc.value.reason_code == "r_tick_text_rearranged"


def test_an_indexed_match_preserves_half_point_edges_ties_and_both_overlap_checks(monkeypatch):
    def mark(x, paint="blue"):
        return dict(kind="circle", paint=paint, box=(x, 1, x + 2, 3))

    # Subtraction rounds the first distance to exactly 0.5 across the origin.
    assert drawing._compare([mark(0.5)], [mark(-1e-17)]) == []
    assert [d["code"] for d in drawing._compare([mark(0.5)], [mark(-1e-6)])] == [
        "marks_missing",
        "marks_extra",
    ]
    # The earlier of two equally good matches wins, even in a higher cell.
    assert drawing._compare([mark(1), mark(0.5)], [mark(1.5), mark(0.5)]) == []
    left, right = mark(6.5), mark(8, "red")
    assert drawing._compare([left, right], [right, left]) == [
        dict(code="paint_order", count=1, what=[["circle blue", "circle red"]])
    ]
    # Same two strokes, touching only after calibration. Their grouping matters
    # in either direction, even across the boundary between spatial cells.
    apart = [dict(mark(5.9), stroke_group=0), dict(mark(8.1), stroke_group=1)]
    joined = [dict(mark(6.2), stroke_group=0), dict(mark(8), stroke_group=0)]
    for a, b in ((apart, joined), (joined, apart)):
        assert drawing._compare(a, b) == [dict(code="stroke_groups")]

    calls = 0
    distance = drawing._apart

    def measured(a, b):
        nonlocal calls
        calls += 1
        return distance(a, b)

    monkeypatch.setattr(drawing, "_apart", measured)
    points = [mark(i * 5) for i in range(300)]
    assert drawing._compare(points, points[::-1]) == []
    assert calls == len(points)


@pytest.mark.parametrize(
    "minor,stepped",
    [([0.1, 0.2, 0.3], False), ([0, 0.1, 0.2], False), ([0, 0.1, 0.2, 0.3], True)],
    ids=["first-gap", "last-gap", "edge-to-edge"],
)
def test_minor_grid_does_not_extrapolate_an_extra_boundary(minor, stepped):
    scale = dict(
        kind="linear", title="", limits=[0, 0.3], major=[0.1, 0.2], labels=["A", "B"], minor=minor
    )
    style = dict(size=9, color="#111111")
    facts = dict(
        cells=dict(panel=_PANEL),
        axes=dict(x=scale, y=scale),
        background=None,
        border=None,
        axis_line=dict(x=None, y=None),
        clip=True,
        ticks=dict(x=None, y=None),
        text=dict(tick_x=style, tick_y=style),
        grid=dict(x_minor=style, y_minor=style),
    )
    edits = []
    axis = axes.build(facts, lambda gid, **values: edits.append(values))
    assert ("fixed_ticks" not in axis) is stepped
    assert any(edit.get("minor_mode") == "step" for edit in edits) is stepped
    if not stepped:
        assert axis["fixed_ticks"]["x"]["minor"] == sorted(set(minor) - {0.1, 0.2})


def test_ribbon_without_a_border_requires_every_empty_stroke_at_its_own_vertices():
    from tavotto.rchart import layers

    ink = 'style="fill: #996633; stroke: none;"'
    shape = f'<polygon points="10,2 20,5 30,2 30,5 20,8 10,6" {ink}/>'
    top = '<polyline points="10,2 20,5 30,2" style="stroke: none;"/>'
    bottom = '<polyline points="30,5 20,8 10,6" style="stroke: none;"/>'
    series = layers.Series("sample", "axes_0.fill_0")
    target = _source(f'<g id="{series.gid}">{shape}</g>')
    paths = [(10, 2), (20, 5), (30, 2), (30, 5), (20, 8), (10, 6)]
    expected = [
        svg.Primitive("polygon", svg.polygon_points(paths), ("#996633", None), series.gid),
        svg.Primitive("line", (10, 2, 20, 5, 30, 2), ("NONE",)),
        svg.Primitive("line", (30, 5, 20, 8, 10, 6), ("NONE",)),
    ]
    plan = [("bands", [series], expected)]

    def compare(source):
        found = dict(
            panel=_PANEL,
            panel_fill=None,
            series=[dict(id=series.id)],
            layer_plan=plan,
            source_primitives=layers._primitives(plan, _source(source), 80, _PANEL, None),
        )
        return layers.verify(found, target, 80)

    assert compare(shape + top + bottom) == []
    assert compare(shape + top)
    assert compare(shape + top.replace("none", "#111111") + bottom)
    assert compare(shape + top + bottom.replace("20,8", "20,12"))
    assert compare(shape + top + bottom + bottom)


def test_polygon_paths_keep_vertices_that_are_not_fill_between_repeats():
    from xml.etree import ElementTree as ET

    # The middle corner in this polygon is intentionally visited twice.
    # Equal first/last points alone cannot identify paired boundaries.
    polygon = ET.Element(svg._SVG + "path", d="M 3 1 L 1 3 L 2 5 L 3 6 L 3 6 L 5 3 L 3 1 Z")
    assert svg._vertices(polygon) == [(3, 1), (1, 3), (2, 5), (3, 6), (3, 6), (5, 3)]
    ordinary = ET.Element(svg._SVG + "polygon", points="2,1 1,2 2,3 3,2 2,1")
    assert svg._vertices(ordinary) == [(2, 1), (1, 2), (2, 3), (3, 2)]


def test_disconnected_polygon_closes_both_outlines_and_paints_translucent_overlap_once():
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure
    from matplotlib.path import Path

    from tavotto.engine import chartregions

    fig = Figure(figsize=(4, 3), dpi=100)
    canvas = FigureCanvasAgg(fig)
    ax = fig.add_axes((0, 0, 1, 1), xlim=(0, 4), ylim=(0, 3))
    ax.set_axis_off()
    item = dict(
        x="x",
        y="y",
        kind="region",
        region=dict(shape="polygon"),
        missing_rows="break",
        style=dict(facecolor="#FF0000", edgecolor="#000000", linewidth=2, alpha=0.5),
    )
    columns = dict(
        x=[0.5, 2.5, 2.5, 0.5, "", 1.5, 1.5, 3.5, 3.5],
        y=[0.5, 0.5, 2.5, 2.5, "", 0.5, 2.5, 2.5, 0.5],
    )
    artist = chartregions.add(ax, item, columns, 1)
    (path,) = artist.get_paths()
    assert list(path.codes).count(Path.MOVETO) == list(path.codes).count(Path.CLOSEPOLY) == 2
    canvas.draw()
    pixels = canvas.buffer_rgba()
    assert pixels[150, 75, 1] == pixels[150, 200, 1] == pixels[150, 300, 1]
    assert 125 <= pixels[150, 200, 1] <= 130 and pixels[150, 20, 1] == 255
    assert pixels[150, 50, 0] < 170 and pixels[150, 150, 0] < 170


def test_rounded_closed_polygons_keep_every_vertex_and_adjacent_edge():
    # R rounds the left edge of this violin to 2,2 while the other device
    # reaches the minimum at the second vertex. Both points must be kept.
    ring = ["2,2", "2,4", "3,7", "6,10", "9,6", "8,4", "6,1"]

    def marks(points, kind="polygon", pen=""):
        text = _source(f'<{kind} points="{" ".join(points)}" style="fill: #338890;{pen}"/>')
        (shape,) = svg.primitives(text, 80, _PANEL, None, [svg.polygon, svg.polyline], (), None)
        (paint,) = drawing.display(text)
        return shape, paint

    def check(other, same, **kwargs):
        a, first = marks(ring, **kwargs)
        b, second = marks(other, **kwargs)
        assert a.matches(b) is same
        assert (drawing._apart(first, second) is not None) is same

    rounded = ["2.004,2", "1.999,4", *ring[2:]]
    check(rounded, True)
    for order in (rounded[2:] + rounded[:2], rounded[::-1], rounded[:1] + rounded[:0:-1]):
        check(order, True)
        check(order, False, pen="stroke-dasharray: 1,3;")
        check(order, False, kind="polyline")
    check([*ring[:2], "3.5,7", *ring[3:]], True)
    check([*ring[:2], "3.501,7", *ring[3:]], False)
    check([*ring[:2], "2.5,5", *ring[2:]], False)
    check([*ring[:2], *ring[3:]], False)
    check([*ring[:2], ring[3], ring[2], *ring[4:]], False)
    # Near-identical overlapping violins with different fills must not
    # exchange their outlines or their paint order.
    second = [*ring[:2], "3.7,7", *ring[3:]]
    (_, a), (_, b) = marks(ring), marks(second)
    b["paint"] = "#883311/#000000"
    assert drawing._compare([a, b], [b, a])[0]["code"] == "paint_order"
    assert drawing._compare([a, b], [dict(a, points=b["points"]), dict(b, points=a["points"])])
