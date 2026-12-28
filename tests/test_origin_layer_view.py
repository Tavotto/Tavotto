"""Native writeback and page geometry for a single editable Origin layer."""

import json
import math
import struct
from hashlib import sha256
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from support.origin_http import post_origin_binding, post_origin_copy
from support.originbins import manual_bins
from tavotto.engine import opju, originchart, originlayers, originwrite
from test_chart_native_api import NS, _render, project as _native_project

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


def test_report_tables_stay_with_their_own_axes_on_a_complete_page(project, monkeypatch):
    from support.origin_http import import_origin_page
    from tavotto.engine import originreports

    client, _ = project
    source = (Path(__file__).parent / "fixtures/origin/originlab/XXXYPlanels.opju").read_bytes()
    (_, _, starts, _), *_ = originchart.select_page(source, "Graph1")

    def reports(raw, start, stop, records, **kwargs):
        layer = starts.index(start) + 1
        if layer == 1:
            return [], False
        # Both local tables are table1. Only the last layer has a hidden table.
        return [
            originreports.ReportTable(
                name="Fit",
                anchor=(0.1, 0.2),
                size=(600, 240),
                header=(start, stop),
                visible=layer == 2,
                columns={"Name": ["Slope"], f"Fit{layer}": [float(layer)]},
                widths=[30, 40],
                facecolor=None,
                merged_rows=[],
            )
        ], False

    monkeypatch.setattr(originreports, "read_tables", reports)
    asset, page = import_origin_page(client, "tables.opju", source)
    chart = page["chart"]
    tables = chart["model"]["tables"]
    assert [(t["id"], t["axes"]) for t in tables] == [
        ("layer2_table1", "layer2_axis"),
        ("layer3_table1", "layer3_axis"),
    ]
    assert [t["columns"] for t in tables] == [["Name", "Fit2"], ["Name", "Fit3"]]
    assert [
        p["gid"] for p in page["overrides"] if ".tables_" in p["gid"] and p["value"] is False
    ] == ["axes_2.tables_0"]
    rendered = _render(client, chart, page["overrides"], file=asset)
    assert any(e["gid"] == "axes_1.tables_0" for e in rendered["manifest"]["elements"])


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


def test_origin_independent_layer_preserves_sibling_and_guards_shared_data(project):
    client, _ = project
    # The project has 15 B observations. A six-bin count table claiming 16
    # must still offer only the independently verifiable scatter layer.
    source = manual_bins("CornerHist-stored-counts")
    table = struct.pack("<7I", 24, 6, 3, 3, 3, 0, 0)
    assert source.count(table) == 1
    original = source.replace(table, struct.pack("<7I", 24, 7, 3, 3, 3, 0, 0))
    url = "/api/assets/import?name=CornerHist.opju"
    required = client.post(url, data=original)
    assert required.status_code == 422
    msg = required.get_json()
    assert msg["code"] == "origin_layer_required"
    assert (msg["params"]["page"], msg["params"]["layers"], msg["params"]["total"]) == (
        "Graph1",
        [1],
        2,
    )
    # Even an enclosing byte extent cannot turn a project-level sheet packet
    # into a layer-local write. Absolute record order is not ownership.
    with pytest.raises(originwrite.LayerScopeError):
        originwrite.prepare(
            original,
            {},
            {},
            [],
            [],
            isolated_layer_span=(0, len(original)),
            worksheet_changes={(0, 1): b"x"},
        )
    for selection in (
        "&layer=1",
        "&page=Graph1&layer=0",
        "&page=Graph1&layer=2",
        "&page=Graph1&layer=3",
    ):
        assert client.post(url + selection, data=original).status_code == 422

    def open_layer(raw):
        response = client.post(url + "&page=Graph1&layer=1", data=raw)
        assert response.status_code == 201, response.get_json()
        asset = response.get_json()
        panel = asset["imported_chart"]
        assert panel["origin_source"] == dict(
            sha256=sha256(raw).hexdigest(), page="Graph1", layer=1
        )
        return asset["id"], panel

    file, panel = open_layer(original)
    chart, edits = panel["chart"], panel["overrides"]
    columns = chart["model"]["dataset"]["columns"]
    assert columns["Book1_C"].count("B") == 15 and columns["Book1_C"].count("A") == 17
    group = chart["model"]["series"][0]["row_groups"]
    assert group["column"] == "Book1_C" and group["colors"][:2] == ["#F14040", "#1A6FDF"]
    assert panel["omissions"] == ["other_layers"] and panel["hidden_layers"] == 1

    def save(state, patches, rendered):
        return post_origin_copy(client, file, panel, chart=state, patches=patches, render=rendered)

    patches = [*edits, dict(gid="axes_0.lines_0", prop="color", value="#36905F")]
    hot = _render(client, chart, patches, file=file)
    # Compare the edited figure to the original marker locations from the native
    # Viewer. The last ellipse of each brush belongs to the legend, in page points.
    native = json.loads(
        (Path(__file__).parent / "fixtures/origin/originlab/corner-scatter-viewer.json").read_text()
    )["marker_centers_pt"]
    scene = ET.fromstring(hot["svg"])
    legend = scene.find(".//*[@id='axes_0.legend']")
    for i, ink in enumerate(("#F14040", "#1A6FDF")):
        brush = "#36905f" if i == 0 else ink.lower()
        markers = scene.find(f".//*[@id='axes_0.lines_{i}']").findall(f".//{NS}use")
        keys = [el for el in legend.iter(NS + "use") if brush in el.attrib.get("style", "")]
        assert len(keys) == 1 and all(brush in el.attrib["style"] for el in markers)
        measured = [(float(el.attrib["x"]), float(el.attrib["y"])) for el in [*markers, *keys]]
        distances = [math.dist(a, b) for a, b in zip(measured, native[ink], strict=True)]
        assert max(distances[:-1]) < 0.1
        assert distances[-1] < 0.7
    saved = save(chart, patches, hot)
    assert saved.status_code == 201, saved.get_json()
    receipt = saved.get_json()
    assert receipt["preview"] == "retained"
    exports = Path(receipt["export_dir"])
    candidate = (exports / receipt["file"]).read_bytes()

    def untouched(raw):
        selected = originchart.select_page(raw, "Graph1")
        _, _, (start, stop) = originlayers.isolated_layer(raw, selected, 1)
        return raw[:start], raw[stop:]

    assert untouched(candidate) == untouched(original)
    new_file, cold = open_layer(candidate)
    assert cold["chart"]["model"]["series"][0]["row_groups"]["colors"][:2] == ["#36905F", "#1A6FDF"]

    def preview(asset, state, overrides):
        response = client.post(
            "/api/engine/preview_png", json=dict(id=asset, chart=state, patches=overrides, w=800)
        )
        assert response.status_code == 200
        return response.data

    assert preview(file, chart, patches) == preview(new_file, cold["chart"], cold["overrides"])
    rows = list(zip(*columns.values(), strict=True))
    first = list(rows[0])
    first[list(columns).index("Book1_A")] = 2.75
    table = "\n".join("\t".join(map(str, row)) for row in [columns, first, *rows[1:]])
    rebound = post_origin_binding(client, file, chart, dataset_text=table)
    assert rebound.status_code == 200, rebound.get_json()
    state = rebound.get_json()
    assert state["model"]["dataset"]["columns"]["Book1_A"][0] == 2.75
    previous = set(exports.iterdir())
    noted = save(state, edits, _render(client, state, edits, file=file))
    assert noted.status_code == 201, noted.get_json()
    missed = noted.get_json()["not_saved"]
    assert (missed[0]["gid"], missed[0]["kind"], missed[0]["reason"]) == (
        "Book1_A",
        "data",
        "layer_scope",
    )
    # Layer 2 inherits its placement or scales from this host header.
    moving_host = [*edits, dict(gid="axes_0", prop="xlim", value=[-5.0, 10.0])]
    noted = save(chart, moving_host, _render(client, chart, moving_host, file=file))
    assert noted.status_code == 201, noted.get_json()
    assert ("axes_0", "xlim", "layer_scope") in {
        (e["gid"], e["prop"], e["reason"]) for e in noted.get_json()["not_saved"]
    }
    assert len(set(exports.iterdir()) - previous) == 2


def test_a_refused_page_says_why_and_counts_the_layers_it_leaves_out(project):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/CornerHist.opju").read_bytes()
    url = "/api/assets/import?name=CornerHist.opju"
    refused = client.post(url, data=raw)
    assert refused.status_code == 422
    params = refused.get_json()["params"]
    assert refused.get_json()["code"] == "origin_layer_required"
    assert params["reasons"] == ["origin_automatic_bins"]
    assert (params["total"], params["missing"], params["layers"]) == (2, 1, [1])
    opened = client.post(url + "&page=Graph1&layer=1", data=raw)
    assert opened.status_code == 201, opened.get_json()
    imported = opened.get_json()["imported_chart"]
    assert imported["hidden_layers"] == 1
    assert "other_layers" in imported["omissions"]
