"""面板图按旧画法导出过之后，仍要能重新打开。"""

from pathlib import Path

import pytest

from tavotto import app, chartbundle
from tavotto.engine import chartlooks, chartprofile
from test_chart_native_api import _render, project as _native_project

project = _native_project
SOURCES = Path(__file__).parent / "fixtures/origin/originlab"
_EDIT = "#fafafb"


@pytest.mark.parametrize(
    "name",
    [
        "gradbars",
        "GL3DFloatBar",
        "2YsWaterfall3D",
        "RngLabelsHisto",
        "HeatmapGroup",
        "2Ys_StackColLine",
    ],
)
def test_a_panel_exported_before_a_refinement_opens_again(project, monkeypatch, name):
    _reopens(project[0], monkeypatch, name, chartlooks.ORDER)


def test_a_grid_drawn_on_top_before_it_was_layered_opens_again(project, monkeypatch):
    """The panel had every other refinement, including the later symbols over grouped lines."""

    def grid_on_top(model):
        del model["tick_label_arms"]
        for axes in model["axes"]:
            axes["grid_on_top"] = True
            axes["gridlines"]["y_major"]["visible"] = True

    _reopens(project[0], monkeypatch, "gLineSymbol", ["grid_on_top_alone"], grid_on_top)


def test_a_colour_scale_drawn_before_its_seams_were_closed_opens_again(project, monkeypatch):
    _reopens(project[0], monkeypatch, "csunburst", ["scale_seams", "scale_end_seams"])


def test_an_image_key_drawn_before_its_strip_moved_down_opens_again(project, monkeypatch):
    _reopens(
        project[0], monkeypatch, "../origin104/image-key", ["image_key_drop", "scale_end_seams"]
    )


def test_waterfall_strips_drawn_before_their_seams_were_closed_open_again(project, monkeypatch):
    looks = ["strip_seams", "scale_end_seams", "waterfall_back_wall"]
    _reopens(project[0], monkeypatch, "waterfallcolorfill", looks)


def test_polar_sectors_drawn_before_their_seams_were_closed_open_again(project, monkeypatch):
    _reopens(
        project[0], monkeypatch, "PolarHeatmap", ["scale_seams", "strip_seams", "scale_end_seams"]
    )


def test_colour_scale_ends_drawn_before_they_were_sealed_open_again(project, monkeypatch):
    _reopens(project[0], monkeypatch, "TriContourNoLine", ["scale_end_seams"])


def _reopens(client, monkeypatch, name, lacking, change=None):
    """Save a panel as a version without ``lacking`` drew it, then open it."""
    data = (SOURCES / f"{name}.opju").read_bytes()
    response = client.post(f"/api/assets/import?name={Path(name).name}.opju", data=data)
    assert response.status_code == 201, response.get_json()
    file, opened = response.get_json()["id"], response.get_json()["imported_chart"]
    chart = opened["chart"]
    if change:
        change(chart["model"])
    patches = opened["overrides"] + [{"gid": "axes_0", "prop": "facecolor", "value": _EDIT}]
    producer = app._chart_scaffold_via_worker
    with monkeypatch.context() as former, app.app.test_request_context():
        # Only the edited drawing is made the former way; the source file in the
        # project was saved by this version and must replay as it is.
        def former_drawing(*args, **kwargs):
            if any(patch.get("value") == _EDIT for patch in kwargs.get("patches") or ()):
                kwargs["former_looks"] = list(lacking)
            return producer(*args, **kwargs)

        former.setattr(app, "_chart_scaffold_via_worker", former_drawing)
        saved = app._render_chart_snapshot(
            file, chart, render_profile=chartprofile.NATIVE_PROFILE, overrides=patches
        )
    assert saved.svg.decode() != _render(client, chart, patches, file=file)["svg"]
    exported = chartbundle.embed_chart(
        saved.svg,
        saved.source_svg,
        chart,
        render_profile=chartprofile.NATIVE_PROFILE,
        overrides=patches,
    )
    again = client.post("/api/assets/import?name=exported.svg", data=exported)
    assert again.status_code == 201, again.get_json()
    assert again.get_json().get("imported_chart"), again.get_json()
