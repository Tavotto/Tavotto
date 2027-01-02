"""Live marker geometry, labels and independent opposite-edge positions."""

import io
import json
from functools import partial
from pathlib import Path

import pytest

from tavotto.engine import chartmodel, originchart, svgchart
from tavotto.rchart import axes, drawing
from tavotto.rchart.svg import _text
from tavotto.rendercore.svgcheck import parse_svg, strip_matplotlib_doctype
from tests.test_chart_native import native, setup_chart


@pytest.mark.parametrize("edge,x", [("left", 40), ("center", 50), ("right", 60)])
def test_the_device_can_describe_one_caption_from_either_end_or_the_centre(edge, x):
    # A 20 pt word spans [40, 60]. Its 80% justification point is at x=56,
    # 6 pt to the right of the tick, whichever end the SVG device reports.
    caption = dict(labels=["Text"], values=[5], angle=0, align=[0.8, 1], cap_em=0.7, line_step=1.1)
    facts = dict(
        axes=dict(
            x=dict(kind="linear", limits=[0, 10], title="", caption=caption),
            y=dict(hidden=True, title=""),
        ),
        cells=dict(panel=dict(x0=0, x1=100, y0=0, y1=100)),
        ticks=dict(x=dict(length=3)),
    )
    mark = dict(text="Text", x=x, y=112, width=20, size=10, align=edge, angle=0)
    axis = {}
    axes.targets(facts, {"texts": [mark]}, [], None, axis)
    assert axis["tick_anchors"]["bottom"]["offset_pt"] == [6, 2]


def _axis(direction, scale):
    _, model, _, frame = setup_chart()
    host = dict(major=[dict(value=0.25, label="near")], minor=[])
    far = dict(major=[dict(value=0.15, label="low"), dict(value=0.75, label="high")], minor=[0.5])
    mark = dict(near=True, far=False, direction=direction, length=6, width=0.9, cap="butt")
    align = dict(align=[0.5, 0], cap_em=0.7, line_step=1.08)
    model["axes"][0].update(
        fixed_ticks={"x": host},
        secondary_ticks={"x": dict(major=direction, minor="out")},
        opposite_ticks={"x": far},
        tick_anchors=dict(bottom=dict(align, offset_pt=[0, 2]), top=dict(align, offset_pt=[0, -2])),
        tick_geometry=dict(length_scale=scale),
        tick_marks=dict(x_major=mark),
        secondary_minor_tick_length_ratio={"x": 0.5},
    )
    chartmodel.validate_model(model)
    return model, frame


def _draw(model, frame, *edits):
    length = dict(gid="axes_1.xticks", prop="length", value=6)
    result = native(model, frame, [length, *edits])
    assert not result["unrestored"]
    data = strip_matplotlib_doctype(result["fragment"])
    root = parse_svg(data)
    texts = [_text(node) for node in root.findall(".//{*}text")]
    return {t["text"]: (t["x"], t["y"]) for t in texts}, drawing.segments(
        data.decode(), float("inf")
    )


@pytest.mark.parametrize(
    "case", ["origin-frame", "host-locations", "independent-locations", "raised-pair"]
)
def test_unchanged_edges_keep_the_exact_svg_and_manifest_bytes(monkeypatch, case):
    if case == "origin-frame":
        from tests.test_origin_source_text import ENGINE, _draw as draw_page

        source = Path(__file__).parent / "fixtures/origin/frame-ticks.opju"
        page, chart, edits, _ = originchart.import_page(source.read_bytes(), ENGINE)
        assert set(chart["model"]["axes"][0]["secondary_ticks"]) == {"x", "y"}
        render = partial(draw_page, chart, page, edits)
    else:
        model, frame = _axis("in", 1)
        axis = model["axes"][0]
        axis.update(
            data_on_top=True,
            axis_paint=[dict(side=side, cap="butt") for side in ("top", "bottom")],
        )
        if case == "host-locations":
            del axis["fixed_ticks"], axis["opposite_ticks"], axis["tick_anchors"]
        if case != "independent-locations":
            axis["labels_over_data"] = True
        chartmodel.validate_model(model)
        render = partial(native, model, frame)

    def snapshot():
        result = render()
        return result["fragment"], json.dumps(result["manifest"], allow_nan=False).encode()

    svg, manifest = snapshot()
    # Exercise the original paint path on the same machine with the same fonts.
    monkeypatch.setattr(svgchart, "_paired_edges", lambda ax, cfg: {})
    previous_svg, previous_manifest = snapshot()
    if case == "raised-pair":  # The opt-in changes paint order but keeps object identities.
        assert svg != previous_svg
        current = [e["gid"] for e in json.loads(manifest)["elements"]]
        assert current == [e["gid"] for e in json.loads(previous_manifest)["elements"]]
    else:
        assert svg == previous_svg
        assert manifest == previous_manifest


@pytest.mark.parametrize(
    "direction,external,minor", [("in", 0, 3), ("out", 6, 3), ("inout", 3, 1.5)]
)
@pytest.mark.parametrize("scale", [1, 1.25])
def test_both_anchors_use_the_outer_arm_after_marker_scaling(direction, external, minor, scale):
    model, frame = _axis(direction, scale)
    words, strokes = _draw(model, frame)
    assert words["near"] == pytest.approx((30, 92 + external * scale))
    assert words["high"] == pytest.approx((70, 8 - external * scale))
    # A secondary minor arm follows the unscaled major on that same side
    # and shares its physical unit, even when the major points inwards.
    top = [
        (lo, hi)
        for _, d, at, lo, hi, _ in strokes
        if d == "x" and abs(at - 50) < 0.01 and hi <= 10.01
    ]
    assert len(top) == 1 and top[0] == pytest.approx((10 - minor * scale, 10))


def test_zoom_keeps_opposite_breaks_in_host_units_and_clips_the_labels():
    model, frame = _axis("out", 1)
    zoom = dict(gid="axes_0", prop="xlim", value=[0.3, 0.8])
    words, _ = _draw(model, frame, zoom)
    assert "low" not in words and "near" not in words
    assert words["high"][0] == pytest.approx(82)
    words, _ = _draw(model, frame, dict(zoom, value=[0, 2]))
    assert words["low"][0] == pytest.approx(16)
    assert words["high"][0] == pytest.approx(40)


def test_opposite_positions_follow_the_logarithmic_host_transform():
    model, frame = _axis("out", 1)
    axis = model["axes"][0]
    axis.update(xscale="log", xlim=[0.01, 1.0])
    axis["opposite_ticks"]["x"]["major"][0]["value"] = 0.1
    chartmodel.validate_model(model)
    words, _ = _draw(model, frame)
    assert words["low"][0] == pytest.approx(50)


@pytest.mark.parametrize("dim,side,opposite", [("x", "top", "bottom"), ("y", "right", "left")])
@pytest.mark.parametrize("paired", [False, True])
def test_moving_the_host_carries_its_grid_without_substituting_the_other_breaks(
    dim, side, opposite, paired
):
    _, model, _, frame = setup_chart()
    host = dict(major=[dict(value=0.25, label="host")], minor=[])
    secondary = dict(major=[dict(value=0.75, label="other")], minor=[])
    mark = dict(near=False, far=True, direction="out", length=5, width=0.9, cap="butt")
    anchor = dict(align=[0, 0], cap_em=0.7, line_step=1.08, offset_pt=[0, 0])
    grid = dict(visible=True, color="#548342", linestyle="-", linewidth=0.8)
    axis = model["axes"][0]
    axis[dim + "_axis_side"] = side
    axis.update(
        fixed_ticks={dim: host},
        tick_anchors={side: anchor},
        tick_marks={dim + "_major": mark},
        gridlines={dim + "_major": grid},
    )
    if paired:
        axis.update(
            secondary_ticks={dim: dict(major="out", minor=None)}, opposite_ticks={dim: secondary}
        )
        axis["tick_anchors"][opposite] = anchor
    chartmodel.validate_model(model)
    result = native(model, frame)
    data = strip_matplotlib_doctype(result["fragment"])
    labels = [_text(node) for node in parse_svg(data).findall(".//{*}text")]
    words = {t["text"]: t for t in labels}
    assert (words["host"]["x"], words["host"]["y"]) == pytest.approx(
        (30, 5) if dim == "x" else (95, 70)
    )
    assert ("other" in words) == paired
    if paired:
        assert words["other"][dim] == pytest.approx(70 if dim == "x" else 30)
        assert (words["other"]["y"] > 90) if dim == "x" else (words["other"]["x"] < 10)
    segments = drawing.segments(data.decode(), float("inf"))
    positions = [at for ink, d, at, *_ in segments if ink == grid["color"] and d == dim]
    assert positions == pytest.approx([30 if dim == "x" else 70])


def test_only_single_solid_butt_strokes_with_identical_endpoints_have_no_ink():
    def segments(body, group="", device=False):
        style = 'class="svglite"' if device else ""
        root = f'<svg xmlns="http://www.w3.org/2000/svg"><g {style} {group}>{body}</g></svg>'
        return drawing.segments(root, 80)

    style = 'style="stroke: #214456"'
    for segment in (
        f'<line x1="15" y1="8" x2="15" y2="8" {style}/>',
        f'<polyline points="15,8 15,8" {style}/>',
        f'<path d="M 15,8 L 15,8" {style}/>',
    ):
        assert not segments(segment)  # SVG defaults to butt.
        assert segments(segment, device=True)  # svglite sets round in the stylesheet.
        assert not segments(segment, 'style="stroke-linecap: butt"', device=True)
        assert segments(segment, 'stroke-linecap="round"')
        assert segments(segment, 'style="stroke-linecap: square"')
        assert segments(segment, 'stroke-dasharray="3,1"')
    assert segments(f'<path d="M 15,8 L 15.000001,8" {style}/>')
    assert segments(f'<path d="M 15,8 L 15,8 M 15,10 L 15,10" {style}/>')


@pytest.mark.parametrize("cap", ["butt", "round", "square"])
def test_a_missing_round_or_square_dot_remains_a_picture_difference(cap):
    body = (
        '<polyline points="12,10 12,10" style="stroke: #891642; stroke-width: 3; '
        f'stroke-linecap: {cap}"/>'
    )
    svg = f'<svg xmlns="http://www.w3.org/2000/svg">{body}</svg>'
    assert bool(drawing.segments(svg, 80)) == (cap != "butt")
    assert bool(drawing.painted(svg, 80)) == (cap != "butt")
    assert bool(drawing._compare(drawing.display(svg), [])) == (cap != "butt")


def test_each_live_figure_can_draw_twice_through_tick_edits_and_undo(monkeypatch):
    from matplotlib.figure import Figure

    save = Figure.savefig
    checked = []

    def twice(figure, stream, **kwargs):
        # Draw the very same artists twice, without the chart document cache
        # or a fresh scaffold in between. The caller already omits SVG dates.
        other = io.BytesIO()
        save(figure, stream, **kwargs)
        save(figure, other, **kwargs)
        assert stream.getvalue() == other.getvalue()
        checked.append(figure)

    monkeypatch.setattr(Figure, "savefig", twice)
    model, frame = _axis("out", 1)
    axis = model["axes"][0]
    axis.update(labels_over_data=True, data_on_top=True)
    axis["fixed_ticks"]["x"]["major"][0]["label"] = "row\none"
    angle = dict(gid="axes_0.xticks", prop="rotation", value=56)
    size = dict(angle, prop="fontsize", value=18)
    length = dict(angle, prop="length", value=10)
    pictures = []
    for changes in ([], [size], [size, length], [size], []):
        result = native(model, frame, [angle, *changes])
        assert not result["unrestored"]
        pictures.append(result["fragment"])
    assert len(checked) == len(pictures)
    assert len(set(pictures)) == 3
    assert pictures[0] == pictures[4] and pictures[1] == pictures[3]


@pytest.mark.parametrize("rotation", [0, 15, 90])
def test_fractional_alignment_of_a_line_does_not_depend_on_the_longest_sibling(rotation):
    model, frame = _axis("out", 1)
    axis = model["axes"][0]
    axis["tick_anchors"]["bottom"]["align"] = [0.16, 1]
    axis["fixed_ticks"]["x"]["major"] = [
        dict(value=0.25, label="short\nA much longer line"),
        dict(value=0.75, label="short"),
    ]
    angle = dict(gid="axes_0.xticks", prop="rotation", value=rotation)
    result = native(model, frame, [angle])
    root = parse_svg(strip_matplotlib_doctype(result["fragment"]))
    words = [_text(n) for n in root.findall(".//{*}text") if n.text == "short"]
    assert len(words) == 2
    assert words[1]["x"] - words[0]["x"] == pytest.approx(40, abs=0.001)
    assert words[1]["y"] == pytest.approx(words[0]["y"], abs=0.001)
