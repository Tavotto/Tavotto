"""A legend frame comes from the pen and brush its record saves, never from a plot default.

Compared with Origin's own export of each page: a thin square box, or no box.
"""

import struct
from pathlib import Path

import pytest

from support.origin_http import import_origin_page, read_origin_copy
from tavotto.engine import opju, originchart, originlegend, origintext
from test_chart_native_api import _render, project as _native_project
from test_origin_plot_visibility import _open, _save, _view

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
    paints = (legend["facecolor"], legend["edgecolor"], legend["frame_linewidth"])
    if frame == NONE:
        # A box with neither brush nor pen is reported as no box. Its dormant
        # paints are what switching it on would show.
        assert legend["frameon"] is False
        assert paints == ("#FFFFFF", "#333333", 1)
    else:
        assert legend["frameon"] is True
        assert paints == frame
    # The paint is read from the record, so it has a write-back binding.
    assert {("axes_0.legend", p) for p in ("facecolor", "edgecolor", "frame_linewidth")} <= set(
        fields
    )


def test_an_edited_saved_frame_is_written_back(project):
    client = project[0]
    panel = _open(client, (FIXTURES / "Delaunay.opju").read_bytes(), "Delaunay", "Graph2")
    edited = {
        **panel,
        "patches": [
            *panel["patches"],
            dict(gid="axes_0.legend", prop="edgecolor", value="#116633"),
            dict(gid="axes_0.legend", prop="facecolor", value="#FCEAD3"),
        ],
    }
    view = _view(client, edited)
    cold = _view(client, _open(client, _save(client, edited, view), "copy"))
    assert cold["svg"] == view["svg"]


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
    assert layout.stale_scale == 1.4
    edits = {p["prop"]: p["value"] for p in patches if p["gid"] == "axes_0.legend"}
    assert edits["handletextpad"] == originlegend.SPACE_EM
    assert layout.right - layout.left == 483


def _opened_legend(client, raw, page="Graph2"):
    response = client.post(f"/api/assets/import?name=a.opju&page={page}", data=raw)
    assert response.status_code == 201, response.get_json()
    overrides = response.get_json()["imported_chart"]["overrides"]
    return {e["prop"]: e["value"] for e in overrides if e["gid"] == "axes_0.legend"}


def test_a_legend_spread_out_by_its_author_keeps_its_rows_apart(project):
    # The layer is drawn at 0.77, yet the eight rows of this box stand about two
    # text lines apart in Origin's own export. Its scale cannot explain that height.
    client, _ = project
    raw = (FIXTURES / "RadialBub.opju").read_bytes()
    asset, page = import_origin_page(client, "rows.opju", raw)
    manifest = _render(client, page["chart"], page["overrides"], file=asset)["manifest"]
    elements = {e["gid"]: e for e in manifest["elements"]}
    rows = [e for gid, e in sorted(elements.items()) if gid.startswith("axes_0.legend.texts_")]
    size = next(f["value"] for f in rows[0]["editable"] if f["prop"] == "fontsize")
    height_pt = 4923 * 72 / 600
    tops = sorted(e["bbox"][1] * height_pt for e in rows)
    assert len(tops) == 8
    # Origin 2027 sets the rows 1.945 of their text size apart: measured on its
    # exports of this legend at 12, 18, 24 and 32 pt with 4, 8 and 12 rows.
    assert [(b - a) / size for a, b in zip(tops, tops[1:], strict=False)] == pytest.approx(
        [1.945] * 7, abs=0.01
    )
    # The same exports put the text 0.235 (margin) + 1.79 (swatch) + 0.51 (gap)
    # of the text size from the left edge of the box.
    left = (rows[0]["bbox"][0] - elements["axes_0.legend"]["bbox"][0]) * 6432 * 72 / 600
    assert left / size == pytest.approx(2.535, abs=0.03)


def test_a_box_outgrown_by_a_resaved_layer_scale_does_not_stretch_the_legend(project, monkeypatch):
    # Origin 2027 saves this project with a layer scale of 1 and the old box; its
    # own export of the saved file still draws the legend as before.
    raw = (FIXTURES / "Delaunay.opju").read_bytes()
    padding = []

    def read(client, data):
        legend = _opened_legend(client, data)
        chart = client.post("/api/assets/import?name=a.opju&page=Graph2", data=data)
        binding = chart.get_json()["imported_chart"]["chart"]["binding"]
        padding.append(binding["legend"][0].get("row_padding"))
        return legend

    before = read(project[0], raw)
    sparse, reset = opju.sparse, []

    def resaved(data, start, size, **options):
        record = sparse(data, start, size, **options)
        if size == 385 and struct.unpack_from("<d", record, 139)[0] == 1.4:
            reset.append(size)
            record = record[:139] + struct.pack("<d", 1.0) + record[147:]
        return record

    monkeypatch.setattr(opju, "sparse", resaved)
    after = read(project[0], raw + b"\0")
    assert reset
    assert padding[0] == padding[1] is not None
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


@pytest.mark.parametrize(
    "name, page",
    [
        ("LogLog", "Graph2"),
        ("Delaunay", "Graph2"),
        ("RadialBub", "Graph1"),
        ("Tripartite", "Graph1"),
        ("glStackedLineSymb", "Graph1"),
    ],
)
def test_a_chart_imported_with_the_plot_frame_can_still_be_saved(project, monkeypatch, name, page):
    # The stored panel has no pen or brush for its frame. Saving offers the
    # native ones instead of refusing the panel.
    client, _ = project
    raw = (FIXTURES / f"{name}.opju").read_bytes()
    reader = originchart.import_selected_page
    gid = "axes_0.legend"
    paint = {"frame_rounded", "frame_linewidth", "framealpha", "facecolor", "edgecolor"}

    def former(*args, **kwargs):
        source, chart, patches, omissions = reader(*args, **kwargs)
        patches = [
            {**p, "value": 0.0} if p["gid"] == gid and p["prop"] == "borderpad" else p
            for p in patches
            if not (p["gid"] == gid and p["prop"] in paint | {"handlelength"})
            and not (p["gid"].startswith(gid + ".texts_") and p["prop"] == "fontfamily")
        ]
        return source, chart, patches, omissions

    with monkeypatch.context() as mp:
        mp.setattr(originchart, "import_selected_page", former)
        panel = _open(client, raw, "former", page)

    def save():
        view = _view(client, panel)
        return view, client.post(
            "/api/assets/origin-copy", json={**panel, "chart_revision": view["chart_revision"]}
        )

    _, offered = save()
    assert offered.status_code == 409, offered.get_json()
    assert offered.get_json()["code"] == "origin_copy_legend_layout", offered.get_json()
    patches = offered.get_json()["params"]["patches"]
    assert paint <= {p["prop"] for p in patches}
    assert not any(gid not in p["gid"] for p in patches)
    panel["patches"].extend(patches)
    view, saved = save()
    assert saved.status_code == 201, saved.get_json()
    cold = _open(client, read_origin_copy(saved.get_json()), "copy", page)
    assert _view(client, cold)["svg"] == view["svg"]
