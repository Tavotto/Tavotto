"""Native segment selection includes the entire physical head."""

import io
from types import SimpleNamespace
from xml.etree import ElementTree as ET

import pytest

from tavotto.engine import chartarrows


@pytest.mark.parametrize("closed", [False, True])
def test_head_bounds_and_hit_area_are_in_display_points(closed):
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    figure = Figure(figsize=(6, 4), dpi=144)
    canvas = FigureCanvasAgg(figure)
    ax = figure.add_subplot()
    ax.set_xscale("log")
    ax.set_xlim(1000, 1)
    ax.set_ylim(-1, 1)
    ax.set_axis_off()
    (line,) = ax.plot([10, 9], [0, 0], linewidth=1)
    heads = dict(type="closed" if closed else "open", ends="last", head_pt=[40, 20])
    chartarrows.attach(line, heads, 1)
    canvas.draw()
    renderer = canvas.get_renderer()
    for limit in (1, 4):
        ax.set_xlim(1000, limit)
        tip = ax.transData.transform((9, 0))
        x, y = tip
        box = line.get_window_extent(renderer)
        assert box.extents == pytest.approx((x - 41, y - 41, x + 1, y + 41))

        def hit(a, b):
            return line.contains(SimpleNamespace(x=a, y=b, canvas=canvas))[0]

        assert hit(x - 38, y + 38)
        assert hit(x - 37, y + 14) is closed
        assert not hit(x - 68, y + 60)
    line.set_linewidth(4)
    assert line.get_window_extent(renderer).height == pytest.approx(88)
    line.set_visible(False)
    assert not hit(x, y) and not hit(x - 38, y + 38)


def test_zero_length_uses_the_device_angle_instead_of_dropping_the_arrow():
    head = dict(ends="both", head_pt=[8, 5])
    wing = ((8, -2), (3, 2), (8, 6))
    assert list(chartarrows.vertices((3, 2), (3, 2), head, y_down=True)) == [wing, wing]


@pytest.mark.parametrize("kind", ["open", "hollow", "filled"])
def test_manifest_uses_the_wings_and_the_shaft_for_a_single_pick_target(kind):
    from tavotto.engine import chartmodel
    from tests.test_chart_native import element, native, setup_chart

    _, model, _, frame = setup_chart()
    model["dataset"]["columns"]["x"] = [0.26, 0.49]
    model["data_digest"] = chartmodel.digest_of(model["dataset"])
    heads = dict(type="open" if kind == "open" else "closed", ends="both", head_pt=[24, 36])
    if kind == "hollow":
        heads["fill"] = "none"
    model["series"][0]["segment_heads"] = heads
    gid = "axes_0.lines_0"
    result = native(model, frame, [dict(gid=gid, prop="linewidth", value=4)])
    target = element(result, gid)
    assert target["bbox"] == pytest.approx([0.112, 0.36, 0.576, 0.28])
    hit = target["geometry"]
    assert hit["kind"] == "multi_path" and hit["stroke_pt"] == 4 and hit["stroke"]
    assert hit["fill"] is (kind == "filled")
    shaft, start, end = hit["paths"]
    assert shaft["points"] == [[0.308, 0.5], [0.492, 0.5]]
    assert start["points"] == [[0.668, 0.38], [0.308, 0.5], [0.668, 0.62]]
    assert end["points"] == [[0.132, 0.62], [0.492, 0.5], [0.132, 0.38]]
    assert start["closed"] == end["closed"] == (kind != "open")
    assert not shaft["closed"]


@pytest.mark.parametrize("fill", [None, "none", "#458761"])
def test_translucent_head_and_shaft_follow_their_own_paint_order(fill):
    from matplotlib.figure import Figure

    figure = Figure(figsize=(3, 2))
    ax = figure.add_subplot()
    ax.set_axis_off()
    (line,) = ax.plot([1, 2], [0.5, 1], color="#986754", alpha=0.4, linewidth=1.5)
    line.set_gid("shaft")
    heads = dict(type="closed", ends="both", head_pt=[21, 16])
    if fill:
        heads["fill"] = fill
    chartarrows.attach(line, heads, 1)
    for color, width in (("#986754", 1.5), ("#815923", 2.5)):
        line.set_color(color)
        line.set_linewidth(width)
        page = io.BytesIO()
        figure.savefig(page, format="svg")
        shaft, start, end = ET.fromstring(page.getvalue()).findall(".//*[@id='shaft']/{*}path")
        assert "fill: none" in shaft.get("style")
        for path in (shaft, start, end):
            style = path.get("style")
            assert f"stroke: {color}" in style and f"stroke-width: {width}" in style
            assert "opacity: 0.4" in style
            assert path.get("clip-path") == shaft.get("clip-path")
        for path in (start, end):
            assert path.get("d").strip().endswith("z")
            assert f"fill: {fill or color}" in path.get("style")
