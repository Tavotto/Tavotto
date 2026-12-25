"""A panel imported before a drawing change still saves a copy that reopens."""

from functools import partial
from pathlib import Path

import pytest

from tavotto.engine import originreplay
from test_chart_native_api import project as native_project
from test_origin_tick_pens import _render, _save, _upload

project = native_project
FIXTURES = Path(__file__).parent / "fixtures/origin/originlab"


@pytest.mark.parametrize(
    "name,page,former",
    [
        ("gStackedLines", "Graph1", "native_opposite_lines"),
        ("DistBoxData", "Graph1", "native_density_fill"),
        ("BoxHist", "Graph2", "native_box_labels"),
        ("BoxNWidth", "[Book2]GBoxGraph1", "native_report_outliers"),
        ("glStackedLineSymb", "Graph1", "native_shaded_symbols"),
        ("Schoeller", "Graph3", "new_refusals"),
    ],
)
def test_older_drawing_replays_as_it_was_saved(project, monkeypatch, name, page, former):
    client, _ = project
    raw = (FIXTURES / (name + ".opju")).read_bytes()
    with monkeypatch.context() as earlier:
        earlier.setattr(
            originreplay, "ReadOptions", partial(originreplay.ReadOptions, **{former: False})
        )
        body = _upload(client, raw, name, page)
    saved = _save(client, body, _render(client, body))
    assert saved.status_code == 201, saved.get_json()


def test_new_3d_symbols_are_lit_spheres_in_the_figure_and_its_key(project):
    client, _ = project
    raw = (FIXTURES / "glStackedLineSymb.opju").read_bytes()
    body = _upload(client, raw, "spheres", "Graph1")
    series = body["chart"]["model"]["series"]
    shaded = [s["id"] for s in series if s.get("style", {}).get("marker_shading") == "sphere"]
    assert shaded == [s["id"] for s in series if s["kind"] == "line"]
    svg = _render(client, body)["svg"]
    # Nine flat layers for each series; each of the two keys only adds a highlight.
    assert svg.count('id="tv-sphere-') == 9 * len(shaded) + 5 * 2
    assert svg.count('id="tv-sphere-tv-gradient-swatch-') == 5 * 2
    assert "radialGradient" not in svg
    # The shared renderer must also write the saved copy.
    saved = _save(client, body, _render(client, body))
    assert saved.status_code == 201, saved.get_json()
