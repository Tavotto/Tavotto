"""Live marker geometry, labels and independent opposite-edge positions."""

import pytest

from tavotto.engine import chartmodel
from tavotto.rchart import drawing
from tavotto.rchart.svg import _text
from tavotto.rendercore.svgcheck import parse_svg, strip_matplotlib_doctype
from tests.test_chart_native import native, setup_chart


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
