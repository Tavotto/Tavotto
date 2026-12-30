"""Plots the file hides are read as shown ones and then hidden."""

import sys
from pathlib import Path

import pytest

from tavotto.engine import (
    chartmodel,
    chartprofile,
    originchart,
    originreplay,
    originwrite,
    svgchart,
)

FIXTURES = Path(__file__).parent / "fixtures" / "origin" / "originlab"
ENGINE = dict(tavotto="test", matplotlib="test", numpy="test")


def hide_first_plot(name):
    """The project with the display bit of its first DataPlot cleared."""
    raw = (FIXTURES / f"{name}.opju").read_bytes()
    seen = {}

    def trace(frame, event, arg):
        if frame.f_code.co_name != "_read_layer":
            return None
        if event == "return":
            seen.setdefault("plot", (frame.f_locals["curves"][0][0], frame.f_locals))
        return trace

    previous = sys.gettrace()
    sys.settrace(trace)
    try:
        originchart.import_page(raw, ENGINE)
    finally:
        sys.settrace(previous)
    record, local = seen["plot"]
    changes = {}
    body = originwrite._editable_record(raw, changes, local["curve_locations"][0])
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
