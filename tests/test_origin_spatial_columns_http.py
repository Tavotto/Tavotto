"""Origin HTTP tests for three-dimensional bars, depth scales and projected faces."""

from __future__ import annotations

import copy
import struct
import xml.etree.ElementTree as ET
from functools import partial
from pathlib import Path

import pytest

from support.origin_http import (
    import_origin_page,
    noted_origin_copy,
    post_origin_binding,
    post_origin_copy,
    read_origin_copy,
    worksheet_tsv,
)
from tavotto import app as m
from tavotto.engine import chartmodel, opju, originchart, originspatial, originwrite
from test_chart_native_api import (
    NS,
    NUMBER,
    _element,
    _preview_on_white,
    _render,
    _values,
    project as _native_project,
)

project = _native_project


@pytest.mark.parametrize(("page", "book"), [("Graph1", "Book1"), ("Graph2", "Book2")])
def test_spatial_bar_planes_preserve_rows_shared_width_and_native_projection(project, page, book):
    import json

    import numpy as np

    client, _ = project
    fixtures = Path(__file__).parent / "fixtures/origin/originlab"
    original = (fixtures / "3DBar2Plane.opju").read_bytes()
    oracle = json.loads((fixtures / "bar-planes-viewer.json").read_text(encoding="utf-8"))

    def upload(name, blob, selected=page):
        response = client.post(f"/api/assets/import?name={name}.opju&page={selected}", data=blob)
        assert response.status_code == 201, response.get_json()
        result = response.get_json()
        return result["id"], result["imported_chart"]

    grid_oracle = json.loads((fixtures / "bar-grids-viewer.json").read_text(encoding="utf-8"))

    def assert_native(result, case):
        doc = ET.fromstring(result["svg"])
        _, _, w, h = map(float, doc.get("viewBox").split())
        grid = doc.find(".//*[@id='axes_0.artists_0-major-grid']")
        legend = doc.find(".//*[@id='axes_0.legend']")
        frame, first, second = legend.findall(f".//{NS}path")
        captions = [t.text for t in legend.findall(f".//{NS}text")]
        if case == "original":
            # The saved page thumbnails show both keys over the white brush.
            # Bounds in the 1726 × 1322 Viewer Copy Page with the brush cleared.
            for path, ink, bounds in (
                (frame, "#ffffff", [1353, 79, 1525, 208]),
                (first, "#f14040", [1361, 87, 1470, 140]),
                (second, "#1a6fdf", [1361, 148, 1470, 201]),
            ):
                assert f"fill: {ink}" in path.get("style")
                xy = np.array(NUMBER.findall(path.get("d")), dtype=float).reshape(-1, 2)
                xy *= [1726 / w, 1322 / h]
                if path is not frame:
                    # Top and bottom from Origin 2027's Arial export (1600 wide).
                    top, bottom = (84.5, 128.5) if ink == "#f14040" else (140.5, 184.5)
                    bounds = [bounds[0], top * 1726 / 1600, bounds[2], bottom * 1726 / 1600]
                assert np.r_[xy.min(axis=0), xy.max(axis=0)] == pytest.approx(bounds, abs=2.2)
            assert captions == ["B", "C"]
        else:
            assert "fill: none" in frame.get("style") and "stroke: #794528" in frame.get("style")
            assert "fill: #428044" in first.get("style")
            assert captions == ["Measured", "Control"]
        paths = grid.findall(f".//{NS}path")
        assert len(paths) == 36
        segments = np.array(
            [np.array(NUMBER.findall(path.get("d")), dtype=float).reshape(2, 2) for path in paths]
        )
        recorded = np.array(grid_oracle["original" if case == "original" else "rotated"]) * [w, h]

        # Compare on paper. At 75 degrees two ends extend above the physical page.
        def on_page(lines):
            out = lines.copy()
            for line in out:
                for i in range(2):
                    if line[i, 1] < 0:
                        start, end = line[i], line[1 - i]
                        line[i] = start - start[1] * (end - start) / (end[1] - start[1])
            return out

        actual, expected = on_page(segments), on_page(recorded)
        distances = np.minimum(
            *[
                np.linalg.norm(actual[:, None] - ends[None, :], axis=-1).max(axis=-1)
                for ends in (expected, expected[:, ::-1])
            ]
        )
        assert sorted(distances.argmin(axis=0)) == list(range(36))
        assert distances.min(axis=0).max() < 0.65
        for i, series in enumerate(oracle[case]):
            assert len(series) == 32
            for j, corners in enumerate(series):
                path = doc.find(f".//*[@id='axes_0.barseries_{i}.bar_{j}']/{NS}path")
                xy = np.array(NUMBER.findall(path.get("d")), dtype=float).reshape(4, 2)
                error = np.linalg.norm(xy - np.array(corners) * [w, h], axis=1)
                assert error.max() < 0.6, (i, j, error)
                if case == "edited":
                    assert ("#428044" if i == 0 else "#1a6fdf") in path.get("style")
                    assert "stroke: #992255" in path.get("style")

    file, panel = upload("source", original)
    chart, edits = panel["chart"], panel["overrides"]
    model = chart["model"]
    assert [(s["x"], s["y"], s["bar_plane"]["axes"]) for s in model["series"]] == [
        (book + "_A", book + "_B", "xy"),
        (book + "_A", book + "_C", "xz"),
    ]
    entries = chart["binding"]["legend"][0]["entries"]
    assert [(e["series"], e["worksheet_label"]["column"]) for e in entries] == [
        (s["id"], s["y"]) for s in model["series"]
    ]
    assert [t["text"] for t in model["axes"][0]["spatial_titles"]] == ["A", "B", "C"]
    assert model["axes"][0]["spatial_major_grid"] == dict(
        visible=True, color="#C0C0C0", linewidth=0.5, linestyle="-"
    )
    assert_native(_render(client, chart, edits, file=file), "original")
    model.setdefault("column_metadata", {})[book + "_B"] = {"comment": "Measured"}
    columns = model["dataset"]["columns"]
    for key, row, value in (("A", 6, 7.5), ("B", 5, 1.5), ("C", 19, 0.2)):
        columns[f"{book}_{key}"][row] = value
    model["data_digest"] = chartmodel.digest_of(model["dataset"])
    patches = [
        *edits,
        dict(gid="axes_0.barseries_0", prop="facecolor", value="#428044"),
        dict(gid="axes_0.legend", prop="fontsize", value=18),
        dict(gid="axes_0.legend", prop="loc_frac", value=[0.55, 0.28]),
        dict(gid="axes_0.legend", prop="facecolor", value="none"),
        dict(gid="axes_0.legend", prop="edgecolor", value="#794528"),
        dict(gid="axes_0.legend", prop="frame_linewidth", value=1.5),
        dict(gid="axes_0.legend.texts_1", prop="text", value="Control"),
        dict(gid="axes_0", prop="grid_color", value="#714293"),
        dict(gid="axes_0", prop="grid_linewidth", value=1.5),
        dict(gid="axes_0", prop="grid_linestyle", value="-."),
        dict(gid="axes_0", prop="azim", value=75),
        dict(gid="axes_0.barseries_1", prop="bar_width", value=0.25),
        dict(gid="axes_0.barseries_1", prop="edgecolor", value="#992255"),
        dict(gid="axes_0.texts_0", prop="text", value="Bar position"),
        dict(gid="axes_0.texts_1", prop="text", value="Response"),
    ]
    hot = _render(client, chart, patches, file=file)
    assert_native(hot, "edited")
    response = post_origin_copy(client, file, panel, chart=chart, patches=patches, render=hot)
    assert response.status_code == 201, response.get_json()
    receipt = response.get_json()
    copy = read_origin_copy(receipt)
    new_file, cold = upload("copy", copy)
    assert cold["chart"]["model"]["dataset"] == model["dataset"]
    assert cold["chart"]["model"]["axes"][0]["spatial_major_grid"] == dict(
        visible=True, color="#714293", linewidth=1.5, linestyle="-."
    )
    titles = cold["chart"]["model"]["axes"][0]["spatial_titles"]
    assert [t["text"] for t in titles] == ["Bar position", "Response", "C"]
    live, literal = cold["chart"]["binding"]["legend"][0]["entries"]
    assert live == entries[0]
    assert literal == {"series": "plot2", "index": 1, "label": "Control"}
    assert_native(_render(client, cold["chart"], cold["overrides"], file=new_file), "edited")
    sibling = "Graph2" if page == "Graph1" else "Graph1"
    sibling_file, sibling_panel = upload("sibling", copy, selected=sibling)
    assert_native(
        _render(client, sibling_panel["chart"], sibling_panel["overrides"], file=sibling_file),
        "original",
    )
    assert m._origin_archive(panel["origin_source"]["sha256"]).read_bytes() == original


def test_archived_spatial_grid_preview_and_shared_native_switch(project, monkeypatch):

    client, root = project
    source = (Path(__file__).parent / "fixtures/origin/originlab/3DBar2Plane.opju").read_bytes()
    reader = originchart.import_selected_page

    def previous_reader(*args, **kwargs):
        return reader(*args, **{**kwargs, "native_spatial_grid": False})

    with monkeypatch.context() as mp:
        mp.setattr(originchart, "import_selected_page", previous_reader)
        upload = client.post("/api/assets/import?name=archive.opju&page=Graph1", data=source)
    assert upload.status_code == 201
    asset = upload.get_json()
    panel = asset["imported_chart"]
    chart = panel["chart"]
    original_path = root / asset["id"]
    original_sha = panel["origin_source"]["sha256"]
    original_asset = original_path.read_bytes()
    patches = [*panel["overrides"], dict(gid="axes_0", prop="azim", value=75)]

    def save():
        hot = _render(client, chart, patches, file=asset["id"])
        response = post_origin_copy(
            client, asset["id"], panel, chart=chart, patches=patches, render=hot
        )
        return hot, response

    _, response = save()
    assert response.status_code == 409, response.get_json()
    error = response.get_json()
    assert error["code"] == "origin_copy_axis_layout", error
    axis = chart["model"]["axes"][0]
    assert error["params"]["axes"][axis["id"]] == {
        "spatial_major_grid": dict(visible=True, color="#C0C0C0", linewidth=0.5, linestyle="-")
    }
    axis.update(error["params"]["axes"][axis["id"]])
    for visible in (False, True):
        patches = [
            *panel["overrides"],
            dict(gid="axes_0", prop="azim", value=75),
            dict(gid="axes_0", prop="grid_visible", value=visible),
        ]
        hot, response = save()
        assert response.status_code == 201, response.get_json()
        grid = ET.fromstring(hot["svg"]).find(".//*[@id='axes_0.artists_0-major-grid']")
        assert (grid is not None) == visible
        receipt = response.get_json()
        copy = read_origin_copy(receipt)
        cold = client.post("/api/assets/import?name=reopened.opju&page=Graph1", data=copy)
        assert cold.status_code == 201
        asset = cold.get_json()
        panel = asset["imported_chart"]
        chart = panel["chart"]
        assert chart["model"]["axes"][0]["spatial_major_grid"]["visible"] == visible
    patches = list(panel["overrides"])
    patches.append(dict(gid="axes_0", prop="grid_alpha", value=0))
    hot, response = save()
    axis_fields = next(
        el["editable"] for el in hot["manifest"]["elements"] if el["gid"] == "axes_0"
    )
    assert next(f["value"] for f in axis_fields if f["prop"] == "grid_alpha") == 0
    noted_origin_copy(response, ("axes_0", "grid_alpha", "unsupported"))
    assert original_path.read_bytes() == original_asset
    assert m._origin_archive(original_sha).read_bytes() == source


@pytest.mark.parametrize(
    ("filename", "member", "initial", "shape", "native_code"),
    [
        ("GL3DFloatBar", 0, "box", "cone", 4),
        ("2ZsXYZBars", 1, "box", "partial_pyramid", 3),
        ("3DConLine", 2, "cone", "pyramid", 2),
    ],
)
def test_spatial_column_shape_edits_the_native_group_owner(
    project, filename, member, initial, shape, native_code
):

    client, _ = project
    fixture = Path(__file__).parent / "fixtures" / "origin" / "originlab" / (filename + ".opju")
    original = fixture.read_bytes()

    def upload(raw, name):
        return import_origin_page(client, name + ".opju", raw)

    def bar_shapes(rendered):
        return {
            el["gid"]: next(f["value"] for f in el["editable"] if f["prop"] == "bar_shape")
            for el in rendered["manifest"]["elements"]
            if el["role"] == "bar_series"
        }

    def native_shapes(blob):
        _, _, (start,), stop = opju.read_graphs(blob)[0][0]
        return [record[434] for record, _, _ in opju.plot_headers(blob, start, stop)]

    fid, imported = upload(original, filename)
    edits = imported["overrides"]
    before = _render(client, imported["chart"], edits, file=fid)
    before_shapes = bar_shapes(before)
    assert list(before_shapes.values()) == [initial] * (member + 1)
    edits = [*edits, {"gid": list(before_shapes)[member], "prop": "bar_shape", "value": shape}]
    hot = _render(client, imported["chart"], edits, file=fid)
    assert bar_shapes(hot) == dict.fromkeys(before_shapes, shape)
    saved = post_origin_copy(
        client, fid, imported, chart=imported["chart"], patches=edits, render=hot
    )
    assert saved.status_code == 201, saved.get_json()
    receipt = saved.get_json()
    candidate = read_origin_copy(receipt)
    # The Viewer ignores a follower's cached shape; both groups take it from their leader.
    assert native_shapes(candidate) == [native_code, *native_shapes(original)[1:]]
    cold_id, cold = upload(candidate, "reopened")
    assert cold["chart"]["model"]["dataset"] == imported["chart"]["model"]["dataset"]
    assert bar_shapes(
        _render(client, cold["chart"], cold["overrides"], file=cold_id)
    ) == bar_shapes(hot)
    assert fixture.read_bytes() == original


def test_floating_xyz_bars_match_viewer_after_shared_edits_and_native_copy(project):
    import json

    import numpy as np

    client, _ = project
    fixtures = Path(__file__).parent / "fixtures/origin/originlab"
    source = (fixtures / "GL3DFloatBar.opju").read_bytes()
    oracle = json.loads((fixtures / "floating-xyz-viewer.json").read_text(encoding="utf-8"))

    def upload(blob, name):
        response = client.post(f"/api/assets/import?name={name}.opju&page=Graph1", data=blob)
        assert response.status_code == 201, response.get_json()
        out = response.get_json()
        return out["id"], out["imported_chart"]

    def check_faces(rendered, case):
        svg = ET.fromstring(rendered["svg"])
        _, _, width, height = map(float, svg.get("viewBox").split())
        for row, expected in enumerate(oracle[case]):
            group = svg.find(f".//*[@id='axes_0.barseries_0.bar_{row}']")
            paths = group.findall(f".//{NS}path")
            assert len(paths) == len(expected)
            for path, face in zip(paths, expected, strict=True):
                points = np.array(NUMBER.findall(path.get("d")), dtype=float).reshape(-1, 2)[:4]
                measured = np.array(face["points"]) * [width, height]
                distances = np.linalg.norm(points[:, None] - measured, axis=-1)
                assert max(distances.min(axis=0).max(), distances.min(axis=1).max()) < 0.55
                if case == "Source":
                    ink = bytes(face["sample"]).hex()
                    assert "#" + ink in path.get("style")
        series = next(el for el in rendered["manifest"]["elements"] if el["role"] == "bar_series")
        assert series["data_fingerprint"]["parts"]["bars"]["shape"] == [4, 4]

    gid = "axes_0.barseries_0"
    for case in ("Source", "Layout", "OneRow", "Endpoints", "Width", "Style", "Axes"):
        file, panel = upload(source, case)
        chart = panel["chart"]
        model = chart["model"]
        shown = list(panel["overrides"])
        (series,) = model["series"]
        assert [
            series["x"],
            series["bar_volume"]["y_column"],
            series["baseline_column"],
            series["y"],
        ] == ["Book1_A", "Book1_B", "Book1_C", "Book1_D"]
        assert [title["text"] for title in model["axes"][0]["spatial_titles"]] == ["A", "B", "C"]
        assert chart["binding"]["legend"][0]["frame_over_keys"] is True
        assert chart["binding"]["legend"][0]["entries"] == [
            dict(index=0, label="D", series="plot2")
        ]
        if case in ("Layout", "OneRow", "Endpoints"):
            cols = model["dataset"]["columns"]
            if case == "OneRow":
                cols["Book1_A"][1] = 1.5
            elif case == "Layout":
                cols["Book1_A"][2:] = [1.5, 1.5]
                cols["Book1_B"][1::2] = [1.625, 1.625]
            else:
                cols["Book1_C"][:2] = [15, 19]
                cols["Book1_D"][1:3] = [16, 12]
            model["data_digest"] = chartmodel.digest_of(model["dataset"])
        if case == "Width":
            shown += [dict(gid=gid, prop="bar_width", value=0.8)]
        if case == "Style":
            shown += [dict(gid=gid, prop="facecolor", value="#357943")]
            shown += [
                dict(gid="axes_0", prop=k, value=v)
                for k, v in dict(azim=55, elev=25, roll=15).items()
            ]
        if case == "Axes":
            shown += [
                dict(gid="axes_0", prop="grid_color", value="#289546"),
                dict(gid="axes_0", prop="grid_linewidth", value=1.25),
                dict(gid="axes_0.texts_0", prop="text", value="Position A"),
                dict(gid="axes_0.texts_2", prop="text", value="Interval C-D"),
            ]
        hot = _render(client, chart, shown, file=file)
        check_faces(hot, case)
        response = post_origin_copy(client, file, panel, chart=chart, patches=shown, render=hot)
        assert response.status_code == 201, response.get_json()
        receipt = response.get_json()
        blob = read_origin_copy(receipt)
        if case == "Source":
            assert blob == source
        cold_file, cold = upload(blob, case + "-reopened")
        assert cold["chart"]["model"]["dataset"] == model["dataset"]
        if case == "Axes":
            (axis,) = cold["chart"]["model"]["axes"]
            assert [title["text"] for title in axis["spatial_titles"]] == [
                "Position A",
                "B",
                "Interval C-D",
            ]
            assert axis["spatial_major_grid"]["color"].lower() == "#289546"
        reopened = _render(client, cold["chart"], cold["overrides"], file=cold_file)
        check_faces(reopened, case)
        assert hot["svg"] == reopened["svg"]

    # A scattered edit can be previewed in Tavotto. Refuse a native copy if its
    # automatic footprint cannot be reconstructed from the saved coordinates.
    file, panel = upload(source, "scattered")
    chart = panel["chart"]
    chart["model"]["dataset"]["columns"]["Book1_A"][0] = 1.125
    chart["model"]["data_digest"] = chartmodel.digest_of(chart["model"]["dataset"])
    shown = panel["overrides"]
    hot = _render(client, chart, shown, file=file)
    response = post_origin_copy(client, file, panel, chart=chart, patches=shown, render=hot)
    noted_origin_copy(response, ("Book1_A", "cells", "unsupported"))


@pytest.mark.parametrize("old_panel", [False, True])
def test_paired_column_legend_keeps_native_ink_and_free_corner(project, monkeypatch, old_panel):
    from dataclasses import replace

    client, root = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/2ZsXYZBars.opju").read_bytes()
    gid = "axes_0.legend"
    importer = originchart.import_selected_page

    def cached_keys(*args, **kw):
        source, chart, patches, omissions = importer(*args, **kw)
        layout = kw["layout"]
        box = layout["legend"]
        layout["legend"] = replace(
            box, anchor_corner=None, font_relative_keys=False, bottom_left_drag=False
        )
        leg = chart["binding"]["legend"][0]
        for key in ("anchor", "handle_height", "row_padding", "frame_over_keys"):
            del leg[key]
        patches = [
            p
            for p in patches
            if not p["gid"].startswith(gid) or p["prop"] in ("fontsize", "frameon")
        ]
        for prop in ("borderpad", "labelspacing", "handletextpad"):
            patches.append(dict(gid=gid, prop=prop, value=0.0))
        patches.append(
            dict(
                gid=gid,
                prop="loc_frac",
                value=[box.left / box.page_width, box.bottom / box.page_height],
            )
        )
        return source, chart, patches, omissions

    def upload(blob, name):
        result = client.post(f"/api/assets/import?name={name}.opju", data=blob)
        assert result.status_code == 201, result.get_json()
        return result.get_json()

    with monkeypatch.context() as mp:
        if old_panel:
            mp.setattr(originchart, "import_selected_page", cached_keys)
        asset = upload(raw, "Paired")
    panel = asset["imported_chart"]
    chart = panel["chart"]
    patches = list(panel["overrides"])

    def save():
        hot = _render(client, chart, patches, file=asset["id"])
        return post_origin_copy(
            client, asset["id"], panel, chart=chart, patches=patches, render=hot
        ), hot

    if old_panel:
        # A real edit to the old panel must survive the layout preview.
        patches.append(dict(gid=gid + ".texts_0", prop="text", value="Control"))
        preview, _ = save()
        assert preview.status_code == 409, preview.get_json()
        assert preview.get_json()["code"] == "origin_copy_legend_layout"
        assert not list(root.rglob("*-edited.opju"))
        params = preview.get_json()["params"]
        chart["binding"]["legend"][0].update(params["sample_layouts"]["main"])
        patches.extend(params["patches"])
    else:
        hot = _render(client, chart, patches, file=asset["id"])
        elf = ET.fromstring(hot["svg"]).find(f".//*[@id='{gid}']")
        keys = [p for p in elf.findall(f".//{NS}path") if "stroke-width: 0.5" in p.get("style", "")]
        assert dict(gid=gid, prop="frameon", value=False) in patches
        # Bounds of the solid fill from the Viewer Copy Page at 1726 × 1322.
        # Top and bottom from Origin 2027's Arial export (1600 wide).
        for key, (top, bottom) in zip(keys, ((70.5, 105.5), (126.5, 161.5)), strict=True):
            coords = [float(v) for v in NUMBER.findall(key.get("d"))]
            xs, ys = coords[::2], coords[1::2]
            xscale, yscale = 1726 / 771.84, 1322 / 590.76
            assert [
                min(xs) * xscale,
                min(ys) * yscale,
                max(xs) * xscale,
                max(ys) * yscale,
            ] == pytest.approx([1276, top * 1726 / 1600, 1362, bottom * 1726 / 1600], abs=2.5)
    for i, (fontsize, point) in enumerate(
        ((16, [0.68, 0.21]), (24, [0.68, 0.21]), (24, [0.52, 0.35]))
    ):
        patches.extend(
            [
                dict(gid=gid, prop="fontsize", value=fontsize),
                dict(gid=gid, prop="loc_frac", value=point),
                dict(gid=gid, prop="frameon", value=True),
                dict(gid=gid, prop="edgecolor", value="#794528"),
                dict(gid=gid, prop="facecolor", value="none" if i else "#feeed1"),
                dict(gid=gid, prop="frame_linewidth", value=1.5),
                dict(gid=gid + ".texts_1", prop="text", value="Treated"),
            ]
        )
        response, drawn = save()
        body = ET.fromstring(drawn["svg"]).find(f".//*[@id='{gid}']")
        if i == 0:
            # Origin 2027 draws the keys above a painted legend fill.
            parts = [ET.tostring(e).decode().lower() for e in body]
            fill = next(n for n, part in enumerate(parts) if "#feeed1" in part)
            keys = [n for n, part in enumerate(parts) if "#1a6fdf" in part or "#cadcf8" in part]
            assert keys and min(keys) > fill
        else:
            assert sum("#1a6fdf" in p.get("style", "") for p in body.findall(f".//{NS}path")) == 1
            assert not any("#feeed1" in p.get("style", "") for p in body.findall(f".//{NS}path"))
        assert response.status_code == 201, response.get_json()
        receipt = response.get_json()
        blob = read_origin_copy(receipt)
        asset = upload(blob, f"Copy{i}")
        panel = asset["imported_chart"]
        chart, patches = panel["chart"], list(panel["overrides"])
        legend = chart["binding"]["legend"][0]
        assert legend["anchor"] == "lower left"
        assert [e["label"] for e in legend["entries"]] == [
            "Control" if old_panel else "Male-HI",
            "Treated",
        ]
        reopened = _element(_render(client, chart, patches, file=asset["id"]), gid)
        assert reopened["anchor"] == pytest.approx(point, abs=1e-10)
        assert _values(reopened)["loc"] == "custom"


def _verify_xyz_faces(render, reference_faces, *, rows_per_series=9):
    import numpy as np

    root = ET.fromstring(render["svg"])
    _, _, width, height = map(float, root.get("viewBox").split())
    for row, faces in enumerate(reference_faces):
        gid = f"axes_0.barseries_{row // rows_per_series}.bar_{row % rows_per_series}"
        group = root.find(f".//*[@id='{gid}']")
        for path, expected in zip(group.findall(f".//{NS}path"), faces, strict=True):
            points = np.asarray(NUMBER.findall(path.get("d")), dtype=float).reshape(-1, 2)[:4]
            reference = np.array(expected) * [width, height]
            distances = np.linalg.norm(points[:, None] - reference, axis=-1)
            assert max(distances.min(axis=0).max(), distances.min(axis=1).max()) < 0.55


def test_manual_binning_matrix_reopens_with_viewer_geometry_and_source_observations(project):
    import gzip
    import json

    import numpy as np

    from tavotto.engine import chartbind

    client, _ = project
    fixture = Path(__file__).parent / "fixtures/origin/originlab"
    ref = json.loads(gzip.decompress((fixture / "matrix-bars-viewer.json.gz").read_bytes()))

    upload = partial(import_origin_page, client, "matrix.opju")

    raw = (fixture / "3DHistogram.opju").read_bytes()
    file, panel = upload(raw)
    chart = panel["chart"]
    model = chart["model"]
    (sr,) = model["series"]
    name = sr["y"]
    grid = sr["bar_volume"]["cell_grid"]
    cols = model["dataset"]["columns"]
    assert grid["shape"] == [15, 20] and grid["extent"] == [810, 1210, 125, 275]
    assert grid["manual_bins"] == {
        "x": dict(column="Book1_A", start=800, step=20),
        "y": dict(column="Book1_B", start=120, step=10),
    }
    counts, _, _ = np.histogram2d(
        cols["Book1_B"], cols["Book1_A"], bins=(np.arange(120, 271, 10), np.arange(800, 1201, 20))
    )
    assert counts.ravel().tolist() == cols[name] and counts.sum() == 1000

    def verify(render, rows):
        _verify_xyz_faces(render, [row["faces"] for row in rows], rows_per_series=300)
        root = ET.fromstring(render["svg"])
        for i, row in enumerate(rows):
            paths = root.find(f".//*[@id='axes_0.barseries_0.bar_{i}']").findall(f".//{NS}path")
            full_color = "#" + bytes(row["color"]).hex()
            assert full_color in paths[1].get("style")

    original = _render(client, chart, panel["overrides"], file=file)
    verify(original, ref["source"])
    rows = [[str(int(v)) for v in row] for row in counts]
    rows[1][3] = "24"
    raw_table = "Book1_A\tBook1_B\n" + "\n".join(
        f"{838 if i == 0 else a}\t{b}"
        for i, (a, b) in enumerate(zip(cols["Book1_A"], cols["Book1_B"], strict=True))
    )
    nodes = [{"id": e["node"]} for e in chart["binding"]["entries"]]
    chart = chartbind.edit_bound_data(
        chart,
        model["scene_digest"],
        nodes,
        dataset_text=raw_table,
        grid_id=name,
        grid_text="\n".join("\t".join(row) for row in rows),
    )
    hot = _render(client, chart, panel["overrides"], file=file)
    ref["source"][23] = ref["cell23"]
    verify(hot, ref["source"])
    patches = [
        *panel["overrides"],
        dict(gid="axes_0.barseries_0", prop="bar_width", value=10),
        dict(gid="axes_0.barseries_0", prop="edgecolor", value="#225577"),
    ]
    hot = _render(client, chart, patches, file=file)
    verify(hot, ref["narrow"])
    saved = post_origin_copy(client, file, panel, chart=chart, patches=patches, render=hot)
    assert saved.status_code == 201, saved.get_json()
    result = saved.get_json()
    other, reopened = upload(read_origin_copy(result))
    assert reopened["chart"]["model"]["dataset"] == chart["model"]["dataset"]
    assert reopened["chart"]["model"]["series"][0]["bar_volume"]["cell_grid"] == grid
    verify(_render(client, reopened["chart"], reopened["overrides"], file=other), ref["narrow"])
    # Independently shrink only the native Y span. X width stays at its source value.
    ((_, _, [start], stop),) = opju.read_graphs(raw)[0]
    _, begin, _ = next(opju.plot_headers(raw, start, stop))
    frames = {}
    originwrite.replace_header_fields(
        raw,
        frames,
        originwrite.record_frame(raw, begin),
        [(opju.COLUMN_HALF_WIDTH + 2, struct.pack("<H", 10000), struct.pack("<H", 2500))],
    )
    shallow, sh_panel = upload(originwrite._assemble(raw, frames))
    assert (
        sh_panel["chart"]["model"]["series"][0]["bar_volume"]["cell_grid"]["depth_fraction"] == 0.25
    )
    _verify_xyz_faces(
        _render(client, sh_panel["chart"], sh_panel["overrides"], file=shallow),
        [ref["shallow_first"]],
        rows_per_series=300,
    )
    with pytest.raises(chartbind.BindError, match="dimensions"):
        chartbind.edit_bound_data(
            chart, model["scene_digest"], nodes, grid_id=name, grid_text="1\t2\n3\t4"
        )


def test_grouped_xyz_cuboids_keep_two_depth_scales_in_the_shared_editor(project):
    import json

    client, _ = project
    fixtures = Path(__file__).parent / "fixtures/origin/originlab"
    source = (fixtures / "2ZsXYZBars.opju").read_bytes()
    oracle = json.loads((fixtures / "double-z-bars-viewer.json").read_text(encoding="utf-8"))

    def upload(blob, name):
        return import_origin_page(client, f"{name}.opju", blob)

    file, panel = upload(source, "Double")
    chart = panel["chart"]
    model = chart["model"]
    (axes,) = model["axes"]
    primary, secondary = model["series"]
    assert axes["category_column"] == primary["x"] == secondary["x"] == "Book1_A"
    assert (
        axes["y_category_column"]
        == primary["bar_volume"]["y_column"]
        == secondary["bar_volume"]["y_column"]
        == "Book1_B"
    )
    scale = axes["depth_projection"]
    assert scale["limits"] == [20, 145] and scale["step"] == 20
    assert scale["secondary_z"]["limits"] == [2000, 14000] and scale["secondary_z"]["step"] == 2000
    assert primary["y"] == "Book1_C" and secondary["y"] == "Book1_D"
    assert (
        "depth_axis" not in primary["bar_volume"]
        and secondary["bar_volume"]["depth_axis"] == "secondary"
    )
    assert secondary["bar_volume"]["width_source"] == primary["id"]
    assert [(t["column"], t["text"]) for t in axes["spatial_titles"] if t["visible"]] == [
        ("Book1_C", "Male"),
        ("Book1_D", "Female"),
    ]
    assert [e["label"] for e in chart["binding"]["legend"][0]["entries"]] == [
        "Male-HI",
        "Female-DP",
    ]
    displayed = panel["overrides"]
    _verify_xyz_faces(_render(client, chart, displayed, file=file), oracle["Source"])
    style = [
        *displayed,
        dict(gid="axes_0.barseries_0", prop="facecolor", value="#357943"),
        dict(gid="axes_0.barseries_1", prop="facecolor", value="#a1346b"),
        *(
            dict(gid="axes_0", prop=k, value=v)
            for k, v in dict(azim=-115, elev=25, roll=20).items()
        ),
    ]
    _verify_xyz_faces(_render(client, chart, style, file=file), oracle["Style"])
    cols = model["dataset"]["columns"]
    cols["Book1_A"][3:6] = ["Chile"] * 3
    cols["Book1_C"][8] = 75
    cols["Book1_D"][0] = 11000
    model["data_digest"] = chartmodel.digest_of(model["dataset"])
    changes = [
        *style,
        dict(gid="axes_0.barseries_1", prop="bar_width", value=0.375),
        dict(gid="axes_0.barseries_1", prop="edgecolor", value="#006600"),
    ]
    hot = _render(client, chart, changes, file=file)
    response = post_origin_copy(client, file, panel, chart=chart, patches=changes, render=hot)
    assert response.status_code == 201, response.get_json()
    receipt = response.get_json()
    blob = read_origin_copy(receipt)
    cold_file, cold = upload(blob, "Reopened")
    reopened = cold["chart"]["model"]
    assert reopened["dataset"] == model["dataset"]
    left, right = reopened["series"]
    assert left["bar_volume"]["width_fraction"] == 0.75
    assert (
        left["style"]["edgecolor"].lower() == "#006600"
        and right["style_sources"]["edgecolor"] == left["id"]
    )
    assert [s["style"]["facecolor"].lower() for s in (left, right)] == ["#357943", "#a1346b"]
    assert reopened["axes"][0]["depth_projection"]["secondary_z"] == scale["secondary_z"]
    redraw = _render(client, cold["chart"], cold["overrides"], file=cold_file)
    for result in (hot, redraw):
        assert len([e for e in result["manifest"]["elements"] if e["role"] == "bar_series"]) == 2

    # A second revision starts from the saved native file. Switching one title
    # to literal text must preserve the other title's worksheet comment binding.
    title_gid = "axes_0.texts_3"
    title = next(e for e in redraw["manifest"]["elements"] if e["gid"] == title_gid)
    x, y = title["anchor"]
    target = [x + 0.018, y - 0.025]
    updated = [
        *cold["overrides"],
        dict(gid=title_gid, prop="text", value="Second group"),
        dict(gid=title_gid, prop="rotation", value=30),
        dict(gid=title_gid, prop="pos_frac", value=target),
    ]
    second_hot = _render(client, cold["chart"], updated, file=cold_file)
    answer = post_origin_copy(
        client, cold_file, cold, chart=cold["chart"], patches=updated, render=second_hot
    )
    assert answer.status_code == 201, answer.get_json()
    second = answer.get_json()
    again_file, again = upload(read_origin_copy(second), "Twice")
    printed = _render(client, again["chart"], again["overrides"], file=again_file)
    restored = next(e for e in printed["manifest"]["elements"] if e["gid"] == title_gid)
    assert restored["anchor"] == pytest.approx(target, abs=1e-6)
    (axes,) = again["chart"]["model"]["axes"]
    ztitles = [t for t in axes["spatial_titles"] if t["axis"] == "z"]
    assert [(t["text"], t.get("column")) for t in ztitles] == [
        ("Male", "Book1_C"),
        ("Second group", None),
    ]
    assert again["chart"]["model"]["dataset"] == reopened["dataset"]


def test_origin_archived_floor_preview_preserves_edits_and_unlocks_column_names(
    project, monkeypatch
):

    client, root = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/3DConLine.opju").read_bytes()
    reader = originchart.import_selected_page
    with monkeypatch.context() as mp:
        mp.setattr(
            originchart,
            "import_selected_page",
            lambda *args, **kw: reader(*args, **{**kw, "native_floor_axes": False}),
        )
        uploaded = client.post("/api/assets/import?name=Archived.opju", data=raw)
    assert uploaded.status_code == 201
    asset = uploaded.get_json()
    panel = asset["imported_chart"]
    chart = panel["chart"]
    patches = [*panel["overrides"], dict(gid="axes_0.lines_0", prop="linewidth", value=1.5)]
    archived_svg = (root / asset["id"]).read_bytes()

    def save():
        hot = _render(client, chart, patches, file=asset["id"])
        return post_origin_copy(
            client, asset["id"], panel, chart=chart, patches=patches, render=hot
        )

    proposed = save()
    assert proposed.status_code == 409, proposed.get_json()
    body = proposed.get_json()
    assert body["code"] == "origin_copy_axis_layout"
    delta = body["params"]["floor_layout"]
    for axis in chart["model"]["axes"]:
        add = delta["axes"][axis["id"]].copy()
        axis["depth_projection"]["camera"].update(add.pop("camera"))
        axis.update(add)
    for legend in chart["binding"]["legend"]:
        for entry, link in zip(legend["entries"], delta["labels"][legend["id"]], strict=True):
            assert entry["index"] == link["index"]
            entry.update(link)
    patches.extend(delta["patches"])
    # The archived panel did not have any long-name metadata. Bind the new
    # depth caption using the native archive after accepting the layout.
    cols = chart["model"]["dataset"]["columns"]
    table = worksheet_tsv(cols)
    rebound = post_origin_binding(
        client,
        asset["id"],
        chart,
        dataset_text=table,
        depth_headers={"Book34_B": {"label": "Heights"}},
    )
    assert rebound.status_code == 200, rebound.get_json()
    chart = rebound.get_json()
    saved = save()
    assert saved.status_code == 201, saved.get_json()
    receipt = saved.get_json()
    output = read_origin_copy(receipt)
    reopened = client.post("/api/assets/import?name=Fresh.opju", data=output)
    assert reopened.status_code == 201
    current = reopened.get_json()["imported_chart"]
    assert current["chart"]["model"]["column_metadata"]["Book34_B"]["label"] == "Heights"
    result = _render(client, current["chart"], current["overrides"], file=reopened.get_json()["id"])
    line = next(e for e in result["manifest"]["elements"] if e["gid"] == "axes_0.lines_0")
    assert next(f["value"] for f in line["editable"] if f["prop"] == "linewidth") == 1.5
    assert (root / asset["id"]).read_bytes() == archived_svg


def test_grouped_spatial_stacks_follow_native_worksheet_comments_and_signed_values(project):
    import gzip
    import json

    client, _ = project
    fixtures = Path(__file__).parent / "fixtures/origin/originlab"
    raw = (fixtures / "g3DStackedBar.opju").read_bytes()
    oracle = json.loads(
        gzip.decompress((fixtures / "grouped-stacked-bars-viewer.json.gz").read_bytes())
    )

    def upload(blob, name):
        return import_origin_page(client, f"{name}.opju", blob)

    file, panel = upload(raw, "Group")
    chart = panel["chart"]
    model, binding = chart["model"], chart["binding"]
    entries = binding["legend"][0]["entries"]
    original = model["column_metadata"]
    assert [chartmodel.legend_caption(entry, original) for entry in entries] == [
        "A-Male",
        "A-Female",
        "B-Male",
        "B-Female",
    ]
    assert [s["bar_volume"]["stack_by"] for s in model["series"]] == ["comment"] * 4
    assert model["axes"][0]["depth_projection"]["camera"]["axis_edges"][2] == ["front", "back"]
    _verify_xyz_faces(_render(client, chart, panel["overrides"], file=file), oracle["Source"])

    # A repeated header after an intervening group still stacks on the earlier members.
    model["column_metadata"] = chartmodel.edited_depth_headers(
        model, {"Book1_F": {"comment": "A"}}, binding
    )
    _verify_xyz_faces(_render(client, chart, panel["overrides"], file=file), oracle["Repeated"])
    model["column_metadata"] = original

    # Crossing zero on the second series must not start it on the positive first series.
    cols = model["dataset"]["columns"]
    cols["Book1_D"][0] = -40
    model["data_digest"] = chartmodel.digest_of(model["dataset"])
    _verify_xyz_faces(_render(client, chart, panel["overrides"], file=file), oracle["Negative"])

    # A new group changes all footprint widths. The same transaction requests
    # an explicit width and a negative value which starts at its own baseline.
    model["column_metadata"] = chartmodel.edited_depth_headers(
        model, {"Book1_D": {"comment": "C", "label": "Edited female"}}, binding
    )
    cols = model["dataset"]["columns"]
    cols["Book1_C"][0], cols["Book1_D"][0] = 137, -40
    model["data_digest"] = chartmodel.digest_of(model["dataset"])
    patches = [
        *panel["overrides"],
        dict(gid="axes_0.barseries_2", prop="facecolor", value="#af2981"),
        dict(gid="axes_0.barseries_3", prop="bar_width", value=0.25),
    ]
    hot = _render(client, chart, patches, file=file)
    _verify_xyz_faces(hot, oracle["Product"])
    response = post_origin_copy(client, file, panel, chart=chart, patches=patches, render=hot)
    assert response.status_code == 201, response.get_json()
    saved = response.get_json()
    cold_file, cold = upload(read_origin_copy(saved), "Reopened")
    reopened = cold["chart"]["model"]
    assert reopened["dataset"] == model["dataset"]
    assert reopened["series"][0]["bar_volume"]["width_fraction"] == 0.75
    assert reopened["series"][2]["style"]["facecolor"].lower() == "#af2981"
    assert (
        chartmodel.legend_caption(
            cold["chart"]["binding"]["legend"][0]["entries"][1], reopened["column_metadata"]
        )
        == "C-Edited female"
    )
    _verify_xyz_faces(
        _render(client, cold["chart"], cold["overrides"], file=cold_file), oracle["Product"]
    )

    # Negative segments remain real objects. The native opaque floor covers
    # their overlap with the floor, while a clear floor reveals them underneath.

    for floor, color_key in (("#EBEBEB", "opaque"), ("none", "clear")):
        chart_view = copy.deepcopy(cold["chart"])
        chart_view["model"]["axes"][0]["depth_projection"]["camera"]["floor"] = floor
        page = _preview_on_white(client, cold_file, chart_view, cold["overrides"], width=1000)
        for probe in oracle["floor_probes"]:
            pixel = tuple(
                round(x * length) for x, length in zip(probe["xy"], page.size, strict=True)
            )
            assert (
                max(abs(v - w) for v, w in zip(page.getpixel(pixel), probe[color_key], strict=True))
                <= 2
            )

    # With the native subgroup switch clear, every series shares one slot.
    (_, _, [layer], _), *_ = originchart.select_page(raw, "Graph1")
    flags = opju.sparse(raw[layer : opju.record_end(raw, layer)], 0, 255)[254]
    changes = {}
    originwrite.replace_header_fields(
        raw,
        changes,
        originwrite.record_frame(raw, layer),
        [(254, bytes([flags]), bytes([flags & ~64]))],
    )
    single_file, single = upload(originwrite._assemble(raw, changes), "Single")
    assert all(s["bar_volume"]["stack_by"] == "all" for s in single["chart"]["model"]["series"])
    _verify_xyz_faces(
        _render(client, single["chart"], single["overrides"], file=single_file),
        oracle["NoSubgroups"],
    )


def test_cones_and_their_legend_keys_take_the_project_pen(project):
    """Origin 2027 按工程里的灰笔描锥底和图例色块；原件与另存件画得一样。"""
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/3DConLine.opju").read_bytes()
    fid, imported = import_origin_page(client, "key.opju", raw)
    svg = _render(client, imported["chart"], imported["overrides"], file=fid)["svg"]
    legend = svg[svg.index('id="axes_0.legend"') :]
    assert legend.count("stroke: #808080") == 3
    # 9 行 × 3 列的锥体各描一次底边。
    assert svg.count("stroke: #808080") == 27 + 3


@pytest.mark.parametrize("key_edges", [False, True])
def test_a_panel_read_without_cone_rims_still_saves_cleanly(project, monkeypatch, key_edges):
    client, _ = project
    raw = (Path(__file__).parent / "fixtures/origin/originlab/3DConLine.opju").read_bytes()
    current = originspatial.add_plane_bars

    def former(*args, **kwargs):
        current(*args, **{**kwargs, "rims": False, "key_edges": key_edges})

    with monkeypatch.context() as patch:
        patch.setattr(originspatial, "add_plane_bars", former)
        file, page = import_origin_page(client, "old.opju", raw)
    assert page["chart"]["model"]["series"][0]["style"]["edgecolor"] == "none"
    edits = [*page["overrides"], dict(gid="axes_0.lines_0", prop="linewidth", value=3)]
    hot = _render(client, page["chart"], edits, file=file)
    response = post_origin_copy(client, file, page, chart=page["chart"], patches=edits, render=hot)
    assert response.status_code == 201, response.get_json()
    assert not response.get_json().get("not_saved"), response.get_json()["not_saved"]
