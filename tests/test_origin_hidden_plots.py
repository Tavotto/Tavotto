"""Plots the file hides are read as shown ones and then hidden."""

import sys
from pathlib import Path

import pytest

from tavotto.engine import (
    chartmodel,
    chartprofile,
    opju,
    originchart,
    originreplay,
    originwrite,
    svgchart,
)
from test_chart_native_api import project  # noqa: F401
from test_origin_plot_visibility import _open, _save, _toggle, _view

FIXTURES = Path(__file__).parent / "fixtures" / "origin" / "originlab"
ENGINE = dict(tavotto="test", matplotlib="test", numpy="test")


def hide_first_plot(name, index=0):
    """The project with the display bit of one DataPlot of its first layer cleared."""
    raw = (FIXTURES / f"{name}.opju").read_bytes()
    seen = {}

    def trace(frame, event, arg):
        if frame.f_code.co_name != "_read_layer":
            return None
        if event == "return":
            seen.setdefault("plot", (frame.f_locals["curves"][index][0], frame.f_locals))
        return trace

    previous = sys.gettrace()
    sys.settrace(trace)
    try:
        originchart.import_page(raw, ENGINE)
    finally:
        sys.settrace(previous)
    record, local = seen["plot"]
    changes = {}
    body = originwrite._editable_record(raw, changes, local["curve_locations"][index])
    originwrite._replace_sparse(body, 38, bytes([record[38] & ~0x40]), allow_resize=True)
    return originwrite._assemble(raw, changes)


def hidden(model):
    return {s["id"] for s in model["series"] if s.get("style", {}).get("visible") is False}


def painted_paths(model):
    frame = {"w_pt": 600, "h_pt": 450, "view_box": [0, 0, 600, 450]}
    drawn = svgchart.scaffold_fragment(
        model, frame, salt="hidden", render_profile=chartprofile.NATIVE_PROFILE
    )
    return str(drawn).count("<path")


@pytest.mark.parametrize(
    "name,schema", [("BoxStyle", "tavotto.chart-model/2"), ("DistributionArea", None)]
)
def test_hidden_first_plot(name, schema):
    model = originchart.import_page(hide_first_plot(name), ENGINE)[1]["model"]
    assert "plot1" in hidden(model)
    assert model["schema"] == (schema or chartmodel.MODEL_SCHEMA)
    chartmodel.validate_model(model)


def test_older_reading_keeps_a_hidden_group_head_drawn():
    source = hide_first_plot("DistributionArea")
    model = originchart.import_page(source, ENGINE, native_hidden_heads=False)[1]["model"]
    assert not hidden(model)
    today = originchart.import_page(source, ENGINE)[1]["model"]
    assert originreplay.drawing_options(model, today)["native_hidden_heads"] is False
    assert originreplay.drawing_options(today, today)["native_hidden_heads"] is True


def test_a_hidden_region_draws_nothing():
    raw = (FIXTURES / "BoxStyle.opju").read_bytes()
    shown = originchart.import_page(raw, ENGINE)[1]["model"]
    model = originchart.import_page(hide_first_plot("BoxStyle"), ENGINE)[1]["model"]
    assert painted_paths(model) < painted_paths(shown)


# The head of a column group and a column after it each have their own switch.
@pytest.mark.parametrize("index", [0, 1])
def test_a_column_hidden_in_the_file_can_be_shown_and_saved(project, index):  # noqa: F811
    client, _ = project
    panel = _open(client, hide_first_plot("2Ys_StackColLine", index), "hidden", "Graph1")
    gid = f"axes_0.barseries_{index}"
    values = {
        (e["gid"], f["prop"]): f.get("value")
        for e in _view(client, panel)["manifest"]["elements"]
        for f in e["editable"]
    }
    assert values[gid, "visible"] is False
    shown = _toggle(panel, [gid], True)
    cold = _open(client, _save(client, shown, _view(client, shown)), "copy", "Graph1")
    # The line this project already hides stays hidden.
    assert hidden(cold["chart"]["model"]) == {"layer2_plot1"}


# Origin would move the automatic title to the next plot, or drop the plot's own
# labels, and the preview does neither: hiding is listed rather than written.
@pytest.mark.parametrize(
    "name,page,gid",
    [("arrow", "Graph1", "axes_0.lines_0"), ("BeAfBar", "Graph1", "axes_0.barseries_0")],
)
def test_hiding_what_the_preview_cannot_follow_is_listed(project, name, page, gid):  # noqa: F811
    client, _ = project
    panel = _open(client, (FIXTURES / f"{name}.opju").read_bytes(), name, page)
    edited = _toggle(panel, [gid], False)
    hot = _view(client, edited)
    response = client.post(
        "/api/assets/origin-copy", json={**edited, "chart_revision": hot["chart_revision"]}
    )
    assert response.status_code == 201, response.get_json()
    listed = {(e["gid"], e["prop"]) for e in response.get_json()["not_saved"]}
    assert (gid, "visible") in listed


# Pages drawn from a pair of plots, or from one sector plot: hidden where Origin
# leaves them out, said so where it redraws them another way, and quiet where
# Origin's page does not change.
@pytest.mark.parametrize(
    "name,index,gone,notice",
    [
        ("Gantt", 1, True, False),
        ("Gantt", 0, False, False),
        ("EnergyDiagram", 1, True, False),
        ("EnergyDiagram", 0, False, False),
        ("Schoeller", 0, False, True),
        ("BeAf2Ys", 0, False, True),
    ],
)
def test_a_page_whose_plots_share_a_drawing(name, index, gone, notice):
    result = originchart.import_page(hide_first_plot(name, index), ENGINE)
    series = result[1]["model"]["series"]
    assert (hidden(result[1]["model"]) == {s["id"] for s in series}) is gone
    assert ("symbol_appearance" in result[3]) is notice


@pytest.mark.parametrize("name", ["PieCat", "CorrChord"])
def test_a_sector_page_with_its_plot_hidden_draws_no_sectors(name):
    raw = (FIXTURES / f"{name}.opju").read_bytes()
    _, _, anchors, stop = opju.read_graphs(raw)[0][0]
    record, *span = next(iter(opju.plot_headers(raw, anchors[0], stop)))
    changes = {}
    body = originwrite._editable_record(raw, changes, tuple(span))
    originwrite._replace_sparse(body, 38, bytes([record[38] & ~0x40]), allow_resize=True)
    model = originchart.import_page(originwrite._assemble(raw, changes), ENGINE)[1]["model"]
    assert hidden(model) == {s["id"] for s in model["series"]}
    chartmodel.validate_model(model)
