"""A legend frame comes from the pen and brush its record saves, never from a plot default.

Compared with Origin's own export of each page: a thin square box, or no box.
"""

from pathlib import Path

import pytest

from tavotto.engine import chartregions, originchart

FIXTURES = Path(__file__).parent / "fixtures/origin/originlab"
NONE = ("none", "none", 0)
WHITE = ("#FFFFFF", "#000000", 0.5)


@pytest.mark.parametrize(
    "name, page, frame",
    [
        ("ColumnLine", "Graph1", NONE),
        ("Delaunay", "Graph2", ("#FFFFFF", "#000000", 0.298)),
        ("ErrorRectangle", "Graph2", WHITE),
        ("LogLog", "Graph2", NONE),
        ("RadialBub", "Graph1", NONE),
        ("Tripartite", "Graph1", ("none", "#000000", 1)),
        ("Tripartite", "Graph2", ("none", "#000000", 1)),
        ("Tripartite", "Graph4", ("none", "#000000", 1)),
        ("ellipse", "Graph1", WHITE),
        ("glStackedLineSymb", "Graph1", NONE),
    ],
)
def test_the_saved_frame_replaces_the_plot_default(name, page, frame):
    fields = {}
    _, _, patches, _ = originchart.import_page(
        (FIXTURES / f"{name}.opju").read_bytes(),
        {"tavotto": "t", "matplotlib": "t", "numpy": "t"},
        page=page,
        fields=fields,
        layout={},
    )
    legend = {p["prop"]: p["value"] for p in patches if p["gid"] == "axes_0.legend"}
    assert legend["frame_rounded"] is False
    assert (legend["facecolor"], legend["edgecolor"], legend["frame_linewidth"]) == frame
    # Preview only: these pages gain no write-back binding for the frame.
    assert not {("axes_0.legend", p) for p in ("facecolor", "edgecolor", "frame_linewidth")} & set(
        fields
    )


@pytest.mark.parametrize("data_pen, key_pen", [(1.0, 0.24), (0.0, 0.0)])
@pytest.mark.parametrize("shape", ["ellipse", "rectangle"])
def test_an_error_region_key_has_a_hairline_outline(shape, data_pen, key_pen):
    from matplotlib.figure import Figure

    figure = Figure()
    ax = figure.subplots()
    series = dict(
        id="plot1",
        x="x",
        y="y",
        region=dict(shape=shape, radius_x="w", radius_y="h"),
        style=dict(facecolor="#5E9AEC", edgecolor="#515151", linewidth=data_pen),
    )
    columns = dict(x=[1.0], y=[1.0], w=[0.5], h=[0.5])
    region = chartregions.add(ax, series, columns, 1)
    handler = chartregions.legend_handler(None)
    legend = ax.legend([region], ["Y"], handler_map={region: handler})
    assert region.get_linewidth()[0] == data_pen
    assert legend.legend_handles[0].get_linewidth() == key_pen
