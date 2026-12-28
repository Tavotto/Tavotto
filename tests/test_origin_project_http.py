"""Origin HTTP tests for project imports, page selection and source preservation."""

from __future__ import annotations

import copy
import json
import re
import struct
import xml.etree.ElementTree as ET
from functools import partial
from pathlib import Path

import pytest

from support.origin_http import (
    assert_saved_or_listed,
    import_origin_page,
    post_origin_binding,
    post_origin_copy,
    read_origin_copy,
    worksheet_tsv,
)
from support.originbins import manual_bins
from tavotto import app as m, chartbundle
from tavotto.engine import (
    chartprofile,
    opju,
    originchart,
    originsave,
    originwrite,
    pool,
)
from test_chart_native_api import (
    NS,
    NUMBER,
    _element,
    _png,
    _render,
    _values,
    project as _native_project,
)

project = _native_project


def test_origin_layer_drag_and_resize_keep_free_objects_in_page_coordinates(project):

    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/iris.opju").read_bytes()
    _, page, _, _ = opju.read_graphs(raw)[0][0]
    page_width, page_height = opju.uint16(page, 35), opju.uint16(page, 37)

    upload = partial(import_origin_page, client, "iris-layer.opju")

    file, panel = upload(raw)
    data = panel["chart"]["model"]["dataset"]
    for left, top, right, bottom in [(-47, -67, 4342, 3466), (630, 472, 4610, 2910)]:
        desired = [
            (left + 0.2) / page_width,
            1 - bottom / page_height,
            (right - left) / page_width,
            (bottom - top) / page_height,
        ]
        patch = dict(gid="axes_0", prop="position", value=desired)

        def save(patches):
            overrides = [*panel["overrides"], *patches]
            hot = _render(client, panel["chart"], overrides, file=file)
            return post_origin_copy(
                client, file, panel, chart=panel["chart"], patches=overrides, render=hot
            )

        # A move off the page grid by less than one unit is written rounded, without asking.
        response = save([patch])
        assert response.status_code == 201, response.get_json()
        receipt = response.get_json()
        copy = read_origin_copy(receipt)
        _, _, (start,), _ = opju.read_graphs(copy)[0][0]
        assert opju.layer_bounds(opju.sparse(copy, start, 353)) == (left, top, right, bottom)
        file, panel = upload(copy)
        assert panel["chart"]["model"]["dataset"] == data


def test_packaged_origin_iris_can_save_a_native_copy_in_a_new_project(project, tmp_path):
    from test_document_persistence import _chart_document

    client, sender = project
    raw = (Path(__file__).parent / "fixtures/origin/iris.opju").read_bytes()
    response = client.post("/api/assets/import?name=Iris.opju", data=raw)
    assert response.status_code == 201
    asset = response.get_json()
    page = asset["imported_chart"]
    edits = [*page["overrides"], dict(gid="axes_0.lines_5", prop="linewidth", value=4)]
    panel = dict(
        id="panel",
        type="panel",
        fileId=asset["id"],
        fileKind="svg",
        chart=page["chart"],
        overrides=edits,
        originProject=page["origin_source"],
        chartSource=page["chart_source"],
    )
    doc = _chart_document(panel)
    result = client.post("/api/package", json=dict(doc=doc, include_origin_projects=True))
    assert result.status_code == 200, result.get_json()
    archive = sender / "tavottofile" / "export" / result.get_json()["name"]
    receiver = tmp_path / "received"
    with archive.open("rb") as stream:
        installed = client.post(
            "/api/package/install",
            data={
                "package": (stream, "Iris.tavotto"),
                "options": json.dumps({"destination": str(receiver)}),
            },
        )
    assert installed.status_code == 201, installed.get_json()
    copied = installed.get_json()["doc"]["canvases"][0]["objects"][0]
    assert copied == panel
    (
        sender / "tavottofile" / "chart_sources" / (page["origin_source"]["sha256"] + ".opju")
    ).unlink()
    m.open_project(str(receiver))
    try:
        body = dict(
            id=copied["fileId"],
            chart=copied["chart"],
            chart_source=copied["chartSource"],
            origin_source=copied["originProject"],
            patches=copied["overrides"],
        )
        hot = client.post("/api/engine/render", json=body)
        assert hot.status_code == 200, hot.get_json()
        result = client.post(
            "/api/assets/origin-copy",
            json={
                **body,
                "chart_revision": hot.get_json()["chart_revision"],
            },
        )
        assert result.status_code == 201, result.get_json()
        receipt = result.get_json()
        saved = Path(receipt["export_dir"]) / receipt["file"]
        assert saved.is_relative_to(receiver) and saved.read_bytes() != raw
        reopened = client.post("/api/assets/import?name=Reopened.opju", data=saved.read_bytes())
        assert reopened.status_code == 201, reopened.get_json()
        cold_asset = reopened.get_json()
        page = cold_asset["imported_chart"]
        cold_body = dict(
            id=cold_asset["id"],
            chart=page["chart"],
            chart_source=page["chart_source"],
            patches=page["overrides"],
        )
        previews = [
            client.post("/api/engine/preview_png", json={**q, "w": 900}) for q in (body, cold_body)
        ]
        for preview in previews:
            assert preview.status_code == 200, preview.get_json()
        assert previews[0].data == previews[1].data
    finally:
        pool.shutdown_all(figures_dir=str(receiver), wait=True)


def test_origin_iris_upload_edit_and_reopen(project):
    client, root = project
    origin = (Path(__file__).parent / "fixtures" / "origin" / "iris.opju").read_bytes()
    uploaded = client.post(
        "/api/assets/import?name=iris.opju", data=origin, content_type="application/octet-stream"
    )
    assert uploaded.status_code == 201, uploaded.get_json()
    asset = uploaded.get_json()
    assert asset["id"] == "iris.svg"
    chart = asset["imported_chart"]["chart"]
    edits = asset["imported_chart"]["overrides"]
    model = chart["model"]
    (ax,) = model["axes"]
    assert ax["rect"] == pytest.approx([1149 * 0.12, 570 * 0.12, 4389 * 0.12, 3533 * 0.12])
    assert ax["xlim"] == [4.2, 8.05] and ax["ylim"] == [0.6, 8.1]
    assert [s["kind"] for s in model["series"]] == [
        "scatter",
        "scatter",
        "scatter",
        "band",
        "line",
        "line",
        "line",
    ]
    columns = model["dataset"]["columns"]
    assert [len(columns[s["x"]]) for s in model["series"]] == [50, 50, 50, 100, 100, 100, 100]
    assert [i["series"] for i in chart["binding"]["legend"][0]["entries"]] == [
        "plot1",
        "plot2",
        "plot3",
        "plot6",
    ]
    bundle = chartbundle.extract_chart((root / asset["id"]).read_bytes())
    assert bundle.chart == chart and bundle.overrides == edits
    initial = _render(client, chart, edits, file=asset["id"])
    band = "axes_0.fill_0"
    changed = [
        *edits,
        {"gid": band, "prop": "facecolor", "value": "#007788"},
        {"gid": "axes_0", "prop": "xlim", "value": [4, 9]},
        {"gid": "axes_0.lines_5", "prop": "linewidth", "value": 5.6},
        {"gid": "fig.texts_0", "prop": "text", "value": "Pearson r (edited)"},
        {"gid": "axes_0.legend.texts_3", "prop": "text", "value": "Edited fit"},
    ]
    rendered = _render(client, chart, changed, file=asset["id"])
    assert _element(rendered, band)["geometry"] != _element(initial, band)["geometry"]
    assert "#007788" in rendered["svg"] and "stroke-width: 5.6" in rendered["svg"]
    assert _values(_element(rendered, "fig.texts_0"))["text"] == "Pearson r (edited)"
    assert "Edited fit" in rendered["svg"]
    exported = client.post(
        "/api/export",
        json={
            "scope": "original",
            "filename": "Edited Iris",
            "formats": ["svg"],
            "original": {
                "figure_id": asset["id"],
                "source_kind": "vector",
                "w_mm": 6432 * 25.4 / 600,
                "h_mm": 4923 * 25.4 / 600,
                "chart": chart,
                "chart_render_profile": chartprofile.NATIVE_PROFILE,
                "overrides": changed,
            },
        },
    )
    result = exported.get_json()
    assert exported.status_code == 200 and result["outputs"][0]["status"] == "done", result
    data = (Path(result["export_dir"]) / result["outputs"][0]["name"]).read_bytes()
    reopened = client.post(
        "/api/assets/import?name=edited.svg", data=data, content_type="application/octet-stream"
    )
    assert reopened.status_code == 201, reopened.get_json()
    restored_panel = reopened.get_json()["imported_chart"]
    assert restored_panel["chart"] == chart and restored_panel["overrides"] == changed
    path = root / reopened.get_json()["id"]
    restored = chartbundle.extract_chart(path.read_bytes())
    assert restored.chart == chart and restored.overrides == changed
    after = _render(client, restored.chart, restored.overrides, file=path.name)
    assert after["svg"] == rendered["svg"] and after["manifest"] == rendered["manifest"]


@pytest.mark.parametrize(
    ("fixture", "legend_count", "passes"), [("originlab/XXXYPlanels", 3, 1), ("iris", 1, 2)]
)
def test_only_legends_needing_text_metrics_trigger_a_measurement_render(
    project, monkeypatch, fixture, legend_count, passes
):
    client, _ = project
    render = m._chart_scaffold_via_worker
    requests = []

    def track(*args, **kwargs):
        requests.append(kwargs.get("legend"))
        output = render(*args, **kwargs)
        assert "series_points" not in output["facts"]
        return output

    monkeypatch.setattr(m, "_chart_scaffold_via_worker", track)
    raw = (Path(__file__).parent / "fixtures/origin" / f"{fixture}.opju").read_bytes()
    _, page = import_origin_page(client, "Legends.opju", raw)
    legends = page["chart"]["binding"]["legend"]
    assert len(legends) == legend_count
    assert requests[-1] == legends
    assert len(requests) == passes
    if passes == 2:
        assert requests[0] == [dict(legend, follow_visibility=False) for legend in legends]


def test_three_origin_panels_keep_independent_axes_and_shared_rows_through_native_copy(project):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/XXXYPlanels.opju").read_bytes()

    def upload(name, content):
        return import_origin_page(client, name, content)

    def save_and_reopen(file, chart, edits, rendered, source):
        saved = client.post(
            "/api/assets/origin-copy",
            json=dict(
                id=file,
                chart=chart,
                patches=edits,
                chart_revision=rendered["chart_revision"],
                origin_source=source,
            ),
        )
        assert saved.status_code == 201, saved.get_json()
        info = saved.get_json()
        return upload(info["file"], read_origin_copy(info))

    file, panel = upload("panels.opju", raw)
    chart = panel["chart"]
    model = chart["model"]
    assert len(model["axes"]) == len(model["series"]) == len(chart["binding"]["legend"]) == 3
    for axis, sr, legend, col in zip(
        model["axes"], model["series"], chart["binding"]["legend"], "ABC", strict=True
    ):
        assert sr["axes"] == axis["id"] and sr["x"] == "Book1_" + col and sr["y"] == "Book1_D"
        assert legend["entries"][0]["series"] == sr["id"]

    columns = copy.deepcopy(model["dataset"]["columns"])
    columns["Book1_D"][2] = 0.65
    text = worksheet_tsv(columns)
    bound = post_origin_binding(client, file, chart, dataset_text=text)
    assert bound.status_code == 200, bound.get_json()
    chart = bound.get_json()
    edits = panel["overrides"] + [
        dict(gid="axes_1", prop="xlim", value=[0, 21]),
        dict(gid="axes_1.lines_0", prop="color", value="#C92D46"),
        dict(gid="axes_1.lines_0", prop="markerfacecolor", value="#068BDA"),
        dict(gid="axes_1.lines_0", prop="markeredgecolor", value="#DE3A26"),
        dict(gid="axes_2.xlabel", prop="text", value="Sample C"),
    ]
    hot = _render(client, chart, edits, file=file)
    scene = ET.fromstring(hot["svg"])
    # Origin Viewer 10.4's six-point paths from this edited project, in 1/600 inch.
    native_x = [
        [1102, 1203, 1381, 1280, 1432, 2424],
        [3687, 2763, 2899, 2704, 2763, 2788],
        [6044, 4597, 4858, 4561, 4763, 5760],
    ]
    native_y = [3348, 3229, 2691, 2511, 2152, 956]
    for i, native in enumerate(native_x):
        # Viewer Copy Page uses Arial's baseline. Each one-row legend starts at
        # its own outer frame, even though all three labels resolve to column D.
        legend = scene.find(f".//*[@id='axes_{i}.legend']")
        label = next(legend.iter(NS + "text"))
        assert label.text == "D"
        assert [float(label.get(k)) for k in ("x", "y")] == pytest.approx(
            [(263.88, 477.48, 691.20)[i], 80.28], abs=0.5
        )
        assert "stroke: #000000" in legend.find(".//" + NS + "path").get("style")
        line = scene.find(f".//*[@id='axes_{i}.lines_0']")
        coords = list(map(float, NUMBER.findall(line.find(NS + "path").get("d"))))
        assert coords[::2] == pytest.approx([v * 72 / 600 for v in native], abs=0.065)
        assert coords[1::2] == pytest.approx([v * 72 / 600 for v in native_y], abs=0.065)
        assert len(line.findall(".//" + NS + "use")) == 6
        assert scene.find(f".//*[@id='axes_{i}.legend']") is not None
    cold_file, cold = save_and_reopen(file, chart, edits, hot, panel["origin_source"])
    actual = cold["chart"]["model"]
    assert actual["dataset"]["columns"] == columns and cold["chart"]["binding"] == chart["binding"]
    assert [axis["xlim"] for axis in actual["axes"]] == [[0, 7], [0, 21], [2, 17]]
    assert actual["axes"][2]["xlabel"] == "Sample C"
    assert [sr["style"]["color"] for sr in actual["series"]] == ["#000000", "#C92D46", "#000000"]
    assert actual["series"][1]["style"]["markerfacecolor"] == "#068BDA"
    assert actual["series"][1]["style"]["markeredgecolor"] == "#DE3A26"
    assert actual["series"][::2] == model["series"][::2]
    assert (
        _png(client, chart, edits, file=file, expected_size=None)[0]["png"]
        == _png(client, cold["chart"], cold["overrides"], file=cold_file, expected_size=None)[0][
            "png"
        ]
    )
    # A second native save measures each legend against its own original bounds.
    legend_styles = [
        dict(gid="axes_0.legend", prop="fontsize", value=32.5),
        dict(gid="axes_0.legend", prop="edgecolor", value="#116633"),
        dict(gid="axes_0.legend", prop="frame_linewidth", value=1.5),
        dict(gid="axes_1.legend", prop="loc_frac", value=[0.405, 0.33]),
        dict(gid="axes_1.legend", prop="fontsize", value=25),
    ]
    legend_edits = cold["overrides"] + [
        *legend_styles,
        dict(gid="axes_1.legend.texts_0", prop="text", value="Shared row"),
        dict(gid="axes_2.legend", prop="visible", value=False),
    ]
    hot = _render(client, cold["chart"], legend_edits, file=cold_file)
    _, final = save_and_reopen(cold_file, cold["chart"], legend_edits, hot, cold["origin_source"])
    assert [leg["entries"][0]["label"] for leg in final["chart"]["binding"]["legend"]] == [
        "D",
        "Shared row",
        "D",
    ]
    assert dict(gid="axes_2.legend", prop="visible", value=False) in final["overrides"]
    values = {(p["gid"], p["prop"]): p["value"] for p in final["overrides"]}
    for style in legend_styles:
        value = values[style["gid"], style["prop"]]
        if style["prop"] == "loc_frac":
            assert value == pytest.approx(style["value"], abs=1e-9)
        else:
            assert value == style["value"]
    assert final["chart"]["model"]["dataset"] == actual["dataset"]


def test_edit_shared_worksheet_cells_through_binding_and_native_copy(project):

    client, _ = project
    original = (Path(__file__).parent / "fixtures/origin/originlab/XXXYPlots.opju").read_bytes()
    asset = client.post("/api/assets/import?name=shared.opju", data=original).get_json()
    original_ref = asset["imported_chart"]["origin_source"]
    raw = original

    for col, row, value in [("Book2_D[0:8]", 3, 444.5), ("Book2_D", 8, 620.25)]:
        panel = asset["imported_chart"]
        chart = panel["chart"]
        columns = chart["model"]["dataset"]["columns"]

        def table(changes):
            return "\n".join(
                ["\t".join(columns)]
                + [
                    "\t".join(
                        str(changes.get(name, series[index]))
                        if index == row and index < len(series)
                        else str(series[index])
                        if index < len(series)
                        else ""
                        for name, series in columns.items()
                    )
                    for index in range(max(map(len, columns.values())))
                ]
            )

        bind = dict(
            file=asset["id"], existing_chart=chart, scene_digest=chart["model"]["scene_digest"]
        )
        if col != "Book2_D":
            conflict = client.post(
                "/api/svg/chart/bind",
                json={**bind, "dataset_text": table({col: value, "Book2_D": 9})},
            )
            assert (
                conflict.status_code == 422 and "Conflicting values" in conflict.get_json()["error"]
            )

        edited = client.post(
            "/api/svg/chart/bind", json={**bind, "dataset_text": table({col: value})}
        )
        assert edited.status_code == 200, edited.get_json()
        state = edited.get_json()
        assert state["binding"] == chart["binding"]
        new_columns = copy.deepcopy(columns)
        for alias in ("Book2_D", "Book2_D[0:8]", "Book2_D[0:9]"):
            if row < len(new_columns[alias]):
                new_columns[alias][row] = value
        assert state["model"]["dataset"]["columns"] == new_columns
        edits = list(panel["overrides"])
        if raw != original:
            edits.append(dict(gid="axes_0.xlabel", prop="text", value="Shared X"))
        hot = _render(client, state, edits, file=asset["id"])
        body = dict(
            id=asset["id"],
            chart=state,
            patches=edits,
            origin_source=panel["origin_source"],
            chart_revision=hot["chart_revision"],
        )
        if raw != original:
            # Another archived worksheet with the same graph and bindings
            # must not supply the starting values for this edited panel.
            wrong = client.post(
                "/api/assets/origin-copy", json={**body, "origin_source": original_ref}
            )
            assert (
                wrong.status_code == 409
                and "dataset differs" in wrong.get_json()["params"]["detail"]
            )
        response = client.post("/api/assets/origin-copy", json=body)
        assert response.status_code == 201, response.get_json()
        saved = response.get_json()
        candidate = read_origin_copy(saved)
        cold_asset = client.post("/api/assets/import?name=updated.opju", data=candidate).get_json()
        cold = cold_asset["imported_chart"]
        assert cold["chart"]["model"]["dataset"]["columns"] == new_columns
        if raw != original:
            assert cold["chart"]["model"]["axes"][0]["xlabel"] == "Shared X"
        # Other sheets/columns survive relocation byte for byte.
        _, _, old_recs, _ = originchart.select_page(raw, None)
        _, _, new_recs, _ = originchart.select_page(candidate, None)
        assert old_recs.keys() == new_recs.keys()
        for name, record in old_recs.items():
            if name != "Book2_D":
                new_record = new_recs[name]
                assert (
                    raw[record.start : record.end] == candidate[new_record.start : new_record.end]
                )
        raw, asset = candidate, cold_asset


@pytest.mark.parametrize("archived", [False, True])
def test_named_worksheet_references_round_trip_after_editing_one_caption(
    project, monkeypatch, archived
):

    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/iris.opju").read_bytes()
    fields = {}
    _, _, defaults, _ = originchart.import_page(raw, m._chart_engine_identity(), fields=fields)
    legend = "axes_0.legend.texts_3"
    linked = [
        dict(gid="axes_0.xlabel", prop="text", value="Name: %(1,@WT,H,L)"),
        dict(gid="axes_0.ylabel", prop="text", value="Lowercase: %(1,@WT,d,L)"),
        dict(gid=legend, prop="text", value="Fit: %(1,@WT,H,L)"),
    ]
    raw = originwrite.prepare(raw, fields, {}, defaults, [*defaults, *linked])

    upload = partial(import_origin_page, client, "Iris.opju")

    with monkeypatch.context() as old:
        if archived:
            reader = originchart.import_selected_page

            def numbered_columns(*args, **kwargs):
                return reader(*args, **{**kwargs, "legacy_caption_mode": "numbered_columns"})

            old.setattr(originchart, "import_selected_page", numbered_columns)
        file, page = upload(raw)

    edits = [*page["overrides"], dict(gid=legend, prop="text", value="Model trend")]
    chart = page["chart"]
    original_labels = [entry["label"] for entry in chart["binding"]["legend"][0]["entries"]]
    assert original_labels[-1] == (linked[-1]["value"] if archived else "Fit: Pooled linear fit")

    def save():
        hot = _render(client, chart, edits, file=file)
        saved = post_origin_copy(client, file, page, chart=chart, patches=edits, render=hot)
        return hot, saved

    if archived:
        _, preview = save()
        assert preview.status_code == 409 and preview.json["code"] == "origin_copy_layer_captions"
        changes = preview.json["params"]["patches"]
        assert {p["gid"]: p["value"] for p in changes} == {
            "axes_0.xlabel": "Name: Pooled linear fit",
            "axes_0.ylabel": "Lowercase: Versicolor",
        }
        edits.extend(changes)
    hot, saved = save()
    assert saved.status_code == 201, saved.get_json()
    candidate = read_origin_copy(saved.json)
    assert all(p["value"].encode() in candidate for p in linked[:2])
    assert linked[-1]["value"].encode() not in candidate
    reopened, cold = upload(candidate)
    model = cold["chart"]["model"]
    assert (model["axes"][0]["xlabel"], model["axes"][0]["ylabel"]) == (
        "Name: Pooled linear fit",
        "Lowercase: Versicolor",
    )
    assert cold["chart"]["binding"]["legend"][0]["entries"][-1]["label"] == "Model trend"
    assert model["dataset"] == chart["model"]["dataset"] and cold["omissions"] == []
    assert _render(client, cold["chart"], cold["overrides"], file=reopened)["svg"] == hot["svg"]


@pytest.mark.parametrize("archived", [False, True])
def test_multilayer_template_survives_editing_one_legend_row(project, monkeypatch, archived):

    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/StackedColMultiP.opju").read_bytes()
    _, _, _, props = originchart.select_page(raw, "Graph2")
    size, pos = opju.varint(raw, props["Graph2"][0])
    frame = pos + size + bool(size)
    size, pos = opju.varint(raw, frame)
    packet = raw[pos : pos + size]
    # Move the page's existing auxiliary records ahead of SYSTEM, as in Origin's
    # TREE-first pages. Only Graph2 gets a two-parameter legend template.
    sibling = packet.index(b"\x27__page_link_layers__\x04\x01")
    options = packet[1:sibling]
    assert options.count(b"\x04@LP2") == 1
    options = options.replace(b"\x04@LP2", b"\x0b@LP1 / @LP2")
    packet = b"\x01" + packet[sibling:-1] + options + b"\0"
    raw = originwrite._assemble(
        raw, {(frame, pos + size): opju.encode_varint(len(packet)) + packet}
    )

    def upload(blob):
        response = client.post("/api/assets/import?name=stack.opju&page=Graph2", data=blob)
        assert response.status_code == 201, response.json
        return response.json["id"], response.json["imported_chart"]

    def labels(chart):
        return [[e["label"] for e in leg["entries"]] for leg in chart["binding"]["legend"]]

    def save(asset, panel, edits):
        chart = panel["chart"]
        hot = _render(client, chart, edits, file=asset)
        response = post_origin_copy(client, asset, panel, chart=chart, patches=edits, render=hot)
        return hot, response

    with monkeypatch.context() as old:
        if archived:

            def flat_reader(*args):
                raise opju.OriginFormatError("Unresolved custom legend property tree")

            old.setattr(opju, "page_legend_template", flat_reader)
        asset, panel = upload(raw)
    chart = panel["chart"]
    names = [[f"G{layer} / {i}" for i in (3, 2, 1)] for layer in (1, 2)]
    assert labels(chart) == ([["%(3)", "%(2)", "%(1)"]] * 2 if archived else names)
    gid = "axes_1.legend.texts_1"
    edits = [*panel["overrides"], dict(gid=gid, prop="text", value="Dose series")]

    if archived:
        _, response = save(asset, panel, edits)
        assert response.status_code == 409 and response.json["code"] == "origin_copy_layer_captions"
        preview = response.json["params"]["patches"]
        assert {p["gid"]: p["value"] for p in preview} == {
            f"axes_{a}.legend.texts_{b}": label
            for a, rows in enumerate(names)
            for b, label in enumerate(rows)
            if (a, b) != (1, 1)
        }
        edits.extend(preview)
    hot, response = save(asset, panel, edits)
    assert response.status_code == 201, response.json
    saved = read_origin_copy(response.json)
    assert saved.count(b"%(2)") == raw.count(b"%(2)") - 1
    assert all(saved.count(ref) == raw.count(ref) for ref in (b"%(1)", b"%(3)", b"@LP1 / @LP2"))
    reopened, cold = upload(saved)
    names[1][1] = "Dose series"
    assert labels(cold["chart"]) == names
    assert cold["chart"]["model"]["dataset"] == chart["model"]["dataset"]
    assert _render(client, cold["chart"], cold["overrides"], file=reopened)["svg"] == hot["svg"]
    engine = chart["model"]["engine"]
    assert originchart.import_page(raw, engine, page="Graph1") == originchart.import_page(
        saved, engine, page="Graph1"
    )

    again = [*cold["overrides"], dict(gid="axes_0.legend.texts_0", prop="text", value="Run A")]
    hot2, response = save(reopened, cold, again)
    assert response.status_code == 201, response.json
    second = read_origin_copy(response.json)
    assert second.count(b"%(3)") == saved.count(b"%(3)") - 1
    reopened2, cold2 = upload(second)
    names[0][0] = "Run A"
    assert labels(cold2["chart"]) == names
    assert _render(client, cold2["chart"], cold2["overrides"], file=reopened2)["svg"] == hot2["svg"]


def test_archived_layer_title_matches_its_original_svg_before_caption_preview(project, monkeypatch):

    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/StackedColMultiP.opju").read_bytes()
    fields = {}
    _, _, base, _ = originchart.import_page(
        raw, m._chart_engine_identity(), page="Graph1", fields=fields
    )
    formula = "Panel %(?Y,@LP1) / %(1,@WT,C,L)"
    source = originwrite.prepare(
        raw, fields, {}, base, [*base, dict(gid="text:note1", prop="text", value=formula)]
    )
    with monkeypatch.context() as old:
        reader = originchart.import_selected_page

        def previous(*args, **kwargs):
            return reader(*args, **{**kwargs, "legacy_caption_mode": "numbered_columns"})

        old.setattr(originchart, "import_selected_page", previous)
        response = client.post("/api/assets/import?name=panels.opju&page=Graph1", data=source)
        assert response.status_code == 201
    file, page = response.json["id"], response.json["imported_chart"]
    chart = page["chart"]
    assert chart["model"]["texts"][0]["text"] == formula
    patches = [*page["overrides"], dict(gid="axes_0.ylabel", prop="text", value="Height")]

    def save():
        hot = _render(client, chart, patches, file=file)
        return post_origin_copy(client, file, page, chart=chart, patches=patches, render=hot)

    preview = save()
    assert preview.status_code == 409 and preview.json["code"] == "origin_copy_layer_captions"
    update = preview.json["params"]["patches"]
    assert update == [dict(gid="fig.texts_0", prop="text", value="Panel G1 / ")]
    patches.extend(update)
    saved = save()
    assert saved.status_code == 201, saved.json
    candidate = read_origin_copy(saved.json)
    assert formula.encode() in candidate
    _, reopened, _, _ = originchart.import_page(
        candidate, m._chart_engine_identity(), page="Graph1"
    )
    assert reopened["model"]["texts"][0]["text"] == "Panel G1 / "
    assert reopened["model"]["axes"][0]["ylabel"] == "Height"


@pytest.mark.parametrize(
    ("sample", "feature", "option", "code"),
    [
        ("iris", "xlabel_tick_clearance", "native_title_spacing", "origin_copy_title_layout"),
        ("iris", "left_ylabel_layout", "native_ylabel_layout", "origin_copy_axis_layout"),
        (
            "originlab/YSharedDoubleX",
            "top_xlabel_layout",
            "native_top_title_spacing",
            "origin_copy_axis_layout",
        ),
        ("originlab/MeanRef", "mean_lines", "native_mean_lines", "origin_copy_axis_layout"),
        ("originlab/Tripartite", "power_guides", "native_power_guides", "origin_copy_axis_layout"),
        ("originlab/multiBridge", "bound_guides", "native_panel_layout", "origin_copy_axis_layout"),
        (
            "originlab/CornerHist",
            "identity_line",
            "native_identity_line",
            "origin_copy_axis_layout",
        ),
        ("penguins_box", "mean_markers", "native_mean_markers", "origin_copy_axis_layout"),
    ],
)
def test_older_origin_panel_can_preview_native_axes_then_save_all_its_edits(
    project, monkeypatch, sample, feature, option, code
):
    client, root = project
    raw = (
        manual_bins("CornerHist")
        if sample == "originlab/CornerHist"
        else (Path(__file__).parent / "fixtures/origin" / (sample + ".opju")).read_bytes()
    )
    with monkeypatch.context() as mp:
        original = originsave.origin_render
        legacy = {option: False}
        if feature == "top_xlabel_layout":
            legacy["native_edge_lengths"] = False
        mp.setattr(originsave, "origin_render", lambda *a, **kw: original(*a, **{**kw, **legacy}))
        if feature == "power_guides":
            legacy["log_tick_axes"] = {"x": {}, "y": {}}
        page = "&page=Graph1" if feature == "power_guides" else ""
        asset = client.post("/api/assets/import?name=old.opju" + page, data=raw).get_json()
    panel = asset["imported_chart"]
    chart = panel["chart"]
    assert feature not in chart["model"]["axes"][0]
    edit = (
        dict(gid="axes_0.xlabel", prop="text", value="Sepal width check")
        if sample == "iris"
        else dict(gid="axes_0.fill_0", prop="facecolor", value="#853C55")
        if sample == "penguins_box"
        else dict(gid="axes_0.barseries_0", prop="bar_width", value=0.7)
        if feature == "bound_guides"
        else dict(gid="axes_0.lines_0", prop="color", value="#853C55")
    )
    edits = panel["overrides"] + [edit]
    frozen = (root / asset["id"]).read_bytes()

    def save(hot):
        return post_origin_copy(client, asset["id"], panel, chart=chart, patches=edits, render=hot)

    before = _render(client, chart, edits, file=asset["id"])
    response = save(before)
    assert response.status_code == 409, response.get_json()
    error = response.get_json()
    assert error["code"] == code
    assert not list(m.project_export_dir().glob("*.opju"))
    fields = error["params"]["axes"][chart["model"]["axes"][0]["id"]]
    chart["model"]["axes"][0].update(
        {feature: fields} if code == "origin_copy_title_layout" else fields
    )
    if feature == "bound_guides":
        assert "x_major" in fields["tick_marks"]
        assert fields["tick_label_spines"] == {"x": "bottom", "y": "left"}
        assert fields["minor_tick_length_ratio"] == {"x": 0.5, "y": 0.5}
    if feature == "power_guides":
        assert fields["log_ticks"]["x"]["label_subs"] == [2, 5]
        reset = error["params"]["reset_guide_rotations"]
        assert len(reset) == 14
        assert {(gid, "rotation") for gid in reset} <= {
            (p["gid"], p["prop"]) for p in error["params"]["original"]
        }
        edits = [p for p in edits if p["prop"] != "rotation" or reset.get(p["gid"]) != p["value"]]
    preview = _render(client, chart, edits, file=asset["id"])
    if feature == "left_ylabel_layout":
        assert (
            _element(preview, "axes_0.ylabel")["anchor"][0]
            < _element(before, "axes_0.ylabel")["anchor"][0]
        )
    elif sample == "iris":
        assert (
            _element(preview, edit["gid"])["anchor"][1] > _element(before, edit["gid"])["anchor"][1]
        )
    elif feature == "top_xlabel_layout":
        assert (
            _element(before, "fig.texts_0")["anchor"] != _element(preview, "fig.texts_0")["anchor"]
        )
    else:
        gid = {
            "originlab/MeanRef": "axes_0.lines_7",
            "originlab/CornerHist": "axes_0.lines_2",
            "originlab/Tripartite": "axes_0.lines_2",
            "originlab/multiBridge": "axes_0.lines_0",
            "penguins_box": "axes_0.lines_12",
        }[sample]
        assert gid not in {e["gid"] for e in before["manifest"]["elements"]}
        assert _element(preview, gid)["role"] == "line"
    saved = save(preview)
    assert saved.status_code == 201, saved.get_json()
    res = saved.get_json()
    candidate = read_origin_copy(res)
    opened = client.post("/api/assets/import?name=updated.opju" + page, data=candidate).get_json()
    cold = opened["imported_chart"]
    assert cold["chart"]["model"]["dataset"] == chart["model"]["dataset"]
    assert (
        _render(client, cold["chart"], cold["overrides"], file=opened["id"])["svg"]
        == preview["svg"]
    )
    assert (root / asset["id"]).read_bytes() == frozen


def test_native_iris_candidate_replays_the_hot_axis_edit(project):
    """A fresh OPJU import must draw the same pixels and objects as the hot edit."""
    from tests.support.origin_axis_reference import iris_axis_copy

    client, _ = project
    raw = (Path(__file__).parent / "fixtures" / "origin" / "iris.opju").read_bytes()
    candidate = iris_axis_copy(raw)
    assert raw != candidate

    def draw(name, project_bytes, patches):
        upload = client.post(
            "/api/assets/import",
            query_string={"name": name},
            data=project_bytes,
            content_type="application/octet-stream",
        )
        assert upload.status_code == 201, upload.get_json()
        asset = upload.get_json()
        panel = asset["imported_chart"]
        edits = panel["overrides"] + patches
        frame = _render(client, panel["chart"], edits, file=asset["id"])
        _, pixels = _png(client, panel["chart"], edits, file=asset["id"], expected_size=None)
        return frame, pixels

    hot, a = draw("original.opju", raw, [{"gid": "axes_0", "prop": "xlim", "value": [4, 9]}])
    cold, b = draw("copy.opju", candidate, [])

    def geometry(frame):
        return [(e["gid"], e.get("bbox"), e.get("geometry")) for e in frame["manifest"]["elements"]]

    assert geometry(hot) == geometry(cold)
    assert _values(_element(cold, "axes_0"))["xlim"] == [4, 9]

    assert a.size == b.size and a.tobytes() == b.tobytes()


def test_origin_copy_saves_visible_six_edits_and_rejects_stale_or_unmapped_edits(
    project, monkeypatch
):

    client, root = project
    origin = Path(__file__).parent / "fixtures" / "origin" / "iris.opju"
    raw = origin.read_bytes()
    opened = client.post("/api/assets/import?name=Iris.opju", data=raw)
    assert opened.status_code == 201, opened.get_json()
    asset = opened.get_json()
    panel = asset["imported_chart"]
    from tavotto.engine import documentassets

    archive = documentassets.source_directory(root / "tavottofile", create=False)
    assert (archive / (panel["origin_source"]["sha256"] + ".opju")).read_bytes() == raw
    edits = [
        {"gid": gid, "prop": prop, "value": value}
        for gid, prop, value in (
            ("axes_0", "xlim", [4, 9]),
            ("axes_0.lines_1", "color", "#985691"),
            ("axes_0.fill_0", "facecolor", "#0088A6"),
            ("axes_0.lines_5", "linewidth", 5.6),
            ("axes_0.legend.texts_3", "text", "OLS fit"),
            ("fig.texts_0", "text", "r = .87"),
        )
    ]
    patches = panel["overrides"] + edits
    hot = _render(client, panel["chart"], patches, file=asset["id"])
    payload = dict(
        id=asset["id"],
        origin_source=panel["origin_source"],
        chart=panel["chart"],
        patches=patches,
        chart_revision=hot["chart_revision"],
    )
    path = "/api/assets/origin-copy"
    bad = client.post(path, json={**payload, "chart_revision": "stale"})
    assert bad.status_code == 409, bad.get_json()
    with monkeypatch.context() as fault:
        fault.setattr(m.pdfbackend, "compare_svg_preview_pixels", lambda *args: False)
        noted = client.post(path, json=payload)
        assert noted.status_code == 201, noted.get_json()
        assert [e["prop"] for e in noted.get_json()["not_saved"]] == ["appearance"]
        Path(noted.get_json()["export_dir"], noted.get_json()["file"]).unlink()
    ok = client.post(path, json=payload)
    assert ok.status_code == 201, ok.get_json()
    output = ok.get_json()
    directory = Path(output["export_dir"])
    assert list(directory.glob("*.opju")) == [directory / output["file"]]
    saved = (directory / output["file"]).read_bytes()
    assert len(saved) == len(raw) and saved != raw and origin.read_bytes() == raw
    _, chart, _, _ = originchart.import_page(saved, panel["chart"]["model"]["engine"])
    model = chart["model"]
    assert model["axes"][0]["xlim"] == [4, 9]
    assert model["series"][1]["style"]["color"] == "#985691"
    assert model["series"][3]["style"]["facecolor"] == "#0088A6"
    assert model["series"][-1]["style"]["linewidth"] == 5.6
    assert model["texts"][0]["text"] == "r = .87"
    assert chart["binding"]["legend"][0]["entries"][-1]["label"] == "OLS fit"
    assert model["dataset"] == panel["chart"]["model"]["dataset"]
    unknown = patches + [{"gid": "fig.texts_0", "prop": "ha", "value": "right"}]
    other = _render(client, panel["chart"], unknown, file=asset["id"])
    noted = client.post(
        path, json={**payload, "patches": unknown, "chart_revision": other["chart_revision"]}
    )
    assert noted.status_code == 201, noted.get_json()
    missed = noted.get_json()["not_saved"]
    assert [(e["gid"], e["prop"], e["wanted"]) for e in missed] == [("fig.texts_0", "ha", "right")]
    assert (directory / noted.get_json()["file"]).read_bytes() == saved


def test_origin_copy_preserves_unedited_column_references(project):

    client, _ = project
    raw = (Path(__file__).parent / "fixtures" / "origin" / "iris.opju").read_bytes()
    fields = {}
    _, _, defaults, _ = originchart.import_page(raw, m._chart_engine_identity(), fields=fields)
    title = dict(gid="axes_0.ylabel", prop="text", value="%(6Y,@LA)")
    prefix = "Species " * 12  # Dynamic text can grow beyond the saved native legend rectangle.
    legend = dict(gid="axes_0.legend.texts_1", prop="text", value=prefix + "%(3,@LA)")
    linked = originwrite.prepare(raw, fields, {}, defaults, defaults + [title, legend])
    source = client.post("/api/assets/import?name=iris.opju", data=linked).get_json()
    panel = source["imported_chart"]
    assert panel["chart"]["model"]["axes"][0]["ylabel"] == "Pooled linear fit"
    assert panel["chart"]["binding"]["legend"][0]["entries"][1]["label"] == prefix + "Virginica"
    edits = panel["overrides"] + [
        dict(title, value="Pooled linear fit"),
        dict(legend, value="Third species"),
        dict(gid="axes_0", prop="grid_x", value=True),
    ]
    hot = _render(client, panel["chart"], edits, file=source["id"])
    response = post_origin_copy(
        client, source["id"], panel, chart=panel["chart"], patches=edits, render=hot
    )
    assert response.status_code == 201, response.get_json()
    artifact = response.get_json()
    saved = read_origin_copy(artifact)
    assert b"%(6Y,@LA)" in saved and b"%(3,@LA)" not in saved
    reopened = client.post("/api/assets/import?name=edited.opju", data=saved).get_json()
    cold = reopened["imported_chart"]
    replay = _render(client, cold["chart"], cold["overrides"], file=reopened["id"])
    assert cold["chart"]["model"]["dataset"] == panel["chart"]["model"]["dataset"]
    assert cold["chart"]["binding"]["legend"][0]["entries"][1]["label"] == "Third species"
    assert replay["svg"] == hot["svg"]


@pytest.mark.parametrize("legacy_note", [True, False])
def test_edited_title_from_an_old_formula_layout_saves_and_replays(
    project, monkeypatch, legacy_note
):

    client, _ = project
    raw = (Path(__file__).parent / "fixtures" / "origin" / "iris.opju").read_bytes()
    fields = {}
    _, _, defaults, _ = originchart.import_page(raw, m._chart_engine_identity(), fields=fields)
    title = dict(gid="axes_0.ylabel", prop="text", value="%(6Y,@LA)")
    raw = originwrite.prepare(raw, fields, {}, defaults, defaults + [title])
    with monkeypatch.context() as mp:
        importer = originchart.import_page
        mp.setattr(
            originchart,
            "import_page",
            lambda *a, **kw: importer(*a, **{**kw, "legacy_text": legacy_note}),
        )
        source = client.post("/api/assets/import?name=old.opju", data=raw).get_json()
    panel = source["imported_chart"]
    chart = panel["chart"]
    assert chart["model"]["axes"][0]["ylabel"] == "Pooled linear fit"
    chart["model"]["axes"][0]["ylabel"] = title["value"]
    for patch, status in (([], 201), ([dict(title, value="Edited fit")], 201)):
        edits = panel["overrides"] + patch
        hot = _render(client, chart, edits, file=source["id"])
        response = post_origin_copy(
            client, source["id"], panel, chart=chart, patches=edits, render=hot
        )
        assert response.status_code == status, response.get_json()
    artifact = response.get_json()
    copy = read_origin_copy(artifact)
    reopened = client.post("/api/assets/import?name=edited.opju", data=copy).get_json()
    cold = reopened["imported_chart"]
    assert cold["chart"]["model"]["axes"][0]["ylabel"] == "Edited fit"
    assert (
        _render(client, cold["chart"], cold["overrides"], file=reopened["id"])["svg"] == hot["svg"]
    )


def test_origin_page_picker_can_run_before_the_chart_interpreter_starts(project, monkeypatch):

    client, root = project
    raw = (Path(__file__).parent / "fixtures" / "origin" / "iris.opju").read_bytes()
    at, _, _ = next(w for w in opju._windows(raw) if w[2] == "Graph1")
    two_pages = raw + raw[at:].replace(b"Graph1", b"Graph2", 1)
    monkeypatch.setattr(
        m, "_chart_engine_identity", lambda: pytest.fail("worker started during page choice")
    )
    resp = client.post("/api/assets/import?name=Two.opju", data=two_pages)
    assert resp.status_code == 422
    assert resp.get_json()["code"] == "origin_page_required"
    assert resp.get_json()["params"] == {"pages": ["Graph1", "Graph2"]}
    assert not (root / "Two.svg").exists()


def test_origin_picker_uses_each_graphs_own_png_and_excludes_workbook_previews(project):
    import hashlib

    client, _ = project
    name = "HeatmapGroup_Preview.opju"
    raw = (Path(__file__).parent / "fixtures" / "origin" / "originlab" / name).read_bytes()
    response = client.post(f"/api/assets/import?name={name}", data=raw)
    assert response.status_code == 422
    params = response.get_json()["params"]
    expected = {
        "Graph1": "0f8ce62a2fca",
        "Graph2": "9cad49c7254f",
        "Graph3": "91883237892e",
        "Graph4": "2457470a6c82",
        "Graph5": "7e5b4b151753",
        "Graph6": "cb25df60c96c",
    }
    assert set(params["pages"]) == expected.keys() == params["previews"].keys()
    for page, (start, end) in params["previews"].items():
        assert hashlib.sha256(raw[start:end]).hexdigest()[:12] == expected[page]

    # An unusable picture must leave its page selectable, along with the other graphs.
    start, _ = params["previews"]["Graph1"]
    oversized = bytearray(raw)
    struct.pack_into(">I", oversized, start + 16, 2**31)
    retried = client.post(f"/api/assets/import?name={name}", data=bytes(oversized)).get_json()
    assert retried["params"]["pages"] == params["pages"]
    assert set(retried["params"]["previews"]) == expected.keys() - {"Graph1"}


def test_unsupported_density_dots_can_show_the_saved_graph_without_creating_a_chart(project):
    import hashlib

    client, root = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/TerDensity.opju").read_bytes()
    # A different coordinate layout still offers the original page preview.
    root_mode = bytes.fromhex("080d04048a02404008")
    assert raw.count(root_mode) == 1
    raw = raw.replace(root_mode, root_mode[:-1] + b"\x09")
    response = client.post("/api/assets/import?name=TerDensity.opju", data=raw)
    assert response.status_code == 422
    body = response.get_json()
    assert body["code"] == "origin_import_unsupported"
    assert body["params"]["page"] == "Graph1"
    start, end = body["params"]["preview"]
    assert hashlib.sha256(raw[start:end]).hexdigest().startswith("54b40cd0dc9df7b9")
    assert not (root / "TerDensity.svg").exists()


def test_point_density_colours_are_refused_with_the_saved_graph(project):
    client, root = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/TerDensity.opju").read_bytes()
    response = client.post("/api/assets/import?name=TerDensity.opju", data=raw)
    assert response.status_code == 422
    body = response.get_json()
    assert body["code"] == "origin_import_unsupported"
    assert body["params"]["detail"] == "Unsupported point density colouring"
    assert body["params"]["preview"]
    assert not (root / "TerDensity.svg").exists()


def test_import_sibling_page_from_its_archived_origin_project(project):
    import hashlib

    client, root = project
    original = (Path(__file__).parent / "fixtures/origin/originlab/3DMap.opju").read_bytes()
    endpoint = "/api/assets/import"
    params = {"name": "World.opju", "page": "Graph1"}
    digest = hashlib.sha256(original).hexdigest()
    ref = {"origin_sha256": digest, **params}
    assert client.post(endpoint, query_string=ref).status_code == 409
    image = client.post(endpoint, query_string={**params, "page": "Image1"}, data=original)
    assert image.status_code == 201, image.get_json()
    surface = client.post(endpoint, query_string=ref)
    assert surface.status_code == 201, surface.get_json()
    panel = surface.get_json()["imported_chart"]
    assert panel["origin_source"] == {"sha256": digest, "page": "Graph1"}
    assert image.get_json()["imported_chart"]["origin_source"] == {
        "sha256": digest,
        "page": "Image1",
    }
    uploaded = client.post(endpoint, query_string=params, data=original)
    assert uploaded.status_code == 200 and uploaded.get_json()["reused"]
    assert uploaded.get_json()["imported_chart"] == panel
    assert surface.get_json()["id"] != image.get_json()["id"]
    thumbnail = f"/api/assets/origin-preview/{digest}"
    graph = client.get(thumbnail, query_string={"page": "Graph1"})
    assert graph.status_code == 200 and graph.mimetype == "image/png"
    assert hashlib.sha256(graph.data).hexdigest().startswith("67759f179bfd")
    for page in (None, "Image1", "Unknown"):
        assert client.get(thumbnail, query_string={"page": page}).status_code == 404
    for query, data in (
        (ref, original),
        ({**ref, "origin_sha256": "../project"}, b""),
        ({**ref, "page": ""}, b""),
    ):
        response = client.post(endpoint, query_string=query, data=data)
        assert (
            response.status_code == 400
            and response.get_json()["code"] == "origin_import_source_invalid"
        )

    other = root.parent / "other-project"
    other.mkdir()
    m.open_project(str(other))
    other_ref = client.post(endpoint, query_string=ref)
    assert other_ref.status_code == 409
    assert other_ref.get_json()["code"] == "origin_import_source_unavailable"
    assert client.get(thumbnail, query_string={"page": "Graph1"}).status_code == 404


@pytest.mark.parametrize(
    ("fixture", "flags", "x_ticks", "y_ticks", "labels", "data"),
    [
        ("originlab/ScaSmoLines.opju", 0x17, False, True, True, True),
        ("originlab/ScaSmoLines.opju", 0x0F, True, False, True, True),
        ("iris.opju", 0x1B, True, True, False, True),
        ("iris.opju", 0x43, False, False, False, True),
        ("iris.opju", 0x1D, True, True, True, False),
    ],
)
def test_native_layer_display_matches_the_viewer_and_preserves_objects(
    project, fixture, flags, x_ticks, y_ticks, labels, data
):

    client, _ = project
    raw = bytearray((Path(__file__).parent / "fixtures/origin" / fixture).read_bytes())
    start = originchart.select_page(raw, None)[0][2][0]
    raw[start + 3] = flags

    def open_page(project_bytes):
        return import_origin_page(client, "Display.opju", bytes(project_bytes))

    file, panel = open_page(raw)
    chart = panel["chart"]
    edits = panel["overrides"]
    if fixture == "iris.opju":
        edits = [*edits, dict(gid="axes_0.lines_5", prop="color", value="#A82354")]
    hot = _render(client, chart, edits, file=file)
    svg = ET.fromstring(hot["svg"])

    def painted(gid):
        group = svg.find(f".//*[@id='{gid}']")
        return group is not None and any(
            el.tag in {NS + "text", NS + "path", NS + "use"} for el in group.iter()
        )

    for dim, expected in (("x", x_ticks), ("y", y_ticks)):
        assert (
            any(
                painted(group.get("id"))
                for group in svg.iter()
                if group.get("id", "").startswith(f"axes_0.{dim}ticklabels_")
            )
            is expected
        )
    assert painted("axes_0.xlabel") is labels
    assert painted("axes_0.legend") is labels
    assert painted("axes_0.lines_0") is data
    if fixture == "originlab/ScaSmoLines.opju":
        # In both Viewer EMFs the centered "x" begins at (3298, 4624) with
        # a 92-unit advance at 600 dpi. Suppressed ticks still reserve space.
        title = svg.find(".//*[@id='axes_0.xlabel']/{*}text")
        assert float(title.get("x")) == pytest.approx((3298 + 46) * 72 / 600, abs=0.15)
        assert float(title.get("y")) == pytest.approx(4624 * 72 / 600, abs=1.5)
    if fixture == "iris.opju":
        assert painted("axes_0.fill_0") is data and painted("axes_0.lines_5") is data
        assert painted("fig.texts_0") is labels
        assert len(chart["binding"]["legend"][0]["entries"]) == 4
        assert len(chart["model"]["series"]) == 7
        if not data:
            legend = svg.find(".//*[@id='axes_0.legend']")
            assert len(legend.findall(".//{*}use")) == 3
            assert any("#a82354" in el.get("style", "").lower() for el in legend.iter())
        saved = post_origin_copy(client, file, panel, chart=chart, patches=edits, render=hot)
        assert saved.status_code == 201, saved.get_json()
        result = saved.get_json()
        candidate = read_origin_copy(result)
        cold_file, cold = open_page(candidate)
        assert candidate[originchart.select_page(candidate, None)[0][2][0] + 3] == flags
        assert cold["chart"]["model"]["dataset"] == chart["model"]["dataset"]
        assert cold["chart"]["model"]["series"][-1]["style"]["color"] == "#A82354"
        view = _render(client, cold["chart"], cold["overrides"], file=cold_file)

        def normalize(s):
            return re.sub(r"tvsrc_[a-f0-9]{12}_", "asset_", s)

        assert normalize(view["svg"]) == normalize(hot["svg"])


def test_multilayer_notes_save_to_their_own_layer_and_replay_at_viewer_positions(project):
    from support.origin_note import with_panel_notes

    client, _ = project
    fixtures = Path(__file__).parent / "fixtures/origin"
    source = with_panel_notes(
        (fixtures / "originlab/XXXYPlanels.opju").read_bytes(),
        (fixtures / "iris.opju").read_bytes(),
    )
    result = client.post("/api/assets/import?name=annotated.opju", data=source)
    assert result.status_code == 201, result.get_json()
    asset = result.get_json()
    panel = asset["imported_chart"]
    chart = panel["chart"]
    left, right = chart["model"]["texts"]
    assert left["text"] == right["text"] == "r = 0.87"
    assert "data_anchor" not in left
    assert right["data_anchor"] == {"axes": chart["model"]["axes"][2]["id"], "x": 7, "y": 0.73}
    edits = [
        *panel["overrides"],
        dict(gid="fig.texts_0", prop="text", value="Left panel"),
        dict(gid="fig.texts_1", prop="text", value="Right panel"),
        dict(gid="fig.texts_1", prop="pos_data", value=[9, 0.89]),
    ]
    hot = _render(client, chart, edits, file=asset["id"])
    result = post_origin_copy(client, asset["id"], panel, chart=chart, patches=edits, render=hot)
    assert result.status_code == 201, result.get_json()
    saved = result.get_json()
    raw = read_origin_copy(saved)
    result = client.post("/api/assets/import?name=reopened.opju", data=raw)
    assert result.status_code == 201, result.get_json()
    asset = result.get_json()
    cold = asset["imported_chart"]
    model = cold["chart"]["model"]
    assert model["dataset"] == chart["model"]["dataset"]
    left, right = model["texts"]
    assert (left["text"], right["text"]) == ("Left panel", "Right panel")
    assert right["data_anchor"] == {"axes": model["axes"][2]["id"], "x": 9, "y": 0.89}
    replay = _render(client, cold["chart"], cold["overrides"], file=asset["id"])
    for gid, native in (("fig.texts_0", [990, 1583]), ("fig.texts_1", [5215, 2572])):
        assert _element(hot, gid)["anchor"] == pytest.approx(_element(replay, gid)["anchor"])
        assert _values(_element(hot, gid))["text"] == _values(_element(replay, gid))["text"]
        text = ET.fromstring(replay["svg"]).find(f".//*[@id='{gid}']/{NS}text")
        # Text baselines in Origin Viewer 10.4's EMF of the saved native copy, in 1/600 inch.
        assert [float(text.get(k)) for k in ("x", "y")] == pytest.approx(
            [v * 72 / 600 for v in native], abs=0.35
        )


def test_named_legend_corner_on_a_later_layer_and_outside_anchor(project):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/XXXYPlanels.opju").read_bytes()
    file, panel = import_origin_page(client, "panels.opju", raw)
    gid = "axes_1.legend"
    edits = [
        *(p for p in panel["overrides"] if (p["gid"], p["prop"]) != (gid, "loc_frac")),
        dict(gid=gid, prop="loc", value="lower left"),
    ]

    def save(patches):
        rendered = _render(client, panel["chart"], patches, file=file)
        return rendered, client.post(
            "/api/assets/origin-copy",
            json=dict(
                id=file,
                chart=panel["chart"],
                patches=patches,
                chart_revision=rendered["chart_revision"],
                origin_source=panel["origin_source"],
            ),
        )

    rendered, saved = save(edits)
    assert saved.status_code == 201, saved.get_json()
    copy_id, cold = import_origin_page(client, "copy.opju", read_origin_copy(saved.get_json()))
    moved = _element(rendered, gid)["bbox"]
    reopened = _render(client, cold["chart"], cold["overrides"], file=copy_id)
    assert _element(reopened, gid)["bbox"] == pytest.approx(moved, abs=1e-9)

    # An outside anchor is not a page point: it stays on the ordinary path.
    _, refused = save([*edits, dict(gid=gid, prop="loc_anchor", value=[1.02, 1.0])])
    assert refused.status_code == 201, refused.get_json()
    result = refused.get_json()
    partial_id, partial = import_origin_page(client, "partial.opju", read_origin_copy(result))
    kept = _render(client, partial["chart"], partial["overrides"], file=partial_id)
    hot = _render(
        client,
        panel["chart"],
        [*edits, dict(gid=gid, prop="loc_anchor", value=[1.02, 1.0])],
        file=file,
    )
    base = _render(client, panel["chart"], panel["overrides"], file=file)
    # A project stores the corner as a point on the page, read back as "custom" with no
    # anchor: the new corner over the original anchor, where the partial copy sits.
    spelled = [(gid, "loc"), (gid, "loc_anchor")]
    stored = _values(_element(kept, gid))
    assert (stored["loc"], stored["loc_anchor"]) == ("custom", None)
    assert assert_saved_or_listed(hot, base, kept, result["not_saved"], spelled) == [
        (gid, "loc", "mismatch"),
        (gid, "loc_anchor", "unsupported"),
    ]
    assert _element(kept, gid)["bbox"] == pytest.approx(moved, abs=1e-9)
