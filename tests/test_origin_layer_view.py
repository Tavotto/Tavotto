"""Native writeback and page geometry for a single editable Origin layer."""

from pathlib import Path

from tavotto.engine import opju, originchart
from test_chart_native_api import project as _native_project

project = _native_project


def test_axes_only_layer_keeps_other_layers_worksheet_views():
    original = (Path(__file__).parent / "fixtures/origin/originlab/XXXYPlanels.opju").read_bytes()
    (_, _, (start, end, _), _), *_ = originchart.select_page(original, "Graph1")
    # Empty the first panel's plot list without moving the two populated layers.
    _, plot, _ = next(opju.plot_headers(original, start, end))
    axis = opju.AXIS_FORMAT.search(original, start, end).start()
    raw = bytearray(original)
    raw[plot : axis - 12] = bytes(axis - 12 - plot)
    raw[axis - 21 : axis - 12] = b"\n" + bytes(7) + b"\n"
    source = bytes(raw)
    assert opju.empty_cartesian_plots(source, start, end)
    layout = {}
    engine = dict(matplotlib="test", numpy="test", tavotto="test")
    _, state, _, _ = originchart.import_view(
        source, originchart.select_page(source, "Graph1"), engine, fields={}, layout=layout
    )
    assert len(state["model"]["axes"]) == 3
    assert len(state["model"]["series"]) == 2
    assert layout["layers"][0]["layout"]["worksheet_views"] == {}
    assert set(layout["worksheet_views"]) == {"Book1_B", "Book1_C", "Book1_D"}


def test_only_individually_budgeted_layers_can_be_offered(project, monkeypatch):
    from tavotto import chartbundle

    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/XXXYPlanels.opju").read_bytes()
    url = "/api/assets/import?name=panels.opju"
    # Three panels share a page. The whole state exceeds this budget, but
    # the same serialization and checks still allow each panel on its own.
    monkeypatch.setattr(chartbundle, "MAX_CHART_BYTES", 9000)
    reply = client.post(url, data=raw)
    assert reply.status_code == 422
    error = reply.get_json()
    assert error["code"] == "origin_layer_required"
    assert error["params"]["layers"] == [1, 2, 3]
    layer = url + "&page=Graph1&layer=2"
    assert client.post(layer, data=raw).status_code == 201
    monkeypatch.setattr(chartbundle, "MAX_CHART_BYTES", 1000)
    for name in (url, layer):
        refused = client.post(name, data=raw)
        assert refused.status_code == 422
        assert refused.get_json()["code"] == "origin_import_unsupported"
