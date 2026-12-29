"""面板图按旧画法导出过之后，仍要能重新打开。"""

import re
import sys
from pathlib import Path

import pytest

from tavotto import app, chartbundle, chartdoc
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
    _reopens(project[0], monkeypatch, "csunburst", ["scale_seams"])


def test_an_image_key_drawn_before_its_strip_moved_down_opens_again(project, monkeypatch):
    _reopens(project[0], monkeypatch, "../origin104/image-key", ["image_key_drop"])


def test_waterfall_strips_drawn_before_their_seams_were_closed_open_again(project, monkeypatch):
    _reopens(project[0], monkeypatch, "waterfallcolorfill", ["strip_seams"])


def test_polar_sectors_drawn_before_their_seams_were_closed_open_again(project, monkeypatch):
    _reopens(project[0], monkeypatch, "PolarHeatmap", ["scale_seams", "strip_seams"])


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


FIXTURES = Path(__file__).parent / "fixtures"
# 由页面文字还按原样画 ``\\$`` 时的代码（3129a72fdd）导出：Origin 的 BoxHist，
# 把第一段页面文字改成了 ``Cost \\$5 and \\$x\\$``。
SAVED = FIXTURES / "chart_literal_dollar/boxhist.svg"
WORDS = [r"Cost \$5 and \$x\$"]


def _words(svg: str) -> list[str]:
    return re.findall(r">([^<]*Cost[^<]*)<", svg)


@pytest.mark.skipif(
    sys.platform != "darwin", reason="存档的文字排版随系统字体，这份在 macOS 上导出"
)
def test_a_panel_saved_by_the_old_code_opens_again(project):
    client, data = project[0], SAVED.read_bytes()
    drawn, here = chartbundle.extract_chart(data).model["engine"], chartdoc.engine_identity()
    if any(drawn[name] != here[name] for name in ("matplotlib", "numpy")):
        pytest.skip("装着的 matplotlib / numpy 与导出这份存档时不同，按设计不能逐字节重放")
    asset = client.post("/api/assets/import?name=saved.svg", data=data).get_json()
    assert asset.get("imported_chart"), asset
    opened = asset["imported_chart"]
    again = _render(client, opened["chart"], opened["overrides"], file=asset["id"])["svg"]
    assert _words(again) == WORDS


def test_a_panel_drawn_with_the_backslash_opens_again(project, monkeypatch):
    # 各系统上都能做的同一件事：按旧画法现存一张，再按现在的代码打开。
    client = project[0]
    source = SOURCES / "BoxHist.opju"
    response = client.post("/api/assets/import?name=box.opju", data=source.read_bytes())
    file, opened = response.get_json()["id"], response.get_json()["imported_chart"]
    chart = opened["chart"]
    edit = {"gid": "fig.texts_0", "prop": "text", "value": r"Cost \$5 and \$x\$"}
    patches = [*opened["overrides"], edit]
    producer = app._chart_scaffold_via_worker
    with monkeypatch.context() as former, app.app.test_request_context():
        former.setattr(
            app,
            "_chart_scaffold_via_worker",
            lambda *args, **kwargs: producer(
                *args, **{**kwargs, "former_looks": ["literal_dollars"]}
            ),
        )
        saved = app._render_chart_snapshot(
            file, chart, render_profile=chartprofile.NATIVE_PROFILE, overrides=patches
        )
    visible = saved.svg.decode()
    assert _words(visible) == WORDS
    assert _words(_render(client, chart, patches, file=file)["svg"]) != WORDS
    data = chartbundle.embed_chart(
        saved.svg,
        saved.source_svg,
        chart,
        render_profile=chartprofile.NATIVE_PROFILE,
        overrides=patches,
    )
    asset = client.post("/api/assets/import?name=saved.svg", data=data).get_json()
    assert asset.get("imported_chart"), asset
    assert _render(client, chart, patches, file=asset["id"])["svg"] == visible
