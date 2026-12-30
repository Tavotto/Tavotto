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
