"""A legend background added to an Origin chart stays behind its keys."""

from pathlib import Path
from xml.etree import ElementTree as ET

from tavotto import app, chartbundle
from tavotto.engine import chartlooks, chartprofile
from test_chart_native_api import _render, project as _native_project

project = _native_project
SOURCE = Path(__file__).parent / "fixtures/origin/originlab/2ZsXYZBars.opju"


def test_a_new_legend_fill_is_painted_below_the_keys(project):
    client = project[0]
    response = client.post("/api/assets/import?name=bars.opju", data=SOURCE.read_bytes())
    assert response.status_code == 201, response.get_json()
    file, opened = response.get_json()["id"], response.get_json()["imported_chart"]
    patches = opened["overrides"] + [
        {"gid": "axes_0.legend", "prop": "frameon", "value": True},
        {"gid": "axes_0.legend", "prop": "facecolor", "value": "#e6195a"},
    ]
    svg = ET.fromstring(_render(client, opened["chart"], patches, file=file)["svg"])
    legend = next(el for el in svg.iter() if el.get("id") == "axes_0.legend")
    order = [ET.tostring(el).decode().lower() for el in legend]
    frame = next(i for i, part in enumerate(order) if "#e6195a" in part)
    keys = [i for i, part in enumerate(order) if "#1a6fdf" in part or "#cadcf8" in part]
    assert keys and min(keys) > frame


def test_an_exported_panel_with_the_former_fill_order_opens_again(project, monkeypatch):
    # Before the fill moved below the keys, an exported SVG stored them in the
    # other order, and had none of the refinements that came after it. It must still open, and look as it was saved.
    client = project[0]
    response = client.post("/api/assets/import?name=bars.opju", data=SOURCE.read_bytes())
    file, opened = response.get_json()["id"], response.get_json()["imported_chart"]
    chart = opened["chart"]
    patches = opened["overrides"] + [
        {"gid": "axes_0.legend", "prop": "frameon", "value": True},
        {"gid": "axes_0.legend", "prop": "facecolor", "value": "#e6195a"},
        {"gid": "axes_0.legend", "prop": "edgecolor", "value": "#000000"},
        {"gid": "axes_0.legend", "prop": "frame_linewidth", "value": 1},
    ]
    producer = app._chart_scaffold_via_worker
    with monkeypatch.context() as former, app.app.test_request_context():
        # Only the edited drawing is made the former way; the source file in the
        # project was saved by this version and must replay as it is.
        def former_drawing(*args, **kwargs):
            if any(patch.get("value") == "#e6195a" for patch in kwargs.get("patches") or ()):
                kwargs["former_looks"] = list(chartlooks.ORDER)
            return producer(*args, **kwargs)

        former.setattr(app, "_chart_scaffold_via_worker", former_drawing)
        saved = app._render_chart_snapshot(
            file, chart, render_profile=chartprofile.NATIVE_PROFILE, overrides=patches
        )
    visible = saved.svg.decode()
    assert visible != _render(client, chart, patches, file=file)["svg"]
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
