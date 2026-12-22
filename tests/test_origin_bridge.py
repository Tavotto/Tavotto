"""Group membership, subtotal baselines and editable palette slots in native bridge charts."""

import copy
import json
import re
from pathlib import Path
from xml.etree import ElementTree as ET

import numpy as np
import pytest

from support.origin_http import (
    post_origin_binding,
    post_origin_copy,
    read_origin_copy,
    worksheet_tsv,
)
from tavotto.engine import opju, originaxisstyle, originbridge, originchart, originwrite
from test_chart_native_api import _preview_on_white, _render, project as _native_project

project = _native_project
FIXTURES = Path(__file__).parent / "fixtures/origin/originlab"


def _upload(client, raw):
    response = client.post("/api/assets/import?name=bridge.opju", data=raw)
    assert response.status_code == 201, response.get_json()
    data = response.get_json()
    return data["id"], data["imported_chart"]


def _compare(svg, case):
    reference = json.loads((FIXTURES / "bridge-viewer.json").read_text())[case]
    root = ET.fromstring(svg)
    assert root.get("viewBox") == "0 0 493.2 249.48"
    ns = {"s": "http://www.w3.org/2000/svg"}

    def bounds(path):
        xy = np.array(
            [float(n) for n in re.findall(r"[-+]?[\d.]+(?:[eE][-+]?\d+)?", path.get("d"))]
        ).reshape(-1, 2)
        return [*xy.min(axis=0), *xy.max(axis=0)]

    for row, (ink, rect) in enumerate(reference["bars"]):
        path = root.find(f".//s:g[@id='axes_0.barseries_0.bar_{row}']/s:path", ns)
        assert path is not None
        assert "fill: #" + ink in path.get("style")
        assert bounds(path) == pytest.approx(np.array(rect) * 0.12, abs=0.061)
    fill, rect = reference["strip"]
    [strip] = [
        p
        for p in root.findall(".//s:path", ns)
        if p.get("style", "").startswith("fill: #" + fill + ";")
    ]
    assert bounds(strip) == pytest.approx(np.array(rect) * 0.12, abs=0.12)
    text = [e.text for e in root.findall(".//s:text", ns)]
    assert [word for word in text if word in reference["xlabels"]] == reference["xlabels"]
    assert [word for word in text if word in reference["panels"]] == reference["panels"]


def test_hidden_text_order_survives_a_change_of_worker_transport(project, monkeypatch):
    from tavotto import app, chartbundle

    client, folder = project
    render = app._chart_scaffold_via_worker
    calls = []

    def sorted_reply(*args, **kwargs):
        response = render(*args, **kwargs)
        response["roles"] = dict(sorted(response["roles"].items()))
        calls.append(True)
        return response

    monkeypatch.setattr(app, "_chart_scaffold_via_worker", sorted_reply)
    file, panel = _upload(client, (FIXTURES / "multiBridge.opju").read_bytes())
    raw = (folder / file).read_bytes()
    bundle = chartbundle.extract_chart(raw)
    root = ET.fromstring(raw)
    root.attrib.pop(chartbundle.BUNDLE_ATTRIBUTE)
    groups = [
        e
        for e in root.iter()
        if e.get("display") == "none" and e.get("id", "").startswith("fig.texts_")
    ]
    ids = [g.get("id") for g in groups]
    assert ids == [f"fig.texts_{i}" for i in range(12)]

    # Older desktop SVGs placed note10 immediately after note1.
    def archive(order):
        for group, index in zip(groups, order, strict=True):
            group.set("id", ids[index])
        return chartbundle.embed_chart(
            ET.tostring(root),
            bundle.source_svg,
            panel["chart"],
            render_profile=bundle.render_profile,
            overrides=panel["overrides"],
        )

    desktop = [0, 9, 10, 11, *range(1, 9)]
    saved = archive(desktop)
    forged = archive(reversed(range(12)))
    root.set("opacity", "0.5")
    changed = archive(desktop)
    # An archive that fails the first replay is retried once with the
    # path simplification older releases used, on import and again on render.
    for name, data, editable, draws in (
        ("old", saved, True, 1),
        ("order", forged, False, 2),
        ("paint", changed, False, 2),
    ):
        assert chartbundle.extract_chart(data).chart == bundle.chart
        calls.clear()
        response = client.post(f"/api/assets/import?name={name}.svg", data=data)
        assert response.status_code == 201 and len(calls) == draws
        asset = response.get_json()
        assert bool(asset.get("imported_chart")) is editable
        rendered = client.post(
            "/api/engine/render",
            json=dict(
                id=asset["id"],
                chart=bundle.chart,
                patches=bundle.overrides,
                inline_svg=True,
                render_profile=bundle.render_profile,
            ),
        )
        body = rendered.get_json()
        if editable:
            assert asset["imported_chart"]["overrides"] == bundle.overrides
            assert rendered.status_code == 200
            chartbundle.verify_replay(chartbundle.extract_chart(saved), body["svg"].encode())
        else:
            assert rendered.status_code == 422 and body["code"] == "chart_source_mismatch"
        assert len(calls) == 2 * draws


def test_edit_group_delta_width_and_palette_then_reopen_native_project(project):
    client, _ = project
    raw = (FIXTURES / "multiBridge.opju").read_bytes()
    asset, source = _upload(client, raw)
    chart = source["chart"]
    patches = list(source["overrides"])
    _compare(_render(client, chart, patches, file=asset)["svg"], "Original")

    columns = copy.deepcopy(chart["model"]["dataset"]["columns"])
    columns["Book1_C@3"][1] = -0.035
    columns["Book1_B@3"][2] = "G2"
    table = worksheet_tsv(columns)
    bound = post_origin_binding(client, asset, chart, dataset_text=table)
    assert bound.status_code == 200, bound.get_json()
    chart = bound.get_json()
    # Row three is now the first observation of G2. Its colour edit owns
    # the subtotal slot in every panel, including negative subtotals.
    patches += [
        dict(gid="axes_0.barseries_0.bar_2", prop="facecolor", value="#A156B7"),
        dict(gid="axes_0.barseries_0", prop="bar_width", value=0.72),
    ]
    hot = _render(client, chart, patches, file=asset)
    _compare(hot["svg"], "Edited")
    reply = post_origin_copy(client, asset, source, chart=chart, patches=patches, render=hot)
    assert reply.status_code == 201, reply.get_json()
    saved = reply.get_json()
    copy_id, reopened = _upload(client, read_origin_copy(saved))
    rechart = reopened["chart"]
    assert rechart["model"]["dataset"]["columns"] == columns
    series = rechart["model"]["series"][0]
    assert series["bridge"]["colors"][2] == "#A156B7"
    assert series["style"]["bar_width"] == 0.72
    assert _render(client, rechart, reopened["overrides"], file=copy_id)["svg"] == hot["svg"]
    zoom = patches + [
        dict(gid="axes_0", prop="xlim", value=[1.5, 5.5]),
        dict(gid="axes_0.xticks", prop="major_step", value=2),
        dict(gid="axes_0", prop="spine_top_linewidth", value=2.5),
    ]
    _compare(_render(client, chart, zoom, file=asset)["svg"], "EditedZoom")
    raster = _preview_on_white(client, asset, chart, zoom, width=1600)
    assert raster.size == (1600, 809)
    reference = json.loads((FIXTURES / "bridge-viewer.json").read_text())
    for x, y, ink in reference["EditedZoom"]["interior_pixels_1600"]:
        assert raster.getpixel((x, y)) == tuple(bytes.fromhex(ink))


def _subtotal_control(raw, expression):
    [(_, _, [start], stop)], _, _ = opju.read_graphs(raw)
    end = opju.record_end(raw, start)
    assert originbridge.subtotal_rows(raw, end, stop) == [1]
    frame = end + 3
    size, p = opju.varint(raw, frame)
    packet = raw[p : p + size]
    # Change the framed SYSTEM string, preserving the other layer properties.
    marker = bytes.fromhex("a403 01 a603 03")
    at = packet.index(marker) + len(marker)
    assert packet[at : at + 2] == b"\x01" + b"1"
    packet = packet[:at] + opju.encode_varint(len(expression)) + expression + packet[at + 2 :]
    return originwrite._assemble(raw, {(frame, p + size): opju.encode_varint(len(packet)) + packet})


@pytest.mark.parametrize(("word", "case"), [(b"1 4", "Subtotals"), (b"0", "Last")])
def test_stored_subtotal_indices_control_each_panel(project, word, case):
    client, _ = project
    asset, original = _upload(
        client, _subtotal_control((FIXTURES / "multiBridge.opju").read_bytes(), word)
    )
    _compare(_render(client, original["chart"], original["overrides"], file=asset)["svg"], case)


def test_unresolved_subtotal_never_replays_as_deltas():
    raw = _subtotal_control((FIXTURES / "multiBridge.opju").read_bytes(), b"1:4")
    with pytest.raises(opju.OriginFormatError, match="subtotal selection"):
        originchart.import_page(raw, dict(tavotto="t", matplotlib="m", numpy="n"))


def test_panel_group_requires_matching_worksheet_and_column_references():

    raw = (FIXTURES / "multiBridge.opju").read_bytes()
    [(_, _, [start], stop)], _, records = opju.read_graphs(raw)
    cartesian = originaxisstyle.read(raw, start, stop)
    assert originbridge.panel_column(raw, cartesian, "x", records) == "Book1_B@3"
    records["Book1_B@3"] = records["Book1_A@3"]
    with pytest.raises(opju.OriginFormatError, match="references disagree"):
        originbridge.panel_column(raw, cartesian, "x", records)


def _properties(rendered, gid):
    element = next(e for e in rendered["manifest"]["elements"] if e["gid"] == gid)
    return {f["prop"]: f.get("value") for f in element["editable"]}


def _save_reopen(client, asset, panel, patches, hot):
    reply = post_origin_copy(
        client, asset, panel, chart=panel["chart"], patches=patches, render=hot
    )
    assert reply.status_code == 201, reply.get_json()
    file = reply.get_json()
    raw = read_origin_copy(file)
    copy_id, reopened = _upload(client, raw)
    assert reopened["chart"]["model"]["dataset"] == panel["chart"]["model"]["dataset"]
    assert (
        _render(client, reopened["chart"], reopened["overrides"], file=copy_id)["svg"] == hot["svg"]
    )
    return raw, reopened


def test_panel_strip_replays_shared_typography_and_fill_without_changing_category_labels(project):
    client, _ = project
    raw = (FIXTURES / "multiBridge.opju").read_bytes()
    asset, panel = _upload(client, raw)
    patches = panel["overrides"] + [
        dict(gid="axes_0.patches_21", prop="facecolor", value="#154C65"),
        dict(gid="axes_0.texts_1", prop="fontsize", value=12),
        dict(gid="axes_0.texts_0", prop="color", value="#FFEBAF"),
        dict(gid="axes_0.texts_2", prop="style", value="italic"),
        dict(gid="axes_0.texts_0", prop="weight", value="normal"),
        dict(gid="axes_0.xticks", prop="weight", value="bold"),
        dict(gid="axes_0.xticks", prop="color", value="#154C65"),
        dict(gid="axes_0.xticks", prop="length", value=5),
        dict(gid="axes_0.xticks", prop="mark_color", value="#CA614B"),
        dict(gid="axes_0.barseries_0", prop="bar_width", value=0.72),
        dict(gid="axes_0.barseries_0.bar_0", prop="facecolor", value="#7345AC"),
    ]
    hot = _render(client, panel["chart"], patches, file=asset)
    for i in range(3):
        props = _properties(hot, f"axes_0.texts_{i}")
        assert props["text"] == f"G{i + 1}"
        assert props["fontsize"] == 12 and props["color"] == "#ffebaf"
        assert props["style"] == "italic" and props["weight"] == "normal"
    ticks = _properties(hot, "axes_0.xticks")
    # Independent lower row in the same Copy Page, Arial 8 bold. Its 43
    # device units of tick arm at 600 dpi come from five 1/70 inch units.
    assert ticks["weight"] == "bold" and ticks["color"] == "#154c65"
    assert ticks["mark_color"] == "#ca614b" and ticks["length"] == 5
    page = ET.fromstring(hot["svg"])
    axis = page.find(".//*[@id='axes_0.xaxis']")
    marks = axis.findall(".//{*}use")
    assert len(marks) == 21 and all("stroke: #ca614b" in m.get("style") for m in marks)
    path = axis.find(".//{*}path")
    assert float(path.get("d").split()[-1]) == pytest.approx(43 * 0.12, abs=0.061)
    # Copy Page in Origin Viewer 10.4, 600 dpi, Arial 12 italic, weight 400.
    band = page.find(".//*[@id='axes_0.patches_21']/{*}path")
    assert "fill: #154c65" in band.get("style")
    xy = np.array([float(x) for x in re.findall(r"[-+]?\d+(?:\.\d+)?", band.get("d"))]).reshape(
        -1, 2
    )
    assert [*xy.min(axis=0), *xy.max(axis=0)] == pytest.approx(
        np.array([422, 221, 3852, 375]) * 0.12, abs=0.121
    )
    saved, reopened = _save_reopen(client, asset, panel, patches, hot)

    def top_edge(source):
        [(_, _, [start], stop)], _, _ = opju.read_graphs(source)
        _, begin, end = opju.axis_format_frames(source, start, stop)[5]
        return source[begin:end]

    assert top_edge(saved) == top_edge(raw)
    spec = reopened["chart"]["model"]["series"][0]["bridge"]
    assert spec["panel_header"] == dict(
        fontfamily="Arial", fontsize=12, color="#FFEBAF", fill="#154C65", style="italic"
    )
    assert spec["colors"][2] == "#7345AC"

    # A requested family must also survive on hosts that draw its metric substitute.
    patches.append(dict(gid="axes_0.texts_0", prop="fontfamily", value="Times New Roman"))
    changed = _render(client, panel["chart"], patches, file=asset)
    for i in range(3):
        assert _properties(changed, f"axes_0.texts_{i}")["fontfamily"] == "Times New Roman"
    assert _properties(changed, "axes_0.xticks")["fontfamily"] == "Arial"
    _, reopened = _save_reopen(client, asset, panel, patches, changed)
    header = reopened["chart"]["model"]["series"][0]["bridge"]["panel_header"]
    assert header["fontfamily"] == "Times New Roman"


def _segments(rendered, index):
    root = ET.fromstring(rendered["svg"])
    path = root.find(f".//*[@id='axes_0.lines_{index}']/{{*}}path")
    if path is None:
        return []
    return [
        list(map(float, re.findall(r"[-+]?\d+(?:\.\d+)?", segment)))
        for segment in path.get("d").split("M")[1:]
    ]


def test_boundary_pens_repeat_by_group_and_survive_regrouping_and_copy(project):
    client, _ = project
    raw = (FIXTURES / "multiBridge.opju").read_bytes()
    asset, panel = _upload(client, raw)
    chart = panel["chart"]
    axis = chart["model"]["axes"][0]
    assert set(axis["bound_guides"]) == {"x_start", "x_end", "y_start", "y_end"}
    initial = _render(client, chart, panel["overrides"], file=asset)
    assert _segments(initial, 0) == [[x, 195.96, x, 45] for x in (50.64, 187.84, 325.04)]
    assert _segments(initial, 1) == [[x, 195.96, x, 45] for x in (187.84, 325.04, 462.24)]
    assert _segments(initial, 2) == [[50.64, 195.96, 462.24, 195.96]]
    assert _segments(initial, 3) == [[50.64, 45, 462.24, 45]]
    columns = copy.deepcopy(chart["model"]["dataset"]["columns"])
    # A fourth group needs another vertical segment, never another pen or gid.
    columns["Book1_B@3"][-1] = "G4"
    table = worksheet_tsv(columns)
    response = post_origin_binding(client, asset, chart, dataset_text=table)
    assert response.status_code == 200, response.json
    panel["chart"] = response.json
    patches = panel["overrides"] + [
        dict(gid="axes_0.lines_0", prop="visible", value=False),
        dict(gid="axes_0.lines_1", prop="linewidth", value=1.75),
        dict(gid="axes_0.lines_1", prop="color", value="#154C65"),
        dict(gid="axes_0.lines_1", prop="linestyle", value="--"),
        dict(gid="axes_0.lines_3", prop="color", value="#CA614B"),
        dict(gid="axes_0.patches_21", prop="facecolor", value="#FFECBC"),
        dict(gid="axes_0.texts_3", prop="color", value="#515785"),
        dict(gid="axes_0.texts_3", prop="fontsize", value=11),
        dict(gid="axes_0", prop="xlim", value=[1.5, 5.5]),
    ]
    hot = _render(client, panel["chart"], patches, file=asset)
    assert not _segments(hot, 0)
    assert _segments(hot, 1) == [[x, 195.96, x, 45] for x in (153.54, 256.44, 359.34, 462.24)]
    added = _properties(hot, "axes_0.texts_3")
    assert added["text"] == "G4"
    assert added["fontfamily"] == "Arial"
    _, reopened = _save_reopen(client, asset, panel, patches, hot)
    strip = reopened["chart"]["model"]["series"][0]["bridge"]["panel_header"]
    assert strip["color"] == "#515785" and strip["fontsize"] == 11
    assert strip["fontfamily"] == added["fontfamily"]
    bounds = reopened["chart"]["model"]["axes"][0]["bound_guides"]
    assert not bounds["x_start"]["visible"]
    assert bounds["x_end"] == dict(color="#154C65", linewidth=1.75, linestyle="--", visible=True)
    assert bounds["y_end"]["color"] == "#CA614B"


def test_header_font_preview_only_commits_the_selected_whole_point_size(project):
    from tavotto import app

    client, _ = project
    raw = (FIXTURES / "multiBridge.opju").read_bytes()
    asset, panel = _upload(client, raw)
    patches = panel["overrides"] + [
        dict(gid="axes_0.texts_0", prop="fontsize", value=9.4),
        dict(gid="axes_0.texts_2", prop="fontsize", value=12.6),
    ]
    hot = _render(client, panel["chart"], patches, file=asset)
    response = post_origin_copy(
        client, asset, panel, chart=panel["chart"], patches=patches, render=hot
    )
    assert response.status_code == 409 and response.json["code"] == "origin_copy_axis_font"
    assert not list(app.project_export_dir().glob("*.opju"))
    assert response.json["params"]["patches"] == [
        dict(gid="axes_0.texts_2", prop="fontsize", value=13)
    ]
    patches[-1] = response.json["params"]["patches"][0]
    preview = _render(client, panel["chart"], patches, file=asset)
    assert all(_properties(preview, f"axes_0.texts_{i}")["fontsize"] == 13 for i in range(3))
    _save_reopen(client, asset, panel, patches, preview)


@pytest.mark.parametrize("replacement", [b"\x01\xff\x12\0\x01\0", b"\x01\xff\x12\x02\x01\x01"])
def test_unknown_reference_does_not_guess_from_cached_axis_limits(replacement):

    raw = (FIXTURES / "multiBridge.opju").read_bytes()
    [(_, _, [start], stop)], _, _ = opju.read_graphs(raw)
    cart = originaxisstyle.read(raw, start, stop)
    marker = b"\x01\xff\x12\x02\x01\0"
    body = cart.body.replace(marker, replacement, 1)
    assert body != cart.body
    span, packet = opju.replace_axis_object(
        raw, cart.length_at, cart.start, cart.end, cart.value, body
    )
    changed = originwrite._assemble(raw, {span: packet})
    _, chart, _, diagnostics = originchart.import_page(
        changed, dict(tavotto="t", matplotlib="m", numpy="n")
    )
    assert "reference_lines" in diagnostics
    assert "bound_guides" not in chart["model"]["axes"][0]
