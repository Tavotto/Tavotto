"""A source-supplied box is a single selectable and measurable object."""

import io
import xml.etree.ElementTree as ET

import pytest

from tavotto.engine import chartregions


@pytest.mark.parametrize("horizontal", [False, True])
def test_whiskers_caps_and_outliers_belong_to_the_summary_box(horizontal):
    from matplotlib.backend_bases import MouseEvent
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    fig = Figure(figsize=(5, 4), dpi=100)
    canvas = FigureCanvasAgg(fig)
    ax = fig.add_subplot()
    ax.set_axis_off()
    spec = dict(
        part="summary",
        width=0.6,
        cap_width=0.4,
        outliers=dict(column="extremes", markersize=8, markeredgewidth=1),
    )
    if horizontal:
        spec["orientation"] = "horizontal"
    box = chartregions.add(
        ax,
        dict(kind="region", x="group", y="five", quartile_box=spec),
        dict(group=[1], five=[-5, 1, 3, 6, 10], extremes=[-18, 45]),
        1,
    )
    box.set_gid("single-box")
    box.set_linestyle("--")
    ax.autoscale_view()
    canvas.draw()
    low, high = ax.get_xlim() if horizontal else ax.get_ylim()
    assert low < -18 < 45 < high
    bounds = box.get_window_extent(canvas.get_renderer())

    def locate(position, value):
        return ax.transData.transform((value, position) if horizontal else (position, value))

    for pair in ((1, 3), (1, 8), (1, -2), (1.15, 10), (1, -18), (1, 45)):
        x, y = locate(*pair)
        assert bounds.contains(x, y)
        assert box.contains(MouseEvent("button_press_event", canvas, x, y))[0]
    assert not box.contains(MouseEvent("button_press_event", canvas, *locate(1.2, 35)))[0]
    svg = io.BytesIO()
    fig.savefig(svg, format="svg")
    group = ET.fromstring(svg.getvalue()).find(".//*[@id='single-box']")
    paths = list(group.iter("{http://www.w3.org/2000/svg}path"))
    # Two whiskers, two caps, the body and the median all follow the pen.
    assert sum("stroke-dasharray" in node.get("style", "") for node in paths) == 6
    assert len(list(group.iter("{http://www.w3.org/2000/svg}use"))) == 2


@pytest.mark.parametrize("horizontal", [False, True])
def test_summary_box_symbol_size_pick_visibility_and_legacy_circle(horizontal):
    from matplotlib import rc_context
    from matplotlib.backend_bases import MouseEvent
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    fig = Figure(figsize=(5, 4), dpi=100)
    canvas = FigureCanvasAgg(fig)
    ax = fig.add_subplot()
    ax.set_axis_off()
    ax.set_xlim(-15, 15)
    ax.set_ylim(-15, 15)
    dots = dict(column="tail", markersize=24, markeredgewidth=0)
    spec = dict(part="summary", width=0.7, outliers=dots)
    if horizontal:
        spec["orientation"] = "horizontal"
    box = chartregions.add(
        ax,
        dict(kind="region", x="group", y="five", quartile_box=spec),
        dict(group=[1], five=[-3, -2, 0, 2, 3], tail=[10]),
        1,
    )
    box.set_gid("whole")

    def picture():
        with rc_context({"svg.hashsalt": "outlier"}):
            svg = io.BytesIO()
            fig.savefig(svg, format="svg", metadata={"Date": None})
            return svg.getvalue()

    # A summary stored without a profile still paints the same nominal circle.
    old = picture()
    dots["marker"] = dict(shape="o", width=1, height=1, offset_y=0)
    assert picture() == old
    dots["marker"] = dict(shape="^", width=1.34, height=1.16, offset_y=0.19)
    box.set_edgecolor("#A55225")
    canvas.draw()
    x, y = ax.transData.transform((10, 1) if horizontal else (1, 10))
    tip = MouseEvent("button_press_event", canvas, x, y + 21)
    bounds = box.get_window_extent(canvas.get_renderer())
    assert bounds.contains(tip.x, tip.y) and box.contains(tip)[0]
    assert b"#a55225" in picture()
    dots["markersize"] = 8
    assert not box.contains(tip)[0]
    assert box.get_window_extent(canvas.get_renderer()).y1 < bounds.y1
    dots["markersize"] = 24
    box.set_visible(False)
    assert not box.contains(tip)[0] and b'id="whole"' not in picture()
    box.set_visible(True)
    box.set_edgecolor("#000000")
    del dots["marker"]
    assert picture() == old
