"""A legend in the application font is drawn in the same face as the axis text."""

from pathlib import Path

import pytest

from test_chart_native_api import _render, project as _native_project

project = _native_project
SAMPLE = Path(__file__).parent / "fixtures/origin/origin104/columns.opju"


@pytest.mark.parametrize("page", ["Plain", "Pattern", "Point"])
def test_default_font_legend_matches_axis_text(project, page):
    client, _ = project
    response = client.post(
        f"/api/assets/import?name={page}.opju&page={page}", data=SAMPLE.read_bytes()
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
