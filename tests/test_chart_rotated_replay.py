"""Marginal histograms saved before their rotated layer was redrawn must still open."""

import pytest

from support.originbins import manual_bins
from tavotto import app
from test_chart_native_api import project as _native_project
from test_origin_plot_visibility import _open, _view

project = _native_project


@pytest.mark.parametrize("sample", ["CornerHist", "CornerHist-stored-counts"])
def test_a_panel_saved_before_rotated_layers_were_redrawn_opens_edits_and_saves(
    project, monkeypatch, sample
):
    client, _ = project
    producer = app._chart_scaffold_via_worker

    def former_scaffold(*args, **kwargs):
        return producer(*args, **{**kwargs, "former_looks": ["rotated_layers"]})

    with monkeypatch.context() as former:
        former.setattr(app, "_chart_scaffold_via_worker", former_scaffold)
        panel = _open(client, manual_bins(sample), "former")
        before = _view(client, panel)
    current = _open(client, manual_bins(sample), "current")
    assert _view(client, current)["svg"] != before["svg"]
    reopened = _view(client, panel)
    assert reopened["svg"] == before["svg"]
    copied = client.post(
        "/api/assets/origin-copy", json={**panel, "chart_revision": reopened["chart_revision"]}
    )
    assert copied.status_code == 201, copied.get_json()
    panel["patches"].append(dict(gid="axes_0", prop="facecolor", value="#FAFAFA"))
    edited = _view(client, panel)
    copied = client.post(
        "/api/assets/origin-copy", json={**panel, "chart_revision": edited["chart_revision"]}
    )
    assert copied.status_code == 201, copied.get_json()
