"""A legend in the application font is drawn in the same face as the axis text."""

from pathlib import Path

import pytest

from support.origin_http import post_origin_copy, read_origin_copy, read_without_sample_drawing
from tavotto.engine import opju, originsave, origintext
from test_chart_native_api import _render, project as _native_project
from test_origin_plot_visibility import _open, _view
from test_origin_tick_pens import _upload

project = _native_project
FIXTURES = Path(__file__).parent / "fixtures/origin"
# Some pages of this project must be refused, so it sits with the refused samples.
SAMPLE = FIXTURES / "refused/columns.opju"


@pytest.mark.parametrize(
    ("sample", "page"), [("refused/columns", "Plain"), ("origin104/default-groups", "GL")]
)
def test_default_font_legend_matches_axis_text(project, sample, page):
    client, _ = project
    response = client.post(
        f"/api/assets/import?name={page}.opju&page={page}",
        data=(FIXTURES / f"{sample}.opju").read_bytes(),
    )
    assert response.status_code == 201, response.get_json()
    asset = response.get_json()
    opened = asset["imported_chart"]
    scene = _render(client, opened["chart"], opened["overrides"], file=asset["id"])
    families = {
        element["gid"]: field.get("value")
        for element in scene["manifest"]["elements"]
        for field in element["editable"]
        if field["prop"] == "fontfamily"
    }
    assert families["axes_0.xlabel"] == "Arial"
    assert families["axes_0.legend.texts_0"] == "Arial"


def _legend(value):
    if isinstance(value, dict):
        if value.get("node") == "legend":
            return value
        value = list(value.values())
    if isinstance(value, list):
        for child in value:
            if found := _legend(child):
                return found
    return None


def test_single_column_key_has_the_column_sample(project):
    # 10.4 draws the key of one column like the key of grouped columns:
    # 2.2 em wide and about 1 em high in Arial, rows 1.23 em apart.
    client, _ = project
    response = client.post("/api/assets/import?name=a.opju&page=Plain", data=SAMPLE.read_bytes())
    opened = response.get_json()["imported_chart"]
    values = {(p["gid"], p["prop"]): p["value"] for p in opened["overrides"]}
    assert values["axes_0.legend", "handlelength"] == 2.21
    assert values["axes_0.legend", "labelspacing"] == 0.205
    legend = _legend(opened["chart"])
    assert legend["handle_height"] == pytest.approx((0.95 - 0.35 * 0.7) / 0.65)


def test_older_project_keeps_its_default_font_legend(project):
    # Only 10.4 legends name the application font; older pages replay as before.
    client, _ = project
    raw = (FIXTURES / "originlab/arrow.opju").read_bytes()
    response = client.post("/api/assets/import?name=a.opju&page=Graph1", data=raw)
    patched = {(p["gid"], p["prop"]) for p in response.get_json()["imported_chart"]["overrides"]}
    assert ("axes_0.legend.texts_0", "fontfamily") not in patched


def _style_of(client, name, page):
    raw = (FIXTURES / f"originlab/{name}.opju").read_bytes()
    response = client.post(f"/api/assets/import?name=a.opju&page={page}", data=raw)
    assert response.status_code in (200, 201), response.get_json()
    opened = response.get_json()["imported_chart"]
    props = {(p["gid"], p["prop"]): p["value"] for p in opened["overrides"]}
    return props, _legend(opened["chart"])


@pytest.mark.parametrize(("name", "page"), [("gStackedCol", "Graph2"), ("Delaunay", "Graph2")])
def test_an_old_project_saved_again_by_10_4(project, monkeypatch, name, page):
    # Saving writes the 10.4 style version into an old project. Origin 2027
    # exports the same pixels from both, so only the font name may differ.
    client, _ = project
    before, before_legend = _style_of(client, name, page)
    monkeypatch.setattr(opju, "saved_with_104_styles", lambda *_: True)
    after, legend = _style_of(client, name, page)
    assert after["axes_0.legend.texts_0", "fontfamily"] == origintext.INHERITED_FAMILY
    for prop in ("fontsize", "labelspacing", "borderpad"):
        assert after["axes_0.legend", prop] == before["axes_0.legend", prop], prop
    assert legend == before_legend


@pytest.mark.parametrize(
    ("sample", "page", "heights"),
    [
        ("origin104/default-groups", "GC", True),
        ("origin104/default-groups", "GL", False),
        ("refused/columns", "Plain", True),
        ("markup/multiline-markup", "Italic", False),
    ],
)
def test_a_chart_imported_before_the_10_4_metrics_can_still_be_saved(
    project, monkeypatch, sample, page, heights
):
    # The stored panel keeps the former key height and caption font. Saving
    # offers the native ones instead of refusing the panel as a different page.
    client, _ = project
    raw = (FIXTURES / f"{sample}.opju").read_bytes()
    with monkeypatch.context() as former:
        former.setattr(opju, "saved_with_104_styles", lambda *_: False)
        read_without_sample_drawing(former)
        panel = _open(client, raw, "former", page)
    edit = dict(gid="axes_0.xlabel", prop="fontsize", value=17)
    panel["patches"].append(edit)

    def save():
        view = _view(client, panel)
        return view, client.post(
            "/api/assets/origin-copy", json={**panel, "chart_revision": view["chart_revision"]}
        )

    _, offered = save()
    assert offered.status_code == 409, offered.get_json()
    assert offered.get_json()["code"] == "origin_copy_legend_layout", offered.get_json()
    params = offered.get_json()["params"]
    layouts = params.get("sample_layouts", {})
    assert any("handle_height" in layout for layout in layouts.values()) is heights
    for legend in panel["chart"]["binding"]["legend"]:
        legend.update(layouts.get(legend["id"], {}))
    panel["patches"].extend(params["patches"])
    view, saved = save()
    assert saved.status_code == 201, saved.get_json()
    cold = _open(client, read_origin_copy(saved.get_json()), "copy", page)
    assert _view(client, cold)["svg"] == view["svg"]
    if any("anchor" in layout for layout in layouts.values()):
        return  # A legend adopting a native corner stays where the panel showed it.
    fresh = _open(client, raw, "fresh", page)
    fresh["patches"].append(edit)
    assert _view(client, fresh)["svg"] == view["svg"]


@pytest.mark.parametrize(("name", "page"), [("gStackedCol", "Graph2"), ("BarStyle", "Graph1")])
def test_a_panel_of_such_a_project_with_the_shorter_key_saves_as_it_is(
    project, monkeypatch, name, page
):
    # The same old project saved by 10.4, imported when the insets were not read.
    client, _ = project
    monkeypatch.setattr(opju, "saved_with_104_styles", lambda *_: True)
    raw = (FIXTURES / f"originlab/{name}.opju").read_bytes()
    read = originsave.origin_render

    def as_then(*args, **options):
        return read(*args, **options, native_tall_column_key=False)

    with monkeypatch.context() as then:
        then.setattr(originsave, "origin_render", as_then)
        panel = _upload(client, raw, name, page)
    assert _legend(panel["chart"])["handle_height"] == pytest.approx((0.95 - 0.35 * 0.7) / 0.65)
    patches = [*panel["patches"], dict(gid="axes_0.xlabel", prop="color", value="#1a7f3c")]
    hot = _render(client, panel["chart"], patches, file=panel["id"])
    reply = post_origin_copy(
        client, panel["id"], panel, chart=panel["chart"], patches=patches, render=hot
    )
    assert reply.status_code == 201, reply.get_json()
    assert not reply.get_json().get("not_saved")
