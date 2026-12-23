"""Native writeback and page geometry for a single editable Origin layer."""

import struct
from pathlib import Path

import pytest

from support.origin_http import post_origin_copy
from tavotto.engine import opju, originchart, originlayers
from test_chart_native_api import _render, project as _native_project

project = _native_project


def _scale_mode_two(name, host=0):
    from tavotto.engine import originpack

    raw = (Path(__file__).parent / "fixtures/origin/originlab" / name).read_bytes()
    (_, _, starts, _), *_ = originchart.select_page(raw, None)
    changes = {}
    originpack.replace_header_fields(
        raw,
        changes,
        opju.record_frame(raw, starts[0]),
        [(103, b"\0", b"\2"), (171, b"\0\0", struct.pack("<H", host))],
    )
    return originpack.assemble(raw, changes)


def test_mode_two_panel_without_host_or_endpoints_keeps_its_own_scale(project):
    from support.origin_http import import_origin_page, read_origin_copy

    client, _ = project
    raw = _scale_mode_two("XXXYPlanels.opju")
    _, page = import_origin_page(client, "panels.opju", raw)
    axes = page["chart"]["model"]["axes"]
    assert len(axes) == 3 and not page["chart"]["model"].get("shared_x_ranges")
    url = "/api/assets/import?name=panels.opju&page=Graph1&layer=1"
    response = client.post(url, data=raw)
    assert response.status_code == 201, response.json
    file, panel = response.json["id"], response.json["imported_chart"]
    chart = panel["chart"]
    left, right = axes[0]["xlim"]
    window = [left, (left + right) / 2]
    edits = [*panel["overrides"], dict(gid="axes_0", prop="xlim", value=window)]
    hot = _render(client, chart, edits, file=file)
    reply = post_origin_copy(client, file, panel, chart=chart, patches=edits, render=hot)
    assert reply.status_code == 201, reply.json
    copy = read_origin_copy(reply.json)
    _, cold = import_origin_page(client, "copy.opju", copy)
    assert cold["chart"]["model"]["axes"] == [{**axes[0], "xlim": window}, *axes[1:]]
    assert reply.json["preview"] == "retained"

    def siblings(data):
        selected = originchart.select_page(data, None)
        _, _, (start, stop) = originlayers.isolated_layer(data, selected, 1)
        return data[:start], data[stop:]

    assert siblings(copy) == siblings(raw)


@pytest.mark.parametrize("name,host", [("xrdpdf.opju", 0), ("XXXYPlanels.opju", 2)])
def test_scale_mode_alone_cannot_detach_a_panel_from_an_endpoint_or_host(name, host):
    raw = _scale_mode_two(name, host)
    with pytest.raises(opju.OriginFormatError, match="linked axes"):
        originlayers.isolated_layer(raw, originchart.select_page(raw, None), 1)
    with pytest.raises(opju.OriginFormatError, match="Linked graph layers"):
        originchart.import_page(raw, dict(matplotlib="test", numpy="test", tavotto="test"))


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
