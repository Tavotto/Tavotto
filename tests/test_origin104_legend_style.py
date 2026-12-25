"""A legend in the application font is drawn in the same face as the axis text."""

from pathlib import Path

import pytest

from test_chart_native_api import _render, project as _native_project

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
