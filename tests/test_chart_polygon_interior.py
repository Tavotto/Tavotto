"""Interior strokes travel with one polygon, including retraces and overprints."""

import io
import re
import xml.etree.ElementTree as ET

import pytest

from tavotto.engine import chartregions


@pytest.mark.parametrize("fixed", [False, True])
def test_interior_strokes_share_the_polygon_without_losing_path_order(fixed):
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    fig = Figure(figsize=(5, 4), dpi=100)
    canvas = FigureCanvasAgg(fig)
    ax = fig.add_subplot()
    ax.set_axis_off()
    ax.set_xscale("log")
    ax.set_xlim(1000, 1)
    ax.set_ylim(-2, 4)
    strokes = dict(paths=[[0, 2, 0], [1, 3], [1, 3]], dashes=[4, 2], alpha=0.4)
    if fixed:
        strokes.update(color="#E17A92", linewidth=1.5)
    polygon = chartregions.add(
        ax,
        dict(
            kind="region",
            x="x",
            y="y",
            region=dict(shape="polygon", interior_lines=strokes),
            style=dict(facecolor="#88A1DD", edgecolor="#333333", linewidth=1),
        ),
        dict(x=[10, 20, 40, 20], y=[0, -1, 0, 3]),
        1,
    )
    polygon.set_gid("sample")
    canvas.draw()
    assert len(ax.collections) == 1 and not ax.lines

    def picture():
        out = io.BytesIO()
        fig.savefig(out, format="svg")
        assert polygon.get_gid() == "sample"
        return ET.fromstring(out.getvalue()).find(".//*[@id='sample']")

    def compare(color, width):
        if fixed:
            color, width = "#E17A92", 1.5
        paths = list(picture().iter("{http://www.w3.org/2000/svg}path"))
        first, second, last = paths[-3:]
        assert second.get("d") == last.get("d")
        assert first.get("d").count("L") == 2 and "z" not in first.get("d").lower()
        xy = re.findall(r"[-+\d.]+", first.get("d"))
        assert xy[:2] == xy[4:6] and xy[0] != xy[2] and xy[1] == xy[3]
        for part in (first, second, last):
            style = part.get("style")
            assert "stroke: " + color.lower() in style
            assert "stroke-opacity: 0.4" in style
            assert f"stroke-dasharray: {4 * width:g},{2 * width:g}" in style
            assert "clip-path" in part.attrib

    compare("#333333", 1)
    polygon.set_edgecolor("#254997")
    polygon.set_linewidth(2.5)
    compare("#254997", 2.5)
    polygon.set_visible(False)
    assert picture() is None
