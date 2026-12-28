"""Suggestions that change the chart, not the patches, never block the copy."""

import pytest

from test_chart_native_api import _render
from test_origin_refusal_codes import EDITS
from test_origin_refusal_suggestions import _ask_first
from test_origin_soft_save import IRIS, _page, _shown, project

__all__ = ["project"]

# These suggestions change the panel's chart, not its patches.
MODEL_SUGGESTIONS = {
    "origin_copy_annotation_layout": {"axes": {}},
    "origin_copy_axis_layout": {"axes": {}, "scales": {}},
    "origin_copy_drawing_layout": {"axes": []},
    "origin_copy_sector_labels": {"labels": {}},
    "origin_copy_symbol_layout": {"symbols": {}},
    "origin_copy_title_layout": {"axes": {}},
}


@pytest.mark.parametrize("code", MODEL_SUGGESTIONS)
def test_an_accepted_chart_suggestion_that_is_asked_again_ends_in_a_noted_copy(
    project,  # noqa: F811
    monkeypatch,
    code,
):
    client, _ = project
    page = _page(client, IRIS, "iris.opju")
    body, _ = _shown(client, page, EDITS)
    model = body["chart"]["model"]
    axes = [{**model["axes"][0], "xlabel": "Sepal"}, *model["axes"][1:]]
    suggested = {**body["chart"], "model": {**model, "axes": axes}}
    # Every chart suggestion carries the redrawn chart it asks the panel to adopt.
    _ask_first(monkeypatch, code, {**MODEL_SUGGESTIONS[code], "chart": suggested, "patches": []})
    first = client.post("/api/assets/origin-copy", json=body)
    assert (first.status_code, first.get_json()["code"]) == (409, code)
    # Saving again without accepting asks again.
    again = client.post("/api/assets/origin-copy", json=body)
    assert (again.status_code, again.get_json()["code"]) == (409, code)
    # Accepting redraws the panel with another chart.
    accepted = {**body, "chart": suggested}
    hot = _render(client, accepted["chart"], accepted["patches"], file=page["id"])
    accepted["chart_revision"] = hot["chart_revision"]
    response = client.post("/api/assets/origin-copy", json=accepted)
    assert response.status_code == 201, response.get_json()


# A suggestion with nothing to adopt leaves the panel no way forward, so it must not
# stand between the user and the copy.
@pytest.mark.parametrize("code", MODEL_SUGGESTIONS)
def test_a_suggestion_with_nothing_to_accept_saves_straight_away(
    project,  # noqa: F811
    monkeypatch,
    code,
):
    client, _ = project
    page = _page(client, IRIS, "iris.opju")
    body, _ = _shown(client, page, EDITS)
    _ask_first(monkeypatch, code, MODEL_SUGGESTIONS[code])
    response = client.post("/api/assets/origin-copy", json=body)
    assert response.status_code == 201, response.get_json()


# Several real suggestions redraw through fields of their own instead of a chart.
def test_a_suggestion_without_a_chart_that_was_adopted_is_not_asked_forever(
    project,  # noqa: F811
    monkeypatch,
):
    client, _ = project
    page = _page(client, IRIS, "iris.opju")
    body, _ = _shown(client, page, EDITS)
    code = "origin_copy_sector_labels"
    _ask_first(monkeypatch, code, {"labels": {"plot1": {"visible": True}}})
    first = client.post("/api/assets/origin-copy", json=body)
    assert (first.status_code, first.get_json()["code"]) == (409, code)
    model = body["chart"]["model"]
    axes = [{**model["axes"][0], "xlabel": "Sepal"}, *model["axes"][1:]]
    accepted = {**body, "chart": {**body["chart"], "model": {**model, "axes": axes}}}
    hot = _render(client, accepted["chart"], accepted["patches"], file=page["id"])
    accepted["chart_revision"] = hot["chart_revision"]
    response = client.post("/api/assets/origin-copy", json=accepted)
    assert response.status_code == 201, response.get_json()
