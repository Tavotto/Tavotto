"""Private controls for the point where only the arrow leaves the page."""

from xml.etree import ElementTree as ET

import pytest

from tavotto.engine import chartmodel
from tests.test_chart_native import NS, element, native, setup_chart


@pytest.mark.parametrize("with_join", [True, False])
def test_page_cut_does_not_reset_an_open_arrow_dash(with_join):
    _, model, _, frame = setup_chart()
    model["dataset"]["columns"]["x"] = [0.125, 0.25]
    model["data_digest"] = chartmodel.digest_of(model["dataset"])
    line = model["series"][0]
    line["segment_heads"] = dict(type="open", ends="last", head_pt=[36, 42])
    line["style"].update(linestyle="--", linewidth=1.5)
    if with_join:
        line["line_join"] = "round"
    chartmodel.validate_model(model)
    result = native(model, frame)
    gid = "axes_0.lines_0"
    geometry = element(result, gid)["geometry"]
    assert geometry["paths"][1]["points"] == [[-0.12, 0.68], [0.3, 0.5], [-0.12, 0.32]]
    group = ET.fromstring(result["fragment"]).find(f".//*[@id='{gid}']")
    _, head = group.findall(f"{NS}path")
    assert "stroke-dasharray" in head.get("style")
    coords = head.get("d").replace("M", " ").replace("L", " ")
    assert [float(x) for x in coords.split()] == [-12, 68, 30, 50, -12, 32]


@pytest.mark.parametrize("dpi", [72, 144, 288])
def test_dashed_shaft_with_outside_tail_keeps_its_tip_painted(dpi):
    import numpy as np
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    from tavotto.engine import chartarrows, chartpathclip

    figure = Figure(figsize=(2, 1), dpi=dpi)
    canvas = FigureCanvasAgg(figure)
    ax = figure.add_axes((0, 0, 1, 1))
    ax.set(xlim=(0, 144), ylim=(0, 72))
    ax.set_axis_off()
    (line,) = ax.plot([-19, 103], [36, 36], color="blue", linewidth=1, linestyle="--")
    chartpathclip.preserve_rows(line)
    heads = dict(type="closed", ends="last", head_pt=[40, 40], fill="#FF0000")
    chartarrows.attach(line, heads, 1)
    canvas.draw()
    pixels = np.asarray(canvas.buffer_rgba())
    step = dpi // 72
    assert pixels[28 * step, 74 * step, :3].tolist() == [255, 0, 0]
