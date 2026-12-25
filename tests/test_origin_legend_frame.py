"""A legend frame comes from the pen and brush its record saves, never from a plot default.

Compared with Origin's own export of each page: a thin square box, or no box.
"""

import struct
from pathlib import Path

import pytest

from tavotto.engine import chartregions, opju, originchart, originlegend, origintext
from test_chart_native_api import project as _native_project

project = _native_project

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


@pytest.mark.parametrize(
    "data_pen, key_pen", [(0.0, 0.0), (0.1, 0.1), (1.0, 0.24), (4.0, 0.3), (16.0, 1.2)]
)
@pytest.mark.parametrize("shape", ["ellipse", "rectangle"])
def test_an_error_region_key_is_outlined_with_a_share_of_the_data_pen(shape, data_pen, key_pen):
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
    assert legend.legend_handles[0].get_linewidth() == pytest.approx(key_pen)


@pytest.mark.parametrize(
    "name, page",
    [
        ("ErrorRectangle", "Graph2"),
        ("LogLog", "Graph2"),
        ("Tripartite", "Graph1"),
        ("ellipse", "Graph1"),
    ],
)
def test_the_label_keeps_a_space_and_the_rows_stay_inside_the_saved_box(project, name, page):
    client = project[0]
    response = client.post(
        f"/api/assets/import?name={name}.opju&page={page}",
        data=(FIXTURES / f"{name}.opju").read_bytes(),
    )
    assert response.status_code == 201, response.get_json()
    opened = response.get_json()["imported_chart"]
    patches = {e["prop"]: e["value"] for e in opened["overrides"] if e["gid"] == "axes_0.legend"}
    # Half a row of inset at most, and never at the cost of the gap to the label.
    assert patches["handletextpad"] >= originlegend.SPACE_EM - 0.02
    assert patches["borderpad"] > 0
    families = {
        e["value"]
        for e in opened["overrides"]
        if e["gid"].startswith("axes_0.legend.texts_") and e["prop"] == "fontfamily"
    }
    assert families == {origintext.INHERITED_FAMILY}


def test_a_box_saved_at_an_unapplied_layer_scale_does_not_stretch_the_legend():
    # Delaunay keeps a layer scale of 1.4 that Origin does not apply to the legend;
    # Origin draws the frame 39.8 pt wide, the saved box is 58 pt.
    layout = {}
    _, _, patches, _ = originchart.import_page(
        (FIXTURES / "Delaunay.opju").read_bytes(),
        {"tavotto": "t", "matplotlib": "t", "numpy": "t"},
        page="Graph2",
        fields={},
        layout=layout,
    )
    layout = layout["legend"]
    assert layout.stale_rect
    edits = {p["prop"]: p["value"] for p in patches if p["gid"] == "axes_0.legend"}
    assert edits["handletextpad"] == originlegend.SPACE_EM
    assert layout.right - layout.left == 483


def _opened_legend(client, raw, page="Graph2"):
    response = client.post(f"/api/assets/import?name=a.opju&page={page}", data=raw)
    assert response.status_code == 201, response.get_json()
    overrides = response.get_json()["imported_chart"]["overrides"]
    return {e["prop"]: e["value"] for e in overrides if e["gid"] == "axes_0.legend"}


def test_a_box_outgrown_by_a_resaved_layer_scale_does_not_stretch_the_legend(project, monkeypatch):
    # Origin 2027 saves this project with a layer scale of 1 and the old box; its
    # own export of the saved file still draws the legend as before.
    raw = (FIXTURES / "Delaunay.opju").read_bytes()
    before = _opened_legend(project[0], raw)
    sparse, reset = opju.sparse, []

    def resaved(data, start, size, **options):
        record = sparse(data, start, size, **options)
        if size == 385 and struct.unpack_from("<d", record, 139)[0] == 1.4:
            reset.append(size)
            record = record[:139] + struct.pack("<d", 1.0) + record[147:]
        return record

    monkeypatch.setattr(opju, "sparse", resaved)
    after = _opened_legend(project[0], raw + b"\0")
    assert reset
    for prop in ("borderpad", "labelspacing", "handletextpad", "loc_frac"):
        assert after[prop] == pytest.approx(before[prop], abs=2e-3), prop


@pytest.mark.parametrize("wider, spread", [(1.0, True), (1.6, False)])
def test_only_a_box_outgrown_on_both_sides_loses_its_rows(wider, spread):
    # Wide row spacing makes the box higher, never wider than its text.
    font, rows, text = 10, 2, 50
    box = originchart.LegendBox(
        record=(0, 0),
        left=0,
        right=round(text * wider * 10),
        top=0,
        bottom=400,
        unit_pt=0.1,
        page_width=5000,
        page_height=4000,
        top_fraction=0,
        anchor_corner=None,
        font_scaled=False,
    )
    values = dict(
        fontsize=font,
        handlelength=originchart.ROW_BOX_SAMPLE,
        borderpad=0.0,
        labelspacing=0.0,
        handletextpad=0.0,
        loc_frac=[0, 0],
    )
    edits = originchart.fit_legend(
        dict(rect=[0, 0, text * wider, 40], entries=[{}] * rows),
        [originchart.make_patch("legend", prop, value) for prop, value in values.items()],
        lambda: {"legend": dict(bbox=[0, 0, text / 500, 20 / 400])},
        dict(w_pt=500, h_pt=400),
        box,
        "legend",
    )
    assert ({e["prop"]: e["value"] for e in edits}["labelspacing"] > 0) is spread
